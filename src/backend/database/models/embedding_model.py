import logging
import os
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, Float, ForeignKey, Index, Integer, String, Text, text as sa_text, delete, select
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
    def _knn_stmt(cls, owner_id, query_vec, limit, extra_filters=(), workspace_id=None):
        from .pad_model import PadStore
        from application.pads import PadQueryService
        distance = cls.embedding_vec.op("<=>", return_type=Float)(list(query_vec))
        return (
            select(
                cls.pad_id, cls.chunk_text, PadStore.display_name,
                (1 - distance).label("score"),
            )
            .join(PadStore, PadStore.id == cls.pad_id)
            .where(
                PadQueryService.readable_filter(owner_id, workspace_id),
                cls.embedding_vec.is_not(None),
                *extra_filters,
            )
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
