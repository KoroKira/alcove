"""Starter-pad template gallery (issue #57).

Shipped JSON data files are validated strictly here (runtime loading is
tolerant), clone materialization is proven independent, and the API is
exercised with Pad creation stubbed (real Pad.create needs Postgres,
Redis and the membership layer; ownership wiring is asserted on the
stub's recorded arguments).
"""

import json
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependencies import require_auth
from domain.pad_schema import validate_pad_data
from routers import templates_router as router_module
from services.template_gallery import (
    TEMPLATES_DIR,
    get_template,
    load_templates,
    materialize,
    preview_lines,
    public_template,
    validate_template,
)

OWNER = uuid4()


def test_shipped_templates_are_valid_and_cover_required_types():
    files = sorted(TEMPLATES_DIR.glob("*.json"))
    assert len(files) >= 6
    ids = set()
    pad_types = set()
    for path in files:
        tpl = validate_template(json.loads(path.read_text("utf-8")), path.name)
        assert tpl["id"] == path.stem
        assert tpl["id"] not in ids
        ids.add(tpl["id"])
        pad_types.add(tpl["pad_type"])
        # Materialized content (date placeholders substituted, ids
        # regenerated, exactly what a clone stores) must match the pad
        # schema with zero warnings. Raw tpl["data"] still carries
        # {{today}} placeholders, which are not valid pad content.
        assert validate_pad_data(tpl["pad_type"], materialize(tpl)) == []
        # Real content, not an empty shell.
        assert preview_lines(tpl)
    # Issue #57: document / kanban / gantt / flashcards / database.
    assert {"document", "kanban", "gantt", "database"} <= pad_types
    assert any(t.get("flashcards") for t in load_templates())


def test_public_template_hides_full_data_and_localizes():
    tpl = get_template("project-kanban")
    assert tpl is not None
    fr = public_template(tpl, "fr")
    en = public_template(tpl, "en")
    assert fr["title"] != en["title"]
    assert "data" not in fr
    assert fr["preview"]  # real-content miniature lines
    assert public_template(tpl, "xx")["title"] == fr["title"]  # fr fallback


def test_materialize_is_independent_and_regenerates_ids():
    tpl = get_template("project-gantt")
    first = materialize(tpl, today=date(2026, 12, 15))
    second = materialize(tpl, today=date(2026, 12, 15))
    # Dates start at clone day.
    assert first["tasks"][0]["start"] == "2026-12-15"
    assert first["tasks"][-1]["start"] == "2027-01-26"
    # Every internal id regenerated, references follow.
    first_ids = {t["id"] for t in first["tasks"]}
    second_ids = {t["id"] for t in second["tasks"]}
    assert first_ids.isdisjoint(second_ids)
    assert "task-cadrage" not in first_ids
    for task in first["tasks"]:
        for dep in task.get("dependencies", []):
            assert dep in first_ids
    # Mutating a clone never leaks into the template or another clone.
    first["tasks"][0]["name"] = "MUTATED"
    assert tpl["data"]["tasks"][0]["name"] != "MUTATED"
    assert second["tasks"][0]["name"] != "MUTATED"


def test_materialize_database_cell_keys_follow_column_ids():
    tpl = get_template("reading-tracker")
    data = materialize(tpl, today=date(2026, 12, 15))
    col_ids = {c["id"] for c in data["columns"]}
    assert data["groupBy"] in col_ids
    for row in data["rows"]:
        assert set(row["cells"]) <= col_ids


class _FakePad:
    created = None

    def __init__(self, owner_id, display_name):
        self.id = uuid4()
        self.owner_id = owner_id
        self.display_name = display_name
        self.pad_type = "canvas"
        self.data = {}
        self.tags = []
        self.sharing_policy = "private"
        self.whitelist = []

    @classmethod
    async def create(cls, session, owner_id, display_name, created_via=None):
        cls.created = cls(owner_id, display_name)
        return cls.created

    async def save(self, session):
        return self

    def to_dict(self):
        return {
            "id": str(self.id),
            "owner_id": str(self.owner_id),
            "display_name": self.display_name,
            "pad_type": self.pad_type,
            "sharing_policy": self.sharing_policy,
            "whitelist": self.whitelist,
            "tags": self.tags,
            "created_at": None, "updated_at": None, "theme": None,
            "is_scratch": False, "folder": None, "thumbnail_url": None,
            "source_url": None, "source_type": None, "source_author": None,
            "source_transform": None, "ingested_at": None, "created_via": "session",
            "worker_id": None,
            "data": self.data,
        }


@pytest.fixture()
def client(monkeypatch):
    from database.database import get_session

    added = []

    class _Session:
        def add(self, obj):
            added.append(obj)

        async def commit(self):
            return None

    async def override_session():
        yield _Session()

    monkeypatch.setattr(router_module, "Pad", _FakePad)
    monkeypatch.setattr(
        router_module, "schedule_pad_event", lambda *a, **k: None
    )
    app = FastAPI()
    app.include_router(router_module.templates_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=OWNER)
    with TestClient(app) as test_client:
        test_client.added = added
        yield test_client


def test_list_templates(client):
    resp = client.get("/api/templates", params={"locale": "en"})
    assert resp.status_code == 200
    templates = resp.json()["templates"]
    assert len(templates) >= 6
    assert all("data" not in t for t in templates)
    assert {t["pad_type"] for t in templates} >= {
        "document", "kanban", "gantt", "database",
    }


def test_clone_unknown_template_404(client):
    resp = client.post("/api/templates/nope-nope/clone", json={"locale": "fr"})
    assert resp.status_code == 404


def test_clone_creates_private_pad_owned_by_caller(client):
    resp = client.post(
        "/api/templates/project-kanban/clone", json={"locale": "fr"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["template_id"] == "project-kanban"
    assert body["flashcards_created"] == 0
    pad = body["pad"]
    assert pad["owner_id"] == str(OWNER)
    assert pad["pad_type"] == "kanban"
    assert pad["sharing_policy"] == "private"
    assert pad["whitelist"] == []
    assert pad["data"]["columns"]
    assert pad["data"]["schema_version"] == 1


def test_clone_flashcards_land_in_caller_queue(client):
    resp = client.post(
        "/api/templates/study-flashcards/clone", json={"locale": "fr"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["flashcards_created"] == 8
    assert len(client.added) == 8
    for card in client.added:
        assert card.owner_id == OWNER
        assert str(card.pad_id) == body["pad"]["id"]
        assert card.state == "new"
        assert card.origin == "import"
