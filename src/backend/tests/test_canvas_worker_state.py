"""Worker-held pad state + debounced conditional flush (issue #55).

The canvas worker used to reload and rewrite the whole pad per
realtime message. It now holds the pad in memory, checks a two-field
freshness token per message, and flushes the cache on a debounce
through a conditional Lua write. These tests pin the safety rails
with a fake Redis/DB pair that mirrors Pad.get_by_id/cache semantics:

- diffs apply in memory, cache untouched until flush;
- an external writer (token bump or cache invalidation) forces a
  reload and unflushed diffs are dropped, as the old per-message
  load would have observed;
- a peer flush (canvas_rev bump) makes our flush refuse instead of
  clobbering, and the next diff reloads and converges;
- save/stop flush first; non-graceful stop persists nothing;
- malformed diffs still go through enforce_pad_data and are dropped.
"""

import asyncio
import copy
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest import mock
from uuid import uuid4

from workers import canvas_worker
from workers.canvas_worker import CanvasWorker

PAD_ID = uuid4()
T0 = datetime(2026, 12, 16, 5, 0, 0)


def el(id_, version=1, nonce=100, index=None, x=0.0):
    return {
        "id": id_,
        "type": "rectangle",
        "x": x,
        "version": version,
        "versionNonce": nonce,
        "index": index if index is not None else f"a{id_}",
        "isDeleted": False,
    }


class FakeRedis:
    """Hash store + the conditional-flush Lua semantics, in Python."""

    def __init__(self):
        self.hashes = {}
        self.log = []
        self.eval_hook = None

    async def hmget(self, key, *fields):
        h = self.hashes.get(key, {})
        return [h.get(f) for f in fields]

    async def hsetnx(self, key, field, value):
        h = self.hashes.setdefault(key, {})
        if field in h:
            return 0
        h[field] = value
        return 1

    async def eval(self, script, numkeys, key, token, rev, expiry, *pairs):
        if self.eval_hook is not None:
            hook, self.eval_hook = self.eval_hook, None
            hook()
        h = self.hashes.get(key, {})
        if h.get("updated_at") != token or h.get("canvas_rev", "") != rev:
            self.log.append("flush-refused")
            return 0
        mapping = dict(zip(pairs[::2], pairs[1::2]))
        h.update(mapping)
        h["canvas_rev"] = str(int(rev or 0) + 1)
        self.hashes[key] = h
        self.log.append("flush")
        return 1

    async def delete(self, key):
        self.hashes.pop(key, None)
        return 1


class FakePad:
    """DB row + cache behaviour mirroring domain.pad.Pad."""

    CACHE_EXPIRY = 3600
    db = {}
    redis = None
    log = []
    loads = 0

    def __init__(self, data, updated_at=T0):
        self.id = PAD_ID
        self.pad_type = "canvas"
        self.data = data
        self.updated_at = updated_at
        self.worker_id = "worker-1"
        self.display_name = "Pad"

    @classmethod
    async def get_by_id(cls, session, pad_id):
        cls.loads += 1
        row = cls.db.get(pad_id)
        if row is None:
            return None
        cached = cls.redis.hashes.get(f"pad:{pad_id}")
        if cached and cached.get("updated_at") == row.updated_at.isoformat():
            pad = FakePad(json.loads(cached["data"]), row.updated_at)
            pad.worker_id = cached.get("worker_id") or None
            return pad
        pad = FakePad(copy.deepcopy(row.data), row.updated_at)
        await pad.cache()
        return pad

    def cache_mapping(self):
        return {
            "id": str(self.id),
            "data": json.dumps(self.data, separators=(",", ":")),
            "updated_at": self.updated_at.isoformat(),
            "worker_id": self.worker_id or "",
            "pad_type": self.pad_type,
        }

    async def cache(self):
        # hset semantics: unrelated fields (canvas_rev) survive.
        self.redis.hashes.setdefault(f"pad:{self.id}", {}).update(self.cache_mapping())

    async def save(self, session):
        self.log.append("save")
        self.updated_at = self.updated_at + timedelta(seconds=1)
        row = self.db[self.id]
        row.data = copy.deepcopy(self.data)
        row.updated_at = self.updated_at
        await self.cache()


@asynccontextmanager
async def fake_session():
    yield object()


def make_worker(redis):
    worker = CanvasWorker()
    worker._redis = redis
    return worker


def setup_pad(redis, elements=None):
    FakePad.db = {PAD_ID: FakePad({
        "elements": elements if elements is not None else [el("a"), el("b", index="ab")],
        "files": {},
        "appState": {},
    })}
    FakePad.redis = redis
    FakePad.log = redis.log
    FakePad.loads = 0
    redis.hashes = {}
    # Seed the cache like a previous get_by_id would have.
    row = FakePad.db[PAD_ID]
    redis.hashes[f"pad:{PAD_ID}"] = row.cache_mapping()


def run(coro_fn):
    async def main():
        redis = FakeRedis()
        setup_pad(redis)
        with mock.patch.object(canvas_worker, "Pad", FakePad), \
                mock.patch.object(canvas_worker, "async_session", fake_session):
            await coro_fn(redis)
    asyncio.run(main())


def cached_elements(redis):
    return json.loads(redis.hashes[f"pad:{PAD_ID}"]["data"])["elements"]


def test_diffs_apply_in_memory_until_flush():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=3, x=6.0)]})
        # One load total, cache still holds the pre-diff scene.
        assert FakePad.loads == 1
        assert cached_elements(redis)[0]["x"] == 0.0
        assert await worker.flush_pad(PAD_ID) is True
        assert cached_elements(redis)[0]["x"] == 6.0
        assert redis.hashes[f"pad:{PAD_ID}"]["canvas_rev"] == "1"
        # Clean flush is a no-op (no rev bump).
        assert await worker.flush_pad(PAD_ID) is True
        assert redis.hashes[f"pad:{PAD_ID}"]["canvas_rev"] == "1"
    run(scenario)


def test_debounce_timer_flushes_without_explicit_call():
    async def scenario(redis):
        worker = make_worker(redis)
        with mock.patch.object(canvas_worker, "FLUSH_DEBOUNCE_SECONDS", 0.01):
            await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
            await asyncio.sleep(0.1)
        assert cached_elements(redis)[0]["x"] == 5.0
    run(scenario)


def test_external_write_forces_reload_and_drops_unflushed():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        # External REST write: DB + cache move to a new updated_at.
        row = FakePad.db[PAD_ID]
        row.data = {"elements": [el("a", version=2, x=50.0), el("b", index="ab")],
                    "files": {}, "appState": {}}
        row.updated_at = T0 + timedelta(seconds=10)
        redis.hashes[f"pad:{PAD_ID}"] = row.cache_mapping()
        await worker.handle_scene_update(PAD_ID, {"elements": [el("b", version=2, index="ab", x=7.0)]})
        assert FakePad.loads == 2
        await worker.flush_pad(PAD_ID)
        elements = {e["id"]: e for e in cached_elements(redis)}
        assert elements["a"]["x"] == 50.0  # external version kept
        assert elements["b"]["x"] == 7.0   # new diff applied on top
    run(scenario)


def test_cache_invalidation_forces_reload():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        await redis.delete(f"pad:{PAD_ID}")  # rename/sharing invalidation
        await worker.handle_scene_update(PAD_ID, {"elements": [el("b", version=2, index="ab", x=7.0)]})
        assert FakePad.loads == 2
        await worker.flush_pad(PAD_ID)
        elements = {e["id"]: e for e in cached_elements(redis)}
        assert elements["b"]["x"] == 7.0
    run(scenario)


def test_peer_flush_refuses_ours_then_converges():
    async def scenario(redis):
        # Two processes consuming the same stream apply the same diffs.
        worker1, worker2 = make_worker(redis), make_worker(redis)
        diff = {"elements": [el("a", version=2, x=5.0)]}
        await worker1.handle_scene_update(PAD_ID, diff)
        await worker2.handle_scene_update(PAD_ID, diff)
        assert await worker1.flush_pad(PAD_ID) is True
        # Worker2's token is now stale: its flush must refuse, not clobber.
        assert await worker2.flush_pad(PAD_ID) is True  # stale != error
        assert "flush-refused" in redis.log
        assert PAD_ID not in worker2._states
        # Next diff reloads worker2 from the flushed cache and converges.
        await worker2.handle_scene_update(PAD_ID, {"elements": [el("b", version=2, index="ab", x=7.0)]})
        await worker2.flush_pad(PAD_ID)
        elements = {e["id"]: e for e in cached_elements(redis)}
        assert elements["a"]["x"] == 5.0 and elements["b"]["x"] == 7.0
    run(scenario)


def test_diff_during_flush_stays_dirty():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        state = worker._states[PAD_ID]
        # Simulate a diff landing while the flush eval is in flight.
        redis.eval_hook = lambda: worker._mark_dirty(PAD_ID, state)
        await worker.flush_pad(PAD_ID)
        assert state.dirty is True
        await worker.flush_pad(PAD_ID)
        assert state.dirty is False
    run(scenario)


def test_save_flushes_first_and_resyncs_token():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        assert await worker.save_pad(PAD_ID) is True
        assert redis.log.index("flush") < redis.log.index("save")
        assert FakePad.db[PAD_ID].data["elements"][0]["x"] == 5.0
        # Own save must not look like an external write next message.
        loads = FakePad.loads
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=3, x=6.0)]})
        assert FakePad.loads == loads
    run(scenario)


def test_new_element_fallback_rebuilds_index():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("c", index="ac", x=1.0)]})
        state = worker._states[PAD_ID]
        assert state.index is not None
        assert [e["id"] for e in state.pad.data["elements"]] == ["a", "b", "c"]
        await worker.flush_pad(PAD_ID)
        assert [e["id"] for e in cached_elements(redis)] == ["a", "b", "c"]
    run(scenario)


def test_malformed_diff_rejected_and_state_untouched():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        await worker.flush_pad(PAD_ID)
        await worker.handle_scene_update(PAD_ID, {"elements": "not-a-list"})
        state = worker._states[PAD_ID]
        assert state.dirty is False
        assert state.pad.data["elements"][0]["x"] == 5.0
    run(scenario)


def test_appstate_update_debounced():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_appstate_update(PAD_ID, "user-1", {"appState": {"scrollX": 10}})
        assert json.loads(redis.hashes[f"pad:{PAD_ID}"]["data"])["appState"] == {}
        await worker.flush_pad(PAD_ID)
        data = json.loads(redis.hashes[f"pad:{PAD_ID}"]["data"])
        assert data["appState"] == {"user-1": {"scrollX": 10}}
    run(scenario)


def test_stop_graceful_flushes_and_saves_nongraceful_drops():
    async def scenario(redis):
        worker = make_worker(redis)
        await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2, x=5.0)]})
        await worker.stop_processing_pad(PAD_ID, graceful=True)
        assert PAD_ID not in worker._states
        assert FakePad.db[PAD_ID].data["elements"][0]["x"] == 5.0

        worker2 = make_worker(redis)
        await worker2.handle_scene_update(PAD_ID, {"elements": [el("a", version=3, x=9.0)]})
        await worker2.stop_processing_pad(PAD_ID, graceful=False)
        assert PAD_ID not in worker2._states
        # Nothing persisted: DB and cache still hold x=5.
        assert FakePad.db[PAD_ID].data["elements"][0]["x"] == 5.0
        assert cached_elements(redis)[0]["x"] == 5.0
    run(scenario)


def test_save_drops_inactive_pad_without_sync_or_snapshot():
    async def scenario(redis):
        worker = make_worker(redis)
        worker._sync_to_local = mock.AsyncMock()
        worker._maybe_snapshot = mock.AsyncMock()
        for already_trashed in (False, True):
            await worker.handle_scene_update(PAD_ID, {"elements": [el("a", version=2)]})
            assert PAD_ID in worker._states
            if already_trashed:
                del FakePad.db[PAD_ID]
            with mock.patch.object(FakePad, "save", side_effect=canvas_worker.PadNoLongerActive) as save:
                assert await worker.save_pad(PAD_ID) is False
                assert save.await_count == (0 if already_trashed else 1)
            assert PAD_ID not in worker._states
            worker._sync_to_local.assert_not_awaited()
            worker._maybe_snapshot.assert_not_awaited()
    run(scenario)
