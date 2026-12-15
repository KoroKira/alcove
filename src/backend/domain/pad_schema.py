"""Versioned, tolerant schemas for pad content (``pads.data`` JSONB).

Phase D of the Alcove upgrade. Historically ``data`` was an untyped
untyped dict blob whose shape only the frontend knew. This module
gives each pad type a Pydantic model mirroring the frontend interfaces
(``src/frontend/src/pad/*.tsx``, ``fieldTypes.ts``) plus a content
version, and validates writes in *tolerant* mode:

- unknown keys are always accepted (``extra="allow"`` everywhere);
- a shape mismatch never rejects the write: it is logged as a warning
  and the original payload is stored untouched;
- no data migration: legacy pads without ``schema_version`` stay valid.

The point is observability first: once the warning logs are quiet in
production, individual fields can be tightened to hard validation.
"""

import logging
from typing import Any, Dict, List, Literal, Optional, Type, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from domain.json_types import JsonObject, JsonValue

#: Raw pad content as stored in ``pads.data``: a free-form JSON object.
#: The tolerant models below describe the known shape per pad type;
#: unknown keys and unmodelled leaves stay plain JSON values.
PadContent = JsonObject

logger = logging.getLogger(__name__)

#: Current content-schema version, stamped as ``schema_version`` on writes
#: that go through PadWriteService. Bump when a shape changes incompatibly.
PAD_SCHEMA_VERSION = 1

PadType = Literal["canvas", "document", "kanban", "gantt", "latex", "database", "dashboard"]


class _Tolerant(BaseModel):
    """Base model: unknown keys pass through, never stripped."""

    model_config = ConfigDict(extra="allow")


# ── Shared structured-pad field system (frontend fieldTypes.ts) ──────────

FieldType = Literal["text", "number", "date", "select", "checkbox", "url"]
Priority = Literal["none", "low", "medium", "high", "urgent"]


class FieldDef(_Tolerant):
    id: str
    name: str
    type: FieldType
    options: Optional[List[str]] = None


class FieldValue(_Tolerant):
    fieldId: str
    value: Union[str, float, bool, None] = None


class Attachment(_Tolerant):
    id: str
    name: str
    url: str


# ── Per-type content models ───────────────────────────────────────────────


class CanvasData(_Tolerant):
    """Excalidraw scene. Elements stay free-form dicts on purpose: the
    fork owns that format, we only check the envelope."""

    elements: List[JsonObject] = Field(default_factory=list)
    files: Dict[str, JsonValue] = Field(default_factory=dict)
    appState: JsonObject = Field(default_factory=dict)


class DocumentData(_Tolerant):
    content: str = ""
    format: Literal["markdown", "latex"] = "markdown"


class KanbanCard(_Tolerant):
    id: str
    title: str
    desc: Optional[str] = None
    color: Optional[str] = None
    priority: Optional[Priority] = None
    dueDate: Optional[str] = None
    labels: Optional[List[str]] = None
    fields: Optional[List[FieldValue]] = None
    attachments: Optional[List[Attachment]] = None


class KanbanColumn(_Tolerant):
    id: str
    title: str
    color: Optional[str] = None
    cards: List[KanbanCard] = Field(default_factory=list)


class KanbanCardTemplate(_Tolerant):
    id: str
    name: str
    card: JsonObject  # partial KanbanCard, frontend-owned


class KanbanData(_Tolerant):
    columns: List[KanbanColumn] = Field(default_factory=list)
    fieldSchema: Optional[List[FieldDef]] = None
    cardTemplates: Optional[List[KanbanCardTemplate]] = None


class GanttTask(_Tolerant):
    id: str
    name: str
    start: str
    end: str
    progress: float = 0
    color: Optional[str] = None
    milestone: Optional[bool] = None
    priority: Optional[Priority] = None
    assignee: Optional[str] = None
    dependencies: Optional[List[str]] = None
    fields: Optional[List[FieldValue]] = None
    attachments: Optional[List[Attachment]] = None
    desc: Optional[str] = None


class GanttTaskTemplate(_Tolerant):
    id: str
    name: str
    task: JsonObject  # partial GanttTask, frontend-owned


class GanttData(_Tolerant):
    tasks: List[GanttTask] = Field(default_factory=list)
    fieldSchema: Optional[List[FieldDef]] = None
    taskTemplates: Optional[List[GanttTaskTemplate]] = None


class LatexData(_Tolerant):
    source: str = ""


class DbColumn(_Tolerant):
    id: str
    name: str
    # Frontend only guarantees id/name today; type/options may appear.
    type: Optional[str] = None
    options: Optional[List[str]] = None


class DbRow(_Tolerant):
    id: str
    cells: Dict[str, JsonValue] = Field(default_factory=dict)


class DatabaseData(_Tolerant):
    columns: List[DbColumn] = Field(default_factory=list)
    rows: List[DbRow] = Field(default_factory=list)
    groupBy: Optional[str] = None


class DashboardWidget(_Tolerant):
    id: str
    type: str


class DashboardData(_Tolerant):
    """No dashboard pad_type is creatable yet (VALID_PAD_TYPES), but the
    shape is reserved so a future type lands typed from day one."""

    widgets: List[DashboardWidget] = Field(default_factory=list)
    layout: Optional[JsonValue] = None


PAD_DATA_MODELS: Dict[str, Type[_Tolerant]] = {
    "canvas": CanvasData,
    "document": DocumentData,
    "kanban": KanbanData,
    "gantt": GanttData,
    "latex": LatexData,
    "database": DatabaseData,
    "dashboard": DashboardData,
}


def validate_pad_data(
    pad_type: Optional[str],
    data: Any,
    *,
    pad_id: Any = None,
) -> List[str]:
    """Tolerant validation: return warning strings, never raise.

    An empty list means the payload matches the known shape for its type
    (unknown extra keys do not count as warnings). Callers log and store
    the original payload either way.
    """
    if not isinstance(data, dict):
        warnings = [f"data is {type(data).__name__}, expected object"]
        logger.warning("pad schema: pad=%s type=%s %s", pad_id, pad_type, warnings[0])
        return warnings

    model = PAD_DATA_MODELS.get(pad_type or "canvas")
    if model is None:
        warnings = [f"unknown pad_type {pad_type!r}"]
        logger.warning("pad schema: pad=%s %s", pad_id, warnings[0])
        return warnings

    version = data.get("schema_version")
    if version is not None and not isinstance(version, int):
        logger.warning(
            "pad schema: pad=%s type=%s schema_version is %r, expected int",
            pad_id, pad_type, version,
        )
        return [f"schema_version is {version!r}, expected int"]

    try:
        model.model_validate(data)
    except ValidationError as exc:
        warnings = [
            ".".join(str(p) for p in err["loc"]) + f": {err['msg']}"
            for err in exc.errors()[:10]
        ]
        logger.warning(
            "pad schema mismatch (accepted): pad=%s type=%s %s",
            pad_id, pad_type, "; ".join(warnings),
        )
        return warnings
    return []


def stamp_schema_version(data: PadContent) -> PadContent:
    """Return a copy stamped with the current content version.

    Only stamps when absent or older; a newer version from a future
    client is preserved as-is.
    """
    version = data.get("schema_version")
    if isinstance(version, int) and version >= PAD_SCHEMA_VERSION:
        return data
    return {**data, "schema_version": PAD_SCHEMA_VERSION}
