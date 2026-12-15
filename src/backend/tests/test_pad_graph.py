"""Regression tests for GET /api/pad/graph.

Production returned 500 (NameError: PadQueryService is not defined):
``get_knowledge_graph`` used ``PadQueryService`` without importing it,
unlike the neighbouring pad routes which import it locally. No test
exercised the route, so the missing import only surfaced in prod.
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


def _store(display_name, data):
    return SimpleNamespace(
        id=uuid4(),
        display_name=display_name,
        pad_type="document",
        is_scratch=False,
        created_at=None,
        tags=[],
        data=data,
    )


def test_knowledge_graph_returns_nodes_and_wikilink_edges():
    source = _store("Alpha", {"content": "Voir [[Beta]] et [[Absent]]."})
    target = _store("Beta", {"content": ""})

    # PadQueryService.list_accessible_stores: session.execute(...).scalars().all()
    stores_result = MagicMock()
    stores_result.scalars.return_value.all.return_value = [source, target]
    # Semantic-edge enrichment: session.execute(...).all() -> no embeddings.
    embeddings_result = MagicMock()
    embeddings_result.all.return_value = []
    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[stores_result, embeddings_result])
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
    assert payload["edges"] == [{"from": str(source.id), "to": str(target.id)}]
    assert payload["indexed_nodes"] == 0
