"""Server FSRS-5 must match the frontend engine bit for bit (#119).

Vectors generated from src/frontend/src/lib/fsrs.ts (NOW = day 20000);
if either implementation changes, regenerate and update both sides.
"""

import pytest

from services.fsrs import FsrsState, review

NOW = 20_000


def _new() -> FsrsState:
    return FsrsState(due_day=NOW)


@pytest.mark.parametrize(
    "rating,due,stability,difficulty,lapses,state",
    [
        (1, 20001, 0.4197, 7.1434, 1, "learning"),
        (2, 20001, 1.1869, 6.232259852169507, 0, "review"),
        (3, 20003, 3.0412, 4.490943335350446, 0, "review"),
        (4, 20015, 15.2441, 1.1630434299771837, 0, "review"),
    ],
)
def test_first_review_matches_ts_vectors(rating, due, stability, difficulty, lapses, state):
    card = review(_new(), rating, NOW)
    assert card.due_day == due
    assert card.stability == pytest.approx(stability)
    assert card.difficulty == pytest.approx(difficulty)
    assert card.reps == 1
    assert card.lapses == lapses
    assert card.state == state
    assert card.last_review_day == NOW


def test_sequence_good_good_again_matches_ts():
    card = review(_new(), 3, NOW)
    card = review(card, 3, card.last_review_day + 3)
    assert card.due_day == 20016
    assert card.stability == pytest.approx(13.43763073516536)
    assert card.difficulty == pytest.approx(4.266642881728288)
    card = review(card, 1, card.last_review_day + 10)
    assert card.due_day == 20016
    assert card.stability == pytest.approx(2.5210524581141374)
    assert card.difficulty == pytest.approx(5.923965918680263)
    assert card.state == "relearning"
    assert card.lapses == 1
    assert card.reps == 3


def test_sequence_easy_hard_matches_ts():
    card = review(_new(), 4, NOW)
    card = review(card, 2, card.last_review_day + 15)
    assert card.due_day == 20043
    assert card.stability == pytest.approx(28.276948930857078)
    assert card.difficulty == pytest.approx(2.096296249977184)


def test_invalid_rating_rejected():
    with pytest.raises(ValueError):
        review(_new(), 5, NOW)
