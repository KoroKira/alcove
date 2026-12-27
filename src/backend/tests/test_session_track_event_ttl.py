import json

import pytest

from domain.session import Session


KEY = "session:s"
MONTH = 30 * 86400
LOGIN = {
    "access_token": "access",
    "refresh_token": "refresh",
    "expires_in": 300,
    "refresh_expires_in": MONTH,
}


class FakeRedis:
    def __init__(self):
        self.now_ms = 0
        self.entries = {}

    async def set(self, key, value, *, px=None, xx=False):
        if xx and await self.get(key) is None:
            return None
        deadline = None if px is None else self.now_ms + px
        self.entries[key] = (value, deadline)
        return True

    async def setex(self, key, seconds, value):
        return await self.set(key, value, px=seconds * 1000)

    async def get(self, key):
        value, deadline = self.entries.get(key, (None, None))
        if deadline is not None and deadline <= self.now_ms:
            await self.delete(key)
            return None
        return value

    async def pttl(self, key):
        if await self.get(key) is None:
            return -2
        deadline = self.entries[key][1]
        return -1 if deadline is None else deadline - self.now_ms

    async def delete(self, key):
        return int(self.entries.pop(key, None) is not None)


@pytest.fixture
def session():
    return Session(FakeRedis(), {})


async def test_login_preserves_refresh_ttl_and_tokens(session):
    assert await session.set("s", LOGIN, MONTH)
    assert await session.track_event("s", "login")
    assert await session.redis_client.pttl(KEY) == MONTH * 1000
    data = await session.get("s")
    assert data.pop("events")[0]["type"] == "login"
    assert data == LOGIN


async def test_idle_after_access_expiry(session):
    assert await session.set("s", LOGIN, MONTH)
    assert await session.track_event("s", "login")
    session.redis_client.now_ms += 301_000
    assert (await session.get("s"))["refresh_token"] == "refresh"


async def test_short_remaining_ttl_is_not_extended(session):
    redis = session.redis_client
    assert await session.set("s", LOGIN, MONTH)
    redis.now_ms = MONTH * 1000 - 119_501
    assert await session.track_event("s", "login")
    assert await redis.pttl(KEY) == 119_501
    redis.now_ms += 119_501
    assert await session.get("s") is None


@pytest.mark.parametrize("before_read", [True, False])
async def test_revocation_during_pttl(session, monkeypatch, before_read):
    redis = session.redis_client
    assert await session.set("s", LOGIN, MONTH)
    pttl = redis.pttl

    async def revoke(key):
        if before_read:
            await redis.delete(key)
        remaining = await pttl(key)
        if not before_read:
            await redis.delete(key)
        return remaining

    monkeypatch.setattr(redis, "pttl", revoke)
    assert await session.track_event("s", "login") is False
    assert await session.get("s") is None


async def test_logout_then_delete(session):
    assert await session.set("s", LOGIN, MONTH)
    assert await session.track_event("s", "logout")
    assert await session.delete("s")
    assert await session.get("s") is None


async def test_dev_session(session):
    assert await session.set("s", {"dev_session": True}, MONTH)
    assert await session.track_event("s", "login")
    assert await session.redis_client.pttl(KEY) == MONTH * 1000


@pytest.mark.parametrize("data, seconds", [
    (LOGIN, MONTH), ({"expires_in": 300}, 300), ({"dev_session": True}, 3600),
])
@pytest.mark.parametrize("pttl_error", [False, True])
async def test_fallback(session, monkeypatch, data, seconds, pttl_error):
    redis = session.redis_client
    await redis.set(KEY, json.dumps(data))
    pttl = redis.pttl

    async def unavailable(key):
        raise ConnectionError

    if pttl_error:
        monkeypatch.setattr(redis, "pttl", unavailable)
    assert await session.track_event("s", "login")
    assert await pttl(KEY) == seconds * 1000


async def test_missing_session(session):
    assert await session.track_event("s", "login") is False
    assert await session.get("s") is None
