"""Eval fixture: a small synthetic corpus plus labelled queries.

The corpus is invented for this harness (no production or personal data)
and mirrors the shape of a personal workspace: short titled notes, tags,
folders, and a few long generic "bulk import" documents that must not
drown the user's own notes. Queries carry the pad ids a human would
expect back; ``expected`` lists every pad that counts as relevant.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_FIXTURE = Path(__file__).resolve().parent.parent / "eval_data" / "rag_eval_fixture.json"


@dataclass(frozen=True)
class FixturePad:
    id: str
    title: str
    folder: str | None = None
    tags: tuple[str, ...] = ()
    chunks: tuple[str, ...] = ()


@dataclass(frozen=True)
class FixtureQuery:
    id: str
    query: str
    expected: tuple[str, ...]
    category: str = "general"


@dataclass(frozen=True)
class Fixture:
    version: int
    pads: tuple[FixturePad, ...]
    queries: tuple[FixtureQuery, ...] = field(default_factory=tuple)

    @property
    def pad_ids(self) -> set[str]:
        return {p.id for p in self.pads}


def parse_fixture(data: dict) -> Fixture:
    """Validate raw fixture JSON and build the typed fixture."""
    if not isinstance(data, dict):
        raise ValueError("fixture must be a JSON object")
    pads = []
    for raw in data.get("pads") or []:
        pads.append(FixturePad(
            id=str(raw["id"]),
            title=str(raw["title"]),
            folder=raw.get("folder"),
            tags=tuple(str(t) for t in raw.get("tags") or ()),
            chunks=tuple(str(c) for c in raw.get("chunks") or ()),
        ))
    if not pads:
        raise ValueError("fixture has no pads")
    if len({p.id for p in pads}) != len(pads):
        raise ValueError("duplicate pad id in fixture")
    pad_ids = {p.id for p in pads}

    queries = []
    for raw in data.get("queries") or []:
        expected = tuple(str(e) for e in raw.get("expected") or ())
        if not expected:
            raise ValueError(f"query {raw.get('id')!r} has no expected pads")
        unknown = [e for e in expected if e not in pad_ids]
        if unknown:
            raise ValueError(f"query {raw.get('id')!r} expects unknown pads {unknown}")
        queries.append(FixtureQuery(
            id=str(raw["id"]),
            query=str(raw["query"]),
            expected=expected,
            category=str(raw.get("category") or "general"),
        ))
    if not queries:
        raise ValueError("fixture has no queries")
    if len({q.id for q in queries}) != len(queries):
        raise ValueError("duplicate query id in fixture")

    return Fixture(version=int(data.get("version") or 1),
                   pads=tuple(pads), queries=tuple(queries))


def load_fixture(path: str | Path | None = None) -> Fixture:
    path = Path(path) if path else DEFAULT_FIXTURE
    return parse_fixture(json.loads(path.read_text(encoding="utf-8")))
