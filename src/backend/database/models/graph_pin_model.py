"""User-pinned graph positions (#343 tranche 2).

The graph layout is deterministic and computed client-side, but a pad
the user drags by hand must stay where they put it: on reload, and on
another device. One row per (user, scope, pad) stores only the two
coordinates the user chose -- never pad content, never a title.

``scope_key`` is the graph scope the pin was placed in: ``"all"`` for
the unscoped ("Tous") graph, otherwise the workspace UUID as text.
Layout coordinates depend on the node set, so a pin placed in one
scope must not be replayed verbatim in another.

Bounded by construction (enforced in routers/pad_router.py): at most
2000 pins per user and scope, coordinates finite and within
+/-1_000_000 (the deterministic layout spans a few thousand units).
ON DELETE CASCADE both ways: erasing the account or purging the pad
erases the pin; a soft-deleted pad keeps its pin so restoring it from
the trash also restores its place on the map.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from .base_model import Base, SCHEMA_NAME

GRAPH_PIN_COORD_LIMIT = 1_000_000
GRAPH_PIN_MAX_PER_SCOPE = 2000
GRAPH_PIN_BATCH_MAX = 500
GRAPH_PIN_SCOPE_ALL = "all"


class GraphPinStore(Base):
    __tablename__ = "graph_pins"
    __table_args__ = (
        CheckConstraint(
            f"x >= {-GRAPH_PIN_COORD_LIMIT} AND x <= {GRAPH_PIN_COORD_LIMIT}",
            name="ck_graph_pins_x_bounded",
        ),
        CheckConstraint(
            f"y >= {-GRAPH_PIN_COORD_LIMIT} AND y <= {GRAPH_PIN_COORD_LIMIT}",
            name="ck_graph_pins_y_bounded",
        ),
        {"schema": SCHEMA_NAME},
    )

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope_key = Column(String(36), primary_key=True)
    pad_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.pads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    x = Column(Float, nullable=False)
    y = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
