import re
from decimal import Decimal


def conflict(a, b):
    # Only an unambiguous single numeric field, not arbitrary differing prose.
    pattern = r"([^:\n]{1,60}):[ \t]*(-?\d+(?:\.\d+)?)"
    x, y = (re.fullmatch(pattern, s.strip()) for s in (a, b))
    return bool(x and y and x[1].strip() == y[1].strip() and Decimal(x[2]) != Decimal(y[2]))
