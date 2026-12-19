import logging
import os
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Column, Float, ForeignKey, Index, Integer, String, Text,
    func, text as sa_text, delete, select,
)
from sqlalchemy import UUID as SQLUUID
from sqlalchemy.dialects.postgresql import JSONB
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


class PadEmbedding(Base, BaseModel):
    """Text chunks + embeddings for RAG. Dual storage during the pgvector
    migration: `embedding` JSONB (legacy read path) and `embedding_vec`
    vector(768) (pgvector read path behind RAG_PGVECTOR)."""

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
    embedding = Column(JSONB, nullable=False)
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
        """Replace a pad's chunks, dual-writing JSONB and vector columns.

        A wrong-dimension vector never crashes indexing: the JSONB copy is
        stored, embedding_vec stays NULL (backfill/KNN skip it), and the
        mismatch is logged for the operator.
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
                pad_id=pad_id, chunk_index=idx, chunk_text=text, embedding=vec,
                embedding_vec=list(vec) if vec_ok else None,
                embedding_model=EMBEDDING_MODEL,
            ))

    @classmethod
    async def get_all_for_owner(
        cls, session: AsyncSession, owner_id: UUID, workspace_id=None
    ):
        """Legacy JSONB read path: every readable chunk (visibility-filtered).

        ``workspace_id`` (#62 lot 2) narrows to chunks of pads assigned
        to that workspace; membership is checked by the caller through
        ``resolve_workspace_scope``.
        """
        from .pad_model import PadStore
        from application.pads import PadQueryService
        stmt = (
            select(cls.pad_id, cls.chunk_text, cls.embedding, PadStore.display_name)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(PadQueryService.readable_filter(owner_id, workspace_id))
        )
        return (await session.execute(stmt)).all()

    @classmethod
    def _stream_stmt(cls, owner_id, workspace_id=None):
        from .pad_model import PadStore
        from application.pads import PadQueryService
        return (
            select(cls.pad_id, cls.chunk_index, cls.embedding, PadStore.display_name)
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(PadQueryService.readable_filter(owner_id, workspace_id))
        )

    @classmethod
    async def stream_for_owner(
        cls, session: AsyncSession, owner_id: UUID, workspace_id=None,
        batch_size: int = 256,
    ):
        """Stream readable chunk embeddings, ``batch_size`` rows at a time.

        Bounded-memory legacy read for /related-pads when pgvector is
        unavailable (flag off, target vectors NULL, KNN error): the
        2026-12-19 12:15 prod OOM (cgroup 4 Gio, exit 137) came from
        ``get_all_for_owner`` materialising every chunk's JSONB
        embedding *and* chunk_text in the app process (33,969 chunks,
        ~26M floats). This path never selects ``chunk_text`` and the
        server-side cursor (``yield_per``) keeps only one batch of
        JSONB vectors in RAM; the caller ranks batch by batch and
        discards each. Exact same readable/workspace boundary as
        ``get_all_for_owner`` -- only the memory shape changes, the
        scan itself stays O(library) CPU, which is why it is a
        fallback and not the primary path.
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
        limit: int, prefer_vec: bool,
    ):
        """Bounded chunk vectors of one readable pad, for /related-pads.

        Returns ``(vectors, from_pgvector_column)``; ``([], False)``
        when the pad is unreadable or has no chunk (the endpoint's
        ``not-indexed`` case). At most ``limit`` vectors ever leave
        the database: a pad with more chunks is sampled evenly by
        ``chunk_index`` order in SQL (row_number stride), so a huge
        target pad cannot blow up app memory either and the sample
        still spans the whole document instead of only its head.
        ``prefer_vec`` (RAG_PGVECTOR on) reads the ``embedding_vec``
        column when at least one chunk has a pgvector copy; chunks
        without one (wrong dimension at write time) are then skipped,
        exactly like the /rag/knn pgvector path. With no pgvector
        copy at all -- or the flag off -- the JSONB column is read
        instead and the caller falls back to the streamed legacy
        ranking. The target pad only needs to be readable; the
        workspace scope applies to candidates, not to the target.
        """
        from .pad_model import PadStore
        from application.pads import PadQueryService
        readable = PadQueryService.readable_filter(owner_id)
        counts = (await session.execute(
            select(func.count(), func.count(cls.embedding_vec))
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(cls.pad_id == pad_id, readable)
        )).one()
        total, vec_total = int(counts[0]), int(counts[1])
        if total == 0:
            return [], False
        use_vec = bool(prefer_vec and vec_total > 0)
        column = cls.embedding_vec if use_vec else cls.embedding
        available = vec_total if use_vec else total
        stride = max(1, -(-available // max(1, limit)))
        filters = [cls.pad_id == pad_id, readable]
        if use_vec:
            filters.append(cls.embedding_vec.is_not(None))
        if stride == 1:
            stmt = (
                select(column)
                .join(PadStore, PadStore.id == cls.pad_id)
                .where(*filters)
                .order_by(cls.chunk_index, cls.id)
                .limit(limit)
            )
            rows = (await session.execute(stmt)).all()
            return [list(row[0]) for row in rows], use_vec
        ranked = (
            select(
                column.label("vector"),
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
        return [list(row[0]) for row in rows], use_vec

    @classmethod
    def _knn_stmt(
        cls, owner_id, query_vec, limit, extra_filters=(), workspace_id=None,
        *, exclude_pad_id=None, include_chunk_text=True,
    ):
        from .pad_model import PadStore
        from application.pads import PadQueryService
        distance = cls.embedding_vec.op("<=>", return_type=Float)(list(query_vec))
        columns = [cls.pad_id]
        if include_chunk_text:
            columns.append(cls.chunk_text)
        columns += [PadStore.display_name, (1 - distance).label("score")]
        filters = [
            PadQueryService.readable_filter(owner_id, workspace_id),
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
        """pgvector KNN over readable chunks; score = cosine similarity."""
        return (await session.execute(
            cls._knn_stmt(owner_id, query_vec, limit, workspace_id=workspace_id)
        )).all()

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
        above the HNSW default ``ef_search`` (40): without raising it
        for this transaction the index scan silently under-returns,
        and with the readable/workspace filter applied after the
        index, relaxed-order iterative scan (pgvector >= 0.8, the
        prod pin) keeps recall honest instead of returning a short
        filtered page. Both are transaction-local ``set_config`` so
        no other query on the connection is affected; on a pgvector
        too old to know them they are inert placeholder GUCs.
        """
        if limit > 40:
            await session.execute(
                select(
                    func.set_config(
                        "hnsw.ef_search", str(min(limit, 1000)), True
                    ),
                    func.set_config(
                        "hnsw.iterative_scan", "relaxed_order", True
                    ),
                )
            )
        return (await session.execute(
            cls._knn_stmt(
                owner_id, query_vec, limit, workspace_id=workspace_id,
                exclude_pad_id=exclude_pad_id, include_chunk_text=False,
            )
        )).all()

    @classmethod
    async def semantic_top_chunks(
        cls, session, owner_id, query_vec, filters, limit=200, workspace_id=None
    ):
        """Top semantic chunks for hybrid search; caller keeps best per pad
        and fuses with the unchanged lexical ranking."""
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
