"""Structured mini-previews for dashboard cards (anti-slop lot 2026-12-15).

Pure functions over the stored pad ``data`` dict: no DB, no auth. The
router is responsible for only feeding pads the caller may read (the
``readable_filter`` boundary in ``application.pads``); this module just
truncates real content into a small, JSON-safe summary so a dashboard
card shows what is actually inside the pad instead of a decorative
type icon on a gradient.

Return ``None`` when the pad has no user content yet — the caller
marks it empty and the UI shows a guided empty state.
"""

from typing import Dict, List, Optional

_MAX_TEXT = 80


def _text(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _clip(value: str) -> str:
    value = " ".join(value.split())
    return value if len(value) <= _MAX_TEXT else value[: _MAX_TEXT - 1].rstrip() + "…"


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _kanban(data: dict) -> Optional[Dict]:
    columns = []
    total = 0
    for column in _list(data.get("columns")):
        if not isinstance(column, dict):
            continue
        cards = [
            _clip(_text(card.get("title")))
            for card in _list(column.get("cards"))
            if isinstance(card, dict) and _text(card.get("title"))
        ]
        total += len(_list(column.get("cards")))
        if len(columns) < 3:
            columns.append({
                "title": _clip(_text(column.get("title"))),
                "count": len(_list(column.get("cards"))),
                "cards": cards[:2],
            })
    if total == 0:
        return None
    return {"kind": "kanban", "total": total, "columns": columns}


def _gantt(data: dict) -> Optional[Dict]:
    tasks = []
    total = 0
    for task in _list(data.get("tasks")):
        if not isinstance(task, dict) or not _text(task.get("name")):
            continue
        total += 1
        if len(tasks) < 3:
            tasks.append({
                "name": _clip(_text(task.get("name"))),
                "start": _text(task.get("start"))[:10],
                "end": _text(task.get("end"))[:10],
            })
    if total == 0:
        return None
    return {"kind": "gantt", "total": total, "tasks": tasks}


def _canvas(data: dict) -> Optional[Dict]:
    # Deleted elements stay in the scene for undo/collab, but they are
    # not content: counting them showed « 20 éléments » on a canvas
    # whose every element had been erased (or seeded then removed).
    elements = [
        e for e in _list(data.get("elements"))
        if isinstance(e, dict) and e.get("isDeleted") is not True
    ]
    if not elements:
        return None
    labels: List[str] = []
    for element in elements:
        text = _text(element.get("text"))
        label = element.get("label")
        if not text and isinstance(label, dict):
            text = _text(label.get("text"))
        if text and len(labels) < 4:
            labels.append(_clip(text))
    return {"kind": "canvas", "total": len(elements), "labels": labels}


def _latex(data: dict) -> Optional[Dict]:
    source = _text(data.get("source") or data.get("content"))
    lines = [
        _clip(line)
        for line in source.splitlines()
        if line.strip() and not line.strip().startswith("\\documentclass")
    ]
    if not lines:
        return None
    return {"kind": "latex", "lines": lines[:3]}


def _database(data: dict) -> Optional[Dict]:
    columns = [
        (column.get("id"), _clip(_text(column.get("name"))))
        for column in _list(data.get("columns"))
        if isinstance(column, dict) and column.get("id") and _text(column.get("name"))
    ]
    rows = [r for r in _list(data.get("rows")) if isinstance(r, dict)]
    if not rows:
        return None
    preview_rows = []
    for row in rows[:2]:
        cells = row.get("cells") if isinstance(row.get("cells"), dict) else {}
        preview_rows.append([
            _clip(_text(cells.get(column_id))) for column_id, _ in columns[:4]
        ])
    return {
        "kind": "database",
        "total": len(rows),
        "columns": [name for _, name in columns[:4]],
        "rows": preview_rows,
    }


_BUILDERS = {
    "kanban": _kanban,
    "gantt": _gantt,
    "canvas": _canvas,
    "latex": _latex,
    "database": _database,
}


def build_pad_summary(pad_type: str, data) -> Optional[Dict]:
    """Mini-preview for non-document pads; documents keep their text preview."""
    builder = _BUILDERS.get(pad_type or "canvas")
    if builder is None or not isinstance(data, dict):
        return None
    return builder(data)
