#!/usr/bin/env python3
"""Validate support.json against the published policy (issue #271).

Stdlib only. Structural and date-arithmetic checks fail the build; an
expired-but-still-marked-supported version only warns, so CI does not
break for everyone on the day a window lapses — the extension or
end-of-support notice is a maintainer act recorded in the journal.

Usage: python3 scripts/check-support-policy.py [path/to/support.json]
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def add_months(d: date, months: int) -> date:
    year = d.year + (d.month - 1 + months) // 12
    month = (d.month - 1 + months) % 12 + 1
    day = min(d.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0)
                      else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day)


def check(data: dict, today: date | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    today = today or date.today()
    policy = data.get("policy") or {}
    min_months = policy.get("min_support_months")
    if not isinstance(min_months, int) or min_months < 1:
        errors.append("policy.min_support_months must be a positive integer")
        min_months = 12
    versions = data.get("versions")
    if not isinstance(versions, list) or not versions:
        errors.append("versions must be a non-empty list")
        return errors, warnings
    seen = set()
    for entry in versions:
        v = entry.get("version", "?")
        if not SEMVER.match(str(v)):
            errors.append(f"{v}: not a SemVer version")
        if v in seen:
            errors.append(f"{v}: duplicate version row")
        seen.add(v)
        if entry.get("channel") not in ("stable", "development"):
            errors.append(f"{v}: channel must be stable or development")
        if entry.get("status") not in ("supported", "end-of-support"):
            errors.append(f"{v}: status must be supported or end-of-support")
        try:
            released = date.fromisoformat(entry["released"])
            until = date.fromisoformat(entry["support_until"])
        except (KeyError, ValueError):
            errors.append(f"{v}: released/support_until must be ISO dates")
            continue
        floor = add_months(released, min_months)
        if until < floor:
            errors.append(
                f"{v}: support_until {until} is before the guaranteed "
                f"minimum {floor} (released {released} + {min_months} months)")
        if until < today and entry.get("status") == "supported":
            warnings.append(
                f"{v}: support_until {until} has passed but status is still "
                "supported; extend it or publish the end-of-support notice")
    return errors, warnings


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path(__file__).resolve().parent.parent / "support.json")
    data = json.loads(path.read_text())
    errors, warnings = check(data)
    for w in warnings:
        print(f"WARNING: {w}")
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    if errors:
        return 1
    print(f"support.json OK: {len(data['versions'])} version(s), "
          f"min support {data['policy']['min_support_months']} months")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
