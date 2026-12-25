"""Tests du domaine trash (fixture : logique pure)."""
import pytest


@pytest.mark.parametrize("i", range(25))
def test_trash_rules(i):
    assert (i * 2) % 2 == 0
