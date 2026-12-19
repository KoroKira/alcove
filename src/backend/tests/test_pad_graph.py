"""Regression tests for GET /api/pad/graph.

Production returned 500 (NameError: PadQueryService is not defined):
``get_knowledge_graph`` used ``PadQueryService`` without importing it,
unlike the neighbouring pad routes which import it locally. No test
exercised the route, so the missing import only surfaced in prod.

Since the 2026-12-19 wikilinks lot the route reads the small graph
projection (metadata + materialized wikilink targets) instead of
loading every pad's full ``data``; the mock below follows that
query sequence: graph rows, semantic anomaly count, centroids.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.database import get_session
from dependencies import require_auth
from routers.pad_router import pad_router

USER_ID = uuid4()


def _row(display_name, wikilinks):
    return {
        "id": uuid4(),
        "display_name": display_name,
        "pad_type": "document",
        "is_scratch": False,
        "created_at": None,
        "tags": [],
        "wikilinks": wikilinks,
        "wikilinks_computed": True,
    }


def test_knowledge_graph_returns_nodes_and_wikilink_edges():
    source = _row("Alpha", ["Beta", "Absent"])
    target = _row("Beta", [])

    rows_result = MagicMock()
    rows_result.mappings.return_value.all.return_value = [source, target]
    # Semantic enrichment: no chunk without a pgvector copy, then no
    # centroids.
    anomaly_result = MagicMock()
    anomaly_result.scalar_one.return_value = 0
    centroids_result = MagicMock()
    centroids_result.all.return_value = []
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[rows_result, anomaly_result, centroids_result]
        )
    )

    app = FastAPI()
    app.include_router(pad_router, prefix="/api/pad")
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(id=USER_ID)
    app.dependency_overrides[get_session] = lambda: session

    # raise_server_exceptions=False so a handler crash reads as the 500
    # production returned, instead of propagating into the test.
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/pad/graph")

    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert [node["label"] for node in payload["nodes"]] == ["Alpha", "Beta"]
    assert payload["edges"] == [{"from": str(source["id"]), "to": str(target["id"])}]
    assert payload["indexed_nodes"] == 0
    # The graph projection must never select the content column.
    graph_stmt = str(session.execute.call_args_list[0].args[0])
    assert "pads.data" not in graph_stmt
    assert "wikilinks" in graph_stmt
