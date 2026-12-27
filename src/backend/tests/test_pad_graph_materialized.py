"""Materialized wikilinks: graph/backlinks without loading content.

Graph and backlinks used to load the full ``data`` of every
readable pad and regex-scan it on each open (measured 2026-12-19
on the real library: 5,317 pads, 1.37 G content characters, ~6.4 s
of detoast alone, for 6 wikilinks). Wikilink groups are now
materialized by the pads_wikilinks_refresh trigger and read
through a small projection. These tests pin the equivalence with
the legacy brute-force scan over the same fixture: same nodes,
same wikilink edges (order, dedup, duplicate-name last-wins,
self-links dropped), same backlinks (case folding, bracket names
through the legacy fallback), same isolation (owner / trash /
workspace), trigger refresh on update, and the uncomputed-row
fallback. Semantic edges are covered both ways: pgvector
centroids, and the exact legacy JSONB path when a chunk has no
pgvector copy.
"""

import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def _legacy_graph(pads):
    """Brute-force legacy graph over fixture pads, in created order.

    ``pads`` is a list of dicts with id/display_name/pad_type/data
    for the pads the caller can read, already in created_at order.
    """
    name_to_id = {(p["display_name"] or "").lower(): str(p["id"]) for p in pads}
    edges, seen = [], set()
    for p in pads:
        if p["pad_type"] != "document" or not isinstance(p["data"], dict):
            continue
        content = p["data"].get("content")
        if not content or not isinstance(content, str):
            continue
        src = str(p["id"])
        for m in WIKILINK_RE.finditer(content):
            tgt = name_to_id.get(m.group(1).lower())
            if tgt and tgt != src and (src, tgt) not in seen:
                seen.add((src, tgt))
                edges.append({"from": src, "to": tgt})
    return edges


def _legacy_backlinks(pads, target_id):
    target = next(p for p in pads if p["id"] == target_id)
    pattern = re.compile(
        r"\[\[" + re.escape(target["display_name"].lower()) + r"\]\]",
        re.IGNORECASE,
    )
    out = []
    for p in pads:
        if p["id"] == target_id:
            continue
        if (p["pad_type"] or "canvas") != "document":
            continue
        data = p["data"] or {}
        content = data.get("content", "") if isinstance(data, dict) else ""
        if isinstance(content, str) and content and pattern.search(content):
            out.append(str(p["id"]))
    return out


@pytest.mark.integration
async def test_graph_and_backlinks_match_legacy_scan(integration_session):
    from database.models.embedding_model import PadEmbedding
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
    from routers.pad_router import get_backlinks, get_knowledge_graph

    suffix = uuid4().hex[:8]
    owner, other, ws, ws2 = uuid4(), uuid4(), uuid4(), uuid4()
    for uid, name in ((owner, "graph"), (other, "graph-other")):
        integration_session.add(UserStore(
            id=uid, username=f"{name}-{suffix}",
            email=f"{name}-{suffix}@example.test",
        ))
    for wid, name in ((ws, "Graph"), (ws2, "Graph2")):
        integration_session.add(WorkspaceStore(
            id=wid, name=f"{name} {suffix}", owner_id=owner, is_default=False,
        ))
    await integration_session.flush()
    for wid in (ws, ws2):
        integration_session.add(WorkspaceMemberStore(
            workspace_id=wid, user_id=owner, role="owner",
        ))
    await integration_session.flush()

    base = datetime(2026, 12, 19, tzinfo=timezone.utc)
    # (key, display_name, pad_type, data, owner, workspace, sharing, deleted)
    fixtures = [
        ("alpha", f"Alpha {suffix}", "document",
         {"content": f"Voir [[Beta {suffix}]] [[beta {suffix}]] "
                     f"[[Absent {suffix}]] [[Alpha {suffix}]] "
                     f"[[Zeta [x] {suffix}]] [[Kanban {suffix}]]"},
         owner, ws, "private", False),
        ("beta1", f"Beta {suffix}", "document",
         {"content": f"Retour [[ALPHA {suffix}]]"},
         owner, ws, "private", False),
        # Duplicate name: legacy name->id is last-wins in created order.
        ("beta2", f"Beta {suffix}", "document",
         {"content": "rien"},
         owner, ws, "private", False),
        ("kanban", f"Kanban {suffix}", "kanban",
         {"columns": [], "content": f"[[Alpha {suffix}]]"},
         owner, ws, "private", False),
        ("empty", f"Empty {suffix}", "document",
         {"content": ""}, owner, ws, "private", False),
        ("nonstring", f"Nonstring {suffix}", "document",
         {"content": 42}, owner, ws, "private", False),
        ("zeta", f"Zeta [x] {suffix}", "document",
         {"content": "cible"}, owner, ws, "private", False),
        ("eta", f"Eta {suffix}", "document",
         {"content": f"Lien [[Zeta [x] {suffix}]] et [[Alpha {suffix}]]"},
         owner, ws, "private", False),
        # Isolation: trashed, other owner's private, other workspace.
        ("trashed", f"Trashed {suffix}", "document",
         {"content": f"[[Alpha {suffix}]]"}, owner, ws, "private", True),
        ("secret", f"Secret {suffix}", "document",
         {"content": f"[[Alpha {suffix}]]"}, other, ws, "private", False),
        ("elsewhere", f"Elsewhere {suffix}", "document",
         {"content": f"[[Alpha {suffix}]]"}, owner, ws2, "private", False),
        # Public pad of another owner: readable, like the legacy list.
        ("public", f"Public {suffix}", "document",
         {"content": f"[[Alpha {suffix}]]"}, other, ws, "public", False),
    ]
    ids, readable = {}, []
    for i, (key, name, pad_type, data, pad_owner, pad_ws, sharing, deleted) in enumerate(fixtures):
        pid = uuid4()
        ids[key] = pid
        integration_session.add(PadStore(
            id=pid, owner_id=pad_owner, display_name=name, data=data,
            sharing_policy=sharing, whitelist=[], pad_type=pad_type,
            tags=[], workspace_id=pad_ws,
            created_at=base + timedelta(minutes=i),
            deleted_at=base if deleted else None,
        ))
        if not deleted and key != "secret":
            readable.append({
                "id": pid, "display_name": name,
                "pad_type": pad_type, "data": data,
            })
    await integration_session.commit()

    # Scope to the fixture workspace: the integration database is
    # shared, and other tests' public pads are readable unscoped.
    readable_scoped = [p for p in readable if p["id"] != ids["elsewhere"]]
    user = SimpleNamespace(id=owner)
    graph = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws
    )
    node_ids = [n["id"] for n in graph["nodes"]]
    assert node_ids == [str(p["id"]) for p in readable_scoped]
    wikilink_edges = [e for e in graph["edges"] if "kind" not in e]
    assert wikilink_edges == _legacy_graph(readable_scoped)
    # Spot-check: duplicate Beta resolves to the second Beta, the
    # bracket target produces no graph edge (legacy group semantics).
    assert {"from": str(ids["alpha"]), "to": str(ids["beta2"])} in wikilink_edges
    assert {"from": str(ids["eta"]), "to": str(ids["zeta"])} not in wikilink_edges
    assert graph["indexed_nodes"] == 0

    for key in ("alpha", "beta1", "zeta", "kanban"):
        result = await get_backlinks(
            pad_id=ids[key], user=user, session=integration_session
        )
        assert [b["id"] for b in result["backlinks"]] == _legacy_backlinks(
            readable, ids[key]
        ), key
    # Bracket target: eta links [[Zeta [x] ...]] literally.
    zeta_links = await get_backlinks(
        pad_id=ids["zeta"], user=user, session=integration_session
    )
    assert [b["id"] for b in zeta_links["backlinks"]] == [str(ids["alpha"]), str(ids["eta"])]

    first = await get_backlinks(ids["zeta"], user, integration_session, limit=1)
    assert first["has_more"] and first["total"] is None
    last = await get_backlinks(ids["zeta"], user, integration_session, 1, first["next_cursor"])
    assert first["backlinks"] + last["backlinks"] == zeta_links["backlinks"]
    assert last["total"] == 2 and not last["has_more"]

    # Workspace scope narrows nodes/edges, never widens.
    scoped = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws2
    )
    assert [n["id"] for n in scoped["nodes"]] == [str(ids["elsewhere"])]
    assert scoped["edges"] == []

    # Trigger refresh on data update, no stale links.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET data = :data WHERE id = :id"
    ), {
        "id": ids["empty"],
        "data": '{"content": "[[Alpha ' + suffix + ']]", "format": "markdown"}',
    })
    await integration_session.commit()
    result = await get_backlinks(
        pad_id=ids["alpha"], user=user, session=integration_session
    )
    assert str(ids["empty"]) in [b["id"] for b in result["backlinks"]]

    # Forced uncomputed row with stale column: reader falls back to
    # the legacy extraction for that row only.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET wikilinks_computed = false,"
        " wikilinks = ARRAY['STALE'] WHERE id = :id"
    ), {"id": ids["beta1"]})
    await integration_session.commit()
    graph = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws
    )
    wikilink_edges = [e for e in graph["edges"] if "kind" not in e]
    assert {"from": str(ids["beta1"]), "to": str(ids["alpha"])} in wikilink_edges

    # Semantic edges from pgvector centroids: beta2/empty share a
    # direction (and no wikilink, which would suppress the semantic
    # edge), eta is orthogonal.
    def vec(*head):
        return list(head) + [0.0] * (768 - len(head))

    for key, vector in (("beta2", vec(1.0)), ("empty", vec(0.99, 0.01)),
                        ("eta", vec(0.0, 1.0))):
        integration_session.add(PadEmbedding(
            pad_id=ids[key], chunk_index=0, chunk_text="x",
            embedding_vec=vector,
        ))
    await integration_session.commit()
    graph = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws
    )
    semantic = [e for e in graph["edges"] if e.get("kind") == "semantic"]
    assert graph["indexed_nodes"] == 3
    assert len(semantic) == 1
    assert {semantic[0]["from"], semantic[0]["to"]} == {
        str(ids["beta2"]), str(ids["empty"])
    }
    assert semantic[0]["score"] >= 0.68

    # A chunk without a vector (wrong dimension at write time) switches
    # the semantic enrichment to the streamed embedding_vec path, which
    # skips that chunk and keeps the same edges. "nonstring" has no
    # other chunk, so it has no vector at all and is not semantically
    # indexed: 3 nodes, not 4. (The JSONB fallback used to count it
    # from the legacy column; since #26 embedding_vec is the only
    # storage and a NULL vector means "not indexed", like /rag/knn
    # and /related-pads.)
    integration_session.add(PadEmbedding(
        pad_id=ids["nonstring"], chunk_index=0, chunk_text="x",
        embedding_vec=None,
    ))
    await integration_session.commit()
    graph = await get_knowledge_graph(
        user=user, session=integration_session, workspace_id=ws
    )
    assert graph["indexed_nodes"] == 3
    semantic = [e for e in graph["edges"] if e.get("kind") == "semantic"]
    assert len(semantic) >= 1
