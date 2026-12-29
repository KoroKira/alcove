"""Per-folder concept-graph opt-in and per-user concept hides (#498).

Recall's auto-connected concept graph (9,148 Wikipedia-derived nodes on
one real library) is encumbered and never asked for; Alcove's content
concepts (#341/#343, ``services.content_terms``) are already local,
deterministic and bounded, but today they aggregate over the whole
readable graph with no opt-in. #498 adds a folder-scoped opt-in layer
on top of that same extraction: concepts are computed and exposed for
a folder's pads only when its owner has explicitly turned it on here.

Folders are not rows of their own (issue #63): a pad carries a folder
*name*, so both tables below are keyed by ``(owner_id, folder)``,
exactly like ``FolderMemberStore`` / ``ShareLinkStore``
(``sharing_model.py``). Default (no row) is **disabled** -- the
inverse of ``NotificationStore``'s "missing row = enabled" convention,
deliberate here: a folder, existing or brand new, never gets concepts
until its owner turns them on.

Both tables are owner-only in this lot: only the folder's owner can
read, toggle or hide anything here (no folder-member/workspace
extension yet -- see ``application/folder_concepts.py``). Renaming or
deleting a folder (``application.trash_folders``) moves or drops these
rows in the same transaction as every other folder-keyed table, so a
setting or a hidden label never survives under a vanished name.
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME

FOLDER_CONCEPT_NAME_MAX = 80
# Bounded well past MAX_CONTENT_CONCEPTS (18): a user could in theory
# hide every concept a folder will ever surface across many reindexes
# without ever approaching this; it exists only so the table itself
# cannot grow unbounded under misuse.
GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER = 200


class FolderConceptSettingStore(Base):
    """One owner's opt-in flag for one of their folders. Missing = off."""

    __tablename__ = "folder_concept_settings"
    __table_args__ = ({"schema": SCHEMA_NAME},)

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    folder = Column(String(FOLDER_CONCEPT_NAME_MAX), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class GraphConceptHideStore(Base):
    """One concept label the owner hid from one of their folders.

    Hiding never deletes a pad, a wikilink or the opt-in itself: it
    only removes one label from the concepts this folder's graph
    returns, until unhidden. Re-enabling the folder's opt-in after a
    disable keeps previously hidden labels hidden (#498 "réactivation
    cohérente").
    """

    __tablename__ = "graph_concept_hides"
    __table_args__ = (
        Index(
            "ix_graph_concept_hides_owner_folder",
            "owner_id", "folder",
        ),
        {"schema": SCHEMA_NAME},
    )

    owner_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    folder = Column(String(FOLDER_CONCEPT_NAME_MAX), primary_key=True)
    label = Column(String(FOLDER_CONCEPT_NAME_MAX), primary_key=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


__all__ = [
    "FolderConceptSettingStore",
    "GraphConceptHideStore",
    "FOLDER_CONCEPT_NAME_MAX",
    "GRAPH_CONCEPT_HIDE_MAX_PER_FOLDER",
]
