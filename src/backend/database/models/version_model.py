from sqlalchemy import Column, String, Text, DateTime, ForeignKey, func, or_
from sqlalchemy.dialects.postgresql import UUID, JSONB
from uuid import uuid4
from .base_model import Base


class PadVersion(Base):
    """One immutable snapshot in a pad's git-like history.

    Every content-changing write through the API/MCP (edit, replace,
    append, capture, archive, restore) first snapshots the previous
    data here, in the same transaction, with who did it
    (``author_id``/``author_type``: session | api_token | mcp | system)
    and why (``snapshot_reason`` = machine code, ``reason`` = optional
    human/agent-supplied detail, stored as data, never interpreted).

    Protected reasons are never pruned: they are what makes agent/API
    edits, archives and restores recoverable forever. Only ``auto``/``manual``
    snapshots (browser autosave) are pruned beyond the last 50.
    """

    PROTECTED_REASON_PREFIX = 'mcp_'
    PROTECTED_REASON_PREFIXES = (
        'mcp_', 'api_', 'archive_', 'pre-restore', 'agent:',
    )
    # Verification snapshots (#465, reason ``verification``) are protected
    # too: pads.verified_version_id points at them for the needs-review diff.
    PROTECTED_REASONS = ('verification',)

    __tablename__ = 'pad_versions'
    __table_args__ = {'schema': 'pad_ws'}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    pad_id = Column(UUID(as_uuid=True), ForeignKey('pad_ws.pads.id', ondelete='CASCADE'), nullable=False, index=True)
    data = Column(JSONB, nullable=True)
    pad_type = Column(String(20), nullable=False, default='canvas')
    snapshot_reason = Column(String(100), nullable=False, default='auto')
    author_id = Column(UUID(as_uuid=True), nullable=True)
    author_type = Column(String(20), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    @classmethod
    async def create(cls, session, pad_id, data, pad_type='canvas', reason='auto',
                     author_id=None, author_type=None, reason_detail=None,
                     commit=True):
        """Snapshot ``data``; prune only unprotected (auto) versions >50.

        ``commit=False`` lets a caller fold the snapshot into the same
        transaction as the write it protects, so a conflict/rollback
        never leaves an orphan version and a committed write never
        lacks its previous version.
        """
        from sqlalchemy import select, delete, func as sa_func
        version = cls(
            pad_id=pad_id, data=data, pad_type=pad_type,
            snapshot_reason=reason, author_id=author_id,
            author_type=author_type,
            reason=(str(reason_detail)[:500] if reason_detail else None),
        )
        session.add(version)
        await session.flush()
        protected = or_(
            *(cls.snapshot_reason.startswith(prefix, autoescape=True)
              for prefix in cls.PROTECTED_REASON_PREFIXES),
            cls.snapshot_reason.in_(cls.PROTECTED_REASONS),
        )
        prunable = (cls.pad_id == pad_id) & ~protected
        count = (await session.execute(
            select(sa_func.count()).where(prunable))).scalar()
        if count > 50:
            oldest_ids = (await session.execute(
                select(cls.id).where(prunable)
                .order_by(cls.created_at.asc()).limit(count - 50)
            )).scalars().all()
            if oldest_ids:
                await session.execute(delete(cls).where(cls.id.in_(oldest_ids)))
        if commit:
            await session.commit()
        return version

    @classmethod
    async def list_for_pad(cls, session, pad_id, limit=50):
        """Version-history metadata for a pad, newest first (projection)."""
        from sqlalchemy import select
        stmt = (
            select(
                cls.id, cls.pad_id, cls.pad_type, cls.snapshot_reason,
                cls.author_id, cls.author_type, cls.reason, cls.created_at,
            )
            .where(cls.pad_id == pad_id)
            .order_by(cls.created_at.desc())
            .limit(limit)
        )
        result = await session.execute(stmt)
        return [
            {
                'id': str(row.id),
                'pad_id': str(row.pad_id),
                'pad_type': row.pad_type,
                'snapshot_reason': row.snapshot_reason,
                'author_id': str(row.author_id) if row.author_id else None,
                'author_type': row.author_type,
                'reason': row.reason,
                'created_at': row.created_at.isoformat(),
            }
            for row in result.all()
        ]

    def to_dict(self):
        return {
            'id': str(self.id),
            'pad_id': str(self.pad_id),
            'pad_type': self.pad_type,
            'snapshot_reason': self.snapshot_reason,
            'author_id': str(self.author_id) if self.author_id else None,
            'author_type': self.author_type,
            'reason': self.reason,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }

    def to_full_dict(self):
        d = self.to_dict()
        d['data'] = self.data
        return d
