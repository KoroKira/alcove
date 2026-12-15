"""Obsidian sync API (#64 lot 1): manifest / pull / push, no silent overwrite."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import application.obsidian_sync as sync_module
from api.v1.router import get_obsidian_sync_service, require_v1_auth, v1_router
from application.errors import ConflictError, ResourceNotFoundError, ValidationError
from application.obsidian_sync import (
    ObsidianSyncService,
    build_manifest,
    content_hash,
    markdown_of,
    vault_path,
)
from application.principal import Principal

USER_ID = uuid4()
UPDATED = datetime(2026, 12, 15, 8, 45, tzinfo=timezone.utc)


def make_pad(**overrides):
    base = dict(
        id=uuid4(),
        owner_id=USER_ID,
        display_name="Launch notes",
        folder="Projects/Launch",
        tags=["launch"],
        pad_type="document",
        sharing_policy="private",
        deleted_at=None,
        updated_at=UPDATED,
        data={"content": "# Launch\n\nSee [[Roadmap]].", "format": "markdown"},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeSession:
    """Returns queued row lists, one per execute() call."""

    def __init__(self, *results):
        self._results = list(results)

    async def execute(self, _stmt):
        return FakeResult(self._results.pop(0))


class FakeWrites:
    def __init__(self):
        self.calls = []

    async def update_data(self, principal, pad_id, data, expected_updated_at):
        self.calls.append((principal, pad_id, data, expected_updated_at))
        return {"ok": True, "pad_id": str(pad_id),
                "updated_at": "2026-12-15T09:00:00+00:00"}, False


def principal(scopes=("pads:read", "pads:write")):
    return Principal(id=USER_ID, auth_type="api_token", scopes=frozenset(scopes))


def make_service(monkeypatch, session, writes=None, readable=True):
    monkeypatch.setattr(
        sync_module, "authorize_read", AsyncMock(return_value=readable)
    )
    return ObsidianSyncService(session, writes=writes or FakeWrites())


# --- pure helpers -------------------------------------------------------

def test_content_hash_is_sha256_of_exact_utf8():
    assert content_hash("") == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert content_hash("# Café") != content_hash("# Cafe")


def test_vault_path_uses_folder_and_name():
    assert vault_path(make_pad()) == "Projects/Launch/Launch notes.md"
    assert vault_path(make_pad(folder=None)) == "Launch notes.md"
    assert vault_path(make_pad(display_name="Notes.md")) == (
        "Projects/Launch/Notes.md"
    )


def test_vault_path_can_never_traverse():
    pad = make_pad(display_name="../../etc/passwd", folder="../..")
    path = vault_path(pad)
    assert ".." not in path.split("/")
    assert not path.startswith("/")
    assert path.endswith(".md")


def test_markdown_of_excludes_non_markdown_pads():
    assert markdown_of(make_pad()) == "# Launch\n\nSee [[Roadmap]]."
    assert markdown_of(make_pad(pad_type="kanban")) is None
    assert markdown_of(make_pad(data={"content": "x", "format": "html"})) is None
    assert markdown_of(make_pad(data={"content": 42})) is None
    assert markdown_of(make_pad(data=None)) is None
    # Legacy pads without an explicit format still sync.
    assert markdown_of(make_pad(data={"content": "x"})) == "x"


def test_build_manifest_sorts_and_disambiguates_collisions():
    first = make_pad()
    second = make_pad()
    other = make_pad(display_name="Alpha", folder=None)
    entries = build_manifest([first, second, other])
    assert entries[0]["path"] == "Alpha.md"
    # One colliding pad keeps the plain path, the other gets its own
    # short-id suffix (which one is decided by pad_id order).
    plain, suffixed = entries[1], entries[2]
    assert plain["path"] == "Projects/Launch/Launch notes.md"
    assert suffixed["path"] == (
        f"Projects/Launch/Launch notes ({suffixed['pad_id'][:8]}).md"
    )
    assert {plain["pad_id"], suffixed["pad_id"]} == {str(first.id), str(second.id)}
    assert entries[1]["content_hash"] == content_hash(first.data["content"])
    assert entries[1]["version"] == UPDATED.isoformat()
    assert entries[1]["size_bytes"] == len(first.data["content"].encode())


# --- service ------------------------------------------------------------

def test_manifest_lists_own_syncable_pads(monkeypatch):
    pad = make_pad()
    service = make_service(monkeypatch, FakeSession([pad]))
    manifest = asyncio.run(service.manifest(principal()))
    assert manifest["count"] == 1
    assert manifest["pads"][0]["pad_id"] == str(pad.id)
    assert "content" not in manifest["pads"][0]


def test_pull_returns_verbatim_markdown_with_wikilinks(monkeypatch):
    pad = make_pad()
    service = make_service(monkeypatch, FakeSession([pad]))
    pulled = asyncio.run(service.pull(principal(), pad.id))
    assert pulled["content"] == "# Launch\n\nSee [[Roadmap]]."
    assert pulled["content_hash"] == content_hash(pulled["content"])


def test_pull_hides_unreadable_pad_as_not_found(monkeypatch):
    pad = make_pad(owner_id=uuid4())
    service = make_service(monkeypatch, FakeSession([pad]), readable=False)
    with pytest.raises(ResourceNotFoundError):
        asyncio.run(service.pull(principal(), pad.id))


def test_pull_rejects_non_markdown_pad(monkeypatch):
    pad = make_pad(pad_type="canvas", data={"elements": []})
    service = make_service(monkeypatch, FakeSession([pad]))
    with pytest.raises(ValidationError):
        asyncio.run(service.pull(principal(), pad.id))


def test_push_with_matching_base_hash_writes_through_pad_writes(monkeypatch):
    pad = make_pad(data={"content": "old", "format": "markdown", "video": {"id": 1}})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    result = asyncio.run(service.push(
        principal(), pad.id, content="new [[Link]]",
        base_hash=content_hash("old"),
    ))
    assert result["changed"] is True
    assert result["content_hash"] == content_hash("new [[Link]]")
    assert result["version"] == "2026-12-15T09:00:00+00:00"
    # Optimistic precondition + unrelated data keys preserved.
    _, pad_id, data, expected = writes.calls[0]
    assert (pad_id, expected) == (pad.id, UPDATED)
    assert data == {"content": "new [[Link]]", "format": "markdown",
                    "video": {"id": 1}}


def test_push_conflicts_instead_of_overwriting(monkeypatch):
    pad = make_pad(data={"content": "server moved", "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    with pytest.raises(ConflictError) as error:
        asyncio.run(service.push(
            principal(), pad.id, content="my edit",
            base_hash=content_hash("what I last synced"),
        ))
    assert error.value.status_code == 409
    assert error.value.details["server_content_hash"] == content_hash("server moved")
    assert error.value.details["server_updated_at"] == UPDATED.isoformat()
    assert writes.calls == []  # nothing written


def test_push_identical_content_is_noop_even_with_stale_base(monkeypatch):
    pad = make_pad(data={"content": "same", "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    result = asyncio.run(service.push(
        principal(), pad.id, content="same",
        base_hash=content_hash("older"),
    ))
    assert result["changed"] is False
    assert writes.calls == []


def test_push_rejects_malformed_base_hash_before_reading(monkeypatch):
    service = make_service(monkeypatch, FakeSession())  # execute would explode
    with pytest.raises(ValidationError):
        asyncio.run(service.push(
            principal(), uuid4(), content="x", base_hash="not-a-hash",
        ))


# --- HTTP surface ---------------------------------------------------------

class FakeSyncService:
    def __init__(self):
        self.pad_id = uuid4()

    async def manifest(self, user):
        return {"generated_at": UPDATED.isoformat(), "count": 0, "pads": []}

    async def pull(self, user, pad_id):
        raise ResourceNotFoundError("Pad not found")

    async def push(self, user, pad_id, *, content, base_hash):
        raise ConflictError(
            "The pad changed on the server since base_hash",
            details={"server_content_hash": content_hash("server"),
                     "server_updated_at": UPDATED.isoformat(),
                     "path": "Notes.md"},
        )


def make_client(scopes):
    app = FastAPI()
    app.include_router(v1_router)
    app.dependency_overrides[require_v1_auth] = lambda: principal(scopes)
    app.dependency_overrides[get_obsidian_sync_service] = lambda: FakeSyncService()
    return TestClient(app)


def test_http_manifest_and_scope_enforcement():
    client = make_client(("pads:read",))
    assert client.get("/api/v1/sync/obsidian/manifest").status_code == 200
    denied = client.put(
        f"/api/v1/sync/obsidian/pads/{uuid4()}",
        json={"content": "x", "base_hash": content_hash("old")},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["required_scope"] == "pads:write"

    no_scope = make_client(())
    assert no_scope.get("/api/v1/sync/obsidian/manifest").status_code == 403


def test_http_pull_404_and_push_409_envelopes():
    client = make_client(("pads:read", "pads:write"))
    missing = client.get(f"/api/v1/sync/obsidian/pads/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"

    conflict = client.put(
        f"/api/v1/sync/obsidian/pads/{uuid4()}",
        json={"content": "mine", "base_hash": content_hash("old")},
    )
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert detail["code"] == "conflict"
    assert detail["details"]["server_content_hash"] == content_hash("server")
