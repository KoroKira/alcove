from app.quota import is_over, percent_used


def test_percent_used_half():
    assert percent_used(500, 1000) == 50.0


def test_percent_used_zero_total():
    assert percent_used(10, 0) == 0.0


def test_is_over():
    assert is_over(1001, 1000) and not is_over(1000, 1000)
