"""Round-trip proof for #505: export a dummy workspace, re-parse it as a
restore would, and diff every field -- content, tags, nested folders, an
embedded image and a non-image attachment (hash-verified, not just "a file
exists"), and an internal sync-block link, including the id remap fix this
lot adds in ``application.pad_restore.remap_sync_block_refs``.

This file is the *content* half of the proof and needs no database: it
drives the real exporter (``build_export_zip``) and the real validator
(``parse_restore_archive``), the same two functions the HTTP export/restore
endpoints use. The *database* half -- actually inserting the restored pads
as a different owner and diffing what lands in Postgres, plus the
cross-workspace non-leak checks and the one loss this lot does not fix
(version history) -- is ``test_export_roundtrip_db.py``
(``@pytest.mark.integration``, real Postgres, skipped here without
``TEST_DATABASE_URL``/``TEST_REDIS_URL`` like every other integration test
in this suite; CI runs it).
"""

import base64
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from application.pad_exports import build_export_zip
from application.pad_restore import parse_restore_archive, remap_sync_block_refs
from application.sync_blocks import sync_block_data, sync_block_syntax

SYNC_BLOCK_ID = "11111111-0000-0000-0000-000000000099"

# Small, deliberately bounded dummy payloads -- this is a byte-fidelity
# proof, not a size test; no secrets, no real data.
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes-for-test-505\x00" * 4
PDF_BYTES = b"%PDF-1.4\nfake-pdf-bytes-for-test-505\n" * 4


def _data_uri(mime: str, payload: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(payload).decode()


def _pad(*, id, name, pad_type, data, folder=None, tags=None, **extra):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    fields = dict(
        id=id,
        display_name=name,
        pad_type=pad_type,
        data=data,
        folder=folder,
        tags=tags or [],
        theme=None,
        is_scratch=False,
        sharing_policy="private",
        whitelist=["someone-else"],
        thumbnail_url=None,
        source_url=None,
        source_type=None,
        source_author=None,
        source_transform=None,
        ingested_at=None,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )
    fields.update(extra)
    return SimpleNamespace(**fields)


def _user():
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    return SimpleNamespace(
        id="u1111111-0000-0000-0000-000000000001",
        username="demo",
        email="demo@example.org",
        name="Demo",
        folders=["Work/Projects/Launch"],
        open_pads=[],
        last_selected_pad=None,
        created_at=now,
        updated_at=now,
    )


def _dummy_library():
    """A small but varied dummy workspace: nested folder, tags, a legacy
    title wikilink, an embedded image, a non-image attachment, a
    sync-block source + the host document embedding it, and one trashed
    pad -- the shapes #505 asks the round-trip to prove lossless."""
    return [
        _pad(
            id="a1111111-0000-0000-0000-000000000001",
            name="Launch plan",
            pad_type="document",
            folder="Work/Projects/Launch",
            tags=["product", "roadmap"],
            data={
                "content": (
                    "# Launch plan\n\nSee [[Launch notes]] for details.\n\n"
                    f"Checklist: {sync_block_syntax(SYNC_BLOCK_ID)}\n"
                ),
                "format": "markdown",
                "attachments": [
                    {"id": "1", "name": "diagram.png", "url": _data_uri("image/png", PNG_BYTES)},
                    {"id": "2", "name": "spec.pdf", "url": _data_uri("application/pdf", PDF_BYTES)},
                ],
            },
        ),
        _pad(
            id="a2222222-0000-0000-0000-000000000002",
            name="Launch notes",
            pad_type="document",
            folder="Work/Projects/Launch",
            tags=["product"],
            data={"content": "Notes referenced by [[Launch plan]].", "format": "markdown"},
        ),
        _pad(
            id=SYNC_BLOCK_ID,
            name="Launch checklist",
            pad_type="sync_block",
            data=sync_block_data("- [ ] Ship it\n- [ ] Tell everyone"),
        ),
        _pad(
            id="a4444444-0000-0000-0000-000000000004",
            name="Sketch",
            pad_type="canvas",
            data={"elements": [{"id": "shape-1", "type": "rectangle"}]},
        ),
        _pad(
            id="a5555555-0000-0000-0000-000000000005",
            name="Abandoned idea",
            pad_type="document",
            folder="Work/Projects/Launch",
            data={"content": "scrapped"},
            deleted_at=datetime(2026, 11, 15, tzinfo=timezone.utc),
        ),
    ]


def test_export_roundtrip_proof_content_tags_folders_and_attachments():
    """Export -> parse_restore_archive -> diff every field, hash every
    attachment. Prints no loss, or the test fails loudly -- nothing here
    is allowed to pass silently on a mismatch."""
    pads = _dummy_library()
    archive = build_export_zip(pads, user=_user())
    plan = parse_restore_archive(archive)

    assert plan.valid, plan.errors
    assert len(plan.pads) == len(pads)

    by_old_id = {pad.old_id: pad for pad in plan.pads}
    diffs = []
    for source in pads:
        restored = by_old_id.get(source.id)
        if restored is None:
            diffs.append(f"{source.id}: missing from restore plan")
            continue
        for field in ("display_name", "pad_type", "folder", "tags", "data"):
            if getattr(restored, field) != getattr(source, field):
                diffs.append(f"{source.id}.{field}: {getattr(restored, field)!r} != {getattr(source, field)!r}")
        if restored.trashed != (source.deleted_at is not None):
            diffs.append(f"{source.id}.trashed: {restored.trashed} != {source.deleted_at is not None}")
    assert diffs == []

    assert plan.folders == ["Work/Projects/Launch"]

    # Attachments round-trip as real bytes, not links: hash-verify each one.
    hashes_verified = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        for entry in manifest["attachments"]:
            assert "file" in entry, f"{entry['name']} was not embedded as data: and got dropped"
            archived_bytes = zf.read(entry["file"])
            assert entry["size_bytes"] == len(archived_bytes)
            expected = PNG_BYTES if entry["name"] == "diagram.png" else PDF_BYTES
            assert hashlib.sha256(archived_bytes).digest() == hashlib.sha256(expected).digest()
            hashes_verified += 1
    assert hashes_verified == 2


def test_sync_block_ref_is_remapped_to_the_restored_id():
    """The #505 fix: without it, a host pad's ``![[sync:<old-id>]]``
    keeps pointing at an id nobody owns after restore and silently renders
    as the 'unavailable' tombstone -- a real, user-visible broken link
    that a naive 'did every pad come back' check would never catch."""
    pads = _dummy_library()
    archive = build_export_zip(pads, user=_user())
    plan = parse_restore_archive(archive)
    by_old_id = {pad.old_id: pad for pad in plan.pads}

    # Mirrors restore_router._restore_archive_impl: the full old->new id
    # map is built before any pad data is rewritten, so order doesn't matter.
    id_map = {pad.old_id: str(uuid4()) for pad in plan.pads}
    host = by_old_id["a1111111-0000-0000-0000-000000000001"]
    rewritten = remap_sync_block_refs(host.data, id_map)

    assert sync_block_syntax(SYNC_BLOCK_ID) not in rewritten["content"]
    assert sync_block_syntax(id_map[SYNC_BLOCK_ID]) in rewritten["content"]
    # Legacy title wikilinks need no remap: they resolve by title/folder,
    # both preserved verbatim by restore, so they are left untouched.
    assert "[[Launch notes]]" in rewritten["content"]

    # A ref to a source outside this restore batch is left as-is (it
    # already resolved to "unavailable" before the restore too).
    foreign = {"content": sync_block_syntax("22222222-0000-0000-0000-000000000099")}
    assert remap_sync_block_refs(foreign, id_map) == foreign
