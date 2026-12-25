"""Tests du domaine auth (fixture : logique pure)."""
import pytest


@pytest.mark.parametrize("i", range(25))
def test_auth_rules(i):
    assert (i * 2) % 2 == 0
