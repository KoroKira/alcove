"""Review queue API (#119/#120) against an in-memory SQLite database.

Postgres-only columns (pads ARRAY/JSONB) are stubbed with a loose raw
table carrying the same column names; flashcards/review_events use the
real ORM models. Schema ``pad_ws`` is an attached in-memory database.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.database import get_session
from database.models.flashcard_model import FlashcardStore, ReviewEventStore
from database.models.pad_model import PadStore
from dependencies import require_auth
from routers.review_router import review_router

OWNER = uuid4()
OTHER = uuid4()
PAD_ID = uuid4()
TODAY = 20_000


@pytest.fixture()
def client():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            pad_cols = ", ".join(
                f'"{c.name}"' for c in PadStore.__table__.columns
            )
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            await conn.run_sync(
                lambda sync: FlashcardStore.__table__.create(sync, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync: ReviewEventStore.__table__.create(sync, checkfirst=True)
            )
            await conn.execute(
                text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name) "
                    "VALUES (:id, :owner, 'Cours thermo')"
                ),
                {"id": PAD_ID.hex, "owner": OWNER.hex},
            )

    import asyncio

    asyncio.run(setup())

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(review_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=OWNER)
    with TestClient(app) as test_client:
        yield test_client


def _save(client, cards):
    return client.post("/api/review/cards", json={"cards": cards, "today": TODAY})


def test_save_dedupe_and_queue(client):
    payload = [
        {"question": "Qu'est-ce que l'entropie ?", "answer": "Mesure du désordre",
         "pad_id": str(PAD_ID), "origin": "extract"},
        {"question": "QU'EST-CE QUE L'ENTROPIE", "answer": "doublon normalisé",
         "pad_id": str(PAD_ID), "origin": "extract"},
        {"question": "Deuxième loi ?", "answer": "L'entropie croît",
         "pad_id": str(PAD_ID), "origin": "extract"},
    ]
    resp = _save(client, payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 2  # in-payload normalized duplicate dropped

    # Re-saving the same extraction creates nothing and keeps state.
    resp = _save(client, payload)
    assert resp.json()["created"] == 0
    assert resp.json()["existing"] == 2

    queue = client.get(f"/api/review/queue?today={TODAY}").json()
    assert queue["total"] == 2
    assert queue["due"] == 2
    card = queue["cards"][0]
    assert card["pad_id"] == str(PAD_ID)
    assert card["pad_title"] == "Cours thermo"  # provenance snapshot
    assert card["state"] == "new"


def test_grade_moves_due_date_and_stats(client):
    _save(client, [{"question": "Q1", "answer": "A1", "origin": "manual"}])
    card_id = client.get("/api/review/queue").json()["cards"][0]["id"]
    resp = client.post(
        f"/api/review/cards/{card_id}/grade",
        json={"rating": 3, "today": TODAY},
    )
    assert resp.status_code == 200, resp.text
    card = resp.json()["card"]
    assert card["due_day"] == TODAY + 3  # FSRS Good first interval
    assert card["reps"] == 1

    stats = client.get(f"/api/review/stats?today={TODAY}").json()
    assert stats["due"]["today"] == 0
    assert stats["due"]["this_week"] == 1
    assert stats["answered"] == 1
    assert stats["correct"] == 1
    assert stats["streak"] == 1
    assert stats["activity"][-1] == {"day": TODAY, "answered": 1, "correct": 1}


def test_grade_unknown_or_foreign_card_404(client):
    resp = client.post(
        f"/api/review/cards/{uuid4()}/grade", json={"rating": 3, "today": TODAY}
    )
    assert resp.status_code == 404


def test_localstorage_migration_state_is_kept(client):
    _save(client, [{
        "question": "Déjà révisée", "answer": "Oui", "origin": "extract",
        "fsrs": {"due_day": TODAY + 9, "stability": 9.5, "difficulty": 5.0,
                 "reps": 4, "lapses": 1, "state": "review",
                 "last_review_day": TODAY - 1},
    }])
    card = client.get("/api/review/queue").json()["cards"][0]
    assert card["due_day"] == TODAY + 9
    assert card["reps"] == 4
    assert card["state"] == "review"


def test_quiz_results_feed_queue_errors_first(client):
    resp = client.post("/api/review/quiz-results", json={
        "pad_id": str(PAD_ID),
        "today": TODAY,
        "results": [
            {"question": "Ratée ?", "answer": "A", "correct": False},
            {"question": "Réussie ?", "answer": "B", "correct": True},
        ],
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 2
    assert body["graded"] == 2
    by_q = {c["question"]: c for c in body["cards"]}
    assert by_q["Ratée ?"]["due_day"] == TODAY + 1   # Again resurfaces tomorrow
    assert by_q["Ratée ?"]["state"] == "learning"
    assert by_q["Réussie ?"]["due_day"] == TODAY + 3  # Good
    assert by_q["Ratée ?"]["origin"] == "quiz"
    assert by_q["Ratée ?"]["pad_title"] == "Cours thermo"

    stats = client.get(f"/api/review/stats?today={TODAY}").json()
    assert stats["answered"] == 2
    assert stats["correct"] == 1


def test_unowned_pad_provenance_is_dropped_not_leaked(client):
    _save(client, [{
        "question": "Pad partagé ?", "answer": "A",
        "pad_id": str(uuid4()), "pad_title": "Pad de quelqu'un d'autre",
        "origin": "extract",
    }])
    card = client.get("/api/review/queue").json()["cards"][0]
    assert card["pad_id"] is None
    assert card["pad_title"] == "Pad de quelqu'un d'autre"


def test_delete_card(client):
    _save(client, [{"question": "À supprimer", "answer": "A"}])
    card_id = client.get("/api/review/queue").json()["cards"][0]["id"]
    assert client.delete(f"/api/review/cards/{card_id}").status_code == 200
    assert client.get("/api/review/queue").json()["total"] == 0


def test_ai_card_provenance_and_human_review_trace(client):
    resp = _save(client, [{
        "question": "Q générée ?", "answer": "A", "origin": "generated",
        "ai_provenance": {
            "model": "llama3.2",
            "generated_at": "2026-12-18T03:40:00+00:00",
            "generation_id": "gen-255",
        },
    }, {
        "question": "Q manuelle ?", "answer": "A", "origin": "manual",
        # Provenance on a non-AI origin must never turn it into AI content.
        "ai_provenance": {"model": "llama3.2", "generation_id": "gen-x"},
    }])
    assert resp.status_code == 200, resp.text
    cards = {c["question"]: c for c in resp.json()["cards"]}
    ai = cards["Q générée ?"]
    assert ai["ai_model"] == "llama3.2"
    assert ai["ai_generation_id"] == "gen-255"
    assert ai["ai_generated_at"].startswith("2026-12-18")
    assert ai["reviewed_at"] is None
    manual = cards["Q manuelle ?"]
    assert manual["ai_model"] is None and manual["ai_generation_id"] is None

    # Re-saving with other provenance fills nothing over recorded facts.
    resp = _save(client, [{
        "question": "Q générée ?", "answer": "A", "origin": "generated",
        "ai_provenance": {"model": "autre", "generation_id": "gen-2"},
    }])
    again = resp.json()["cards"][0]
    assert again["ai_model"] == "llama3.2"
    assert again["ai_generation_id"] == "gen-255"

    # Human review is server-stamped (who/when), then clearable.
    resp = client.post(
        f"/api/review/cards/{ai['id']}/review-mark", json={"reviewed": True},
    )
    assert resp.status_code == 200, resp.text
    marked = resp.json()["card"]
    assert marked["reviewed_by_id"] == str(OWNER)
    assert marked["reviewed_at"] is not None
    resp = client.post(
        f"/api/review/cards/{ai['id']}/review-mark", json={"reviewed": False},
    )
    cleared = resp.json()["card"]
    assert cleared["reviewed_by_id"] is None
    assert cleared["reviewed_at"] is None


def test_quiz_results_carry_ai_provenance(client):
    resp = client.post("/api/review/quiz-results", json={
        "results": [{"question": "Q quiz ?", "answer": "A", "correct": False}],
        "ai_provenance": {"model": "qwen3", "generation_id": "gen-quiz"},
        "today": TODAY,
    })
    assert resp.status_code == 200, resp.text
    card = resp.json()["cards"][0]
    assert card["origin"] == "quiz"
    assert card["ai_model"] == "qwen3"
    assert card["ai_generation_id"] == "gen-quiz"
