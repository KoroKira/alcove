"""User-pinned graph positions (#343 tranche 2).

The graph layout is deterministic and computed client-side, but a pad
the user drags by hand must stay where they put it: on reload, and on
another device. One row per (user, scope, pad) stores only the two
coordinates the user chose -- never pad content, never a title.

``scope_key`` is the graph scope the pin was placed in: ``"all"`` for
the unscoped ("Tous") graph, otherwise the workspace UUID as text.
A theme drill-down (#343) appends ``"|tag:<label>"`` / ``"|term:<label>"``:
its layout is computed on the theme's pads only, so a position chosen
there is its own map, distinct from the whole-library one and from
every other theme. Layout coordinates depend on the node set, so a
pin placed in one scope must not be replayed verbatim in another.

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
    Integer,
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
# "all"/workspace UUID (<= 36) + "|" + kind (<= 4) + ":" + label (<= 80).
GRAPH_PIN_SCOPE_KEY_MAX = 160

# Theme pins (#343): a theme the user pinned in the themes-first
# graph level keeps its place at the top of the themes panel, in pin
# order, across reloads and devices. Bounded like pad pins: at most
# 24 per user and scope (the panel itself shows at most 48 themes),
# label at most 80 chars (the graph theme filter bound). Only the
# kind + label the user pinned are stored, never pad content.
GRAPH_THEME_PIN_MAX_PER_SCOPE = 24
GRAPH_THEME_PIN_LABEL_MAX = 80
GRAPH_THEME_PIN_MIN_COUNT = 3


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
    scope_key = Column(String(GRAPH_PIN_SCOPE_KEY_MAX), primary_key=True)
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


class GraphThemePinStore(Base):
    """One pinned graph theme per (user, scope, kind, label).

    ``position`` is the pin order (append on pin, gaps after unpin are
    harmless: ordering only). A pinned theme that later drops below
    the theme floor (or vanishes) keeps its row so the panel can say
    so honestly and offer unpinning, instead of silently forgetting
    the user's choice. ON DELETE CASCADE on the user only: a theme
    is not a row, it is a tag/term carried by pads.
    """

    __tablename__ = "graph_theme_pins"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('tag', 'term')",
            name="ck_graph_theme_pins_kind",
        ),
        CheckConstraint(
            "position >= 0",
            name="ck_graph_theme_pins_position_bounded",
        ),
        {"schema": SCHEMA_NAME},
    )

    user_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope_key = Column(String(36), primary_key=True)
    kind = Column(String(4), primary_key=True)
    label = Column(String(GRAPH_THEME_PIN_LABEL_MAX), primary_key=True)
    position = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
