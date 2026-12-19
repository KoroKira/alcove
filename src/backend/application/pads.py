"""Read-oriented pad use cases used by both legacy and versioned APIs."""

from copy import deepcopy
from typing import List, Optional, Tuple, Union
from typing_extensions import TypedDict
from uuid import UUID

from datetime import datetime, timezone

from sqlalchemy import String, and_, case, cast, exists, func, or_, select, text, tuple_
from sqlalchemy.orm import defer
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import PadAction, authorize, authorize_read
from application.errors import PermissionDeniedError, ResourceNotFoundError
from application.principal import Principal
from database.models import FolderMemberStore, PadMemberStore, PadStore
from database.pad_serialization import serialize_pad
from domain.pad import Pad, PadSummaryDict
from domain.pad_schema import PadContent, note_legacy_deviation
from domain.user import User
from domain.folder_names import normalize_folder_names
from services.pad_search import like_pattern, match_pad, prefilter_safe


class MeDict(TypedDict):
    """Wire shape returned by ``PadQueryService.get_me``."""

    id: str
    username: str
    email: str
    email_verified: bool
    name: str
    given_name: str
    family_name: str
    roles: Tuple[str, ...]
    last_selected_pad: Optional[str]
    folders: List[str]
    pads: List[PadSummaryDict]


class SearchMatchDict(TypedDict):
    element_id: str
    text: str
    excerpt: str


class SearchResultDict(TypedDict):
    pad_id: str
    pad_name: str
    name_match: bool
    matches: List[SearchMatchDict]


def pad_summary(pad: Union[Pad, PadStore]) -> PadSummaryDict:
    """Return the public metadata DTO shape without cache/worker internals."""
    raw = serialize_pad(pad)
    return {
        "id": raw.get("id"),
        "owner_id": raw.get("owner_id"),
        "display_name": raw.get("display_name"),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "sharing_policy": raw.get("sharing_policy"),
        "theme": raw.get("theme"),
        "is_scratch": raw.get("is_scratch"),
        "pad_type": raw.get("pad_type"),
        "tags": raw.get("tags"),
        "folder": raw.get("folder"),
        "thumbnail_url": raw.get("thumbnail_url"),
        "source_url": raw.get("source_url"),
        "source_type": raw.get("source_type"),
        "source_author": raw.get("source_author"),
        "source_transform": raw.get("source_transform"),
        "ingested_at": raw.get("ingested_at"),
        "created_via": raw.get("created_via"),
        "workspace_id": raw.get("workspace_id"),
    }


def pad_content(pad: Pad, user_id: UUID) -> PadContent:
    """Build a read payload without mutating the cached domain object.

    Reads never reject (#27): stored content is returned as-is whatever
    its shape; legacy deviations are only logged (once per pad and
    signature) as structured, countable warnings.
    """
    note_legacy_deviation(pad.pad_type, pad.data, pad_id=getattr(pad, "id", None))
    updated_at = pad.updated_at.isoformat() if pad.updated_at else None
    raw = deepcopy(pad.data if isinstance(pad.data, dict) else {})

    if pad.pad_type == "document":
        result = {
            "content": raw.get("content", ""),
            "format": raw.get("format", "markdown"),
            "updated_at": updated_at,
        }
        if "video" in raw:
            result["video"] = raw["video"]
        return result

    if pad.pad_type in ("kanban", "gantt", "latex", "database"):
        raw["updated_at"] = updated_at
        return raw

    app_state = raw.get("appState", {})
    raw["appState"] = app_state.get(str(user_id), {}) if isinstance(app_state, dict) else {}
    return raw


def search_text_expression():
    """The text the trigram index is built on, as a SQL expression.

    Documents (the overwhelming majority, and all the huge pads) index
    their extracted content only; other pad types index the raw JSON
    text. Either way it is a superset of the extracted text match_pad
    verifies, for prefilter-safe queries. Indexing content instead of
    data::text also makes the bitmap recheck cheaper (fixture: a
    common-trigram term rechecking ~5,000 candidates took 8.1 s on
    content vs ~10.5 s on data::text and 27 s through unaccent()).
    """
    return case(
        (PadStore.pad_type == "document",
         func.lower(func.coalesce(PadStore.data.op("->>")("content"), ""))),
        else_=func.lower(cast(PadStore.data, String)),
    )


async def execute_rows_with_timeout(session, stmt, timeout_ms):
    """Execute ``stmt`` returning .all() rows, or None on timeout.

    Trigram candidate sets can explode for terms whose trigrams are
    ubiquitous in French text (real library: 'referentiel' has 4,536
    trigram candidates among 5,320 pads, 'kubernetes' has 27), and the
    bitmap recheck then detoasts thousands of huge pads. Callers bound
    the indexed attempt and fall back to a path whose worst case is
    the legacy scan cost.
    """
    from sqlalchemy.exc import DBAPIError

    try:
        async with session.begin_nested():
            await session.execute(
                text(f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'")
            )
            rows = (await session.execute(stmt)).all()
            await session.execute(text("SET LOCAL statement_timeout = '0'"))
        return rows
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None) or getattr(
            exc.orig, "sqlstate", None)
        if code != "57014":
            raise
        return None


def live_data_text_condition(terms, *, fallback=False):
    """SQL prefilter: pads whose raw data may contain any query term.

    Accent-insensitive superset of the exact-word check callers run in
    Python afterwards (services.hybrid_search.matched_terms). Built on
    the trigram-indexed search-text expression: LIKE variants of the
    cheapest term window when bounded, accent regex otherwise. The
    previous form, cast(data, String) ~* regex, could not use the
    index and detoasted the whole library per query; it remains the
    ``fallback`` form for when the indexed attempt times out (variant
    rechecks recompute lower() per pattern, which explodes when the
    candidate set is huge).
    """
    from services.hybrid_search import accent_like_patterns, accent_regex

    if fallback:
        data_text = cast(PadStore.data, String)
        return or_(*[data_text.op("~*")(accent_regex(t)) for t in terms])
    data_text = search_text_expression()
    conditions = []
    for term in terms:
        patterns = accent_like_patterns(term)
        if patterns is None:
            conditions.append(data_text.op("~*")(accent_regex(term)))
        else:
            conditions.extend(
                data_text.like(pattern, escape="\\") for pattern in patterns
            )
    return or_(*conditions)


class PadQueryService:
    """Application-level read use cases for pads."""

    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def readable_filter(
        user_id: Optional[UUID], workspace_id: Optional[UUID] = None
    ):
        """Build the DB-level read boundary for a pad listing.

        Durable membership is authoritative for migrated pads. The legacy
        whitelist fallback is deliberately guarded by the absence of *any*
        membership row, so a stale whitelist cannot leak a pad after a member
        was removed or downgraded. Anonymous callers see only public pads.

        ``workspace_id`` (#62 lot 2) narrows the boundary to pads assigned
        to that workspace. It never widens it: callers must first pass the
        id through ``application.workspaces.resolve_workspace_scope`` so a
        non-member gets a 404, and pad-level sharing still decides which
        pads inside the workspace this caller may read.
        """
        public = PadStore.sharing_policy == "public"
        if user_id is None:
            base = public
            if workspace_id is not None:
                base = and_(base, PadStore.workspace_id == workspace_id)
            return base

        # Every grantable role can read, so the listing boundary is simply
        # "a non-expired direct grant OR a non-expired inherited folder
        # grant" (#63). Per-pad override only matters for write/share,
        # which authorize() resolves; it can never remove read here because
        # the weakest grant (viewer) still reads.
        now = datetime.now(timezone.utc)
        not_expired = lambda column: or_(column.is_(None), column > now)  # noqa: E731
        member = exists().where(
            PadMemberStore.pad_id == PadStore.id,
            PadMemberStore.user_id == user_id,
            PadMemberStore.role.in_(
                ["owner", "admin", "editor", "commenter", "viewer"]
            ),
            not_expired(PadMemberStore.expires_at),
        )
        folder_member = exists().where(
            FolderMemberStore.owner_id == PadStore.owner_id,
            FolderMemberStore.folder == PadStore.folder,
            FolderMemberStore.user_id == user_id,
            not_expired(FolderMemberStore.expires_at),
        )
        any_members = exists().where(PadMemberStore.pad_id == PadStore.id)
        legacy_whitelist = and_(
            ~any_members,
            PadStore.sharing_policy == "whitelist",
            PadStore.whitelist.any(user_id),
        )
        readable = and_(
            PadStore.deleted_at.is_(None),
            or_(
                public,
                PadStore.owner_id == user_id,
                member,
                folder_member,
                legacy_whitelist,
            ),
        )
        if workspace_id is not None:
            readable = and_(readable, PadStore.workspace_id == workspace_id)
        return readable

    async def list_accessible_stores(
        self,
        user_id: Optional[UUID],
        *,
        pad_type: Optional[str] = None,
        workspace_id: Optional[UUID] = None,
        include_data: bool = True,
    ) -> List[PadStore]:
        stmt = select(PadStore).where(
            self.readable_filter(user_id, workspace_id)
        )
        if pad_type is not None:
            stmt = stmt.where(PadStore.pad_type == pad_type)
        if not include_data:
            # Metadata-only listing (pad list / dashboard): never drag
            # the content column along. Measured 2026-12-18 on the
            # real library (5,320 pads): `data` is 575 MB stored /
            # 1.39 GB as text, and selecting it made /api/users/me
            # take seconds of detoast + transfer + JSON decoding for
            # a summary that discards it. Callers that read
            # `store.data` must keep the default.
            stmt = stmt.options(defer(PadStore.data), defer(PadStore.whitelist))
        stmt = stmt.order_by(PadStore.created_at)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_accessible_preview_rows(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
    ) -> List[dict]:
        """Dashboard preview projection, computed in PostgreSQL.

        Returns one small row per readable pad: id, type, the first
        1,200 characters of document content, the first markdown /
        HTML image URL in the full content (dashboard cover), and
        the structured `data` only for non-document pads (kanban /
        gantt / canvas summaries). The previous implementation
        loaded every pad's full `data` into Python (1.39 GB of text
        on the real library, 2026-12-18) to keep 1,200 characters
        and one image URL per pad. The content text is materialized
        once in the inner query so the three extractions share a
        single detoast.
        """
        content = func.coalesce(PadStore.data.op("->>")("content"), "")
        structured = case(
            (
                or_(PadStore.pad_type.is_(None), PadStore.pad_type != "document"),
                PadStore.data,
            ),
            else_=None,
        )
        inner = (
            select(
                PadStore.id.label("id"),
                PadStore.pad_type.label("pad_type"),
                PadStore.created_at.label("created_at"),
                content.label("content"),
                structured.label("structured_data"),
            )
            .where(self.readable_filter(user_id, workspace_id))
            .subquery()
        )
        # PostgreSQL ARE regex dialect: \y is the word boundary
        # (\b would be a backspace), (?i) is case-insensitive.
        stmt = select(
            inner.c.id,
            inner.c.pad_type,
            func.left(func.ltrim(inner.c.content, " \t\n\r"), 1200).label("content_prefix"),
            func.substring(
                inner.c.content, r"!\[[^\]]*\]\(\s*<?([^)>\s]+)"
            ).label("markdown_image"),
            func.substring(
                inner.c.content, r"(?i)<img\y[^>]*\ysrc=[\"']([^\"']+)"
            ).label("html_image"),
            inner.c.structured_data,
        ).order_by(inner.c.created_at)
        rows = (await self.session.execute(stmt)).mappings().all()
        return [dict(row) for row in rows]

    async def get_pad(
        self, pad_id: UUID, user_id: UUID,
        workspace_id: Optional[UUID] = None,
    ) -> Pad:
        # ``workspace_id`` = a workspace-bound credential's single
        # home (#62 strict): a pad living elsewhere is the same
        # indistinguishable 404 as a nonexistent pad.
        # Authorize against a current database row before consulting Redis.
        # Redis is a content/cache optimization and must not decide whether a
        # policy transition or membership revocation is effective.
        store = (await self.session.execute(
            select(PadStore).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        )).scalar_one_or_none()
        if not store:
            raise ResourceNotFoundError("Pad not found")
        if workspace_id is not None and store.workspace_id != workspace_id:
            raise ResourceNotFoundError("Pad not found")
        if not await authorize_read(self.session, user_id, store):
            raise PermissionDeniedError("Not authorized to access this pad")
        pad = await Pad.get_by_id(self.session, pad_id, fresh_store=store)
        if not pad:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def get_pad_content(
        self, pad_id: UUID, user_id: UUID,
        workspace_id: Optional[UUID] = None,
    ) -> tuple[Pad, PadContent]:
        pad = await self.get_pad(pad_id, user_id, workspace_id)
        return pad, pad_content(pad, user_id)

    async def list_pads(
        self, user_id: UUID, workspace_id: Optional[UUID] = None
    ) -> List[PadSummaryDict]:
        stores = await self.list_accessible_stores(
            user_id, workspace_id=workspace_id, include_data=False
        )
        return [pad_summary(store) for store in stores]

    async def list_capture_destinations(
        self, principal: Principal, *, limit: int = 100
    ) -> List[dict]:
        """Document pads the caller may append a capture to (#66 picker).

        Deliberately minimal: id, title, folder, updated_at — never
        content, tags or sharing state. This is the only listing a
        ``capture:write`` token can see, and only pads it could actually
        append to (write authorization, so viewer/commenter grants and
        public read-only pads are excluded). Candidates are pre-filtered
        in SQL (owner, editor+ direct/folder grant, legacy whitelist),
        then ``authorize`` applies the exact override/expiry/public
        rules per pad.
        """
        user_id = principal.id
        now = datetime.now(timezone.utc)
        not_expired = lambda column: or_(column.is_(None), column > now)  # noqa: E731
        write_roles = ["owner", "admin", "editor"]
        direct = exists().where(
            PadMemberStore.pad_id == PadStore.id,
            PadMemberStore.user_id == user_id,
            PadMemberStore.role.in_(write_roles),
            not_expired(PadMemberStore.expires_at),
        )
        folder_grant = exists().where(
            FolderMemberStore.owner_id == PadStore.owner_id,
            FolderMemberStore.folder == PadStore.folder,
            FolderMemberStore.user_id == user_id,
            FolderMemberStore.role.in_(write_roles),
            not_expired(FolderMemberStore.expires_at),
        )
        any_members = exists().where(PadMemberStore.pad_id == PadStore.id)
        legacy_whitelist = and_(
            ~any_members,
            PadStore.sharing_policy == "whitelist",
            PadStore.whitelist.any(user_id),
        )
        stmt = (
            select(PadStore)
            .where(
                PadStore.deleted_at.is_(None),
                PadStore.pad_type == "document",
                # Bound capture token (#62 strict): destinations only
                # inside its single workspace.
                *([PadStore.workspace_id == principal.workspace_id]
                  if principal.workspace_id is not None else []),
                or_(
                    PadStore.owner_id == user_id,
                    direct,
                    folder_grant,
                    legacy_whitelist,
                ),
            )
            .order_by(PadStore.updated_at.desc())
            .limit(max(limit * 3, limit))
        )
        stores = list((await self.session.execute(stmt)).scalars().all())
        destinations = []
        for store in stores:
            if not await authorize(self.session, principal, store, PadAction.WRITE):
                continue
            destinations.append(
                {
                    "id": str(store.id),
                    "display_name": store.display_name,
                    "folder": store.folder,
                    "updated_at": store.updated_at.isoformat() if store.updated_at else None,
                }
            )
            if len(destinations) >= limit:
                break
        return destinations

    async def get_me(
        self,
        user_id: UUID,
        session_user: Principal,
        workspace_id: Optional[UUID] = None,
    ) -> MeDict:
        user = await User.get_by_id(self.session, user_id)
        if not user or not user._store:
            raise ResourceNotFoundError("User not found")
        return {
            "id": str(user.id),
            "username": session_user.username,
            "email": session_user.email,
            "email_verified": session_user.email_verified,
            "name": session_user.name,
            "given_name": session_user.given_name,
            "family_name": session_user.family_name,
            "roles": session_user.roles,
            "last_selected_pad": str(user.last_selected_pad) if user.last_selected_pad else None,
            "folders": normalize_folder_names(user._store.folders),
            "pads": await self.list_pads(user_id, workspace_id),
        }

    # Candidate ceiling for the sparse search path: at or below it the
    # trigram bitmap scan rechecks few enough heap tuples (measured on a
    # 5,320-pad / 1.3 GB fixture: ~35 ms for a rare term, ~0.56 s for
    # 313 matches) and only candidate `data` is transferred. Above it
    # the term is dense and the ordered path below wins (a bitmap
    # recheck of every match measured 10.3 s for a term in every pad,
    # vs 0.12 s scanning in created_at order until `limit` matches).
    _SEARCH_PROBE_LIMIT = 200

    async def search(
        self,
        user_id: UUID,
        query: str,
        limit: int = 50,
        workspace_id: Optional[UUID] = None,
    ) -> List[SearchResultDict]:
        """Substring search, results identical to the legacy full scan.

        Ordering (created_at, then id for ties), the `limit` cut and
        match_pad() verification are unchanged. What changed
        (2026-12-19): for prefilter-safe queries PostgreSQL first
        narrows the readable pads with the pg_trgm indexes on
        lower(data::text) / lower(display_name), so a query no longer
        loads the whole library into Python (6.9-8.5 s on the real
        5,320-pad library). Unsafe queries (see
        services.pad_search.prefilter_safe) keep the legacy scan.
        """
        query = query.strip().lower()
        if len(query) < 2:
            return []
        if not prefilter_safe(query):
            stores = await self.list_accessible_stores(
                user_id, workspace_id=workspace_id
            )
            return self._verify_search_candidates(stores, query, limit)

        pattern = like_pattern(query)
        readable = self.readable_filter(user_id, workspace_id)
        like = or_(
            search_text_expression().like(pattern, escape="\\"),
            func.lower(PadStore.display_name).like(pattern, escape="\\"),
        )
        # Probe unordered with a LIMIT: the bitmap scan stops rechecking
        # heap tuples once the probe is full, so a dense term costs a
        # bounded probe instead of a full recheck. A term whose
        # trigrams are ubiquitous but which itself is rare can still
        # force a recheck of thousands of huge heap tuples (measured
        # on the fixture: a common-trigram term rechecked ~5,000 pads);
        # bound the probe with a statement timeout and fall back to the
        # dense ordered path, whose worst case is the legacy scan cost.
        probe_ids = await self._probe_search_candidates(readable, like)
        if probe_ids is None:
            return await self._search_dense(readable, like, query, limit)
        if len(probe_ids) <= self._SEARCH_PROBE_LIMIT:
            if not probe_ids:
                return []
            stores = list((await self.session.execute(
                select(PadStore).where(readable, PadStore.id.in_(probe_ids))
                .order_by(PadStore.created_at, PadStore.id)
            )).scalars().all())
            return self._verify_search_candidates(stores, query, limit)
        return await self._search_dense(readable, like, query, limit)

    async def _probe_search_candidates(self, readable, like):
        """Candidate ids from the trigram index, or None on timeout."""
        rows = await execute_rows_with_timeout(
            self.session,
            select(PadStore.id).where(readable, like)
            .limit(self._SEARCH_PROBE_LIMIT + 1),
            timeout_ms=1500,
        )
        return None if rows is None else [row[0] for row in rows]

    async def _search_dense(self, readable, like, query, limit):
        """Dense-term path: scan in result order, stop at `limit` hits.

        Keyset batches over (created_at, id); planner hints keep the
        scan on the created_at index instead of a bitmap recheck of
        every match in the library. Worst case (matches that all fail
        verification, e.g. the query only hits JSON keys) degrades to
        the legacy full-scan cost, never worse asymptotically.
        """
        results: List[SearchResultDict] = []
        cursor = None
        # SET LOCAL is transaction-scoped; the session transaction is
        # the caller's and these hints only affect this search.
        await self.session.execute(text("SET LOCAL enable_bitmapscan = off"))
        await self.session.execute(text("SET LOCAL enable_seqscan = off"))
        try:
            while len(results) < limit:
                stmt = (
                    select(PadStore)
                    .where(readable, like)
                    .order_by(PadStore.created_at, PadStore.id)
                    .limit(max(limit, 50))
                )
                if cursor is not None:
                    stmt = stmt.where(
                        tuple_(PadStore.created_at, PadStore.id) > cursor
                    )
                batch = list((await self.session.execute(stmt)).scalars().all())
                if not batch:
                    break
                cursor = (batch[-1].created_at, batch[-1].id)
                results.extend(self._verify_search_candidates(
                    batch, query, limit - len(results)
                ))
        finally:
            await self.session.execute(text("SET LOCAL enable_bitmapscan = on"))
            await self.session.execute(text("SET LOCAL enable_seqscan = on"))
        return results

    @staticmethod
    def _verify_search_candidates(stores, query, limit):
        results = []
        for store in stores:
            pad_type = getattr(store, "pad_type", "canvas") or "canvas"
            matched = match_pad(pad_type, store.data, store.display_name, query)
            if matched is None:
                continue
            name_match, matches = matched
            results.append({
                "pad_id": str(store.id),
                "pad_name": store.display_name,
                "name_match": name_match,
                "matches": matches,
            })
            if len(results) >= limit:
                break
        return results
