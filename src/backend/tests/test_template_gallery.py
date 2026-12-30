"""Starter-pad template gallery (issue #57).

Shipped JSON data files are validated strictly here (runtime loading is
tolerant), clone materialization is proven independent, and the API is
exercised with Pad creation stubbed (real Pad.create needs Postgres,
Redis and the membership layer; ownership wiring is asserted on the
stub's recorded arguments).
"""

import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from dependencies import require_auth
from domain.pad_schema import validate_pad_data
from routers import templates_router as router_module
from services.template_gallery import (
    TEMPLATES_DIR,
    TemplateError,
    discover_variable_names,
    find_unresolved_variables,
    get_template,
    load_templates,
    materialize,
    preview_lines,
    public_template,
    resolve_substitution_values,
    resolve_timezone,
    substitute_template_variables,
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


# ── Template variables (#469) ───────────────────────────────────────

def test_substitute_builtins_aliases_and_optional_spaces():
    today = date(2026, 12, 15)
    now = datetime(2026, 12, 15, 9, 30)
    values = resolve_substitution_values(
        {"title": {"fr": "Pad"}}, today=today, now=now, title="Mon pad",
    )
    text = "{{date}}/{{today}} {{heure}}/{{time}} {{ titre }}/{{title}}"
    assert substitute_template_variables(text, values) == (
        "2026-12-15/2026-12-15 09:30/09:30 Mon pad/Mon pad"
    )


def test_substitute_date_offsets_use_the_clone_day():
    values = resolve_substitution_values({}, today=date(2026, 12, 15))
    assert substitute_template_variables("{{today+14d}}", values) == "2026-12-29"
    assert substitute_template_variables("{{today-7d}}", values) == "2026-12-08"


def test_named_variable_provided_default_and_discovery():
    tpl = {
        "variables": [
            {"name": "sujet", "label": "Sujet", "required": True},
            {"name": "lieu", "label": "Lieu", "default": "Aujourd'hui"},
        ],
        "data": {"content": "{{sujet}} — {{lieu}} — {{inconnue}}"},
    }
    values = resolve_substitution_values(tpl, variables={"sujet": "Roadmap"})
    assert substitute_template_variables(tpl["data"]["content"], values) == (
        "Roadmap — Aujourd'hui — {{inconnue}}"
    )
    # A declared default is shipped template content, not a user value:
    # not HTML-escaped (the apostrophe above would otherwise become
    # "&#x27;" and corrupt authored text).
    assert "&#x27;" not in values["lieu"]
    # Discovered (undeclared) name, not re-listed as declared.
    assert discover_variable_names(tpl) == ["inconnue"]


def test_public_template_exposes_declared_then_discovered_variables():
    tpl = get_template("compte-rendu")
    assert tpl is not None
    meta = public_template(tpl, "en")
    by_name = {v["name"]: v for v in meta["variables"]}
    assert by_name["sujet"]["required"] is True
    assert by_name["sujet"]["label"] == "Subject"
    assert by_name["lieu"]["default"] == "Video call"
    # Built-ins never appear in the declared/discovered list.
    assert set(by_name) & {"date", "today", "heure", "time", "titre", "title"} == set()


def test_unknown_placeholder_left_literal():
    values = resolve_substitution_values({})
    assert substitute_template_variables("{{nope}}", values) == "{{nope}}"


def test_single_pass_substituted_value_is_never_rescanned():
    tpl = {"variables": [{"name": "sujet", "label": "Sujet"}]}
    values = resolve_substitution_values(tpl, variables={"sujet": "{{date}}"})
    # The provided value is itself placeholder-shaped text; it is
    # inserted as-is, not interpreted as a second round of templating.
    assert substitute_template_variables("{{sujet}}", values) == "{{date}}"


def test_builtin_not_overridable_by_supplied_variable():
    values = resolve_substitution_values(
        {}, today=date(2026, 12, 15), variables={"date": "pirate"},
    )
    assert substitute_template_variables("{{date}}", values) == "2026-12-15"


def test_materialize_variable_equal_to_old_internal_id_stays_literal():
    tpl = get_template("project-gantt")
    an_old_id = "task-cadrage"
    assert any(t["id"] == an_old_id for t in tpl["data"]["tasks"])
    tpl = {
        **tpl,
        "variables": [{"name": "note", "label": "Note"}],
        "data": {**tpl["data"], "note_field": "{{note}}"},
    }
    data = materialize(tpl, variables={"note": an_old_id})
    # The supplied value equals a pre-regeneration id: the id remap ran
    # on the pristine data before this value was ever inserted, so it
    # is never caught up in the remap.
    assert data["note_field"] == an_old_id
    assert an_old_id not in {t["id"] for t in data["tasks"]}


def test_find_unresolved_variables_excludes_builtins_and_resolved_names():
    values = resolve_substitution_values(
        {"variables": [{"name": "sujet", "label": "Sujet"}]},
        variables={"sujet": "Roadmap"},
    )
    data = substitute_template_variables(
        "{{sujet}} {{date}} {{autre}}", values,
    )
    assert find_unresolved_variables(data) == ["autre"]


def test_validate_template_rejects_bad_variable_declarations():
    base = {
        "id": "test-template", "category": "productivity", "pad_type": "document",
        "title": {"fr": "T", "en": "T"}, "description": {"fr": "D", "en": "D"},
        "data": {"content": "x"},
    }
    with pytest.raises(TemplateError):
        validate_template({**base, "variables": [{"name": "date", "label": "D"}]})
    with pytest.raises(TemplateError):
        validate_template({**base, "variables": [{"name": "1abc", "label": "D"}]})
    with pytest.raises(TemplateError):
        validate_template({**base, "variables": [
            {"name": "sujet", "label": "A"}, {"name": "sujet", "label": "B"},
        ]})
    with pytest.raises(TemplateError):
        validate_template({**base, "variables": [{"name": "sujet"}]})  # no label
    # Valid: accented letter start, hyphen/underscore/digits after.
    validate_template({**base, "variables": [{"name": "numéro-2_bis", "label": "L"}]})


def test_compte_rendu_template_is_valid_and_preview_has_no_braces():
    tpl = get_template("compte-rendu")
    assert tpl is not None
    for locale in ("fr", "en", "es", "de", "zh-CN"):
        assert validate_pad_data(tpl["pad_type"], materialize(tpl, locale)) == []
        for line in preview_lines(tpl, locale):
            assert "{{" not in line and "}}" not in line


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
    async def create(cls, session, owner_id, display_name, created_via=None, workspace_id=None):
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


# ── Clone with variables (#469) ─────────────────────────────────────

def test_clone_required_variable_missing_422_no_pad_created(client):
    created_before = router_module.Pad.created
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={"locale": "fr", "variables": {}},
    )
    assert resp.status_code == 422
    assert "sujet" in resp.json()["detail"]
    assert router_module.Pad.created is created_before  # no pad created


def test_clone_with_title_and_variables_fills_pad(client):
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={
            "locale": "fr",
            "title": "Sync produit",
            "variables": {"sujet": "Roadmap Q1", "participants": "Alex, Sam"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["unresolved_variables"] == []
    pad = body["pad"]
    assert pad["display_name"] == "Sync produit"
    content = pad["data"]["content"]
    assert "Sync produit" in content  # {{titre}}
    assert "Roadmap Q1" in content  # {{sujet}}
    assert "Alex, Sam" in content  # {{participants}}
    assert "Visioconférence" in content  # {{lieu}} declared default


def test_clone_unresolved_optional_variable_reported(client):
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={"locale": "fr", "variables": {"sujet": "Roadmap"}},
    )
    assert resp.status_code == 200
    body = resp.json()
    # "participants" has no default and no supplied value.
    assert body["unresolved_variables"] == ["participants"]
    assert "{{participants}}" in body["pad"]["data"]["content"]


def test_clone_escapes_html_in_variable_value_and_title(client):
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={
            "locale": "fr",
            "title": "<script>alert(1)</script>",
            "variables": {
                "sujet": "<img src=x onerror=alert(1)>",
                "participants": "ok",
            },
        },
    )
    assert resp.status_code == 200
    content = resp.json()["pad"]["data"]["content"]
    assert "<script>" not in content
    assert "<img" not in content
    assert "&lt;script&gt;" in content
    assert "&lt;img src=x onerror=alert(1)&gt;" in content


def test_clone_rejects_invalid_variable_name(client):
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={"locale": "fr", "variables": {"1bad-name": "x", "sujet": "Roadmap"}},
    )
    assert resp.status_code == 422


def test_clone_requires_auth():
    async def _unauthenticated():
        raise HTTPException(status_code=401, detail="Not authenticated")

    app = FastAPI()
    app.include_router(router_module.templates_router)
    app.dependency_overrides[require_auth] = _unauthenticated
    with TestClient(app) as unauth_client:
        resp = unauth_client.post(
            "/api/templates/project-kanban/clone", json={"locale": "fr"}
        )
    assert resp.status_code == 401


def test_clone_literal_placeholder_in_value_not_unresolved(client):
    # A supplied value that literally contains {{foo}} is user text:
    # single-pass substitution keeps it, and it must not be reported
    # as an unresolved template variable.
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={
            "locale": "fr",
            "variables": {"sujet": "{{foo}}", "participants": "Alex"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["unresolved_variables"] == []
    assert "{{foo}}" in body["pad"]["data"]["content"]


# ── User-local {{date}}/{{heure}} (#469) ─────────────────────────────
# Production proof that motivated this: a clone at 06:21 Paris was
# stamped 05:21 because the container clock runs in UTC.

def test_heure_and_date_use_user_timezone_not_utc():
    # 05:21 UTC on 2026-12-29 is 06:21 in Paris (CET, UTC+1).
    instant = datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc)
    values = resolve_substitution_values(
        {}, now=instant, timezone_name="Europe/Paris",
    )
    assert values["heure"] == "06:21"
    assert values["time"] == "06:21"
    assert values["date"] == "2026-12-29"
    assert substitute_template_variables("{{today+1d}}", values) == "2026-12-30"


def test_heure_follows_dst_and_previous_day_timezones():
    # Summer: 05:21 UTC is 07:21 in Paris (CEST, UTC+2).
    summer = datetime(2026, 7, 1, 5, 21, tzinfo=timezone.utc)
    values = resolve_substitution_values(
        {}, now=summer, timezone_name="Europe/Paris",
    )
    assert values["heure"] == "07:21"
    # Same winter instant in Mexico City (UTC-6) is still yesterday:
    # date and heure must move together, never mix two days.
    winter = datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc)
    values = resolve_substitution_values(
        {}, now=winter, timezone_name="America/Mexico_City",
    )
    assert values["heure"] == "23:21"
    assert values["date"] == "2026-12-28"


def test_missing_or_unknown_timezone_falls_back_to_paris_not_utc():
    instant = datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc)
    for name in (None, "", "  ", "Not/AZone", "../etc/passwd"):
        values = resolve_substitution_values(
            {}, now=instant, timezone_name=name,
        )
        assert values["heure"] == "06:21", name
    assert str(resolve_timezone("Europe/Paris")) == "Europe/Paris"
    assert str(resolve_timezone(None)) == "Europe/Paris"


def test_naive_now_is_wall_time_in_user_timezone():
    # Older callers/tests pass a naive now: its HH:MM/day are kept.
    values = resolve_substitution_values(
        {}, now=datetime(2026, 12, 15, 9, 30),
        timezone_name="America/Mexico_City",
    )
    assert values["heure"] == "09:30"
    assert values["date"] == "2026-12-15"


def test_preview_uses_user_timezone():
    tpl = get_template("compte-rendu")
    assert tpl is not None
    instant = datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc)
    lines = preview_lines(tpl, "fr", timezone_name="Europe/Paris", now=instant)
    assert any("2026-12-29" in line and "06:21" in line for line in lines)
    meta = public_template(
        tpl, "fr", timezone_name="America/Mexico_City", now=instant,
    )
    assert any("2026-12-28" in line and "23:21" in line
               for line in meta["preview"])


def test_clone_stamps_user_local_time(client, monkeypatch):
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(router_module, "datetime", _FixedDatetime)
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={
            "locale": "fr",
            "timezone": "Europe/Paris",
            "variables": {"sujet": "Roadmap", "participants": "Alex"},
        },
    )
    assert resp.status_code == 200
    content = resp.json()["pad"]["data"]["content"]
    assert "2026-12-29 à 06:21" in content


def test_clone_unknown_timezone_still_clones_with_paris_fallback(
    client, monkeypatch,
):
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 29, 5, 21, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(router_module, "datetime", _FixedDatetime)
    resp = client.post(
        "/api/templates/compte-rendu/clone",
        json={
            "locale": "fr",
            "timezone": "Not/AZone",
            "variables": {"sujet": "Roadmap", "participants": "Alex"},
        },
    )
    assert resp.status_code == 200
    assert "2026-12-29 à 06:21" in resp.json()["pad"]["data"]["content"]


def test_mcp_clone_uses_bound_workspace_and_gallery_validation(client, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from routers import mcp_router as mcp

    bound = uuid4()
    resolve = AsyncMock(return_value=bound)
    monkeypatch.setattr("application.workspaces.resolve_creation_workspace", resolve)
    create = AsyncMock(side_effect=_FakePad.create)
    monkeypatch.setattr(_FakePad, "create", create)
    gallery = asyncio.run(mcp._tool_list_templates({"locale": "es"}, OWNER, None))
    assert gallery == client.get("/api/templates?locale=es").json()
    result = asyncio.run(mcp._tool_create_pad_from_template(
        {"template_id": "compte-rendu", "variables": {"sujet": "Dummy"}},
        OWNER, None, bound_workspace_id=bound,
    ))
    resolve.assert_awaited_once_with(None, OWNER, None, bound=bound)
    assert create.await_args.kwargs["created_via"] == "agent"
    assert create.await_args.kwargs["workspace_id"] == bound
    assert result["pad_id"] == str(_FakePad.created.id)
    assert "Dummy" in _FakePad.created.data["content"]


def test_page_block_query_is_bounded_before_tag_filter():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from sqlalchemy.dialects import postgresql
    from fastapi import Response

    session = AsyncMock()
    rows = MagicMock()
    rows.all.return_value = [SimpleNamespace(id=uuid4(), display_name=str(i)) for i in range(11)]
    session.execute.return_value = rows
    result = asyncio.run(router_module.template_pages(uuid4(), Response(), "rare", 19, SimpleNamespace(id=OWNER), session))
    assert len(result["pages"]) == 10 and result["has_more"]
    sql = str(session.execute.await_args.args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True},
    ))
    assert sql.index("LIMIT 200") < sql.index("ANY (")
    assert "LIMIT 11 OFFSET 190" in sql and "count(" not in sql.lower()
    assert sql.count("owner_id =") == 2 and sql.count("deleted_at IS NULL") == 2
