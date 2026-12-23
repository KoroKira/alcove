"""list_memberships member counts without the N+1 (audit 2026-12-23).

The workspace list is fetched at app mount (and by the MCP
list_workspaces tool); it ran one COUNT round-trip per workspace on
top of the membership query (synthetic dummy: 51 SELECTs / ~19 ms
median for 50 workspaces, 21 / ~9.8 ms for 20). The count is now a
correlated subquery in the same SELECT (1 query, ~1.9 ms at 50),
with the serialized response -- order included -- unchanged.

In-memory SQLite, real ORM models, schema ``pad_ws`` attached.
"""

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.workspaces import list_memberships, serialize_workspace
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

ME, STRANGER = uuid4(), uuid4()
ROLES = ("owner", "admin", "editor", "viewer")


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
            for model in (WorkspaceStore, WorkspaceMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True)
                )

    asyncio.run(setup())
    yield engine, factory
    asyncio.run(engine.dispose())


async def _seed(factory, n_ws):
    """ME in n_ws workspaces (last one default, 1..7 members each),
    plus one foreign workspace ME must never see."""
    base = datetime(2026, 1, 1)
    expected = []
    async with factory() as session:
        for i in range(n_ws):
            ws = WorkspaceStore(
                name=f"WS {i:03d}",
                description=f"desc {i}" if i % 3 else None,
                owner_id=ME if i % 2 == 0 else uuid4(),
                is_default=(i == n_ws - 1),
                created_at=base + timedelta(days=i),
                updated_at=base + timedelta(days=i, hours=1),
            )
            session.add(ws)
            await session.flush()
            count = 1 + (i % 7)
            session.add(WorkspaceMemberStore(
                workspace_id=ws.id, user_id=ME, role=ROLES[i % 4],
            ))
            for _ in range(count - 1):
                session.add(WorkspaceMemberStore(
                    workspace_id=ws.id, user_id=uuid4(), role="viewer",
                ))
            expected.append((ws, ROLES[i % 4], count))
        foreign = WorkspaceStore(
            name="Étranger", owner_id=STRANGER, is_default=False,
            created_at=base, updated_at=base,
        )
        session.add(foreign)
        await session.flush()
        session.add(WorkspaceMemberStore(
            workspace_id=foreign.id, user_id=STRANGER, role="owner",
        ))
        await session.commit()
    # Default first, then created_at ascending -- the historical order.
    expected.sort(key=lambda row: (not row[0].is_default, row[0].created_at))
    return expected


def _capture_selects(engine):
    statements = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    return statements, _capture


async def test_list_memberships_one_query_exact_response(env):
    engine, factory = env
    expected = await _seed(factory, 20)
    statements, capture = _capture_selects(engine)
    try:
        async with factory() as session:
            rows = await list_memberships(session, ME)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    # Anti-N+1 guard: exactly one SELECT, however many workspaces.
    assert len(statements) == 1, statements
    assert [serialize_workspace(ws, member.role, count)
            for ws, member, count in rows] == [
        serialize_workspace(ws, role, count) for ws, role, count in expected
    ]
    assert all(member.user_id == ME for _ws, member, _count in rows)


async def test_list_memberships_empty_and_foreign_only(env):
    _engine, factory = env
    await _seed(factory, 3)
    async with factory() as session:
        assert await list_memberships(session, uuid4()) == []
        stranger_rows = await list_memberships(session, STRANGER)
    assert [(ws.name, member.role, count)
            for ws, member, count in stranger_rows] == [("Étranger", "owner", 1)]
