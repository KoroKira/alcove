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


class FakeStream:
    """Async-iterable stand-in for session.stream() (manifest)."""

    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    async def close(self):
        pass

    def __aiter__(self):
        async def gen():
            for row in self._rows:
                yield row

        return gen()


class FakeSession:
    """Returns queued row lists, one per execute()/stream() call."""

    def __init__(self, *results):
        self._results = list(results)

    async def execute(self, _stmt):
        return FakeResult(self._results.pop(0))

    async def stream(self, _stmt):
        return FakeStream(self._results.pop(0))

    def expunge_all(self):
        pass


class FakeWrites:
    def __init__(self):
        self.calls = []

    async def update_data(self, principal, pad_id, data, expected_updated_at, **kwargs):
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
        return {
            "generated_at": UPDATED.isoformat(),
            "count": 1,
            "pads": [{
                "pad_id": str(self.pad_id),
                "path": "Notes.md",
                "display_name": "Notes",
                "folder": None,
                "tags": [],
                "content_hash": content_hash("server"),
                "version": UPDATED.isoformat(),
                "updated_at": UPDATED.isoformat(),
                "size_bytes": 6,
                "attachments": [{
                    "name": "photo.png",
                    "mime": "image/png",
                    "size_bytes": 3,
                    "sha256": content_hash("png"),
                    "occurrences": 1,
                }],
                "attachment_warnings": ["unsupported_mime:image/svg+xml"],
            }],
        }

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


# --- attachments (lot 3) --------------------------------------------------

import base64
import hashlib

from application.obsidian_sync import (
    MAX_ATTACHMENT_BYTES,
    scan_attachments,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-payload"
PNG_URI = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode()
PDF_BYTES = b"%PDF-1.4 fake"
PDF_URI = "data:application/pdf;base64," + base64.b64encode(PDF_BYTES).decode()


def test_scan_attachments_inventory_dedup_and_name_hints():
    markdown = (
        f"# Note\n\n![photo.png]({PNG_URI})\n\n"
        f"Again ![photo.png]({PNG_URI}) and [doc.pdf]({PDF_URI}#page=2)\n"
        f"Pasted ![image]({PNG_URI})\n"
    )
    scan = scan_attachments(markdown)
    assert scan["attachment_warnings"] == []
    by_mime = {item["mime"]: item for item in scan["attachments"]}
    png = by_mime["image/png"]
    assert png["name"] == "photo.png"  # first label wins
    assert png["size_bytes"] == len(PNG_BYTES)
    assert png["sha256"] == hashlib.sha256(PNG_BYTES).hexdigest()
    assert png["occurrences"] == 3
    assert by_mime["application/pdf"]["name"] == "doc.pdf"
    assert by_mime["application/pdf"]["occurrences"] == 1


def test_scan_attachments_name_hint_can_never_traverse_or_smuggle_type():
    scan = scan_attachments(f"![../../etc/passwd.png]({PNG_URI})")
    assert scan["attachments"][0]["name"] == "passwd.png"
    scan = scan_attachments(f"![evil.exe]({PNG_URI})")
    assert scan["attachments"][0]["name"] == "evil.exe.png"
    scan = scan_attachments(f"![image]({PNG_URI})")
    assert scan["attachments"][0]["name"] == "image.png"


def test_scan_attachments_warnings_never_drop_the_uri():
    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    html = "data:text/html;base64," + base64.b64encode(b"<script/>").decode()
    markdown = (
        f"![icon]({svg})\n[x]({html})\n"
        "![plain](data:image/png,not-base64)\n"
        "![broken](data:image/png;base64,!!!not-base64!!!)\n"
        f'<img src="{PNG_URI}">\n'
        "Quoted in prose: data:image/png;base64,iVBORw0KGgo= is not a link.\n"
    )
    scan = scan_attachments(markdown)
    assert scan["attachment_warnings"] == [
        "unsupported_mime:image/svg+xml",
        "unsupported_mime:text/html",
        "unsupported_encoding:image/png",
        "malformed_data_uri:image/png",
    ]
    # Only the real <img> attachment is inventoried; the prose quote is not.
    assert len(scan["attachments"]) == 1
    assert scan["attachments"][0]["occurrences"] == 1


def test_scan_attachments_oversized_and_too_many():
    big = b"x" * (MAX_ATTACHMENT_BYTES + 1)
    big_uri = "data:image/png;base64," + base64.b64encode(big).decode()
    scan = scan_attachments(f"![big.png]({big_uri})")
    assert scan["attachment_warnings"] == [
        f"oversized_attachment:big.png:{MAX_ATTACHMENT_BYTES + 1}"
    ]
    # Still inventoried (metadata), so a client can warn before pulling.
    assert scan["attachments"][0]["size_bytes"] == MAX_ATTACHMENT_BYTES + 1

    many = "\n".join(f"![a{i}.png]({PNG_URI})" for i in range(101))
    scan = scan_attachments(many)
    assert "too_many_attachments:101" in scan["attachment_warnings"]


def test_manifest_and_pull_carry_attachment_inventory(monkeypatch):
    pad = make_pad(data={
        "content": f"# Launch\n\n![photo.png]({PNG_URI})",
        "format": "markdown",
    })
    service = make_service(monkeypatch, FakeSession([pad], [pad]))
    manifest = asyncio.run(service.manifest(principal()))
    entry = manifest["pads"][0]
    assert entry["attachments"][0]["name"] == "photo.png"
    assert entry["attachment_warnings"] == []
    pulled = asyncio.run(service.pull(principal(), pad.id))
    assert pulled["attachments"] == entry["attachments"]
    assert PNG_URI in pulled["content"]  # canonical form stays verbatim


def test_push_new_supported_attachment_writes_and_reports(monkeypatch):
    pad = make_pad(data={"content": "old", "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    content = f"new\n\n![photo.png]({PNG_URI})"
    result = asyncio.run(service.push(
        principal(), pad.id, content=content, base_hash=content_hash("old"),
    ))
    assert result["changed"] is True
    assert result["attachments"][0]["sha256"] == (
        hashlib.sha256(PNG_BYTES).hexdigest()
    )
    assert writes.calls[0][2]["content"] == content


def test_push_new_unsupported_attachment_is_422_without_write(monkeypatch):
    pad = make_pad(data={"content": "old", "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    with pytest.raises(ValidationError) as error:
        asyncio.run(service.push(
            principal(), pad.id, content=f"new ![icon]({svg})",
            base_hash=content_hash("old"),
        ))
    assert error.value.status_code == 422
    assert error.value.details["attachment_problems"] == [
        "unsupported_mime:image/svg+xml"
    ]
    assert writes.calls == []


def test_push_new_malformed_or_oversized_attachment_is_422(monkeypatch):
    pad = make_pad(data={"content": "old", "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad], [pad]), writes=writes)
    with pytest.raises(ValidationError) as error:
        asyncio.run(service.push(
            principal(), pad.id,
            content="new ![x](data:image/png;base64,!!!)",
            base_hash=content_hash("old"),
        ))
    assert error.value.details["attachment_problems"] == [
        "malformed_data_uri:image/png"
    ]
    big_uri = "data:image/png;base64," + base64.b64encode(
        b"x" * (MAX_ATTACHMENT_BYTES + 1)
    ).decode()
    with pytest.raises(ValidationError) as error:
        asyncio.run(service.push(
            principal(), pad.id, content=f"new ![big.png]({big_uri})",
            base_hash=content_hash("old"),
        ))
    assert error.value.details["attachment_problems"][0].startswith(
        "oversized_attachment:big.png:"
    )
    assert writes.calls == []


def test_push_grandfathers_preexisting_unsupported_attachment(monkeypatch):
    # A pad that already holds an SVG data URI (legacy/API-written)
    # stays editable: the URI is kept, surfaced as a warning, and only
    # *new* problem attachments are rejected.
    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    current = f"old ![icon]({svg})"
    pad = make_pad(data={"content": current, "format": "markdown"})
    writes = FakeWrites()
    service = make_service(monkeypatch, FakeSession([pad]), writes=writes)
    result = asyncio.run(service.push(
        principal(), pad.id, content=f"edited ![icon]({svg})",
        base_hash=content_hash(current),
    ))
    assert result["changed"] is True
    assert result["attachment_warnings"] == ["unsupported_mime:image/svg+xml"]
    assert result["attachments"] == []
    assert len(writes.calls) == 1


def test_http_manifest_attachment_inventory_matches_schema():
    client = make_client(("pads:read",))
    response = client.get("/api/v1/sync/obsidian/manifest")
    assert response.status_code == 200
    pad = response.json()["pads"][0]
    assert pad["attachments"][0]["name"] == "photo.png"
    assert pad["attachment_warnings"] == ["unsupported_mime:image/svg+xml"]
