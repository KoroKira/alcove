"""Markdown rendering of pads for ``alcove export --format markdown``.

Best-effort and lossless-ish: document/LaTeX content is emitted verbatim,
structured pads (kanban/gantt/database/canvas) get a readable projection,
and anything unrecognised falls back to a fenced JSON block.
"""

from __future__ import annotations

import json
from typing import Any


def _label(item: Any, *keys: str) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in keys:
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _header(pad: dict[str, Any]) -> list[str]:
    lines = [f"# {pad.get('display_name') or 'Untitled'}", ""]
    meta = [
        ("ID", pad.get("id")),
        ("Type", pad.get("pad_type")),
        ("Updated", pad.get("updated_at")),
        ("Folder", pad.get("folder")),
        ("Tags", ", ".join(pad.get("tags") or []) or None),
    ]
    for key, value in meta:
        if value:
            lines.append(f"- {key}: {value}")
    lines.append("")
    return lines


def _body(pad_type: str, data: dict[str, Any]) -> str:
    if pad_type == "document":
        content = data.get("content")
        if isinstance(content, str):
            return content.rstrip() + "\n"
    if pad_type == "latex":
        source = data.get("source")
        if isinstance(source, str):
            return f"```latex\n{source.rstrip()}\n```\n"
    if pad_type == "kanban" and isinstance(data.get("columns"), list):
        out: list[str] = []
        for column in data["columns"]:
            if not isinstance(column, dict):
                continue
            out.append(f"## {_label(column, 'title', 'name') or 'Column'}")
            out.append("")
            for card in column.get("cards") or []:
                text = _label(card, "title", "text", "name", "content")
                if text:
                    out.append(f"- {text}")
            out.append("")
        return "\n".join(out).rstrip() + "\n"
    if pad_type == "gantt" and isinstance(data.get("tasks"), list):
        out = []
        for task in data["tasks"]:
            name = _label(task, "name", "title", "text")
            if not name:
                continue
            start = _label(task, "start", "startDate", "start_date")
            end = _label(task, "end", "endDate", "end_date")
            span = f" ({start} → {end})" if start or end else ""
            out.append(f"- {name}{span}")
        return "\n".join(out) + "\n" if out else ""
    if pad_type == "canvas" and isinstance(data.get("elements"), list):
        texts = [
            element["text"].strip()
            for element in data["elements"]
            if isinstance(element, dict)
            and element.get("type") == "text"
            and isinstance(element.get("text"), str)
            and element["text"].strip()
        ]
        if texts:
            return "\n\n".join(texts) + "\n"
    # database and anything else: keep the data, verbatim.
    payload = {k: v for k, v in data.items() if k not in ("updated_at",)}
    return "```json\n" + json.dumps(payload, indent=2, ensure_ascii=False) + "\n```\n"


def render_pad_markdown(response: dict[str, Any]) -> str:
    """Render a ``GET /api/v1/pads/{id}`` response as markdown."""
    pad = response.get("pad") or {}
    content = response.get("content") or {}
    data = content.get("data") or {}
    pad_type = str(pad.get("pad_type") or content.get("pad_type") or "")
    header = "\n".join(_header(pad))
    body = _body(pad_type, data)
    if not body:
        return header
    # _header ends with one blank line; markdown needs a full empty
    # line between the metadata list and the body.
    return header + "\n" + body


def render_workspace_markdown(pads: list[dict[str, Any]]) -> str:
    """Render the pad list as a markdown index."""
    lines = ["# Alcove workspace", "", f"{len(pads)} pad(s)", ""]
    for pad in pads:
        name = pad.get("display_name") or "Untitled"
        details = " · ".join(
            str(value)
            for value in (pad.get("pad_type"), pad.get("folder"), pad.get("updated_at"))
            if value
        )
        suffix = f" — {details}" if details else ""
        lines.append(f"- {name}{suffix} (`{pad.get('id')}`)")
    return "\n".join(lines) + "\n"
