"""In-app notifications and per-type preferences (issue #74).

A notification is a structured event, not rendered text: ``type`` plus a
small JSON ``payload`` (pad name snapshot, role, actor name, ...) let the
frontend render it in the reader's language. ``actor_type`` distinguishes
human actions from agent/API-token writes so the center can label them.

``pad_id`` is ON DELETE SET NULL and the pad name is snapshotted in the
payload, so history survives pad deletion. Preferences are one row per
(user, type); a missing row means "enabled" (the default for every type).
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.types import DateTime

from .base_model import Base, BaseModel, SCHEMA_NAME

NOTIFICATION_TYPES = (
    "pad_shared",
    "pad_share_removed",
    "agent_write",
    "invitation_request",
    "invitation_accepted",
    # #262: a key ceiling crossed 80 % / reached 100 % for the day.
    "key_budget",
    # #260: an agent write is waiting for human approval.
    "agent_approval",
    # Reserved for future emitters; preferences already cover them so the
    # settings UI does not change when comments/mentions land.
    "mention",
    "comment",
)

ACTOR_TYPES = ("user", "agent", "system")


class NotificationStore(Base, BaseModel):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "type IN (%s)" % ", ".join("'%s'" % t for t in NOTIFICATION_TYPES),
            name="ck_notifications_type",
        ),
        CheckConstraint(
            "actor_type IN ('user', 'agent', 'system')",
            name="ck_notifications_actor_type",
        ),
        Index("ix_notifications_user_created", "user_id", "created_at"),
        Index("ix_notifications_user_read", "user_id", "read_at"),
        {"schema": SCHEMA_NAME},
    )

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    type = Column(String(40), nullable=False)
    actor_user_id = Column(PGUUID(as_uuid=True), nullable=True)
    actor_type = Column(String(10), nullable=False, default="user")
    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="SET NULL"),
        nullable=True,
    )
    payload = Column(JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict)
    read_at = Column(DateTime(timezone=True), nullable=True)


class NotificationPreferenceStore(Base, BaseModel):
    __tablename__ = "notification_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "type", name="uq_notification_prefs_user_type"),
        CheckConstraint(
            "type IN (%s)" % ", ".join("'%s'" % t for t in NOTIFICATION_TYPES),
            name="ck_notification_prefs_type",
        ),
        Index("ix_notification_prefs_user", "user_id"),
        {"schema": SCHEMA_NAME},
    )

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    type = Column(String(40), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)


__all__ = ["NotificationStore", "NotificationPreferenceStore", "NOTIFICATION_TYPES", "ACTOR_TYPES"]
