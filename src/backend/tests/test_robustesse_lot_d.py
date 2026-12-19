"""Lot D robustness: streaming export/restore admission, cover waits,
WebSocket bounds.

1. Export ZIP streams pad/flashcard batches to a temp file on the
   data volume (archive format byte-identical), one at a time (429);
   restore (preview included) is single-slot too (429).
2. Covers: acquiring the per-pad lock / fetch+render semaphore times
   out after 2 s, the DB transaction is rolled back before any wait,
   and the in-process negative cache / pad locks are purged by TTL.
3. WebSockets: short DB sessions (see test_ws_session_isolation),
   canvas worker stops on last client, per-user socket cap +
   connection rate limit, 2 MiB max frame.
"""

import asyncio
import base64
import io
import json
import os
import stat
import time
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException


def _pad(pid, name="Note", pad_type="document", data=None, **extra):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    fields = dict(
        id=pid,
        display_name=name,
        pad_type=pad_type,
        data=data if data is not None else {"content": "# hi"},
        folder=None,
        tags=[],
        theme=None,
        is_scratch=False,
        sharing_policy="private",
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
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    return SimpleNamespace(
        id="u1111111-0000-0000-0000-000000000001",
        username="demo",
        email="demo@example.org",
        name="Demo",
        folders=["Work"],
        open_pads=[],
        last_selected_pad=None,
        created_at=now,
        updated_at=now,
    )


# ── 1. Export streaming, identical format ────────────────────────────

def test_streaming_writer_matches_in_memory_archive_byte_for_byte():
    from application.pad_exports import (
        ExportArchiveWriter,
        build_pad_export_files,
    )

    png = b"\x89PNG\r\n\x1a\nfake"
    data_uri = "data:image/png;base64," + base64.b64encode(png).decode()
    pads = [
        _pad("a1111111-0000-0000-0000-000000000001", "Doc",
             data={"content": "héllo", "attachments": [
                 {"name": "pic.png", "url": data_uri},
                 {"name": "remote.pdf", "url": "https://example.org/a.pdf"},
             ]}),
        _pad("a2222222-0000-0000-0000-000000000002", "Sketch", "canvas",
             {"elements": [{"id": "s1"}]}),
        _pad("a3333333-0000-0000-0000-000000000003", "Old",
             data={"content": "gone"},
             deleted_at=datetime(2026, 12, 1, tzinfo=timezone.utc)),
    ]
    cards = [
        {"id": "c1", "question": "hé ?", "answer": "oui", "due_day": 3},
        {"id": "c2", "question": "q2", "answer": None, "due_day": 4},
    ]
    exported_at = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

    expected = build_pad_export_files(
        pads, user=_user(), exported_at=exported_at, flashcards=cards
    )

    buf = io.BytesIO()
    writer = ExportArchiveWriter(
        buf, user=_user(), exported_at=exported_at
    )
    # Batches, as the router feeds them: pads 2+1, cards 1+1.
    writer.add_pads(pads[:2])
    writer.add_pads(pads[2:])
    writer.begin_flashcards()
    writer.add_flashcard_rows(cards[:1])
    writer.add_flashcard_rows(cards[1:])
    writer.finish()

    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        assert zf.namelist() == [path for path, _ in expected]
        for path, content in expected:
            want = content.encode() if isinstance(content, str) else content
            assert zf.read(path) == want, path


def test_streaming_writer_empty_flashcards_and_no_flashcards():
    from application.pad_exports import (
        ExportArchiveWriter,
        build_pad_export_files,
    )

    exported_at = datetime(2026, 12, 19, tzinfo=timezone.utc)
    pads = [_pad("a1111111-0000-0000-0000-000000000001")]

    for cards in ([], None):
        expected = build_pad_export_files(
            pads, exported_at=exported_at, flashcards=cards
        )
        buf = io.BytesIO()
        writer = ExportArchiveWriter(buf, exported_at=exported_at)
        writer.add_pads(pads)
        if cards is not None:
            writer.begin_flashcards()
        writer.finish()
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            assert zf.namelist() == [path for path, _ in expected]
            for path, content in expected:
                want = content.encode() if isinstance(content, str) else content
                assert zf.read(path) == want, path


def test_single_slot_gate():
    from services.heavy_ops import SingleSlotGate

    gate = SingleSlotGate("test")
    assert gate.try_acquire() is True
    assert gate.try_acquire() is False
    assert gate.held is True
    gate.release()
    assert gate.try_acquire() is True
    gate.release()


async def test_export_second_caller_gets_429():
    from routers import pad_router

    assert pad_router._export_gate.try_acquire() is True
    try:
        with pytest.raises(HTTPException) as busy:
            await pad_router.export_all_zip(
                user=SimpleNamespace(id=uuid4()), session=SimpleNamespace()
            )
        assert busy.value.status_code == 429
        assert busy.value.headers["Retry-After"] == "60"
    finally:
        pad_router._export_gate.release()


async def test_restore_and_preview_second_caller_gets_429():
    from routers import restore_router

    assert restore_router._restore_gate.try_acquire() is True
    try:
        for call in (
            restore_router.restore_preview,
            restore_router.restore_archive,
        ):
            with pytest.raises(HTTPException) as busy:
                await call(
                    file=SimpleNamespace(),
                    user=SimpleNamespace(id=uuid4()),
                    session=SimpleNamespace(),
                )
            assert busy.value.status_code == 429
            assert busy.value.headers["Retry-After"] == "60"
    finally:
        restore_router._restore_gate.release()


def test_export_tempfile_on_data_volume_0600(tmp_path, monkeypatch):
    from routers.pad_router import _export_tempfile

    monkeypatch.setenv("ALCOVE_EXPORT_TMP_DIR", str(tmp_path / "exports"))
    handle, path = _export_tempfile()
    try:
        assert os.path.dirname(path) == str(tmp_path / "exports")
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    finally:
        handle.close()
        os.unlink(path)


@pytest.mark.integration
async def test_export_endpoint_streams_batches_and_cleans_up(
    integration_session, tmp_path, monkeypatch
):
    """Real DB: batched export, identical entries, temp+slot released."""
    from database.models.flashcard_model import FlashcardStore, dedupe_key
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from routers import pad_router

    monkeypatch.setenv("ALCOVE_EXPORT_TMP_DIR", str(tmp_path))
    monkeypatch.setattr(pad_router, "EXPORT_BATCH_SIZE", 2)

    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner = uuid4()
    suffix = uuid4().hex[:8]
    integration_session.add(UserStore(
        id=owner, username=f"exp-{suffix}",
        email=f"exp-{suffix}@example.test",
    ))
    ws = uuid4()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"EXP {suffix}", owner_id=owner, is_default=True,
    ))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        workspace_id=ws, user_id=owner, role="owner",
    ))
    await integration_session.flush()
    pad_ids = []
    for index in range(5):
        pid = uuid4()
        pad_ids.append(pid)
        integration_session.add(PadStore(
            id=pid, owner_id=owner, display_name=f"exp {index} {suffix}",
            data={"content": f"body {index}"}, sharing_policy="private",
            whitelist=[], pad_type="document", tags=[], workspace_id=ws,
        ))
    await integration_session.flush()
    integration_session.add(FlashcardStore(
        owner_id=owner, pad_id=pad_ids[0], pad_title="exp 0",
        question="q?", answer="a", origin="manual",
        dedupe_key=dedupe_key("q?", pad_ids[0]), due_day=1,
    ))
    await integration_session.commit()

    response = await pad_router.export_all_zip(
        user=SimpleNamespace(id=owner), session=integration_session
    )
    assert response.media_type == "application/zip"
    chunks = [chunk async for chunk in response.body_iterator]
    archive = b"".join(
        chunk if isinstance(chunk, bytes) else chunk.encode()
        for chunk in chunks
    )
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
        cards = json.loads(zf.read("flashcards.json"))
    assert manifest["counts"]["pads"] == 5
    assert manifest["counts"]["flashcards"] == 1
    assert cards["cards"][0]["question"] == "q?"
    assert sum(1 for name in names if name.endswith(".pad.json")) == 5
    # Temp file unlinked and slot released once the download ended.
    assert list(tmp_path.iterdir()) == []
    assert pad_router._export_gate.held is False


# ── 2. Covers: acquisition timeout, rollback, TTL purge ─────────────

class _CoverSession:
    def __init__(self, events):
        self.events = events

    async def get(self, model, pad_id):
        self.events.append("get")
        return None

    def add(self, row):
        self.events.append("add")

    async def commit(self):
        self.events.append("commit")

    async def rollback(self):
        self.events.append("rollback")


def _cover_setup(monkeypatch, timeout=0.05):
    import services.pad_cover as pad_cover

    monkeypatch.setattr(pad_cover, "_ACQUIRE_TIMEOUT", timeout)
    monkeypatch.setattr(pad_cover, "_pad_locks", {})
    monkeypatch.setattr(pad_cover, "_pad_lock_refs", {})
    monkeypatch.setattr(pad_cover, "_negative_cache", {})
    return pad_cover


def test_cover_acquire_timeout_is_two_seconds():
    import services.pad_cover as pad_cover

    assert pad_cover._ACQUIRE_TIMEOUT == 2.0


async def test_cover_semaphore_timeout_rolls_back_and_does_not_negative_cache(
    monkeypatch,
):
    pad_cover = _cover_setup(monkeypatch)
    # Both fetch+render slots busy for longer than the timeout.
    monkeypatch.setattr(pad_cover, "_cover_semaphore", asyncio.Semaphore(0))
    fetches = []

    async def fake_fetch(source_url):
        fetches.append(source_url)
        return b"%PDF-fake"

    monkeypatch.setattr(pad_cover, "_fetch_source_pdf", fake_fetch)
    events = []
    started = time.monotonic()
    with pytest.raises(pad_cover.CoverBusy):
        await pad_cover.get_or_create_cover(
            _CoverSession(events), uuid4(),
            "https://files.example.test/a.pdf", ["../media/page0.jpg"],
        )
    elapsed = time.monotonic() - started
    assert elapsed < 1.0  # gave up at the acquire timeout, not 60 s
    assert fetches == []
    # Busy is not a failure: nothing negatively cached.
    assert pad_cover._negative_cache == {}
    # Transaction rolled back before waiting (twice: initial check
    # and under-lock re-check), never committed.
    assert events.count("rollback") >= 2
    assert "commit" not in events
    # Per-pad lock cleaned up, not leaked for the process life.
    assert pad_cover._pad_locks == {}


async def test_cover_pad_lock_timeout(monkeypatch):
    pad_cover = _cover_setup(monkeypatch)
    monkeypatch.setattr(pad_cover, "_cover_semaphore", asyncio.Semaphore(2))
    pad_id = uuid4()
    held = asyncio.Lock()
    await held.acquire()
    pad_cover._pad_locks[pad_id] = held
    pad_cover._pad_lock_refs[pad_id] = 1
    events = []
    started = time.monotonic()
    with pytest.raises(pad_cover.CoverBusy):
        await pad_cover.get_or_create_cover(
            _CoverSession(events), pad_id,
            "https://files.example.test/a.pdf", ["../media/page0.jpg"],
        )
    assert time.monotonic() - started < 1.0
    assert "rollback" in events
    held.release()


def test_cover_purge_expired_negative_and_idle_locks(monkeypatch):
    pad_cover = _cover_setup(monkeypatch)
    now = time.monotonic()
    pad_cover._negative_cache[(uuid4(), "old")] = now - 1
    pad_cover._negative_cache[(uuid4(), "fresh")] = now + 3600
    idle = uuid4()
    pad_cover._pad_locks[idle] = asyncio.Lock()
    pad_cover._pad_lock_refs[idle] = 0
    pad_cover._purge_expired(now)
    assert [fp for _pid, fp in pad_cover._negative_cache] == ["fresh"]
    assert idle not in pad_cover._pad_locks


def test_cover_negative_cache_is_capped(monkeypatch):
    pad_cover = _cover_setup(monkeypatch)
    monkeypatch.setattr(pad_cover, "_NEGATIVE_CACHE_MAX", 3)
    now = time.monotonic()
    for index in range(6):
        pad_cover._negative_cache[(uuid4(), f"fp{index}")] = now + index
    pad_cover._purge_expired(now)
    assert len(pad_cover._negative_cache) == 3
    # Earliest-expiring evicted first.
    assert {fp for _pid, fp in pad_cover._negative_cache} == {
        "fp3", "fp4", "fp5",
    }


# ── 3. WebSocket bounds ──────────────────────────────────────────────

def test_ws_max_message_is_two_mib_and_uvicorn_enforces_it():
    from routers import ws_router

    assert ws_router.WS_MAX_MESSAGE_BYTES == 2 * 1024 * 1024
    startup = os.path.join(
        os.path.dirname(__file__), "..", "..", "..", "scripts", "startup.sh"
    )
    with open(startup) as handle:
        assert "--ws-max-size" in handle.read()


async def test_ws_oversized_frame_rejected(monkeypatch):
    from routers import ws_router

    monkeypatch.setattr(ws_router, "WS_MAX_MESSAGE_BYTES", 16)
    accepted = await ws_router._handle_received_data(
        json.dumps({"type": "pointer_update", "data": {"x": "y" * 64}}),
        uuid4(), SimpleNamespace(id=uuid4()), SimpleNamespace(),
        "stream", "connection",
    )
    assert accepted is False


def test_ws_cap_per_user(monkeypatch):
    from routers import ws_router

    monkeypatch.setattr(ws_router, "WS_MAX_PER_USER", 2)
    monkeypatch.setattr(ws_router, "_ws_per_user", {})
    user_id = uuid4()
    assert ws_router._try_register_ws(user_id) is True
    assert ws_router._try_register_ws(user_id) is True
    assert ws_router._try_register_ws(user_id) is False
    # Another user is unaffected.
    assert ws_router._try_register_ws(uuid4()) is True
    ws_router._unregister_ws(user_id)
    assert ws_router._try_register_ws(user_id) is True


def test_ws_connection_rate_limit_per_user(monkeypatch):
    from routers import ws_router
    from services.rate_limit import TokenBucket

    monkeypatch.setattr(
        ws_router, "_ws_connect_bucket",
        TokenBucket(burst=2, per_minute=2),
    )
    user_id = uuid4()
    assert ws_router._ws_connect_allowed(user_id) is True
    assert ws_router._ws_connect_allowed(user_id) is True
    assert ws_router._ws_connect_allowed(user_id) is False
    assert ws_router._ws_connect_allowed(uuid4()) is True


async def test_canvas_worker_stops_on_last_client(monkeypatch):
    from routers import ws_router
    from unittest.mock import AsyncMock

    calls = []

    class FakeWorker:
        async def start_processing_pad(self, pad_id):
            calls.append(("start", pad_id))

        async def stop_processing_pad(self, pad_id, graceful=True):
            calls.append(("stop", pad_id, graceful))

    monkeypatch.setattr(
        ws_router.CanvasWorker, "get_instance",
        AsyncMock(return_value=FakeWorker()),
    )
    monkeypatch.setattr(ws_router, "_pad_clients", {})
    pad_id = uuid4()

    await ws_router._join_pad(pad_id, "canvas")
    await ws_router._join_pad(pad_id, "canvas")
    assert calls == [("start", pad_id)]  # started once

    assert await ws_router._leave_pad(pad_id) is False
    assert calls == [("start", pad_id)]  # one client remains: no stop

    assert await ws_router._leave_pad(pad_id) is True
    assert calls == [("start", pad_id), ("stop", pad_id, True)]
    assert pad_id not in ws_router._pad_clients

    # Rejoin after stop starts it again.
    await ws_router._join_pad(pad_id, "canvas")
    assert calls[-1] == ("start", pad_id)
    await ws_router._leave_pad(pad_id)


async def test_non_canvas_pad_never_starts_worker(monkeypatch):
    from routers import ws_router
    from unittest.mock import AsyncMock

    get_instance = AsyncMock()
    monkeypatch.setattr(ws_router.CanvasWorker, "get_instance", get_instance)
    monkeypatch.setattr(ws_router, "_pad_clients", {})
    pad_id = uuid4()
    await ws_router._join_pad(pad_id, "document")
    assert await ws_router._leave_pad(pad_id) is True
    get_instance.assert_not_awaited()
    assert pad_id not in ws_router._pad_clients
