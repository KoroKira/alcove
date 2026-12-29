"""Read-oriented pad use cases used by both legacy and versioned APIs."""

import asyncio
import math
import re
from copy import deepcopy
from types import SimpleNamespace
from typing import List, Optional, Tuple, Union
from typing_extensions import TypedDict
from uuid import UUID

from datetime import datetime, timezone

from sqlalchemy import String, and_, any_, case, cast, exists, func, literal, not_, or_, select, text, tuple_, union, union_all
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import defer
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import (
    PadAction,
    authorize,
    authorize_many,
    authorize_read,
)
from application.errors import PermissionDeniedError, ResourceNotFoundError
from application.principal import Principal
from database.models import FolderMemberStore, PadMemberStore, PadStore
from database.pad_serialization import serialize_pad
from domain.pad import Pad, PadSummaryDict
from domain.pad_schema import SYNC_BLOCK_PAD_TYPE, PadContent, note_legacy_deviation
from domain.user import User
from domain.folder_names import normalize_folder_names
from services.hybrid_search import accent_like_patterns, accent_regex, fold
from services.pad_preview import build_pad_summary
from services.pad_search import (
    like_pattern,
    match_pad,
    prefilter_safe,
    unsafe_prefilter_fragments,
)

def not_sync_block_condition():
    """Library surfaces never list sync-block sources (#464).

    They are reusable fragments embedded by reference, not pads in the
    library: index, previews, graph, themes, counters and search all
    exclude them. Explicit ``pad_type="sync_block"`` listings and the
    dedicated sync-block endpoints remain the way to reach them.
    """
    return or_(
        PadStore.pad_type.is_(None),
        PadStore.pad_type != SYNC_BLOCK_PAD_TYPE,
    )


# Common-word search bounds (2026-12-19). The materialized
# search_text candidate probe is attempted with a statement timeout:
# distinctive/absent terms finish far below it (20-90 ms on the real
# library), while a dense term whose trigram candidate set is huge
# ('document': 4,117 candidates) would otherwise spend the whole
# LIKE recheck enumerating matches the caller never sees (limit
# <= 100 on the dashboard, oldest first), and a sparse-but-deep
# term ('projet': 1,222 candidates, 91 matches) would spend it on
# false-positive rechecks. On timeout the dense path enumerates
# exact substring candidates with a parallel strpos scan over the
# materialized column (fixture, 5,320 pads, end to end: ~0.77 s
# median for 'projet', ~0.39 s for 'document'), so the worst
# case stays that
# scan plus verification, never the legacy JSONB recheck.
# Post-deploy prod aggregates (2026-12-19) showed the probe itself
# beats the dense scan on common words (recheck detoasts only
# trigram candidates, strpos scans every non-matching pad):
# projet probe ~0.48-0.53 s vs dense ~1.1-1.2 s, document
# probe ~0.81 s vs dense ~0.9-1.0 s, ubiquitous les/tion
# probe ~0.46-0.51 s. Timeout sits above those probe times so
# common words complete on the probe path; denser rechecks still
# fall back to the bounded dense scan.
SEARCH_PROBE_TIMEOUT_MS = 850
SEARCH_PROBE_MAX_CANDIDATES = 5000
SEARCH_DENSE_BATCH_SIZE = 200
SEARCH_PARALLEL_WORKERS = 6

# Unsafe-query search bounds (2026-12-19 robustness lot). Queries
# the trigram prefilter cannot prove safe (<3 chars, ': ', quotes,
# ...) used to load every readable pad's data into RAM and verify
# it on the event loop: on the real 5,320-pad / 1.39 GB library a
# single 2-character query could pin the process. They now run at
# most SEARCH_UNSAFE_CONCURRENCY at a time, prefilter candidate ids
# on the materialized search_text, and verify content in batches
# of SEARCH_UNSAFE_BATCH_SIZE pads off the event loop, stopping as
# soon as `limit` results are verified. RAM stays bounded by one
# batch whatever the library size; a query with no trustworthy
# fragment streams readable ids in the same batches instead.
SEARCH_UNSAFE_CONCURRENCY = 2
SEARCH_UNSAFE_BATCH_SIZE = 20
# Candidate ids are streamed in keyset batches of this size (like the
# dense path), verified SEARCH_UNSAFE_BATCH_SIZE at a time, stopping
# as soon as `limit` results are proven: transferred ids scale with
# the batches actually inspected, never with the candidate set.
SEARCH_UNSAFE_CANDIDATE_BATCH_SIZE = 200
_search_unsafe_semaphore = asyncio.Semaphore(SEARCH_UNSAFE_CONCURRENCY)

# Safe-query legacy path bound (2026-12-24): when search_text is NULL
# anywhere, safe queries fall back to the expression prefilter. That
# path used to transfer every candidate id to Python, then re-query
# the same ids ordered (2x O(candidates) transfer), and past 32,767
# candidates the ordered-id IN list exceeded the asyncpg bind
# ceiling and the search 500'd. Candidates now stream in keyset
# batches of this size, verified batch by batch, stopping at the
# limit, exactly like the dense and unsafe paths.
SEARCH_LEGACY_CANDIDATE_BATCH_SIZE = 200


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
    # Dated verification (#465) derived status, always present.
    verification_status: str
    matches: List[SearchMatchDict]


def backlink_fragment(target_name: str) -> Optional[str]:
    """Longest substring of a lowercased pad name safe for SQL prefilter.

    A backlink group ``g`` matches the legacy pattern
    ``\[\[<target>\]\]`` (re.IGNORECASE) only if ``g`` contains the
    target as a case-insensitive suffix, so any substring of the
    target occurs case-insensitively inside ``g``. A fragment made
    only of printable ASCII characters other than ``s``/``k``/``i``
    (and brackets, handled by the router's legacy branch) is safe to
    look for with ``lower(...) LIKE`` in PostgreSQL: the only
    non-ASCII characters Python's re.IGNORECASE equates with an
    ASCII letter are U+017F (s), U+212A (k) and U+0130/U+0131 (i),
    and every other printable ASCII character matches only itself
    or its ASCII case pair, which ``lower()`` folds back. Returns
    None when the name has no safe character (e.g. "ski", a purely
    accented name): the caller then keeps the wider projection scan
    rather than risk dropping a backlink.
    """
    best = ""
    run = ""
    for char in target_name:
        if (
            " " <= char <= "~"
            and char not in "skiSKI[]"
        ):
            run += char
            if len(run) > len(best):
                best = run
        else:
            run = ""
    return best or None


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
        "verification": raw.get("verification"),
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

    if pad.pad_type in ("document", SYNC_BLOCK_PAD_TYPE):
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


async def execute_rows_with_parallel_scan(session, stmt, workers):
    """Execute ``stmt`` with parallel seq-scan settings, restored after.

    The readable-filter EXISTS subplans make the planner refuse a
    parallel scan, so callers restrict the statement to a readable
    id array instead; this helper only flips the planner GUCs for
    the one statement (SET LOCAL semantics via set_config, previous
    values restored before the savepoint is released).
    """
    settings = {
        "max_parallel_workers_per_gather": str(int(workers)),
        "parallel_setup_cost": "0",
        "parallel_tuple_cost": "0",
        "min_parallel_table_scan_size": "0",
    }
    async with session.begin_nested():
        previous = {}
        for name in settings:
            previous[name] = (await session.execute(
                text(f"SELECT current_setting('{name}')")
            )).scalar_one()
        for name, value in settings.items():
            await session.execute(
                text(f"SELECT set_config('{name}', :value, true)"),
                {"value": value},
            )
        rows = (await session.execute(stmt)).all()
        for name, value in previous.items():
            await session.execute(
                text(f"SELECT set_config('{name}', :value, true)"),
                {"value": value},
            )
    return rows


def live_data_text_condition(terms, *, fallback=False, materialized=False):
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

    ``materialized=True`` (#467 perf lot, 2026-12-28) reads the
    already-lowered ``PadStore.search_text`` column instead of
    re-deriving ``search_text_expression()`` (CASE + jsonb ->> +
    lower()) for every one of the OR'd accent variants: measured on a
    6,000-pad / 30,000-chunk synthetic library, the live expression
    turned this prefilter into a ~4.9 s sequential scan (the same
    expensive CASE expression recomputed once per accent-variant LIKE,
    for every row) that blew the caller's statement timeout on every
    single call. The column holds the exact same value the trigger
    (``pads_search_text_refresh``) keeps in sync, so this is the same
    condition, only cheaper -- never pass True unless every pad in
    scope already has it (callers check once, same pattern as the
    chunk_text_folded guard below).
    """

    if fallback:
        data_text = cast(PadStore.data, String)
        return or_(*[data_text.op("~*")(accent_regex(t)) for t in terms])
    data_text = PadStore.search_text if materialized else search_text_expression()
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



class _DescendingStr(str):
    """String key that sorts descending inside an ascending tuple."""

    __slots__ = ()

    def __lt__(self, other):
        return str(self) > str(other)

    def __eq__(self, other):
        return str(self) == str(other)

    __hash__ = str.__hash__


def rank_graph_themes(tag_counts, term_counts, total, cap=48):
    """Rank theme aggregates for the themes-first graph level (#343).

    Pure and bounded: at most ``cap`` themes out. A theme is a tag or
    a materialised content term carried by at least 3 readable pads
    and by at most a quarter (tags) / a fifth (terms) of the library
    -- the same container ceilings the client concepts use, so a word
    on every pad never becomes a theme. Terms duplicating a kept tag
    label are dropped (one word, one theme). Ranking favours
    mid-frequency subjects: sqrt(df) * log(total/df), the content
    concept score. Counts stay exact; only the list is capped.
    """
    total = max(int(total), 0)
    cap = max(1, min(int(cap), 96))
    ceilings = {
        "tag": max(60, int(total * 0.25)),
        "term": max(40, int(total * 0.2)),
    }
    ranked = []
    tag_labels = set()
    for kind, rows in (("tag", tag_counts), ("term", term_counts)):
        for raw_label, raw_count in rows:
            label = str(raw_label or "").strip().lstrip("#").strip()
            count = int(raw_count)
            if not label or len(label) > 80:
                continue
            if count < 3 or count > ceilings[kind]:
                continue
            if kind == "term" and label.lower() in tag_labels:
                continue
            if kind == "tag":
                tag_labels.add(label.lower())
            score = math.sqrt(count) * math.log((total + 1) / count)
            ranked.append((score, count, label, kind))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2].lower(), item[3]))
    return [
        {"id": f"{kind}:{label}", "kind": kind, "label": label, "count": count}
        for _score, count, label, kind in ranked[:cap]
    ]


class PadQueryService:
    """Application-level read use cases for pads."""

    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def readable_filter(
        user_id: Optional[UUID],
        workspace_id: Optional[UUID] = None,
        *,
        include_public: bool = True,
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

        ``include_public=False`` drops the site-wide "anyone can read a
        public pad" branch, keeping only this user's own relationship to
        the pad (owner, explicit member, folder member, legacy whitelist).
        Use it for a personal aggregate such as "my tags with counts":
        a public pad belonging to someone else must never contribute to
        another user's own tag inventory or counts, even though that
        other user could open the pad itself.
        """
        public = PadStore.sharing_policy == "public"
        if user_id is None:
            if not include_public:
                return False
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
        own_relationship = or_(
            PadStore.owner_id == user_id,
            member,
            folder_member,
            legacy_whitelist,
        )
        readable = and_(
            PadStore.deleted_at.is_(None),
            or_(public, own_relationship) if include_public else own_relationship,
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
        else:
            stmt = stmt.where(not_sync_block_condition())
        if not include_data:
            # Metadata-only listing (pad list / dashboard): never drag
            # the content column along. Measured 2026-12-18 on the
            # real library (5,320 pads): `data` is 575 MB stored /
            # 1.39 GB as text, and selecting it made /api/users/me
            # take seconds of detoast + transfer + JSON decoding for
            # a summary that discards it. Callers that read
            # `store.data` must keep the default.
            stmt = stmt.options(
                defer(PadStore.data),
                defer(PadStore.whitelist),
                # Materialized dashboard preview (2026-12-19): ~1.2 KB
                # per pad, only the previews projection reads it.
                defer(PadStore.preview_prefix),
                defer(PadStore.preview_image_md),
                defer(PadStore.preview_image_html),
                defer(PadStore.wikilinks),
            )
        stmt = stmt.order_by(PadStore.created_at)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_accessible_preview_rows(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
        pad_ids: Optional[List[UUID]] = None,
        limit: Optional[int] = None,
    ) -> List[dict]:
        """Dashboard preview projection, materialized on write.

        Returns one small row per readable pad: id, type, the first
        1,200 characters of document content, the first markdown /
        HTML image URL in the full content (dashboard cover), and
        the structured `data` only for non-document pads (kanban /
        gantt / canvas summaries).

        The excerpt and cover candidates are read from the
        preview_* columns maintained by the pads_preview_refresh
        trigger (migration f86c0ffee009), which applies the exact
        expressions this query used to run over every pad on every
        dashboard open. Measured 2026-12-19 on the real library
        (5,320 pads, 1.37 G characters): the in-query projection
        cost ~12.5 s cold (3.4 s detoast + content extraction,
        the rest two regex scans); bounding the regex to a 64 KB
        prefix still cost ~6.5 s and lost 295 covers, an 8 KB
        prefix ~4.3 s and lost 2,719. Materializing on write keeps
        every cover, however deep in the content, and makes this
        read a plain small-column scan.

        Rows whose preview was never materialized
        (preview_computed=false: pre-migration row, trigger-less
        bootstrap) fall back to the legacy extraction inline, so
        results are identical either way. PostgreSQL CASE is lazy,
        so computed rows never detoast `data` here; the structured
        branch likewise only loads `data` for non-document pads.

        ``pad_ids`` bounds the projection to the cards actually on
        screen (2026-12-19 previews-page lot): without it the response
        shipped every excerpt in the library (~6 Mio for 5,320 pads)
        to render the first 150 cards. The readable filter still
        applies on top, so a requested id the caller may not read is
        simply absent, exactly as in the unbounded listing.

        ``limit`` caps the legacy no-ids listing in SQL (2026-12-24):
        the router asks for one row past its cap so it can report
        truncation honestly instead of transferring O(library)
        excerpts (bench dummy, 20,000 pads: 20,000 rows / 30.9 MB
        JSON before, 1,001 rows after).
        """
        content = func.coalesce(PadStore.data.op("->>")("content"), "")
        computed = PadStore.preview_computed.is_(True)
        structured = case(
            (
                or_(PadStore.pad_type.is_(None), PadStore.pad_type != "document"),
                PadStore.data,
            ),
            else_=None,
        )
        # PostgreSQL ARE regex dialect: \y is the word boundary
        # (\b would be a backspace), (?i) is case-insensitive. These
        # fallback expressions must stay byte-identical to the
        # trigger's (database/models/pad_model.py).
        stmt = (
            select(
                PadStore.id,
                PadStore.pad_type,
                case(
                    (computed, PadStore.preview_prefix),
                    else_=func.left(func.ltrim(content, " \t\n\r"), 1200),
                ).label("content_prefix"),
                case(
                    (computed, PadStore.preview_image_md),
                    else_=func.substring(
                        content, r"!\[[^\]]*\]\(\s*<?([^)>\s]+)"
                    ),
                ).label("markdown_image"),
                case(
                    (computed, PadStore.preview_image_html),
                    else_=func.substring(
                        content, r"(?i)<img\y[^>]*\ysrc=[\"']([^\"']+)"
                    ),
                ).label("html_image"),
                structured.label("structured_data"),
                # Derived covers (2026-12-19): a relative page-image
                # ref is rendered from the https PDF source, so the
                # previews router needs the source URL (never shipped
                # to the client as a cover, see services.pad_cover).
                PadStore.source_url,
            )
            .where(
                self.readable_filter(user_id, workspace_id),
                not_sync_block_condition(),
            )
            .order_by(PadStore.created_at)
        )
        if pad_ids is not None:
            stmt = stmt.where(PadStore.id.in_(pad_ids))
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = (await self.session.execute(stmt)).mappings().all()
        return [dict(row) for row in rows]

    async def list_accessible_empty_pad_ids(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
        limit: Optional[int] = None,
    ) -> Tuple[List[UUID], bool]:
        """Ids of every readable pad whose dashboard card is empty.

        The dashboard needs this globally (the empty/ready status
        filter and the resume row pick from the whole library) even
        though card excerpts are now fetched per rendered page, so it
        travels as a bare id list — a few dozen bytes per empty pad
        instead of every excerpt. The definition is exactly the one
        the previews router applies per row: a document whose
        materialized excerpt is whitespace-only (Python ``str.strip``
        semantics, hence the full Unicode whitespace class below),
        a non-document whose structured summary is ``None``.
        Documents are decided in SQL so no excerpt leaves the
        database; non-document ``data`` is streamed in keyset
        batches and the scan stops as soon as ``limit`` empties are
        proven (2026-12-24: the response used to be O(empty pads)
        and loaded every non-document's data at once). Returns
        ``(ids, truncated)``: at most ``limit`` oldest empties,
        ``truncated`` True when at least one more exists. Without
        ``limit`` the legacy full list is returned, truncated False.
        """
        content = func.coalesce(PadStore.data.op("->>")("content"), "")
        computed = PadStore.preview_computed.is_(True)
        prefix = case(
            (computed, PadStore.preview_prefix),
            else_=func.left(func.ltrim(content, " \t\n\r"), 1200),
        )
        # Every character Python's str.strip() removes: \s covers
        # space/tab/newline/CR/FF/VT in PostgreSQL ARE; the rest of
        # the Unicode whitespace set is spelled out.
        whitespace_only = (
            "^[\\s\u001c-\u001f\u0085\u00a0\u1680"
            "\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*$"
        )
        cap = None if limit is None else limit + 1
        doc_stmt = (
            select(PadStore.id, PadStore.created_at)
            .where(
                self.readable_filter(user_id, workspace_id),
                PadStore.pad_type == "document",
                func.coalesce(prefix, "").op("~")(whitespace_only),
            )
            .order_by(PadStore.created_at, PadStore.id)
        )
        if cap is not None:
            doc_stmt = doc_stmt.limit(cap)
        found = [
            (row.created_at, row.id)
            for row in (await self.session.execute(doc_stmt)).all()
        ]
        # Structured pads: keyset batches, stop once cap empties are
        # proven in total; memory stays one batch whatever the size.
        batch = 500
        cursor = None
        structured_found = 0
        while cap is None or len(found) + structured_found < cap:
            stmt = (
                select(
                    PadStore.id,
                    PadStore.pad_type,
                    PadStore.data,
                    PadStore.created_at,
                )
                .where(
                    self.readable_filter(user_id, workspace_id),
                    or_(PadStore.pad_type.is_(None), PadStore.pad_type != "document"),
                    not_sync_block_condition(),
                )
                .order_by(PadStore.created_at, PadStore.id)
                .limit(batch)
            )
            if cursor is not None:
                stmt = stmt.where(
                    tuple_(PadStore.created_at, PadStore.id) > tuple_(*cursor)
                )
            rows = (await self.session.execute(stmt)).all()
            if not rows:
                break
            cursor = (rows[-1].created_at, rows[-1].id)
            for row in rows:
                data = row.data if isinstance(row.data, dict) else {}
                if build_pad_summary(row.pad_type or "canvas", data) is None:
                    found.append((row.created_at, row.id))
                    structured_found += 1
                    if cap is not None and len(found) >= cap:
                        break
            if len(rows) < batch:
                break
        found.sort(key=lambda item: (item[0], str(item[1])))
        if limit is not None and len(found) > limit:
            return [pad_id for _c, pad_id in found[:limit]], True
        return [pad_id for _c, pad_id in found], False

    async def list_accessible_graph_rows(
        self,
        user_id: Optional[UUID],
        *,
        workspace_id: Optional[UUID] = None,
        limit: Optional[int] = None,
        theme: Optional[Tuple[str, str]] = None,
    ) -> List[dict]:
        """Graph/backlinks projection: metadata + wikilink targets.

        One small row per readable pad (id, display_name, pad_type,
        is_scratch, created_at, tags, wikilinks), in the legacy
        created_at order, through the same readable_filter boundary
        as the pad list. The wikilink targets come from the column
        materialized by the pads_wikilinks_refresh trigger
        (migration f87c0ffee010); graph and backlinks used to load
        the full ``data`` of every readable pad for this (measured
        2026-12-19: 5,317 pads, 1.37 G content characters, ~6.4 s of
        detoast alone, for 6 wikilinks; this projection is ~11 ms of
        SQL at that scale).

        Rows never materialized (wikilinks_computed=false:
        pre-migration row, trigger-less bootstrap) fall back to the
        exact legacy Python extraction, but only their own ``data``
        is fetched, so results are identical either way.
        """
        stmt = select(
            PadStore.id,
            PadStore.display_name,
            PadStore.pad_type,
            PadStore.is_scratch,
            PadStore.created_at,
            PadStore.tags,
            PadStore.wikilinks,
            PadStore.wikilinks_computed,
            PadStore.content_terms,
        )
        if theme is not None and user_id is not None:
            # Theme drill-down (#343 tranche 3): the pads of one theme,
            # probed in SQL on the materialised tag/term arrays (GIN,
            # migration f94c0ffee017) -- never by loading the library
            # and filtering in Python. The readable boundary is the
            # branch union (same set as readable_filter, as the
            # dashboard summary relies on): the OR form seq-scans with
            # per-row EXISTS subplans (~400 ms at 100k pads measured),
            # the union join probes (~75 ms).
            kind, label = theme
            column = PadStore.tags if kind == "tag" else PadStore.content_terms
            readable_ids = self._readable_ids_union(
                user_id,
                [PadStore.workspace_id == workspace_id]
                if workspace_id is not None else [],
            )
            stmt = (
                stmt.join(readable_ids, readable_ids.c.id == PadStore.id)
                .where(label == any_(column))
            )
        else:
            stmt = stmt.where(self.readable_filter(user_id, workspace_id))
            if theme is not None:
                kind, label = theme
                column = (
                    PadStore.tags if kind == "tag" else PadStore.content_terms
                )
                stmt = stmt.where(label == any_(column))
        stmt = stmt.where(not_sync_block_condition())
        stmt = stmt.order_by(PadStore.created_at, PadStore.id)
        if limit is not None:
            # Bounded graph (scale lot 2026-12-19): the caller asks
            # for limit+1 rows to detect truncation; a whole-library
            # graph is O(n) payload and O(n^2) semantic edges.
            stmt = stmt.limit(limit)
        rows = [dict(row) for row in (await self.session.execute(stmt)).mappings().all()]
        uncomputed = [
            row for row in rows
            if not row["wikilinks_computed"] and row["pad_type"] == "document"
        ]
        extracted: dict = {}
        if uncomputed:
            wikilink_re = re.compile(r"\[\[([^\]]+)\]\]")
            data_rows = (await self.session.execute(
                select(PadStore.id, PadStore.data).where(
                    PadStore.id.in_([row["id"] for row in uncomputed])
                )
            )).all()
            for pad_id, data in data_rows:
                content = data.get("content") if isinstance(data, dict) else None
                extracted[pad_id] = (
                    wikilink_re.findall(content)
                    if isinstance(content, str) else []
                )
        for row in rows:
            if row.pop("wikilinks_computed"):
                row["wikilinks"] = list(row["wikilinks"] or [])
            else:
                row["wikilinks"] = extracted.get(row["id"], [])
        return rows

    async def list_owner_folder_graph_rows(
        self,
        owner_id: UUID,
        folder: str,
        *,
        limit: Optional[int] = None,
    ) -> List[dict]:
        """Graph projection for one of ``owner_id``'s own folders (#498).

        Strictly ``owner_id`` + exact ``folder`` name: folder names are
        not globally unique (two different owners can each have a
        folder literally named "Cuisine"), so this never widens to
        another owner's same-named folder, nor to a pad merely shared
        into this folder by someone else. The per-folder concept
        opt-in is an owner-only personal setting in this lot (#498):
        a folder's members do not yet see its concept layer, and
        existence/opt-in/concepts are never readable through anyone
        else's id. Same row shape and wikilink-fallback as
        ``list_accessible_graph_rows``, so both feed the same node
        builder. ``limit`` bounds the row count independent of the
        folder's size; the caller asks for ``limit + 1`` to detect
        truncation honestly without a second COUNT query.
        """
        stmt = (
            select(
                PadStore.id,
                PadStore.display_name,
                PadStore.pad_type,
                PadStore.is_scratch,
                PadStore.created_at,
                PadStore.tags,
                PadStore.wikilinks,
                PadStore.wikilinks_computed,
                PadStore.content_terms,
            )
            .where(
                PadStore.owner_id == owner_id,
                PadStore.folder == folder,
                PadStore.deleted_at.is_(None),
            )
            .where(not_sync_block_condition())
            .order_by(PadStore.created_at, PadStore.id)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = [dict(row) for row in (await self.session.execute(stmt)).mappings().all()]
        uncomputed = [
            row for row in rows
            if not row["wikilinks_computed"] and row["pad_type"] == "document"
        ]
        extracted: dict = {}
        if uncomputed:
            wikilink_re = re.compile(r"\[\[([^\]]+)\]\]")
            data_rows = (await self.session.execute(
                select(PadStore.id, PadStore.data).where(
                    PadStore.id.in_([row["id"] for row in uncomputed])
                )
            )).all()
            for pad_id, data in data_rows:
                content = data.get("content") if isinstance(data, dict) else None
                extracted[pad_id] = (
                    wikilink_re.findall(content)
                    if isinstance(content, str) else []
                )
        for row in rows:
            if row.pop("wikilinks_computed"):
                row["wikilinks"] = list(row["wikilinks"] or [])
            else:
                row["wikilinks"] = extracted.get(row["id"], [])
        return rows

    async def graph_theme_overview(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
        cap: int = 48,
    ) -> dict:
        """Themes-first graph level (#343 tranche 3), aggregated in SQL.

        For libraries past the node cap the graph opens on themes:
        exact per-pad counts per shared tag and per materialised
        content term, ranked and capped, plus the readable total and
        the pads carrying neither. Only the aggregated columns cross
        the wire (<= 256 candidate rows per kind, <= ``cap`` themes
        out), so the initial payload and server memory stay bounded
        however large the library grows; pad content is never read
        (tags/content_terms are materialised at write/index time).
        The readable boundary is the same grant branches the
        dashboard summary uses, so an unreadable pad contributes to
        no count.

        One statement, one evaluation of the readable set (#343,
        2026-12-25): the branches are partitioned by priority (each
        branch excludes the earlier ones), so their UNION ALL is
        exactly the readable set with no dedup hash and no join back
        to pads -- the previous shape paid that union+join three
        times (totals, tags, terms), ~0.47 s at 100k synthetic pads.
        The partitioned rows are materialised once and aggregated
        three ways in the same statement. Results are identical
        (same counts, same top-256 per kind, same order); the time
        stays proportional to the readable library -- the exact
        term aggregation over <= 16 terms per pad is the floor --
        so a truly bounded time would need incremental
        materialisation or a cache, with the staleness semantics
        that implies. Measured on the isolated 100k dummy bench:
        ~0.47 s -> ~0.30 s (repetitive vocabulary), ~0.64 s ->
        ~0.47 s (50k-term vocabulary, near-distinct arrays).
        """
        cap = max(1, min(cap, 96))
        base = self._readable_theme_base(
            user_id,
            [not_sync_block_condition()]
            + ([PadStore.workspace_id == workspace_id]
               if workspace_id is not None else []),
        )

        def _empty(column):
            return or_(column.is_(None), func.cardinality(column) == 0)

        totals = select(
            func.count().label("total"),
            func.count().filter(
                and_(_empty(base.c.tags), _empty(base.c.content_terms))
            ).label("unthemed"),
        ).select_from(base).cte("graph_theme_totals")

        def _counts(kind, column):
            # count(*), not count(distinct pad): tags are deduplicated
            # at every write path and content_terms are a per-pad set
            # by construction, so one unnested row is one pad. The
            # distinct variant measured 3.3 s vs 0.11 s at 100k pads
            # (it defeats parallel hash aggregation).
            return (
                select(
                    literal(kind).label("kind"),
                    func.unnest(column).label("label"),
                    func.count().label("count"),
                )
                .select_from(base)
                .group_by("label")
                .having(func.count() >= 3)
            )

        counts = union_all(
            _counts("tag", base.c.tags),
            _counts("term", base.c.content_terms),
        ).subquery()
        ranked = select(
            counts.c.kind,
            counts.c.label,
            counts.c.count,
            func.row_number().over(
                partition_by=counts.c.kind,
                order_by=(counts.c.count.desc(), counts.c.label.asc()),
            ).label("rn"),
        ).select_from(counts).subquery()
        # LEFT JOIN keeps the totals row when no theme reaches 3.
        rows = (await self.session.execute(
            select(
                totals.c.total,
                totals.c.unthemed,
                ranked.c.kind,
                ranked.c.label,
                ranked.c.count,
            )
            .select_from(totals.outerjoin(ranked, ranked.c.rn <= 256))
            .order_by(ranked.c.kind, ranked.c.count.desc(), ranked.c.label)
        )).all()
        total = int(rows[0].total)
        tag_counts = [
            (row.label, int(row.count)) for row in rows if row.kind == "tag"
        ]
        term_counts = [
            (row.label, int(row.count)) for row in rows if row.kind == "term"
        ]
        return {
            "total": total,
            "unthemed": int(rows[0].unthemed),
            "themes": rank_graph_themes(tag_counts, term_counts, total, cap),
        }

    async def graph_theme_counts(
        self,
        user_id: UUID,
        themes,
        *,
        workspace_id: Optional[UUID] = None,
    ) -> dict:
        """Exact readable counts for a bounded list of themes (#343).

        ``themes`` is an iterable of ``(kind, label)`` pairs -- the
        caller's pinned themes, at most 24 by construction. Each
        count is one GIN probe on the materialised tags/content_terms
        arrays joined to the readable branch union (the drill-down
        shape), so cost is bounded by the pin cap, never by the
        library, and an unreadable pad contributes to no count. A
        theme nobody readable carries any more counts 0: the caller
        reports it as unavailable instead of inventing a count.
        """
        counts = {}
        for kind, label in themes:
            column = PadStore.tags if kind == "tag" else PadStore.content_terms
            readable_ids = self._readable_ids_union(
                user_id,
                [not_sync_block_condition()]
                + ([PadStore.workspace_id == workspace_id]
                   if workspace_id is not None else []),
            )
            stmt = (
                select(func.count())
                .select_from(PadStore)
                .join(readable_ids, readable_ids.c.id == PadStore.id)
                .where(label == any_(column))
            )
            counts[(kind, label)] = int(
                (await self.session.execute(stmt)).scalar_one()
            )
        return counts

    async def get_readable_display_name(
        self, user_id: UUID, pad_id: UUID
    ) -> Optional[str]:
        """Display name of one readable pad, or None (404 upstream).

        Backlinks used to find the target inside the whole-library
        graph projection; this is the same readable boundary applied
        to a single id.
        """
        return (await self.session.execute(
            select(PadStore.display_name).where(
                self.readable_filter(user_id),
                PadStore.id == pad_id,
            )
        )).scalar_one_or_none()

    async def list_backlink_candidate_rows(
        self, user_id: UUID, pad_id: UUID, target_name: str, *, after=None, batch_size=None
    ) -> List[dict]:
        """Document pads that could link to ``target_name`` (lowercased).

        Backlinks are fetched on every document open, and the legacy
        path shipped one graph row (tags and content_terms included)
        per readable pad for the router to scan in Python: transfer
        and scan proportional to the library, however few pads link
        here. Candidates are now prefiltered in SQL on a safe
        fragment of the target name occurring in the materialized
        wikilink groups (see ``backlink_fragment``), so only pads
        whose groups mention that fragment cross the wire; the
        router's exact legacy pattern stays the authority on them.
        Rows never materialized (wikilinks_computed=false) are always
        candidates and their groups are extracted from ``data``
        exactly as the graph projection did. A name with no safe
        fragment keeps every readable document as candidate, but on
        this narrow projection only (no tags/content_terms).
        Order is the graph projection's (created_at, id).
        """
        fragment = backlink_fragment(target_name)
        stmt = (
            select(
                PadStore.id,
                PadStore.created_at,
                PadStore.display_name,
                PadStore.pad_type,
                PadStore.wikilinks,
                PadStore.wikilinks_computed,
            )
            .where(
                self.readable_filter(user_id),
                PadStore.id != pad_id,
                PadStore.pad_type == "document",
            )
            .order_by(PadStore.created_at, PadStore.id)
        )
        if after:
            stmt = stmt.where(tuple_(PadStore.created_at, PadStore.id) > tuple_(*after))
        if batch_size:
            stmt = stmt.limit(batch_size)
        if fragment is not None:
            # array_to_string joins the groups; a fragment spanning
            # the separator can only add a false candidate, which the
            # exact Python verification then drops.
            groups_text = func.lower(
                func.array_to_string(PadStore.wikilinks, "\x01")
            )
            stmt = stmt.where(or_(
                PadStore.wikilinks_computed.is_(False),
                groups_text.like(like_pattern(fragment), escape="\\"),
            ))
        rows = [dict(row) for row in (await self.session.execute(stmt)).mappings().all()]
        uncomputed = [row for row in rows if not row["wikilinks_computed"]]
        extracted: dict = {}
        if uncomputed:
            wikilink_re = re.compile(r"\[\[([^\]]+)\]\]")
            data_rows = (await self.session.execute(
                select(PadStore.id, PadStore.data).where(
                    PadStore.id.in_([row["id"] for row in uncomputed])
                )
            )).all()
            for row_id, data in data_rows:
                content = data.get("content") if isinstance(data, dict) else None
                extracted[row_id] = (
                    wikilink_re.findall(content)
                    if isinstance(content, str) else []
                )
        for row in rows:
            if row.pop("wikilinks_computed"):
                row["wikilinks"] = list(row["wikilinks"] or [])
            else:
                row["wikilinks"] = extracted.get(row["id"], [])
        return rows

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


    # ── Bounded library pages (boot paginé, 2026-12-20) ──────────
    # The dashboard, sidebar and Cmd+K no longer receive the whole
    # library at boot: they page through list_pads_page and read
    # counters from library_summary. Every response below is
    # O(page) or O(distinct folders/tags, capped), never O(pads).

    @staticmethod
    def _empty_pad_condition():
        """SQL form of "dashboard card is empty".

        Must agree with the previews router: a document whose
        materialized excerpt is whitespace-only, a non-document
        whose structured summary (services.pad_preview) is None.
        Documents read the materialized preview_prefix (legacy
        rows fall back to the content expression, as previews do);
        structured types probe ``data`` with jsonpath existence,
        which never detoasts document bodies. Unknown types are
        empty, exactly as build_pad_summary returns None for them.
        """
        whitespace_only = (
            "^[\\s\\u001c-\\u001f\\u0085\\u00a0\\u1680"
            "\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]*$"
        )
        content = func.coalesce(PadStore.data.op("->>")("content"), "")
        prefix = case(
            (PadStore.preview_computed.is_(True), PadStore.preview_prefix),
            else_=func.left(func.ltrim(content, " \t\n\r"), 1200),
        )
        doc_empty = func.coalesce(prefix, "").op("~")(whitespace_only)

        def jsonpath_exists(path: str):
            return PadStore.data.op("@?")(cast(path, JSONPATH))

        latex_source = func.coalesce(
            PadStore.data.op("->>")("source"),
            PadStore.data.op("->>")("content"),
            "",
        )
        latex_body = func.regexp_replace(
            latex_source, r"(?m)^[[:space:]]*\\documentclass.*$", ""
        )
        return case(
            (PadStore.pad_type == "document", doc_empty),
            (PadStore.pad_type == "kanban",
             not_(jsonpath_exists("$.columns[*].cards[*]"))),
            (PadStore.pad_type == "gantt",
             not_(jsonpath_exists(r'$.tasks[*] ? (@.name like_regex "\\S")'))),
            (PadStore.pad_type == "latex", not_(latex_body.op("~")(r"\S"))),
            (PadStore.pad_type == "database",
             not_(jsonpath_exists("$.rows[*]"))),
            (or_(PadStore.pad_type.is_(None), PadStore.pad_type == "canvas"),
             not_(jsonpath_exists(
                 '$.elements[*] ? (@.type() == "object" && '
                 '(!exists(@.isDeleted) || @.isDeleted != true))'
             ))),
            else_=True,
        )

    @staticmethod
    def _page_sort(sort: str):
        """(key expressions, directions) for a library page sort.

        Directions are "asc"/"desc" per key; the last key is always
        the pad id so the order is total and keyset paging is exact.
        """
        name = func.lower(func.coalesce(PadStore.display_name, ""))
        sorts = {
            "updated": ([PadStore.updated_at, PadStore.id], ["desc", "desc"]),
            "created": ([PadStore.created_at, PadStore.id], ["desc", "desc"]),
            "name": ([name, PadStore.id], ["asc", "asc"]),
            "type": (
                [func.coalesce(PadStore.pad_type, "canvas"), PadStore.updated_at, PadStore.id],
                ["asc", "desc", "desc"],
            ),
            # Sidebar order: the scratch pad floats first, then recency.
            "sidebar": (
                [case((PadStore.is_scratch.is_(True), 1), else_=0), PadStore.updated_at, PadStore.id],
                ["desc", "desc", "desc"],
            ),
        }
        if sort not in sorts:
            raise ValueError(f"Unknown pad page sort: {sort}")
        return sorts[sort]

    @staticmethod
    def _keyset_condition(keys, directions, values):
        """Rows strictly after the cursor row, lexicographically."""
        clauses = []
        for i, (key, direction, value) in enumerate(
            zip(keys, directions, values)
        ):
            equals = [keys[j] == values[j] for j in range(i)]
            after = key > value if direction == "asc" else key < value
            clauses.append(and_(*equals, after) if equals else after)
        return or_(*clauses)

    @staticmethod
    def _cursor_values(sort: str, row) -> list:
        if sort == "updated":
            return [row.updated_at, row.id]
        if sort == "created":
            return [row.created_at, row.id]
        if sort == "name":
            return [(row.display_name or "").lower(), row.id]
        if sort == "type":
            return [row.pad_type or "canvas", row.updated_at, row.id]
        return [1 if row.is_scratch else 0, row.updated_at, row.id]

    @staticmethod
    def _encode_cursor(sort: str, values: list) -> str:
        import base64
        import json as _json

        def encode(value):
            if isinstance(value, datetime):
                return value.isoformat()
            return str(value)

        payload = _json.dumps(
            {"s": sort, "v": [encode(v) for v in values]},
            separators=(",", ":"),
        ).encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=")

    @staticmethod
    def decode_cursor(sort: str, cursor: str) -> list:
        """Parse an opaque page cursor (legacy ``ts|id`` accepted)."""
        import base64
        import json as _json

        if "|" in cursor and sort in ("updated", "created"):
            ts, _, pid = cursor.partition("|")
            return [datetime.fromisoformat(ts), UUID(pid)]
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = _json.loads(base64.urlsafe_b64decode(padded.encode()))
        if payload.get("s") != sort:
            raise ValueError("Cursor does not match the requested sort")
        raw = payload["v"]
        if sort in ("updated", "created"):
            return [datetime.fromisoformat(raw[0]), UUID(raw[1])]
        if sort == "name":
            return [str(raw[0]), UUID(raw[1])]
        if sort == "type":
            return [str(raw[0]), datetime.fromisoformat(raw[1]), UUID(raw[2])]
        return [1 if raw[0] in (True, "True", "true", 1, "1") else 0, datetime.fromisoformat(raw[1]), UUID(raw[2])]

    def _page_filters(
        self,
        *,
        workspace_id=None,
        folder=None,
        pad_type=None,
        tag=None,
        tags=None,
        tags_match="any",
        status=None,
        title_query=None,
        title_exact=None,
        pad_ids=None,
        verification=None,
    ) -> list:
        conditions = []
        if workspace_id is not None:
            conditions.append(PadStore.workspace_id == workspace_id)
        if folder == "__none":
            conditions.append(or_(
                PadStore.folder.is_(None), PadStore.folder == "",
            ))
        elif folder is not None:
            conditions.append(PadStore.folder == folder)
        if pad_type is not None:
            conditions.append(PadStore.pad_type == pad_type)
        else:
            conditions.append(not_sync_block_condition())
        if tag is not None:
            conditions.append(PadStore.tags.any(tag))
        if tags:
            if tags_match not in ("any", "all"):
                raise ValueError("tags_match must be 'any' or 'all'")
            # #491: any = at least one of the listed tags, all = every
            # one of them. Both evaluate on the materialised tags
            # column (GIN-indexed), never in Python.
            if tags_match == "all":
                conditions.append(and_(*(PadStore.tags.any(t) for t in tags)))
            else:
                conditions.append(or_(*(PadStore.tags.any(t) for t in tags)))
        if status == "saved":
            conditions.append(PadStore.tags.any("read-later"))
        elif status == "empty":
            conditions.append(self._empty_pad_condition())
        elif status == "ready":
            conditions.append(not_(self._empty_pad_condition()))
        elif status is not None:
            raise ValueError(f"Unknown pad page status: {status}")
        if title_query:
            if title_query.strip():
                conditions.append(
                    func.pad_ws.fold_chunk_text(PadStore.display_name).like(
                        func.pad_ws.fold_chunk_text(like_pattern(title_query.strip())), escape="\\"
                    )
                )
        if title_exact is not None:
            conditions.append(
                func.lower(func.trim(PadStore.display_name))
                == title_exact.strip().lower()
            )
        if pad_ids is not None:
            conditions.append(PadStore.id.in_(pad_ids))
        if verification is not None:
            from application.pad_verification import verification_condition

            conditions.append(verification_condition(verification))
        return conditions

    @staticmethod
    def _readable_branch_specs(user_id: UUID) -> list:
        """Grant branches of the readable boundary, one per grant kind.

        Each branch is index-ordered on its own; the OR of them is
        not (seq-scan + sort at 100k pads). Page queries merge the
        branches in Python, aggregate queries UNION their ids.
        Returns ``(condition, join, predicate)`` per branch, in
        priority order: ``condition``/``join`` evaluate the branch
        from its own index, ``predicate`` is the same grant as a
        pad-level boolean (EXISTS form for the joined branches), so
        a later branch can exclude pads an earlier branch already
        covers and the branches partition the readable set exactly
        (``_readable_theme_base``). One definition per grant: the
        two forms are built from the same primitives here and must
        never drift apart.
        """
        now = datetime.now(timezone.utc)
        not_expired = lambda column: or_(column.is_(None), column > now)  # noqa: E731
        any_members = exists().where(PadMemberStore.pad_id == PadStore.id)
        owner = PadStore.owner_id == user_id
        public = PadStore.sharing_policy == "public"
        member_grant = and_(
            PadMemberStore.user_id == user_id,
            PadMemberStore.role.in_(
                ["owner", "admin", "editor", "commenter", "viewer"]
            ),
            not_expired(PadMemberStore.expires_at),
        )
        folder_grant = and_(
            FolderMemberStore.user_id == user_id,
            not_expired(FolderMemberStore.expires_at),
        )
        whitelist = and_(
            ~any_members,
            PadStore.sharing_policy == "whitelist",
            PadStore.whitelist.any(user_id),
        )
        return [
            (owner, None, owner),
            (public, None, public),
            (
                member_grant,
                (PadMemberStore, PadMemberStore.pad_id == PadStore.id),
                exists().where(
                    PadMemberStore.pad_id == PadStore.id, member_grant,
                ),
            ),
            (
                folder_grant,
                (
                    FolderMemberStore,
                    and_(
                        FolderMemberStore.owner_id == PadStore.owner_id,
                        FolderMemberStore.folder == PadStore.folder,
                    ),
                ),
                exists().where(
                    FolderMemberStore.owner_id == PadStore.owner_id,
                    FolderMemberStore.folder == PadStore.folder,
                    folder_grant,
                ),
            ),
            (whitelist, None, whitelist),
        ]

    def _readable_theme_base(self, user_id: UUID, filters: list):
        """Readable pads' (tags, content_terms), partitioned, once.

        The grant branches in priority order, each excluding the
        pads an earlier branch covers (NOT its pad-level
        predicate): disjoint by construction, union = the readable
        set, so UNION ALL needs no dedup and no join back to pads.
        Each branch yields a pad at most once (pad_members is
        unique per (pad, user), folder_members per (owner, folder,
        user)). Materialised so the totals/tags/terms aggregates
        of ``graph_theme_overview`` share one evaluation.
        """
        selects = []
        earlier = []
        for condition, join, predicate in self._readable_branch_specs(user_id):
            stmt = select(
                PadStore.tags.label("tags"),
                PadStore.content_terms.label("content_terms"),
            ).where(
                PadStore.deleted_at.is_(None),
                condition,
                *filters,
                *[not_(covered) for covered in earlier],
            )
            if join is not None:
                stmt = stmt.join(join[0], join[1])
            selects.append(stmt)
            earlier.append(predicate)
        return union_all(*selects).cte("graph_theme_base").prefix_with(
            "MATERIALIZED", dialect="postgresql",
        )

    def _readable_ids_union(self, user_id: UUID, filters: list):
        """Distinct readable pad ids as a UNION of the grant branches.

        The readable OR with EXISTS subplans costs ~240 ms for a
        plain COUNT at 100k pads; the branch UNION is index-only
        per branch (~50 ms, mostly the owner's own index scan).
        """
        selects = []
        for condition, join, _predicate in self._readable_branch_specs(user_id):
            stmt = select(PadStore.id).where(
                PadStore.deleted_at.is_(None), condition, *filters
            )
            if join is not None:
                stmt = stmt.join(join[0], join[1])
            selects.append(stmt)
        return union(*selects).subquery()

    async def list_pads_page(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
        folder: Optional[str] = None,
        pad_type: Optional[str] = None,
        tag: Optional[str] = None,
        tags: Optional[List[str]] = None,
        tags_match: str = "any",
        status: Optional[str] = None,
        title_query: Optional[str] = None,
        title_exact: Optional[str] = None,
        pad_ids: Optional[List[UUID]] = None,
        verification: Optional[str] = None,
        sort: str = "updated",
        cursor: Optional[list] = None,
        limit: int = 100,
        with_total: bool = False,
    ) -> dict:
        """One bounded page of pad summaries, keyset-paginated.

        Replacement for the whole-library /users/me transfer at
        boot (54.7 MB / 6.3 s measured on a 100,054-pad fixture,
        2026-12-20): at most ``limit`` (<=200) full summaries, an
        opaque next cursor, and -- only when ``with_total`` -- the
        filtered total from one aggregate query. Sorts and filters
        are the dashboard/sidebar ones (updated/created/name/type,
        folder incl. ``__none``, type, tag, saved/empty/ready,
        title substring/exact, explicit ids), all evaluated in SQL
        so no screen needs the library in memory to filter it.

        The readable OR (owner / public / member / folder grant /
        legacy whitelist) defeats the ordered composite index, so
        each grant branch runs as its own index-ordered query and
        the bounded rows merge in Python (scale lot 2026-12-19).
        A pad reachable through several branches is deduplicated;
        when duplicates eat the limit+1 probe row, the branch
        window doubles and refetches instead of reporting a false
        ``has_more=False``.
        """
        limit = max(1, min(limit, 200))
        keys, directions = self._page_sort(sort)
        filters = self._page_filters(
            workspace_id=workspace_id, folder=folder, pad_type=pad_type,
            tag=tag, tags=tags, tags_match=tags_match, status=status,
            title_query=title_query, title_exact=title_exact, pad_ids=pad_ids,
        )
        def branch(condition, window, join=None):
            stmt = (
                select(
                    PadStore.id,
                    PadStore.owner_id,
                    PadStore.display_name,
                    PadStore.created_at,
                    PadStore.updated_at,
                    PadStore.sharing_policy,
                    PadStore.theme,
                    PadStore.is_scratch,
                    PadStore.pad_type,
                    PadStore.tags,
                    PadStore.folder,
                    PadStore.thumbnail_url,
                    PadStore.source_url,
                    PadStore.source_type,
                    PadStore.source_author,
                    PadStore.source_transform,
                    PadStore.ingested_at,
                    PadStore.created_via,
                    PadStore.verified_by_name,
                    PadStore.verified_at,
                    PadStore.verification_expires_at,
                    PadStore.verified_version_id,
                    PadStore.verification_stale_at,
                    PadStore.workspace_id,
                )
                .where(PadStore.deleted_at.is_(None), condition, *filters)
                .order_by(*[
                    key.asc() if direction == "asc" else key.desc()
                    for key, direction in zip(keys, directions)
                ])
                .limit(window)
            )
            if join is not None:
                stmt = stmt.join(join[0], join[1])
            if cursor is not None:
                stmt = stmt.where(
                    self._keyset_condition(keys, directions, cursor)
                )
            return stmt

        branch_specs = self._readable_branch_specs(user_id)

        def row_key(row):
            values = self._cursor_values(sort, row)
            # Python-side merge order must match the SQL order:
            # normalize each key so a single ascending tuple sort
            # reproduces the mixed directions.
            normalized = []
            for value, direction in zip(values, directions):
                if isinstance(value, datetime):
                    stamp = value.timestamp()
                    normalized.append(-stamp if direction == "desc" else stamp)
                elif isinstance(value, bool):
                    normalized.append(0 if value else 1)
                elif isinstance(value, UUID):
                    normalized.append(
                        _DescendingStr(str(value))
                        if direction == "desc" else str(value)
                    )
                else:
                    normalized.append(
                        _DescendingStr(str(value))
                        if direction == "desc" else str(value)
                    )
            return tuple(normalized)

        window = limit + 1
        while True:
            by_id: dict = {}
            branch_full = False
            for condition, join, _predicate in branch_specs:
                rows = (
                    await self.session.execute(branch(condition, window, join))
                ).all()
                if len(rows) >= window:
                    branch_full = True
                for row in rows:
                    by_id[row.id] = row
            merged = sorted(by_id.values(), key=row_key)
            # Enough distinct rows to decide has_more, or every
            # branch is exhausted: done. Otherwise duplicates ate
            # the probe row -- widen the window and refetch.
            if len(merged) > limit or not branch_full or window >= 6400:
                break
            window *= 2

        has_more = len(merged) > limit
        page = merged[:limit]
        # Null provenance/theme fields are omitted, not shipped as
        # explicit nulls on every row: at 200 rows they were ~40%
        # of the page. The frontend mapping treats absent as none,
        # exactly as it treated null.
        items = [
            {k: v for k, v in serialize_pad(row).items() if v is not None}
            for row in page
        ]
        next_cursor = None
        if has_more and page:
            next_cursor = self._encode_cursor(
                sort, self._cursor_values(sort, page[-1])
            )
        result = {"items": items, "next_cursor": next_cursor, "has_more": has_more}
        if with_total:
            total_stmt = select(func.count()).select_from(
                self._readable_ids_union(user_id, filters)
            )
            result["total"] = int(
                (await self.session.execute(total_stmt)).scalar_one()
            )
        return result

    async def library_summary(
        self,
        user_id: UUID,
        *,
        workspace_id: Optional[UUID] = None,
        cap: int = 1000,
    ) -> dict:
        """Counters for the dashboard/sidebar chrome, aggregated in SQL.

        Total, per-folder counts (``folder: null`` is the root),
        per-tag counts and the saved (read-later) count, over the
        exact readable boundary. Folder/tag lists are capped at
        ``cap`` entries with an honest ``truncated`` flag: the
        response is O(distinct folders/tags), never O(pads), so
        boot stays bounded however large the library grows.
        """
        cap = max(1, min(cap, 1000))
        readable_ids = self._readable_ids_union(
            user_id,
            [not_sync_block_condition()]
            + ([PadStore.workspace_id == workspace_id]
               if workspace_id is not None else []),
        )
        # Only the aggregated columns: selecting the entity would
        # drag ``data`` through the subquery for a counter.
        base = select(PadStore.id, PadStore.folder, PadStore.tags).join(
            readable_ids, readable_ids.c.id == PadStore.id
        ).subquery()

        totals = (await self.session.execute(
            select(
                func.count().label("total"),
                func.count().filter(
                    base.c.tags.any("read-later")
                ).label("saved"),
            ).select_from(base)
        )).one()

        folder_rows = (await self.session.execute(
            select(
                case(
                    (or_(base.c.folder.is_(None), base.c.folder == ""), None),
                    else_=base.c.folder,
                ).label("folder"),
                func.count().label("count"),
            )
            .select_from(base)
            .group_by("folder")
            .order_by(func.lower(case(
                (or_(base.c.folder.is_(None), base.c.folder == ""), None),
                else_=base.c.folder,
            )).asc().nulls_last())
            .limit(cap + 1)
        )).all()

        tag_value = func.unnest(base.c.tags).label("tag")
        tag_rows = (await self.session.execute(
            select(tag_value, func.count().label("count"))
            .select_from(base)
            .group_by("tag")
            .order_by(func.count().desc(), func.lower(tag_value).asc())
            .limit(cap + 1)
        )).all()

        return {
            "total": int(totals.total),
            "saved_count": int(totals.saved),
            "folders": [
                {"folder": row.folder, "count": int(row.count)}
                for row in folder_rows[:cap]
            ],
            "folders_truncated": len(folder_rows) > cap,
            "tags": [
                {"tag": row.tag, "count": int(row.count)}
                for row in tag_rows[:cap]
            ],
            "tags_truncated": len(tag_rows) > cap,
        }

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
        then ``authorize_many`` applies the exact override/expiry/public
        rules to every candidate in a constant number of queries.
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
            # Picker rows are id/title/folder/updated_at only; do not
            # load candidate pad bodies (OOM audit 2026-12-19).
            .options(
                defer(PadStore.data), defer(PadStore.preview_prefix),
                defer(PadStore.wikilinks),
            )
        )
        stores = list((await self.session.execute(stmt)).scalars().all())
        # One batched authorization pass over the candidates (constant
        # SELECT count) instead of up to three queries per candidate.
        allowed = await authorize_many(
            self.session, principal, stores, PadAction.WRITE
        )
        destinations = []
        for store, may_write in zip(stores, allowed):
            if not may_write:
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

    async def search(
        self,
        user_id: UUID,
        query: str,
        limit: int = 50,
        workspace_id: Optional[UUID] = None,
        verification: Optional[str] = None,
    ) -> List[SearchResultDict]:
        """Substring search, results identical to the legacy full scan.

        Ordering (created_at, then id for ties), the `limit` cut and
        match_pad() verification are unchanged in every path below;
        only candidate generation differs. Unsafe queries (see
        services.pad_search.prefilter_safe) take the bounded path
        (_search_unsafe): search_text fragment prefilter, batched
        verification off the event loop, never a full-library load.

        History, measured on the real 5,320-pad / 1.39 GB library
        (aggregate timings only): loading every pad into Python took
        6.9-8.5 s. The pg_trgm expression index (f75c0ffee008) made
        distinctive terms probe in 20-90 ms and absent terms in
        ~15 ms, but a common word still rechecked every trigram
        candidate by extracting + lowering its JSONB content:
        'projet' (1,222 candidates, 91 matches, first match at rank
        1,481 in result order) took ~2.7 s and 'document' (4,117
        candidates, 3,591 matches, 100th match at rank 204) took
        ~6.5-6.9 s, while both bitmap index scans take <10 ms and
        ordering is a few ms. Neither pure strategy wins: candidate
        enumeration wastes the recheck on matches past the limit,
        an ordered scan detoasts the whole library when matches are
        deep ('projet').

        Current path (f90c0ffee013): the search text is materialized
        in the lz4 `search_text` column, so a candidate recheck
        detoasts that column instead of the JSONB content. The
        candidate probe runs under SEARCH_PROBE_TIMEOUT_MS; on
        timeout (dense trigram candidate set) exact substring
        candidates are enumerated by a parallel strpos scan over
        the readable pads' search_text, ordered in Python from the
        readable id list, and verified in batches as before.
        Unmaterialized rows (search_text NULL anywhere) keep the
        legacy expression prefilter, streamed in keyset batches
        (_search_legacy) so transferred ids stay bounded there too.
        """
        query = query.strip().lower()
        if len(query) < 2 or limit < 1:
            return []
        if not prefilter_safe(query):
            async with _search_unsafe_semaphore:
                return await self._search_unsafe(
                    user_id, query, limit, workspace_id, verification
                )

        readable = and_(
            self._readable_with_verification(
                user_id, workspace_id, verification
            ),
            not_sync_block_condition(),
        )
        if await self._search_text_materialized():
            return await self._search_materialized(
                readable, query, limit
            )
        return await self._search_legacy(readable, query, limit)

    @staticmethod
    def _search_like(query, search_column, name_column):
        """Keep indexed LIKE candidates bounded, verify the full term in match_pad."""
        term = fold(query)
        patterns = accent_like_patterns(term, cap=32)
        if patterns is None:
            # Even a vowel-heavy word can have an inexpensive indexed trigram.
            windows = (accent_like_patterns(term[i:i + 3], cap=32)
                       for i in range(len(term) - 2))
            patterns = min((w for w in windows if w), key=len, default=None)
        content = (or_(*(search_column.like(p, escape="\\") for p in patterns))
                   if patterns else search_column.op("~")(accent_regex(term)))
        return or_(content, func.lower(name_column).op("~")(accent_regex(term)))

    async def _search_text_materialized(self) -> bool:
        """True when every pad carries the materialized search text.

        One NULL anywhere forces the legacy expression path: a
        per-row fallback condition would still recheck the
        expression over every trigram candidate, defeating the
        column. The partial index ix_pads_search_text_null keeps
        this check index-only and instant once backfilled.
        PostgreSQL only (the trigger and the statement timeout are
        PostgreSQL features); SQLite harnesses keep the legacy path.
        """
        bind = self.session.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            return False
        row = await self.session.execute(
            select(PadStore.id)
            .where(PadStore.search_text.is_(None))
            .limit(1)
        )
        return row.first() is None

    async def _search_materialized(self, readable, query, limit):
        like = self._search_like(
            query, PadStore.search_text, PadStore.display_name
        )
        # Bounded probe (scale lot 2026-12-19): fetching every
        # candidate id is O(matches) transfer. One row past the cap
        # proves the term is dense, and the keyset dense path then
        # walks batches instead of materialising the match set.
        probe = (
            select(PadStore.id)
            .where(readable, like)
            .limit(SEARCH_PROBE_MAX_CANDIDATES + 1)
        )
        rows = await execute_rows_with_timeout(
            self.session, probe, SEARCH_PROBE_TIMEOUT_MS
        )
        if rows is not None and len(rows) <= SEARCH_PROBE_MAX_CANDIDATES:
            return await self._verify_ordered_candidate_ids(
                readable, [row[0] for row in rows], query, limit
            )
        return await self._search_dense(readable, query, limit)

    async def _search_legacy(self, readable, query, limit):
        """Safe query, unmaterialized search_text: expression prefilter.

        Same candidate condition as the historical legacy path
        (search_text_expression() or title contains the query, the
        trigram-indexed superset match_pad verifies), but candidates
        stream in (created_at, id) keyset batches instead of the
        whole candidate id list crossing to Python twice (once
        unordered, once ordered through an IN list that 500'd past
        32,767 candidates). Ordering, match_pad() verification and
        the limit cut are unchanged.
        """
        like = self._search_like(
            query, search_text_expression(), PadStore.display_name
        )
        return await self._search_keyset(
            readable, like, query, limit,
            candidate_batch_size=SEARCH_LEGACY_CANDIDATE_BATCH_SIZE,
        )

    async def _search_keyset(
        self, readable, condition, query, limit, *,
        candidate_batch_size, verify_batch_size=None, off_loop=False,
    ):
        """Stream candidate ids in keyset batches, verify, stop early.

        Candidates matching `condition` (None = every readable pad)
        are walked in (created_at, id) order, candidate_batch_size
        at a time, each batch verified by match_pad() before the
        next is fetched, stopping as soon as `limit` results are
        proven: transferred ids scale with the batches actually
        inspected, never with the candidate set or the library.
        """
        results: List[SearchResultDict] = []
        cursor = None
        while len(results) < limit:
            stmt = select(PadStore.id, PadStore.created_at).where(readable)
            if condition is not None:
                stmt = stmt.where(condition)
            stmt = (
                stmt.order_by(PadStore.created_at, PadStore.id)
                .limit(candidate_batch_size)
            )
            if cursor is not None:
                stmt = stmt.where(
                    tuple_(PadStore.created_at, PadStore.id) > tuple_(*cursor)
                )
            rows = (await self.session.execute(stmt)).all()
            if not rows:
                break
            cursor = (rows[-1].created_at, rows[-1].id)
            results.extend(await self._verify_candidate_ids(
                [row.id for row in rows], query, limit - len(results),
                batch_size=verify_batch_size, off_loop=off_loop,
            ))
            if len(rows) < candidate_batch_size:
                break
        return results

    async def _search_dense(self, readable, query, limit):
        """Dense-term path: keyset batches over search_text in SQL.

        The previous implementation listed every readable id, then
        bound them all as one ``= ANY(...)`` parameter: at 100k pads
        that exceeds the asyncpg bind-parameter ceiling and the
        search 500s (measured 2026-12-19 on a synthetic 100k-pad
        library), and it transferred O(library) ids either way.
        Now candidates are walked in (created_at, id) keyset batches
        of at most SEARCH_DENSE_BATCH_SIZE, verified batch by batch,
        stopping as soon as ``limit`` results are proven: neither
        the parameter count nor the transferred ids scale with the
        library, only with the batches actually inspected.
        """
        condition = or_(
            PadStore.search_text.op("~")(accent_regex(fold(query))),
            func.lower(PadStore.display_name).op("~")(accent_regex(fold(query))),
        )
        return await self._search_keyset(
            readable, condition, query, limit,
            candidate_batch_size=SEARCH_DENSE_BATCH_SIZE,
        )

    def _readable_with_verification(self, user_id, workspace_id, verification):
        """Readable boundary, optionally narrowed to a verification
        status (#465). The status condition is a plain AND on the
        readable filter, so every search path keeps its bounds and
        a pad the caller cannot read can never match through it."""
        readable = self.readable_filter(user_id, workspace_id)
        if verification is None:
            return readable
        from application.pad_verification import verification_condition

        return and_(readable, verification_condition(verification))

    async def _search_unsafe(self, user_id, query, limit, workspace_id,
                             verification=None):
        """Bounded path for queries the trigram prefilter cannot prove.

        Candidate ids come from a search_text fragment prefilter
        (services.pad_search.unsafe_prefilter_fragments: every
        fragment must appear in search_text, or the title must
        contain the whole query). When no fragment is trustworthy
        every readable pad is a candidate. Either way candidate ids
        are streamed in (created_at, id) keyset batches of
        SEARCH_UNSAFE_CANDIDATE_BATCH_SIZE and content is fetched
        and verified SEARCH_UNSAFE_BATCH_SIZE pads at a time, off
        the event loop, stopping at `limit`: neither the candidate
        set nor the whole library is ever resident, and
        2-character queries stay functional (the fragment LIKE
        simply cannot use the trigram index and scans search_text
        in PostgreSQL, returning ids only, one batch at a time).
        Ordering, match_pad() verification and the limit cut are
        unchanged from the previous full-candidate-list version.
        """
        readable = and_(
            self._readable_with_verification(
                user_id, workspace_id, verification
            ),
            not_sync_block_condition(),
        )
        fragments = unsafe_prefilter_fragments(query)
        condition = None
        if fragments:
            if await self._search_text_materialized():
                search_column = PadStore.search_text
            else:
                search_column = search_text_expression()
            condition = or_(
                func.lower(PadStore.display_name).op("~")(accent_regex(fold(query))),
                and_(*[
                    search_column.op("~")(accent_regex(fold(fragment)))
                    for fragment in fragments
                ]),
            )
        return await self._search_keyset(
            readable, condition, query, limit,
            candidate_batch_size=SEARCH_UNSAFE_CANDIDATE_BATCH_SIZE,
            verify_batch_size=SEARCH_UNSAFE_BATCH_SIZE, off_loop=True,
        )

    async def _verify_ordered_candidate_ids(
        self, readable, candidate_ids, query, limit
    ):
        """Order candidate ids, then verify in batches until limit."""
        if not candidate_ids or limit < 1:
            return []
        # Order candidates without transferring their content, then
        # fetch `data` in batches until `limit` verified results.
        ordered_ids = list((await self.session.execute(
            select(PadStore.id)
            .where(readable, PadStore.id.in_(candidate_ids))
            .order_by(PadStore.created_at, PadStore.id)
        )).scalars().all())
        return await self._verify_candidate_ids(ordered_ids, query, limit)

    async def _verify_candidate_ids(
        self, ordered_ids, query, limit, *, batch_size=None, off_loop=False
    ):
        """Fetch candidate content in ordered batches and verify.

        Document pads fetch only their content string (the JSONB
        decode of the whole `data` dict measurably dominates the
        fetch for huge pads); other pad types fetch `data` as
        before. A non-string document content yields NULL here and
        match_pad() extracts "" from it, exactly as it does from
        the raw dict. `off_loop` runs the match_pad() verification
        in a thread (unsafe-query path, whose batches can hold
        megabytes of text); results and order are unchanged.
        """
        results: List[SearchResultDict] = []
        if batch_size is None:
            batch_size = max(limit, 50)
        for start in range(0, len(ordered_ids), batch_size):
            if len(results) >= limit:
                break
            batch_ids = ordered_ids[start:start + batch_size]
            rows = (await self.session.execute(
                select(
                    PadStore.id,
                    PadStore.display_name,
                    PadStore.pad_type,
                    PadStore.verified_at,
                    PadStore.verification_expires_at,
                    PadStore.verification_stale_at,
                    case(
                        (and_(
                            PadStore.pad_type == "document",
                            func.jsonb_typeof(
                                PadStore.data.op("->")("content")
                            ) == "string",
                        ), PadStore.data.op("->>")("content")),
                        else_=None,
                    ).label("content"),
                    case(
                        (PadStore.pad_type != "document", PadStore.data),
                        else_=None,
                    ).label("data"),
                ).where(PadStore.id.in_(batch_ids))
            )).all()
            by_id = {
                row.id: SimpleNamespace(
                    id=row.id,
                    display_name=row.display_name,
                    pad_type=row.pad_type,
                    verified_at=row.verified_at,
                    verification_expires_at=row.verification_expires_at,
                    verification_stale_at=row.verification_stale_at,
                    data=({"content": row.content}
                          if row.pad_type == "document" else row.data),
                )
                for row in rows
            }
            batch = [by_id[pid] for pid in batch_ids if pid in by_id]
            if off_loop:
                verified = await asyncio.to_thread(
                    self._verify_search_candidates,
                    batch, query, limit - len(results),
                )
            else:
                verified = self._verify_search_candidates(
                    batch, query, limit - len(results)
                )
            results.extend(verified)
        return results

    @staticmethod
    def _verify_search_candidates(stores, query, limit):
        from application.pad_verification import verification_status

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
                "verification_status": verification_status(store),
                "matches": matches,
            })
            if len(results) >= limit:
                break
        return results
