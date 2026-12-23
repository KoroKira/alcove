"""Comments pad projection (audit 2026-12-23).

Every comment operation used to load the full ``PadStore`` entity --
detoasting the whole ``data`` JSONB plus preview columns -- although
only identity/ownership/sharing metadata is consumed. These tests pin
the exact semantics (owner/member/folder/public/stranger/deleted/
guest flows) and assert no SELECT on ``pads`` ever asks for content
columns, on the same in-memory SQLite harness as test_comments.py.
"""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import application.comments as comments_module
from application.authorization import hash_share_token
from application.comments import CommentService
from application.errors import PermissionDeniedError, ResourceNotFoundError
from database.models.notification_model import (
    NotificationPreferenceStore,
    NotificationStore,
)
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore

OWNER, EDITOR, FOLDER_USER, STRANGER = uuid4(), uuid4(), uuid4(), uuid4()
PAD, PUBLIC_PAD, DELETED_PAD = uuid4(), uuid4(), uuid4()
GUEST_TOKEN = "guest-token-for-projection-test"
BIG_DATA = json.dumps({"content": "x" * 200_000, "format": "markdown"})

CONTENT_COLUMNS = ("pads.data", "preview_", "search_text", "thumbnail_url", "wikilinks", "content_terms")


@pytest.fixture()
def env(monkeypatch):
    async def _noop_publish(rows):
        return None

    monkeypatch.setattr(comments_module, "publish_many", _noop_publish)
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    pad_selects = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "pad_ws.pads" in statement:
            pad_selects.append(statement)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY,"
                " username VARCHAR, name VARCHAR)"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (PadMemberStore, FolderMemberStore, PadCommentStore,
                          NotificationStore, NotificationPreferenceStore,
                          ShareLinkStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True))
            for uid, uname in ((OWNER, "ada"), (EDITOR, "bob"),
                               (FOLDER_USER, "fay"), (STRANGER, "dan")):
                await conn.execute(
                    text("INSERT INTO pad_ws.users VALUES (:i, :u, :u)"),
                    {"i": uid.hex, "u": uname})
            for pad_id, policy, folder, deleted in (
                (PAD, "private", "Docs", None),
                (PUBLIC_PAD, "public", None, None),
                (DELETED_PAD, "private", None, "2026-12-23 00:00:00"),
            ):
                await conn.execute(
                    text("INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                         " data, sharing_policy, folder, deleted_at)"
                         " VALUES (:i, :o, 'Thermo', :d, :p, :f, :del)"),
                    {"i": pad_id.hex, "o": OWNER.hex, "d": BIG_DATA,
                     "p": policy, "f": folder, "del": deleted})
            for uid, role in ((OWNER, "owner"), (EDITOR, "editor")):
                await conn.execute(
                    text("INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                         " VALUES (:i, :p, :u, :r)"),
                    {"i": uuid4().hex, "p": PAD.hex, "u": uid.hex, "r": role})
            await conn.execute(
                text("INSERT INTO pad_ws.folder_members"
                     " (id, owner_id, folder, user_id, role)"
                     " VALUES (:i, :o, 'Docs', :u, 'commenter')"),
                {"i": uuid4().hex, "o": OWNER.hex, "u": FOLDER_USER.hex})
            await conn.execute(
                text("INSERT INTO pad_ws.share_links"
                     " (id, owner_id, pad_id, token_hash, role)"
                     " VALUES (:i, :o, :p, :h, 'commenter')"),
                {"i": uuid4().hex, "o": OWNER.hex, "p": PAD.hex,
                 "h": hash_share_token(GUEST_TOKEN)})

    asyncio.run(setup())
    return SimpleNamespace(factory=factory, pad_selects=pad_selects)


def _user(uid, name):
    return SimpleNamespace(id=uid, username=name, name=name)


def _run(env, coro_fn):
    async def go():
        async with env.factory() as session:
            return await coro_fn(CommentService(session))
    return asyncio.run(go())


def _assert_no_content_columns(env):
    assert env.pad_selects, "expected at least one pads SELECT"
    for stmt in env.pad_selects:
        for col in CONTENT_COLUMNS:
            assert col not in stmt, f"content column {col} in: {stmt}"


def test_owner_flow_never_selects_pad_content(env):
    owner = _user(OWNER, "ada")
    created = _run(env, lambda svc: svc.create(owner, PAD, body="premier fil @bob"))
    assert created["body"] == "premier fil @bob"
    assert created["mentioned_user_ids"] == [str(EDITOR)]
    reply = _run(env, lambda svc: svc.create(
        _user(EDITOR, "bob"), PAD, body="réponse",
        parent_id=created["id"] if isinstance(created["id"], type(PAD)) else _uuid(created["id"])))
    assert reply["parent_id"] == created["id"]
    listing = _run(env, lambda svc: svc.list_threads(owner, PAD))
    assert listing["open_count"] == 1
    assert listing["role"] == "owner"
    assert listing["can_comment"] is True
    participants = {p["username"]: p["role"] for p in listing["participants"]}
    assert participants == {"ada": "owner", "bob": "editor", "fay": "commenter"}
    resolved = _run(env, lambda svc: svc.set_resolved(
        owner, PAD, _uuid(created["id"]), resolved=True))
    assert resolved["resolved_at"] is not None
    edited = _run(env, lambda svc: svc.update(
        owner, PAD, _uuid(created["id"]), body="fil édité"))
    assert edited["body"] == "fil édité"
    deleted = _run(env, lambda svc: svc.delete(_user(EDITOR, "bob"), PAD, _uuid(reply["id"])))
    assert deleted["deleted"] is True and deleted["body"] == ""
    _assert_no_content_columns(env)


def _uuid(value):
    from uuid import UUID
    return UUID(str(value))


def test_folder_grant_and_public_and_stranger_semantics(env):
    # Folder-inherited commenter can post (folder column projection).
    posted = _run(env, lambda svc: svc.create(_user(FOLDER_USER, "fay"), PAD, body="via dossier"))
    assert posted["body"] == "via dossier"
    # Public pad: stranger reads, cannot comment.
    listing = _run(env, lambda svc: svc.list_threads(_user(STRANGER, "dan"), PUBLIC_PAD))
    assert listing["role"] is None and listing["can_comment"] is False
    with pytest.raises(PermissionDeniedError):
        _run(env, lambda svc: svc.create(_user(STRANGER, "dan"), PUBLIC_PAD, body="non"))
    # Private pad and deleted pad: indistinguishable 404.
    with pytest.raises(ResourceNotFoundError):
        _run(env, lambda svc: svc.list_threads(_user(STRANGER, "dan"), PAD))
    with pytest.raises(ResourceNotFoundError):
        _run(env, lambda svc: svc.list_threads(_user(OWNER, "ada"), DELETED_PAD))
    _assert_no_content_columns(env)


def test_guest_flow_never_selects_pad_content(env):
    created = _run(env, lambda svc: svc.guest_create(
        GUEST_TOKEN, PAD, body="bonjour invité", guest_name="Invitée"))
    assert created["author"]["guest"] is True
    listing = _run(env, lambda svc: svc.guest_list_threads(GUEST_TOKEN, PAD))
    assert listing["open_count"] == 1
    assert listing["participants"] == []
    assert listing["can_comment"] is True
    with pytest.raises(ResourceNotFoundError):
        _run(env, lambda svc: svc.guest_list_threads("mauvais-token", PAD))
    _assert_no_content_columns(env)
