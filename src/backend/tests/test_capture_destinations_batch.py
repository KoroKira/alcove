"""authorize_many / effective_roles: exact batch twins, no N+1.

list_capture_destinations checked write authorization candidate by
candidate (up to 300 pads, up to three SELECTs each: direct grant,
folder grant, durable-member existence). The batch versions resolve
the whole candidate list in at most three SELECTs. These tests pin
the equivalence with the per-pad ``authorize`` / ``effective_role``
over the full rule matrix: owner, direct override raising or
lowering, expiry fall-through, folder inheritance, public read-only,
legacy whitelist gating, invalid roles failing closed.

In-memory SQLite, real ORM models, schema ``pad_ws`` attached.
Synthetic dummy data only.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.authorization import (
    PadAction,
    authorize,
    authorize_many,
    effective_role,
    effective_roles,
)
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore

ME, OTHER, THIRD = uuid4(), uuid4(), uuid4()
NOW = datetime.now(timezone.utc)
PAST = NOW - timedelta(days=1)
FUTURE = NOW + timedelta(days=1)
ACTIONS = [PadAction.READ, PadAction.COMMENT, PadAction.WRITE,
           PadAction.SHARE, PadAction.DELETE]


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.pads (id CHAR(32) PRIMARY KEY)"))
            for model in (PadMemberStore, FolderMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(
                        sync, checkfirst=True))
            # Let the invalid-role cases insert rows the CHECK
            # constraint would normally forbid (hand-edited DB).
            await conn.execute(text("PRAGMA ignore_check_constraints=ON"))

    asyncio.run(setup())
    yield engine, factory
    asyncio.run(engine.dispose())


def _pad(owner=OTHER, folder=None, policy="private", whitelist=None):
    return SimpleNamespace(
        id=uuid4(), owner_id=owner, folder=folder,
        sharing_policy=policy, whitelist=whitelist or [],
    )


# (name, pad kwargs, direct (role, expires) for ME or None,
#  folder grant (role, expires) for ME or None, other durable member)
CASES = [
    ("owner private", dict(owner=ME), None, None, False),
    ("owner public", dict(owner=ME, policy="public"), None, None, False),
    ("owner with direct viewer row", dict(owner=ME), ("viewer", None), None, False),
    ("direct viewer", {}, ("viewer", None), None, False),
    ("direct commenter", {}, ("commenter", None), None, False),
    ("direct editor", {}, ("editor", None), None, False),
    ("direct admin", {}, ("admin", None), None, False),
    ("direct owner role", {}, ("owner", None), None, False),
    ("direct editor expiring later", {}, ("editor", FUTURE), None, False),
    ("direct editor expired", {}, ("editor", PAST), None, False),
    ("direct expired, folder editor", dict(folder="f-exp-fld"),
     ("editor", PAST), ("editor", None), False),
    ("direct expired, folder viewer", dict(folder="f-exp-fld-v"),
     ("editor", PAST), ("viewer", None), False),
    ("direct expired blocks legacy",
     dict(policy="whitelist", whitelist=[ME]), ("editor", PAST), None, False),
    ("direct+folder expired blocks legacy",
     dict(folder="f-both-exp", policy="whitelist", whitelist=[ME]),
     ("editor", PAST), ("editor", PAST), False),
    ("override lowers: viewer over folder editor", dict(folder="f-ovr-down"),
     ("viewer", None), ("editor", None), False),
    ("override lowers: commenter over folder admin", dict(folder="f-ovr-down2"),
     ("commenter", None), ("admin", None), False),
    ("override raises: admin over folder viewer", dict(folder="f-ovr-up"),
     ("admin", None), ("viewer", None), False),
    ("folder viewer", dict(folder="f-viewer"), None, ("viewer", None), False),
    ("folder commenter", dict(folder="f-commenter"), None, ("commenter", None), False),
    ("folder editor", dict(folder="f-editor"), None, ("editor", None), False),
    ("folder admin", dict(folder="f-admin"), None, ("admin", None), False),
    ("folder expired, legacy whitelist",
     dict(folder="f-exp-legacy", policy="whitelist", whitelist=[ME]),
     None, ("editor", PAST), False),
    ("folder expired, no legacy", dict(folder="f-exp-none"),
     None, ("editor", PAST), False),
    ("folder expired, legacy but durable member",
     dict(folder="f-exp-durable", policy="whitelist", whitelist=[ME]),
     None, ("editor", PAST), True),
    ("folder editor with durable member", dict(folder="f-durable"),
     None, ("editor", None), True),
    ("public no grant", dict(policy="public"), None, None, False),
    ("public direct editor", dict(policy="public"), ("editor", None), None, False),
    ("public folder editor", dict(folder="f-public", policy="public"),
     None, ("editor", None), False),
    ("public direct commenter", dict(policy="public"),
     ("commenter", None), None, False),
    ("legacy whitelist me", dict(policy="whitelist", whitelist=[ME]),
     None, None, False),
    ("legacy whitelist me, folder empty string",
     dict(folder="", policy="whitelist", whitelist=[ME]), None, None, False),
    ("legacy whitelist me but durable member",
     dict(policy="whitelist", whitelist=[ME]), None, None, True),
    ("legacy whitelist other only",
     dict(policy="whitelist", whitelist=[OTHER]), None, None, False),
    ("whitelist policy private", dict(policy="private", whitelist=[ME]),
     None, None, False),
    ("folder viewer beats legacy",
     dict(folder="f-legacy-viewer", policy="whitelist", whitelist=[ME]),
     None, ("viewer", None), False),
    ("invalid direct role blocks folder editor", dict(folder="f-invalid"),
     ("superuser", None), ("editor", None), False),
    ("invalid folder role blocks legacy",
     dict(folder="f-invalid-fld", policy="whitelist", whitelist=[ME]),
     None, ("superuser", None), False),
    ("invalid direct expired falls to folder", dict(folder="f-invalid-exp"),
     ("superuser", PAST), ("editor", None), False),
    ("stranger private", {}, None, None, False),
    ("folder grant for another folder name", dict(folder="f-mine"),
     None, ("editor", None), False),  # grant seeded under f-other below
]


async def _seed_cases(factory):
    pads = []
    async with factory() as session:
        for name, kwargs, direct, folder_grant, other_member in CASES:
            pad = _pad(**kwargs)
            pads.append(pad)
            if direct is not None:
                session.add(PadMemberStore(
                    pad_id=pad.id, user_id=ME,
                    role=direct[0], expires_at=direct[1]))
            if folder_grant is not None:
                grant_folder = (
                    "f-other" if name == "folder grant for another folder name"
                    else pad.folder
                )
                session.add(FolderMemberStore(
                    owner_id=pad.owner_id, folder=grant_folder, user_id=ME,
                    role=folder_grant[0], expires_at=folder_grant[1]))
            if other_member:
                session.add(PadMemberStore(
                    pad_id=pad.id, user_id=THIRD, role="viewer"))
        # Grants held by someone else must never leak to ME.
        other_direct = _pad()
        session.add(PadMemberStore(
            pad_id=other_direct.id, user_id=OTHER, role="editor"))
        pads.append(other_direct)
        other_folder = _pad(folder="f-other-user")
        session.add(FolderMemberStore(
            owner_id=OTHER, folder="f-other-user", user_id=OTHER,
            role="editor"))
        pads.append(other_folder)
        # Folder grant keyed by a different owner, same folder name.
        wrong_owner = _pad(folder="f-wrong-owner")
        session.add(FolderMemberStore(
            owner_id=THIRD, folder="f-wrong-owner", user_id=ME,
            role="editor"))
        pads.append(wrong_owner)
        await session.commit()
    return pads


async def test_batch_matches_per_pad_authorize_on_full_matrix(env):
    _, factory = env
    pads = await _seed_cases(factory)
    principal = SimpleNamespace(id=ME)
    async with factory() as session:
        batch_roles = await effective_roles(session, pads, ME)
        for pad, batch_role in zip(pads, batch_roles):
            assert batch_role == await effective_role(session, pad, ME), pad
        for action in ACTIONS:
            expected = [
                await authorize(session, principal, pad, action)
                for pad in pads
            ]
            assert await authorize_many(
                session, principal, pads, action) == expected, action
        # Order is the input order, duplicates included.
        shuffled = list(reversed(pads)) + [pads[5], pads[5]]
        expected = [
            await authorize(session, principal, pad, PadAction.WRITE)
            for pad in shuffled
        ]
        assert await authorize_many(
            session, principal, shuffled, PadAction.WRITE) == expected


async def test_batch_principal_shapes_and_invalid_action(env):
    _, factory = env
    pads = await _seed_cases(factory)
    async with factory() as session:
        expected = await authorize_many(
            session, SimpleNamespace(id=ME), pads, PadAction.WRITE)
        assert await authorize_many(session, ME, pads, "write") == expected
        assert await authorize_many(
            session, SimpleNamespace(id=str(ME)), pads, PadAction.WRITE
        ) == expected
        # Anonymous: public read only, everything else refused.
        anon_read = await authorize_many(session, None, pads, PadAction.READ)
        assert anon_read == [
            await authorize(session, None, pad, PadAction.READ)
            for pad in pads
        ]
        assert await authorize_many(
            session, None, pads, PadAction.WRITE) == [False] * len(pads)
        assert await authorize_many(
            session, SimpleNamespace(id=ME), pads, "fly") == [False] * len(pads)
        assert await authorize_many(
            session, SimpleNamespace(id=ME), [], PadAction.WRITE) == []
        assert await effective_roles(session, [], ME) == []
        assert await effective_roles(session, pads, None) == [None] * len(pads)


async def test_batch_select_count_is_constant(env):
    engine, factory = env
    pads = await _seed_cases(factory)
    principal = SimpleNamespace(id=ME)
    selects = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _cap(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    # Repeat the matrix to candidate-list scale (limit * 3 = 300):
    # the SELECT count must not grow with the list.
    big = (pads * 8)[:300]
    async with factory() as session:
        selects.clear()
        small = await authorize_many(
            session, principal, pads, PadAction.WRITE)
        small_count = len(selects)
        selects.clear()
        large = await authorize_many(
            session, principal, big, PadAction.WRITE)
        large_count = len(selects)
    assert small_count <= 3
    assert large_count == small_count
    assert large == (small * 8)[:300]

    # Owner / public-refused candidates need no grant lookup at all.
    decided = [_pad(owner=ME), _pad(policy="public")]
    async with factory() as session:
        selects.clear()
        assert await authorize_many(
            session, principal, decided, PadAction.WRITE) == [True, False]
        assert selects == []
