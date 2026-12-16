"""Multi-workspace model (issue #62, lots 1-2).

A workspace is a named container a user belongs to with a role
(owner/admin/editor/viewer). Every user has exactly one default
(``is_default``) workspace: the migration backfills it for existing
users and assigns their legacy pads to it, so the pre-#62 behaviour
(one personal space) is preserved bit for bit. ``pads.workspace_id``
and ``users.active_workspace_id`` are nullable on purpose. Lot 2
scopes pad/search/RAG/export/MCP reads when the caller supplies a
``workspace_id`` (membership checked, non-member 404); without one the
pre-#62 unscoped behaviour is unchanged.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, BaseModel, SCHEMA_NAME

WORKSPACE_ROLES = ("owner", "admin", "editor", "viewer")


class WorkspaceStore(Base, BaseModel):
    """A workspace; ``owner_id`` is its creator (SET NULL if they go)."""

    __tablename__ = "workspaces"
    __table_args__ = (
        Index("ix_workspaces_owner_id", "owner_id"),
        # One default workspace per owner, enforced by the database.
        Index(
            "uq_workspaces_one_default_per_owner",
            "owner_id",
            unique=True,
            postgresql_where=text("is_default"),
            sqlite_where=text("is_default"),
        ),
        {"schema": SCHEMA_NAME},
    )

    name = Column(String(80), nullable=False)
    description = Column(Text, nullable=True, default=None)
    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_default = Column(Boolean, nullable=False, default=False)


class WorkspaceMemberStore(Base, BaseModel):
    """A user's role inside a workspace (#62)."""

    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_ws_user"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'editor', 'viewer')",
            name="ck_workspace_members_role",
        ),
        Index("ix_workspace_members_workspace_id", "workspace_id"),
        Index("ix_workspace_members_user_id", "user_id"),
        {"schema": SCHEMA_NAME},
    )

    workspace_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role = Column(String(20), nullable=False)


__all__ = ["WORKSPACE_ROLES", "WorkspaceMemberStore", "WorkspaceStore"]
