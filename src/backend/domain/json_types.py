"""Shared JSON value types for intrinsically dynamic payloads.

Pad content (``pads.data`` JSONB), session records and similar blobs are
free-form JSON: their *envelope* is known, their leaves are not. These
aliases say exactly that instead of an untyped dict:

- ``JsonValue`` is Pydantic's recursive JSON type (str / int / float /
  bool / None / list / dict), re-exported so domain code has one import
  site. A hand-rolled recursive alias cannot be used here: Pydantic
  rejects implicit recursive aliases, and the PEP 695 ``type`` syntax
  needs Python 3.12 while the production image is 3.11.
- ``JsonObject`` is a JSON object: string keys, JSON values.

Known shapes on top of these live in ``domain.pad_schema`` (tolerant
per-pad-type models); anything not modelled there stays ``JsonValue``
on purpose, never a fake ``TypedDict``.
"""

from typing import Dict

from pydantic import JsonValue

JsonObject = Dict[str, JsonValue]

__all__ = ["JsonObject", "JsonValue"]
