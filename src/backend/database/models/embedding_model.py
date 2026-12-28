import logging
import os
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Column, Float, ForeignKey, Index, Integer, String, Text,
    func, text as sa_text, delete, select, type_coerce,
)
from sqlalchemy import UUID as SQLUUID
from sqlalchemy.ext.asyncio import AsyncSession

# Constants live here (not config.py) so scripts importing models from the
# repo root do not execute config template loading.
EMBEDDING_DIM = 768
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
from .base_model import Base, BaseModel, SCHEMA_NAME

logger = logging.getLogger(__name__)


def valid_vector(vec) -> bool:
    return isinstance(vec, (list, tuple)) and len(vec) == EMBEDDING_DIM


def vector_literal(vec) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def type_coerce_avg(column):
    """avg(embedding_vec) typed as vector(768) for pgvector operators."""
    return type_coerce(func.avg(column), Vector(EMBEDDING_DIM))


class PadEmbedding(Base, BaseModel):
    """Text chunks + embeddings for RAG. ``embedding_vec`` vector(768)
    is the only embedding storage since migration f97c0ffee020 (#26):
    the legacy JSONB ``embedding`` column and its dual-write are gone.
    A chunk whose vector had the wrong dimension keeps its text with
    ``embedding_vec`` NULL (re-embeddable, skipped by every reader)."""

    __tablename__ = "pad_embeddings"
    __table_args__ = (
        Index("ix_pad_embeddings_pad_id", "pad_id"),
        # Lexical RAG prefilter (2026-12-19): pg_trgm GIN on the
        # materialized folded chunk text (see chunk_text_folded).
        # Declared here so a fresh create_all bootstrap gets it; the
        # migration builds it CONCURRENTLY on existing databases.
        Index(
            "ix_pad_embeddings_chunk_folded_trgm",
            "chunk_text_folded",
            postgresql_using="gin",
            postgresql_ops={"chunk_text_folded": "gin_trgm_ops"},
        ),
        # Reader guard: any unmaterialized row forces the legacy
        # regex scan, so the check must stay index-only and instant.
        Index(
            "ix_pad_embeddings_chunk_folded_null",
            "pad_id",
            postgresql_where=sa_text("chunk_text_folded IS NULL"),
        ),
        Index(
            "ix_pad_embeddings_embedding_vec_hnsw",
            "embedding_vec",
            postgresql_using="hnsw",
            postgresql_ops={"embedding_vec": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        {"schema": SCHEMA_NAME},
    )

    pad_id = Column(
        SQLUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_index = Column(Integer, nullable=False, default=0)
    chunk_text = Column(Text, nullable=False)
    # lower(unaccent(chunk_text)), maintained by the
    # pad_embeddings_chunk_folded_refresh trigger (after_create DDL
    # below; migration f88c0ffee011 on existing databases). The
    # lexical half of /rag/knn used to regex-scan every chunk per
    # question (33,969 chunks / 85 M chars on the real library,
    # ~0.35-0.7 s measured 2026-12-19); it now prefilters on this
    # column through the trigram index and keeps the accent regex
    # as the exact recheck. NULL = not materialized (pre-backfill
    # or SQLite harness): readers fall back to the legacy scan.
    chunk_text_folded = Column(Text, nullable=True)
    embedding_vec = Column(Vector(EMBEDDING_DIM), nullable=True)
    embedding_model = Column(String(100), nullable=False, default=EMBEDDING_MODEL, server_default=sa_text("'nomic-embed-text'"))

    @classmethod
    async def delete_for_pad(cls, session: AsyncSession, pad_id: UUID) -> None:
        await session.execute(delete(cls).where(cls.pad_id == pad_id))

    @classmethod
    async def upsert_chunks(
        cls,
        session: AsyncSession,
        pad_id: UUID,
        chunks: list[tuple[int, str, list[float]]],
    ) -> None:
        """Replace a pad's chunks (single write to ``embedding_vec``).

        A wrong-dimension vector never crashes indexing: the chunk text
        is stored with embedding_vec NULL (every reader skips it, a
        later re-embed fills it), and the mismatch is logged for the
        operator.
        """
        await cls.delete_for_pad(session, pad_id)
        for idx, text, vec in chunks:
            vec_ok = valid_vector(vec)
            if not vec_ok:
                logger.warning(
                    "embedding dim %s != %s for pad %s chunk %s; vector column skipped",
                    len(vec) if hasattr(vec, "__len__") else "?",
                    EMBEDDING_DIM, pad_id, idx,
                )
            session.add(cls(
                pad_id=pad_id, chunk_index=idx, chunk_text=text,
                embedding_vec=list(vec) if vec_ok else None,
                embedding_model=EMBEDDING_MODEL,
            ))

    @classmethod
    def _stream_stmt(cls, owner_id, workspace_id=None):
        from .pad_model import PadStore
        from application.pads import PadQueryService, not_sync_block_condition
        return (
            select(cls.pad_id, cls.chunk_index, cls.embedding_vec, PadStore.display_name)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(
                PadQueryService.readable_filter(owner_id, workspace_id),
                not_sync_block_condition(),
            )
        )

    @classmethod
    async def stream_for_owner(
        cls, session: AsyncSession, owner_id: UUID, workspace_id=None,
        batch_size: int = 256,
    ):
        """Stream readable chunk vectors, ``batch_size`` rows at a time.

        Bounded-memory exact read for /rag/knn and /related-pads when
        the pgvector KNN fails at query time (or off PostgreSQL): the
        2026-12-19 12:15 prod OOM (cgroup 4 Gio, exit 137) came from
        the since-removed ``get_all_for_owner`` materialising every
        chunk's embedding *and* chunk_text in the app process (33,969
        chunks, ~26M floats). This path never selects ``chunk_text``
        and the server-side cursor (``yield_per``) keeps only one
        batch of ``embedding_vec`` values in RAM; the caller ranks
        batch by batch and discards each. Same readable/workspace
        boundary as the KNN path; the scan stays O(library) CPU,
        which is why it is a fallback and not the primary path.
        """
        stmt = cls._stream_stmt(owner_id, workspace_id).execution_options(
            yield_per=batch_size
        )
        result = await session.stream(stmt)
        async for row in result:
            yield row

    @classmethod
    async def target_vectors(
        cls, session: AsyncSession, pad_id: UUID, owner_id: UUID, *,
        limit: int,
    ) -> list[list[float]]:
        """Bounded chunk vectors of one readable pad, for /related-pads.

        Returns ``[]`` when the pad is unreadable or has no chunk with
        a vector (the endpoint's ``not-indexed`` case; a chunk whose
        vector had the wrong dimension at write time has
        ``embedding_vec`` NULL and is skipped, exactly like the
        /rag/knn path). At most ``limit`` vectors ever leave the
        database: a pad with more chunks is sampled evenly by
        ``chunk_index`` order in SQL (row_number stride), so a huge
        target pad cannot blow up app memory either and the sample
        still spans the whole document instead of only its head. The
        target pad only needs to be readable; the workspace scope
        applies to candidates, not to the target.
        """
        from .pad_model import PadStore
        from application.pads import PadQueryService
        readable = PadQueryService.readable_filter(owner_id)
        filters = [cls.pad_id == pad_id, readable,
                   cls.embedding_vec.is_not(None)]
        available = int((await session.execute(
            select(func.count())
            .select_from(cls)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(*filters)
        )).scalar_one())
        if available == 0:
            return []
        stride = max(1, -(-available // max(1, limit)))
        if stride == 1:
            stmt = (
                select(cls.embedding_vec)
                .join(PadStore, PadStore.id == cls.pad_id)
                .where(*filters)
                .order_by(cls.chunk_index, cls.id)
                .limit(limit)
            )
            rows = (await session.execute(stmt)).all()
            return [list(row[0]) for row in rows]
        ranked = (
            select(
                cls.embedding_vec.label("vector"),
                func.row_number().over(
                    order_by=(cls.chunk_index, cls.id)
                ).label("rn"),
            )
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(*filters)
            .subquery()
        )
        stmt = (
            select(ranked.c.vector)
            .where((ranked.c.rn - 1) % stride == 0)
            .order_by(ranked.c.rn)
            .limit(limit)
        )
        rows = (await session.execute(stmt)).all()
        return [list(row[0]) for row in rows]

    @classmethod
    def _knn_stmt(
        cls, owner_id, query_vec, limit, extra_filters=(), workspace_id=None,
        *, exclude_pad_id=None, include_chunk_text=True,
    ):
        from .pad_model import PadStore
        from application.pads import PadQueryService, not_sync_block_condition
        distance = cls.embedding_vec.op("<=>", return_type=Float)(list(query_vec))
        columns = [cls.pad_id]
        if include_chunk_text:
            columns.append(cls.chunk_text)
        columns += [PadStore.display_name, (1 - distance).label("score")]
        filters = [
            PadQueryService.readable_filter(owner_id, workspace_id),
            not_sync_block_condition(),
            cls.embedding_vec.is_not(None),
            *extra_filters,
        ]
        if exclude_pad_id is not None:
            filters.append(cls.pad_id != exclude_pad_id)
        return (
            select(*columns)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(*filters)
            .order_by(distance)
            .limit(limit)
        )

    @classmethod
    async def knn(
        cls, session: AsyncSession, owner_id: UUID, query_vec, limit: int,
        workspace_id=None,
    ):
        """pgvector KNN over readable chunks; score = cosine similarity.

        Best first: the relaxed-order iterative scan (see
        ``_widen_hnsw_scan``) may return near-ties slightly out of
        order, so the bounded page is re-sorted on the exact score.
        """
        await cls._widen_hnsw_scan(session, limit)
        rows = (await session.execute(
            cls._knn_stmt(owner_id, query_vec, limit, workspace_id=workspace_id)
        )).all()
        return sorted(rows, key=lambda row: row.score, reverse=True)

    @staticmethod
    async def _widen_hnsw_scan(session: AsyncSession, limit: int) -> None:
        """Make the HNSW scan honour ``limit`` under the readable filter.

        Every KNN here filters (readable/workspace, deleted pads) after
        the index. With pgvector's defaults the index hands back at
        most ``ef_search`` (40) candidates and stops: a caller whose
        40 nearest chunks belong to other users gets an empty page
        although it has readable matches (measured 2026-12-27 on the
        pinned 0.8.7: 200 foreign chunks nearer than the owner's one
        -> ``knn(limit=10)`` returned []), and any ``limit`` above 40
        is silently cut to 40. ``ef_search`` is raised to the limit
        (capped at pgvector's 1000) and relaxed-order iterative scan
        keeps walking the graph until enough rows pass the filter
        (bounded by ``hnsw.max_scan_tuples``). Both are
        transaction-local ``set_config``, so no other query on the
        connection is affected; on a pgvector too old to know them
        they are inert placeholder GUCs. Before #26 the default exact
        JSONB path hid this (``RAG_PGVECTOR`` off).
        """
        await session.execute(
            select(
                func.set_config(
                    "hnsw.ef_search", str(max(40, min(limit, 1000))), True
                ),
                func.set_config("hnsw.iterative_scan", "relaxed_order", True),
            )
        )

    @classmethod
    async def related_knn(
        cls, session: AsyncSession, owner_id: UUID, query_vec, limit: int,
        *, exclude_pad_id: UUID, workspace_id=None,
    ):
        """One target chunk's nearest candidate chunks for /related-pads.

        Same readable/workspace boundary as ``knn`` but the target pad
        is excluded in SQL and ``chunk_text`` is never selected (the
        panel only needs pad id, name and score) -- detoasting text
        for hundreds of candidate chunks is exactly the memory shape
        that OOM-killed prod on 2026-12-19. ``limit`` here is far
        above the HNSW default ``ef_search`` (40), see
        ``_widen_hnsw_scan``; order does not matter, the caller
        max-pools per pad.
        """
        await cls._widen_hnsw_scan(session, limit)
        return (await session.execute(
            cls._knn_stmt(
                owner_id, query_vec, limit, workspace_id=workspace_id,
                exclude_pad_id=exclude_pad_id, include_chunk_text=False,
            )
        )).all()

    # --- Lot C: bounded centroids (duplicates/clusters/ingest/graph/
    # similar_pads). The legacy loaders shipped every chunk's
    # embedding to Python and averaged there (2,000 pads scanned for
    # duplicates/clusters/ingest, the whole library for MCP
    # similar_pads). Centroids now average in SQL over embedding_vec
    # -- one bounded row per pad -- and a streamed read of the same
    # column survives as the fallback (off PostgreSQL, KNN error, or
    # a chunk with no vector), accumulated batch by batch by the
    # caller, never materialised whole.

    @classmethod
    def _centroids_stmt(cls, pad_ids, max_chunks=None):
        stmt = (
            select(
                cls.pad_id,
                type_coerce_avg(cls.embedding_vec).label("centroid"),
                func.count().label("chunks"),
                func.count(cls.embedding_vec).label("vec_chunks"),
            )
            .where(cls.pad_id.in_(list(pad_ids)))
        )
        if max_chunks is not None:
            stmt = stmt.where(cls.chunk_index < max_chunks)
        return stmt.group_by(cls.pad_id).order_by(cls.pad_id)

    @classmethod
    async def pad_centroids(cls, session: AsyncSession, pad_ids,
                            max_chunks=None):
        """SQL centroids for ``pad_ids``: ``(centroids, complete)``.

        ``centroids`` maps pad_id -> raw avg(embedding_vec) list (not
        unit-normalised; the caller normalises, as ``centroid()``
        did). ``complete`` is False when any chunk in scope has no
        vector (wrong dimension at write time, NULL embedding_vec);
        the caller then takes the streamed accumulation (which skips
        that chunk too, so both agree). At most one row per pad
        ever leaves the database. PostgreSQL only -- callers check
        the dialect and stream on anything else.
        """
        pad_ids = list(pad_ids)
        if not pad_ids:
            return {}, True
        rows = (await session.execute(
            cls._centroids_stmt(pad_ids, max_chunks)
        )).all()
        centroids = {}
        complete = True
        for row in rows:
            if int(row.vec_chunks) != int(row.chunks):
                complete = False
            if row.centroid is not None:
                centroids[row.pad_id] = list(row.centroid)
        return centroids, complete

    @classmethod
    async def embedding_fingerprint(cls, session: AsyncSession, pad_ids,
                                    max_chunks=None):
        """(chunk count, max updated_at) over ``pad_ids``.

        Cheap cache key component for suggestion results: any
        reindex (delete + insert) moves the count or the timestamp.
        """
        pad_ids = list(pad_ids)
        if not pad_ids:
            return (0, None)
        stmt = select(func.count(), func.max(cls.updated_at)).where(
            cls.pad_id.in_(pad_ids)
        )
        if max_chunks is not None:
            stmt = stmt.where(cls.chunk_index < max_chunks)
        row = (await session.execute(stmt)).one()
        return (int(row[0]), row[1])

    @classmethod
    def _stream_pad_embeddings_stmt(cls, pad_ids, max_chunks=None):
        stmt = (
            select(cls.pad_id, cls.embedding_vec)
            .where(cls.pad_id.in_(list(pad_ids)))
            .order_by(cls.pad_id, cls.chunk_index, cls.id)
        )
        if max_chunks is not None:
            stmt = stmt.where(cls.chunk_index < max_chunks)
        return stmt

    @classmethod
    async def stream_pad_embeddings(cls, session: AsyncSession, pad_ids,
                                    max_chunks=None, batch_size: int = 256):
        """Stream ``embedding_vec`` for ``pad_ids``, one batch in RAM.

        Fallback for ``pad_centroids`` when a chunk has no vector (or
        off PostgreSQL): the caller accumulates per-pad sums, skips
        NULL vectors and discards each batch. ``chunk_text`` is never
        selected.
        Order is (pad_id, chunk_index) so the first vector of a pad --
        which fixes the legacy centroid dimension -- is deterministic.
        """
        stmt = cls._stream_pad_embeddings_stmt(
            pad_ids, max_chunks
        ).execution_options(yield_per=batch_size)
        result = await session.stream(stmt)
        async for row in result:
            yield row

    @classmethod
    def _owner_conditions(cls, owner_id, workspace_id=None):
        from .pad_model import PadStore

        conditions = [
            PadStore.owner_id == owner_id,
            PadStore.deleted_at.is_(None),
        ]
        if workspace_id is not None:
            conditions.append(PadStore.workspace_id == workspace_id)
        return conditions

    @classmethod
    def _centroid_knn_stmt(cls, owner_id, target_pad_id, limit,
                           workspace_id=None, min_score: float = 0.35):
        """Centroid-cosine KNN for MCP similar_pads, bounded in SQL.

        Legacy semantics: centroid = mean of all chunk vectors of a
        pad (unit-normalised), score = cosine between centroids,
        owner-only scope (deleted excluded, optional workspace for
        target and candidates alike), target excluded, best ``limit``
        with score >= ``min_score``. Here both centroids average in
        SQL over ``embedding_vec`` and only ``limit`` (pad_id, title,
        score) rows leave the database. Zero centroids have no
        cosine direction (legacy ``centroid()`` returned None for
        them) and are filtered with ``vector_norm``. Ties break by
        pad_id descending, the legacy ``sorted(reverse=True)`` order
        on (score, pad_id) tuples.
        """
        from .pad_model import PadStore

        conditions = cls._owner_conditions(owner_id, workspace_id)
        target = (
            select(
                type_coerce_avg(cls.embedding_vec).label("centroid"),
                func.count().label("chunks"),
                func.count(cls.embedding_vec).label("vec_chunks"),
            )
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(cls.pad_id == target_pad_id, *conditions)
            .subquery()
        )
        candidates = (
            select(
                cls.pad_id.label("pad_id"),
                PadStore.display_name.label("display_name"),
                type_coerce_avg(cls.embedding_vec).label("centroid"),
                func.count().label("chunks"),
                func.count(cls.embedding_vec).label("vec_chunks"),
            )
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(cls.pad_id != target_pad_id, *conditions)
            .group_by(cls.pad_id, PadStore.display_name)
            .subquery()
        )
        distance = candidates.c.centroid.op("<=>", return_type=Float)(
            target.c.centroid
        )
        score = (1 - distance).label("score")
        return (
            select(candidates.c.pad_id, candidates.c.display_name, score)
            .select_from(candidates.join(target, sa_text("true")))
            .where(
                target.c.centroid.is_not(None),
                func.vector_norm(target.c.centroid) > 0,
                func.vector_norm(candidates.c.centroid) > 0,
                score >= min_score,
            )
            .order_by(score.desc(), candidates.c.pad_id.desc())
            .limit(limit)
        )

    @classmethod
    async def centroid_knn(cls, session: AsyncSession, owner_id,
                           target_pad_id, limit: int, workspace_id=None,
                           min_score: float = 0.35):
        """``(rows, complete, target_indexed)`` for similar_pads.

        ``complete`` is False when any chunk in the owner/workspace
        scope (target included) has no vector -- the SQL centroid
        drops it, so the caller takes the streamed ranking (same
        embedding_vec source, NULL vectors skipped). The anomaly
        count is one aggregate query; the KNN itself is
        ``_centroid_knn_stmt``.
        """
        from .pad_model import PadStore

        conditions = cls._owner_conditions(owner_id, workspace_id)
        counts = (await session.execute(
            select(
                func.count(),
                func.count(cls.embedding_vec),
                func.count().filter(cls.pad_id == target_pad_id),
            )
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(*conditions)
        )).one()
        total, vec_total, target_chunks = (int(c) for c in counts)
        if target_chunks == 0:
            return [], True, False
        if vec_total != total:
            return [], False, True
        rows = (await session.execute(
            cls._centroid_knn_stmt(
                owner_id, target_pad_id, limit, workspace_id, min_score
            )
        )).all()
        return rows, True, True

    @classmethod
    async def stream_owner_embeddings(cls, session: AsyncSession, owner_id,
                                      workspace_id=None,
                                      batch_size: int = 256):
        """Stream (pad_id, embedding_vec, display_name) for an owner scope.

        Streamed fallback of ``centroid_knn`` with the exact legacy
        boundary (owner only, deleted excluded, optional workspace);
        the caller accumulates centroids batch by batch.
        ``chunk_text`` is never selected.
        """
        from .pad_model import PadStore

        stmt = (
            select(cls.pad_id, cls.embedding_vec, PadStore.display_name)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(*cls._owner_conditions(owner_id, workspace_id))
            .order_by(cls.pad_id, cls.chunk_index, cls.id)
            .execution_options(yield_per=batch_size)
        )
        result = await session.stream(stmt)
        async for row in result:
            yield row

    @classmethod
    async def semantic_top_chunks(
        cls, session, owner_id, query_vec, filters, limit=200, workspace_id=None
    ):
        """Top semantic chunks for hybrid search; caller keeps best per pad
        and fuses with the unchanged lexical ranking (order irrelevant).
        ``limit`` (200) is far above the HNSW default page, see
        ``_widen_hnsw_scan``."""
        await cls._widen_hnsw_scan(session, limit)
        return (await session.execute(
            cls._knn_stmt(
                owner_id, query_vec, limit, tuple(filters),
                workspace_id=workspace_id,
            )
        )).all()


# Folded-chunk materialization trigger (2026-12-19). fold_chunk_text
# is lower(unaccent(...)) wrapped IMMUTABLE so it can back the
# trigger and the backfill; unaccent is a trusted extension, created
# here for fresh bootstraps and by migration f88c0ffee011 (frozen
# copy there) on existing databases. PostgreSQL only: SQLite test
# harnesses keep chunk_text_folded NULL and readers fall back to the
# legacy regex scan.
from sqlalchemy import DDL as _DDL
from sqlalchemy import event as _sa_event

_FOLD_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION pad_ws.fold_chunk_text(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $func$
    SELECT lower(public.unaccent('public.unaccent', t))
$func$
"""

_FOLD_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION pad_ws.pad_embeddings_chunk_folded_refresh()
RETURNS trigger
LANGUAGE plpgsql AS $func$
BEGIN
    NEW.chunk_text_folded := pad_ws.fold_chunk_text(NEW.chunk_text);
    RETURN NEW;
END;
$func$
"""

_sa_event.listen(
    PadEmbedding.__table__,
    "after_create",
    _DDL("CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public")
    .execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadEmbedding.__table__,
    "after_create",
    _DDL(_FOLD_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadEmbedding.__table__,
    "after_create",
    _DDL(_FOLD_TRIGGER_FUNCTION_SQL).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadEmbedding.__table__,
    "after_create",
    _DDL(
        "DROP TRIGGER IF EXISTS pad_embeddings_chunk_folded_refresh "
        "ON pad_ws.pad_embeddings"
    ).execute_if(dialect="postgresql"),
)
_sa_event.listen(
    PadEmbedding.__table__,
    "after_create",
    _DDL(
        "CREATE TRIGGER pad_embeddings_chunk_folded_refresh "
        "BEFORE INSERT OR UPDATE OF chunk_text ON pad_ws.pad_embeddings "
        "FOR EACH ROW EXECUTE FUNCTION "
        "pad_ws.pad_embeddings_chunk_folded_refresh()"
    ).execute_if(dialect="postgresql"),
)
