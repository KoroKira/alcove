"""Round-trip proof for #505, database half: a real Postgres insert-and-
diff, plus the cross-account non-leak checks for both export and restore.

See ``test_export_roundtrip_proof.py`` for the content-only half (no DB
needed, runs on every targeted pass) and its module docstring for how the
two files split the proof. This file needs real Postgres
(``integration_session``) and is skipped without
``TEST_DATABASE_URL``/``TEST_REDIS_URL`` like every other
``@pytest.mark.integration`` test in this suite (CI runs it).
"""

import base64
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from application.errors import ResourceNotFoundError
from application.sync_blocks import sync_block_data, sync_block_syntax
from application.workspaces import resolve_workspace_scope
from database.models import PadStore, UserStore, WorkspaceMemberStore, WorkspaceStore
from database.models.version_model import PadVersion
from domain.pad_schema import SYNC_BLOCK_PAD_TYPE
from routers.pad_router import export_all_zip
from routers.restore_router import restore_archive, restore_preview

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes-for-test-505\x00" * 4
PDF_BYTES = b"%PDF-1.4\nfake-pdf-bytes-for-test-505\n" * 4


def _data_uri(mime: str, payload: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(payload).decode()


class _FakeUpload:
    """Minimal stand-in for FastAPI's UploadFile (chunked .read())."""

    def __init__(self, data: bytes):
        self._data = data
        self.size = len(data)
        self._pos = 0

    async def read(self, size: int = -1) -> bytes:
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


async def _archive_bytes(response) -> bytes:
    return b"".join([chunk async for chunk in response.body_iterator])


async def _make_user_and_workspace(session, user_id, label):
    session.add(
        UserStore(
            id=user_id,
            username=f"{label}-{user_id.hex[:8]}",
            email=f"{label}-{user_id.hex[:8]}@example.test",
        )
    )
    workspace_id = uuid4()
    session.add(WorkspaceStore(id=workspace_id, name=label, owner_id=user_id, is_default=True))
    await session.flush()
    session.add(WorkspaceMemberStore(workspace_id=workspace_id, user_id=user_id, role="owner"))
    await session.flush()
    return workspace_id


@pytest.mark.integration
async def test_export_roundtrip_db_full_fidelity_and_sync_block_remap(integration_session):
    """Build a varied dummy workspace, export it with the real product
    path (``GET /api/pad/export/zip``), restore it into a fresh account
    with the real product path (``POST /api/pad/restore``), and diff what
    Postgres actually holds: pads, nested folder, tags, hash-verified
    image + non-image attachments, and the internal sync-block link
    (id-remapped by this lot's fix). Also proves -- not hides -- the one
    loss this lot leaves for a larger chantier: version history."""
    session = integration_session
    source_id, target_id = uuid4(), uuid4()
    source_ws = await _make_user_and_workspace(session, source_id, "rt505-src")
    # The importer's account must already exist (restore 401s otherwise);
    # it starts with no workspace of its own -- restore's
    # ensure_default_workspace() creates one, like any first restore into
    # a fresh account would.
    session.add(
        UserStore(
            id=target_id,
            username=f"rt505-target-{target_id.hex[:8]}",
            email=f"rt505-target-{target_id.hex[:8]}@example.test",
        )
    )
    await session.commit()

    sync_block_id = uuid4()
    sync_block = PadStore(
        id=sync_block_id,
        owner_id=source_id,
        display_name="Launch checklist",
        data=sync_block_data("- [ ] Ship it\n- [ ] Tell everyone"),
        pad_type=SYNC_BLOCK_PAD_TYPE,
        tags=[],
        sharing_policy="private",
        whitelist=[],
        workspace_id=source_ws,
    )
    host = PadStore(
        id=uuid4(),
        owner_id=source_id,
        display_name="Launch plan",
        pad_type="document",
        folder="Work/Projects/Launch",
        tags=["product", "roadmap"],
        data={
            "content": (
                "# Launch plan\n\nSee [[Launch notes]] for details.\n\n"
                f"Checklist: {sync_block_syntax(sync_block_id)}\n"
            ),
            "format": "markdown",
            "attachments": [
                {"id": "1", "name": "diagram.png", "url": _data_uri("image/png", PNG_BYTES)},
                {"id": "2", "name": "spec.pdf", "url": _data_uri("application/pdf", PDF_BYTES)},
            ],
        },
        sharing_policy="private",
        whitelist=[],
        workspace_id=source_ws,
    )
    notes = PadStore(
        id=uuid4(),
        owner_id=source_id,
        display_name="Launch notes",
        pad_type="document",
        folder="Work/Projects/Launch",
        tags=["product"],
        data={"content": "Notes referenced by [[Launch plan]].", "format": "markdown"},
        sharing_policy="private",
        whitelist=[],
        workspace_id=source_ws,
    )
    sketch = PadStore(
        id=uuid4(),
        owner_id=source_id,
        display_name="Sketch",
        pad_type="canvas",
        data={"elements": [{"id": "shape-1", "type": "rectangle"}]},
        tags=[],
        sharing_policy="private",
        whitelist=[],
        workspace_id=source_ws,
    )
    trashed = PadStore(
        id=uuid4(),
        owner_id=source_id,
        display_name="Abandoned idea",
        pad_type="document",
        folder="Work/Projects/Launch",
        data={"content": "scrapped"},
        tags=[],
        sharing_policy="private",
        whitelist=[],
        workspace_id=source_ws,
        deleted_at=datetime(2026, 11, 15, tzinfo=timezone.utc),
    )
    session.add_all([sync_block, host, notes, sketch, trashed])
    await session.commit()

    # History exists before the export -- this is what proves the loss
    # below is real and observed, not assumed.
    await PadVersion.create(
        session, pad_id=host.id, data={"content": "early draft"},
        pad_type="document", reason="manual", commit=False,
    )
    await session.commit()

    # Export via the real product path (GET /api/pad/export/zip).
    response = await export_all_zip(user=SimpleNamespace(id=source_id), session=session)
    archive = await _archive_bytes(response)
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["counts"]["pads"] == 5
    assert manifest["counts"]["trashed_pads"] == 1
    assert manifest["counts"]["attachments"] == 2
    attachments_hash_verified = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        for entry in manifest["attachments"]:
            assert "file" in entry, f"{entry['name']} should have been embedded, not linked"
            raw = zf.read(entry["file"])
            expected = PNG_BYTES if entry["name"] == "diagram.png" else PDF_BYTES
            assert hashlib.sha256(raw).digest() == hashlib.sha256(expected).digest()
            attachments_hash_verified += 1
    assert attachments_hash_verified == 2

    # Restore via the real product path (POST /api/pad/restore), into a
    # brand-new, otherwise-empty account -- the "vierge instance" stand-in.
    target = SimpleNamespace(id=target_id)
    preview = await restore_preview(_FakeUpload(archive), target, session)
    assert preview["valid"], preview["errors"]
    assert preview["counts"]["pads"] == 5

    report = await restore_archive(_FakeUpload(archive), True, True, target, session)
    assert report["restored_pads"] == 5
    assert report["restored_trashed_pads"] == 1

    restored_rows = (
        await session.execute(select(PadStore).where(PadStore.owner_id == target_id))
    ).scalars().all()
    assert len(restored_rows) == 5
    by_name = {row.display_name: row for row in restored_rows}

    restored_host = by_name["Launch plan"]
    assert restored_host.folder == "Work/Projects/Launch"
    assert restored_host.tags == ["product", "roadmap"]
    assert restored_host.data["attachments"][0]["name"] == "diagram.png"

    new_sync_id = UUID(report["id_map"][str(sync_block_id)])
    content = restored_host.data["content"]
    assert str(sync_block_id) not in content, "old sync-block id leaked into the restored pad"
    assert sync_block_syntax(new_sync_id) in content, "sync-block ref was not remapped to the restored id"
    assert "[[Launch notes]]" in content, "title wikilink must survive verbatim"

    restored_block = by_name["Launch checklist"]
    assert restored_block.id == new_sync_id
    assert restored_block.pad_type == SYNC_BLOCK_PAD_TYPE

    # Attachments again, this time from what Postgres actually stored.
    restored_attachments_verified = 0
    for item in restored_host.data["attachments"]:
        raw = base64.b64decode(item["url"].split(",", 1)[1])
        expected = PNG_BYTES if item["name"] == "diagram.png" else PDF_BYTES
        assert hashlib.sha256(raw).digest() == hashlib.sha256(expected).digest()
        restored_attachments_verified += 1
    assert restored_attachments_verified == 2

    assert by_name["Abandoned idea"].deleted_at is not None

    target_user = await UserStore.get_by_id(session, target_id)
    assert "Work/Projects/Launch" in target_user.folders

    # Known, undisputed loss (docs/EXPORT.md "Round-trip proof (#505)"):
    # version history never crosses the export/restore pipeline. Proven
    # here rather than hidden -- a larger chantier than this bounded lot.
    restored_versions = (
        await session.execute(select(PadVersion).where(PadVersion.pad_id == restored_host.id))
    ).scalars().all()
    assert restored_versions == []
    source_versions = (
        await session.execute(select(PadVersion).where(PadVersion.pad_id == host.id))
    ).scalars().all()
    assert len(source_versions) == 1, "the source history used to prove the loss must itself exist"


@pytest.mark.integration
async def test_export_roundtrip_db_stranger_cannot_leak_or_overwrite(integration_session):
    """A stranger's own export never contains another account's pads, a
    non-member workspace export is a plain 404 (no existence leak), and
    restoring someone else's archive never grants access to or touches
    the original owner's data -- even though the archive's own manifest
    still names the original owner (never trusted by restore)."""
    session = integration_session
    owner_id, stranger_id = uuid4(), uuid4()
    owner_ws = await _make_user_and_workspace(session, owner_id, "rt505-owner")
    session.add(
        UserStore(
            id=stranger_id,
            username=f"rt505-stranger-{stranger_id.hex[:8]}",
            email=f"rt505-stranger-{stranger_id.hex[:8]}@example.test",
        )
    )
    owner_pad = PadStore(
        id=uuid4(),
        owner_id=owner_id,
        display_name="Owner-only secret plan",
        pad_type="document",
        data={"content": "nobody else should ever read this"},
        tags=[],
        sharing_policy="private",
        whitelist=[],
        workspace_id=owner_ws,
    )
    session.add(owner_pad)
    await session.commit()

    # 1) The stranger's own export is scoped to the stranger, never the
    # owner -- empty here, since the stranger owns nothing.
    response = await export_all_zip(user=SimpleNamespace(id=stranger_id), session=session)
    with zipfile.ZipFile(io.BytesIO(await _archive_bytes(response))) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["pads"] == []

    # 2) A non-member scoped export is a 404, not a hint that the
    # workspace exists.
    with pytest.raises(HTTPException) as exc:
        await export_all_zip(
            workspace_id=owner_ws, user=SimpleNamespace(id=stranger_id), session=session
        )
    assert exc.value.status_code == 404
    assert "Owner-only secret plan" not in str(exc.value.detail)
    with pytest.raises(ResourceNotFoundError):
        await resolve_workspace_scope(session, stranger_id, owner_ws)

    # 3) Restoring the owner's own archive as the stranger never exposes
    # or overwrites the owner's pad -- the archive's declared owner is
    # never trusted, and the original row is left untouched.
    owner_export = await export_all_zip(user=SimpleNamespace(id=owner_id), session=session)
    owner_archive = await _archive_bytes(owner_export)
    with zipfile.ZipFile(io.BytesIO(owner_archive)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["user"]["id"] == str(owner_id)  # the archive does name the real owner...

    report = await restore_archive(
        _FakeUpload(owner_archive), True, True, SimpleNamespace(id=stranger_id), session
    )
    assert report["restored_pads"] == 1
    stranger_rows = (
        await session.execute(select(PadStore).where(PadStore.owner_id == stranger_id))
    ).scalars().all()
    assert len(stranger_rows) == 1
    assert stranger_rows[0].id != owner_pad.id  # ...but it is never used as the new owner.

    untouched = await session.get(PadStore, owner_pad.id)
    assert untouched.owner_id == owner_id
    assert untouched.data == {"content": "nobody else should ever read this"}
