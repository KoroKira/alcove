#!/usr/bin/env python3
"""Fixture tests for scripts/check-support-policy.py (issue #271)."""
import importlib.util
import json
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "check_support_policy", HERE / "check-support-policy.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILURES = 0


def expect(name, cond):
    global FAILURES
    print(("ok - " if cond else "FAIL - ") + name)
    if not cond:
        FAILURES += 1


def fixture(**over):
    data = {
        "policy": {"min_support_months": 12},
        "versions": [{
            "version": "1.0.0", "channel": "stable",
            "released": "2026-07-06", "support_until": "2027-07-06",
            "status": "supported",
        }],
    }
    data["versions"][0].update(over)
    return data


errors, warnings = mod.check(fixture(), today=date(2026, 12, 18))
expect("valid fixture passes", not errors and not warnings)

errors, _ = mod.check(fixture(support_until="2027-01-06"), today=date(2026, 12, 18))
expect("window shorter than 12 months refused", bool(errors))

errors, _ = mod.check(fixture(version="1.0"), today=date(2026, 12, 18))
expect("non-SemVer refused", bool(errors))

errors, _ = mod.check(fixture(status="maybe"), today=date(2026, 12, 18))
expect("unknown status refused", bool(errors))

_, warnings = mod.check(fixture(), today=date(2027, 8, 1))
expect("expired supported warns, does not fail", bool(warnings))

expect("add_months clamps month end",
       mod.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28))

real = json.loads((HERE.parent / "support.json").read_text())
errors, _ = mod.check(real, today=date(2026, 12, 18))
expect("repository support.json is valid", not errors)

raise SystemExit(1 if FAILURES else 0)
