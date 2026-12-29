"""Multi-format quiz generation + validation gate (#496).

Two layers, deliberately kept apart:

- The highlight-sourced path through the real HTTP endpoint
  (``POST /api/review/quiz/generate``), against an in-memory SQLite
  database -- same harness style as test_comments.py/test_review_router.py.
  ``PadStore.tags``/``data`` are real Postgres ARRAY/JSONB columns the
  ORM cannot map onto SQLite, so this layer only ever selects the
  narrow projections ``application.highlights``/``application.comments``
  already use (``_get_pad``), never a full pad row.
- The tag/pad_id-sourced resolution, exercised directly against a fake
  session (same technique as
  ``test_robustesse_lot_a.py::test_quiz_bounds_and_dedup_single_query``),
  since that path does select full ``PadStore`` rows for their
  document content.

The central proof the issue asks for -- zero FSRS entry before
validation, entry present after validation, absent after rejection --
is covered by ``test_validate_reject_flow_controls_fsrs_entry`` using
the real deterministic generator output fed through the real
``/api/review/cards`` + ``/api/review/queue`` endpoints.
"""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.comments import HIGHLIGHT
from database.database import get_session
from database.models.flashcard_model import FlashcardStore, ReviewEventStore
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore
from dependencies import require_auth
from routers.review_router import review_router
from services import quiz_generator

OWNER = uuid4()
STRANGER = uuid4()
OWNER_PAD = uuid4()
STRANGER_PAD = uuid4()
OWNER_HIGHLIGHT = uuid4()
STRANGER_HIGHLIGHT = uuid4()
TODAY = 20_500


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
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            for model in (PadCommentStore, PadMemberStore, FolderMemberStore, FlashcardStore, ReviewEventStore):
                await conn.run_sync(lambda sync, m=model: m.__table__.create(sync, checkfirst=True))
            for pad_id, owner_id, title in ((OWNER_PAD, OWNER, "Cours thermo"), (STRANGER_PAD, STRANGER, "Journal privé")):
                await conn.execute(
                    text(
                        "INSERT INTO pad_ws.pads (id, owner_id, display_name, sharing_policy)"
                        " VALUES (:id, :o, :t, 'private')"
                    ),
                    {"id": pad_id.hex, "o": owner_id.hex, "t": title},
                )
            now = "2026-12-29T00:00:00+00:00"
            for hid, pad_id, author_id, quote in (
                (OWNER_HIGHLIGHT, OWNER_PAD, OWNER, "La thermodynamique étudie les transferts d'énergie."),
                (STRANGER_HIGHLIGHT, STRANGER_PAD, STRANGER, "Notes personnelles de Dan, strictement privées."),
            ):
                await conn.execute(
                    text(
                        "INSERT INTO pad_ws.pad_comments"
                        " (id, created_at, updated_at, pad_id, author_id, body, anchor_id, anchor_quote,"
                        " mentioned_user_ids)"
                        " VALUES (:id, :now, :now, :pad, :author, '', :anchor, :quote, '[]')"
                    ),
                    {"id": hid.hex, "now": now, "pad": pad_id.hex, "author": author_id.hex,
                     "anchor": HIGHLIGHT, "quote": quote},
                )

    asyncio.run(setup())
    state = {"user": OWNER}

    async def override_session():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(review_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=state["user"])
    with TestClient(app) as client:
        yield client, state


def as_user(state, user_id):
    state["user"] = user_id


# ── Generation is read-only and respects highlight ownership ──────────

def test_generate_from_owned_highlight_links_source_pad(env):
    client, _state = env
    resp = client.post("/api/review/quiz/generate", json={
        "highlight_ids": [str(OWNER_HIGHLIGHT)], "formats": ["open", "cloze"], "max_questions": 10,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sources_used"] == 1
    assert len(body["questions"]) >= 1
    for question in body["questions"]:
        assert question["pad_id"] == str(OWNER_PAD)
        assert question["highlight_id"] == str(OWNER_HIGHLIGHT)
        assert question["format"] in ("open", "cloze")


def test_generate_drops_strangers_highlight_without_leaking(env):
    client, _state = env
    resp = client.post("/api/review/quiz/generate", json={
        "highlight_ids": [str(STRANGER_HIGHLIGHT)], "formats": ["open"],
    })
    assert resp.status_code == 200, resp.text  # not a 403/404 that would confirm it exists
    body = resp.json()
    assert body["sources_used"] == 0
    assert body["questions"] == []


def test_generate_mixed_batch_keeps_only_owned_source(env):
    client, _state = env
    resp = client.post("/api/review/quiz/generate", json={
        "highlight_ids": [str(OWNER_HIGHLIGHT), str(STRANGER_HIGHLIGHT)], "formats": ["open"],
    })
    body = resp.json()
    assert body["sources_used"] == 1
    assert all(q["pad_id"] == str(OWNER_PAD) for q in body["questions"])


def test_generate_empty_sources_returns_empty_not_error(env):
    client, _state = env
    resp = client.post("/api/review/quiz/generate", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"questions": [], "sources_used": 0}


def test_generation_never_creates_fsrs_entries(env):
    client, _state = env
    client.post("/api/review/quiz/generate", json={
        "highlight_ids": [str(OWNER_HIGHLIGHT)], "formats": list(quiz_generator.FORMATS), "max_questions": 20,
    })
    queue = client.get("/api/review/queue").json()
    assert queue["total"] == 0


# ── The validation gate: draft -> keep -> FSRS, draft -> reject -> nothing ──

def test_validate_reject_flow_controls_fsrs_entry(env):
    client, _state = env
    items = [
        quiz_generator.SourceItem(
            text="La thermodynamique étudie les transferts d'énergie.",
            pad_id=OWNER_PAD, pad_title="Cours thermo", highlight_id=OWNER_HIGHLIGHT,
        ),
        quiz_generator.SourceItem(
            text="Les volcans libèrent du dioxyde de carbone en continu.",
            pad_id=OWNER_PAD, pad_title="Cours thermo",
        ),
        quiz_generator.SourceItem(
            text="Les bactéries colonisent rapidement les surfaces humides.",
            pad_id=OWNER_PAD, pad_title="Cours thermo",
        ),
        quiz_generator.SourceItem(
            text="Les océans régulent le climat planétaire.",
            pad_id=OWNER_PAD, pad_title="Cours thermo",
        ),
    ]
    drafts = quiz_generator.generate_questions(items, formats=["cloze", "qcm"], max_questions=4)
    assert len(drafts) >= 2, "need at least a kept and a rejected draft for this test"
    kept, rejected = drafts[0], drafts[1]

    # Before validation: nothing in the queue at all.
    assert client.get("/api/review/queue").json()["total"] == 0

    # Validate (keep) exactly one question; the other is simply never sent.
    resp = client.post("/api/review/cards", json={"cards": [kept.to_dict()], "today": TODAY})
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 1

    queue = client.get("/api/review/queue").json()
    assert queue["total"] == 1
    saved = queue["cards"][0]
    assert saved["question"] == kept.question
    assert saved["format"] == kept.format
    assert saved["format_data"] == kept.format_data()
    assert saved["pad_id"] == str(OWNER_PAD)

    # The rejected question was never submitted: it never became a card.
    questions_in_queue = {c["question"] for c in queue["cards"]}
    assert rejected.question not in questions_in_queue


def test_qcm_format_data_round_trips_options_and_correct_index(env):
    client, _state = env
    items = [
        quiz_generator.SourceItem(text="Les réseaux de neurones apprennent des représentations.", pad_id=OWNER_PAD),
        quiz_generator.SourceItem(text="Les océans régulent le climat planétaire."),
        quiz_generator.SourceItem(text="Les bactéries colonisent rapidement les surfaces humides."),
        quiz_generator.SourceItem(text="Les volcans libèrent du dioxyde de carbone."),
    ]
    drafts = quiz_generator.generate_questions(items, formats=["qcm"], max_questions=1)
    assert len(drafts) == 1
    draft = drafts[0]
    resp = client.post("/api/review/cards", json={"cards": [draft.to_dict()], "today": TODAY})
    assert resp.status_code == 200, resp.text
    card = resp.json()["cards"][0]
    assert card["format"] == "qcm"
    assert card["format_data"]["options"] == draft.options
    assert card["format_data"]["correct_index"] == draft.correct_index


def test_oversized_format_data_rejected(env):
    client, _state = env
    huge = {"options": ["x" * 2000] * 5}
    resp = client.post("/api/review/cards", json={"cards": [{
        "question": "Q", "answer": "A", "format": "qcm", "format_data": huge,
    }]})
    assert resp.status_code == 422


def test_unknown_format_falls_back_to_open(env):
    client, _state = env
    resp = client.post("/api/review/cards", json={"cards": [{
        "question": "Q", "answer": "A", "format": "not-a-real-format",
    }]})
    assert resp.status_code == 200, resp.text
    card = resp.json()["cards"][0]
    assert card["format"] == "open"
    assert card["format_data"] is None


# ── pad_ids/tags resolution: full PadStore selects are ARRAY/JSONB-typed
# (Postgres-only), so this path is exercised against a fake session,
# the same technique test_robustesse_lot_a.py uses for
# routers.ai.generation._owned_document_pads. ─────────────────────────

def test_generate_quiz_resolves_pad_ids_into_bounded_excerpts():
    from routers.review_router import QuizGenerateIn, generate_quiz

    pad_id = uuid4()
    content = "Premier paragraphe suffisamment long pour être un extrait.\n\n" \
              "Deuxième paragraphe, lui aussi assez long pour compter.\n\ntrop court"
    row = SimpleNamespace(id=pad_id, owner_id=OWNER, display_name="Notes", data={"content": content})

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [row]

    class FakeSession:
        async def execute(self, stmt):
            return FakeResult()

    payload = QuizGenerateIn(pad_ids=[pad_id], formats=["open"], max_questions=5)
    body = asyncio.run(generate_quiz(payload, SimpleNamespace(id=OWNER), FakeSession()))
    assert body["sources_used"] == 2  # the too-short paragraph is dropped
    assert all(q["pad_id"] == str(pad_id) for q in body["questions"])


def test_generate_quiz_resolves_tags_into_bounded_excerpts():
    from routers.review_router import QuizGenerateIn, generate_quiz

    pad_id = uuid4()
    row = SimpleNamespace(id=pad_id, owner_id=OWNER, display_name="Révisions",
                           data={"content": "Un paragraphe assez long pour être retenu comme extrait."})

    class FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [row]

    class FakeSession:
        async def execute(self, stmt):
            return FakeResult()

    payload = QuizGenerateIn(tags=["exam"], formats=["open"], max_questions=5)
    body = asyncio.run(generate_quiz(payload, SimpleNamespace(id=OWNER), FakeSession()))
    assert body["sources_used"] == 1
    assert body["questions"][0]["pad_id"] == str(pad_id)


def test_oral_due_owner_cap_and_grade_replay(env):
    client, state = env
    cards = [
        {"question": f"Question {i}", "answer": "Réponse", "pad_id": str(OWNER_PAD),
         "source_excerpt": "Passage témoin"}
        for i in range(21)
    ]
    cards.insert(0, {"question": "Sans passage", "answer": "Non"})
    assert client.post("/api/review/cards", json={"cards": cards, "today": TODAY}).is_success
    url = f"/api/review/oral?today={TODAY}"
    assert not client.get(f"/api/review/oral?today={TODAY - 1}").json()["cards"]
    items = client.get(url).json()["cards"]
    assert len(items) == 20
    assert all(c["source_excerpt"] == "Passage témoin" and c["reps"] == 0 for c in items)
    grade = f"/api/review/cards/{items[0]['id']}/grade"
    body = {"rating": 3, "today": TODAY, "expected_reps": 0}
    as_user(state, STRANGER)
    assert client.get(url).json() == {"cards": []}
    assert client.post(grade, json=body).status_code == 404
    as_user(state, OWNER)
    assert client.get(url).json()["cards"] == items
    assert client.post(grade, json=body).json()["card"]["reps"] == 1
    assert client.post(grade, json=body).status_code == 409
    queue = client.get("/api/review/queue").json()["cards"]
    assert sum(c["reps"] for c in queue) == 1
