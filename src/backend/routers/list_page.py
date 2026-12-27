"""Opaque continuation tokens scoped to one list and reader."""
import base64
import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query

Limit = Annotated[int | None, Query(ge=1, le=200)]


def encode(scope, count, position=None):
    key = [position[0].isoformat(), str(position[1])] if position else None
    raw = json.dumps([scope, count, key], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode(cursor, scope, limit, *, folders=False):
    if cursor is None:
        return 0, None
    try:
        if limit is None or len(cursor) > 512:
            raise ValueError
        tag, count, key = json.loads(base64.urlsafe_b64decode(cursor))
        if tag != scope or type(count) is not int or not 0 < count < 2**63:
            raise ValueError
        position = None if folders else (datetime.fromisoformat(key[0]), UUID(key[1]))
        if encode(scope, count, position) != cursor:
            raise ValueError
        return count, position
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, OverflowError):
        raise HTTPException(422, "Invalid cursor") from None


def page(name, items, total, cursor=None):
    return {name: items, "total": total, "has_more": cursor is not None, "next_cursor": cursor}
