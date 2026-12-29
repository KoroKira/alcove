"""Morning digest: due cards + dormant folders, no streak, no guilt.

Same SQLite harness as test_review_router (loose pads table, real
flashcard model). Folder dormancy is anchored on real ``now`` by the
endpoint, so seed dates are relative to the test run.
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

from database.database import get_session
from database.models.flashcard_model import FlashcardStore, ReviewEventStore
from database.models.pad_model import PadStore
from dependencies import require_auth
from routers.review_router import review_router

OWNER = uuid4()
OTHER = uuid4()
SECRET_PAD = uuid4()
TODAY = 20_000
NOW = datetime.now(timezone.utc)


def _days_ago(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat()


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
            from database.models.audit_event_model import AuditEventStore
            columns = ", ".join(f'"{c.name}"' for c in AuditEventStore.__table__.columns
                                if c.name != "created_at")
            await conn.execute(text(f"CREATE TABLE pad_ws.audit_events ({columns}, "
                                    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"))
            pad_cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            await conn.run_sync(
                lambda sync: FlashcardStore.__table__.create(sync, checkfirst=True)
            )
            await conn.run_sync(
                lambda sync: ReviewEventStore.__table__.create(sync, checkfirst=True)
            )

            async def pad(name, folder, updated_days_ago, owner=OWNER,
                          scratch=0, deleted=None):
                await conn.execute(
                    text(
                        "INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                        " pad_type, folder, is_scratch, deleted_at, updated_at)"
                        " VALUES (:id, :owner, :name, 'document', :folder,"
                        " :scratch, :deleted, :updated)"
                    ),
                    {
                        "id": (SECRET_PAD if owner == OTHER else uuid4()).hex, "owner": owner.hex, "name": name,
                        "folder": folder, "scratch": scratch,
                        "deleted": deleted, "updated": _days_ago(updated_days_ago),
                    },
                )

            # Dormant: last touch 30 days ago (newest member decides).
            await pad("Cycle de Carnot", "Thermo", 30)
            await pad("Entropie", "Thermo", 45)
            await pad("Notes FAB", "Atelier", 20)
            # Active folder: one recent pad wakes the whole folder.
            await pad("Vieux plan", "Projet actif", 60)
            await pad("Plan du jour", "Projet actif", 1)
            # Never resurfaces: scratch, trashed, someone else's, ungrouped.
            await pad("Brouillon", "Thermo", 90, scratch=1)
            await pad("Jeté", "Corbeille", 90, deleted=_days_ago(2))
            await pad("Secret", "Thermo", 90, owner=OTHER)
            await pad("Sans dossier", None, 100)
            await conn.execute(text("UPDATE pad_ws.pads SET updated_at=:old WHERE "
                                    "display_name IN ('Secret','Jeté','Brouillon')"),
                               {"old": _days_ago(300)})
            await conn.execute(text("UPDATE pad_ws.pads SET verified_at=:verified, "
                                    "verification_expires_at=:expiry WHERE display_name='Entropie'"),
                               {"verified": _days_ago(60), "expiry": _days_ago(10)})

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


def _save(client, question, due_day):
    resp = client.post("/api/review/cards", json={
        "today": TODAY,
        "cards": [{
            "question": question, "answer": "A", "origin": "manual",
            "fsrs": {"due_day": due_day, "stability": 1.0, "difficulty": 5.0,
                     "reps": 1, "lapses": 0, "state": "review",
                     "last_review_day": TODAY - 5},
        }],
    })
    assert resp.status_code == 200, resp.text


def test_digest_due_cards_and_dormant_folders(client):
    _save(client, "Due hier ?", TODAY - 1)
    _save(client, "Due aujourd'hui ?", TODAY)
    _save(client, "Due dans 3 jours ?", TODAY + 3)
    _save(client, "Due dans 30 jours ?", TODAY + 30)

    resp = client.get(f"/api/review/digest?today={TODAY}")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    review = body["review"]
    assert review["total"] == 4
    assert review["due_today"] == 2
    assert review["due_this_week"] == 1
    assert review["next_due_day"] == TODAY - 1
    assert [c["question"] for c in review["due_cards"]] == [
        "Due hier ?", "Due aujourd'hui ?",
    ]
    assert review["due_cards"][0]["overdue_days"] == 1

    folders = {f["folder"]: f for f in body["dormant_folders"]}
    assert set(folders) == {"Thermo", "Atelier"}  # active/trashed/other excluded
    assert body["dormant_folder_count"] == 2
    thermo = folders["Thermo"]
    assert thermo["pad_count"] == 2  # scratch + other owner's pad not counted
    assert thermo["days_dormant"] == 30
    assert [p["title"] for p in thermo["pads"]] == ["Cycle de Carnot", "Entropie"]

    # Anti dark-pattern: the payload carries no streak to protect.
    assert "streak" not in resp.text


def test_digest_empty_is_calm(client):
    body = client.get(f"/api/review/digest?today={TODAY}").json()
    assert body["review"]["due_today"] == 0
    assert body["review"]["due_cards"] == []
    assert body["review"]["next_due_day"] is None


def test_dormant_folders_rotate_daily(client):
    # Thermo (30d) and Atelier (20d) are dormant; limit 1 must not
    # show the same folder two days running.
    day1 = client.get(
        f"/api/review/digest?today={TODAY}&folder_limit=1"
    ).json()["dormant_folders"][0]["folder"]
    day2 = client.get(
        f"/api/review/digest?today={TODAY + 1}&folder_limit=1"
    ).json()["dormant_folders"][0]["folder"]
    assert day1 != day2


def test_digest_truncation_flags_and_exact_counts(client):
    # 7 due cards, default card_limit 5: exact count, honest flag.
    for i in range(7):
        _save(client, f"Due {i} ?", TODAY - i)
    body = client.get(f"/api/review/digest?today={TODAY}").json()
    assert body["review"]["total"] == 7
    assert body["review"]["due_today"] == 7
    assert len(body["review"]["due_cards"]) == 5
    assert body["review"]["due_cards_truncated"] is True
    # Thermo + Atelier dormant, folder_limit 1: count stays exact.
    body = client.get(
        f"/api/review/digest?today={TODAY}&folder_limit=1"
    ).json()
    assert body["dormant_folder_count"] == 2
    assert len(body["dormant_folders"]) == 1
    assert body["dormant_folders_truncated"] is True
    body = client.get(f"/api/review/digest?today={TODAY}").json()
    assert body["dormant_folders_truncated"] is False


def test_digest_queries_are_bounded_aggregates():
    """Regression guard: counts aggregated/grouped in SQL, only the
    displayed rows fetched. Legacy loaded every card (no LIMIT) and
    the 20,000 newest foldered pads, counting in Python."""
    import inspect

    from services import daily_digest

    source = inspect.getsource(daily_digest.build_daily_digest)
    assert "func.count().filter" in source
    assert "group_by(PadStore.folder)" in source
    assert ".limit(card_limit)" in source
    assert ".limit(_PADS_PER_FOLDER)" in source
    assert "20000" not in source


def test_stale_owner_pagination_and_report(client):
    url = "/api/review/stale"
    queue = client.get(url).json()
    assert queue == client.get("/api/review/digest").json()["stale_knowledge"]
    assert client.post(f"{url}/{SECRET_PAD}/snooze").status_code == 404
    assert "Secret" not in str(queue)
    assert queue["expired"] == queue["unverified"] == 1
    assert [r["title"] for r in queue["items"]] == ["Sans dossier", "Entropie"]
    assert client.get(url + "?offset=1").json()["items"] == queue["items"][1:]
    assert client.get(url + "?offset=-1").status_code == 422
    action = f"{url}/{queue['items'][0]['pad_id']}/snooze"
    assert client.post(action).json() == {"days": 7}
    assert client.post(action).status_code == 404
    assert client.get(url).json()["unverified"] == 0


def test_agent_digest_read_only():
    from routers import mcp_router as mcp

    assert mcp._valid_tool_arguments("daily_digest", {"stale_offset": 3})
    for args in ({"verify": True}, {"snooze": 1}, {"stale_offset": -1},
                 {"stale_offset": True}):
        assert not mcp._valid_tool_arguments("daily_digest", args)
    for name in ("verify_pad", "snooze_review"):
        assert name not in mcp._TOOL_HANDLERS
        assert not mcp._valid_tool_arguments(name, {"pad_id": str(uuid4())})
