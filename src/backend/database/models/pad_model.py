import logging
from typing import List, Optional, TYPE_CHECKING
from typing_extensions import TypedDict
from uuid import UUID, uuid4
from datetime import datetime

from sqlalchemy import inspect, Column, String, Text, Boolean, ForeignKey, Index, UUID as SQLUUID, select, update, func, ARRAY, DateTime, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred, relationship, Mapped
from sqlalchemy.ext.asyncio import AsyncSession

from domain.json_types import JsonObject

from .base_model import Base, BaseModel, SCHEMA_NAME

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .user_model import UserStore


class PadNoLongerActive(Exception):
    """A purge or trash won the race with a save."""


class PadStoreDict(TypedDict):
    """Wire shape returned by ``PadStore.to_dict``."""

    id: str
    owner_id: str
    display_name: str
    data: JsonObject
    sharing_policy: str
    whitelist: List[str]
    workspace_id: Optional[str]  # always present from to_dict
    created_at: str
    updated_at: str


class PadStore(Base, BaseModel):
    """Combined model and repository for pad storage"""
    __tablename__ = "pads"
    __table_args__ = (
        Index("ix_pads_owner_id", "owner_id"),
        Index("ix_pads_display_name", "display_name"),
        Index("ix_pads_owner_deleted_at", "owner_id", "deleted_at"),
        Index("ix_pads_workspace_id", "workspace_id"),
        # Graph themes level (#343 tranche 3): theme drill-down probes
        # tags/content_terms membership; GIN keeps it an index probe
        # instead of a whole-library scan at 100k pads. Declared here
        # so a fresh create_all bootstrap gets them; migration
        # f94c0ffee017 builds them CONCURRENTLY on existing databases.
        Index("ix_pads_tags_gin", "tags", postgresql_using="gin"),
        Index(
            "ix_pads_content_terms_gin", "content_terms",
            postgresql_using="gin",
        ),
        # Full-text substring search prefilter (2026-12-19): pg_trgm GIN
        # on the exact expressions application.pads.search() queries.
        # Declared here so a fresh create_all bootstrap gets them (the
        # migration builds them CONCURRENTLY on existing databases).
        Index(
            "ix_pads_content_lower_trgm",
            text(
                "(case when pad_type = 'document' "
                "then lower(coalesce(data ->> 'content', '')) "
                "else lower((data)::text) end) gin_trgm_ops"
            ),
            postgresql_using="gin",
        ),
        Index(
            "ix_pads_display_name_lower_trgm",
            text("(lower(display_name)) gin_trgm_ops"),
            postgresql_using="gin",
        ),
        # Materialized search text (2026-12-19, common-word lot):
        # trigram GIN on the search_text column below, so the
        # candidate recheck detoasts that lz4 column instead of
        # extracting + lowering the JSONB content per candidate
        # (measured on the real library: 'projet' 1,222 trigram
        # candidates rechecked in ~2.7 s on the expression, the
        # bitmap index scan itself is <10 ms). Declared here so a
        # fresh create_all bootstrap gets them; the migration
        # builds them CONCURRENTLY on existing databases.
        Index(
            "ix_pads_search_text_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
        # Reader guard: any unmaterialized row forces the legacy
        # expression path, so the check must stay index-only.
        Index(
            "ix_pads_search_text_null",
            "id",
            postgresql_where=text("search_text IS NULL"),
        ),
        # Ordered candidate scan (oldest-first results): batch
        # cursor over (created_at, id) without a sort per batch.
        Index("ix_pads_created_at_id", "created_at", "id"),
        # Keyset index pages (2026-12-19 scale lot): GET
        # /api/pad/index pages by (updated_at DESC, id DESC) per
        # owner, optionally per folder; partial on live pads.
        Index(
            "ix_pads_owner_updated_id",
            "owner_id", text("updated_at DESC"), text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_pads_sharing_updated_id",
            "sharing_policy", text("updated_at DESC"), text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Dated verification (#465): the verified/expired/needs-review
        # search filter probes these two timestamps; partial on pads
        # that were ever verified so the index stays tiny.
        Index(
            "ix_pads_verification_expiry",
            "verification_expires_at", "verified_at",
            postgresql_where=text("verified_at IS NOT NULL"),
        ),
        Index(
            "ix_pads_owner_folder_updated_id",
            "owner_id", "folder", text("updated_at DESC"), text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Capture inbox (#501): the inbox list keysets by (created_at
        # DESC, id) scoped to this partial condition, so the index
        # only ever covers pending captures, never the whole library.
        # Declared here so a fresh create_all bootstrap gets it; the
        # migration builds it on existing databases.
        Index(
            "ix_pads_inbox_pending",
            "owner_id", text("created_at DESC"),
            postgresql_where=text(
                "inbox_captured AND inbox_triaged_at IS NULL AND deleted_at IS NULL"
            ),
        ),
        # Followed sources (#506): duplicate detection probes exact
        # source URLs per owner; migration f506 builds this index.
        Index(
            "ix_pads_owner_source_url",
            "owner_id", "source_url",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        {"schema": SCHEMA_NAME}
    )

    # Pad-specific fields
    owner_id = Column(
        SQLUUID(as_uuid=True), 
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"), 
        nullable=False
    )
    display_name = Column(String(100), nullable=False)
    data = Column(JSONB, nullable=False)
    sharing_policy = Column(String(20), nullable=False, default="private")
    whitelist = Column(ARRAY(SQLUUID(as_uuid=True)), nullable=True, default=[])
    # NULL = follow the app-wide theme; "light"/"dark" = per-pad override
    theme = Column(String(10), nullable=True, default=None)
    is_scratch = Column(Boolean, nullable=False, default=False)
    pad_type = Column(String(20), nullable=False, default="canvas")
    tags = Column(ARRAY(String(50)), nullable=True, default=[])
    # NULL/empty = ungrouped; otherwise the folder name this pad lives under
    folder = Column(String(80), nullable=True, default=None)
    # Thumbnail dominant sur la carte Dashboard — YouTube API pour vidéos,
    # OG-image pour pages web, cover page 1 pour PDF, snapshot pour canvas/
    # kanban natifs. Séparé de pad.data pour rester dans les selects listing
    # sans charger le blob data. NULL = fallback iconique par type.
    thumbnail_url = Column(Text, nullable=True, default=None)
    # URL canonique de la source ingérée. Sert au rendu de la ligne source
    # (favicon + domaine) sur la carte Dashboard — le geste Recall qui
    # rend chaque carte instantanément identifiable comme YouTube, article,
    # PDF, etc. Aussi utilisé pour la déduplication future des ingest.
    source_url = Column(Text, nullable=True, default=None)
    # Provenance (#121): what kind of source, who made it, how it was
    # transformed (transcript/subtitles/ocr/import/agent/manual…) and
    # when it entered Alcove. NULL = unknown (legacy pads), never faked.
    source_type = Column(String(30), nullable=True, default=None)
    source_author = Column(String(200), nullable=True, default=None)
    source_transform = Column(String(60), nullable=True, default=None)
    ingested_at = Column(DateTime(timezone=True), nullable=True, default=None)
    # Creation channel (#255): "agent" when the pad was created through
    # an MCP/API-token credential, "session" for a signed-in human.
    # NULL = unknown (pads predating the marking), never assumed human.
    created_via = Column(String(20), nullable=True, default=None)
    # Dated verification (#465): a human editor attests the content
    # is current, optionally until verification_expires_at. All NULL
    # = never verified (legacy pads included), never backfilled.
    # verified_version_id references the pad_versions snapshot taken
    # at verification time (plain UUID, no FK: pad_versions already
    # FKs pads, and a missing/pruned snapshot must degrade to "no
    # reference", not block pad writes). verification_stale_at is
    # stamped by the pads_verification_stale trigger below whenever
    # `data` changes after verification: status becomes needs_review
    # until a human re-verifies. Status itself is derived, never
    # stored (application.pad_verification), so expiry needs no job.
    verified_by_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="SET NULL"),
        nullable=True, default=None,
    )
    verified_by_name = Column(String(200), nullable=True, default=None)
    verified_at = Column(DateTime(timezone=True), nullable=True, default=None)
    verification_expires_at = Column(
        DateTime(timezone=True), nullable=True, default=None
    )
    verified_version_id = Column(
        SQLUUID(as_uuid=True), nullable=True, default=None
    )
    verification_stale_at = Column(
        DateTime(timezone=True), nullable=True, default=None
    )
    # Capture inbox (#501): a capture lands with inbox_captured=true and
    # inbox_triaged_at=NULL ("still in the inbox"); bulk-validating or
    # dismissing it in the inbox stamps inbox_triaged_at. Non-capture
    # pads keep inbox_captured=false and never appear there.
    # inbox_proposal_id is a plain pointer (no FK, same convention as
    # verified_version_id) to the agent_write_proposals row the capture
    # inbox agent filed for this pad -- lets the inbox list join that
    # one row instead of scanning proposal arguments.
    inbox_captured = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    inbox_triaged_at = Column(DateTime(timezone=True), nullable=True, default=None)
    inbox_proposal_id = Column(SQLUUID(as_uuid=True), nullable=True, default=None)
    # Dashboard preview projection, materialized (2026-12-19): the
    # first 1,200 chars of document content (leading whitespace
    # trimmed) and the first markdown / HTML image URL in the full
    # content, maintained by the pads_preview_refresh trigger below
    # on every insert / data update. Reading them replaces a full
    # detoast + two regex scans over every pad's content on each
    # dashboard open (measured 12.5 s SQL on the real 5,320-pad
    # library; the bounded-prefix alternative still cost ~4.3 s of
    # detoast and dropped most covers). preview_computed=false means
    # "not materialized yet" (pre-migration row, trigger-less
    # bootstrap): readers fall back to the legacy SQL extraction for
    # those rows only, so results are identical either way.
    preview_prefix = Column(Text, nullable=True, default=None)
    preview_image_md = Column(Text, nullable=True, default=None)
    preview_image_html = Column(Text, nullable=True, default=None)
    preview_computed = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Wikilink targets materialized (2026-12-19): the raw ``[[...]]``
    # groups of a document pad's content, in content order, maintained
    # by the pads_wikilinks_refresh trigger below on every insert /
    # data update. Graph and backlinks used to load the full ``data``
    # of every readable pad to regex-scan it (measured 2026-12-19 on
    # the real library: 5,317 pads, 1.37 G content characters, ~6.4 s
    # of detoast alone, for 6 wikilinks in total). Reading this small
    # array replaces that scan; the Python matchers in the router stay
    # the authority on the stored groups, so edges, order and
    # backlinks are unchanged. wikilinks_computed=false means "not
    # materialized yet" (pre-migration row, trigger-less bootstrap):
    # readers extract from ``data`` for those rows only.
    wikilinks = Column(ARRAY(Text), nullable=True, default=None)
    wikilinks_computed = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Content terms materialized (2026-12-20, Gitea #341): the top
    # salient terms of the pad body (services.content_terms, <= 16
    # folded candidate terms), maintained by the debounced indexing
    # pass that already chunks the text for the RAG index -- never by
    # a graph-open scan (5,320 pads / 1.37 G content characters).
    # The graph aggregates these small arrays into shared concept
    # pills ("fromage" linking the recipes whose bodies contain the
    # word); every label literally occurs in its member pads.
    # content_terms_computed=false means "not extracted yet"
    # (pre-migration row): the bounded startup backfill fills it in,
    # and the graph simply has no content concept for that pad until
    # then -- no legacy content scan fallback, by design.
    content_terms = Column(ARRAY(Text), nullable=True, default=None)
    content_terms_computed = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Search text materialized (2026-12-19, common-word lot): the
    # exact expression application.pads.search_text_expression()
    # builds per query -- lower(document content), lower(data::text)
    # for other pad types -- stored once by the
    # pads_search_text_refresh trigger below on every insert / data
    # update, lz4-compressed where the PostgreSQL build supports it.
    # The dashboard search recheck then detoasts this column
    # (~0.1 ms per candidate on the fixture) instead of extracting
    # and lowering the JSONB content (~1.7-2.2 ms per candidate on
    # the real 5,320-pad library, 2.7 s for 'projet' and 6.5-6.9 s
    # for 'document', whose bitmap index scans take <10 ms).
    # NULL = not materialized yet (pre-migration row, trigger-less
    # bootstrap): readers keep the legacy expression path, so
    # results are identical either way. Deferred: the column
    # duplicates the pad text, so entity selects must never load it
    # implicitly; only explicit column selects in search read it.
    search_text = deferred(Column(Text, nullable=True, default=None))
    # Soft deletion preserves pad contents and history until the owner restores it.
    deleted_at = Column(DateTime(timezone=True), nullable=True, default=None)
    # Multi-workspace (#62 strict): the pad's single home, NOT NULL
    # since d62c0ffee003. Every creation/move assigns exactly one
    # workspace (application layer, resolve_creation_workspace); the
    # before_insert guard below is the last-resort net for direct ORM
    # inserts that forgot one. ON DELETE RESTRICT: a workspace that
    # still homes pads cannot be deleted — the delete endpoint
    # re-homes every pad to its owner's default first.
    workspace_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Relationships
    # lazy="raise" (OOM 2026-12-19): nothing reads ``pad.owner`` (the
    # owner_id column is the authority), and the default lazy="select"
    # would both fail in async and invite loading the UserStore whose
    # pads collection must never be materialized implicitly.
    owner: Mapped["UserStore"] = relationship(
        "UserStore", back_populates="pads", lazy="raise",
        foreign_keys=[owner_id],  # verified_by_id (#465) is another FK to users
    )

    def __repr__(self) -> str:
        return f"<PadStore(id='{self.id}', display_name='{self.display_name}', sharing_policy='{self.sharing_policy}')>"

    @classmethod
    async def create_pad(
        cls,
        session: AsyncSession,
        owner_id: UUID,
        display_name: str,
        data: JsonObject,
        sharing_policy: str = "private",
        whitelist: List[UUID] = [],
        workspace_id: Optional[UUID] = None,
        created_via: Optional[str] = None
    ) -> 'PadStore':
        """Create a new pad in exactly one workspace (#62 strict).

        ``workspace_id=None`` resolves through
        ``resolve_creation_workspace`` (active, else default) so no
        caller can mint an unassigned pad by omission.
        """
        if workspace_id is None:
            from application.workspaces import resolve_creation_workspace

            workspace_id = await resolve_creation_workspace(session, owner_id)
        pad = cls(
            owner_id=owner_id,
            display_name=display_name,
            data=data,
            sharing_policy=sharing_policy,
            whitelist=whitelist,
            workspace_id=workspace_id,
            created_via=created_via if created_via in ("agent", "session") else None
        )
        session.add(pad)
        await session.commit()
        await session.refresh(pad)
        return pad

    @classmethod
    async def get_by_id(cls, session: AsyncSession, pad_id: UUID) -> Optional['PadStore']:
        """Get an active pad by ID; trashed pads are accessible only through trash routes."""
        stmt = select(cls).where(cls.id == pad_id, cls.deleted_at.is_(None))
        result = await session.execute(stmt)
        return result.scalars().first()

    async def save(self, session: AsyncSession) -> 'PadStore':
        """Update an existing active pad, including stores rebuilt from Redis."""
        # An attached dirty instance would otherwise autoflush an unguarded
        # UPDATE before our statement (or at commit). Return the new ORM row.
        if self in session:
            session.expunge(self)
        values = {"data": self.data, "updated_at": datetime.now()}
        attrs = inspect(self).attrs
        for name in (
            "display_name", "sharing_policy", "whitelist", "theme", "is_scratch",
            "pad_type", "tags", "folder", "source_url",
        ):
            if attrs[name].history.has_changes():
                values[name] = getattr(self, name)
        stmt = (
            update(PadStore)
            .where(PadStore.id == self.id, PadStore.deleted_at.is_(None))
            .values(**values)
            .returning(PadStore)
            .execution_options(populate_existing=True, synchronize_session=False)
        )
        saved = (await session.execute(stmt)).scalar_one_or_none()
        if saved is None:
            await session.rollback()
            raise PadNoLongerActive(self.id)
        await session.commit()
        return saved

    async def delete(self, session: AsyncSession) -> bool:
        """Move the pad to trash without deleting its contents or related history."""
        stmt = (
            update(self.__class__)
            .where(self.__class__.id == self.id, self.__class__.deleted_at.is_(None))
            .values(deleted_at=func.now())
        )
        result = await session.execute(stmt)
        await session.commit()
        if result.rowcount:
            self.deleted_at = datetime.now().astimezone()
        return result.rowcount > 0

    async def restore_from_trash(self, session: AsyncSession) -> bool:
        """Restore this pad without changing its content or version history."""
        stmt = (
            update(self.__class__)
            .where(self.__class__.id == self.id, self.__class__.deleted_at.is_not(None))
            .values(deleted_at=None)
        )
        result = await session.execute(stmt)
        await session.commit()
        if result.rowcount:
            await session.refresh(self)
        return result.rowcount > 0

    def to_dict(self) -> PadStoreDict:
        """Convert to dictionary representation"""
        return {
            "id": str(self.id),
            "owner_id": str(self.owner_id),
            "display_name": self.display_name,
            "data": self.data,
            "sharing_policy": self.sharing_policy,
            "whitelist": [str(uid) for uid in self.whitelist] if self.whitelist else [],
            "workspace_id": str(self.workspace_id) if self.workspace_id else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat()
        }


# ---------------------------------------------------------------------------
# Last-resort home assignment (#62 strict, NOT NULL since d62c0ffee003)
# ---------------------------------------------------------------------------
# Primary creation paths resolve the workspace explicitly
# (resolve_creation_workspace / ensure_default_workspace). This guard
# covers direct PadStore(...) inserts — seed scripts, tests, future
# code — so forgetting workspace_id homes the pad in the owner's
# default "Personnel" workspace (creating it if needed) instead of
# violating NOT NULL or, worse, minting an unassigned pad. PostgreSQL
# only: SQLite test harnesses build loose DDL without the workspace
# tables and keep their historical behaviour.

from sqlalchemy import DDL as _DDL
from sqlalchemy import event as _sa_event, text as _sa_text

# Preview materialization trigger (2026-12-19). The expressions are
# byte-identical to the legacy dashboard projection in
# application.pads.list_accessible_preview_rows (same ltrim set, same
# regexes, markdown and HTML candidates kept separate so the router's
# candidate order / prefix filter is unchanged), which is what makes
# the materialized columns a pure cache: same cover, same excerpt,
# including images arbitrarily deep in the content. Non-document
# pads store an empty projection: the dashboard summarizes their
# structured data instead and never reads these columns for them.
# Declared as after_create DDL so a fresh create_all bootstrap gets
# the trigger; existing databases get it from migration
# f86c0ffee009 (frozen copy there). PostgreSQL only: SQLite test
# harnesses keep preview_computed=false and readers fall back.
_PREVIEW_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_preview_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
DECLARE
    content text;
BEGIN
    IF NEW.pad_type = 'document' THEN
        content := coalesce(NEW.data ->> 'content', '');
        NEW.preview_prefix := left(ltrim(content, E' \t\n\r'), 1200);
        NEW.preview_image_md :=
            substring(content, '!\[[^\]]*\]\(\s*<?([^)>\s]+)');
        NEW.preview_image_html :=
            substring(content, '(?i)<img\y[^>]*\ysrc=["'']([^"'']+)');
    ELSE
        NEW.preview_prefix := '';
        NEW.preview_image_md := NULL;
        NEW.preview_image_html := NULL;
    END IF;
    NEW.preview_computed := true;
    RETURN NEW;
END;
$func$
"""

_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(_PREVIEW_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "DROP TRIGGER IF EXISTS pads_preview_refresh ON pad_ws.pads"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "CREATE TRIGGER pads_preview_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_preview_refresh()"
    ).execute_if(dialect="postgresql"),
)

# Wikilink materialization trigger (2026-12-19). The extraction is the
# exact legacy graph regex \[\[([^\]]+)\]\] written in the
# PostgreSQL ARE dialect ([^]] is the negated class containing ]),
# groups kept raw and in content order: case folding, name resolution
# and backlink matching stay in Python exactly as before. Only a
# document pad whose data is an object with a string content carries
# wikilinks; every other shape stores an empty array (the legacy code
# crashed on a non-string content, it never produced edges for one).
# Declared as after_create DDL so a fresh create_all bootstrap gets
# the trigger; existing databases get it from migration
# f87c0ffee010 (frozen copy there). PostgreSQL only: SQLite test
# harnesses keep wikilinks_computed=false and readers fall back.
_WIKILINKS_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_wikilinks_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF NEW.pad_type = 'document'
       AND jsonb_typeof(NEW.data) = 'object'
       AND jsonb_typeof(NEW.data -> 'content') = 'string' THEN
        SELECT coalesce(array_agg(m[1] ORDER BY ord), ARRAY[]::text[])
          INTO NEW.wikilinks
          FROM regexp_matches(NEW.data ->> 'content',
                              '\[\[([^]]+)\]\]', 'g')
               WITH ORDINALITY AS t(m, ord);
    ELSE
        NEW.wikilinks := ARRAY[]::text[];
    END IF;
    NEW.wikilinks_computed := true;
    RETURN NEW;
END;
$func$
"""

_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(_WIKILINKS_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "DROP TRIGGER IF EXISTS pads_wikilinks_refresh ON pad_ws.pads"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "CREATE TRIGGER pads_wikilinks_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_wikilinks_refresh()"
    ).execute_if(dialect="postgresql"),
)


# Search-text materialization trigger (2026-12-19, common-word lot).
# The expression is byte-identical to
# application.pads.search_text_expression(), which is what makes the
# column a pure cache: same LIKE superset, same match_pad()
# verification, same results. lz4 column compression is attempted
# in a DO block and silently skipped where the PostgreSQL build
# lacks it (the column then keeps the default pglz compression:
# correct, just a slower recheck). Declared as after_create DDL so
# a fresh create_all bootstrap gets the trigger; existing databases
# get it from migration f90c0ffee013 (frozen copy there).
# PostgreSQL only: SQLite test harnesses keep search_text NULL and
# readers fall back to the legacy expression path.
_SEARCH_TEXT_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_search_text_refresh() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF NEW.pad_type = 'document' THEN
        NEW.search_text := lower(coalesce(NEW.data ->> 'content', ''));
    ELSE
        NEW.search_text := lower(NEW.data::text);
    END IF;
    RETURN NEW;
END;
$func$
"""

_SEARCH_TEXT_COMPRESSION_SQL = r"""
DO $do$
BEGIN
    BEGIN
        ALTER TABLE pad_ws.pads
            ALTER COLUMN search_text SET COMPRESSION lz4;
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'search_text lz4 compression unavailable';
    END;
END
$do$
"""

_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(_SEARCH_TEXT_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "DROP TRIGGER IF EXISTS pads_search_text_refresh ON pad_ws.pads"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "CREATE TRIGGER pads_search_text_refresh "
        "BEFORE INSERT OR UPDATE OF data, pad_type ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_search_text_refresh()"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(_SEARCH_TEXT_COMPRESSION_SQL).execute_if(dialect="postgresql"),
)


# Verification staleness trigger (#465). Any content write -- REST,
# MCP edit, canvas worker, API v1, restore -- flips a verified pad to
# needs_review in the same statement, so no write path can forget to
# invalidate. Only `data` counts: rename/tags/folder/theme are
# metadata, the attested content is unchanged. A statement that also
# moves verified_at (the verify action itself) is trusted as-is.
# Declared as after_create DDL for fresh bootstraps; existing
# databases get it from migration f465c0ffee021 (frozen copy there).
# PostgreSQL only: SQLite harnesses exercise the derived-status logic
# directly and stamp stale_at through the service helper in tests.
_VERIFICATION_STALE_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION pad_ws.pads_verification_stale() RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    IF OLD.verified_at IS NOT NULL
       AND NEW.data IS DISTINCT FROM OLD.data
       AND NEW.verified_at IS NOT DISTINCT FROM OLD.verified_at THEN
        NEW.verification_stale_at := now();
    END IF;
    RETURN NEW;
END;
$func$
"""

_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(_VERIFICATION_STALE_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "DROP TRIGGER IF EXISTS pads_verification_stale ON pad_ws.pads"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadStore.__table__,
    "after_create",
    _DDL(
        "CREATE TRIGGER pads_verification_stale "
        "BEFORE UPDATE OF data ON pad_ws.pads "
        "FOR EACH ROW EXECUTE FUNCTION pad_ws.pads_verification_stale()"
    ).execute_if(dialect="postgresql"),
)


@_sa_event.listens_for(PadStore, "before_insert")
def _assign_default_workspace(mapper, connection, target):
    if target.workspace_id is not None or target.owner_id is None:
        return
    if connection.dialect.name != "postgresql":
        return
    row = connection.execute(
        _sa_text(
            f"SELECT id FROM {SCHEMA_NAME}.workspaces "
            "WHERE owner_id = :owner AND is_default LIMIT 1"
        ),
        {"owner": target.owner_id},
    ).first()
    if row is None:
        workspace_id = uuid4()
        inserted = connection.execute(
            _sa_text(
                f"INSERT INTO {SCHEMA_NAME}.workspaces "
                "(id, name, owner_id, is_default) "
                "VALUES (:id, 'Personnel', :owner, true) "
                "ON CONFLICT (owner_id) WHERE is_default DO NOTHING "
                "RETURNING id"
            ),
            {"id": workspace_id, "owner": target.owner_id},
        ).first()
        if inserted is None:
            # Lost a race against a concurrent creator; take theirs.
            row = connection.execute(
                _sa_text(
                    f"SELECT id FROM {SCHEMA_NAME}.workspaces "
                    "WHERE owner_id = :owner AND is_default LIMIT 1"
                ),
                {"owner": target.owner_id},
            ).first()
            workspace_id = row[0]
        else:
            workspace_id = inserted[0]
        connection.execute(
            _sa_text(
                f"INSERT INTO {SCHEMA_NAME}.workspace_members "
                "(id, workspace_id, user_id, role) "
                "VALUES (:id, :ws, :user, 'owner') "
                "ON CONFLICT (workspace_id, user_id) DO NOTHING"
            ),
            {"id": uuid4(), "ws": workspace_id, "user": target.owner_id},
        )
        connection.execute(
            _sa_text(
                f"UPDATE {SCHEMA_NAME}.users SET active_workspace_id = :ws "
                "WHERE id = :user AND active_workspace_id IS NULL"
            ),
            {"ws": workspace_id, "user": target.owner_id},
        )
        target.workspace_id = workspace_id
    else:
        target.workspace_id = row[0]
    logger.info(
        "Pad %s inserted without workspace_id; homed in owner default "
        "workspace %s (#62 guard)",
        target.id, target.workspace_id,
    )
