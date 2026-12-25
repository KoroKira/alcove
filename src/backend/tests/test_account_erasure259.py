"""Account erasure end to end (issue #259) against in-memory SQLite.

Alice deletes her account. Her personal pad (versions, embeddings,
comments), tokens, MCP key, webhook, notifications, AI conversation,
flashcards, invitations and audit/agent events must vanish; the pad
and workspace she shares with Bob must transfer to Bob, Bob's reply
to her comment must survive re-rooted, and search/export surfaces for
Bob must not resurrect her personal content.
"""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.database import get_session
from database.models import (
    AgentWriteProposalStore, AIConversation, ApiTokenStore,
    AuditEventStore, FlashcardStore,
    FolderMemberStore, GraphPinStore, GraphThemePinStore,
    IdempotencyRecordStore,
    InvitationRequestStore,
    InvitationStore, McpApiKey, NotificationPreferenceStore,
    NotificationStore, PadCommentStore, PadEmbedding, PadMemberStore,
    PadVersion, ReviewEventStore, ShareLinkStore, WebhookDeliveryStore,
    WebhookStore, WorkspaceMemberStore, WorkspaceStore,
)
from dependencies import get_session_domain, require_auth
from routers.users_router import users_router

ALICE, BOB = uuid4(), uuid4()
WS_SOLO, WS_SHARED = uuid4(), uuid4()
PAD_PERSONAL, PAD_SHARED, PAD_BOB = uuid4(), uuid4(), uuid4()
SECRET = "alice-secret-diary-entry"

USER_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "username VARCHAR, email VARCHAR, email_verified BOOLEAN, name VARCHAR, "
    "given_name VARCHAR, family_name VARCHAR, roles JSON, folders JSON, "
    "open_pads JSON, last_selected_pad CHAR(32), active_workspace_id CHAR(32)"
)
PAD_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "owner_id CHAR(32), display_name VARCHAR, data JSON, sharing_policy VARCHAR, "
    "whitelist JSON, theme VARCHAR, is_scratch BOOLEAN, pad_type VARCHAR, "
    "tags JSON, folder VARCHAR, thumbnail_url TEXT, source_url TEXT, "
    "source_type VARCHAR, source_author VARCHAR, source_transform VARCHAR, "
    "ingested_at DATETIME, preview_prefix TEXT, preview_image_md TEXT, preview_image_html TEXT, preview_computed BOOLEAN, wikilinks TEXT, wikilinks_computed BOOLEAN, content_terms TEXT, content_terms_computed BOOLEAN, deleted_at DATETIME, workspace_id CHAR(32), "
    "created_via VARCHAR"
)
LOOSE_MODELS = [
    WorkspaceStore, WorkspaceMemberStore, PadMemberStore, PadVersion,
    PadEmbedding, PadCommentStore, ShareLinkStore, FolderMemberStore,
    ApiTokenStore, McpApiKey, WebhookStore, WebhookDeliveryStore,
    NotificationStore, NotificationPreferenceStore, AIConversation,
    FlashcardStore, ReviewEventStore, IdempotencyRecordStore,
    InvitationStore, InvitationRequestStore, AuditEventStore,
    AgentWriteProposalStore, GraphPinStore, GraphThemePinStore,
]


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False})
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(f"CREATE TABLE pad_ws.users ({USER_COLS})"))
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({PAD_COLS})"))
            for model in LOOSE_MODELS:
                cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
                await conn.execute(text(
                    f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"))
            for uid, name in [(ALICE, "alice"), (BOB, "bob")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.users (id, username, email, "
                    "email_verified, name, roles, folders, open_pads) VALUES "
                    "(:id, :u, :e, 1, :u, '[]', '[]', '[]')"),
                    {"id": uid.hex, "u": name, "e": f"{name}@example.test"})
            for ws, owner, name, default in [
                    (WS_SOLO, ALICE, "Alice solo", 1),
                    (WS_SHARED, ALICE, "Team", 0)]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.workspaces (id, name, owner_id, "
                    "is_default) VALUES (:id, :n, :o, :d)"),
                    {"id": ws.hex, "n": name, "o": owner.hex, "d": default})
            for ws, uid, role in [(WS_SOLO, ALICE, "owner"),
                                  (WS_SHARED, ALICE, "owner"),
                                  (WS_SHARED, BOB, "editor")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.workspace_members "
                    "(id, workspace_id, user_id, role) VALUES (:id, :w, :u, :r)"),
                    {"id": uuid4().hex, "w": ws.hex, "u": uid.hex, "r": role})
            pads = [
                (PAD_PERSONAL, ALICE, WS_SOLO, SECRET, "[]"),
                (PAD_SHARED, ALICE, WS_SHARED, "Team roadmap",
                 json.dumps([BOB.hex])),
                (PAD_BOB, BOB, WS_SHARED, "Bob notes",
                 json.dumps([ALICE.hex])),
            ]
            for pid, owner, ws, title, whitelist in pads:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name, "
                    "data, sharing_policy, whitelist, pad_type, workspace_id) "
                    "VALUES (:id, :o, :t, :d, 'private', :wl, 'document', :w)"),
                    {"id": pid.hex, "o": owner.hex, "t": title,
                     "d": json.dumps({"content": title}), "wl": whitelist,
                     "w": ws.hex})
            for pid, uid, role in [(PAD_PERSONAL, ALICE, "owner"),
                                   (PAD_SHARED, ALICE, "owner"),
                                   (PAD_SHARED, BOB, "editor"),
                                   (PAD_BOB, BOB, "owner")]:
                await conn.execute(text(
                    "INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role) "
                    "VALUES (:id, :p, :u, :r)"),
                    {"id": uuid4().hex, "p": pid.hex, "u": uid.hex, "r": role})
            await conn.execute(text(
                "INSERT INTO pad_ws.pad_versions (id, pad_id, data, pad_type, "
                "snapshot_reason) VALUES (:id, :p, '{}', 'document', 'auto')"),
                {"id": uuid4().hex, "p": PAD_PERSONAL.hex})
            await conn.execute(text(
                "INSERT INTO pad_ws.pad_embeddings (id, pad_id, chunk_index, "
                "chunk_text, embedding) VALUES (:id, :p, 0, :t, '[]')"),
                {"id": uuid4().hex, "p": PAD_PERSONAL.hex, "t": SECRET})
            root = uuid4()
            await conn.execute(text(
                "INSERT INTO pad_ws.pad_comments (id, pad_id, author_id, body, "
                "mentioned_user_ids) VALUES (:id, :p, :a, :b, '[]')"),
                {"id": root.hex, "p": PAD_BOB.hex, "a": ALICE.hex,
                 "b": "alice was here"})
            await conn.execute(text(
                "INSERT INTO pad_ws.pad_comments (id, pad_id, parent_id, "
                "author_id, body, mentioned_user_ids) "
                "VALUES (:id, :p, :parent, :a, :b, :m)"),
                {"id": uuid4().hex, "p": PAD_BOB.hex, "parent": root.hex,
                 "a": BOB.hex, "b": "bob reply survives",
                 "m": json.dumps([str(ALICE)])})
            rows = [
                ("api_tokens", {"user_id": ALICE.hex}),
                ("mcp_api_keys", {"owner_id": ALICE.hex}),
                ("webhooks", {"owner_id": ALICE.hex}),
                ("notifications", {"user_id": ALICE.hex, "actor_type": "user",
                                   "type": "mention", "payload": "{}"}),
                ("notifications", {"user_id": BOB.hex,
                                   "actor_user_id": ALICE.hex,
                                   "actor_type": "user", "type": "mention",
                                   "payload": "{}"}),
                ("notification_preferences", {"user_id": ALICE.hex,
                                              "type": "mention"}),
                ("ai_conversations", {"owner_id": ALICE.hex,
                                      "messages": "[]"}),
                ("flashcards", {"owner_id": ALICE.hex}),
                ("review_events", {"owner_id": ALICE.hex}),
                ("idempotency_records", {"principal_id": ALICE.hex,
                                         "operation": "x",
                                         "idempotency_key": "k",
                                         "request_hash": "h"}),
                ("audit_events", {"actor_user_id": ALICE.hex,
                                  "action": "mcp.write",
                                  "resource_type": "pad", "metadata": "{}"}),
                ("invitations", {"email": "carol@example.test",
                                 "token_hash": "t1",
                                 "created_by": ALICE.hex,
                                 "expires_at": "2030-01-01"}),
                ("invitation_requests", {"email": "alice@example.test",
                                         "message": "", "status": "pending"}),
            ]
            for table, values in rows:
                values = {"id": uuid4().hex, **values}
                cols = ", ".join(values)
                binds = ", ".join(f":{k}" for k in values)
                await conn.execute(text(
                    f"INSERT INTO pad_ws.{table} ({cols}) VALUES ({binds})"),
                    values)

    asyncio.run(setup())
    app = FastAPI()
    app.include_router(users_router, prefix="/api/users")

    async def override_session():
        async with factory() as session:
            yield session

    class FakeSessionDomain:
        async def delete(self, session_id):
            return True

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
        id=ALICE, email="alice@example.test")
    app.dependency_overrides[get_session_domain] = lambda: FakeSessionDomain()
    with TestClient(app) as client:
        yield client, factory


async def _rows(factory, sql):
    async with factory() as session:
        return (await session.execute(text(sql))).all()


def test_preview_counts_delete_vs_transfer(env):
    client, _ = env
    res = client.get("/api/users/me/erasure-preview")
    assert res.status_code == 200
    body = res.json()
    assert body["pads_deleted"] == 1
    assert body["pads_transferred"] == 1
    assert body["workspaces_deleted"] == 1
    assert body["workspaces_transferred"] == 1
    assert body["api_tokens"] == 1 and body["mcp_keys"] == 1


def test_wrong_confirmation_erases_nothing(env):
    client, factory = env
    res = client.request("DELETE", "/api/users/me",
                         json={"confirmation": "alice"})
    assert res.status_code == 400
    assert len(asyncio.run(_rows(factory, "SELECT id FROM pad_ws.users"))) == 2


def test_erasure_end_to_end(env):
    client, factory = env
    res = client.request(
        "DELETE", "/api/users/me",
        json={"confirmation": "Alice@Example.Test"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "erased"
    assert body["pads_deleted"] == 1 and body["pads_transferred"] == 1

    async def check():
        users = await _rows(factory, "SELECT username FROM pad_ws.users")
        assert [u[0] for u in users] == ["bob"]
        pads = await _rows(
            factory, "SELECT display_name, owner_id, whitelist "
            "FROM pad_ws.pads ORDER BY display_name")
        names = [p[0] for p in pads]
        assert SECRET not in names and "Team roadmap" in names
        team = next(p for p in pads if p[0] == "Team roadmap")
        assert team[1] == BOB.hex  # transferred, not deleted
        bob_pad = next(p for p in pads if p[0] == "Bob notes")
        assert ALICE.hex not in (bob_pad[2] or "")
        for table in ["pad_versions", "pad_embeddings", "api_tokens",
                      "mcp_api_keys", "webhooks", "ai_conversations",
                      "flashcards", "review_events", "idempotency_records",
                      "invitations", "invitation_requests",
                      "notification_preferences"]:
            assert await _rows(factory, f"SELECT id FROM pad_ws.{table}") == [], table
        # Notifications: Alice's and those she caused are gone.
        assert await _rows(factory, "SELECT id FROM pad_ws.notifications") == []
        # Bob's reply survives, re-rooted, mention scrubbed.
        comments = await _rows(
            factory, "SELECT body, parent_id, mentioned_user_ids "
            "FROM pad_ws.pad_comments")
        assert len(comments) == 1
        assert comments[0][0] == "bob reply survives"
        assert comments[0][1] is None
        assert str(ALICE) not in (comments[0][2] or "")
        # Audit: her agent events gone, one anonymised tombstone left.
        audit = await _rows(
            factory, "SELECT actor_user_id, action FROM pad_ws.audit_events")
        assert audit == [(None, "account.erased")]
        # Workspaces: solo deleted, shared transferred to Bob as owner.
        ws = await _rows(
            factory, "SELECT name, owner_id, is_default FROM pad_ws.workspaces")
        assert ws == [("Team", BOB.hex, 0)]
        members = await _rows(
            factory, "SELECT user_id, role FROM pad_ws.workspace_members")
        assert members == [(BOB.hex, "owner")]
        # Search/export resurrection check: no row anywhere carries the
        # personal secret or her email.
        for table in ["pads", "pad_embeddings", "pad_comments",
                      "ai_conversations", "users"]:
            rows = await _rows(factory, f"SELECT * FROM pad_ws.{table}")
            assert SECRET not in str(rows), table
            assert "alice@example.test" not in str(rows), table

    asyncio.run(check())
