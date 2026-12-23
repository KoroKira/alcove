"""Backend i18n lot A (2026-12-23): creation defaults, starter
template content and error-detail translation in fr/en/es.

The AST coverage test re-inventories every literal error message in
routers/ + application/ so a new user-visible literal cannot ship
without a catalogue entry.
"""

import ast
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from application.pad_writes import _initial_data
from domain.pad_schema import validate_pad_data
from routers import pad_router as pad_router_module
from routers import templates_router as templates_router_module
from routers.pad_router import NewPadRequest, create_new_pad
from services.i18n import (
    ERROR_MESSAGES,
    ErrorDetailI18nMiddleware,
    database_defaults,
    default_pad_name,
    kanban_column_titles,
    locale_from_accept_language,
    normalize_locale,
    resolve_locale,
    translate_error_detail,
)
from services.template_gallery import (
    TemplateError,
    get_template,
    load_templates,
    localized_flashcards,
    materialize,
    preview_lines,
    public_template,
    validate_template,
)

BACKEND = Path(__file__).resolve().parents[1]


# ── Locale normalisation ────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    ("fr", "fr"), ("fr-FR", "fr"), ("EN_us", "en"), ("es-ES", "es"),
    ("de", "de"), ("zh", "zh-CN"), ("zh-Hans-CN", "zh-CN"),
    ("pt", "fr"), ("", "fr"), (None, "fr"), (42, "fr"),
])
def test_normalize_locale(value, expected):
    assert normalize_locale(value) == expected


@pytest.mark.parametrize("header,expected", [
    (None, None), ("", None), ("*", None), ("pt-BR,pt;q=0.9", None),
    ("es-ES,es;q=0.9,en;q=0.8", "es"),
    ("en;q=0.5,fr;q=0.9", "fr"),
    ("de-DE,de;q=0.9", "de"),
    ("zh-CN,zh;q=0.9", "zh-CN"),
    ("fr;q=0,en;q=0.5", "en"),
    ("xx, es", "es"),
])
def test_locale_from_accept_language(header, expected):
    assert locale_from_accept_language(header) == expected


def test_resolve_locale_precedence():
    assert resolve_locale("es", "en") == "es"
    assert resolve_locale(None, "en-US") == "en"
    assert resolve_locale("", None) == "fr"
    assert resolve_locale("pt", None) == "fr"


# ── Creation defaults ───────────────────────────────────────────────

def test_french_defaults_are_the_historical_strings():
    assert default_pad_name("canvas", "fr") == "Page de dessin"
    assert default_pad_name("document", None) == "Nouveau document"
    assert default_pad_name("kanban", "fr") == "Nouveau kanban"
    assert default_pad_name("gantt", "fr") == "Nouveau gantt"
    assert default_pad_name("latex", "fr") == "Nouveau LaTeX"
    assert default_pad_name("database", "fr") == "Nouvelle base de données"
    assert kanban_column_titles("fr") == ("À faire", "En cours", "Terminé")
    assert database_defaults("fr") == {
        "name": "Nom", "status": "Statut", "notes": "Notes", "todo": "À faire",
    }


@pytest.mark.parametrize("locale,canvas,kanban_titles", [
    ("en", "Drawing page", ("To do", "In progress", "Done")),
    ("es", "Página de dibujo", ("Por hacer", "En curso", "Terminado")),
    ("de", "Zeichenseite", ("Zu erledigen", "In Arbeit", "Fertig")),
    ("zh-CN", "绘图页", ("待办", "进行中", "已完成")),
])
def test_localized_defaults(locale, canvas, kanban_titles):
    assert default_pad_name("canvas", locale) == canvas
    assert kanban_column_titles(locale) == kanban_titles
    assert default_pad_name("unknown-type", locale) == canvas


def test_initial_data_kanban_locale_and_database_shape():
    owner = uuid4()
    fr = _initial_data(owner, "kanban", None)
    assert [c["title"] for c in fr["columns"]] == ["À faire", "En cours", "Terminé"]
    es = _initial_data(owner, "kanban", None, "es")
    assert [c["title"] for c in es["columns"]] == ["Por hacer", "En curso", "Terminado"]
    assert [c["id"] for c in es["columns"]] == ["col-1", "col-2", "col-3"]
    # The pad_writes database shape stays empty whatever the locale
    # (only the legacy route seeds named columns).
    assert _initial_data(owner, "database", None, "es") == {
        "columns": [], "rows": [], "groupBy": None,
    }


class _FakeCreatedPad:
    def __init__(self, display_name, owner_id=None):
        self.id = uuid4()
        self.owner_id = owner_id or uuid4()
        self.display_name = display_name
        self.pad_type = "canvas"
        self.data = {}
        self.folder = None
        self.tags = []
        self.source_url = None
        self._store = SimpleNamespace(source_url=None)

    @classmethod
    async def create(cls, session, owner_id, display_name, **kwargs):
        return cls(display_name, owner_id)

    async def save(self, session):
        return self

    def to_dict(self):
        return {
            "id": str(self.id),
            "owner_id": str(uuid4()),
            "display_name": self.display_name,
            "pad_type": self.pad_type,
            "sharing_policy": "private",
            "whitelist": [],
            "tags": self.tags,
            "created_at": None, "updated_at": None, "theme": None,
            "is_scratch": False, "folder": self.folder,
            "thumbnail_url": None,
            "source_url": None, "source_type": None, "source_author": None,
            "source_transform": None, "ingested_at": None,
            "created_via": "session",
            "worker_id": None,
            "data": self.data,
        }


@pytest.fixture()
def fake_pad_creation(monkeypatch):
    monkeypatch.setattr(pad_router_module, "Pad", _FakeCreatedPad)
    monkeypatch.setattr(pad_router_module, "_schedule_indexing", lambda pad_id: None)
    monkeypatch.setattr(
        pad_router_module, "schedule_pad_event", lambda *a, **k: None
    )
    return SimpleNamespace(id=uuid4())


async def test_create_new_pad_spanish_defaults(fake_pad_creation):
    created = await create_new_pad(
        NewPadRequest(pad_type="kanban", locale="es"),
        fake_pad_creation, object(), None,
    )
    assert created["display_name"] == "Nuevo kanban"
    assert [c["title"] for c in created["data"]["columns"]] == [
        "Por hacer", "En curso", "Terminado",
    ]


async def test_create_new_pad_accept_language_fallback(fake_pad_creation):
    created = await create_new_pad(
        NewPadRequest(pad_type="database"),
        fake_pad_creation, object(), None,
        accept_language="en-US,en;q=0.9",
    )
    assert created["display_name"] == "New database"
    assert [c["name"] for c in created["data"]["columns"]] == [
        "Name", "Status", "Notes",
    ]
    assert created["data"]["rows"][0]["cells"]["c-status"] == "To do"
    assert created["data"]["groupBy"] == "c-status"


async def test_create_new_pad_no_locale_stays_french(fake_pad_creation):
    created = await create_new_pad(
        NewPadRequest(pad_type="database"),
        fake_pad_creation, object(), None,
    )
    assert created["display_name"] == "Nouvelle base de données"
    assert [c["name"] for c in created["data"]["columns"]] == [
        "Nom", "Statut", "Notes",
    ]
    assert created["data"]["rows"][0]["cells"]["c-status"] == "À faire"


async def test_create_new_pad_idempotent_path_passes_locale(
    fake_pad_creation, monkeypatch
):
    recorded = {}
    pad_id = uuid4()

    class _FakeService:
        def __init__(self, session):
            pass

        async def create_pad(self, principal, **kwargs):
            recorded.update(kwargs)
            return {"id": str(pad_id)}, False

    async def fake_get_by_id(session, wanted):
        return _FakeCreatedPad(recorded["display_name"])

    monkeypatch.setattr(
        "application.pad_writes.PadWriteService", _FakeService
    )
    monkeypatch.setattr(
        pad_router_module.Pad, "get_by_id", staticmethod(fake_get_by_id),
        raising=False,
    )
    created = await create_new_pad(
        NewPadRequest(pad_type="kanban", locale="es"),
        fake_pad_creation, object(), "idem-key-1",
    )
    assert recorded["locale"] == "es"
    assert recorded["display_name"] == "Nuevo kanban"
    assert created["display_name"] == "Nuevo kanban"


# ── Starter templates ───────────────────────────────────────────────

def _collect_ids(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "id" and isinstance(item, str):
                found.add(item)
            else:
                _collect_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect_ids(item, found)
    return found


def _placeholders(value):
    return sorted(re.findall(r"\{\{today[^}]*\}\}", json.dumps(value)))


def test_all_templates_have_en_es_content_variants():
    templates = load_templates()
    assert len(templates) == 7
    for tpl in templates:
        assert set(tpl.get("data_i18n", {})) == {"en", "es"}, tpl["id"]
        for locale in ("en", "es"):
            variant = tpl["data_i18n"][locale]
            # Same structure: identical internal ids and date
            # placeholders as the French reference.
            assert _collect_ids(variant) == _collect_ids(tpl["data"]), tpl["id"]
            assert _placeholders(variant) == _placeholders(tpl["data"]), tpl["id"]
            # Materialised variant is schema-clean, like the French.
            data = materialize(tpl, locale, today=date(2026, 12, 23))
            assert validate_pad_data(tpl["pad_type"], data) == [], tpl["id"]


def test_materialize_locales_and_french_fallback():
    kanban = get_template("project-kanban")
    es = materialize(kanban, "es", today=date(2026, 12, 23))
    assert [c["title"] for c in es["columns"]] == [
        "Backlog", "Por hacer", "En curso", "Terminado",
    ]
    en = materialize(kanban, "en", today=date(2026, 12, 23))
    assert en["columns"][1]["cards"][0]["title"] == "Throwaway prototype"
    # No de/zh-CN content variant yet: French fallback, not a crash.
    de = materialize(kanban, "de", today=date(2026, 12, 23))
    assert de["columns"][1]["title"] == "À faire"
    fr = materialize(kanban, today=date(2026, 12, 23))
    assert fr["columns"][1]["title"] == "À faire"

    gantt = materialize(get_template("project-gantt"), "es", today=date(2026, 12, 23))
    assert gantt["tasks"][0]["name"] == "Definición y alcance"
    assert gantt["tasks"][0]["start"] == "2026-12-23"

    reading = materialize(get_template("reading-tracker"), "en")
    assert [c["name"] for c in reading["columns"]] == [
        "Title", "Author", "Status", "Rating /5", "One-sentence summary",
    ]

    course = materialize(get_template("course-notes"), "es")
    assert course["content"].startswith("# Clase")


def test_preview_and_public_template_follow_locale():
    kanban = get_template("project-kanban")
    assert any("Por hacer" in line for line in preview_lines(kanban, "es"))
    assert any("À faire" in line for line in preview_lines(kanban))
    public_es = public_template(kanban, "es")
    assert public_es["title"] == "Kanban de proyecto"
    assert any("Por hacer" in line for line in public_es["preview"])
    assert "data" not in public_es and "data_i18n" not in public_es


def test_localized_flashcards():
    tpl = get_template("study-flashcards")
    assert set(tpl["flashcards_i18n"]) == {"en", "es"}
    es = localized_flashcards(tpl, "es")
    assert len(es) == len(tpl["flashcards"]) == 8
    assert es[0]["question"].startswith("¿Por qué ponerse a prueba")
    assert localized_flashcards(tpl, "de") == tpl["flashcards"]


def test_validate_template_rejects_bad_i18n_variants():
    tpl = json.loads(json.dumps(get_template("study-flashcards")))
    tpl["data_i18n"] = {"xx": {"content": "…"}}
    with pytest.raises(TemplateError):
        validate_template(tpl, "bad.json")

    tpl = json.loads(json.dumps(get_template("study-flashcards")))
    tpl["flashcards_i18n"] = {"en": tpl["flashcards_i18n"]["en"][:2]}
    with pytest.raises(TemplateError):
        validate_template(tpl, "bad.json")

    tpl = json.loads(json.dumps(get_template("course-notes")))
    tpl["data_i18n"] = {"en": "not an object"}
    with pytest.raises(TemplateError):
        validate_template(tpl, "bad.json")


def test_clone_template_spanish_content_and_flashcards(monkeypatch):
    from database.database import get_session
    from dependencies import require_auth

    owner = uuid4()
    added = []

    class _Session:
        def add(self, obj):
            added.append(obj)

        async def commit(self):
            return None

    async def override_session():
        yield _Session()

    monkeypatch.setattr(templates_router_module, "Pad", _FakeCreatedPad)
    monkeypatch.setattr(
        templates_router_module, "schedule_pad_event", lambda *a, **k: None
    )
    app = FastAPI()
    app.include_router(templates_router_module.templates_router)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=owner)
    with TestClient(app) as client:
        resp = client.post(
            "/api/templates/study-flashcards/clone", json={"locale": "es"}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["pad"]["display_name"] == "Mazo de estudio con flashcards"
        assert body["pad"]["data"]["content"].startswith("# Estudiar con eficacia")
        assert body["flashcards_created"] == 8
        assert added[0].question.startswith("¿Por qué ponerse a prueba")

        listing = client.get("/api/templates", params={"locale": "es"})
        kanban = next(
            t for t in listing.json()["templates"] if t["id"] == "project-kanban"
        )
        assert any("Por hacer" in line for line in kanban["preview"])


# ── Error catalogue coverage (AST inventory) ────────────────────────

_APP_ERRORS = {
    "ApplicationError", "ResourceNotFoundError", "PermissionDeniedError",
    "ConflictError", "PreconditionRequiredError", "ValidationError",
}


def _error_inventory():
    literals, templates = set(), set()
    for scope in ("routers", "application"):
        for path in sorted((BACKEND / scope).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = (
                    func.id if isinstance(func, ast.Name)
                    else func.attr if isinstance(func, ast.Attribute)
                    else None
                )
                arg = None
                if name == "HTTPException":
                    arg = next(
                        (kw.value for kw in node.keywords if kw.arg == "detail"),
                        node.args[1] if len(node.args) >= 2 else None,
                    )
                elif name in _APP_ERRORS and node.args:
                    arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    literals.add(arg.value)
                elif isinstance(arg, ast.JoinedStr):
                    templates.add("".join(
                        part.value if isinstance(part, ast.Constant) else "{}"
                        for part in arg.values
                    ))
    return literals, templates


def test_every_literal_error_message_is_in_the_catalogue():
    literals, _ = _error_inventory()
    # Inventory guard: 168 literals at 2026-12-23 (it shrinks when a
    # surface localizes its messages elsewhere, e.g. the invite page).
    assert len(literals) >= 160
    missing = sorted(m for m in literals if m not in ERROR_MESSAGES)
    assert missing == []
    for message in literals:
        for locale in ("fr", "en", "es"):
            translated = translate_error_detail(message, locale)
            assert isinstance(translated, str) and translated.strip()


def test_every_fstring_error_template_has_a_pattern():
    _, templates = _error_inventory()
    assert len(templates) >= 32
    for template in templates:
        sample = template
        index = 1
        while "{}" in sample:
            sample = sample.replace("{}", f"VAL{index}", 1)
            index += 1
        changed = [
            locale for locale in ("fr", "en", "es")
            if translate_error_detail(sample, locale) != sample
        ]
        # Source language stays, the other two must translate.
        assert len(changed) >= 2, template


def test_translate_error_detail_passthrough():
    assert translate_error_detail("Pad not found", "fr") == "Pad introuvable"
    assert translate_error_detail("Pad introuvable", "es") == "Pad no encontrado"
    assert translate_error_detail("Pad not found", "en") == "Pad not found"
    # de/zh-CN and unknown wording are left alone.
    assert translate_error_detail("Pad not found", "de") == "Pad not found"
    assert translate_error_detail("Something bespoke", "es") == "Something bespoke"
    detail = {"code": "not_found", "message": "Pad not found"}
    assert translate_error_detail(detail, "es") is detail
    assert translate_error_detail(["x"], "fr") == ["x"]
    assert translate_error_detail(None, "fr") is None


# ── Middleware ──────────────────────────────────────────────────────

def _error_app():
    app = FastAPI()

    @app.get("/missing")
    async def missing():
        raise HTTPException(status_code=404, detail="Pad not found")

    @app.get("/french")
    async def french():
        raise HTTPException(status_code=400, detail="Fichier trop volumineux")

    @app.get("/object-detail")
    async def object_detail():
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message": "Pad not found"},
        )

    @app.get("/ok")
    async def ok():
        return {"detail": "Pad not found"}

    app.add_middleware(ErrorDetailI18nMiddleware)
    return app


def test_middleware_translates_per_accept_language():
    with TestClient(_error_app(), raise_server_exceptions=False) as client:
        fr = client.get("/missing", headers={"Accept-Language": "fr-FR"})
        assert fr.status_code == 404
        assert fr.json() == {"detail": "Pad introuvable"}
        assert "Accept-Language" in fr.headers.get("vary", "")

        es = client.get("/missing", headers={"Accept-Language": "es-ES,es;q=0.9"})
        assert es.json() == {"detail": "Pad no encontrado"}

        en = client.get("/french", headers={"Accept-Language": "en"})
        assert en.json() == {"detail": "File too large"}

        es_fr = client.get("/french", headers={"Accept-Language": "es"})
        assert es_fr.json() == {"detail": "Archivo demasiado grande"}


def test_middleware_without_header_is_unchanged():
    with TestClient(_error_app(), raise_server_exceptions=False) as client:
        resp = client.get("/missing")
        assert resp.status_code == 404
        assert resp.json() == {"detail": "Pad not found"}
        assert "vary" not in resp.headers
        # Unsupported language: also untouched.
        resp = client.get("/missing", headers={"Accept-Language": "pt-BR"})
        assert resp.json() == {"detail": "Pad not found"}
        # de is supported for creation defaults but has no error
        # catalogue yet: original wording, honestly.
        resp = client.get("/missing", headers={"Accept-Language": "de"})
        assert resp.json() == {"detail": "Pad not found"}


def test_middleware_never_touches_object_detail_or_success():
    with TestClient(_error_app(), raise_server_exceptions=False) as client:
        resp = client.get(
            "/object-detail", headers={"Accept-Language": "es"}
        )
        assert resp.status_code == 404
        assert resp.json() == {
            "detail": {"code": "not_found", "message": "Pad not found"}
        }
        resp = client.get("/ok", headers={"Accept-Language": "es"})
        assert resp.status_code == 200
        assert resp.json() == {"detail": "Pad not found"}


def test_middleware_handles_chunked_error_body():
    async def chunked_app(scope, receive, send):
        body = json.dumps({"detail": "Pad not found"}).encode()
        await send({
            "type": "http.response.start",
            "status": 404,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({
            "type": "http.response.body",
            "body": body[:10],
            "more_body": True,
        })
        await send({"type": "http.response.body", "body": body[10:]})

    app = ErrorDetailI18nMiddleware(chunked_app)
    # No context manager: the bare ASGI app has no lifespan handler.
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/", headers={"Accept-Language": "fr"})
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Pad introuvable"}
    assert int(resp.headers["content-length"]) == len(resp.content)
