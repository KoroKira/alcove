"""Agent journal (#261): consult + export, browser session only.

Mounted at /api/agent-journal. The journal is the owner's view of what
their agent credentials (MCP keys, API tokens) did; an agent credential
itself must never read it, hence require_auth (browser session) and no
API-token path here. Responses are no-store and carry no secrets, no
tool arguments and no pad content (see application.agent_journal).
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from application.agent_journal import RESULTS, list_owner_keys, query_journal, render_csv
from database.database import get_session
from dependencies import UserSession, require_auth

agent_journal_router = APIRouter(prefix="/api/agent-journal", tags=["Agent journal"])

_MAX_EXPORT = 5000


def _private_json(body: dict) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body),
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _parse_filters(key_kind, key_id, result, since, until):
    if key_kind is not None and key_kind not in ("mcp", "api"):
        raise HTTPException(status_code=422, detail="Type de clé inconnu.")
    if result is not None and result not in RESULTS:
        raise HTTPException(status_code=422, detail="Résultat inconnu.")
    return {
        "key_kind": key_kind, "key_id": key_id, "result": result,
        "since": since, "until": until,
    }


@agent_journal_router.get("")
async def get_journal(
    key_kind: Optional[str] = Query(default=None),
    key_id: Optional[str] = Query(default=None, max_length=64),
    result: Optional[str] = Query(default=None),
    since: Optional[datetime] = Query(default=None),
    until: Optional[datetime] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100000),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    filters = _parse_filters(key_kind, key_id, result, since, until)
    entries = await query_journal(
        session, user.id, limit=limit, offset=offset, **filters)
    keys = await list_owner_keys(session, user.id)
    return _private_json({"entries": entries, "keys": keys})


@agent_journal_router.get("/export")
async def export_journal(
    format: str = Query(default="json"),
    key_kind: Optional[str] = Query(default=None),
    key_id: Optional[str] = Query(default=None, max_length=64),
    result: Optional[str] = Query(default=None),
    since: Optional[datetime] = Query(default=None),
    until: Optional[datetime] = Query(default=None),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    if format not in ("json", "csv"):
        raise HTTPException(status_code=422, detail="Format inconnu (json ou csv).")
    filters = _parse_filters(key_kind, key_id, result, since, until)
    entries = await query_journal(session, user.id, limit=_MAX_EXPORT, **filters)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="alcove-agent-journal-{stamp}.{format}"',
    }
    if format == "csv":
        return Response(
            render_csv(entries), media_type="text/csv; charset=utf-8", headers=headers)
    body = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "count": len(entries),
        "truncated": len(entries) >= _MAX_EXPORT,
        "chain": (
            "Entries are newest first. Chained entries carry prev_hash/"
            "event_hash (SHA-256 over the canonical event fields, see "
            "application/agent_journal.py); reversing the list and "
            "checking each prev_hash against the previous event_hash "
            "detects edits or deletions. Tamper-evidence, not a signature."
        ),
        "entries": entries,
    }
    return JSONResponse(jsonable_encoder(body), headers=headers)
