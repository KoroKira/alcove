"""Graph themes level (#343 tranche 3): bounded aggregates, drill-down.

Past the 10,000-node cap the graph used to show silently only the
oldest pads. It now opens on themes (exact tag/content-term counts
aggregated in SQL, capped list, no nodes) and loads one theme's pads
on demand. Under the cap the default response is unchanged; an
unreadable pad contributes to no count and no drill-down.
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException


# ---------------------------------------------------------------- unit

def test_rank_graph_themes_floors_ceilings_dedupe_and_cap():
    from application.pads import rank_graph_themes

    tags = [("cuisine", 500), ("rare", 2), ("partout", 9000), ("voyage", 120)]
    terms = [("fromage", 400), ("cuisine", 480), ("montagne", 90),
             ("ubiquiste", 5000)]
    themes = rank_graph_themes(tags, terms, total=20000)
    by_id = {t["id"]: t for t in themes}
    # Floor >= 3, container ceilings (25% tags / 20% terms of 20k).
    assert "tag:rare" not in by_id
    assert "tag:partout" not in by_id
    assert "term:ubiquiste" not in by_id
    # One word, one theme: the tag wins over the duplicate term.
    assert "tag:cuisine" in by_id and "term:cuisine" not in by_id
    assert by_id["tag:cuisine"]["count"] == 500
    assert by_id["term:fromage"]["count"] == 400
    assert set(by_id) == {"tag:cuisine", "tag:voyage",
                          "term:fromage", "term:montagne"}

    # Bounded output however wide the vocabulary: 5,000 candidate
    # themes in, at most 48 out, payload stays a few KB.
    many_tags = [(f"theme-{i}", 100 + i) for i in range(5000)]
    capped = rank_graph_themes(many_tags, [], total=100000)
    assert len(capped) == 48
    assert len(json.dumps(capped).encode()) < 8192


def test_rank_graph_themes_small_library_keeps_exact_counts():
    from application.pads import rank_graph_themes

    themes = rank_graph_themes(
        [("cuisine", 6)], [("fromage", 5), ("solo", 1)], total=15)
    assert {t["id"]: t["count"] for t in themes} == {
        "tag:cuisine": 6, "term:fromage": 5}


# ---------------------------------------------------------- integration

async def _seed(session):
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, other, ws = uuid4(), uuid4(), uuid4()
    suffix = owner.hex[:8]
    session.add_all([
        UserStore(id=owner, username=f"themes-{suffix}",
                  email=f"themes-{suffix}@example.test"),
        UserStore(id=other, username=f"themes-o-{suffix}",
                  email=f"themes-o-{suffix}@example.test"),
    ])
    await session.flush()
    session.add(WorkspaceStore(id=ws, name=f"THEMES {suffix}",
                               owner_id=owner, is_default=False))
    await session.flush()
    session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    await session.flush()

    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    minute = 0

    def add(name, *, owner_id=None, tags=(), terms=(), **extra):
        nonlocal minute
        minute += 1
        pad = PadStore(
            id=uuid4(), owner_id=owner_id or owner, display_name=name,
            data={"content": f"texte {name}", "format": "markdown"},
            sharing_policy=extra.pop("sharing_policy", "private"),
            whitelist=[], pad_type="document", tags=list(tags),
            content_terms=list(terms), workspace_id=ws,
            created_at=base + timedelta(minutes=minute),
            updated_at=base + timedelta(minutes=minute), **extra,
        )
        session.add(pad)
        return pad

    for i in range(5):
        add(f"Recette {i}", tags=["cuisine"], terms=["fromage"])
    for i in range(4):
        add(f"Voyage {i}", tags=["voyage"])
    for i in range(3):
        add(f"Sommet {i}", terms=["montagne"])
    add("Sans theme 1")
    add("Sans theme 2")
    # Public pad of another owner: readable, counts.
    add("Recette publique", owner_id=other, tags=["cuisine"],
        sharing_policy="public")
    # Never readable by owner: private other + trashed own.
    add("Recette secrete", owner_id=other, tags=["cuisine"],
        terms=["fromage"])
    add("Recette corbeille", tags=["cuisine"], terms=["fromage"],
        deleted_at=base + timedelta(days=1))
    await session.commit()
    return owner, other, ws


@pytest.mark.integration
async def test_theme_overview_counts_and_isolation(integration_session):
    from application.pads import PadQueryService

    owner, other, ws = await _seed(integration_session)
    overview = await PadQueryService(integration_session).graph_theme_overview(
        owner, workspace_id=ws)
    # 5 recettes + 4 voyages + 3 sommets + 2 sans thème + 1 publique.
    assert overview["total"] == 15
    assert overview["unthemed"] == 2
    counts = {t["id"]: t["count"] for t in overview["themes"]}
    assert counts == {"tag:cuisine": 6, "tag:voyage": 4,
                      "term:fromage": 5, "term:montagne": 3}
    # The other user only sees their own two pads: no theme reaches 3.
    other_overview = await PadQueryService(
        integration_session).graph_theme_overview(other, workspace_id=ws)
    assert other_overview["total"] == 2
    assert other_overview["themes"] == []


@pytest.mark.integration
async def test_graph_levels_default_themes_drill_and_auto(
        integration_session, monkeypatch):
    import routers.pad_router as pad_router_module
    from routers.pad_router import get_knowledge_graph

    owner, _other, ws = await _seed(integration_session)
    user = SimpleNamespace(id=owner)

    # Under the cap, default = historical node graph, all 15 pads.
    default = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws)
    assert default["mode"] == "pads"
    assert len(default["nodes"]) == 15
    labels = {n["label"] for n in default["nodes"]}
    assert "Recette secrete" not in labels
    assert "Recette corbeille" not in labels

    # Explicit themes level: aggregates only, zero nodes shipped.
    themes = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        level="themes")
    assert themes["mode"] == "themes"
    assert themes["nodes"] == [] and themes["edges"] == []
    assert themes["total"] == 15 and themes["unthemed"] == 2
    assert len(themes["themes"]) == 4

    # Drill-down loads exactly the theme's readable pads.
    drill = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        theme="tag:cuisine")
    assert drill["mode"] == "pads"
    assert drill["theme"] == {"id": "tag:cuisine", "kind": "tag",
                               "label": "cuisine", "count": 6,
                               "pinned": False}
    assert themes["pinned_themes"] == []
    assert {n["label"] for n in drill["nodes"]} == {
        f"Recette {i}" for i in range(5)} | {"Recette publique"}
    assert drill["truncated"] is False

    drill_term = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        theme="term:fromage")
    assert len(drill_term["nodes"]) == 5

    # A theme nobody readable carries: empty, nothing leaked.
    empty = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        theme="tag:inexistant")
    assert empty["nodes"] == []

    # Past the cap (shrunk here), default opens on themes; level=pads
    # still forces the capped node picture, truncated flagged.
    monkeypatch.setattr(pad_router_module, "GRAPH_NODE_CAP", 10)
    auto = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws)
    assert auto["mode"] == "themes" and auto["total"] == 15
    forced = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        level="pads")
    assert forced["mode"] == "pads"
    assert len(forced["nodes"]) == 10 and forced["truncated"] is True

    with pytest.raises(HTTPException) as exc:
        await get_knowledge_graph(
            user=user, session=integration_session, workspace_id=ws,
            theme="bogus")
    assert exc.value.status_code == 422


@pytest.mark.integration
async def test_theme_pins_keep_place_isolation_and_stale_honesty(
        integration_session, monkeypatch):
    """Pinned themes: own only, pin order, bounded, stale reported."""
    from routers.pad_router import (
        GraphThemePinIn,
        get_graph_theme_pins,
        get_knowledge_graph,
        pin_graph_theme,
        unpin_graph_theme,
    )

    owner, other, ws = await _seed(integration_session)
    user = SimpleNamespace(id=owner)

    async def pin(kind, label, who=user, scope=ws):
        return await pin_graph_theme(
            body=GraphThemePinIn(kind=kind, label=label),
            user=who, session=integration_session, workspace_id=scope)

    # Pin voyage first, then cuisine: pin order is the panel order,
    # not score order. Re-pinning is idempotent, position kept.
    assert await pin("tag", "voyage") == {"pinned": True, "position": 0}
    assert await pin("tag", "#cuisine") == {"pinned": True, "position": 1}
    assert await pin("tag", "cuisine") == {"pinned": True, "position": 1}

    themes = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        level="themes")
    assert themes["pinned_themes"] == [
        {"id": "tag:voyage", "kind": "tag", "label": "voyage",
         "count": 4, "position": 0, "available": True},
        {"id": "tag:cuisine", "kind": "tag", "label": "cuisine",
         "count": 6, "position": 1, "available": True},
    ]
    # Drill-down says the theme is pinned.
    drill = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        theme="tag:cuisine")
    assert drill["theme"]["pinned"] is True

    # Another user sees none of it, and cannot pin a theme none of
    # whose pads they can read (voyage is private to the owner): one
    # 404, nothing about the owner's vocabulary leaked.
    assert await get_graph_theme_pins(
        user=SimpleNamespace(id=other), session=integration_session,
        workspace_id=None) == {"pinned_themes": []}
    with pytest.raises(HTTPException) as exc:
        await pin("tag", "voyage", who=SimpleNamespace(id=other),
                  scope=None)
    assert exc.value.status_code == 404
    # Unknown / invalid themes.
    with pytest.raises(HTTPException) as exc:
        await pin("tag", "inexistant")
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await pin("bogus", "cuisine")
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await pin("tag", "x" * 81)
    assert exc.value.status_code == 422

    # Per-scope cap (shrunk here): a third pin is refused, existing
    # pins untouched.
    import database.models.graph_pin_model as pin_model
    monkeypatch.setattr(pin_model, "GRAPH_THEME_PIN_MAX_PER_SCOPE", 2)
    with pytest.raises(HTTPException) as exc:
        await pin("term", "fromage")
    assert exc.value.status_code == 413
    monkeypatch.setattr(pin_model, "GRAPH_THEME_PIN_MAX_PER_SCOPE", 24)

    # The theme fades: 3 of the 4 voyage pads lose the tag. The pin
    # stays, in place, reported unavailable with its exact count.
    from sqlalchemy import any_, select as sa_select

    from database.models.pad_model import PadStore
    voyage_pads = (await integration_session.execute(
        sa_select(PadStore).where(
            PadStore.owner_id == owner,
            PadStore.workspace_id == ws,
            "voyage" == any_(PadStore.tags))
    )).scalars().all()
    assert len(voyage_pads) == 4
    for pad in voyage_pads[:3]:
        pad.tags = []
    await integration_session.commit()
    themes = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws,
        level="themes")
    assert themes["pinned_themes"][0] == {
        "id": "tag:voyage", "kind": "tag", "label": "voyage",
        "count": 1, "position": 0, "available": False}
    assert "tag:voyage" not in {t["id"] for t in themes["themes"]}

    # Unpin is idempotent and only touches own rows.
    assert await unpin_graph_theme(
        kind="tag", label="voyage", user=user,
        session=integration_session, workspace_id=ws) == {"removed": 1}
    assert await unpin_graph_theme(
        kind="tag", label="voyage", user=user,
        session=integration_session, workspace_id=ws) == {"removed": 0}
    remaining = await get_graph_theme_pins(
        user=user, session=integration_session, workspace_id=ws)
    assert [t["id"] for t in remaining["pinned_themes"]] == ["tag:cuisine"]
    # Scope isolation: the ws pin is not in the unscoped graph.
    assert await get_graph_theme_pins(
        user=user, session=integration_session,
        workspace_id=None) == {"pinned_themes": []}


def test_theme_pin_migration_upgrade_downgrade_roundtrip():
    """f95c creates graph_theme_pins on a bare schema, drops cleanly."""
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    path = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
            / "f95c0ffee018_graph_theme_pins.py")
    spec = importlib.util.spec_from_file_location("mig_f95c", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f95c0ffee018"
    assert mig.down_revision == "f94c0ffee017"

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent replay
            assert "graph_theme_pins" in inspect(conn).get_table_names(
                schema="pad_ws")
            cols = {c["name"] for c in inspect(conn).get_columns(
                "graph_theme_pins", schema="pad_ws")}
            assert cols == {"user_id", "scope_key", "kind", "label",
                            "position", "created_at", "updated_at"}
            mig.downgrade()
            assert "graph_theme_pins" not in inspect(conn).get_table_names(
                schema="pad_ws")
            mig.downgrade()  # idempotent


@pytest.mark.integration
async def test_theme_overview_overlapping_grants_counted_once(
        integration_session):
    """Partitioned readable branches (#343): a pad readable through
    several grants at once (own+public, public+member, member+folder,
    folder+whitelist, expired member+folder) counts exactly once in
    the totals and theme counts; expired-only and private pads of
    another owner count never."""
    from application.pads import PadQueryService
    from database.models.pad_member_model import PadMemberStore
    from database.models.pad_model import PadStore
    from database.models.sharing_model import FolderMemberStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, other, ws = uuid4(), uuid4(), uuid4()
    suffix = owner.hex[:8]
    past = datetime(2020, 1, 1, tzinfo=timezone.utc)
    integration_session.add_all([
        UserStore(id=owner, username=f"overlap-{suffix}",
                  email=f"overlap-{suffix}@example.test"),
        UserStore(id=other, username=f"overlap-o-{suffix}",
                  email=f"overlap-o-{suffix}@example.test"),
    ])
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"OVERLAP {suffix}", owner_id=owner, is_default=False))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    # Folder grant: owner's view into other's "partage" folder.
    integration_session.add(FolderMemberStore(
        id=uuid4(), owner_id=other, folder="partage", user_id=owner,
        role="viewer"))
    await integration_session.flush()

    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    minute = 0

    def add(name, *, owner_id=None, tags=(), terms=(), **extra):
        nonlocal minute
        minute += 1
        pad = PadStore(
            id=uuid4(), owner_id=owner_id or owner, display_name=name,
            data={"content": f"texte {name}", "format": "markdown"},
            sharing_policy=extra.pop("sharing_policy", "private"),
            whitelist=extra.pop("whitelist", []), pad_type="document",
            tags=list(tags), content_terms=list(terms), workspace_id=ws,
            created_at=base + timedelta(minutes=minute),
            updated_at=base + timedelta(minutes=minute), **extra,
        )
        integration_session.add(pad)
        return pad

    def grant(pad, *, expires_at=None):
        integration_session.add(PadMemberStore(
            id=uuid4(), pad_id=pad.id, user_id=owner, role="viewer",
            expires_at=expires_at))

    add("propre", tags=["alpha"], terms=["un"])
    add("propre public", tags=["alpha"], sharing_policy="public")
    public_member = add("public membre", owner_id=other, tags=["alpha"],
                        sharing_policy="public")
    member_folder = add("membre dossier", owner_id=other, tags=["beta"],
                        folder="partage")
    add("dossier", owner_id=other, tags=["beta"], folder="partage")
    add("dossier whitelist", owner_id=other, tags=["beta"],
        folder="partage", sharing_policy="whitelist", whitelist=[owner])
    add("whitelist", owner_id=other, tags=["gamma"],
        sharing_policy="whitelist", whitelist=[owner])
    expired_folder = add("expire dossier", owner_id=other, tags=["gamma"],
                         folder="partage")
    expired_only = add("expire seul", owner_id=other, tags=["gamma"])
    add("propre corbeille", tags=["alpha"],
        deleted_at=base + timedelta(days=1))
    add("prive autre", owner_id=other, tags=["alpha"])
    own_member = add("propre membre", tags=["delta"])
    add("sans theme")
    await integration_session.flush()
    grant(public_member)
    grant(member_folder)
    grant(expired_folder, expires_at=past)
    grant(expired_only, expires_at=past)
    grant(own_member)
    await integration_session.commit()

    overview = await PadQueryService(
        integration_session).graph_theme_overview(owner, workspace_id=ws)
    # 9 readable themed pads, each once despite overlapping grants,
    # plus the unthemed own pad; trashed/private/expired-only excluded.
    assert overview["total"] == 10
    assert overview["unthemed"] == 1
    counts = {t["id"]: t["count"] for t in overview["themes"]}
    assert counts == {"tag:alpha": 3, "tag:beta": 3}
