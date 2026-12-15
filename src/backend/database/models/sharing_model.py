"""Folder grants and guest share links (issue #63).

Folders are not rows of their own: a pad carries a folder *name* and each
user carries their folder list, so a folder grant is keyed by
``(owner_id, folder)`` and inherited by every pad of that owner currently
in that folder. Moving a pad out of the folder drops the inheritance;
moving one in grants it. That matches how folders already behave.

Share links are guest grants: the raw token is shown once at creation and
only its SHA-256 digest is stored. A link targets exactly one pad or one
``(owner_id, folder)`` pair and carries at most the commenter role.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME

GRANTABLE_ROLE_SQL = "role IN ('viewer', 'commenter', 'editor', 'admin')"


class FolderMemberStore(Base, BaseModel):
    """A user's role on every pad in one owner's folder."""

    __tablename__ = "folder_members"
    __table_args__ = (
        UniqueConstraint(
            "owner_id", "folder", "user_id", name="uq_folder_members_owner_folder_user"
        ),
        CheckConstraint(GRANTABLE_ROLE_SQL, name="ck_folder_members_role"),
        Index("ix_folder_members_owner_folder", "owner_id", "folder"),
        Index("ix_folder_members_user_id", "user_id"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    folder = Column(String(80), nullable=False)
    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role = Column(String(20), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class ShareLinkStore(Base, BaseModel):
    """An expiring, revocable guest link for one pad or one folder."""

    __tablename__ = "share_links"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_share_links_token_hash"),
        CheckConstraint("role IN ('viewer', 'commenter')", name="ck_share_links_role"),
        CheckConstraint(
            "(pad_id IS NOT NULL AND folder IS NULL)"
            " OR (pad_id IS NULL AND folder IS NOT NULL)",
            name="ck_share_links_target",
        ),
        Index("ix_share_links_pad_id", "pad_id"),
        Index("ix_share_links_owner_folder", "owner_id", "folder"),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        nullable=True,
    )
    folder = Column(String(80), nullable=True)
    token_hash = Column(String(64), nullable=False)
    role = Column(String(20), nullable=False, default="viewer")
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="SET NULL"),
        nullable=True,
    )


__all__ = ["FolderMemberStore", "ShareLinkStore"]
