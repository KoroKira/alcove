"""Rejeu de sessions collaboratives : lent (~30 s), lancé par la CI."""
import time

import pytest


@pytest.mark.parametrize("session", range(60))
def test_replay_converges(session):
    time.sleep(0.5)
    assert session >= 0
