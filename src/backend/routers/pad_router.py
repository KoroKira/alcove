import logging

logger = logging.getLogger(__name__)

from error_logging import log_best_effort_failure

import json
import math
import re
from uuid import UUID
from datetime import datetime, timezone
from typing import Annotated, Literal, Dict, List, Optional, Tuple
from typing_extensions import NotRequired, TypedDict

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
from routers import list_page
from sqlalchemy import tuple_, func as sa_func, type_coerce, update as sa_update, select as sa_select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
import numpy as np

from dependencies import (
    UserSession,
    require_auth,
    require_pad_access,
    require_pad_delete,
    require_pad_owner,
    require_pad_write,
)
from database.models import PadStore
from database.models.version_model import PadVersion
from database.database import get_session
from domain.json_types import JsonValue
from services.chat_filters import FilteredQuestion
from services.web_sourced_answer import WebSourcedQuestion
from domain.pad import Pad, PadDict, PadSummaryDict
from domain.pad_schema import PadContent
from domain.user import User
from routers.pad_save import save_active_pad
from application.errors import ResourceNotFoundError
from application.pads import pad_content
from application.workspaces import resolve_workspace_scope
from application.pads import pad_summary
from services.i18n import (
    database_defaults,
    default_pad_name,
    kanban_column_titles,
    resolve_locale,
)
from services.webhooks import schedule_pad_event
from services.pad_banner import MOTIFS, PALETTES, banner_payload

from routers.consolidation import router as consolidation_router
pad_router = APIRouter()
pad_router.include_router(consolidation_router)


@pad_router.get("/library-health")
async def get_library_health(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """#530: bounded, owner-only, read-only library health counters."""
    from application.library_health import library_health

    return await library_health(session, user.id)


from routers.pad_relations import router as relations_router
pad_router.include_router(relations_router)


def _legacy_pad_data_size(data) -> int:
    return len(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def _enforce_legacy_pad_size(new_data, existing_data=None) -> None:
    """Legacy pad writes share the versioned API's 2 MB cap
    (application.pad_writes.MAX_DATA_BYTES); they previously accepted
    unbounded data (bounded only by RAM/disk). A pad already stored
    above the cap stays editable as long as the write does not grow
    it further, so oversized legacy/canvas pads can still be shrunk
    instead of becoming read-only overnight."""
    from application.pad_writes import MAX_DATA_BYTES

    size = _legacy_pad_data_size(new_data)
    if size <= MAX_DATA_BYTES:
        return
    if existing_data is not None and size <= _legacy_pad_data_size(existing_data):
        return
    raise HTTPException(
        status_code=413,
        detail="Pad data exceeds the 2 MB API limit",
    )


def _schedule_indexing(pad_id) -> None:
    """Reindex after a content save (debounced, fail-safe, never blocks).

    Browser indexing is manual only, so without this a note typed in the UI
    stayed invisible to chat/MCP semantic search until someone pressed
    "Réindexer tout" — the 2026-12-17 launch audit's fresh-note failure.
    """
    try:
        from services.pad_indexing import schedule_pad_indexing
        schedule_pad_indexing(pad_id)
        from services.attachment_search import schedule_attachment_indexing
        schedule_attachment_indexing(pad_id)
    except Exception:
        logger.warning("Could not schedule indexing for pad %s", pad_id, exc_info=True)


async def _workspace_scope(session, user_id, workspace_id):
    """#62 lot 2: optional ``?workspace_id=`` scope for read endpoints.

    Absent = legacy unscoped behaviour. Present but not a workspace the
    caller belongs to = 404 (existence is never leaked to non-members).
    """
    try:
        return await resolve_workspace_scope(session, user_id, workspace_id)
    except ResourceNotFoundError:
        raise HTTPException(404, "Workspace not found") from None

# ── Response wire shapes ───────────────────────────────────────────────────
# Exact shapes these endpoints return (FastAPI uses the return annotation
# as the response model, so a missing/extra key here would change the
# payload — keep in sync with the constructors below and, for PadDict /
# PadSummaryDict, with database.pad_serialization.serialize_pad).
GraphEdge = TypedDict("GraphEdge", {
    "from": str,
    "to": str,
    # Semantic edges only; wikilink edges carry neither.
    "kind": NotRequired[str],
    "score": NotRequired[float],
})


class GraphNode(TypedDict):
    id: str
    label: str
    type: str
    is_scratch: bool
    created_at: Optional[str]
    tags: List[str]


class GraphConcept(TypedDict):
    label: str
    kind: str  # "content" -- term literally present in member bodies
    count: int
    member_ids: List[str]


# Node cap of the pads level; past it the graph opens on themes.
GRAPH_NODE_CAP = 10000


class GraphTheme(TypedDict, total=False):
    id: str
    kind: str  # "tag" | "term" (materialised content term)
    label: str
    count: int
    # Drill-down only: whether the caller pinned this theme (#343).
    pinned: bool


class GraphPinnedTheme(TypedDict):
    """A theme the caller pinned, with its exact current count.

    ``available`` is False when the theme dropped below the theme
    floor (fewer than 3 readable pads carry it) or vanished: the pin
    is reported honestly, never silently dropped.
    """

    id: str
    kind: str
    label: str
    count: int
    position: int
    available: bool


class GraphResponse(TypedDict, total=False):
    nodes: List[GraphNode]
    edges: List[GraphEdge]
    indexed_nodes: int
    concepts: List[GraphConcept]
    truncated: bool
    limit: int
    # Themes-first level (#343 tranche 3): mode "themes" carries no
    # nodes, only bounded aggregates; mode "pads" is the node graph
    # (whole capped library, or one theme when theme is set).
    mode: str
    total: int
    themes: List[GraphTheme]
    # Themes mode only: the caller's pinned themes (<= 24), pin order.
    pinned_themes: List[GraphPinnedTheme]
    unthemed: int
    theme: Optional[GraphTheme]


class ActivityResponse(TypedDict):
    since: str
    counts: Dict[str, int]


class PreviewsResponse(TypedDict):
    previews: Dict[str, str]
    images: Dict[str, str]
    empty: List[str]
    # Structured real-content mini-previews for non-document pads
    # (kanban/gantt/canvas/latex/database), keyed by pad id. Shape per
    # kind is owned by services.pad_preview.build_pad_summary.
    summaries: Dict[str, Dict[str, JsonValue]]
    # Card banner per requested pad (contract #2): kind
    # 'custom'/'generated'/'auto' plus the fields that apply to that
    # kind only, and can_edit. Same readable boundary as the rest of
    # this payload -- a pad the caller cannot read has no entry here
    # either. Bounded ?ids= form only (<=PREVIEWS_MAX_IDS, the
    # dashboard's own contract): the legacy no-ids form ships `{}`
    # rather than widening this field past its bound -- see
    # get_document_previews. A pad absent from `banners` renders the
    # client's deterministic 'auto' look, so `{}` is a safe fallback.
    banners: Dict[str, Dict[str, JsonValue]]
    # Only present when ?include_empty=1: ids of every readable empty
    # pad in scope, so a bounded (?ids=) caller still gets the global
    # empty/ready filter without every excerpt. See get_document_previews.
    empty_all: NotRequired[List[str]]
    # Only with ?include_empty=1: True when empty_all was capped at
    # PREVIEWS_EMPTY_MAX_ROWS oldest empties and more exist.
    empty_truncated: NotRequired[bool]
    # True only for the legacy no-ids form when more readable pads
    # exist than PREVIEWS_LEGACY_MAX_ROWS: the response then holds the
    # oldest that many pads and the caller must switch to ?ids= for
    # the rest. Always False for the bounded form.
    truncated: bool


# One dashboard page is 150 cards (+"show more" adds 300, fetched in
# two bounded calls); 200 keeps a single response small by construction.
PREVIEWS_MAX_IDS = 200

# Legacy no-ids form cap (2026-12-24): without ?ids= the response used
# to ship every excerpt in the library, O(library) rows and bytes for
# any authenticated caller (the dashboard itself always sends ?ids=).
# It now returns at most this many oldest readable pads, with
# ``truncated: true`` when more exist; results at or below the cap are
# byte-identical to before.
PREVIEWS_LEGACY_MAX_ROWS = 1000

# include_empty cap (2026-12-24): empty_all used to ship every empty
# pad id in scope, O(empty pads), and loaded every non-document's
# data to decide. Capped at the oldest this many, empty_truncated
# says whether more exist; below the cap the response is unchanged
# apart from the new flag.
PREVIEWS_EMPTY_MAX_ROWS = 1000


async def _compute_can_edit(session: AsyncSession, user, pad_ids: list) -> Dict[str, bool]:
    """``can_edit`` per pad id for the previews ``banners`` field.

    One SELECT for the (owner_id, folder, sharing_policy) triple
    ``authorize_many`` needs, then its own batched grant lookups
    (direct, folder, legacy-whitelist existence -- at most three more
    SELECTs whatever ``len(pad_ids)`` is, never one query per pad).
    Measured 2026-12-29 (SQLite harness, 200 ids mixing owner/direct
    grant/folder grant/no grant): 4 SQL statements total for the
    whole batch, constant regardless of ``len(pad_ids)`` up to the
    ≤200 bound this is always called with (banners is bounded-?ids=
    only, see get_document_previews) -- the timing in that harness
    is not representative of real PostgreSQL network latency, only
    the statement count is.
    """
    if not pad_ids:
        return {}
    from application.authorization import PadAction, authorize_many

    resource_rows = (await session.execute(
        sa_select(
            PadStore.id, PadStore.owner_id, PadStore.folder,
            PadStore.sharing_policy,
        ).where(PadStore.id.in_(pad_ids))
    )).all()
    allowed = await authorize_many(session, user, resource_rows, PadAction.WRITE)
    return {str(row.id): ok for row, ok in zip(resource_rows, allowed)}


def _parse_preview_ids(ids: Optional[str]) -> Optional[List[UUID]]:
    """Parse the bounded ``?ids=`` form of GET /previews.

    Absent = legacy listing, capped at PREVIEWS_LEGACY_MAX_ROWS
    oldest readable pads with an honest ``truncated`` flag.
    Present (even empty) = only those pads, at most PREVIEWS_MAX_IDS;
    duplicates collapse. A malformed or oversized list is a 422, never
    a silent widening to the whole library.
    """
    if ids is None:
        return None
    parsed: List[UUID] = []
    seen = set()
    for chunk in ids.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            pad_id = UUID(chunk)
        except ValueError:
            raise HTTPException(422, "Invalid pad id in ids") from None
        if pad_id not in seen:
            seen.add(pad_id)
            parsed.append(pad_id)
    if len(parsed) > PREVIEWS_MAX_IDS:
        raise HTTPException(
            422, f"At most {PREVIEWS_MAX_IDS} pad ids per previews request"
        )
    return parsed


class TrashedPad(TypedDict):
    id: str
    display_name: str
    pad_type: str
    deleted_at: Optional[str]


class PageMetadata(TypedDict):
    total: Optional[int]
    has_more: bool
    next_cursor: Optional[str]


class TrashResponse(PageMetadata):
    pads: List[TrashedPad]


class DeletePadResponse(TypedDict):
    success: bool
    message: str


class Backlink(TypedDict):
    id: str
    display_name: str
    pad_type: str


class BacklinksResponse(PageMetadata):
    backlinks: List[Backlink]


class PadVersionDict(TypedDict):
    id: str
    pad_id: str
    pad_type: str
    snapshot_reason: str
    created_at: str


class VersionsResponse(TypedDict):
    versions: List[PadVersionDict]


class PadVersionFullDict(PadVersionDict):
    # Stored pad data blob; a JSON object in practice, kept as JsonValue
    # so a legacy non-object snapshot still round-trips verbatim.
    data: Optional[JsonValue]


class OkResponse(TypedDict):
    ok: bool


class SnapshotResponse(TypedDict):
    id: str
    created_at: str


class SaveResponse(TypedDict):
    ok: bool
    updated_at: Optional[str]


class VideoMetaResponse(TypedDict):
    ok: bool
    # The stored `video` block; frontend-owned shape (see VideoMetaPayload).
    video: JsonValue


class ThumbnailResponse(TypedDict):
    ok: bool
    thumbnail_url: Optional[str]


class CardMetaValues(TypedDict, total=False):
    thumbnail_url: Optional[str]
    source_url: Optional[str]
    source_type: Optional[str]
    source_author: Optional[str]
    source_transform: Optional[str]
    ingested_at: Optional[datetime]


class CardMetaResponse(TypedDict):
    ok: bool
    thumbnail_url: Optional[str]
    source_url: Optional[str]
    source_type: Optional[str]
    source_author: Optional[str]
    source_transform: Optional[str]
    ingested_at: Optional[str]


class TagsResponse(TypedDict):
    tags: List[str]


class FolderResponse(TypedDict):
    folder: Optional[str]


def _semantic_edges_from_reps(
    reps: Dict[UUID, list[float]],
    seen: set[tuple[str, str]],
) -> list[GraphEdge]:
    """Sparse semantic edges from per-pad centroid vectors.

    Exact cosine over every pair, threshold 0.68, at most three
    semantic edges per pad, strongest first, never duplicating a
    wikilink edge. This is the legacy graph enrichment unchanged;
    only where the centroids come from changed (see
    get_knowledge_graph).
    """
    reps = {pid: rep for pid, rep in reps.items() if any(rep)}
    ids = list(reps)
    if len(ids) < 2:
        return []
    dim = min(len(reps[pid]) for pid in ids)
    matrix = np.asarray([reps[pid][:dim] for pid in ids], dtype=np.float32)
    return _semantic_edges_from_matrix(ids, matrix, seen)


def _semantic_edges_from_matrix(ids, matrix, seen):
    """Blocked exact cosine edges from a centroid matrix (lot C).

    The legacy form built the full N x N similarity matrix: on the
    real 5,320-pad library that is ~28M float32 (~113 MiB) plus the
    triu/where copies, per graph open, with no concurrency bound.
    Here similarities are computed ``PAIRWISE_BLOCK_ROWS`` rows at a
    time -- one block in RAM whatever the library size -- and only
    pairs above the 0.68 threshold are kept. Scores, ordering
    (strongest first, legacy tuple sort) and the degree cap below
    are unchanged.
    """
    from services.similarity import PAIRWISE_BLOCK_ROWS

    if len(ids) < 2:
        return []
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1
    unit = matrix / norms
    exact = []
    n = len(ids)
    for start in range(0, n, PAIRWISE_BLOCK_ROWS):
        stop = min(start + PAIRWISE_BLOCK_ROWS, n)
        block = unit[start:stop] @ unit.T
        for offset in range(stop - start):
            left = start + offset
            row = block[offset, left + 1:]
            for right_offset in np.nonzero(row >= .68)[0].tolist():
                right = left + 1 + right_offset
                exact.append((float(row[right_offset]), ids[left], ids[right]))

    edges: list[GraphEdge] = []
    degree: Dict[str, int] = {}
    for score, left, right in sorted(exact, reverse=True):
        src, tgt = str(left), str(right)
        if degree.get(src, 0) >= 3 or degree.get(tgt, 0) >= 3:
            continue
        if (src, tgt) in seen or (tgt, src) in seen:
            continue
        edges.append({"from": src, "to": tgt, "kind": "semantic", "score": round(score, 3)})
        degree[src] = degree.get(src, 0) + 1
        degree[tgt] = degree.get(tgt, 0) + 1
    return edges


def _semantic_graph_edges(
    grouped: Dict[UUID, list[list[float]]],
    seen: set[tuple[str, str]],
) -> list[GraphEdge]:
    """Build a sparse semantic graph with vectorised exact cosine scores.

    Legacy entry point: centroids are the mean of up to six chunk
    vectors per pad, computed in Python. Kept for the fallback path
    where a chunk has no pgvector copy (wrong dimension at write
    time), so that case keeps its exact historical behaviour.
    """
    reps: Dict[UUID, list[float]] = {}
    for pid, vectors in grouped.items():
        vectors = vectors[:6]
        dim = min(len(v) for v in vectors)
        rep = [sum(v[i] for v in vectors) / len(vectors) for i in range(dim)]
        if any(rep):
            reps[pid] = rep
    return _semantic_edges_from_reps(reps, seen)


# Request models
class RenameRequest(BaseModel):
    display_name: str

class SharingPolicyUpdate(BaseModel):
    policy: str  # "private", "whitelist", or "public"

class WhitelistUpdate(BaseModel):
    user_id: UUID

class ThemeUpdate(BaseModel):
    theme: Optional[str] = None  # "light", "dark", or None to follow the app-wide theme

class TagsUpdate(BaseModel):
    tags: list[str]

class FolderUpdate(BaseModel):
    folder: Optional[str] = None  # None/empty clears the folder (ungroups)

class NewPadRequest(BaseModel):
    pad_type: str = "canvas"
    # Empty = server-side localised default per pad type (see
    # `locale` below; the frontend usually sends its own localised
    # default, API callers may omit the name).
    display_name: str = ""
    # Language for server-side creation defaults (default pad name,
    # kanban/database column titles): fr/en/es/de/zh-CN. Absent =
    # the request's Accept-Language header, else French.
    locale: Optional[str] = Field(default=None, max_length=12)
    # Optional initial content for `pad_type=="document"`. Anything else is
    # ignored — the other pad types have their own default shapes below. Lets
    # callers create-and-fill in one round trip (e.g. the RAG chat's
    # "Add to notebook" button doesn't need a second PUT).
    content: Optional[str] = None
    # Optional initial structured data for database/kanban/gantt pads
    # (Notion CSV databases import atomically, no create-then-PUT window)
    # and for canvas pads (a template scene lands at creation, in the
    # same round trip — never applied over the user's first strokes).
    data: Optional[dict] = None
    folder: Optional[str] = Field(default=None, max_length=80)
    # Provenance attached at creation (Recall import): tags + source URL in
    # the same round trip instead of create + PUT tags + PUT card-meta.
    tags: Optional[List[str]] = Field(default=None, max_length=20)
    source_url: Optional[str] = Field(default=None, max_length=2048)
    # #62 strict: the new pad's single home. Absent = active (else
    # default) workspace; a workspace the caller cannot edit in is
    # 404 (non-member) / 403 (viewer), never a silent fallback.
    workspace_id: Optional[UUID] = None

class DocSaveRequest(BaseModel):
    content: str
    format: str = "markdown"
    # Optimistic concurrency: the updated_at the client last observed. If the
    # server-side pad has moved on since (another device saved in between), we
    # return 409 instead of clobbering. Optional so old clients keep working
    # while the frontend rolls out.
    expected_updated_at: Optional[datetime] = None


async def _cas_save_pad_data(
    session: AsyncSession,
    pad,
    new_data: PadContent,
    expected_updated_at: Optional[datetime],
) -> datetime:
    """Save pad.data with optimistic-concurrency compare-and-swap.

    When `expected_updated_at` is given we use a single atomic UPDATE with a
    WHERE clause matching the client's baseline — race-safe against two
    concurrent PUTs from different devices, unlike a "check then save" pair
    that both readers can pass before either commits.

    When `expected_updated_at` is None we fall back to the legacy save (no
    concurrency check) so unmigrated clients keep working.

    Returns the new updated_at timestamp so the endpoint can echo it back.
    Raises HTTPException(409) with a machine-readable body on version mismatch.
    """
    from database.models import PadStore  # local import; module-level is already imported below

    _enforce_legacy_pad_size(new_data, existing_data=getattr(pad, "data", None))
    # Strict schema check (#27): new shape deviations reject with 422,
    # deviations already in the stored payload are tolerated (legacy
    # pads stay editable), unknown keys pass through untouched.
    from domain.pad_schema import (
        PadDataValidationError,
        enforce_pad_data,
        stamp_schema_version,
    )
    try:
        enforce_pad_data(
            getattr(pad, "pad_type", None), new_data,
            pad_id=pad.id, existing=getattr(pad, "data", None),
            source="legacy_save",
        )
    except PadDataValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    new_data = stamp_schema_version(new_data)

    if expected_updated_at is None:
        # Targeted UPDATE plutôt que pad.save() : ce dernier reserialize
        # toutes les colonnes depuis le domaine, dont thumbnail_url et
        # source_url qui peuvent être None sur un Pad chargé depuis Redis
        # cache (avant que ces colonnes existent), et qui clobent alors
        # les valeurs fraîchement écrites par /card-meta ou /video-meta.
        new_updated_at = datetime.now(timezone.utc)
        stmt = (
            sa_update(PadStore)
            .where(PadStore.id == pad.id)
            .values(data=new_data, updated_at=new_updated_at)
        )
        await session.execute(stmt)
        await session.commit()
        pad._store.data = new_data
        pad._store.updated_at = new_updated_at
        pad.data = new_data
        pad.updated_at = new_updated_at
        await pad.invalidate_cache()
        _schedule_indexing(pad.id)
        return pad.updated_at

    # Always aware-UTC so the value we echo back matches what GET returns
    # (they end up going through the same isoformat + Postgres timestamptz).
    new_updated_at = datetime.now(timezone.utc)
    stmt = (
        sa_update(PadStore)
        .where(PadStore.id == pad.id)
        .where(PadStore.updated_at == expected_updated_at)
        .values(data=new_data, updated_at=new_updated_at)
    )
    result = await session.execute(stmt)
    if result.rowcount == 0:
        # Either the pad vanished or (much more likely) a peer wrote first.
        # Read the current server timestamp so the client can surface the diff.
        got = (await session.execute(
            sa_select(PadStore.updated_at).where(PadStore.id == pad.id)
        )).scalar_one_or_none()
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale_write",
                "message": "The pad was modified by another session since you loaded it.",
                "server_updated_at": got.isoformat() if got else None,
                "client_expected": expected_updated_at.isoformat(),
            },
        )
    await session.commit()
    # Keep the in-memory pad in sync so downstream code (auto-snapshot, RAG
    # reindex, sync-to-disk) sees the fresh data. Both the store *and* the
    # domain object need the new timestamp — Pad.cache() reads pad.updated_at
    # (not pad._store.updated_at), and a stale value there poisons Redis and
    # breaks the next round of optimistic-concurrency baselines.
    pad._store.data = new_data
    pad._store.updated_at = new_updated_at
    pad.data = new_data
    pad.updated_at = new_updated_at
    await pad.cache()
    _schedule_indexing(pad.id)
    return new_updated_at

@pad_router.post("/scratch")
async def get_or_create_scratch_pad(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Get or create the caller's Scratch pad (idempotent).

    The frontend calls this when it knows no scratch tab (Keycloak
    accounts never got one at login, or the scratch was trashed), so
    quick capture can always append somewhere. Creation is
    serialised per owner by ``application.scratch``: concurrent calls
    return the same markdown document in the default workspace
    instead of minting duplicates or a canvas.
    """
    from application.errors import ResourceNotFoundError
    from application.scratch import ensure_scratch_pad
    from database.pad_serialization import serialize_pad

    try:
        store, created = await ensure_scratch_pad(session, user.id)
    except ResourceNotFoundError:
        raise HTTPException(status_code=404, detail="User not found") from None
    # The DB row is authoritative; drop any stale cache entry (legacy
    # canvas shape, pre-repair workspace) so the next read rebuilds it.
    try:
        from cache import RedisClient
        redis = await RedisClient.get_instance()
        await redis.delete(f"pad:{store.id}")
    except Exception:
        log_best_effort_failure(logger, "scratch_cache_invalidate", pad_id=store.id)
    if created:
        schedule_pad_event(store.owner_id, "pad.created", store)
    return serialize_pad(
        store, include_data=True, include_whitelist=True, worker_id=None
    )

@pad_router.post("/import/bookmarks-csv")
async def import_bookmarks_csv(
    request: Request,
    user: Annotated[UserSession, Depends(require_auth)],
    session: Annotated[AsyncSession, Depends(get_session)],
    dry_run: bool = True,
    workspace_id: UUID | None = None,
):
    """Raw UTF-8 CSV, up to 1 MiB and 500 bookmarks. Preview by default."""
    from application.bookmarks_csv import MAX_BYTES, import_bookmarks, parse_csv
    from application.errors import ApplicationError

    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Maximum 1 MiB")
        raw.extend(chunk)
    try:
        return await import_bookmarks(session, user.id, workspace_id, parse_csv(raw), dry_run)
    except ApplicationError as error:
        raise HTTPException(error.status_code, str(error)) from error


@pad_router.post("/import/docx")
async def import_docx_file(
    request: Request,
    user: Annotated[UserSession, Depends(require_auth)],
    session: Annotated[AsyncSession, Depends(get_session)],
    dry_run: bool = True,
    workspace_id: UUID | None = None,
    filename: str | None = None,
):
    """Raw DOCX bytes, up to 20 MiB. Headings/tables/images/links mapped
    or explicitly flagged unmapped in the report. Preview by default."""
    from application.docx_import import MAX_BYTES, import_docx
    from application.errors import ApplicationError

    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Maximum 20 MiB")
        raw.extend(chunk)
    if not raw:
        raise HTTPException(400, "Fichier vide")
    try:
        return await import_docx(session, user.id, workspace_id, bytes(raw), filename, dry_run)
    except ApplicationError as error:
        raise HTTPException(error.status_code, str(error)) from error


@pad_router.post("/import/pdf")
async def import_pdf_file(
    request: Request,
    user: Annotated[UserSession, Depends(require_auth)],
    session: Annotated[AsyncSession, Depends(get_session)],
    dry_run: bool = True,
    workspace_id: UUID | None = None,
    filename: str | None = None,
):
    """Raw PDF bytes, up to 20 MiB. Headings (font-size heuristic),
    images and external links mapped; internal links and tables are
    explicitly flagged unmapped (not reliably detectable). Preview by
    default."""
    from application.pdf_import import MAX_BYTES, import_pdf
    from application.errors import ApplicationError

    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Maximum 20 MiB")
        raw.extend(chunk)
    if not raw:
        raise HTTPException(400, "Fichier vide")
    try:
        return await import_pdf(session, user.id, workspace_id, bytes(raw), filename, dry_run)
    except ApplicationError as error:
        raise HTTPException(error.status_code, str(error)) from error


@pad_router.post("/import/confluence-zip")
async def import_confluence_zip_file(
    request: Request,
    user: Annotated[UserSession, Depends(require_auth)],
    session: Annotated[AsyncSession, Depends(get_session)],
    dry_run: bool = True,
    workspace_id: UUID | None = None,
):
    """Raw Confluence HTML-export zip, up to 40 MiB. One pad per page;
    page-to-page links mapped to wikilinks or explicitly flagged
    unmapped. Preview by default."""
    from application.confluence_import import MAX_BYTES, import_confluence_zip
    from application.errors import ApplicationError

    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Maximum 40 MiB")
        raw.extend(chunk)
    if not raw:
        raise HTTPException(400, "Fichier vide")
    try:
        return await import_confluence_zip(session, user.id, workspace_id, bytes(raw), dry_run)
    except ApplicationError as error:
        raise HTTPException(error.status_code, str(error)) from error


@pad_router.post("/new")
async def create_new_pad(
    body: NewPadRequest = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    accept_language: Optional[str] = Header(default=None, alias="Accept-Language"),
) -> PadDict:
    """Create a new pad for the authenticated user"""
    try:
        req = body or NewPadRequest()
        VALID_PAD_TYPES = ("canvas", "document", "kanban", "gantt", "latex", "database")
        pad_type = req.pad_type if req.pad_type in VALID_PAD_TYPES else "canvas"
        locale = resolve_locale(req.locale, accept_language)
        display_name = (req.display_name or "").strip() or default_pad_name(pad_type, locale)

        # The Obsidian importer sends an idempotency key because a network
        # timeout can happen after the database commit but before the browser
        # receives the response. Replaying the same create must return the
        # original pad rather than silently duplicating the note.
        if isinstance(idempotency_key, str):
            from application.errors import ConflictError, ValidationError
            from application.pad_writes import PadWriteService
            from application.principal import Principal

            try:
                created, _replayed = await PadWriteService(session).create_pad(
                    Principal(id=user.id),
                    display_name=display_name,
                    pad_type=pad_type,
                    content=req.content if pad_type == "document" else None,
                    data=req.data,
                    folder=req.folder,
                    tags=req.tags,
                    source_url=req.source_url,
                    idempotency_key=idempotency_key,
                    workspace_id=req.workspace_id,
                    locale=locale,
                )
            except ConflictError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            except ValidationError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            except Exception as error:
                from application.errors import ApplicationError

                if isinstance(error, ApplicationError):
                    raise HTTPException(
                        status_code=error.status_code, detail=str(error)
                    ) from error
                raise

            try:
                pad_id = UUID(created["id"])
            except (KeyError, ValueError) as error:
                raise HTTPException(status_code=500, detail="Pad creation result is invalid") from error
            pad = await Pad.get_by_id(session, pad_id)
            if pad is None:
                raise HTTPException(status_code=409, detail="The pad created by this request is no longer available")
            return pad.to_dict()

        if pad_type == "document" and req.content is not None:
            _enforce_legacy_pad_size({"content": req.content, "format": "markdown"})
        if req.data is not None and pad_type in ("database", "kanban", "gantt", "canvas"):
            _enforce_legacy_pad_size(req.data)
            from domain.pad_schema import PadDataValidationError, enforce_pad_data
            try:
                enforce_pad_data(pad_type, req.data, source="legacy_create")
            except PadDataValidationError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error

        home_workspace_id = req.workspace_id
        if home_workspace_id is not None:
            from application.errors import ApplicationError
            from application.workspaces import require_workspace_role

            try:
                await require_workspace_role(
                    session, user.id, home_workspace_id, "editor"
                )
            except ApplicationError as error:
                raise HTTPException(
                    status_code=error.status_code, detail=str(error)
                ) from error
        pad = await Pad.create(
            session=session,
            owner_id=user.id,
            display_name=display_name,
            workspace_id=home_workspace_id,
            created_via="session",
        )
        pad.pad_type = pad_type
        pad.folder = (req.folder or "").strip() or None
        # Deduplicated like pad_writes: one tag row per pad keeps the
        # graph theme counts exact under plain count(*) aggregation.
        pad.tags = list(dict.fromkeys(
            t.strip().lstrip("#")[:50] for t in (req.tags or []) if t.strip()
        ))[:20]
        if req.source_url and req.source_url.strip().lower().startswith(("http://", "https://")):
            # Pad.save() deliberately never writes source_url from the domain
            # object (stale-cache guard); a brand-new pad has no stale cache,
            # so set it on the store row as an explicit change.
            pad.source_url = req.source_url.strip()
            pad._store.source_url = pad.source_url
        if pad_type == "canvas":
            # Truly blank unless a template scene was sent with the
            # creation request; identical shape to the API v1 path.
            from application.pad_writes import initial_canvas_data
            pad.data = initial_canvas_data(user.id, req.data)
        elif pad_type == "document":
            pad.data = {"content": req.content or "", "format": "markdown"}
        elif pad_type == "kanban":
            todo, doing, done = kanban_column_titles(locale)
            pad.data = {"columns": [
                {"id": "col-1", "title": todo, "cards": []},
                {"id": "col-2", "title": doing, "cards": []},
                {"id": "col-3", "title": done, "cards": []},
            ]}
        elif pad_type == "gantt":
            pad.data = {"tasks": []}
        if req.data is not None and pad_type in ("database", "kanban", "gantt"):
            pad.data = req.data
        elif pad_type == "latex":
            pad.data = {"source": ""}
        elif pad_type == "database":
            db_defaults = database_defaults(locale)
            pad.data = {
                "columns": [
                    {"id": "c-name", "name": db_defaults["name"]},
                    {"id": "c-status", "name": db_defaults["status"]},
                    {"id": "c-notes", "name": db_defaults["notes"]},
                ],
                "rows": [
                    {"id": "r-1", "cells": {"c-name": "", "c-status": db_defaults["todo"], "c-notes": ""}},
                    {"id": "r-2", "cells": {"c-name": "", "c-status": db_defaults["todo"], "c-notes": ""}},
                ],
                "groupBy": "c-status",
            }
        if isinstance(pad.data, dict):
            from domain.pad_schema import stamp_schema_version
            pad.data = stamp_schema_version(pad.data)
        await save_active_pad(pad, session)
        _schedule_indexing(pad.id)
        schedule_pad_event(pad.owner_id, "pad.created", pad)
        return pad.to_dict()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to create new pad: {str(e)}"
        )



class DuplicatePadRequest(BaseModel):
    display_name: Optional[str] = None


@pad_router.post("/{pad_id}/duplicate")
async def duplicate_pad(
    body: DuplicatePadRequest = None,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session),
) -> PadDict:
    """Duplicate a readable pad into a private copy owned by the caller.

    Content, type, folder and tags are copied; sharing, whitelist,
    comments, revisions and provenance are not — the copy starts
    private, in the source workspace when the caller can edit there,
    else in the caller's default workspace.
    """
    import copy as _copy

    source, user = pad_access
    name = ((body.display_name if body else None) or "").strip()         or f"{source.display_name} (copie)"
    workspace_id = source.workspace_id
    if workspace_id is not None and str(source.owner_id) != str(user.id):
        from application.errors import ApplicationError
        from application.workspaces import require_workspace_role

        try:
            await require_workspace_role(session, user.id, workspace_id, "editor")
        except ApplicationError:
            workspace_id = None
    pad = await Pad.create(
        session=session,
        owner_id=user.id,
        display_name=name[:200],
        workspace_id=workspace_id,
        created_via="session",
    )
    pad.pad_type = source.pad_type
    pad.folder = source.folder
    pad.tags = list(source.tags or [])
    pad.theme = source.theme
    pad.data = _copy.deepcopy(source.data) if isinstance(source.data, dict) else {}
    if isinstance(pad.data, dict):
        from domain.pad_schema import stamp_schema_version
        pad.data = stamp_schema_version(pad.data)
    await save_active_pad(pad, session)
    _schedule_indexing(pad.id)
    schedule_pad_event(pad.owner_id, "pad.created", pad)
    return pad.to_dict()


# ── Synchronized blocks (#464) ──────────────────────────────────────
# A sync block is a pad of type "sync_block" embedded by stable id
# (![[sync:<uuid>]]) in any number of host documents. These routes are
# declared before /{pad_id} so "sync-blocks" is never parsed as a pad
# id. Rights are the source pad's own, resolved in
# application.sync_blocks; an unreadable block is indistinguishable
# from a missing one.

class SyncBlockCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(default="", max_length=200_000)
    # Home workspace (usually the host pad's); absent = active/default.
    workspace_id: Optional[UUID] = None


class SyncBlockUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=100)
    content: Optional[str] = Field(default=None, max_length=200_000)
    expected_updated_at: Optional[datetime] = None


class SyncBlockResolveRequest(BaseModel):
    ids: List[UUID] = Field(default_factory=list, max_length=50)
    workspace_id: Optional[UUID] = None


def _sync_block_http(error: Exception) -> HTTPException:
    from application.errors import ApplicationError

    if isinstance(error, ApplicationError):
        return HTTPException(status_code=error.status_code, detail=error.message)
    raise error


@pad_router.get("/sync-blocks")
async def list_sync_blocks_endpoint(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Readable sync blocks for the insertion picker (no content)."""
    from application.sync_blocks import list_sync_blocks

    scope = await _workspace_scope(session, user.id, workspace_id)
    return {"blocks": await list_sync_blocks(session, user.id, workspace_id=scope)}


@pad_router.post("/sync-blocks")
async def create_sync_block_endpoint(
    body: SyncBlockCreateRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from application.sync_blocks import create_sync_block

    try:
        return await create_sync_block(
            session, user.id,
            title=body.title, content=body.content,
            workspace_id=body.workspace_id,
        )
    except Exception as error:
        raise _sync_block_http(error) from error


@pad_router.post("/sync-blocks/resolve")
async def resolve_sync_blocks_endpoint(
    body: SyncBlockResolveRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Resolve embeds for display; see application.sync_blocks."""
    from application.sync_blocks import resolve_sync_blocks

    scope = await _workspace_scope(session, user.id, body.workspace_id)
    try:
        blocks = await resolve_sync_blocks(
            session, user.id, body.ids, workspace_id=scope,
        )
    except Exception as error:
        raise _sync_block_http(error) from error
    return {"blocks": blocks}


@pad_router.get("/sync-blocks/{block_id}")
async def get_sync_block_endpoint(
    block_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from application.sync_blocks import get_sync_block_detail

    try:
        return await get_sync_block_detail(session, user.id, block_id)
    except Exception as error:
        raise _sync_block_http(error) from error


@pad_router.put("/sync-blocks/{block_id}")
async def update_sync_block_endpoint(
    block_id: UUID,
    body: SyncBlockUpdateRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from application.sync_blocks import update_sync_block

    try:
        return await update_sync_block(
            session, user.id, block_id,
            title=body.title, content=body.content,
            expected_updated_at=body.expected_updated_at,
        )
    except Exception as error:
        raise _sync_block_http(error) from error


@pad_router.get("/index")
async def list_pad_index(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    folder: Optional[str] = None,
    pad_type: Optional[str] = None,
    tag: Optional[str] = None,
    tags: Optional[str] = None,
    tags_match: str = "any",
    status: Optional[str] = None,
    title_query: Optional[str] = None,
    title_exact: Optional[str] = None,
    ids: Optional[str] = None,
    verification: Optional[str] = None,
    sort: str = "updated",
    cursor: Optional[str] = None,
    limit: int = 100,
    with_total: bool = False,
):
    """Bounded keyset page of pad summaries (boot paginé 2026-12-20).

    The dashboard, sidebar and Cmd+K page through this instead of
    receiving the whole library from /users/me at boot: at most
    200 summaries per call, opaque cursor, dashboard sorts and
    filters (folder incl. ``__none``, type, tag, saved/empty/
    ready, title substring/exact, explicit ids) evaluated in SQL.
    ``with_total=1`` adds the filtered total (one aggregate).

    ``tags`` (#491, comma-separated, at most 20) narrows further on
    top of the legacy single-``tag`` filter; ``tags_match`` picks
    ``any`` (at least one, default) or ``all`` (every one) of them.
    """
    from application.pads import PadQueryService

    if sort not in ("updated", "created", "name", "type", "sidebar"):
        raise HTTPException(400, "Invalid sort")
    if status is not None and status not in ("saved", "empty", "ready"):
        raise HTTPException(400, "Invalid status")
    if verification is not None and verification not in (
        "verified", "expired", "needs_review"
    ):
        raise HTTPException(400, "Invalid verification filter")
    if tags_match not in ("any", "all"):
        raise HTTPException(400, "tags_match must be 'any' or 'all'")
    tag_list = None
    if tags is not None:
        tag_list = [t.strip().lstrip("#")[:50] for t in tags.split(",") if t.strip()]
        if not tag_list:
            tag_list = None
        elif len(tag_list) > 20:
            raise HTTPException(422, "Too many tags (max 20)")
    pad_ids = None
    if ids is not None:
        pad_ids = []
        for raw in ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                pad_ids.append(UUID(raw))
            except ValueError:
                raise HTTPException(422, "Invalid pad id") from None
        if len(pad_ids) > 200:
            raise HTTPException(422, "Too many pad ids (max 200)")
    scope = await _workspace_scope(session, user.id, workspace_id)
    parsed = None
    if cursor:
        try:
            parsed = PadQueryService.decode_cursor(sort, cursor)
        except (ValueError, TypeError, KeyError, IndexError):
            raise HTTPException(400, "Invalid cursor") from None
    return await PadQueryService(session).list_pads_page(
        user.id,
        workspace_id=scope,
        folder=folder,
        pad_type=pad_type,
        tag=tag,
        tags=tag_list,
        tags_match=tags_match,
        status=status,
        title_query=title_query,
        title_exact=title_exact,
        pad_ids=pad_ids,
        verification=verification,
        sort=sort,
        cursor=parsed,
        limit=limit,
        with_total=with_total,
    )


@pad_router.get("/library-summary")
async def get_library_summary(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Dashboard/sidebar counters aggregated in SQL (boot paginé).

    Total, per-folder and per-tag counts (capped, with truncated
    flags) and the saved count -- O(distinct folders/tags), so
    the chrome never needs the whole library to count it.
    """
    from application.pads import PadQueryService

    scope = await _workspace_scope(session, user.id, workspace_id)
    return await PadQueryService(session).library_summary(
        user.id, workspace_id=scope
    )


@pad_router.get("/daily")
async def get_or_create_daily_pad(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Get or create today's daily note pad.

    On creation, unchecked tasks from yesterday's note are carried over and a
    "## Hier" section links back to it; the frontend fills in the AI summary
    asynchronously (marker comment) so creation never blocks on Ollama.
    """
    from datetime import date, timedelta
    from database.models.pad_model import PadStore as _PadStore
    from sqlalchemy import select as _sa_select
    from application.pads import PadQueryService

    today = date.today()
    title = today.strftime("%Y-%m-%d")
    month_names = ["janvier","février","mars","avril","mai","juin",
                   "juillet","août","septembre","octobre","novembre","décembre"]
    pretty = f"{today.day} {month_names[today.month - 1]} {today.year}"

    stmt = _sa_select(_PadStore).where(
        _PadStore.owner_id == user.id,
        _PadStore.display_name == title,
    )
    result = await session.execute(stmt)
    store = result.scalars().first()

    if store:
        from cache import RedisClient
        redis = await RedisClient.get_instance()
        pad = Pad.from_store(store, redis)
        await pad.ensure_worker()
    else:
        yesterday_title = (today - timedelta(days=1)).strftime("%Y-%m-%d")
        y_stmt = _sa_select(_PadStore).where(
            _PadStore.owner_id == user.id,
            _PadStore.display_name == yesterday_title,
        )
        y_store = (await session.execute(y_stmt)).scalars().first()

        carried_tasks: list[str] = []
        yesterday_section = ""
        if y_store and isinstance(y_store.data, dict):
            y_content = y_store.data.get("content", "") or ""
            carried_tasks = [
                line for line in y_content.splitlines()
                if line.strip().startswith("- [ ]") and line.strip() != "- [ ]"
            ]
            yesterday_section = (
                f"\n## Hier ([[{yesterday_title}]])\n"
                f"<!-- ai-summary-pending:{y_store.id} -->\n"
            )

        objectives = "\n".join(carried_tasks) if carried_tasks else "- [ ] "
        template = (
            f"# {pretty}\n\n"
            f"## Objectifs\n{objectives}\n"
            f"{yesterday_section}\n"
            f"## Notes\n\n\n## Liens\n"
        )

        pad = await Pad.create(session=session, owner_id=user.id, display_name=title, created_via="session")
        pad.pad_type = "document"
        pad.data = {"content": template, "format": "markdown"}
        await save_active_pad(pad, session)
        schedule_pad_event(pad.owner_id, "pad.created", pad)

    return pad.to_dict()


@pad_router.get("/activity")
async def get_activity(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
) -> ActivityResponse:
    """Daily edit counts for the activity heatmap (last ~6 months).

    Counts version snapshots per day across the user's pads; also folds in each
    pad's updated_at so days without snapshots still register."""
    from datetime import date, timedelta
    from sqlalchemy import select as _sel, func as _f, cast, Date

    since = date.today() - timedelta(days=182)

    scope = await _workspace_scope(session, user.id, workspace_id)
    # Scale lot 2026-12-19: never materialise every pad id to bind
    # it back as an IN list (O(library) transfer + bind-parameter
    # ceiling); the owned-pad set stays a SQL subquery.
    pad_ids_stmt = _sel(PadStore.id).where(
        PadStore.owner_id == user.id, PadStore.deleted_at.is_(None)
    )
    if scope is not None:
        pad_ids_stmt = pad_ids_stmt.where(PadStore.workspace_id == scope)
    counts: Dict[str, int] = {}

    if True:
        stmt = (
            _sel(cast(PadVersion.created_at, Date).label("day"), _f.count())
            .where(PadVersion.pad_id.in_(pad_ids_stmt), cast(PadVersion.created_at, Date) >= since)
            .group_by("day")
        )
        for day, n in (await session.execute(stmt)).all():
            counts[day.isoformat()] = n

        upd_stmt = _sel(cast(PadStore.updated_at, Date).label("day"), _f.count()).where(
            PadStore.owner_id == user.id,
            PadStore.deleted_at.is_(None),
            cast(PadStore.updated_at, Date) >= since
        )
        if scope is not None:
            upd_stmt = upd_stmt.where(PadStore.workspace_id == scope)
        upd_stmt = upd_stmt.group_by("day")
        for day, n in (await session.execute(upd_stmt)).all():
            key = day.isoformat()
            counts[key] = counts.get(key, 0) + n

    return {"since": since.isoformat(), "counts": counts}


async def _graph_semantic_edges(session, accessible_ids, seen):
    """Semantic graph edges + indexed node count (lot C bounded).

    SQL centroids (avg of the first six chunk vectors per pad) into
    a float32 matrix row by row -- never a dict of Python float
    lists for the whole library. If any chunk in scope has no
    vector (or off PostgreSQL), the centroid is rebuilt from a
    streamed embedding_vec cursor, accumulating per-pad sums batch by batch
    (``chunk_text``/``data`` never selected either way).
    """
    from database.models.embedding_model import PadEmbedding

    bind = session.bind
    if bind is not None and bind.dialect.name == "postgresql":
        raw, complete = await PadEmbedding.pad_centroids(
            session, accessible_ids, 6
        )
    else:
        raw, complete = {}, False
    if complete:
        ids = [pid for pid, vec in raw.items() if any(vec)]
        indexed_nodes = len(raw)
        if len(ids) < 2:
            return [], indexed_nodes
        matrix = np.asarray([raw[pid] for pid in ids], dtype=np.float32)
        edges = await run_in_threadpool(
            _semantic_edges_from_matrix, ids, matrix, seen
        )
        return edges, indexed_nodes

    # Streamed legacy fallback: mean of up to six chunk vectors per
    # pad, dimension = shortest vector seen (legacy truncation).
    sums: Dict[UUID, list] = {}  # pad_id -> [sum list, count]
    async for row in PadEmbedding.stream_pad_embeddings(
        session, accessible_ids, 6
    ):
        embedding = row.embedding_vec
        if not isinstance(embedding, list) or not embedding:
            continue
        entry = sums.get(row.pad_id)
        if entry is None:
            sums[row.pad_id] = [list(embedding), 1]
            continue
        total, count = entry
        dim = min(len(total), len(embedding))
        entry[0] = [total[i] + embedding[i] for i in range(dim)]
        entry[1] = count + 1
    reps = {
        pid: [x / count for x in total]
        for pid, (total, count) in sums.items()
    }
    indexed_nodes = len(reps)
    edges = await run_in_threadpool(_semantic_edges_from_reps, reps, seen)
    return edges, indexed_nodes


@pad_router.get("/graph")
async def get_knowledge_graph(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    limit: int = 10000,
    level: Optional[str] = None,
    theme: Optional[str] = None,
) -> GraphResponse:
    """Graph nodes/edges, or the themes-first level for big libraries.

    Default (no level/theme): the historical node graph, unchanged
    while the readable library fits the node cap; past the cap it
    opens on themes instead of silently showing only the oldest
    ``limit`` pads (#343 tranche 3). ``level=themes`` asks for the
    bounded aggregates explicitly, ``level=pads`` forces the capped
    node graph, and ``theme=tag:<label>`` / ``theme=term:<label>``
    loads one theme's pads on demand (capped, truncated flagged).
    """
    from application.pads import PadQueryService

    # Nodes + wikilink targets from the small graph projection
    # (metadata + materialized wikilinks column). This endpoint used
    # to load the full ``data`` of every readable pad and regex-scan
    # it (measured 2026-12-19 on the real library: 5,317 pads,
    # 1.37 G content characters, ~6.4 s of detoast alone for 6
    # wikilinks; the projection is ~11 ms of SQL). created_at feeds
    # the graph's timeline scrubber (chantier #21).
    scope = await _workspace_scope(session, user.id, workspace_id)
    if level not in (None, "themes", "pads"):
        raise HTTPException(422, "Invalid graph level")
    theme_filter = None
    if theme is not None:
        kind, sep, label = theme.partition(":")
        label = label.strip()
        if kind not in ("tag", "term") or not sep or not label or len(label) > 80:
            raise HTTPException(422, "Invalid graph theme")
        theme_filter = (kind, label)
    limit = max(1, min(limit, GRAPH_NODE_CAP))
    service = PadQueryService(session)
    if theme_filter is None and level == "themes":
        overview = await service.graph_theme_overview(
            user.id, workspace_id=scope
        )
        return {
            "nodes": [], "edges": [], "indexed_nodes": 0,
            "concepts": [], "truncated": False, "limit": limit,
            "mode": "themes", "total": overview["total"],
            "themes": overview["themes"],
            "pinned_themes": await _graph_pinned_themes(
                session, user.id, scope),
            "unthemed": overview["unthemed"], "theme": None,
        }
    if theme_filter is not None and limit == GRAPH_NODE_CAP:
        # One theme on demand stays a readable map, not a second
        # whole-library dump: default drill cap 2,000 pads.
        limit = 2000
    # Bounded graph (scale lot 2026-12-19): a whole-library graph
    # is O(n) payload (17.3 MB measured at 100k pads) and O(n^2)
    # semantic edges. Cap the node set (most recent first is not
    # assumed: rows stay in created_at order, truncated flag tells
    # the client the picture is partial).
    rows = await service.list_accessible_graph_rows(
        user.id, workspace_id=scope, limit=limit + 1, theme=theme_filter
    )
    truncated = len(rows) > limit
    if truncated and theme_filter is None and level is None and limit >= GRAPH_NODE_CAP:
        # Past the node cap the old picture was silently the oldest
        # 10,000 pads. Open on themes instead: bounded aggregates
        # over the whole readable library, pads loaded per theme.
        # The capped probe above is the only node fetch, so memory
        # stays bounded; under the cap nothing changes at all.
        overview = await service.graph_theme_overview(
            user.id, workspace_id=scope
        )
        return {
            "nodes": [], "edges": [], "indexed_nodes": 0,
            "concepts": [], "truncated": False, "limit": limit,
            "mode": "themes", "total": overview["total"],
            "themes": overview["themes"],
            "pinned_themes": await _graph_pinned_themes(
                session, user.id, scope),
            "unthemed": overview["unthemed"], "theme": None,
        }
    rows = rows[:limit]

    nodes: List[GraphNode] = [{
        "id": str(r["id"]),
        "label": r["display_name"],
        "type": r["pad_type"] or "canvas",
        "is_scratch": bool(r["is_scratch"]),
        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        "tags": list(r["tags"] or []),
    } for r in rows]

    # Wikilinks may target any pad type, so the name->id map covers
    # every node. Duplicate names keep the legacy last-wins rule
    # (rows are in created_at order).
    name_to_id = {(r["display_name"] or "").lower(): str(r["id"]) for r in rows}

    edges: List[GraphEdge] = []
    seen = set()
    for r in rows:
        if r["pad_type"] != "document":
            continue
        src = str(r["id"])
        for target in r["wikilinks"]:
            tgt = name_to_id.get(target.lower())
            if tgt and tgt != src and (src, tgt) not in seen:
                seen.add((src, tgt))
                edges.append({"from": src, "to": tgt})

    # Imported libraries rarely contain hand-authored [[wikilinks]].
    # Enrich the graph with a few strong semantic neighbours from the
    # existing RAG index. A graph centroid uses at most six chunks
    # per pad; that cap and the mean now happen in SQL over the
    # pgvector column (avg(embedding_vec), binary transfer), where
    # the legacy path shipped every chunk's JSONB vector to Python
    # (measured 2026-12-19: 6,051 rows, 62 M JSON characters, ~2.1 s
    # of detoast alone; that column is gone since f97c0ffee020). If
    # any chunk in scope has no vector (wrong dimension at write
    # time), the streamed path over embedding_vec runs instead.
    indexed_nodes = 0
    try:
        from database.models.embedding_model import PadEmbedding
        from services.similarity import (
            heavy_similarity_slot,
            suggestion_cache_get,
            suggestion_cache_put,
        )

        accessible_ids = [r["id"] for r in rows]
        # Lot C: the semantic enrichment is the heavy part (centroid
        # scan + pairwise cosine). It is cached briefly on a
        # fingerprint of the accessible set + embeddings + wikilink
        # edges (any pad/embedding change misses), computed under a
        # process-wide semaphore, and the pairwise step itself runs
        # in row blocks (see _semantic_edges_from_matrix) instead of
        # a full N x N matrix. The anomaly fallback streams
        # embedding_vec batch by batch instead of materialising them.
        emb_fingerprint = await PadEmbedding.embedding_fingerprint(
            session, accessible_ids, 6
        )
        cache_key = (
            "graph-semantic", str(user.id),
            str(scope) if scope else None,
            hash(frozenset(accessible_ids)), emb_fingerprint,
            hash(frozenset(seen)),
        )
        cached = suggestion_cache_get(cache_key)
        if cached is not None:
            semantic_edges, indexed_nodes = cached
            edges.extend(semantic_edges)
        else:
            async with heavy_similarity_slot():
                cached = suggestion_cache_get(cache_key)
                if cached is not None:
                    semantic_edges, indexed_nodes = cached
                    edges.extend(semantic_edges)
                else:
                    semantic_edges, indexed_nodes = (
                        await _graph_semantic_edges(
                            session, accessible_ids, seen
                        )
                    )
                    suggestion_cache_put(
                        cache_key, (semantic_edges, indexed_nodes)
                    )
                    edges.extend(semantic_edges)
    except Exception:
        log_best_effort_failure(logger, "semantic_graph_edges")

    # Shared content concepts (#341): aggregate the materialised
    # per-pad candidate terms (services.content_terms) over the
    # already-capped node set. Bounded by construction (<= 18
    # concepts, <= 80 member ids each, exact counts), no content
    # scan, no invented label: a concept exists only if at least
    # three pads in scope literally contain the word. Labels the
    # client will already draw from tags/title terms are excluded
    # server-side only for exact tag matches; the client dedupes
    # the rest when merging concept sources.
    concepts = []
    try:
        from services.content_terms import (
            aggregate_content_concepts_cached,
        )

        tag_labels = {
            str(tag).lstrip("#")
            for r in rows for tag in (r.get("tags") or [])
        }
        # #343 first tranche: the deterministic concept aggregation
        # is cached server-side on a fingerprint of its exact inputs
        # (any term/tag/membership write misses), and runs in the
        # threadpool so even a miss never blocks the event loop for
        # the ~42 ms measured at 5,320 pads. Same payload as the
        # uncached aggregation; rows already carry id/content_terms,
        # so no per-pad dict copy is built either.
        concepts = await run_in_threadpool(
            aggregate_content_concepts_cached,
            rows,
            exclude_labels=tag_labels,
        )
    except Exception:
        log_best_effort_failure(logger, "content_concepts")

    return {"nodes": nodes, "edges": edges, "indexed_nodes": indexed_nodes,
            "concepts": concepts,
            "truncated": truncated, "limit": limit,
            "mode": "pads",
            "theme": (
                {"id": f"{theme_filter[0]}:{theme_filter[1]}",
                 "kind": theme_filter[0], "label": theme_filter[1],
                 "count": len(nodes),
                 "pinned": await _graph_theme_is_pinned(
                     session, user.id, scope, theme_filter)}
                if theme_filter is not None else None
            )}

# ── Folder concept graph (#498) ─────────────────────────────────────
# Opt-in, folder-scoped layer over the existing deterministic content
# concepts (#341/#343, services.content_terms): computed and returned
# only for a folder whose owner turned it on
# (application.folder_concepts), strictly over that owner's own pads
# in that folder. The node/edge projection below is the same small
# wikilink graph as GET /graph, just filtered to one (owner, folder)
# pair; GET /graph itself is untouched by any of this code, so its
# response stays byte-identical to before (#498 "graphe wikilinks
# inchangé par défaut").


class FolderGraphNode(TypedDict):
    id: str
    label: str
    type: str
    is_scratch: bool
    created_at: Optional[str]
    tags: List[str]


class FolderGraphResponse(TypedDict):
    folder: str
    enabled: bool
    nodes: List[FolderGraphNode]
    edges: List[GraphEdge]
    concepts: List[GraphConcept]
    hidden: List[str]
    truncated: bool
    limit: int


@pad_router.get("/graph/folder")
async def get_folder_graph(
    folder: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> FolderGraphResponse:
    """One owner's own folder: its pads, their wikilinks, and -- only
    if this folder opted in -- its content concepts (#498). Own
    folders only (``PadQueryService.list_owner_folder_graph_rows``): a
    folder owned by someone else is indistinguishable from an empty
    one of the caller's own, so nothing about it leaks.
    """
    from application.errors import ApplicationError
    from application.folder_concepts import (
        FOLDER_CONCEPT_PAD_CAP,
        clean_folder_name,
        get_folder_concept_setting,
        list_hidden_concepts,
    )
    from application.pads import PadQueryService
    from services.content_terms import aggregate_content_concepts

    try:
        name = clean_folder_name(folder)
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)
    rows = await PadQueryService(session).list_owner_folder_graph_rows(
        user.id, name, limit=FOLDER_CONCEPT_PAD_CAP + 1,
    )
    truncated = len(rows) > FOLDER_CONCEPT_PAD_CAP
    rows = rows[:FOLDER_CONCEPT_PAD_CAP]

    nodes: List[FolderGraphNode] = [{
        "id": str(r["id"]), "label": r["display_name"],
        "type": r["pad_type"] or "canvas", "is_scratch": bool(r["is_scratch"]),
        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        "tags": list(r["tags"] or []),
    } for r in rows]
    name_to_id = {(r["display_name"] or "").lower(): str(r["id"]) for r in rows}
    edges: List[GraphEdge] = []
    seen = set()
    for r in rows:
        if r["pad_type"] != "document":
            continue
        src = str(r["id"])
        for target in r["wikilinks"]:
            tgt = name_to_id.get(target.lower())
            if tgt and tgt != src and (src, tgt) not in seen:
                seen.add((src, tgt))
                edges.append({"from": src, "to": tgt})

    setting = await get_folder_concept_setting(session, user.id, name)
    hidden = await list_hidden_concepts(session, user.id, name)
    concepts: List[GraphConcept] = []
    if setting["enabled"]:
        try:
            tag_labels = {
                str(tag).lstrip("#") for r in rows for tag in (r.get("tags") or [])
            }
            hidden_set = set(hidden)
            all_concepts = await run_in_threadpool(
                aggregate_content_concepts, rows, exclude_labels=tag_labels,
            )
            concepts = [c for c in all_concepts if c["label"] not in hidden_set]
        except Exception:
            log_best_effort_failure(logger, "folder_content_concepts")

    return {
        "folder": name, "enabled": setting["enabled"], "nodes": nodes,
        "edges": edges, "concepts": concepts, "hidden": hidden,
        "truncated": truncated, "limit": FOLDER_CONCEPT_PAD_CAP,
    }


@pad_router.get("/graph/folder/concepts/passages")
async def get_folder_concept_passages(
    folder: str,
    label: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Explainable passage(s) for one folder concept (#498): the
    excerpt(s) that make the concept exist, never a black box.
    404 when the folder's opt-in is off or the label is not a current
    concept -- same answer either way, nothing distinguishes them.
    """
    from application.errors import ApplicationError
    from application.folder_concepts import concept_passages

    try:
        result = await concept_passages(session, user.id, folder, label)
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)
    if result is None:
        raise HTTPException(404, "Concept not found")
    return result


class FolderConceptHiddenIn(BaseModel):
    folder: str
    label: str
    hidden: bool


@pad_router.get("/graph/folder/concepts/hidden")
async def get_folder_concept_hidden(
    folder: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    from application.errors import ApplicationError
    from application.folder_concepts import list_hidden_concepts

    try:
        return {"hidden": await list_hidden_concepts(session, user.id, folder)}
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)


@pad_router.put("/graph/folder/concepts/hidden")
async def put_folder_concept_hidden(
    body: FolderConceptHiddenIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Hide/unhide one concept for this folder (#498 "masquage en un
    geste"): persistent, own-scoped, never deletes pads or wikilinks.
    """
    from application.errors import ApplicationError
    from application.folder_concepts import set_concept_hidden

    try:
        hidden = await set_concept_hidden(
            session, user.id, body.folder, body.label, body.hidden
        )
    except ApplicationError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message)
    return {"hidden": hidden}


# ── Graph pins (#343 tranche 2 + theme drill-down) ──────────────────
# Positions the user gave pads by dragging them on the graph, stored
# per user and per graph scope so the same map comes back on reload
# and on another device. Only coordinates are stored, never content.
# Strictly own rows: another user's pins are never read, and a pad the
# caller cannot read (or that lives outside the scope, or in the
# trash) cannot be pinned -- it is silently dropped from the batch,
# so existence is never leaked. Bounded: <= 500 pins per request,
# <= 2000 per user+scope, finite coordinates within +/-1_000_000.
# ``?theme=tag:<label>`` / ``?theme=term:<label>`` addresses the pins
# of one theme drill-down instead of the whole-library map: that
# layout is computed on the theme's pads only, so its positions are
# a separate map. A drill pin additionally requires the pad to carry
# the theme right now; anything else is dropped silently, exactly
# like an unreadable pad, so no vocabulary ever leaks.


class GraphPinIn(BaseModel):
    pad_id: UUID
    x: float
    y: float

    @field_validator("x", "y", mode="before")
    @classmethod
    def _finite_bounded(cls, value):
        from database.models.graph_pin_model import GRAPH_PIN_COORD_LIMIT

        # Reject non-finite/huge coordinates here, before pydantic
        # stores them as the error input: FastAPI cannot JSON-encode
        # an inf/NaN error detail and would answer 500 instead of 422.
        if isinstance(value, float) and (
            not math.isfinite(value) or abs(value) > GRAPH_PIN_COORD_LIMIT
        ):
            return "coordinate out of bounds"
        if isinstance(value, int) and abs(value) > GRAPH_PIN_COORD_LIMIT:
            return "coordinate out of bounds"
        return value


class GraphPinsPutRequest(BaseModel):
    pins: List[GraphPinIn] = Field(default_factory=list, max_length=500)


def _graph_pin_scope_key(scope, theme=None) -> str:
    from database.models.graph_pin_model import GRAPH_PIN_SCOPE_ALL

    base = str(scope) if scope else GRAPH_PIN_SCOPE_ALL
    if theme is None:
        return base
    return f"{base}|{theme[0]}:{theme[1]}"


def _parse_graph_theme_param(theme):
    """``tag:<label>`` / ``term:<label>`` -> (kind, label), or 422."""
    if theme is None:
        return None
    kind, sep, label = theme.partition(":")
    normalized = _normalize_theme_pin(kind, label) if sep else None
    if normalized is None:
        raise HTTPException(422, "Invalid graph theme")
    return normalized


def _pad_carries_theme(row, theme) -> bool:
    values = row.tags if theme[0] == "tag" else row.content_terms
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            values = [values]
    return isinstance(values, (list, tuple)) and theme[1] in values


@pad_router.get("/graph/pins")
async def get_graph_pins(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    theme: Optional[str] = None,
) -> dict:
    """Own pinned graph positions for this scope (bounded, own only)."""
    from database.models.graph_pin_model import (
        GRAPH_PIN_MAX_PER_SCOPE,
        GraphPinStore,
    )

    scope = await _workspace_scope(session, user.id, workspace_id)
    theme_filter = _parse_graph_theme_param(theme)
    rows = (await session.execute(
        sa_select(GraphPinStore.pad_id, GraphPinStore.x, GraphPinStore.y)
        .where(
            GraphPinStore.user_id == UUID(str(user.id)),
            GraphPinStore.scope_key == _graph_pin_scope_key(
                scope, theme_filter),
        )
        .order_by(GraphPinStore.pad_id)
        .limit(GRAPH_PIN_MAX_PER_SCOPE)
    )).all()
    return {"pins": [
        {"pad_id": str(pad_id), "x": x, "y": y} for pad_id, x, y in rows
    ]}


@pad_router.put("/graph/pins")
async def put_graph_pins(
    body: GraphPinsPutRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    theme: Optional[str] = None,
) -> dict:
    """Upsert own pinned positions (debounced batch from the client).

    Pads the caller cannot read in this scope are dropped silently;
    the response only counts what was stored.
    """
    from types import SimpleNamespace

    from application.authorization import PadAction, authorize_many
    from database.models.graph_pin_model import (
        GRAPH_PIN_MAX_PER_SCOPE,
        GraphPinStore,
    )

    scope = await _workspace_scope(session, user.id, workspace_id)
    theme_filter = _parse_graph_theme_param(theme)
    scope_key = _graph_pin_scope_key(scope, theme_filter)
    user_id = UUID(str(user.id))
    # Last write wins inside one batch.
    wanted = {pin.pad_id: pin for pin in body.pins}
    if not wanted:
        return {"stored": 0}

    pad_rows = (await session.execute(
        sa_select(
            PadStore.id, PadStore.owner_id, PadStore.folder,
            PadStore.sharing_policy, PadStore.whitelist,
            PadStore.workspace_id, PadStore.deleted_at,
            PadStore.tags, PadStore.content_terms,
        ).where(PadStore.id.in_(list(wanted)))
    )).all()
    candidates = [
        SimpleNamespace(
            id=row.id, owner_id=row.owner_id, folder=row.folder,
            sharing_policy=row.sharing_policy, whitelist=row.whitelist,
        )
        for row in pad_rows
        if row.deleted_at is None
        and (scope is None or str(row.workspace_id) == str(scope))
        and (theme_filter is None or _pad_carries_theme(row, theme_filter))
    ]
    allowed = await authorize_many(session, user, candidates, PadAction.READ)
    accepted = {
        cand.id: wanted[cand.id]
        for cand, ok in zip(candidates, allowed) if ok
    }
    if not accepted:
        return {"stored": 0}

    existing = {
        row.pad_id: row
        for row in (await session.execute(
            sa_select(GraphPinStore).where(
                GraphPinStore.user_id == user_id,
                GraphPinStore.scope_key == scope_key,
            )
        )).scalars().all()
    }
    new_count = sum(1 for pad_id in accepted if pad_id not in existing)
    if len(existing) + new_count > GRAPH_PIN_MAX_PER_SCOPE:
        raise HTTPException(
            413,
            f"Graph pin limit reached ({GRAPH_PIN_MAX_PER_SCOPE} per scope)",
        )
    now = datetime.now(timezone.utc)
    for pad_id, pin in accepted.items():
        row = existing.get(pad_id)
        if row is None:
            session.add(GraphPinStore(
                user_id=user_id, scope_key=scope_key, pad_id=pad_id,
                x=pin.x, y=pin.y, created_at=now, updated_at=now,
            ))
        else:
            row.x = pin.x
            row.y = pin.y
            row.updated_at = now
    await session.commit()
    return {"stored": len(accepted)}


@pad_router.delete("/graph/pins/{pad_id}")
async def delete_graph_pin(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    theme: Optional[str] = None,
) -> dict:
    """Remove one own pin (idempotent; other users' pins untouched)."""
    from sqlalchemy import delete as sa_delete

    from database.models.graph_pin_model import GraphPinStore

    scope = await _workspace_scope(session, user.id, workspace_id)
    result = await session.execute(
        sa_delete(GraphPinStore).where(
            GraphPinStore.user_id == UUID(str(user.id)),
            GraphPinStore.scope_key == _graph_pin_scope_key(
                scope, _parse_graph_theme_param(theme)),
            GraphPinStore.pad_id == pad_id,
        )
    )
    await session.commit()
    return {"removed": int(result.rowcount or 0)}


@pad_router.delete("/graph/pins")
async def delete_graph_pins(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    theme: Optional[str] = None,
) -> dict:
    """Reset: remove every own pin in this scope."""
    from sqlalchemy import delete as sa_delete

    from database.models.graph_pin_model import GraphPinStore

    scope = await _workspace_scope(session, user.id, workspace_id)
    result = await session.execute(
        sa_delete(GraphPinStore).where(
            GraphPinStore.user_id == UUID(str(user.id)),
            GraphPinStore.scope_key == _graph_pin_scope_key(
                scope, _parse_graph_theme_param(theme)),
        )
    )
    await session.commit()
    return {"removed": int(result.rowcount or 0)}


# ── Graph theme pins (#343) ─────────────────────────────────────────
# A theme pinned in the themes-first level keeps its place at the top
# of the themes panel, in pin order, on reload and on another device.
# Same contract as pad pins: strictly own rows, per graph scope,
# bounded (<= 24 per user+scope, label <= 80 chars). Pinning requires
# the theme to exist for the caller right now (>= 3 readable pads
# carry it in this scope); anything else is an indistinguishable 404,
# so another user's private vocabulary never leaks. A pin whose
# theme later fades is kept and reported unavailable, not dropped.


def _normalize_theme_pin(kind, label):
    """(kind, label) normalised like the overview, or None if invalid."""
    from database.models.graph_pin_model import GRAPH_THEME_PIN_LABEL_MAX

    if kind not in ("tag", "term") or not isinstance(label, str):
        return None
    label = label.strip()
    if kind == "tag":
        label = label.lstrip("#").strip()
    if not label or len(label) > GRAPH_THEME_PIN_LABEL_MAX:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        return None
    return kind, label


async def _graph_pinned_themes(session, user_id, scope) -> list:
    """Own pinned themes with exact current counts (bounded <= 24)."""
    from application.pads import PadQueryService
    from database.models.graph_pin_model import (
        GRAPH_THEME_PIN_MAX_PER_SCOPE,
        GRAPH_THEME_PIN_MIN_COUNT,
        GraphThemePinStore,
    )

    rows = (await session.execute(
        sa_select(
            GraphThemePinStore.kind,
            GraphThemePinStore.label,
            GraphThemePinStore.position,
        )
        .where(
            GraphThemePinStore.user_id == UUID(str(user_id)),
            GraphThemePinStore.scope_key == _graph_pin_scope_key(scope),
        )
        .order_by(
            GraphThemePinStore.position,
            GraphThemePinStore.kind,
            GraphThemePinStore.label,
        )
        .limit(GRAPH_THEME_PIN_MAX_PER_SCOPE)
    )).all()
    if not rows:
        return []
    counts = await PadQueryService(session).graph_theme_counts(
        UUID(str(user_id)),
        [(row.kind, row.label) for row in rows],
        workspace_id=scope,
    )
    return [
        {
            "id": f"{row.kind}:{row.label}",
            "kind": row.kind,
            "label": row.label,
            "count": counts.get((row.kind, row.label), 0),
            "position": int(row.position),
            "available": counts.get((row.kind, row.label), 0)
            >= GRAPH_THEME_PIN_MIN_COUNT,
        }
        for row in rows
    ]


async def _graph_theme_is_pinned(session, user_id, scope, theme) -> bool:
    from database.models.graph_pin_model import GraphThemePinStore

    row = (await session.execute(
        sa_select(GraphThemePinStore.label).where(
            GraphThemePinStore.user_id == UUID(str(user_id)),
            GraphThemePinStore.scope_key == _graph_pin_scope_key(scope),
            GraphThemePinStore.kind == theme[0],
            GraphThemePinStore.label == theme[1],
        )
    )).first()
    return row is not None


class GraphThemePinIn(BaseModel):
    kind: str
    label: str


@pad_router.get("/graph/theme-pins")
async def get_graph_theme_pins(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
) -> dict:
    """Own pinned graph themes for this scope, with current counts."""
    scope = await _workspace_scope(session, user.id, workspace_id)
    return {"pinned_themes": await _graph_pinned_themes(
        session, user.id, scope)}


@pad_router.post("/graph/theme-pins")
async def pin_graph_theme(
    body: GraphThemePinIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
) -> dict:
    """Pin one theme (idempotent; appended after existing pins)."""
    from application.pads import PadQueryService
    from database.models.graph_pin_model import (
        GRAPH_THEME_PIN_MAX_PER_SCOPE,
        GRAPH_THEME_PIN_MIN_COUNT,
        GraphThemePinStore,
    )
    from sqlalchemy import func as sa_func

    normalized = _normalize_theme_pin(body.kind, body.label)
    if normalized is None:
        raise HTTPException(422, "Invalid graph theme")
    kind, label = normalized
    scope = await _workspace_scope(session, user.id, workspace_id)
    scope_key = _graph_pin_scope_key(scope)
    user_id = UUID(str(user.id))
    existing = (await session.execute(
        sa_select(GraphThemePinStore).where(
            GraphThemePinStore.user_id == user_id,
            GraphThemePinStore.scope_key == scope_key,
            GraphThemePinStore.kind == kind,
            GraphThemePinStore.label == label,
        )
    )).scalars().first()
    if existing is not None:
        return {"pinned": True, "position": int(existing.position)}
    total, max_position = (await session.execute(
        sa_select(
            sa_func.count(),
            sa_func.coalesce(sa_func.max(GraphThemePinStore.position), -1),
        ).where(
            GraphThemePinStore.user_id == user_id,
            GraphThemePinStore.scope_key == scope_key,
        )
    )).one()
    if int(total) >= GRAPH_THEME_PIN_MAX_PER_SCOPE:
        raise HTTPException(
            413,
            f"Graph theme pin limit reached "
            f"({GRAPH_THEME_PIN_MAX_PER_SCOPE} per scope)",
        )
    counts = await PadQueryService(session).graph_theme_counts(
        user_id, [(kind, label)], workspace_id=scope)
    if counts.get((kind, label), 0) < GRAPH_THEME_PIN_MIN_COUNT:
        # Unknown, unreadable, out of scope or below the theme floor:
        # one indistinguishable answer, nothing leaked.
        raise HTTPException(404, "Theme not found")
    position = int(max_position) + 1
    now = datetime.now(timezone.utc)
    session.add(GraphThemePinStore(
        user_id=user_id, scope_key=scope_key, kind=kind, label=label,
        position=position, created_at=now, updated_at=now,
    ))
    await session.commit()
    return {"pinned": True, "position": position}


@pad_router.delete("/graph/theme-pins")
async def unpin_graph_theme(
    kind: str,
    label: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
) -> dict:
    """Remove one own theme pin (idempotent; others untouched)."""
    from sqlalchemy import delete as sa_delete

    from database.models.graph_pin_model import GraphThemePinStore

    normalized = _normalize_theme_pin(kind, label)
    if normalized is None:
        raise HTTPException(422, "Invalid graph theme")
    kind, label = normalized
    scope = await _workspace_scope(session, user.id, workspace_id)
    result = await session.execute(
        sa_delete(GraphThemePinStore).where(
            GraphThemePinStore.user_id == UUID(str(user.id)),
            GraphThemePinStore.scope_key == _graph_pin_scope_key(scope),
            GraphThemePinStore.kind == kind,
            GraphThemePinStore.label == label,
        )
    )
    await session.commit()
    return {"removed": int(result.rowcount or 0)}


@pad_router.get("/previews")
async def get_document_previews(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    ids: Optional[str] = None,
    include_empty: bool = False,
) -> PreviewsResponse:
    """Return pad previews, bounded to ``?ids=`` when given.

    The former Dashboard issued one `/api/pad/{id}` request per document on
    every open. A medium library could exhaust PostgreSQL before the graph or
    AI helpers got a connection. Keep the response intentionally small.

    Bounded form (2026-12-19): the dashboard renders 150 cards at a
    time, so it asks for exactly those ids (at most PREVIEWS_MAX_IDS)
    instead of shipping every excerpt in the library (~6 Mio for
    5,320 pads) on each open. ``empty`` then covers only the
    requested ids; ``?include_empty=1`` adds ``empty_all``, the bare
    id list of every empty pad in scope, which the empty/ready
    filter and the resume row need globally. Without ``ids`` the
    legacy whole-library response is capped at
    PREVIEWS_LEGACY_MAX_ROWS oldest readable pads (2026-12-24, it was
    O(library) for any authenticated caller) with ``truncated``
    saying whether more exist; at or below the cap it is unchanged.
    Requested ids the caller may not read are simply absent.

    One ``list_accessible_preview_rows`` projection covers all pad
    types, so the
    read boundary (owner / member / whitelist / public, see
    ``PadQueryService.readable_filter``) is exactly the one the pad
    list itself uses — a summary can never leak a pad the caller
    could not already open. Documents keep their text excerpt;
    kanban/gantt/canvas/latex/database get a structured summary of
    their real content (services.pad_preview) for the dashboard card.

    ``banners`` (card banner lot, 2026-12-29) is populated only for
    the bounded ``?ids=`` form, matching the dashboard's own contract
    (Dashboard.tsx always calls previews with ``?ids=``, never the
    legacy form) and the field's own ≤PREVIEWS_MAX_IDS bound: the
    legacy no-ids form can return up to PREVIEWS_LEGACY_MAX_ROWS
    (1000) rows, past that bound, so it ships ``banners: {}`` rather
    than silently widening it. A pad missing from ``banners`` renders
    the client's deterministic 'auto' look, so an empty map there is
    a safe fallback, never a missing card.
    """
    from application.pads import PadQueryService
    from services.pad_preview import build_pad_summary

    pad_ids = _parse_preview_ids(ids)
    scope = await _workspace_scope(session, user.id, workspace_id)
    service = PadQueryService(session)
    # Legacy form: one row past the cap proves truncation without
    # transferring the whole library; the bounded form is already
    # capped by PREVIEWS_MAX_IDS.
    rows = await service.list_accessible_preview_rows(
        user.id, workspace_id=scope, pad_ids=pad_ids,
        limit=None if pad_ids is not None else PREVIEWS_LEGACY_MAX_ROWS + 1,
    )
    truncated = pad_ids is None and len(rows) > PREVIEWS_LEGACY_MAX_ROWS
    if truncated:
        rows = rows[:PREVIEWS_LEGACY_MAX_ROWS]
    previews: Dict[str, str] = {}
    images: Dict[str, str] = {}
    empty: list[str] = []
    summaries: Dict[str, Dict[str, JsonValue]] = {}
    for row in rows:
        pad_id = str(row["id"])
        pad_type = row["pad_type"] or "canvas"
        if pad_type != "document":
            data = row["structured_data"] if isinstance(row["structured_data"], dict) else {}
            summary = build_pad_summary(pad_type, data)
            if summary is None:
                empty.append(pad_id)
            else:
                summaries[pad_id] = summary
            continue
        raw = (row["content_prefix"] or "").strip()
        if not raw:
            empty.append(pad_id)
        previews[pad_id] = raw[:1200]
        # Recall-style cover: the first real image embedded in a note becomes
        # its library artwork when no explicit ingestion thumbnail exists.
        # Keep data/blob URLs out of this batch response (size + lifetime).
        # Extraction happens in SQL over the full content (see
        # list_accessible_preview_rows); candidate order is unchanged:
        # markdown first, then HTML.
        candidates = [row["markdown_image"], row["html_image"]]
        first = next(
            (url for url in candidates if url and url.startswith(("https://", "http://", "/api/"))),
            None,
        )
        if first:
            images[pad_id] = first
        else:
            # Derived cover (2026-12-19): the first image of 4,670
            # pads in the real library is a relative
            # ../media/page<N>.jpg ref whose file was never imported,
            # so it can never be shipped as-is. When the pad's source
            # is an https PDF, the cover endpoint renders page N of
            # that PDF server-side (services.pad_cover); the client
            # only ever sees this same-origin URL, never the source.
            from services.pad_cover import derived_cover_page

            if derived_cover_page(candidates, row.get("source_url")) is not None:
                images[pad_id] = f"/api/pad/{pad_id}/cover"
    # Banners (contract #2): bounded to the ?ids= form only, exactly
    # like the dashboard's own contract (Dashboard.tsx only ever calls
    # previews with ?ids=, at most PREVIEWS_MAX_IDS). The legacy
    # no-ids form can return up to PREVIEWS_LEGACY_MAX_ROWS (1000)
    # rows -- past the contract's ≤200 bound for this field -- so it
    # ships no banner data at all rather than silently widening the
    # bound; the client already renders the deterministic 'auto' look
    # for any pad absent from `banners`, so this is a safe fallback,
    # never a missing card.
    banners: Dict[str, Dict[str, JsonValue]] = {}
    if pad_ids is not None:
        from database.models.pad_banner_model import PadBannerStore

        row_ids = [row["id"] for row in rows]
        banner_rows: Dict[UUID, PadBannerStore] = {}
        if row_ids:
            found = await session.execute(
                sa_select(PadBannerStore).where(PadBannerStore.pad_id.in_(row_ids))
            )
            for banner_row in found.scalars():
                banner_rows[banner_row.pad_id] = banner_row
        can_edit_map = await _compute_can_edit(session, user, row_ids)
        banners = {
            str(pad_id): banner_payload(
                pad_id, banner_rows.get(pad_id), can_edit_map.get(str(pad_id), False)
            )
            for pad_id in row_ids
        }
    payload: PreviewsResponse = {
        "previews": previews, "images": images, "empty": empty,
        "summaries": summaries, "truncated": truncated, "banners": banners,
    }
    if include_empty:
        empty_ids, empty_truncated = await service.list_accessible_empty_pad_ids(
            user.id, workspace_id=scope, limit=PREVIEWS_EMPTY_MAX_ROWS
        )
        payload["empty_all"] = [str(pad_id) for pad_id in empty_ids]
        payload["empty_truncated"] = empty_truncated
    return payload


@pad_router.get("/{pad_id}/cover")
async def get_pad_cover(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    if_none_match: str | None = Header(default=None),
):
    """Derived dashboard cover for a pad with a dead relative image ref.

    Serves the JPEG rendered from page N of the pad's https PDF
    source (services.pad_cover), cached in pad_covers. The readable
    boundary is exactly the pad list's (owner / member / whitelist /
    public, trash excluded): a pad the caller may not read is a plain
    404, indistinguishable from a pad with no derivable cover, so
    neither existence nor the (possibly signed) source URL leaks
    across owners or workspaces.
    """
    from fastapi.responses import Response

    from application.pads import PadQueryService
    from services.pad_cover import CoverBusy, get_or_create_cover

    content = sa_func.coalesce(PadStore.data.op("->>")("content"), "")
    computed = PadStore.preview_computed.is_(True)
    from sqlalchemy import case as sa_case

    stmt = (
        sa_select(
            PadStore.source_url,
            sa_case(
                (computed, PadStore.preview_image_md),
                else_=sa_func.substring(
                    content, r"!\[[^\]]*\]\(\s*<?([^)>\s]+)"
                ),
            ).label("markdown_image"),
            sa_case(
                (computed, PadStore.preview_image_html),
                else_=sa_func.substring(
                    content, r"(?i)<img\y[^>]*\ysrc=[\"']([^\"']+)"
                ),
            ).label("html_image"),
        )
        .where(PadStore.id == pad_id)
        .where(PadQueryService(session).readable_filter(user.id))
        .where(PadStore.pad_type == "document")
    )
    row = (await session.execute(stmt)).mappings().first()
    if row is None:
        raise HTTPException(404, "Cover not available")
    try:
        jpeg = await get_or_create_cover(
            session,
            pad_id,
            row["source_url"],
            [row["markdown_image"], row["html_image"]],
        )
    except CoverBusy:
        # Lot D: busy is transient — 503 + Retry-After, never the
        # cacheable 404 below (a browser would cache it for an hour).
        raise HTTPException(
            503,
            "Cover busy",
            headers={"Retry-After": "5", "Cache-Control": "no-store"},
        ) from None
    if jpeg is None:
        raise HTTPException(
            404,
            "Cover not available",
            headers={"Cache-Control": "private, max-age=3600"},
        )
    # ETag so a revalidation after max-age is a 304, not a re-download
    # of every cover on the dashboard (perf lot 2026-12-19).
    import hashlib

    etag = '"' + hashlib.sha256(jpeg).hexdigest()[:32] + '"'
    cache_headers = {
        "Cache-Control": "private, max-age=86400",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
    }
    if if_none_match == etag:
        return Response(status_code=304, headers=cache_headers)
    return Response(content=jpeg, media_type="image/jpeg", headers=cache_headers)


class BannerPatchPayload(BaseModel):
    """PATCH /{pad_id}/banner body (contract #3).

    ``mode='auto'`` resets to the generated-on-the-client default
    (motif/palette/shuffle are ignored); ``mode='generated'`` picks an
    explicit motif/palette, keeping whichever is omitted at its
    stored value (or null if there was none). ``shuffle`` draws a new
    ``seed_salt`` even when motif/palette are both omitted.
    """
    mode: str
    motif: Optional[str] = None
    palette: Optional[str] = None
    shuffle: bool = False

    @field_validator("mode")
    @classmethod
    def _validate_mode(cls, value: str) -> str:
        if value not in ("auto", "generated"):
            raise ValueError("mode must be 'auto' or 'generated'")
        return value

    @field_validator("motif")
    @classmethod
    def _validate_motif(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in MOTIFS:
            raise ValueError(f"motif must be one of {sorted(MOTIFS)}")
        return value

    @field_validator("palette")
    @classmethod
    def _validate_palette(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in PALETTES:
            raise ValueError(f"palette must be one of {sorted(PALETTES)}")
        return value


@pad_router.patch("/{pad_id}/banner")
async def set_pad_banner(
    body: BannerPatchPayload,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Set the card banner to auto (reset) or an explicit generated look.

    require_pad_write: editor and above may write; viewer is 403.
    Never touches ``pads`` (the banner lives in its own additive
    table), so ``pads.updated_at`` -- the optimistic-concurrency token
    a structured editor may be holding -- is never disturbed by this
    endpoint, with no pin needed (contrast /card-meta and /thumbnail,
    which update columns on ``pads`` itself and must pin it).
    """
    from database.models.pad_banner_model import PadBannerStore

    pad, user = pad_access
    row = await session.get(PadBannerStore, pad.id)

    if body.mode == "auto":
        # Reset = delete the row, exactly like DELETE below: absence
        # of a row is the 'auto' kind everywhere this table is read.
        if row is not None:
            await session.delete(row)
            await session.commit()
        return {"ok": True, **banner_payload(pad.id, None, True)}

    import random

    if row is None:
        row = PadBannerStore(pad_id=pad.id, mode="generated", seed_salt=0)
        session.add(row)
    else:
        # Switching from custom clears the image: a generated banner
        # never carries image bytes (documented in contract #3).
        row.image = None
        row.image_mime = None
        row.image_hash = None
    row.mode = "generated"
    if body.motif is not None:
        row.motif = body.motif
    if body.palette is not None:
        row.palette = body.palette
    if body.shuffle:
        row.seed_salt = random.randint(1, 2_147_483_647)
    row.updated_by = user.id
    await session.commit()
    return {"ok": True, **banner_payload(pad.id, row, True)}


@pad_router.put("/{pad_id}/banner/image")
async def set_pad_banner_image(
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
    file: UploadFile = File(...),
) -> dict:
    """Upload a custom card banner image (contract #3/#7).

    The request body is already bounded to the default 4 MiB tier by
    RequestBodyCapMiddleware (this path is not one of the upload
    exceptions in services/upload_cap.py, so it falls under
    ALCOVE_MAX_REQUEST_BYTES). Validation/re-encoding happens in
    services.pad_banner.process_banner_upload: the bytes stored are
    always our own re-encode, never the upload, so a spoofed format
    or a polyglot cannot survive. Same no-pin rationale as the PATCH
    endpoint above -- ``pads`` is never touched.
    """
    from database.models.pad_banner_model import PadBannerStore
    from services.pad_banner import BannerImageError, process_banner_upload

    pad, user = pad_access
    data = await file.read()
    try:
        encoded, mime, digest = await run_in_threadpool(
            process_banner_upload, data
        )
    except BannerImageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None

    row = await session.get(PadBannerStore, pad.id)
    if row is None:
        row = PadBannerStore(pad_id=pad.id, mode="custom", seed_salt=0)
        session.add(row)
    row.mode = "custom"
    row.image = encoded
    row.image_mime = mime
    row.image_hash = digest
    row.motif = None
    row.palette = None
    row.updated_by = user.id
    await session.commit()
    return {"ok": True, **banner_payload(pad.id, row, True)}


@pad_router.delete("/{pad_id}/banner")
async def delete_pad_banner(
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Reset the card banner to auto (contract #3): same as PATCH mode=auto."""
    from database.models.pad_banner_model import PadBannerStore

    pad, _user = pad_access
    row = await session.get(PadBannerStore, pad.id)
    if row is not None:
        await session.delete(row)
        await session.commit()
    return {"ok": True, **banner_payload(pad.id, None, True)}


@pad_router.get("/{pad_id}/banner/image")
async def get_pad_banner_image(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    v: Optional[str] = None,
    if_none_match: str | None = Header(default=None),
):
    """Serve a custom card banner image (contract #4).

    Same readable boundary as /cover: a pad the caller cannot read,
    an unknown pad, and a pad with no custom banner are the exact
    same plain 404, so neither existence nor ownership leaks. ``v``
    is a pure cache-busting token (the hash in the URL) and is never
    inspected server-side; ETag/If-None-Match is the real
    revalidation path.
    """
    import hashlib

    from fastapi.responses import Response

    from application.pads import PadQueryService
    from database.models.pad_banner_model import PadBannerStore

    stmt = (
        sa_select(
            PadBannerStore.image, PadBannerStore.image_mime,
            PadBannerStore.image_hash,
        )
        .select_from(PadStore)
        .join(PadBannerStore, PadBannerStore.pad_id == PadStore.id)
        .where(PadStore.id == pad_id)
        .where(PadQueryService(session).readable_filter(user.id))
    )
    row = (await session.execute(stmt)).first()
    if row is None or row.image is None:
        raise HTTPException(404, "Banner not available")
    digest = row.image_hash or hashlib.sha256(row.image).hexdigest()
    etag = '"' + digest[:32] + '"'
    headers = {
        "Cache-Control": "private, max-age=86400",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    }
    if if_none_match == etag:
        return Response(status_code=304, headers=headers)
    return Response(
        content=row.image, media_type=row.image_mime or "image/jpeg",
        headers=headers,
    )


@pad_router.get("/search")
async def search_pads(
    q: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    verification: Optional[str] = None,
):
    """Full-text search across all pad types and their user-authored text.

    Scans *all* of the user's pads in a single query (previously only the
    currently-open tabs), using the same text extraction rules as RAG.
    """
    from application.pads import PadQueryService
    if verification is not None and verification not in (
        "verified", "expired", "needs_review"
    ):
        raise HTTPException(400, "Invalid verification filter")
    scope = await _workspace_scope(session, user.id, workspace_id)
    return await PadQueryService(session).search(
        user.id, q, workspace_id=scope, verification=verification
    )


@pad_router.get("/search/attachments")
async def search_pad_attachments(
    q: str,
    limit: int = 20,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Search inside embedded PDF/DOCX/EPUB attachments (#466).

    Same read boundary as pad search (the parent pad decides who
    sees a chunk, trash excluded); each hit carries its citation
    anchor -- PDF page or DOCX section -- and the parent pad as
    source. Bounded: at most 50 hits, short excerpts only.
    """
    from services.attachment_search import search_attachments

    scope = await _workspace_scope(session, user.id, workspace_id)
    return await search_attachments(
        session, user.id, q, limit=limit, workspace_id=scope
    )


@pad_router.post("/search/answer")
async def filtered_chat_answer(
    body: FilteredQuestion,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    from services.sourced_answer import sourced_answer

    scope = await _workspace_scope(session, user.id, None)
    return await sourced_answer(session, user.id, body.question, scope, filters=body.filters)


@pad_router.post("/search/web-answer")
async def filtered_web_answer(
    body: WebSourcedQuestion,
    user: UserSession = Depends(require_auth),
):
    """Web-sourced chat answer (#508): explicit user-supplied URLs only
    (capped, see WebSourcedQuestion), fetched server-side through the
    SSRF-hardened fetcher (services/web_source_fetch.py) -- no general
    web search, no external API, no key, no account. Extractive and
    cited like /search/answer: "insufficient" when no fetched passage
    covers at least half the question's terms, never a guess. Owns no
    pad data, so it carries no per-user read boundary to enforce.
    """
    from services.ai_admission import charge_user
    from services.web_sourced_answer import web_sourced_answer

    await charge_user(user.id)
    return await web_sourced_answer(body.urls, body.question)


@pad_router.get("/search/answer")
async def search_sourced_answer(
    q: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Sourced Cmd+K answer (#467): extractive, citations only.

    Passages come solely from pads the caller can read (lexical RAG
    half) and their embedded PDF/DOCX/EPUB attachments (#466); each
    citation links back to its pad (page/section for attachments).
    No LLM, no write: when no passage covers at least half the
    query terms the status is "insufficient", never a guess.
    """
    from services.sourced_answer import sourced_answer

    scope = await _workspace_scope(session, user.id, workspace_id)
    return await sourced_answer(session, user.id, q, workspace_id=scope)


@pad_router.get("/trash")
async def list_trashed_pads(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
    limit: list_page.Limit = None,
    cursor: Optional[str] = None,
) -> TrashResponse:
    """List only the authenticated owner's trashed pads, without their contents."""
    scope = await _workspace_scope(session, user.id, workspace_id)
    # Metadata-only projection: the trash list never reads pad
    # content, so it must not detoast `data` (the 575 MB column on
    # the real library) for every trashed pad. Same rule as
    # PadQueryService.list_accessible_stores(include_data=False).
    stmt = sa_select(
        PadStore.id,
        PadStore.display_name,
        PadStore.pad_type,
        PadStore.deleted_at,
    ).where(PadStore.owner_id == user.id, PadStore.deleted_at.is_not(None))
    if scope is not None:
        stmt = stmt.where(PadStore.workspace_id == scope)
    tag = f"trash/{user.id}/{scope}"
    _, after = list_page.decode(cursor, tag, limit)
    total = None
    if limit:
        total = (await session.execute(stmt.with_only_columns(sa_func.count()))).scalar_one()
    if after:
        stmt = stmt.where(tuple_(PadStore.deleted_at, PadStore.id) < tuple_(*after))
    # id breaks ties deterministically for simultaneous deletions, including legacy reads.
    stmt = stmt.order_by(PadStore.deleted_at.desc(), PadStore.id.desc())
    if limit:
        stmt = stmt.limit(limit + 1)
    rows = (await session.execute(stmt)).all()
    token = None
    if limit and len(rows) > limit:
        rows = rows[:limit]
        token = list_page.encode(tag, limit, (rows[-1].deleted_at, rows[-1].id))
    pads = [
        {"id": str(row.id), "display_name": row.display_name, "pad_type": row.pad_type,
         "deleted_at": row.deleted_at.isoformat()}
        for row in rows
    ]
    return list_page.page("pads", pads, total if limit else len(rows), token)


# Lot D: one whole-library export at a time per process. A second
# caller gets 429 immediately instead of queueing (or, before this
# lot, building a second multi-GB archive in RAM next to the first).
from services.heavy_ops import SingleSlotGate as _SingleSlotGate

_export_gate = _SingleSlotGate("export")
EXPORT_BATCH_SIZE = 100


def _export_tempfile():
    """Temp archive file on the data volume, never in RAM.

    ``ALCOVE_EXPORT_TMP_DIR`` wins; otherwise a ``.alcove-export-tmp``
    folder under ``SYNC_DIR`` (``/data/pads`` in the shipped composes,
    i.e. the persistent data volume — the container layer and tmpfs
    are both too small for a whole-library ZIP). Without either, the
    system temp dir. The file is created 0600 by mkstemp: it holds
    the owner's whole library until the download ends.
    """
    import os
    import tempfile

    tmp_dir = os.getenv("ALCOVE_EXPORT_TMP_DIR", "").strip()
    if not tmp_dir:
        try:
            from config import SYNC_DIR
        except Exception:
            SYNC_DIR = ""
        if SYNC_DIR:
            tmp_dir = os.path.join(SYNC_DIR, ".alcove-export-tmp")
    if tmp_dir:
        os.makedirs(tmp_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(
        prefix="alcove-export-", suffix=".zip.tmp", dir=tmp_dir or None
    )
    return os.fdopen(fd, "wb"), path


def _pad_snapshot(pad):
    """Plain copy of the export fields; the ORM row can then be freed."""
    from types import SimpleNamespace

    return SimpleNamespace(
        id=pad.id,
        display_name=pad.display_name,
        pad_type=pad.pad_type,
        folder=pad.folder,
        tags=list(pad.tags or []),
        theme=pad.theme,
        is_scratch=pad.is_scratch,
        sharing_policy=pad.sharing_policy,
        thumbnail_url=pad.thumbnail_url,
        source_url=pad.source_url,
        source_type=pad.source_type,
        source_author=pad.source_author,
        source_transform=pad.source_transform,
        ingested_at=pad.ingested_at,
        created_at=pad.created_at,
        updated_at=pad.updated_at,
        deleted_at=pad.deleted_at,
        data=pad.data,
    )


def _user_snapshot(user):
    from types import SimpleNamespace

    return SimpleNamespace(
        id=user.id,
        username=user.username,
        email=user.email,
        name=user.name,
        folders=user.folders,
        open_pads=list(user.open_pads or []),
        last_selected_pad=user.last_selected_pad,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@pad_router.get("/export/zip")
async def export_all_zip(
    include_trash: bool = True,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Export everything the authenticated owner owns as one ZIP archive.

    Owner-scoped only: pads (trash included unless ``include_trash=false``)
    as Markdown/LaTeX/Excalidraw/JSON plus a lossless JSON envelope each,
    embedded attachments extracted to files, a versioned manifest and the
    owner's profile/settings. No tokens, keys or other secrets are included.
    Format documented in docs/EXPORT.md. With ``?workspace_id=`` (#62
    lot 2, membership checked, non-member 404) only the owner's pads
    assigned to that workspace are exported, and only flashcards whose
    source pad is in the export.

    Lot D streaming: pads and flashcards are read in batches of
    ``EXPORT_BATCH_SIZE``, written batch by batch to a temp file on
    the data volume, and the finished archive is streamed from disk —
    neither the library nor the ZIP is ever held in RAM, and the DB
    connection is returned to the pool between batches (rollback)
    instead of being pinned for the whole build + download. Archive
    entries, order and contents are identical to the previous
    in-memory builder. One export at a time per process: a concurrent
    caller gets 429 + Retry-After. The slot and the temp file are
    released when the download finishes or the client disconnects.
    """
    import os

    from fastapi.responses import StreamingResponse
    from database.models.user_model import UserStore
    from sqlalchemy import select as _sel
    from application.pad_exports import ExportArchiveWriter

    if not _export_gate.try_acquire():
        raise HTTPException(
            429,
            "Un export est déjà en cours, réessayez dans quelques instants",
            headers={"Retry-After": "60"},
        )

    tmp_path = None
    tmp_file = None
    writer = None
    handed_off = False
    try:
        # UserStore (not the domain User) carries folders/open_pads settings.
        real_user = await UserStore.get_by_id(session, user.id)
        if not real_user:
            raise HTTPException(status_code=401)
        user_snapshot = _user_snapshot(real_user)
        owner_id = real_user.id

        scope = await _workspace_scope(session, user.id, workspace_id)

        # Snapshot the id list first (metadata only): batches then read
        # a stable set in the historical (created_at, id) order without
        # offset drift if pads are created/deleted mid-export.
        id_stmt = _sel(PadStore.id).where(PadStore.owner_id == owner_id)
        if scope is not None:
            id_stmt = id_stmt.where(PadStore.workspace_id == scope)
        if not include_trash:
            id_stmt = id_stmt.where(PadStore.deleted_at.is_(None))
        id_stmt = id_stmt.order_by(PadStore.created_at, PadStore.id)
        pad_ids = list((await session.execute(id_stmt)).scalars().all())

        from database.models.flashcard_model import FlashcardStore

        card_id_stmt = _sel(FlashcardStore.id).where(
            FlashcardStore.owner_id == owner_id
        )
        if scope is not None:
            # Scoped export: only cards sourced from an exported pad.
            card_id_stmt = card_id_stmt.join(
                PadStore, FlashcardStore.pad_id == PadStore.id
            ).where(PadStore.workspace_id == scope)
            if not include_trash:
                card_id_stmt = card_id_stmt.where(
                    PadStore.deleted_at.is_(None)
                )
        card_id_stmt = card_id_stmt.order_by(
            FlashcardStore.due_day,
            FlashcardStore.created_at,
            FlashcardStore.id,
        )
        card_ids = list(
            (await session.execute(card_id_stmt)).scalars().all()
        )
        # Return the connection to the pool before the long build.
        await session.rollback()

        tmp_file, tmp_path = await run_in_threadpool(_export_tempfile)
        writer = ExportArchiveWriter(tmp_file, user=user_snapshot)

        for start in range(0, len(pad_ids), EXPORT_BATCH_SIZE):
            batch_ids = pad_ids[start:start + EXPORT_BATCH_SIZE]
            rows = (
                await session.execute(
                    _sel(PadStore).where(PadStore.id.in_(batch_ids))
                )
            ).scalars().all()
            by_id = {row.id: row for row in rows}
            snapshots = [
                _pad_snapshot(by_id[pad_id])
                for pad_id in batch_ids
                if pad_id in by_id
            ]
            # Free the ORM rows and the connection before zipping.
            session.expunge_all()
            await session.rollback()
            await run_in_threadpool(writer.add_pads, snapshots)
            del snapshots, rows, by_id

        await run_in_threadpool(writer.begin_flashcards)
        for start in range(0, len(card_ids), EXPORT_BATCH_SIZE):
            batch_ids = card_ids[start:start + EXPORT_BATCH_SIZE]
            rows = (
                await session.execute(
                    _sel(FlashcardStore).where(
                        FlashcardStore.id.in_(batch_ids)
                    )
                )
            ).scalars().all()
            by_id = {row.id: row for row in rows}
            card_rows = [
                by_id[card_id].to_dict()
                for card_id in batch_ids
                if card_id in by_id
            ]
            session.expunge_all()
            await session.rollback()
            await run_in_threadpool(writer.add_flashcard_rows, card_rows)
            del card_rows, rows, by_id

        await run_in_threadpool(writer.finish)
        writer = None
        tmp_file.close()
        size = os.path.getsize(tmp_path)
        filename = f"alcove-export-{datetime.now(timezone.utc):%Y-%m-%d}.zip"

        def _stream_archive():
            # Runs in the threadpool; finally also fires on client
            # disconnect (generator close), so the temp file and the
            # single-export slot never leak.
            try:
                with open(tmp_path, "rb") as archive:
                    while chunk := archive.read(1024 * 1024):
                        yield chunk
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                _export_gate.release()

        handed_off = True
        return StreamingResponse(
            _stream_archive(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "Content-Length": str(size),
            },
        )
    finally:
        if not handed_off:
            if writer is not None:
                try:
                    await run_in_threadpool(writer.abort)
                except Exception:
                    logger.warning("Export writer abort failed", exc_info=True)
            if tmp_file is not None:
                try:
                    tmp_file.close()
                except Exception:
                    log_best_effort_failure(logger, "export_temp_close")
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            _export_gate.release()


@pad_router.get("/by-source")
async def pad_by_source(
    url: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Ingest dedupe check (#121): does the owner already have a pad from
    this source? Canonical comparison (tracking params, youtu.be vs
    watch?v=, trailing slash) so re-ingesting the same video/article
    warns instead of silently duplicating."""
    from services.provenance import canonical_url

    target = canonical_url(url)
    # Metadata projection only (2026-12-19 robustness lot): this
    # used to load the full `data` of every sourced pad (4,906 on
    # the real library) to compare URLs. Stream the five columns
    # the answer needs and stop at the first canonical match, in
    # the same unspecified row order as before.
    stmt = sa_select(
        PadStore.id,
        PadStore.display_name,
        PadStore.source_url,
        PadStore.source_type,
        PadStore.ingested_at,
    ).where(
        PadStore.owner_id == user.id,
        PadStore.source_url.is_not(None),
        PadStore.deleted_at.is_(None),
    )
    result = await session.stream(stmt.execution_options(yield_per=500))
    try:
        async for row in result:
            if row.source_url and canonical_url(row.source_url) == target:
                return {
                    "exists": True,
                    "pad_id": str(row.id),
                    "display_name": row.display_name,
                    "source_type": row.source_type,
                    "ingested_at": (
                        row.ingested_at.isoformat()
                        if row.ingested_at else None
                    ),
                }
    finally:
        await result.close()
    return {"exists": False}


async def _owner_pads_and_centroids(
    session: AsyncSession, owner_id: UUID, workspace_id: Optional[UUID] = None
):
    """Owner pads + centroid embedding per pad (#122), capped scan.

    Lot C: metadata projection only (``data`` never selected) and
    SQL centroids with a streamed embedding_vec fallback -- see
    services.pad_centroids. Same boundary/cap/order as before.
    """
    from services.pad_centroids import centroids_for_pads, load_owner_pads

    pads, _fingerprint = await load_owner_pads(session, owner_id, workspace_id)
    centroids = await centroids_for_pads(
        session, [UUID(pad.id) for pad in pads]
    )
    return pads, centroids


async def _suggestion_scan(session, user_id, scope, kind, compute):
    """Duplicates/clusters scan: semaphore + short-TTL cache (lot C).

    The cache key fingerprints the scanned pads (count, newest
    updated_at) and their embeddings (chunk count, newest chunk
    updated_at), so any pad edit or reindex misses the cache; the
    30 s TTL only absorbs repeat panel opens on unchanged data.
    The semaphore bounds concurrent heavy scans process-wide.
    """
    from database.models.embedding_model import PadEmbedding
    from services.pad_centroids import centroids_for_pads, load_owner_pads
    from services.similarity import (
        heavy_similarity_slot,
        suggestion_cache_get,
        suggestion_cache_put,
    )

    pads, pads_fingerprint = await load_owner_pads(session, user_id, scope)
    pad_ids = [UUID(pad.id) for pad in pads]
    emb_fingerprint = await PadEmbedding.embedding_fingerprint(
        session, pad_ids
    )
    cache_key = (
        kind, str(user_id), str(scope) if scope else None,
        pads_fingerprint, emb_fingerprint,
    )
    cached = suggestion_cache_get(cache_key)
    if cached is not None:
        return cached, len(pads)
    async with heavy_similarity_slot():
        # Another request may have filled the cache while we queued.
        cached = suggestion_cache_get(cache_key)
        if cached is not None:
            return cached, len(pads)
        centroids = await centroids_for_pads(session, pad_ids)
        result = await run_in_threadpool(compute, pads, centroids)
    suggestion_cache_put(cache_key, result)
    return result, len(pads)


@pad_router.get("/duplicates")
async def pad_duplicates(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Probable duplicates (#122): same source, same title, or centroid
    cosine above a conservative threshold. Suggestions only."""
    from services.similarity import find_duplicates

    scope = await _workspace_scope(session, user.id, workspace_id)
    duplicates, scanned = await _suggestion_scan(
        session, user.id, scope, "duplicates", find_duplicates
    )
    return {"duplicates": duplicates, "scanned": scanned}


@pad_router.get("/cluster-suggestions")
async def pad_cluster_suggestions(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    workspace_id: Optional[UUID] = None,
):
    """Ungrouped mutually-similar pads grouped into folder suggestions
    (#122). Nothing moves without explicit user confirmation."""
    from services.similarity import suggest_clusters

    scope = await _workspace_scope(session, user.id, workspace_id)
    clusters, scanned = await _suggestion_scan(
        session, user.id, scope, "clusters", suggest_clusters
    )
    return {"clusters": clusters, "scanned": scanned}


class ListenRequest(BaseModel):
    # Up to 50 entries plus the open document for the add controls.
    ids: list[UUID] = Field(min_length=1, max_length=51)
    source: Literal["document", "summary"] | None = None

    @model_validator(mode="after")
    def single_source(self):
        if self.source and len(self.ids) != 1:
            raise ValueError("Only one playback source per request")
        return self


@pad_router.post("/listen")
async def listen_sources(
    body: ListenRequest,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Resolve owned documents without changing last selection or generating audio.

    Missing, trashed and foreign IDs are uniformly omitted. Only the current
    item can return text. Titles and summary availability are for display only.
    """
    from database.models.pad_cited_summary_model import PadCitedSummaryStore as Summary

    latest = (
        sa_select(Summary.short)
        .where(Summary.pad_id == PadStore.id)
        .order_by(Summary.version.desc()).limit(1).scalar_subquery()
    )
    columns = [PadStore.id, PadStore.display_name]
    if body.source == "document":
        columns.append(sa_func.substr(PadStore.data["content"].as_string(), 1, 50_001))
    elif body.source == "summary":
        columns.append(latest)
    else:
        columns.append(sa_func.jsonb_array_length(latest))
    rows = await session.execute(sa_select(*columns).where(
        PadStore.id.in_(body.ids), PadStore.owner_id == user.id,
        PadStore.deleted_at.is_(None), PadStore.pad_type == "document",
    ).limit(51))
    items = {}
    for pad_id, title, value in rows:
        if not body.source:
            items[str(pad_id)] = {"title": title[:160], "summary": bool(value)}
            continue
        if body.source == "summary":
            value = ". ".join(b["text"] for b in (value or [])[:20])
        if value:
            items[str(pad_id)] = {"text": value[:50_000], "truncated": len(value) > 50_000}
    return items
class ReaderPosition(BaseModel):
    block: int = Field(default=0, ge=0, le=1_000_000)
    fraction: float = Field(default=0, ge=0, le=1)
    book: str = Field(default="", pattern=r"^([a-f0-9]{64})?$")
    size: int | None = Field(default=None, ge=14, le=28)


async def _reader_access(pad_id: UUID, response: Response, user: UserSession = Depends(require_auth),
                         session: AsyncSession = Depends(get_session)):
    from application.authorization import authorize, PadAction

    pad = (await session.execute(sa_select(
        PadStore.id, PadStore.owner_id, PadStore.folder, PadStore.sharing_policy,
        PadStore.whitelist, PadStore.workspace_id,
    ).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None)))).first()
    if pad is None or not await authorize(session, user, pad, PadAction.READ):
        raise HTTPException(404, "Not found")
    response.headers["Cache-Control"] = "private, no-store"
    return user.id


@pad_router.get("/{pad_id}/reader", response_model=ReaderPosition)
async def reader_position(pad_id: UUID, user_id: UUID = Depends(_reader_access)):
    """Read only the caller's bookmark and account-wide font size."""
    from cache import RedisClient

    redis = await RedisClient.get_instance()
    position, size = await redis.mget(f"reader:{user_id}:{pad_id}", f"reader:{user_id}:size")
    return ReaderPosition(**json.loads(position or "{}"), size=int(size or 16))


@pad_router.put("/{pad_id}/reader")
async def save_reader_position(pad_id: UUID, body: ReaderPosition, user_id: UUID = Depends(_reader_access)):
    """Zero block and fraction reset progress. Only explicit size changes update the preference."""
    from cache import RedisClient

    redis = await RedisClient.get_instance()
    values = {f"reader:{user_id}:{pad_id}": body.model_dump_json(exclude={"size"})}
    if body.size is not None:
        values[f"reader:{user_id}:size"] = body.size
    await redis.mset(values)
    return {"ok": True}


@pad_router.get("/{pad_id}/reader/epub")
async def reader_epub(pad_id: UUID, book: str = Query("", max_length=64), user_id: UUID = Depends(_reader_access),
                      session: AsyncSession = Depends(get_session)):
    """List current EPUB attachments or read one by digest, in spine order."""
    import asyncio
    from services.attachment_search import discover_attachments, extract_sections, EPUB_MIME

    pad = (await session.execute(sa_select(PadStore.pad_type, PadStore.data).where(
        PadStore.id == pad_id, PadStore.deleted_at.is_(None)))).first()
    if pad is None:
        raise HTTPException(404, "Not found")
    data = json.loads(pad.data) if isinstance(pad.data, str) else pad.data
    sources = await asyncio.to_thread(discover_attachments, pad.pad_type, data)
    books = [s for s in sources if s.mime == EPUB_MIME]
    if not book:
        return [{"key": s.sha256, "name": s.name} for s in books]
    for source in books:
        if source.sha256 == book:
            return await asyncio.to_thread(extract_sections, source)
    raise HTTPException(404, "Not found")


@pad_router.get("/{pad_id}")
async def get_pad(
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session)
) -> PadContent:
    """Get a specific pad for the authenticated user"""
    try:
        pad, user = pad_access

        # Update the user's last selected pad (never a sync-block
        # source: it is not a library pad and must not reopen as one).
        if getattr(pad, "pad_type", None) != "sync_block":
            user_obj = await User.get_by_id(session, user.id)
            if user_obj:
                await user_obj.set_last_selected_pad(session, pad.id)

        return pad_content(pad, user.id)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to get pad: {str(e)}"
        )

@pad_router.put("/{pad_id}/rename")
async def rename_pad(
    rename_data: RenameRequest,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Rename a pad (editor and above, #63)"""
    try:
        pad, _ = pad_access
        await pad.rename(session, rename_data.display_name)
        schedule_pad_event(pad.owner_id, "pad.updated", pad)
        return pad.to_dict()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to rename pad: {str(e)}"
        )


@pad_router.post("/{pad_id}/restore")
async def restore_pad(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> PadSummaryDict:
    """Restore a trashed pad for its owner; no content or history is rewritten."""
    store = (await session.execute(
        sa_select(PadStore).where(
            PadStore.id == pad_id,
            PadStore.owner_id == user.id,
            PadStore.deleted_at.is_not(None),
        )
    )).scalar_one_or_none()
    if not store or not await store.restore_from_trash(session):
        raise HTTPException(status_code=404, detail="Pad not found in trash")

    try:
        from cache import RedisClient
        redis = await RedisClient.get_instance()
        await redis.delete(f"pad:{pad_id}")
    except Exception:
        # A stale cache entry is rejected on the next active read by timestamp
        # and the database row remains authoritative.
        log_best_effort_failure(logger, "restore_cache_invalidate", pad_id=pad_id)

    schedule_pad_event(store.owner_id, "pad.updated", store)
    _schedule_indexing(pad_id)
    return pad_summary(store)

@pad_router.delete("/{pad_id}/permanent")
async def purge_trashed_pad_endpoint(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Permanently delete a trashed pad (owner only, #63 delete role).

    Only a pad already in the caller's trash can be purged: an active
    pad, another user's pad (whatever grant the caller holds on it) and
    a missing pad all answer 404. Versions, embeddings, comments,
    grants, share links and pad conversations go with it in one
    transaction; flashcards/notifications survive detached.
    """
    from application.principal import principal_from_session
    from application.trash_folders import purge_trashed_pad

    result = await purge_trashed_pad(session, principal_from_session(user), pad_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Pad not found in trash")
    try:
        from cache import RedisClient
        redis = await RedisClient.get_instance()
        await redis.delete(f"pad:{pad_id}")
    except Exception:
        log_best_effort_failure(logger, "purge_cache_invalidate", pad_id=pad_id)
    return {"success": True, **result}


@pad_router.delete("/{pad_id}")
async def delete_pad(
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_delete),
    session: AsyncSession = Depends(get_session)
) -> DeletePadResponse:
    """Delete a pad (owner only, #63)"""
    try:
        pad, _ = pad_access
        success = await pad.delete(session)
        if not success:
            raise HTTPException(
                status_code=500,
                detail="Failed to delete pad"
            )
        
        schedule_pad_event(pad.owner_id, "pad.deleted", pad)
        return {"success": True, "message": "Pad moved to trash"}
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete pad: {str(e)}"
        )

@pad_router.put("/{pad_id}/sharing")
async def update_sharing_policy(
    policy_update: SharingPolicyUpdate,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Update the sharing policy of a pad (owner or admin, #63)"""
    try:
        pad, user = pad_access
        await pad.set_sharing_policy(session, policy_update.policy, actor_id=user.id)
        schedule_pad_event(pad.owner_id, "pad.shared", pad)
        return pad.to_dict()
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update sharing policy: {str(e)}"
        )

@pad_router.post("/{pad_id}/whitelist")
async def add_to_whitelist(
    whitelist_update: WhitelistUpdate,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Add a user to the pad's whitelist as editor (owner or admin, #63)"""
    try:
        pad, user = pad_access
        await pad.add_to_whitelist(session, whitelist_update.user_id, actor_id=user.id)
        schedule_pad_event(pad.owner_id, "pad.shared", pad)
        return pad.to_dict()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to add user to whitelist: {str(e)}"
        )

@pad_router.delete("/{pad_id}/whitelist/{user_id}")
async def remove_from_whitelist(
    user_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Remove a user from the pad's whitelist (owner or admin, #63)"""
    try:
        pad, user = pad_access
        await pad.remove_from_whitelist(session, user_id, actor_id=user.id)
        schedule_pad_event(pad.owner_id, "pad.shared", pad)
        return pad.to_dict()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to remove user from whitelist: {str(e)}"
        )

@pad_router.get("/{pad_id}/backlinks")
async def get_backlinks(
    pad_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
    limit: list_page.Limit = None,
    cursor: Optional[str] = None,
) -> BacklinksResponse:
    """Return all pads that link to this pad via [[wikilinks]]."""
    from application.pads import PadQueryService

    # Target read alone through the readable boundary, then only
    # candidate documents cross the wire (see
    # PadQueryService.list_backlink_candidate_rows): this endpoint
    # runs on every document open and used to ship one graph row per
    # readable pad, tags and content_terms included, for a Python
    # scan of every wikilink group in the library.
    service = PadQueryService(session)
    display_name = await service.get_readable_display_name(user.id, pad_id)
    if display_name is None:
        raise HTTPException(status_code=404, detail="Pad not found")
    target_name = display_name.lower()

    pattern = re.compile(r"\[\[" + re.escape(target_name) + r"\]\]", re.IGNORECASE)
    backlinks: List[Backlink] = []

    tag = f"backlinks/{user.id}/{pad_id}"
    previous, after = list_page.decode(cursor, tag, limit)
    # Brackets can match literal content absent from the stored groups.
    literal = "[" in target_name or "]" in target_name
    batch_size = 20 if literal else (256 if limit else None)
    if literal:
        from application.pads import search_text_expression
        from services.pad_search import like_pattern, unsafe_prefilter_fragments

        stmt = sa_select(
            PadStore.id, PadStore.created_at, PadStore.display_name, PadStore.pad_type, PadStore.data
        ).where(service.readable_filter(user.id), PadStore.id != pad_id,
                PadStore.pad_type == "document").order_by(PadStore.created_at, PadStore.id)
        fragments = unsafe_prefilter_fragments(f"[[{target_name}]]")
        if fragments:
            column = PadStore.search_text if await service._search_text_materialized() else search_text_expression()
            for fragment in fragments:
                stmt = stmt.where(column.like(like_pattern(fragment), escape="\\"))

    def matches(row):
        if literal:
            data = row["data"]
            content = data.get("content") if isinstance(data, dict) else None
            return isinstance(content, str) and pattern.search(content)
        # Reconstruct groups to preserve every re.IGNORECASE folding.
        return any(pattern.search(f"[[{group}]]") for group in row["wikilinks"])

    last_match = None
    while True:
        if literal:
            query = stmt.limit(batch_size)
            if after:
                query = query.where(tuple_(PadStore.created_at, PadStore.id) > tuple_(*after))
            rows = (await session.execute(query)).mappings().all()
        else:
            rows = await service.list_backlink_candidate_rows(
                user.id, pad_id, target_name, after=after, batch_size=batch_size
            )
        for row in rows:
            if not (await run_in_threadpool(matches, row) if literal else matches(row)):
                continue
            if limit and len(backlinks) == limit:
                token = list_page.encode(tag, previous + limit, last_match)
                return list_page.page("backlinks", backlinks, None, token)
            last_match = (row["created_at"], row["id"])
            backlinks.append({"id": str(row["id"]), "display_name": row["display_name"],
                              "pad_type": row["pad_type"] or "canvas"})
        if not batch_size or len(rows) < batch_size:
            return list_page.page("backlinks", backlinks, previous + len(backlinks))
        after = (rows[-1]["created_at"], rows[-1]["id"])


@pad_router.get("/{pad_id}/versions")
async def list_versions(
    pad_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session)
) -> VersionsResponse:
    """List version history for a pad."""
    versions = await PadVersion.list_for_pad(session, pad_id)
    return {"versions": versions}


@pad_router.get("/{pad_id}/versions/{version_id}")
async def get_version(
    pad_id: UUID,
    version_id: UUID,
    # Owner/admin only: an old version may hold pre-de-identification
    # content that current viewers/editors must no longer see.
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> PadVersionFullDict:
    """Get full data for a specific version."""
    from sqlalchemy import select as _sa_select
    stmt = _sa_select(PadVersion).where(PadVersion.id == version_id, PadVersion.pad_id == pad_id)
    result = await session.execute(stmt)
    version = result.scalars().first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return version.to_full_dict()


@pad_router.post("/{pad_id}/versions/{version_id}/restore")
async def restore_version(
    pad_id: UUID,
    version_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> OkResponse:
    """Restore pad to a specific version, creating a snapshot of current state first."""
    from sqlalchemy import select as _sa_select
    pad, _ = pad_access
    stmt = _sa_select(PadVersion).where(PadVersion.id == version_id, PadVersion.pad_id == pad_id)
    result = await session.execute(stmt)
    version = result.scalars().first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    # Snapshot current state before restore
    await PadVersion.create(session, pad_id=pad_id, data=pad.data, pad_type=pad.pad_type, reason='pre-restore', author_id=pad_access[1].id, author_type='session')
    pad.data = version.data
    await save_active_pad(pad, session)
    _schedule_indexing(pad.id)
    return {"ok": True}


@pad_router.post("/{pad_id}/versions/snapshot")
async def manual_snapshot(
    pad_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> SnapshotResponse:
    """Manually save a named version snapshot."""
    pad, _ = pad_access
    v = await PadVersion.create(session, pad_id=pad_id, data=pad.data, pad_type=pad.pad_type, reason='manual', author_id=pad_access[1].id, author_type='session')
    return {"id": str(v.id), "created_at": v.created_at.isoformat()}



class VerificationRequest(BaseModel):
    """Configurable expiry (#465): days from now, an explicit date,
    or neither for no expiry. Both at once is a 422."""

    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)
    expires_at: Optional[datetime] = None


async def _verification_payload(session: AsyncSession, pad_id: UUID) -> dict:
    """Fresh DB read (never the Redis snapshot) + bounded diff
    against the verified snapshot when one is referenced."""
    from application.pad_verification import (
        verification_dict, verification_diff, verification_status,
    )

    store = await PadStore.get_by_id(session, pad_id)
    if store is None:
        raise HTTPException(status_code=404, detail="Pad not found")
    payload = {
        "pad_id": str(pad_id),
        "status": verification_status(store),
        "verification": verification_dict(store),
        "diff": None,
    }
    if store.verified_version_id is not None:
        version_data = (await session.execute(
            sa_select(PadVersion.data).where(
                PadVersion.id == store.verified_version_id,
                PadVersion.pad_id == pad_id,
            )
        )).scalar_one_or_none()
        if version_data is not None:
            payload["diff"] = verification_diff(store.data, version_data)
    return payload


@pad_router.get("/{pad_id}/verification")
async def get_verification(
    pad_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_access),
    session: AsyncSession = Depends(get_session),
):
    """Verification status of a pad (read access, #465).

    Includes the bounded diff against the verified snapshot so a
    needs_review pad shows exactly what changed since attestation.
    """
    return await _verification_payload(session, pad_id)


@pad_router.put("/{pad_id}/verification")
async def put_verification(
    pad_id: UUID,
    body: VerificationRequest,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
):
    """Verify a pad as current (editor and above, #465).

    Session-only by construction (require_auth cookie): API tokens
    and MCP agents have no route to this gesture and can never
    verify their own output. Re-verifying refreshes the attestation
    and clears needs_review/expired.
    """
    from application.pad_verification import resolve_expiry, verify_pad

    pad, user = pad_access
    try:
        expires_at = resolve_expiry(
            expires_in_days=body.expires_in_days, expires_at=body.expires_at
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    try:
        await verify_pad(
            session, pad_id, user_id=user.id,
            user_name=user.name or user.username, expires_at=expires_at,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Pad not found") from None
    await pad.invalidate_cache()
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return await _verification_payload(session, pad_id)


@pad_router.delete("/{pad_id}/verification")
async def delete_verification(
    pad_id: UUID,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
):
    """Clear a pad's verification (editor and above, #465)."""
    from application.pad_verification import clear_verification

    pad, _user = pad_access
    try:
        await clear_verification(session, pad_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Pad not found") from None
    await pad.invalidate_cache()
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return await _verification_payload(session, pad_id)

@pad_router.put("/{pad_id}/doc")
async def save_doc_content(
    doc: DocSaveRequest,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session)
) -> SaveResponse:
    """Save document content for a document-type pad. Preserves any
    non-content keys already on `pad.data` (e.g. `video` — see the
    /video-meta endpoint) so structured metadata attached to a doc pad
    survives every content save."""
    pad, _ = pad_access
    existing = pad.data if isinstance(pad.data, dict) else {}
    old_content = existing.get('content', '')
    new_data = {**existing, "content": doc.content, "format": doc.format}
    new_updated_at = await _cas_save_pad_data(session, pad, new_data, doc.expected_updated_at)
    # Auto-snapshot every time content changes significantly (>50 chars diff)
    if abs(len(doc.content) - len(old_content)) > 50 or (old_content and not doc.content):
        try:
            await PadVersion.create(session, pad_id=pad.id, data=pad.data, pad_type=pad.pad_type or 'document', reason='auto')
        except Exception:
            log_best_effort_failure(logger, "auto_snapshot", pad_id=pad.id)
    # Sync to local disk as .md file
    try:
        from config import SYNC_DIR
        import os, re, asyncio as _asyncio
        if SYNC_DIR:
            os.makedirs(SYNC_DIR, exist_ok=True)
            safe = re.sub(r'[^\w\-]', '_', pad.display_name or 'untitled')
            path = os.path.join(SYNC_DIR, f"{safe}_{str(pad.id)[:8]}.md")
            content = doc.content
            def _write_md():
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(content)
            await _asyncio.get_running_loop().run_in_executor(None, _write_md)
    except Exception:
        log_best_effort_failure(logger, "sync_md_write", pad_id=pad.id)
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return {"ok": True, "updated_at": new_updated_at.isoformat() if new_updated_at else None}

class PadDataSaveRequest(BaseModel):
    data: PadContent
    expected_updated_at: Optional[datetime] = None

@pad_router.put("/{pad_id}/data")
async def save_pad_data(
    body: PadDataSaveRequest,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> SaveResponse:
    """Generic data save for kanban, gantt, and other structured pad types."""
    pad, _ = pad_access
    new_updated_at = await _cas_save_pad_data(session, pad, body.data, body.expected_updated_at)
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return {"ok": True, "updated_at": new_updated_at.isoformat() if new_updated_at else None}


class VideoMetaPayload(BaseModel):
    """Bag of video-specific fields — everything that would be prohibitively
    heavy to embed in the markdown itself (transcript_segments) or that we
    want structured for the "Regenerate" button. Free-form: the frontend
    controls the shape, backend just persists."""
    video_id: Optional[str] = None
    url: Optional[str] = None
    thumbnail: Optional[str] = None
    duration: Optional[float] = None
    author: Optional[str] = None
    chapters: Optional[list] = None
    transcript_segments: Optional[list] = None
    language: Optional[str] = None
    diarized: Optional[bool] = None


@pad_router.put("/{pad_id}/video-meta")
async def save_video_meta(
    body: VideoMetaPayload,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> VideoMetaResponse:
    """Attach (or replace) the video block on a document pad. Stored under
    `pad.data.video` — a document save via /doc will preserve it. Used so
    the "Regenerate report" button can re-run the client-side video report
    (see lib/videoReport.ts) without re-hitting YouTube or re-running
    Whisper.

    Targeted UPDATE, same rationale as /card-meta and Pad._targeted_update():
    `pad` can come from a stale Redis cache, so reading `pad.data` into
    Python and writing the whole blob back (the old approach) could revert
    a concurrent document edit that landed after the cache entry was
    written. The merge of the `video` key now happens inside the SQL
    statement via jsonb `||`, against the row's *current* `data` — never
    against a Python-held snapshot — so it's correct regardless of cache
    staleness."""
    pad, _ = pad_access
    # Drop empty keys so a partial update doesn't clobber existing fields
    # with None (same semantics as before).
    payload = {k: v for k, v in body.model_dump().items() if v is not None}

    if not payload:
        row = (await session.execute(
            sa_select(PadStore.data).where(PadStore.id == pad.id)
        )).scalar_one_or_none()
        current_video = ((row or {}).get("video") or {}) if isinstance(row, dict) else {}
        return {"ok": True, "video": current_video}

    stmt = sa_text("""
        UPDATE pad_ws.pads
        SET data = jsonb_set(
                COALESCE(data, '{}'::jsonb),
                '{video}',
                COALESCE(data->'video', '{}'::jsonb) || CAST(:new_video AS jsonb)
            ),
            thumbnail_url = COALESCE(CAST(:thumbnail AS text), thumbnail_url),
            updated_at = now()
        WHERE id = CAST(:pad_id AS uuid)
        RETURNING (data->'video')::text AS video
    """)
    result = await session.execute(stmt, {
        "new_video": json.dumps(payload),
        "thumbnail": payload.get("thumbnail"),
        "pad_id": str(pad.id),
    })
    # Cast to text + json.loads sidesteps any ambiguity in whether asyncpg's
    # raw-text path auto-decodes jsonb (it doesn't get the ORM column's
    # result_processor the way a typed Column select does).
    updated_video = json.loads(result.scalar_one())
    await session.commit()
    await pad.invalidate_cache()
    return {"ok": True, "video": updated_video}


class ThumbnailPayload(BaseModel):
    """Legacy single-field wrapper for setting the hero image URL. Kept
    for backwards compatibility ; new code should use CardMetaPayload
    which handles thumbnail + source_url in a single round-trip."""
    url: Optional[str] = None


class CardMetaPayload(BaseModel):
    """Card metadata that lives outside pad.data — the fields the Dashboard
    grid needs to render a Recall-quality card without loading the full
    content blob. Both fields are Optional : only the ones present in the
    body get updated ; explicitly passing null clears them."""
    # Sentinel : field absent from the JSON body → leave column alone.
    # Field present as null → clear the column. Field present as string
    # → set the column.
    thumbnail_url: Optional[str] = "__unset__"
    source_url: Optional[str] = "__unset__"
    # Provenance (#121): set by the ingest flow right after creation.
    source_type: Optional[str] = "__unset__"
    source_author: Optional[str] = "__unset__"
    source_transform: Optional[str] = "__unset__"


@pad_router.put("/{pad_id}/thumbnail")
async def save_thumbnail(
    body: ThumbnailPayload,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> ThumbnailResponse:
    """Legacy endpoint — set (or clear) the Dashboard card thumbnail.
    New code should prefer PUT /card-meta which handles thumbnail +
    source_url in a single call."""
    pad, _ = pad_access
    url = (body.url or "").strip() or None
    # Presentation metadata must not advance updated_at: it is the
    # optimistic-concurrency token for content writes, and the thumbnail
    # snapshot fires right after a structured-pad save — bumping it here
    # (BaseModel.updated_at has onupdate=now()) made the next save 409
    # against the user's own session. Pinning updated_at to itself
    # suppresses the onupdate.
    stmt = sa_update(PadStore).where(PadStore.id == pad.id).values(
        thumbnail_url=url, updated_at=PadStore.updated_at,
    )
    await session.execute(stmt)
    await session.commit()
    pad.thumbnail_url = url
    await pad.invalidate_cache()
    return {"ok": True, "thumbnail_url": url}


def _card_meta_response(pad, values: CardMetaValues) -> dict:
    out = {}
    for field in ("thumbnail_url", "source_url", "source_type",
                  "source_author", "source_transform"):
        out[field] = values.get(field, getattr(pad, field, None))
    ingested = values.get("ingested_at", getattr(pad, "ingested_at", None))
    out["ingested_at"] = ingested.isoformat() if ingested else None
    return out


@pad_router.put("/{pad_id}/card-meta")
async def save_card_meta(
    body: CardMetaPayload,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session),
) -> CardMetaResponse:
    """Set the Dashboard card's presentation metadata (thumbnail + source_url)
    in a single call. Fields absent from the JSON body are left alone ;
    fields present as null clear the corresponding column ; fields present
    as strings replace the value.

    Same targeted-UPDATE pattern as /thumbnail — bypasses pad.save() so
    a stale Pad instance from Redis cache can't clobber concurrent writes.
    """
    pad, _ = pad_access
    values: CardMetaValues = {}
    if body.thumbnail_url != "__unset__":
        values["thumbnail_url"] = (body.thumbnail_url or "").strip() or None if body.thumbnail_url else None
    if body.source_url != "__unset__":
        values["source_url"] = (body.source_url or "").strip() or None if body.source_url else None
    for field in ("source_type", "source_author", "source_transform"):
        raw = getattr(body, field)
        if raw != "__unset__":
            values[field] = (raw or "").strip()[:200] or None if raw else None
    if values.get("source_type") and not getattr(pad, "ingested_at", None):
        # First provenance stamp = when the source entered Alcove.
        values["ingested_at"] = datetime.now(timezone.utc)
    if not values:
        return {"ok": True, **_card_meta_response(pad, {})}
    # Same updated_at pin as /thumbnail: card presentation/provenance
    # metadata is not a content edit and must not invalidate the
    # expected_updated_at a structured editor is holding.
    stmt = sa_update(PadStore).where(PadStore.id == pad.id).values(
        **values, updated_at=PadStore.updated_at,
    )
    await session.execute(stmt)
    await session.commit()
    for field in ("thumbnail_url", "source_url", "source_type",
                  "source_author", "source_transform", "ingested_at"):
        if field in values:
            setattr(pad, field, values[field])
    await pad.invalidate_cache()
    return {"ok": True, **_card_meta_response(pad, values)}


@pad_router.put("/{pad_id}/tags")
async def update_tags(
    tags_update: TagsUpdate,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_write),
    session: AsyncSession = Depends(get_session)
) -> TagsResponse:
    """Update the tags of a pad (editor and above, #63)"""
    pad, _ = pad_access
    cleaned = [t.strip()[:50] for t in (tags_update.tags or []) if t.strip()][:20]
    await pad.update_tags(session, cleaned)
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return {"tags": pad.tags}


@pad_router.put("/{pad_id}/folder")
async def update_folder(
    folder_update: FolderUpdate,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> FolderResponse:
    """Set (or clear, with null/empty) the folder a pad lives under (owner only)."""
    pad, _ = pad_access
    folder = (folder_update.folder or "").strip()[:80] or None
    await pad.update_folder(session, folder)
    schedule_pad_event(pad.owner_id, "pad.updated", pad)
    return {"folder": pad.folder}


@pad_router.put("/{pad_id}/theme")
async def update_theme(
    theme_update: ThemeUpdate,
    pad_access: Tuple[Pad, UserSession] = Depends(require_pad_owner),
    session: AsyncSession = Depends(get_session)
) -> PadDict:
    """Update the theme of a pad (owner only). theme=None resets to "follow the app-wide theme"."""
    if theme_update.theme is not None and theme_update.theme not in ("light", "dark"):
        raise HTTPException(status_code=400, detail="theme must be 'light', 'dark', or null")
    try:
        pad, _ = pad_access
        await pad.update_theme(session, theme_update.theme)
        return pad.to_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update theme: {str(e)}")
