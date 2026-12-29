"""Per-folder concept-graph opt-in (#498).

Default off everywhere; a folder's content concepts (#341/#343) are
computed and returned only once its owner turns this on, scoped to
that owner's own pads in that exact folder. Covers: opt-in folder
surfaces concepts linked to real passages, a non-opted folder stays
at zero concepts with its wikilink graph unchanged, disabling removes
concepts cleanly, hiding one concept persists and is reversible, caps
hold on an oversized fixture, and a stranger/other-workspace user sees
nothing (no concepts, no passages, no setting, no hidden list).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException


async def _user(session, label):
    from database.models import UserStore

    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, *, folder=None, terms=(), tags=()):
    from application.membership import MembershipService
    from database.models import PadStore

    pad = PadStore(
        id=uuid4(), owner_id=owner, display_name=name,
        data={"content": f"Un texte qui parle de {' '.join(terms)}.", "format": "markdown"},
        pad_type="document", sharing_policy="private", whitelist=[],
        tags=list(tags), content_terms=list(terms), folder=folder,
    )
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    await session.refresh(pad)
    return pad


async def _cuisine_pads(session, owner, folder, n=4):
    pads = []
    for i in range(n):
        pads.append(await _pad(
            session, owner, f"Recette {i}", folder=folder,
            terms=["fromage", "cuisine"],
        ))
    return pads


# ---------------------------------------------------------- unit

def test_clean_concept_label_rejects_empty_and_long():
    from application.errors import ValidationError
    from application.folder_concepts import clean_concept_label

    assert clean_concept_label("  Fromage  ") == "fromage"
    with pytest.raises(ValidationError):
        clean_concept_label("")
    with pytest.raises(ValidationError):
        clean_concept_label("x" * 81)


def test_folder_concepts_migration_upgrade_downgrade_roundtrip():
    """f470c creates both tables on a bare schema, drops cleanly."""
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    path = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
            / "f471c0ffee027_folder_concepts.py")
    spec = importlib.util.spec_from_file_location("mig_f470", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f471c0ffee027"
    assert mig.down_revision == "f470c0ffee026"

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent replay
            names = inspect(conn).get_table_names(schema="pad_ws")
            assert "folder_concept_settings" in names
            assert "graph_concept_hides" in names
            assert {c["name"] for c in inspect(conn).get_columns(
                "folder_concept_settings", schema="pad_ws")} == {
                "owner_id", "folder", "enabled", "created_at", "updated_at"}
            assert {c["name"] for c in inspect(conn).get_columns(
                "graph_concept_hides", schema="pad_ws")} == {
                "owner_id", "folder", "label", "created_at"}
            mig.downgrade()
            names = inspect(conn).get_table_names(schema="pad_ws")
            assert "folder_concept_settings" not in names
            assert "graph_concept_hides" not in names
            mig.downgrade()  # idempotent


def test_find_term_passages_bounded_and_anchored():
    from services.content_terms import find_term_passages

    text = "Avant. " + "x" * 200 + " fromage affiné " + "y" * 200 + " fromage encore."
    passages = find_term_passages(text, "fromage", max_passages=2, excerpt_radius=20)
    assert len(passages) == 2
    for p in passages:
        assert "fromage" in p["excerpt"].lower()
        assert text[p["position"]:p["position"] + 7].lower() == "fromage"
    # Absent term: no passage, no crash.
    assert find_term_passages(text, "inexistant") == []
    assert find_term_passages("", "fromage") == []


# ---------------------------------------------------- integration

@pytest.mark.integration
async def test_optin_folder_concepts_linked_to_passages(integration_session):
    """Dossier opt-in: concepts present, each traceable to a real passage."""
    from application.folder_concepts import (
        concept_passages,
        get_folder_concept_setting,
        set_folder_concept_setting,
    )

    owner = await _user(integration_session, "owner")
    await _cuisine_pads(integration_session, owner, "Cuisine")

    # Default: disabled, no concepts even though pads qualify.
    setting = await get_folder_concept_setting(integration_session, owner, "Cuisine")
    assert setting == {"folder": "Cuisine", "enabled": False}

    from routers.pad_router import get_folder_graph
    from types import SimpleNamespace

    off = await get_folder_graph(
        folder="Cuisine", user=SimpleNamespace(id=owner), session=integration_session)
    assert off["enabled"] is False
    assert off["concepts"] == []
    assert len(off["nodes"]) == 4  # wikilink graph still shows the pads

    await set_folder_concept_setting(integration_session, owner, "Cuisine", True)
    on = await get_folder_graph(
        folder="Cuisine", user=SimpleNamespace(id=owner), session=integration_session)
    assert on["enabled"] is True
    labels = {c["label"] for c in on["concepts"]}
    assert "fromage" in labels and "cuisine" in labels
    fromage = next(c for c in on["concepts"] if c["label"] == "fromage")
    assert fromage["count"] == 4

    passages = await concept_passages(integration_session, owner, "Cuisine", "fromage")
    assert passages is not None
    assert passages["passages"], "concept must point to at least one real passage"
    assert passages["truncated"] is False
    for passage in passages["passages"]:
        assert "fromage" in passage["excerpt"].lower()
        assert passage["pad_id"]
        assert passage["pad_title"].startswith("Recette")


@pytest.mark.integration
async def test_non_optin_folder_zero_concepts_wikilinks_unchanged(integration_session):
    """Dossier non opt-in: zéro concept, wikilinks inchangés."""
    from routers.pad_router import get_folder_graph, get_knowledge_graph
    from types import SimpleNamespace

    owner = await _user(integration_session, "owner")
    own_pads = await _cuisine_pads(integration_session, owner, "Jardin")

    user = SimpleNamespace(id=owner)
    folder_view = await get_folder_graph(folder="Jardin", user=user, session=integration_session)
    assert folder_view["enabled"] is False
    assert folder_view["concepts"] == []

    # The default whole-library graph is untouched by any #498 code
    # path: same node/edge/concept shape as before this lot.
    whole = await get_knowledge_graph(user=user, session=integration_session)
    assert whole["mode"] == "pads"
    own_ids = {str(p.id) for p in own_pads}
    assert own_ids <= {n["id"] for n in whole["nodes"]}
    assert len([n for n in whole["nodes"] if n["id"] in own_ids]) == 4
    assert "concepts" in whole and "folder" not in whole


@pytest.mark.integration
async def test_disabling_removes_concepts_cleanly(integration_session):
    """Désactivation propre: les concepts disparaissent, pas d'orphelins."""
    from application.folder_concepts import set_folder_concept_setting
    from routers.pad_router import get_folder_graph
    from types import SimpleNamespace

    owner = await _user(integration_session, "owner")
    await _cuisine_pads(integration_session, owner, "Cuisine")
    user = SimpleNamespace(id=owner)

    await set_folder_concept_setting(integration_session, owner, "Cuisine", True)
    on = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert on["concepts"] != []

    await set_folder_concept_setting(integration_session, owner, "Cuisine", False)
    off = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert off["concepts"] == []
    assert off["enabled"] is False
    # Pads and wikilink nodes are untouched by the toggle.
    assert len(off["nodes"]) == len(on["nodes"]) == 4

    # Réactivation cohérente: recomputes the same concepts fresh.
    await set_folder_concept_setting(integration_session, owner, "Cuisine", True)
    back_on = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert {c["label"] for c in back_on["concepts"]} == {c["label"] for c in on["concepts"]}


@pytest.mark.integration
async def test_hide_concept_one_gesture_persistent_and_reversible(integration_session):
    """Masquage en un geste: persistant, réversible, ne touche pas les pads."""
    from application.folder_concepts import set_concept_hidden, set_folder_concept_setting
    from routers.pad_router import get_folder_graph
    from types import SimpleNamespace

    owner = await _user(integration_session, "owner")
    await _cuisine_pads(integration_session, owner, "Cuisine")
    user = SimpleNamespace(id=owner)
    await set_folder_concept_setting(integration_session, owner, "Cuisine", True)

    before = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert "fromage" in {c["label"] for c in before["concepts"]}

    hidden = await set_concept_hidden(integration_session, owner, "Cuisine", "fromage", True)
    assert hidden == ["fromage"]
    after_hide = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert "fromage" not in {c["label"] for c in after_hide["concepts"]}
    assert "cuisine" in {c["label"] for c in after_hide["concepts"]}  # untouched sibling
    assert after_hide["hidden"] == ["fromage"]
    # Pads/wikilinks never touched by hiding.
    assert len(after_hide["nodes"]) == 4

    # Idempotent, and reversible.
    assert await set_concept_hidden(
        integration_session, owner, "Cuisine", "fromage", True) == ["fromage"]
    unhidden = await set_concept_hidden(
        integration_session, owner, "Cuisine", "fromage", False)
    assert unhidden == []
    after_unhide = await get_folder_graph(folder="Cuisine", user=user, session=integration_session)
    assert "fromage" in {c["label"] for c in after_unhide["concepts"]}


@pytest.mark.integration
async def test_caps_hold_on_oversized_fixture(integration_session, monkeypatch):
    """Caps durs: concepts/réponse, passages et pads de dossier restent
    bornés, jamais proportionnels à la taille du dossier."""
    from services.content_terms import MAX_CONTENT_CONCEPTS
    import application.folder_concepts as folder_concepts_module
    from application.folder_concepts import (
        CONCEPT_PASSAGE_PAD_CAP,
        concept_passages,
        set_folder_concept_setting,
    )
    from routers.pad_router import get_folder_graph
    from types import SimpleNamespace

    owner = await _user(integration_session, "owner")
    # 30 distinct candidate concepts ("sujetN", df=4 each) plus
    # "fromage" shared by 20 of the 120 pads: both qualify
    # (MIN_CONCEPT_PADS <= df <= MAX_CONCEPT_SHARE ceiling), so the
    # 31 candidates exercise the per-response concept cap, and
    # fromage's 20 members exercise the passage pad cap.
    for i in range(30):
        for j in range(4):
            terms = ["sujet" + str(i)]
            if i < 5 and j < 4:
                terms.append("fromage")
            await _pad(
                integration_session, owner, f"Note {i}-{j}", folder="Volumineux",
                terms=terms,
            )
    user = SimpleNamespace(id=owner)
    await set_folder_concept_setting(integration_session, owner, "Volumineux", True)

    graph = await get_folder_graph(folder="Volumineux", user=user, session=integration_session)
    assert len(graph["concepts"]) <= MAX_CONTENT_CONCEPTS
    assert len(graph["concepts"]) < 31  # the cap actually triggered
    fromage = next(c for c in graph["concepts"] if c["label"] == "fromage")
    assert fromage["count"] == 20  # exact count, never silently wrong

    passages = await concept_passages(integration_session, owner, "Volumineux", "fromage")
    assert passages is not None
    pad_ids_touched = {p["pad_id"] for p in passages["passages"]}
    assert len(pad_ids_touched) <= CONCEPT_PASSAGE_PAD_CAP
    assert passages["truncated"] is True  # 20 members, past the pad cap of 8

    # Folder pad cap (#498): shrunk here instead of creating 2000+
    # rows -- same monkeypatch convention as GRAPH_NODE_CAP in
    # test_graph_themes.py. truncated is reported honestly, never
    # silent.
    monkeypatch.setattr(folder_concepts_module, "FOLDER_CONCEPT_PAD_CAP", 50)
    capped = await get_folder_graph(folder="Volumineux", user=user, session=integration_session)
    assert len(capped["nodes"]) == 50
    assert capped["truncated"] is True


@pytest.mark.integration
async def test_stranger_other_workspace_zero_leak(integration_session):
    """Un stranger ne voit rien: ni réglage, ni concepts, ni passages,
    ni liste de masqués -- même nom de dossier, même label de concept."""
    from application.folder_concepts import (
        concept_passages,
        get_folder_concept_setting,
        list_hidden_concepts,
        set_concept_hidden,
        set_folder_concept_setting,
    )
    from routers.pad_router import get_folder_graph
    from types import SimpleNamespace

    owner = await _user(integration_session, "owner")
    stranger = await _user(integration_session, "stranger")
    await _cuisine_pads(integration_session, owner, "Cuisine")
    await set_folder_concept_setting(integration_session, owner, "Cuisine", True)
    await set_concept_hidden(integration_session, owner, "Cuisine", "cuisine", True)

    # Stranger has their own, unrelated folder of the exact same name:
    # never mixed with the owner's pads, concepts or setting.
    await _pad(integration_session, stranger, "Note etrangere", folder="Cuisine")

    stranger_setting = await get_folder_concept_setting(
        integration_session, stranger, "Cuisine")
    assert stranger_setting == {"folder": "Cuisine", "enabled": False}

    stranger_view = await get_folder_graph(
        folder="Cuisine", user=SimpleNamespace(id=stranger), session=integration_session)
    assert stranger_view["enabled"] is False
    assert stranger_view["concepts"] == []
    assert len(stranger_view["nodes"]) == 1  # only the stranger's own note
    assert stranger_view["hidden"] == []

    assert await list_hidden_concepts(integration_session, stranger, "Cuisine") == []

    stranger_passages = await concept_passages(
        integration_session, stranger, "Cuisine", "fromage")
    assert stranger_passages is None  # opt-in is off for the stranger's own folder

    # Even knowing the owner's exact concept label, a stranger cannot
    # be made to read the owner's data: there is no owner_id path in
    # any of these calls that is not the caller's own id.
    with pytest.raises(HTTPException) as exc:
        from routers.pad_router import get_folder_concept_passages

        await get_folder_concept_passages(
            folder="Cuisine", label="fromage",
            user=SimpleNamespace(id=stranger), session=integration_session)
    assert exc.value.status_code == 404
