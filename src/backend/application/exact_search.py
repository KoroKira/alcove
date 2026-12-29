"""Exhaustive current-data counts over one PostgreSQL cursor snapshot."""
import asyncio
import json
import re
import subprocess
import sys
import tempfile
from re import _parser as parser
from uuid import UUID

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from application.errors import ValidationError
from application.pads import PadQueryService, not_sync_block_condition
from application.workspaces import resolve_bound_scope
from database.models import PadStore

MAX_PADS = 1000
MAX_BYTES = 64 * 1024 * 1024
REGEX_SECONDS = 5


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _screen(tree, repeated=False):
    for op, arg in tree:
        if op in (parser.ASSERT, parser.ASSERT_NOT, parser.GROUPREF, parser.GROUPREF_EXISTS):
            raise ValidationError("Regex lookaround and backreferences are forbidden")
        if op in (parser.MIN_REPEAT, parser.MAX_REPEAT, parser.POSSESSIVE_REPEAT):
            if repeated:
                raise ValidationError("Nested regex quantifiers are forbidden")
            _screen(arg[-1], True)
        elif op == parser.SUBPATTERN:
            _screen(arg[-1], repeated)
        elif op == parser.ATOMIC_GROUP:
            _screen(arg, repeated)
        elif op == parser.BRANCH:
            for branch in arg[1]:
                _screen(branch, repeated)


def _compile(query, mode, case_sensitive):
    limit = 200 if mode == "regex" else 500
    if mode not in ("literal", "regex") or not 1 <= len(query) <= limit:
        raise ValidationError(f"Expected literal or regex, 1..{limit} characters, got {len(query)}")
    flags = 0 if case_sensitive else re.I
    try:
        if mode == "regex":
            _screen(parser.parse(query, flags))
        return re.compile(query if mode == "regex" else re.escape(query), flags)
    except (re.error, OverflowError, RecursionError) as exc:
        raise ValidationError("Invalid regex") from exc


# A thread alone cannot interrupt CPython re while it holds the GIL.
# One isolated worker for the whole scan, with no user input in argv.
_WORKER = """
import json, re, sys
stream = sys.stdin.buffer
pattern, flags = json.loads(stream.readline())
rx = re.compile(pattern, flags)
for line in stream:
    print(*(sum(1 for _ in rx.finditer(s)) for s in json.loads(line)))
"""


def _counts(stream, rx, regex):
    stream.seek(0)
    if regex:
        result = subprocess.run(
            [sys.executable, "-I", "-c", _WORKER], stdin=stream,
            stdout=subprocess.PIPE, timeout=REGEX_SECONDS, check=True,
        )
        return [tuple(map(int, line.split())) for line in result.stdout.splitlines()]
    stream.readline()
    return [tuple(sum(1 for _ in rx.finditer(s)) for s in json.loads(line))
            for line in stream]


async def count_exact_occurrences(session, user_id: UUID, *, query, mode="literal",
                                  folder=None, workspace_id=None, case_sensitive=True,
                                  include_zero=False, bound_workspace_id=None):
    rx = _compile(query, mode, case_sensitive)
    scope = await resolve_bound_scope(session, user_id, workspace_id, bound_workspace_id)
    stmt = select(PadStore.id, PadStore.display_name, PadStore.folder, PadStore.data).where(
        PadQueryService.readable_filter(user_id, scope), not_sync_block_condition(),
        PadStore.deleted_at.is_(None),
    )
    if folder is not None:
        stmt = stmt.where(PadStore.folder == folder)
    rows = []
    size = 0
    with tempfile.TemporaryFile() as stream:
        stream.write(json.dumps([rx.pattern, rx.flags]).encode() + b"\n")
        cursor = await session.stream(stmt.order_by(PadStore.id).limit(MAX_PADS + 1)
                                      .execution_options(yield_per=50))
        try:
            async for row in cursor:
                if len(rows) == MAX_PADS:
                    raise ValidationError(f"At least {MAX_PADS + 1} pads, maximum {MAX_PADS}")
                title = row.display_name or ""
                body = "\n".join(_strings(row.data))
                size += len(title.encode()) + len(body.encode())
                if size > MAX_BYTES:
                    raise ValidationError(f"At least {size} bytes, maximum {MAX_BYTES}")
                stream.write(json.dumps([body, title], ensure_ascii=False).encode() + b"\n")
                rows.append(dict(pad_id=str(row.id), display_name=title, folder=row.folder))
        finally:
            await cursor.close()
        try:
            work = run_in_threadpool(_counts, stream, rx, mode == "regex")
            counts = await asyncio.wait_for(work, REGEX_SECONDS) if mode == "regex" else await work
        except (asyncio.TimeoutError, subprocess.TimeoutExpired) as exc:
            raise ValidationError("regex_timeout") from exc
    for row, (body_count, title_count) in zip(rows, counts, strict=True):
        row.update(occurrences=body_count, title_occurrences=title_count,
                   total=body_count + title_count)
    results = [r for r in rows if include_zero or r["total"]]
    results.sort(key=lambda r: (-r["occurrences"], r["display_name"]))
    return dict(query=query, mode=mode, case_sensitive=case_sensitive, folder=folder,
                workspace_id=str(scope) if scope else None, pads_scanned=len(rows),
                pads_with_matches=sum(r["total"] > 0 for r in rows),
                total_occurrences=sum(r["total"] for r in rows), results=results)
