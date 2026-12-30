"""Metadata-only bookmark import. Never dereference a CSV value."""

import csv
import io
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import select

from application.errors import ConflictError
from application.idempotency import request_hash
from application.pad_writes import PadWriteService
from application.principal import Principal
from application.workspaces import resolve_creation_workspace
from database.models import PadStore

MAX_BYTES = 1024 * 1024
MAX_ROWS = 500
ALIASES = {
    "url": ("url", "link", "href", "resolved_url", "given_url"),
    "title": ("title", "name", "resolved_title", "given_title"),
    "folder": ("folder", "collection", "group"),
    "tags": ("tags", "labels", "tag"),
    "date": ("date", "created", "created_at", "time_added", "added"),
}


def valid_url(url):
    if len(url) > 2048 or re.search(r'[\s\x00-\x1f\x7f\\<>"]', url):
        return False
    try:
        parts = urlsplit(url)
        return bool(
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.username is None
            and parts.port != 0
            and not parts.netloc.endswith(":")
            and re.fullmatch(r"[\w.:-]+", parts.hostname)
            and parts.hostname.strip(".")
        )
    except ValueError:
        return False


def parse_csv(raw):
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "Maximum 1 MiB")
    try:
        stream = io.StringIO(raw.decode("utf-8-sig"), newline="")
        header = stream.readline()
        delimiter = max(",;\t", key=header.count)
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        names = [
            s.strip().lower() for s in next(csv.reader([header], delimiter=delimiter))
        ]
        if len(names) != len(set(names)) or not set(names).intersection(ALIASES["url"]):
            raise HTTPException(422, "Expected unique headers including url or link")
        rows = []
        for number, values in enumerate(reader, 2):
            if number > MAX_ROWS + 1:
                raise HTTPException(413, "Maximum 500 records")
            fields = dict(zip(names, (v.strip() for v in values)))
            row = {
                key: next((fields[a] for a in aliases if fields.get(a)), "")
                for key, aliases in ALIASES.items()
            }
            tags = [
                s.strip().lstrip("#")
                for s in re.split("[,;|]", row["tags"])
                if s.strip()
            ]
            reason = None
            if len(values) != len(names) or any("\0" in v for v in values):
                reason = "invalid_row"
            elif not valid_url(row["url"]):
                reason = "invalid_url"
            elif (
                len(row["folder"]) > 80
                or len(tags) > 20
                or any(len(tag) > 50 for tag in tags)
                or len(row["date"]) > 80
                or len(row["title"]) > 100
            ):
                reason = "metadata_too_long"
            rows.append(dict(row, row=number, tags=tags, reason=reason))
        return rows
    except (UnicodeError, csv.Error, StopIteration) as exc:
        raise HTTPException(422, "Invalid UTF-8 CSV") from exc


async def import_bookmarks(session, owner, workspace_id, rows, dry_run):
    workspace = await resolve_creation_workspace(session, owner, workspace_id)
    urls = {r["url"] for r in rows if not r["reason"]}
    existing = set(
        await session.scalars(
            select(PadStore.source_url).where(
                PadStore.owner_id == owner,
                PadStore.workspace_id == workspace,
                PadStore.deleted_at.is_(None),
                PadStore.source_url.in_(urls),
            )
        )
    )
    seen = set()
    items = []
    service = PadWriteService(session)
    for row in rows:
        url = row["url"]
        item = {"row": row["row"], "title": row["title"][:100] or url[:100]}
        items.append(item)
        if row["reason"]:
            item.update(status="invalid", reason=row["reason"])
            continue
        if url in seen or url in existing:
            item.update(
                status="duplicate", reason="in_file" if url in seen else "existing"
            )
            continue
        seen.add(url)
        if dry_run:
            item.update(status="would_create")
            continue
        # The scoped lookup survives key expiry. Reservation covers concurrent
        # requests between lookup and commit, including changed metadata.
        try:
            pad, replay = await service.create_pad(
                Principal(id=owner),
                workspace_id=workspace,
                pad_type="document",
                display_name=item["title"],
                source_url=url,
                source_type="bookmarks-csv",
                content=f"<{url}>"
                + ("\n\n    " + " ".join(row["date"].split()) if row["date"] else ""),
                folder=row["folder"] or None,
                tags=row["tags"],
                idempotency_key="bookmarks-csv-" + request_hash([str(workspace), url]),
            )
        except ConflictError:
            await session.rollback()
            item.update(status="duplicate", reason="key_conflict")
            continue
        if replay:
            item.update(status="duplicate", reason="replay")
        else:
            item.update(status="created", id=pad["id"])
    if dry_run:
        # Default workspace resolution may have staged first-login repairs.
        await session.rollback()
    return {"dry_run": dry_run, "items": items}
