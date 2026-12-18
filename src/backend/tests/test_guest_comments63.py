"""Guest page backend (#63): guest comments + folder-admin sharing.

In-memory SQLite harness like test_comments: real comment/member/link/
notification models, loose users/pads tables. Covers the boundary the
guest page relies on — viewer links read but cannot post, commenter
links post under a typed name with no account, bad/expired/revoked
tokens and pads outside the link are one indistinguishable 404, guest
@tokens never notify, and a folder admin (non-owner) can manage the
owner's folder grants and links by naming ``owner_id``.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import application.comments as comments_module
import application.membership as membership_module
from api.v1.router import v1_router
from application.authorization import hash_share_token
from application.membership import MembershipService
from application.principal import Principal
from database.database import get_session
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.user_model import UserStore

OWNER = uuid4()
FOLDER_ADMIN = uuid4()
EDITOR = uuid4()
PAD_ID = uuid4()
OTHER_PAD_ID = uuid4()
FOLDER = "Maker"

TOKENS = {
    "viewer": "viewer-token-for-tests-0123456789",
    "commenter": "commenter-token-for-tests-012345",
    "expired": "expired-token-for-tests-01234567",
    "revoked": "revoked-token-for-tests-01234567",
    "folder": "folder-token-for-tests-012345678",
}


@pytest.fixture()
def env(monkeypatch):
    async def _noop_publish(rows):
        return None

    monkeypatch.setattr(comments_module, "publish_many", _noop_publish)
    monkeypatch.setattr(membership_module, "publish", lambda row: _noop_publish([row]))
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            user_cols = ", ".join(f'"{c.name}"' for c in UserStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.users ({user_cols})"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (
                PadMemberStore, FolderMemberStore, ShareLinkStore,
                PadCommentStore, NotificationStore,
                NotificationPreferenceStore,
            ):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )
            # AuditEventStore.metadata is JSONB without a SQLite variant;
            # a loose table with the same columns is enough here.
            await conn.execute(text(
                "CREATE TABLE pad_ws.audit_events (id CHAR(32) PRIMARY KEY,"
                " created_at TIMESTAMP, updated_at TIMESTAMP,"
                " actor_user_id CHAR(32), api_token_id CHAR(32),"
                " mcp_api_key_id CHAR(32), prev_hash VARCHAR, event_hash VARCHAR,"
                " action VARCHAR, resource_type VARCHAR,"
                " resource_id CHAR(32), metadata JSON)"
            ))
            for user_id, username, name in (
                (OWNER, "ada", "Ada Owner"),
                (FOLDER_ADMIN, "admina", "Admina Admin"),
                (EDITOR, "bob", "Bob Editor"),
            ):
                await conn.execute(
                    text("INSERT INTO pad_ws.users (id, username, name, email)"
                         " VALUES (:id, :u, :n, :e)"),
                    {"id": user_id.hex, "u": username, "n": name,
                     "e": f"{username}@example.test"},
                )
            for pad_id, folder in ((PAD_ID, FOLDER), (OTHER_PAD_ID, None)):
                await conn.execute(
                    text("INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                         " sharing_policy, folder)"
                         " VALUES (:id, :o, 'Thermo', 'whitelist', :f)"),
                    {"id": pad_id.hex, "o": OWNER.hex, "f": folder},
                )
            await conn.execute(
                text("INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                     " VALUES (:id, :p, :u, 'owner')"),
                {"id": uuid4().hex, "p": PAD_ID.hex, "u": OWNER.hex},
            )
            await conn.execute(
                text("INSERT INTO pad_ws.folder_members"
                     " (id, owner_id, folder, user_id, role)"
                     " VALUES (:id, :o, :f, :u, 'admin')"),
                {"id": uuid4().hex, "o": OWNER.hex, "f": FOLDER,
                 "u": FOLDER_ADMIN.hex},
            )
            now = datetime.now(timezone.utc)
            links = [
                ("viewer", PAD_ID, None, "viewer", None, None),
                ("commenter", PAD_ID, None, "commenter", None, None),
                ("expired", PAD_ID, None, "commenter",
                 now - timedelta(days=1), None),
                ("revoked", PAD_ID, None, "commenter", None, now),
                ("folder", None, FOLDER, "commenter", None, None),
            ]
            for key, pad_id, folder, role, expires, revoked in links:
                await conn.execute(
                    text("INSERT INTO pad_ws.share_links"
                         " (id, owner_id, pad_id, folder, token_hash, role,"
                         "  expires_at, revoked_at, created_by)"
                         " VALUES (:id, :o, :p, :f, :h, :r, :e, :rev, :o)"),
                    {
                        "id": uuid4().hex, "o": OWNER.hex,
                        "p": pad_id.hex if pad_id else None, "f": folder,
                        "h": hash_share_token(TOKENS[key]), "r": role,
                        "e": expires, "rev": revoked,
                    },
                )

    asyncio.run(setup())

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(v1_router)
    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        yield client, factory


def guest_headers(key):
    return {"X-Share-Token": TOKENS[key]}


def test_viewer_link_reads_threads_but_cannot_post(env):
    client, _factory = env
    listed = client.get(
        "/api/v1/share-links/comments",
        params={"pad_id": str(PAD_ID)}, headers=guest_headers("viewer"),
    )
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    assert payload["role"] == "viewer"
    assert payload["can_comment"] is False
    assert payload["participants"] == []
    assert payload["current_user_id"] is None

    posted = client.post(
        "/api/v1/share-links/comments",
        json={"pad_id": str(PAD_ID), "body": "hello", "guest_name": "Gwen"},
        headers=guest_headers("viewer"),
    )
    assert posted.status_code == 403, posted.text


def test_commenter_link_posts_as_guest_and_owner_is_notified(env):
    client, factory = env
    posted = client.post(
        "/api/v1/share-links/comments",
        json={
            "pad_id": str(PAD_ID),
            "body": "Bonjour @ada, merci pour le partage",
            "guest_name": "  Gwen   Invitée ",
        },
        headers=guest_headers("commenter"),
    )
    assert posted.status_code == 201, posted.text
    comment = posted.json()
    assert comment["author"] == {
        "id": None, "username": "", "name": "Gwen Invitée", "guest": True,
    }
    assert comment["mine"] is False
    assert comment["mentioned_user_ids"] == []

    listed = client.get(
        "/api/v1/share-links/comments",
        params={"pad_id": str(PAD_ID)}, headers=guest_headers("viewer"),
    )
    threads = listed.json()["threads"]
    assert len(threads) == 1
    assert threads[0]["author"]["guest"] is True

    async def notifications():
        async with factory() as session:
            rows = (await session.execute(
                text("SELECT user_id, actor_user_id, type, payload"
                     " FROM pad_ws.notifications")
            )).all()
            return rows

    rows = asyncio.run(notifications())
    # Exactly one notification (the owner); the @ada token in a guest
    # body must not add a mention notification.
    assert len(rows) == 1
    assert rows[0][2] == "comment"
    assert rows[0][1] is None  # no account behind a guest comment


def test_guest_reply_joins_thread(env):
    client, _factory = env
    root = client.post(
        "/api/v1/share-links/comments",
        json={"pad_id": str(PAD_ID), "body": "root", "guest_name": "Gwen"},
        headers=guest_headers("commenter"),
    ).json()
    reply = client.post(
        "/api/v1/share-links/comments",
        json={
            "pad_id": str(PAD_ID), "body": "reply", "guest_name": "Hugo",
            "parent_id": root["id"],
        },
        headers=guest_headers("folder"),
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["parent_id"] == root["id"]


def test_bad_tokens_and_foreign_pads_are_one_404(env):
    client, _factory = env
    for key in ("expired", "revoked"):
        resp = client.get(
            "/api/v1/share-links/comments",
            params={"pad_id": str(PAD_ID)}, headers=guest_headers(key),
        )
        assert resp.status_code == 404, (key, resp.text)
    # Unknown token, missing token, and a pad outside the link.
    for headers, pad_id in (
        ({"X-Share-Token": "nope"}, PAD_ID),
        ({}, PAD_ID),
        (guest_headers("commenter"), OTHER_PAD_ID),
        (guest_headers("folder"), OTHER_PAD_ID),
    ):
        resp = client.get(
            "/api/v1/share-links/comments",
            params={"pad_id": str(pad_id)}, headers=headers,
        )
        assert resp.status_code == 404, resp.text
        resp = client.post(
            "/api/v1/share-links/comments",
            json={"pad_id": str(pad_id), "body": "x", "guest_name": "Gwen"},
            headers=headers,
        )
        assert resp.status_code == 404, resp.text


def test_guest_name_is_required_and_bounded(env):
    client, _factory = env
    for name in ("", "   ", "x" * 81):
        resp = client.post(
            "/api/v1/share-links/comments",
            json={"pad_id": str(PAD_ID), "body": "x", "guest_name": name},
            headers=guest_headers("commenter"),
        )
        assert resp.status_code in (403, 404, 422), resp.text
        assert resp.status_code != 201


def test_folder_admin_manages_owner_folder_by_owner_id(env):
    _client, factory = env

    async def scenario():
        async with factory() as session:
            service = MembershipService(session)
            admin = Principal(id=FOLDER_ADMIN)
            members = await service.list_folder_members(admin, FOLDER, OWNER)
            assert [m["user_id"] for m in members] == [FOLDER_ADMIN]
            added = await service.add_folder_member(
                admin, FOLDER, EDITOR, "viewer", None, OWNER
            )
            assert added.owner_id == OWNER
            link, token = await service.create_share_link(
                admin, folder=FOLDER, role="viewer", owner_id=OWNER
            )
            assert link.owner_id == OWNER and token
            links = await service.list_share_links(
                admin, folder=FOLDER, owner_id=OWNER
            )
            assert link.id in {row.id for row in links}
            # Without owner_id the same admin only sees their own (empty)
            # folder of that name: no cross-owner leak by name alone.
            own = await service.list_folder_members(admin, FOLDER)
            assert own == []
            # A stranger naming the owner is refused.
            with pytest.raises(Exception):
                await service.list_folder_members(
                    Principal(id=EDITOR), FOLDER, OWNER
                )

    asyncio.run(scenario())
