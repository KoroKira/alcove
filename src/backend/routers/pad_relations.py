"""Pad/card relations. Never embed foreign identifiers in shared pad content."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, text, tuple_
from sqlalchemy.orm import load_only
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import PadAction, authorize_many
from database.database import get_session
from database.models import PadRelation as Edge, PadStore
from dependencies import UserSession, require_auth


async def require_storage(user: UserSession = Depends(require_auth),
                          db: AsyncSession = Depends(get_session)):
    # Existing installations may still be awaiting the additive schema change.
    if db.get_bind().dialect.name == "postgresql" and not await db.scalar(
        text("SELECT to_regclass('pad_ws.pad_relations') IS NOT NULL")
    ):
        raise HTTPException(503, "Relations unavailable")


router = APIRouter(prefix="/{pad_id}/relations", dependencies=[Depends(require_storage)])
MAX_LINKS = 12
MAX_NODES = 512
MAX_ROWS = 512


class Relation(BaseModel):
    source_card: str = Field(default="", max_length=128)
    target: UUID
    target_card: str = Field(default="", max_length=128)
    kind: Literal["blocked_by", "related"]


def missing():
    return HTTPException(404, "Pad not found")


def conflict():
    return HTTPException(409, "Relation refused")


def cards(pad):
    result = {"": pad.display_name}
    if pad.pad_type == "kanban" and isinstance(pad.data, dict):
        columns = pad.data.get("columns")
        for column in columns if isinstance(columns, list) else []:
            items = column.get("cards") if isinstance(column, dict) else None
            for card in items if isinstance(items, list) else []:
                if isinstance(card, dict) and isinstance(card.get("id"), str) and card["id"]:
                    result[card["id"]] = str(card.get("title") or "")[:200]
    return result


async def visible(db, user, ids, action):
    query = select(PadStore).options(load_only(
        PadStore.id, PadStore.owner_id, PadStore.sharing_policy, PadStore.whitelist,
        PadStore.folder, PadStore.workspace_id, PadStore.pad_type, PadStore.data, PadStore.display_name,
    )).where(PadStore.id.in_(ids), PadStore.deleted_at.is_(None))
    if action == PadAction.WRITE:
        query = query.order_by(PadStore.id).with_for_update()
    pads = (await db.scalars(query)).all()
    grants = await authorize_many(db, user, pads, action)
    return {p.id: p for p, ok in zip(pads, grants) if ok}


async def endpoints(db, user, edge, *, removing=False):
    pads = await visible(db, user, {edge.source, edge.target}, PadAction.WRITE)
    for pid, card in edge.ends:
        if pid not in pads or (not removing and card not in cards(pads[pid])):
            raise missing()
    if pads[edge.source].workspace_id != pads[edge.target].workspace_id:
        raise missing()


async def validate(db, edge):
    start, end = edge.ends
    if start == end:
        raise conflict()
    source = tuple_(Edge.source, Edge.source_card)
    target = tuple_(Edge.target, Edge.target_card)
    adjacent = (await db.scalars(select(Edge).where(or_(
        source.in_(edge.ends), target.in_(edge.ends)
    )).limit(2 * MAX_LINKS + 1))).all()
    if any(sum(node in row.ends for row in adjacent) >= MAX_LINKS for node in edge.ends):
        raise conflict()
    if any(row.ends == edge.ends and row.kind == edge.kind for row in adjacent):
        raise conflict()
    # Keep a board listing complete, even when many cards have links.
    for pid in {edge.source, edge.target}:
        last = select(Edge.id).where(or_(Edge.source == pid, Edge.target == pid))
        if await db.scalar(last.offset(MAX_ROWS - 1).limit(1)):
            raise conflict()
    if edge.kind == "related":
        return
    # Follow prerequisites only. Fail closed even for paths through hidden pads.
    seen, frontier = set(), {end}
    for _ in range(64):
        if not frontier:
            return
        seen.update(frontier)
        if len(seen) > MAX_NODES:
            raise conflict()
        rows = await db.execute(select(Edge.target, Edge.target_card).where(
            source.in_(frontier), Edge.kind == "blocked_by"
        ).distinct().limit(MAX_NODES + 1))
        frontier = {tuple(row) for row in rows} - seen
        if start in frontier:
            raise conflict()
    if frontier:
        raise conflict()


@router.get("")
async def listing(pad_id: UUID, user: UserSession = Depends(require_auth),
                  db: AsyncSession = Depends(get_session)):
    own = (await visible(db, user, {pad_id}, PadAction.READ)).get(pad_id)
    if not own:
        raise missing()
    edges = (await db.scalars(select(Edge).where(or_(
        Edge.source == pad_id, Edge.target == pad_id
    )).order_by(Edge.id).limit(MAX_ROWS))).all()
    titles = {pad_id: cards(own)}
    others = list({pid for e in edges for pid, _ in e.ends} - {pad_id})
    for i in range(0, len(others), 8):
        batch = await visible(db, user, others[i:i + 8], PadAction.READ)
        titles.update({pid: cards(p) for pid, p in batch.items()
                       if p.workspace_id == own.workspace_id})
    result = []
    for edge in edges:
        if all(card in titles.get(pid, {}) for pid, card in edge.ends):
            for (pid, card), (other, key), inverse in (
                (*edge.ends, False), (*reversed(edge.ends), True)
            ):
                if pid == pad_id:
                    result.append(dict(id=edge.id, card=card, target=other, target_card=key,
                                       title=titles[other][key],
                                       kind="blocks" if inverse and edge.kind == "blocked_by" else edge.kind))
    return result


@router.post("", status_code=201)
async def create(pad_id: UUID, body: Relation, user: UserSession = Depends(require_auth),
                 db: AsyncSession = Depends(get_session)):
    edge = Edge(source=pad_id, **body.model_dump())
    if edge.kind == "related" and edge.ends[0] > edge.ends[1]:
        (edge.target, edge.target_card), (edge.source, edge.source_card) = edge.ends
    await endpoints(db, user, edge)
    # Disjoint concurrent insertions can together close a cycle.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(542, 1)"))
    await validate(db, edge)
    db.add(edge)
    await db.flush()
    result = {"id": edge.id}
    await db.commit()
    return result


@router.delete("/{relation_id}", status_code=204)
async def remove(pad_id: UUID, relation_id: UUID, user: UserSession = Depends(require_auth),
                 db: AsyncSession = Depends(get_session)):
    edge = await db.get(Edge, relation_id)
    if not edge or pad_id not in (edge.source, edge.target):
        raise missing()
    await endpoints(db, user, edge, removing=True)
    await db.delete(edge)
    await db.commit()
    return Response(status_code=204)
