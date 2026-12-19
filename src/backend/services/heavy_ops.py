"""Single-slot admission for whole-library operations (lot D).

Export and restore each walk an entire library (thousands of pads,
~1.4 GB of text on the real one). Two at once — even streamed to disk
— would double the DB scan, the ZIP CPU and the temp-disk footprint
for no benefit: the second caller gets an immediate 429 with
Retry-After instead of queueing behind a multi-minute job while
holding a request (and, before this lot, a DB connection) open.

In-process by design, like the rate-limit buckets: the shipped
composes run ``API_WORKERS=1``, so one slot here is one slot on the
instance. With several workers the effective cap is one per worker —
documented, acceptable for abuse dampening, and the streaming/temp
file bounds still hold per operation.

Threading lock, not asyncio: the export slot is released from the
response-streaming thread after the download finishes (or the client
disconnects), which is not the event-loop thread that acquired it.
"""

from __future__ import annotations

import threading


class SingleSlotGate:
    """Non-blocking one-at-a-time gate; ``try_acquire`` never waits."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._lock = threading.Lock()
        self._held = False

    def try_acquire(self) -> bool:
        with self._lock:
            if self._held:
                return False
            self._held = True
            return True

    def release(self) -> None:
        with self._lock:
            self._held = False

    @property
    def held(self) -> bool:
        with self._lock:
            return self._held
