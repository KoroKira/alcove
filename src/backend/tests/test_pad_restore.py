"""Tests for one-click restore of an export archive (issue #59).

Unit tests cover archive parsing/validation (corrupt archives are rejected
cleanly, nothing is ever overwritten because ids are regenerated); the
integration test proves the export -> restore round-trip against a real
PostgreSQL, including trash, folders, flashcards and a second restore.
"""

import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from application import pad_restore
from application.pad_exports import build_export_zip
from application.pad_restore import parse_restore_archive


def _pad(*, id, name, pad_type, data, folder=None, **extra):
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    fields = dict(
        id=id,
        display_name=name,
        pad_type=pad_type,
        data=data,
        folder=folder,
        tags=["work"],
        theme=None,
        is_scratch=False,
        sharing_policy="private",
        whitelist=[],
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


def _user(folders=None):
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    return SimpleNamespace(
        id="u1111111-0000-0000-0000-000000000001",
        username="demo",
        email="demo@example.org",
        name="Demo",
        folders=folders if folders is not None else ["Work"],
        open_pads=[],
        last_selected_pad=None,
        created_at=now,
        updated_at=now,
    )


def _archive(pads=None, user=None, flashcards=None):
    if pads is None:
        pads = [
            _pad(
                id="a1111111-0000-0000-0000-000000000001",
                name="Plan",
                pad_type="document",
                data={"content": "# Plan", "format": "markdown"},
                folder="Work/Ideas",
            ),
            _pad(
                id="a2222222-0000-0000-0000-000000000002",
                name="Sprint",
                pad_type="kanban",
                data={"columns": [{"id": "todo"}]},
            ),
            _pad(
                id="a3333333-0000-0000-0000-000000000003",
                name="Old",
                pad_type="document",
                data={"content": "gone but owned"},
                deleted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            ),
        ]
    return build_export_zip(pads, user=user or _user(), flashcards=flashcards)


def _rezip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _files(archive: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_parse_export_archive_round_trip():
    plan = parse_restore_archive(_archive())
    assert plan.valid, plan.errors
    assert plan.summary()["counts"] == {
        "pads": 3,
        "active_pads": 2,
        "trashed_pads": 1,
        "flashcards": 0,
        "folders": 1,
    }
    by_name = {pad.display_name: pad for pad in plan.pads}
    assert by_name["Plan"].data == {"content": "# Plan", "format": "markdown"}
    assert by_name["Plan"].folder == "Work/Ideas"
    assert by_name["Plan"].tags == ["work"]
    assert by_name["Sprint"].pad_type == "kanban"
    assert by_name["Old"].trashed
    assert plan.folders == ["Work"]
    assert plan.source_username == "demo"


def test_parse_rejects_non_zip_and_wrong_schema():
    plan = parse_restore_archive(b"this is not a zip")
    assert not plan.valid
    assert plan.errors[0].code == "not_a_zip"

    files = _files(_archive())
    manifest = json.loads(files["manifest.json"])
    manifest["schema"] = "something-else/v9"
    files["manifest.json"] = json.dumps(manifest)
    plan = parse_restore_archive(_rezip(files))
    assert not plan.valid
    assert plan.errors[0].code == "invalid_manifest"


def test_parse_rejects_missing_envelope_and_unknown_type():
    files = _files(_archive())
    manifest = json.loads(files["manifest.json"])
    del files[manifest["pads"][0]["envelope_file"]]
    plan = parse_restore_archive(_rezip(files))
    assert not plan.valid
    assert any(error.code == "missing_file" for error in plan.errors)

    files = _files(_archive())
    manifest = json.loads(files["manifest.json"])
    envelope_name = manifest["pads"][0]["envelope_file"]
    envelope = json.loads(files[envelope_name])
    envelope["pad"]["pad_type"] = "hologram"
    files[envelope_name] = json.dumps(envelope)
    plan = parse_restore_archive(_rezip(files))
    assert not plan.valid
    assert any(error.code == "unknown_pad_type" for error in plan.errors)


def test_parse_rejects_traversal_duplicate_and_bomb(monkeypatch):
    files = _files(_archive())
    files["../evil.txt"] = "x"
    plan = parse_restore_archive(_rezip(files))
    assert not plan.valid
    assert plan.errors[0].code == "unsafe_path"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", "{}")
        zf.writestr("manifest.json", "{}")
    plan = parse_restore_archive(buf.getvalue())
    assert not plan.valid
    assert plan.errors[0].code == "duplicate_entry"

    monkeypatch.setattr(pad_restore, "MAX_UNCOMPRESSED_BYTES", 10)
    plan = parse_restore_archive(_archive())
    assert not plan.valid
    assert plan.errors[0].code == "archive_too_large"


def test_parse_never_restores_sharing_and_truncates_names():
    pads = [
        _pad(
            id="b1111111-0000-0000-0000-000000000001",
            name="x" * 150,
            pad_type="document",
            data={"content": "shared"},
            sharing_policy="public",
        )
    ]
    plan = parse_restore_archive(_archive(pads=pads))
    assert plan.valid
    assert len(plan.pads[0].display_name) == 100
    codes = {warning.code for warning in plan.warnings}
    assert "sharing_not_restored" in codes
    assert "name_truncated" in codes


def test_parse_flashcards_and_skips_broken_cards():
    cards = [
        {
            "id": "c1",
            "pad_id": "a1111111-0000-0000-0000-000000000001",
            "pad_title": "Plan",
            "question": "What is the plan?",
            "answer": "Ship it",
            "source_excerpt": None,
            "source_timestamp_seconds": None,
            "origin": "generated",
            "due_day": 12,
            "stability": 3.5,
            "difficulty": 5.0,
            "reps": 2,
            "lapses": 0,
            "state": "review",
            "last_review_day": 10,
        },
        {"id": "c2", "question": "", "answer": "broken"},
    ]
    plan = parse_restore_archive(_archive(flashcards=cards))
    assert plan.valid
    assert len(plan.flashcards) == 1
    assert plan.flashcards[0].old_pad_id == "a1111111-0000-0000-0000-000000000001"
    assert any(w.code == "flashcards_skipped" for w in plan.warnings)


class _FakeUpload:
    def __init__(self, data: bytes):
        self._data = data
        self.size = len(data)
        self._pos = 0

    async def read(self, size: int = -1) -> bytes:
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


@pytest.mark.integration
async def test_restore_round_trip_into_fresh_account(integration_session):
    from database.models import PadStore, UserStore
    from database.models.flashcard_model import FlashcardStore, dedupe_key
    from routers.restore_router import restore_archive, restore_preview

    session = integration_session
    source_id, target_id = uuid4(), uuid4()
    for owner_id, folders in ((source_id, ["Work"]), (target_id, ["Perso"])):
        session.add(
            UserStore(
                id=owner_id,
                username=f"restore-{owner_id}",
                email=f"{owner_id}@example.test",
                folders=folders,
            )
        )
    await session.commit()

    doc = PadStore(
        owner_id=source_id,
        display_name="Plan",
        pad_type="document",
        data={"content": "# Plan", "format": "markdown"},
        folder="Work/Ideas",
        tags=["work"],
        sharing_policy="public",
        whitelist=[target_id],
    )
    trashed = PadStore(
        owner_id=source_id,
        display_name="Old",
        pad_type="kanban",
        data={"columns": [{"id": "todo"}]},
        deleted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    session.add_all([doc, trashed])
    await session.commit()
    card = FlashcardStore(
        owner_id=source_id,
        pad_id=doc.id,
        pad_title="Plan",
        question="What is the plan?",
        answer="Ship it",
        origin="generated",
        dedupe_key=dedupe_key("What is the plan?", doc.id),
        due_day=12,
        stability=3.5,
        difficulty=5.0,
        reps=2,
        state="review",
        last_review_day=10,
    )
    session.add(card)
    await session.commit()

    source_user = await UserStore.get_by_id(session, source_id)
    pads = (
        await session.execute(select(PadStore).where(PadStore.owner_id == source_id))
    ).scalars().all()
    cards = (
        await session.execute(
            select(FlashcardStore).where(FlashcardStore.owner_id == source_id)
        )
    ).scalars().all()
    archive = build_export_zip(pads, user=source_user, flashcards=cards)
    target = SimpleNamespace(id=target_id)

    # Dry-run first: valid, and writes nothing.
    preview = await restore_preview(_FakeUpload(archive), target, session)
    assert preview["valid"]
    assert preview["counts"] == {
        "pads": 2,
        "active_pads": 1,
        "trashed_pads": 1,
        "flashcards": 1,
        "folders": 1,
    }
    count = (
        await session.execute(
            select(func.count()).select_from(PadStore).where(PadStore.owner_id == target_id)
        )
    ).scalar_one()
    assert count == 0

    report = await restore_archive(_FakeUpload(archive), True, True, target, session)
    assert report["restored_pads"] == 2
    assert report["restored_trashed_pads"] == 1
    assert report["flashcards_created"] == 1
    assert set(report["folders_added"]) == {"Work", "Work/Ideas"}

    restored = (
        await session.execute(select(PadStore).where(PadStore.owner_id == target_id))
    ).scalars().all()
    assert len(restored) == 2
    # Fresh ids, importer as owner, sharing never restored, data verbatim.
    assert {str(p.id) for p in restored}.isdisjoint({str(doc.id), str(trashed.id)})
    restored_doc = next(p for p in restored if p.display_name == "Plan")
    assert restored_doc.data == {"content": "# Plan", "format": "markdown"}
    assert restored_doc.sharing_policy == "private"
    assert not restored_doc.whitelist
    assert restored_doc.deleted_at is None
    restored_old = next(p for p in restored if p.display_name == "Old")
    assert restored_old.deleted_at is not None
    assert report["id_map"][str(doc.id)] == str(restored_doc.id)

    restored_cards = (
        await session.execute(
            select(FlashcardStore).where(FlashcardStore.owner_id == target_id)
        )
    ).scalars().all()
    assert len(restored_cards) == 1
    assert restored_cards[0].pad_id == restored_doc.id
    assert restored_cards[0].due_day == 12

    target_user = await UserStore.get_by_id(session, target_id)
    assert set(target_user.folders) == {"Perso", "Work", "Work/Ideas"}

    # Restoring again creates copies (never overwrites) and dedupes cards.
    report2 = await restore_archive(_FakeUpload(archive), True, True, target, session)
    assert report2["restored_pads"] == 2
    assert report2["name_collisions"] == 1
    assert report2["flashcards_created"] == 0
    assert report2["flashcards_skipped_duplicates"] == 1
    total = (
        await session.execute(
            select(func.count()).select_from(PadStore).where(PadStore.owner_id == target_id)
        )
    ).scalar_one()
    assert total == 4

    # Corrupt archive: clean 422, zero writes.
    with pytest.raises(HTTPException) as error:
        await restore_archive(_FakeUpload(b"not a zip"), True, True, target, session)
    assert error.value.status_code == 422
    total = (
        await session.execute(
            select(func.count()).select_from(PadStore).where(PadStore.owner_id == target_id)
        )
    ).scalar_one()
    assert total == 4
    assert UUID(report["id_map"][str(doc.id)]) == restored_doc.id
