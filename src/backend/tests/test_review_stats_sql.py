"""GET /api/review/stats SQL aggregation + bulk-refresh (audit 2026-12-23).

Stats used to load every due_day and every (day, correct) event into
Python (unbounded review history); _upsert_cards/quiz-results ran one
session.refresh per card after commit. These tests pin the exact
response semantics (including quirks: future events count in totals
but not in activity/streak, streak anchored today-or-yesterday) and
the bounded query counts, on the same in-memory SQLite setup as
test_review_router.py.
"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, insert, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.database import get_session
from database.models.flashcard_model import (
    FlashcardStore,
    ReviewEventStore,
    dedupe_key,
)
from database.models.pad_model import PadStore
from dependencies import require_auth
from routers.review_router import review_router

OWNER = uuid4()
OTHER = uuid4()
TODAY = 20_000


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    selects = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _count(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            await conn.run_sync(
                lambda sync: FlashcardStore.__table__.create(sync, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync: ReviewEventStore.__table__.create(sync, checkfirst=True)
            )

    asyncio.run(setup())

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(review_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=OWNER)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, factory=factory, selects=selects)


def _seed(env, cards=(), events=()):
    """cards: (owner, due_day) ; events: (owner, day, correct)."""

    async def run():
        async with env.factory() as session:
            if cards:
                await session.execute(
                    insert(FlashcardStore),
                    [
                        {
                            "id": uuid4(),
                            "owner_id": owner,
                            "question": f"q-{owner}-{i}",
                            "answer": "a",
                            "dedupe_key": dedupe_key(f"q-{owner}-{i}", None),
                            "due_day": due,
                        }
                        for i, (owner, due) in enumerate(cards)
                    ],
                )
            if events:
                await session.execute(
                    insert(ReviewEventStore),
                    [
                        {
                            "id": uuid4(),
                            "owner_id": owner,
                            "card_id": None,
                            "day": day,
                            "rating": 3 if ok else 1,
                            "correct": ok,
                        }
                        for owner, day, ok in events
                    ],
                )
            await session.commit()

    asyncio.run(run())


def _stats(env):
    resp = env.client.get(f"/api/review/stats?today={TODAY}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_stats_empty(env):
    assert _stats(env) == {
        "total": 0,
        "due": {"today": 0, "this_week": 0, "next_week": 0},
        "answered": 0,
        "correct": 0,
        "streak": 0,
        "activity": [
            {"day": d, "answered": 0, "correct": 0}
            for d in range(TODAY - 6, TODAY + 1)
        ],
        "today": TODAY,
    }


def test_stats_due_boundaries_and_owner_isolation(env):
    dues = [TODAY - 100, TODAY - 1, TODAY, TODAY + 1, TODAY + 7,
            TODAY + 8, TODAY + 14, TODAY + 15, TODAY + 365]
    _seed(env, cards=[(OWNER, d) for d in dues] + [(OTHER, TODAY)])
    stats = _stats(env)
    assert stats["total"] == 9
    assert stats["due"] == {"today": 3, "this_week": 2, "next_week": 2}


def test_stats_activity_totals_and_future_quirk(env):
    _seed(env, events=[
        (OWNER, TODAY - 30, True),          # outside activity window
        (OWNER, TODAY - 6, True),
        (OWNER, TODAY - 6, False),
        (OWNER, TODAY, True),
        (OWNER, TODAY, True),
        (OWNER, TODAY, False),
        (OWNER, TODAY + 5, True),           # future: totals only
        (OTHER, TODAY, True),               # other owner: invisible
    ])
    stats = _stats(env)
    assert stats["answered"] == 7
    assert stats["correct"] == 5
    assert stats["activity"][0] == {"day": TODAY - 6, "answered": 2, "correct": 1}
    assert stats["activity"][-1] == {"day": TODAY, "answered": 3, "correct": 2}
    assert all(a["answered"] == 0 for a in stats["activity"][1:-1])


@pytest.mark.parametrize(
    "active_days,expected_streak",
    [
        ([], 0),
        ([TODAY], 1),
        ([TODAY - 2, TODAY - 1, TODAY], 3),          # ending today
        ([TODAY - 3, TODAY - 2, TODAY - 1], 3),      # ending yesterday
        ([TODAY - 5, TODAY - 4, TODAY - 2, TODAY - 1], 2),  # gap breaks
        ([TODAY - 10, TODAY - 9, TODAY - 8], 0),     # stale run
        ([TODAY + 1, TODAY + 2], 0),                 # future only
        ([TODAY - 1, TODAY + 3], 1),                 # future ignored
        (list(range(TODAY - 40, TODAY + 1)), 41),    # long run
        ([TODAY - 1, TODAY - 1, TODAY], 2),          # same day twice
    ],
)
def test_stats_streak(env, active_days, expected_streak):
    _seed(env, events=[(OWNER, d, True) for d in active_days])
    assert _stats(env)["streak"] == expected_streak


def test_stats_query_count_is_bounded(env):
    _seed(
        env,
        cards=[(OWNER, TODAY + (i % 30)) for i in range(500)],
        events=[(OWNER, TODAY - (i % 1000), i % 3 != 0) for i in range(5000)],
    )
    env.selects.clear()
    stats = _stats(env)
    assert stats["total"] == 500
    assert stats["answered"] == 5000
    # cards aggregate + event totals + activity group-by + streak island
    assert len(env.selects) == 4


def test_bulk_save_no_per_card_refresh(env):
    payload = {
        "cards": [
            {"question": f"Question {i} ?", "answer": "A", "origin": "manual"}
            for i in range(50)
        ],
        "today": TODAY,
    }
    env.selects.clear()
    resp = env.client.post("/api/review/cards", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 50
    # Server defaults must be present without any refresh round-trip.
    assert all(c["created_at"] and c["updated_at"] for c in body["cards"])
    # One SELECT (existing-cards lookup); no owned-pad query (no pad_id),
    # no per-card refresh SELECTs.
    assert len(env.selects) == 1


def test_provenance_fill_existing_cards_bulk_reload(env):
    payload = {
        "cards": [
            {"question": f"Gen {i} ?", "answer": "A", "origin": "generated"}
            for i in range(30)
        ],
        "today": TODAY,
    }
    assert env.client.post("/api/review/cards", json=payload).status_code == 200
    fill = {
        "cards": [
            {
                "question": f"Gen {i} ?",
                "answer": "A",
                "origin": "generated",
                "ai_provenance": {"model": "m", "generation_id": f"g{i}"},
            }
            for i in range(30)
        ],
        "today": TODAY,
    }
    env.selects.clear()
    resp = env.client.post("/api/review/cards", json=fill)
    assert resp.status_code == 200, resp.text
    cards = resp.json()["cards"]
    assert all(c["ai_model"] == "m" and c["updated_at"] for c in cards)
    # Existing lookup + ONE bulk populate_existing reload for all 30
    # UPDATEs (updated_at expires on commit), not 30 refreshes.
    assert len(env.selects) == 2


def test_quiz_results_bulk_reload(env):
    payload = {
        "results": [
            {"question": f"Quiz {i} ?", "answer": "A", "correct": i % 2 == 0}
            for i in range(40)
        ],
        "today": TODAY,
    }
    env.selects.clear()
    resp = env.client.post("/api/review/quiz-results", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["graded"] == 40
    assert all(c["created_at"] and c["updated_at"] for c in body["cards"])
    # Existing lookup in _upsert_cards + one bulk reload after grading.
    assert len(env.selects) == 2


@pytest.mark.parametrize(
    "days, due_only, limit, returned, queries",
    [
        ([], False, 200, 0, 1),
        ([-1, 0, 1], False, 200, 3, 1),
        ([-1, 0, 1], False, 3, 3, 2),
        ([-1, 0, 1], False, 1, 1, 2),
        ([-1, 0, 1], True, 200, 2, 2),
        ([1], True, 200, 0, 2),
    ],
)
def test_queue_counts_and_selects(env, days, due_only, limit, returned, queries):
    _seed(env, [(OWNER, TODAY + d) for d in days] + [(OTHER, TODAY)])
    env.selects.clear()
    response = env.client.get(
        "/api/review/queue",
        params={"today": TODAY, "due_only": due_only, "limit": limit},
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data["cards"]) == returned
    assert data["total"] == len(days)
    assert data["due"] == sum(d <= 0 for d in days)
    assert len(env.selects) == queries


def test_queue_counts_only_skips_cards(env):
    _seed(env, [(OWNER, TODAY), (OWNER, TODAY + 1), (OTHER, TODAY)])
    env.selects.clear()
    response = env.client.get(f"/api/review/queue?counts_only=true&today={TODAY}")
    assert response.json() == {"cards": [], "total": 2, "due": 1, "today": TODAY}
    assert len(env.selects) == 1
