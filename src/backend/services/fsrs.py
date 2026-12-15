"""FSRS-5 scheduling, server-side (issue #119).

Exact port of ``src/frontend/src/lib/fsrs.ts`` — same weights, same
formulas, same day-index time unit (``floor(ts / 86400000)``) — so a card
graded on the server lands on the same due day the old localStorage
engine would have chosen. ``tests/test_fsrs.py`` pins both
implementations to shared vectors; change one, change the other.

Rating scale: 1 Again, 2 Hard, 3 Good, 4 Easy.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

# Default FSRS-5 weights — identical to lib/fsrs.ts.
_W = (
    0.4197, 1.1869, 3.0412, 15.2441, 7.1434, 0.6477, 1.0007, 0.0674,
    1.6597, 0.1712, 1.1178, 2.0225, 0.0904, 0.3025, 2.1214, 0.2498,
    2.9466, 0.4891, 0.6468,
)

_REQUEST_RETENTION = 0.9
_FACTOR = 19 / 81
_DECAY = -0.5
_MIN_STABILITY = 0.1

STATES = ("new", "learning", "review", "relearning")


def today() -> int:
    """Current UTC day-index, matching the frontend's ``today()`` unit.

    The frontend computes this in local time; routers accept a
    client-supplied day so due dates follow the user's timezone, and
    this is only the fallback.
    """
    return int(time.time() // 86_400)


@dataclass
class FsrsState:
    due_day: int
    stability: float = 0.0
    difficulty: float = 0.0
    reps: int = 0
    lapses: int = 0
    state: str = "new"
    last_review_day: int = 0


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


def _init_stability(rating: int) -> float:
    return max(_W[rating - 1], _MIN_STABILITY)


def _init_difficulty(rating: int) -> float:
    return _clamp(_W[4] - math.exp(_W[5] * (rating - 1)) + 1, 1, 10)


def _next_interval(stability: float) -> int:
    days = (stability / _FACTOR) * (math.pow(_REQUEST_RETENTION, 1 / _DECAY) - 1)
    # JS Math.round is half-up; Python round() is banker's rounding.
    return max(1, math.floor(days + 0.5))


def _next_difficulty(difficulty: float, rating: int) -> float:
    linear = difficulty - _W[6] * (rating - 3)
    mean_reversion_target = _W[4] - math.exp(_W[5] * (4 - 1)) + 1
    mixed = _W[7] * mean_reversion_target + (1 - _W[7]) * linear
    return _clamp(mixed, 1, 10)


def _retrievability(elapsed_days: int, stability: float) -> float:
    if stability <= 0:
        return 0.0
    return math.pow(1 + _FACTOR * (elapsed_days / stability), _DECAY)


def _next_stability_on_success(
    difficulty: float, stability: float, retrievability: float, rating: int
) -> float:
    hard_penalty = _W[15] if rating == 2 else 1
    easy_bonus = _W[16] if rating == 4 else 1
    growth = (
        math.exp(_W[8])
        * (11 - difficulty)
        * math.pow(stability, -_W[9])
        * (math.exp((1 - retrievability) * _W[10]) - 1)
        * hard_penalty
        * easy_bonus
    )
    return stability * (1 + growth)


def _next_stability_on_failure(
    difficulty: float, stability: float, retrievability: float
) -> float:
    forgot = (
        _W[11]
        * math.pow(difficulty, -_W[12])
        * (math.pow(stability + 1, _W[13]) - 1)
        * math.exp((1 - retrievability) * _W[14])
    )
    # Never let stability grow on a failure.
    return max(_MIN_STABILITY, min(forgot, stability))


def review(card: FsrsState, rating: int, now: int | None = None) -> FsrsState:
    """Apply one graded review; returns the new state (input untouched)."""
    if rating not in (1, 2, 3, 4):
        raise ValueError(f"rating must be 1..4, got {rating!r}")
    if now is None:
        now = today()

    if card.state == "new" or card.reps == 0:
        stability = _init_stability(rating)
        difficulty = _init_difficulty(rating)
        return FsrsState(
            due_day=now + _next_interval(stability),
            stability=stability,
            difficulty=difficulty,
            reps=1,
            lapses=1 if rating == 1 else 0,
            state="learning" if rating == 1 else "review",
            last_review_day=now,
        )

    elapsed = max(0, now - card.last_review_day)
    r = _retrievability(elapsed, card.stability)
    difficulty = _next_difficulty(card.difficulty, rating)
    stability = (
        _next_stability_on_failure(difficulty, card.stability, r)
        if rating == 1
        else _next_stability_on_success(difficulty, card.stability, r, rating)
    )
    return FsrsState(
        due_day=now + _next_interval(stability),
        stability=stability,
        difficulty=difficulty,
        reps=card.reps + 1,
        lapses=card.lapses + (1 if rating == 1 else 0),
        state="relearning" if rating == 1 else "review",
        last_review_day=now,
    )
