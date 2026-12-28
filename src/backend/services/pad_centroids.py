"""Bounded pad projections + centroids for similarity suggestions.

Lot C (robustesse 2026-12-19). Duplicates, cluster suggestions and
ingest suggestions used to load up to ``MAX_PADS_SCANNED`` (2,000)
full ``PadStore`` rows -- ``data`` blob included, detoasted for
nothing -- plus every chunk embedding of those pads as JSONB, then
average centroids in Python. On a 5,320-pad library that is the same
memory shape that OOM-killed prod on /related-pads earlier that day,
only capped at 2,000 pads.

Now:

* pads are a metadata projection (id, title, folder, tags,
  source_url, updated_at) -- ``data`` is never selected;
* centroids average in SQL over ``embedding_vec``
  (``PadEmbedding.pad_centroids``), one bounded row per pad;
* when a chunk has no vector (wrong dimension at write time) or the
  dialect is not PostgreSQL, the centroid is rebuilt from a
  server-side cursor over the same ``embedding_vec`` column,
  accumulated per pad batch by batch (``CentroidAccumulator``) --
  bounded memory, same values.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.embedding_model import PadEmbedding
from database.models.pad_model import PadStore
from services.similarity import (
    MAX_PADS_SCANNED,
    CentroidAccumulator,
    PadInfo,
    normalize_centroid,
)


def owner_pads_projection_stmt(owner_id, workspace_id=None,
                               limit: int = MAX_PADS_SCANNED):
    """Metadata-only owner pads, most recently updated first.

    Same boundary and cap as the legacy ``select(PadStore)`` scan
    (owner only, deleted excluded, optional workspace, ``limit``
    most recent) -- only the selected columns change, ``data``
    above all never leaves the database.
    """
    stmt = (
        sa_select(
            PadStore.id,
            PadStore.display_name,
            PadStore.folder,
            PadStore.tags,
            PadStore.source_url,
            PadStore.updated_at,
        )
        .where(
            PadStore.owner_id == owner_id,
            PadStore.deleted_at.is_(None),
            # #464: sync-block sources are not library pads.
            PadStore.pad_type.is_distinct_from("sync_block"),
        )
    )
    if workspace_id is not None:
        stmt = stmt.where(PadStore.workspace_id == workspace_id)
    return stmt.order_by(PadStore.updated_at.desc()).limit(limit)


async def load_owner_pads(session: AsyncSession, owner_id,
                          workspace_id=None,
                          limit: int = MAX_PADS_SCANNED):
    """(pads, fingerprint) for the bounded owner scan.

    The fingerprint (pad count, newest updated_at) feeds the
    suggestion cache key in the routers.
    """
    rows = (await session.execute(
        owner_pads_projection_stmt(owner_id, workspace_id, limit)
    )).all()
    pads = [
        PadInfo(row.id, row.display_name, row.folder, row.tags,
                row.source_url)
        for row in rows
    ]
    newest = max((row.updated_at for row in rows if row.updated_at),
                 default=None)
    return pads, (len(rows), newest)


async def centroids_for_pads(session: AsyncSession, pad_ids,
                             max_chunks: Optional[int] = None):
    """Unit-norm centroid per pad id (str keys, as similarity expects).

    SQL ``avg(embedding_vec)`` when every chunk in scope has a
    vector; otherwise the streamed embedding_vec accumulation (NULL
    vectors skipped), i.e. ``centroid(all chunk vectors)``.
    Pads with no chunk, or a zero centroid, are absent -- same as
    the legacy dict.
    """
    pad_ids = list(pad_ids)
    if not pad_ids:
        return {}
    bind = session.bind
    if bind is not None and bind.dialect.name == "postgresql":
        raw, complete = await PadEmbedding.pad_centroids(
            session, pad_ids, max_chunks
        )
        if complete:
            centroids = {}
            for pad_id, vector in raw.items():
                centre = normalize_centroid(vector)
                if centre is not None:
                    centroids[str(pad_id)] = centre
            return centroids
    accumulators: dict[str, CentroidAccumulator] = {}
    async for row in PadEmbedding.stream_pad_embeddings(
        session, pad_ids, max_chunks
    ):
        key = str(row.pad_id)
        accumulator = accumulators.get(key)
        if accumulator is None:
            accumulator = accumulators[key] = CentroidAccumulator()
        accumulator.add(row.embedding_vec)
    centroids = {}
    for key, accumulator in accumulators.items():
        centre = accumulator.centroid()
        if centre is not None:
            centroids[key] = centre
    return centroids
