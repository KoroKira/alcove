"""Owner-only, browser-session review of a bounded window of notes (#493)."""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from itertools import combinations
from typing import Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, StrictBool
from sqlalchemy import Text, cast, exists, func, select

from application.audit import record_audit
from application.pad_writes import PadWriteService
from application.principal import Principal
from database.database import get_session
from database.models.audit_event_model import AuditEventStore as Event
from database.models.embedding_model import PadEmbedding
from database.models.pad_model import PadStore as Pad
from database.models.pad_member_model import PadMemberStore as Member
from database.models.sharing_model import FolderMemberStore as Grant, ShareLinkStore as Link
from database.models.workspace_model import WorkspaceMemberStore as WorkspaceMember
from database.models.version_model import PadVersion
from dependencies import require_auth
from services.similarity import DUPLICATE_THRESHOLD, cosine, normalize_centroid, normalize_title

router = APIRouter(prefix="/consolidation")
WINDOW = 24
PAGE = 6
MAX_BYTES = 64000
RESOURCE = "consolidation"


def pair_key(owner, a, b):
    return uuid5(owner, "/".join(sorted((str(a), str(b)))))


def recent(owner):
    # Apply eligibility after LIMIT so even a library of canvases stays bounded.
    window = select(Pad.id, Pad.updated_at).where(
        Pad.owner_id == owner, Pad.deleted_at.is_(None)
    ).order_by(Pad.updated_at.desc(), Pad.id.desc()).limit(WINDOW).subquery()
    return (select(Pad.id, Pad.display_name, Pad.workspace_id, Pad.pad_type,
                   Pad.sharing_policy, Pad.is_scratch)
            .join(window, Pad.id == window.c.id).where(*private(owner), *reviewable())
            .order_by(window.c.updated_at.desc(), window.c.id.desc()))


def reviewable():
    # Bound even legacy blobs before transferring data to Python.
    return (func.octet_length(cast(Pad.data, Text)) <= MAX_BYTES,
            func.coalesce(Pad.data["format"].astext, "markdown") == "markdown",
            func.jsonb_typeof(Pad.data["content"]) == "string")


def private(owner):
    return (
        Pad.owner_id == owner,
        func.coalesce(func.cardinality(Pad.whitelist), 0) == 0,
        ~exists().where(Member.pad_id == Pad.id, Member.user_id != owner),
        ~exists().where(WorkspaceMember.workspace_id == Pad.workspace_id,
                        WorkspaceMember.user_id != owner),
        ~exists().where(Grant.owner_id == owner, Grant.folder == Pad.folder),
        ~exists().where(Link.pad_id == Pad.id, Link.revoked_at.is_(None)),
        ~exists().where(Link.owner_id == owner, Link.folder == Pad.folder,
                        Link.revoked_at.is_(None)),
    )


def eligible(p):
    return p.pad_type == "document" and p.sharing_policy == "private" and not p.is_scratch


def rank(pads, vectors):
    unit = {k: normalize_centroid(v) for k, v in vectors.items()}
    for a, b in combinations(pads, 2):
        if a.workspace_id != b.workspace_id:
            continue
        x, y = unit.get(a.id), unit.get(b.id)
        score = cosine(x, y) if x and y else None
        title = normalize_title(a.display_name)
        same = bool(title and title == normalize_title(b.display_name))
        if same or (score is not None and score >= DUPLICATE_THRESHOLD):
            yield dict(a=a.id, b=b.id, titles=[a.display_name, b.display_name],
                       same=same, score=score)


def events(owner):
    return select(Event).where(Event.actor_user_id == owner, Event.resource_type == RESOURCE)


@router.get("")
async def queue(page: int = Query(0, ge=0, le=46), history: int = Query(0, ge=0, le=10000),
                user=Depends(require_auth), session=Depends(get_session)):
    pads = [p for p in (await session.execute(recent(user.id))).all() if eligible(p)]
    vectors, _ = await PadEmbedding.pad_centroids(session, [p.id for p in pads], max_chunks=8)
    pairs = {pair_key(user.id, p["a"], p["b"]): p for p in rank(pads, vectors)}
    order = (Event.created_at.desc(), Event.id.desc())
    latest = (await session.scalars(events(user.id).where(Event.resource_id.in_(pairs.keys()))
              .distinct(Event.resource_id).order_by(Event.resource_id, *order))).all()
    for e in latest:
        if e.action != "reopen":
            pairs.pop(e.resource_id, None)
    ranked = sorted(pairs.values(), key=lambda p: (p["same"], p["score"] or 0), reverse=True)
    log = (await session.scalars(events(user.id).order_by(*order)
                                 .offset(history * PAGE).limit(PAGE + 1))).all()
    current = set((await session.scalars(
        events(user.id).where(Event.resource_id.in_([e.resource_id for e in log]))
        .distinct(Event.resource_id).order_by(Event.resource_id, *order)
    )).all())
    return dict(items=ranked[page*PAGE:(page+1)*PAGE], more=len(ranked) > (page+1)*PAGE,
                journal=[dict(id=e.id, current=e in current, actor=e.actor_user_id, at=e.created_at, action=e.action,
                              titles=e.event_metadata["titles"], a=e.event_metadata["a"],
                              b=e.event_metadata["b"]) for e in log[:PAGE]], older=len(log) > PAGE)


class Review(BaseModel):
    a: UUID
    b: UUID
    action: Literal["merge", "archive", "keep", "ignore", "reopen"]
    event: UUID | None = None
    confirm: StrictBool = False
    revision: str | None = None


def fingerprint(*pads):
    state = [(str(p.id), p.updated_at.timestamp(), p.deleted_at.timestamp() if p.deleted_at else None, p.display_name,
              str(p.workspace_id), p.data) for p in pads]
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def conflict(a, b):
    # Only an unambiguous single numeric field, not arbitrary differing prose.
    pattern = r"([^:\n]{1,60}):[ \t]*(-?\d+(?:\.\d+)?)"
    x, y = (re.fullmatch(pattern, s.strip()) for s in (a, b))
    return bool(x and y and x[1].strip() == y[1].strip() and Decimal(x[2]) != Decimal(y[2]))


def stale():
    raise HTTPException(409, "Review has changed")


@router.post("")
async def review(body: Review, user=Depends(require_auth), session=Depends(get_session)):
    rows = (await session.scalars(select(Pad).where(
        *private(user.id), *reviewable(), Pad.id.in_([body.a, body.b])
    ).order_by(Pad.id).with_for_update())).all()
    if len(rows) != 2 or not all(map(eligible, rows)):
        raise HTTPException(404)
    a, b = sorted(rows, key=lambda p: p.id != body.a)
    if a.workspace_id != b.workspace_id or a.deleted_at:
        raise HTTPException(404)
    for p in rows:
        if (not isinstance(p.data, dict) or p.data.get("format", "markdown") != "markdown"
                or not isinstance(p.data.get("content"), str)
                or len(json.dumps(p.data, ensure_ascii=False).encode()) > MAX_BYTES):
            raise HTTPException(422, "Small Markdown notes only")
    key = pair_key(user.id, a.id, b.id)
    last = await session.scalar(events(user.id).where(Event.resource_id == key)
                                .order_by(Event.created_at.desc(), Event.id.desc()).limit(1))
    revision = fingerprint(a, b)
    before, other = a.data["content"], b.data["content"]
    after = before
    archive = body.action in ("archive", "merge")
    restore = False
    if body.action == "reopen":
        if not last or last.id != body.event or last.action == "reopen":
            stale()
        meta = last.event_metadata
        if meta["a"] != str(a.id) or meta["b"] != str(b.id):
            stale()
        restore = last.action in ("merge", "archive")
        if bool(b.deleted_at) != restore or (restore and revision != meta["after"]):
            stale()
        if last.action == "merge":
            version = await session.scalar(select(PadVersion).where(
                PadVersion.id == UUID(meta["snapshot"]), PadVersion.pad_id == a.id))
            if not version:
                stale()
            after = version.data["content"]
    else:
        if b.deleted_at or (last and last.action != "reopen"):
            stale()
        if not list(rank(rows, {})):
            vectors, _ = await PadEmbedding.pad_centroids(session, [a.id, b.id], max_chunks=8)
            if not list(rank(rows, vectors)):
                stale()
        if body.action == "merge" and before != other:
            after = before + "\n\n" + other
            if len(json.dumps(dict(a.data, content=after), ensure_ascii=False).encode()) > MAX_BYTES:
                raise HTTPException(413)
    token = hashlib.sha256(f"{revision}:{body.action}:{last.id if last else ''}".encode()).hexdigest()
    titles = [a.display_name, b.display_name]
    if not body.confirm:
        return dict(before=before, other=other, after=after, titles=titles, revision=token,
                    archive=archive, restore=restore,
                    conflict=bool(normalize_title(titles[0]) and normalize_title(titles[0])
                                  == normalize_title(titles[1]) and conflict(before, other)))
    if token != body.revision:
        stale()
    principal = Principal(id=user.id)
    service = PadWriteService(session)
    meta = dict(a=str(a.id), b=str(b.id), titles=titles, previous=str(last.id) if last else None)
    now = datetime.now(timezone.utc)
    if body.action == "merge" or after != before:
        snap = await service._snapshot_previous(principal, a, "api_consolidation")
        meta["snapshot"] = str(snap.id)
        a.data = dict(a.data, content=after)
        a.updated_at = now
    if archive or restore:
        snap = await service._snapshot_previous(principal, b, "archive_consolidation")
        meta["source_snapshot"] = str(snap.id)
        b.deleted_at = now if archive else None
        b.updated_at = now
    meta["after"] = fingerprint(a, b)
    event = await record_audit(session, principal, action=body.action, resource_type=RESOURCE,
                               resource_id=key, metadata=meta)
    event.created_at = now
    await session.commit()
    if archive or restore:
        for pad_id in (body.a, body.b):
            await service._invalidate_cache(pad_id)
            if pad_id == body.a or restore:
                service._reindex(pad_id)
    return {"ok": True}
