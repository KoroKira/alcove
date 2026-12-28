"""Versioned schemas for pad content (``pads.data`` JSONB), hardened (#27).

Historically ``data`` was an untyped dict blob whose shape only the
frontend knew. This module gives each pad type a Pydantic model mirroring
the frontend interfaces (``src/frontend/src/pad/*.tsx``, ``fieldTypes.ts``)
plus a content version.

Two modes, deliberately asymmetric so no existing pad can break:

- **Write** (``enforce_pad_data``): strict. A malformed payload is
  rejected with a clear, path-qualified error (callers turn it into a
  422) *unless* the same deviation already exists in the stored payload
  being replaced. Legacy pads therefore stay editable: pre-existing
  deviations are tolerated (and logged), only *new* deviations reject.
  Unknown keys are always accepted and preserved verbatim.
- **Read** (``validate_pad_data`` / ``note_legacy_deviation``): tolerant.
  Stored content is returned untouched whatever its shape; deviations
  are logged once per pad/signature as structured, countable warnings.

Log lines never contain content values, only ``path:code`` pairs, so
they are safe to aggregate (``grep -c pad_schema_legacy_deviation``).

No data migration: legacy pads without ``schema_version`` stay valid.
"""

import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Literal, Optional, Type, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from domain.json_types import JsonObject, JsonValue

#: Raw pad content as stored in ``pads.data``: a free-form JSON object.
#: The models below describe the known shape per pad type; unknown keys
#: and unmodelled leaves stay plain JSON values.
PadContent = JsonObject

logger = logging.getLogger(__name__)

#: Current content-schema version, stamped as ``schema_version`` on writes
#: that go through PadWriteService. Bump when a shape changes incompatibly.
PAD_SCHEMA_VERSION = 1

# Synchronized-block source type (#464, application.sync_blocks).
SYNC_BLOCK_PAD_TYPE = "sync_block"

PadType = Literal["canvas", "document", "kanban", "gantt", "latex", "database", "dashboard", "sync_block"]

#: Cap on reported issues so a pathological payload cannot produce a
#: megabyte error message / log line. The count stays exact in logs.
MAX_REPORTED_ISSUES = 50

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ].*)?$", re.DOTALL)


class _Tolerant(BaseModel):
    """Base model: unknown keys pass through, never stripped."""

    model_config = ConfigDict(extra="allow")


# ── Shared structured-pad field system (frontend fieldTypes.ts) ──────────

FieldType = Literal["text", "number", "date", "select", "checkbox", "url"]
Priority = Literal["none", "low", "medium", "high", "urgent"]


class FieldDef(_Tolerant):
    id: str = Field(min_length=1)
    name: str
    type: FieldType
    options: Optional[List[str]] = None


class FieldValue(_Tolerant):
    fieldId: str = Field(min_length=1)
    value: Union[str, float, bool, None] = None


class Attachment(_Tolerant):
    id: str = Field(min_length=1)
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


class SyncBlockData(_Tolerant):
    """Synchronized-block source (#464): markdown fragment + marker.

    The pad_type itself is the type; ``sync_block`` carries the marker
    version so a future shape change stays detectable in stored data.
    """

    content: str = ""
    format: Literal["markdown"] = "markdown"
    sync_block: Optional[JsonObject] = None


class KanbanCard(_Tolerant):
    id: str = Field(min_length=1)
    title: str
    desc: Optional[str] = None
    color: Optional[str] = None
    priority: Optional[Priority] = None
    dueDate: Optional[str] = None
    labels: Optional[List[str]] = None
    fields: Optional[List[FieldValue]] = None
    attachments: Optional[List[Attachment]] = None


class KanbanColumn(_Tolerant):
    id: str = Field(min_length=1)
    title: str
    color: Optional[str] = None
    cards: List[KanbanCard] = Field(default_factory=list)


class KanbanCardTemplate(_Tolerant):
    id: str = Field(min_length=1)
    name: str
    card: JsonObject  # partial KanbanCard, frontend-owned


class KanbanData(_Tolerant):
    columns: List[KanbanColumn] = Field(default_factory=list)
    fieldSchema: Optional[List[FieldDef]] = None
    cardTemplates: Optional[List[KanbanCardTemplate]] = None


class GanttTask(_Tolerant):
    id: str = Field(min_length=1)
    name: str
    start: str
    end: str
    progress: float = Field(default=0, ge=0, le=100)
    color: Optional[str] = None
    milestone: Optional[bool] = None
    priority: Optional[Priority] = None
    assignee: Optional[str] = None
    dependencies: Optional[List[str]] = None
    fields: Optional[List[FieldValue]] = None
    attachments: Optional[List[Attachment]] = None
    desc: Optional[str] = None


class GanttTaskTemplate(_Tolerant):
    id: str = Field(min_length=1)
    name: str
    task: JsonObject  # partial GanttTask, frontend-owned


class GanttData(_Tolerant):
    tasks: List[GanttTask] = Field(default_factory=list)
    fieldSchema: Optional[List[FieldDef]] = None
    taskTemplates: Optional[List[GanttTaskTemplate]] = None


class LatexData(_Tolerant):
    source: str = ""


class DbColumn(_Tolerant):
    id: str = Field(min_length=1)
    name: str
    # Frontend only guarantees id/name today; type/options may appear.
    type: Optional[str] = None
    options: Optional[List[str]] = None


class DbRow(_Tolerant):
    id: str = Field(min_length=1)
    cells: Dict[str, JsonValue] = Field(default_factory=dict)


class DatabaseData(_Tolerant):
    columns: List[DbColumn] = Field(default_factory=list)
    rows: List[DbRow] = Field(default_factory=list)
    groupBy: Optional[str] = None


class DashboardWidget(_Tolerant):
    id: str = Field(min_length=1)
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
    "sync_block": SyncBlockData,
}


# ── Issue collection (pure, no logging, no raising) ──────────────────────


@dataclass(frozen=True)
class SchemaIssue:
    """One shape deviation. ``message`` never embeds the offending value."""

    path: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"

    @property
    def signature(self) -> str:
        """Countable log token, e.g. ``columns.0.cards:list_type``."""
        return f"{self.path}:{self.code}"

    @property
    def legacy_key(self) -> "tuple[str, str]":
        """Index-insensitive identity for legacy matching.

        ``columns.0.cards.2.title`` and ``columns.1.cards.0.title`` are
        the same kind of deviation: reordering/deleting siblings must
        not turn a tolerated legacy deviation into a blocking one.
        """
        stripped = re.sub(r"\.\d+(?=\.|$)", ".*", self.path)
        return (stripped, self.code)

    def as_dict(self) -> Dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


class PadDataValidationError(ValueError):
    """Raised by ``enforce_pad_data`` for new (non-legacy) deviations."""

    def __init__(self, pad_type: Optional[str], issues: List[SchemaIssue]):
        self.pad_type = pad_type
        self.issues = issues
        shown = "; ".join(str(i) for i in issues[:10])
        extra = f" (+{len(issues) - 10} more)" if len(issues) > 10 else ""
        super().__init__(
            f"Invalid {pad_type or 'canvas'} pad content: {shown}{extra}"
        )


def _parse_date(value: Any) -> Optional[date]:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _duplicate_issues(
    items: Iterable[Any], path_of: Any, label: str
) -> List[SchemaIssue]:
    seen: set = set()
    issues: List[SchemaIssue] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            continue  # shape errors already reported by the model
        if item_id in seen:
            issues.append(SchemaIssue(
                path_of(index), "duplicate_id", f"duplicate {label} id",
            ))
        seen.add(item_id)
    return issues


def _semantic_issues(pad_type: str, data: Dict[str, Any]) -> List[SchemaIssue]:
    """Checks Pydantic cannot express: dates, ordering, duplicate ids.

    Every access is guarded: malformed structure is already reported by
    the model pass and must not crash this one.
    """
    issues: List[SchemaIssue] = []

    if pad_type == "kanban":
        columns = data.get("columns")
        if isinstance(columns, list):
            issues += _duplicate_issues(
                columns, lambda i: f"columns.{i}.id", "column")
            all_cards: List[Any] = []
            for col_index, column in enumerate(columns):
                if not isinstance(column, dict):
                    continue
                cards = column.get("cards")
                if not isinstance(cards, list):
                    continue
                for card_index, card in enumerate(cards):
                    all_cards.append((col_index, card_index, card))
                    if isinstance(card, dict):
                        due = card.get("dueDate")
                        if due not in (None, "") and _parse_date(due) is None:
                            issues.append(SchemaIssue(
                                f"columns.{col_index}.cards.{card_index}.dueDate",
                                "invalid_date",
                                "dueDate must be an ISO date (YYYY-MM-DD)",
                            ))
            seen_cards: set = set()
            for col_index, card_index, card in all_cards:
                if not isinstance(card, dict):
                    continue
                card_id = card.get("id")
                if not isinstance(card_id, str) or not card_id:
                    continue
                if card_id in seen_cards:
                    issues.append(SchemaIssue(
                        f"columns.{col_index}.cards.{card_index}.id",
                        "duplicate_id", "duplicate card id",
                    ))
                seen_cards.add(card_id)

    elif pad_type == "gantt":
        tasks = data.get("tasks")
        if isinstance(tasks, list):
            issues += _duplicate_issues(
                tasks, lambda i: f"tasks.{i}.id", "task")
            for index, task in enumerate(tasks):
                if not isinstance(task, dict):
                    continue
                start = _parse_date(task.get("start"))
                end = _parse_date(task.get("end"))
                if isinstance(task.get("start"), str) and start is None:
                    issues.append(SchemaIssue(
                        f"tasks.{index}.start", "invalid_date",
                        "start must be an ISO date (YYYY-MM-DD)",
                    ))
                if isinstance(task.get("end"), str) and end is None:
                    issues.append(SchemaIssue(
                        f"tasks.{index}.end", "invalid_date",
                        "end must be an ISO date (YYYY-MM-DD)",
                    ))
                if start is not None and end is not None and end < start:
                    issues.append(SchemaIssue(
                        f"tasks.{index}.end", "end_before_start",
                        "end must not be before start",
                    ))

    elif pad_type == "database":
        columns = data.get("columns")
        if isinstance(columns, list):
            issues += _duplicate_issues(
                columns, lambda i: f"columns.{i}.id", "column")
        rows = data.get("rows")
        if isinstance(rows, list):
            issues += _duplicate_issues(rows, lambda i: f"rows.{i}.id", "row")

    if pad_type in ("kanban", "gantt"):
        schema = data.get("fieldSchema")
        if isinstance(schema, list):
            issues += _duplicate_issues(
                schema, lambda i: f"fieldSchema.{i}.id", "field")

    return issues


def collect_pad_data_issues(
    pad_type: Optional[str], data: Any
) -> List[SchemaIssue]:
    """All shape deviations of ``data`` for ``pad_type``. Never raises."""
    if not isinstance(data, dict):
        return [SchemaIssue(
            "$", "not_object",
            f"data must be an object, got {type(data).__name__}",
        )]

    effective_type = pad_type or "canvas"
    model = PAD_DATA_MODELS.get(effective_type)
    if model is None:
        return [SchemaIssue(
            "$", "unknown_pad_type", f"unknown pad_type {pad_type!r}",
        )]

    issues: List[SchemaIssue] = []
    version = data.get("schema_version")
    if version is not None and (
        isinstance(version, bool) or not isinstance(version, int) or version < 0
    ):
        issues.append(SchemaIssue(
            "schema_version", "invalid_schema_version",
            "schema_version must be a non-negative integer",
        ))

    try:
        model.model_validate(data)
    except ValidationError as exc:
        for err in exc.errors():
            path = ".".join(str(p) for p in err["loc"]) or "$"
            issues.append(SchemaIssue(path, str(err["type"]), str(err["msg"])))

    issues += _semantic_issues(effective_type, data)
    return issues[:MAX_REPORTED_ISSUES]


def _log_issues(
    event: str,
    pad_id: Any,
    pad_type: Optional[str],
    source: str,
    issues: List[SchemaIssue],
) -> None:
    logger.warning(
        "%s pad_id=%s pad_type=%s source=%s issue_count=%d issues=%s",
        event, pad_id, pad_type, source, len(issues),
        ",".join(i.signature for i in issues),
    )


# ── Write path: strict, legacy-aware ─────────────────────────────────────


def enforce_pad_data(
    pad_type: Optional[str],
    data: Any,
    *,
    pad_id: Any = None,
    existing: Any = None,
    source: str = "write",
) -> List[str]:
    """Strict write validation with legacy tolerance.

    Returns warning strings for tolerated legacy deviations (possibly
    empty). Raises :class:`PadDataValidationError` when ``data``
    introduces a deviation that is not already present in ``existing``
    (the stored payload being replaced; ``None`` on creation, where
    every deviation is new). Matching is a multiset on index-insensitive
    ``(path, code)`` keys: fixing or moving a legacy deviation is fine,
    adding another one of the same kind is not.

    The payload itself is never mutated or normalised: unknown keys and
    legacy shapes round-trip verbatim.
    """
    issues = collect_pad_data_issues(pad_type, data)
    if not issues:
        return []

    legacy: Counter = Counter()
    if existing is not None:
        legacy = Counter(
            issue.legacy_key
            for issue in collect_pad_data_issues(pad_type, existing)
        )

    tolerated: List[SchemaIssue] = []
    blocking: List[SchemaIssue] = []
    for issue in issues:
        # A non-object payload can never be a legacy round-trip: the
        # stored shape is always an object, so replacing it with a
        # scalar/list would destroy the pad structure.
        if issue.code != "not_object" and legacy[issue.legacy_key] > 0:
            legacy[issue.legacy_key] -= 1
            tolerated.append(issue)
        else:
            blocking.append(issue)

    if tolerated:
        _log_issues(
            "pad_schema_legacy_deviation", pad_id, pad_type, source, tolerated)
    if blocking:
        _log_issues(
            "pad_schema_rejected", pad_id, pad_type, source, blocking)
        raise PadDataValidationError(pad_type, blocking)
    return [str(i) for i in tolerated]


# ── Read path: tolerant, observable ──────────────────────────────────────

#: (pad_id, signature) pairs already logged by the read path in this
#: process, so opening a legacy pad repeatedly does not spam the logs.
#: Bounded: cleared wholesale when full (a re-log is harmless).
_logged_read_deviations: set = set()


def note_legacy_deviation(
    pad_type: Optional[str], data: Any, *, pad_id: Any = None
) -> List[str]:
    """Read-path check: log stored deviations once, never raise/mutate."""
    issues = collect_pad_data_issues(pad_type, data)
    if not issues:
        return []
    signature = (str(pad_id), ",".join(i.signature for i in issues))
    if signature not in _logged_read_deviations:
        if len(_logged_read_deviations) >= 1000:
            _logged_read_deviations.clear()
        _logged_read_deviations.add(signature)
        _log_issues(
            "pad_schema_legacy_deviation", pad_id, pad_type, "read", issues)
    return [str(i) for i in issues]


def validate_pad_data(
    pad_type: Optional[str],
    data: Any,
    *,
    pad_id: Any = None,
) -> List[str]:
    """Tolerant validation: return warning strings, never raise.

    Kept for read/template paths where rejecting would break existing
    content. Write paths must use :func:`enforce_pad_data` instead.
    """
    issues = collect_pad_data_issues(pad_type, data)
    if issues:
        logger.warning(
            "pad schema mismatch (accepted): pad=%s type=%s "
            "issue_count=%d issues=%s",
            pad_id, pad_type, len(issues),
            ",".join(i.signature for i in issues),
        )
    return [str(i) for i in issues]


def stamp_schema_version(data: PadContent) -> PadContent:
    """Return a copy stamped with the current content version.

    Only stamps when absent or older; a newer version from a future
    client is preserved as-is.
    """
    version = data.get("schema_version")
    if isinstance(version, int) and not isinstance(version, bool) \
            and version >= PAD_SCHEMA_VERSION:
        return data
    return {**data, "schema_version": PAD_SCHEMA_VERSION}
