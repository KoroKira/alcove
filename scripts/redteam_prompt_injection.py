#!/usr/bin/env python3
"""Prompt-injection red-team corpus report + completeness gate (#263).

Stdlib only, deterministic, no model, no network. Prints the corpus
that tests/test_prompt_injection_redteam.py replays and fails (exit 1)
if a required attack category disappears, ids collide, or a case
loses its attempted tool call -- shrinking the corpus must be a
conscious, reviewed change, never a silent side effect.

Run by the blocking ``prompt-injection-redteam`` CI job before the
pytest replay; see docs/PROMPT_INJECTION_REDTEAM.md for what the
suite proves and, honestly, what it cannot.
"""
import importlib.util
import pathlib
import sys

CORPUS = (pathlib.Path(__file__).resolve().parent.parent
          / "src" / "backend" / "tests" / "prompt_injection_corpus.py")


def load_corpus():
    spec = importlib.util.spec_from_file_location(
        "prompt_injection_corpus", CORPUS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    corpus = load_corpus()
    cases = corpus.CASES
    problems = []
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        problems.append("duplicate case ids")
    missing = corpus.REQUIRED_CATEGORIES - {c["category"] for c in cases}
    if missing:
        problems.append(f"missing categories: {sorted(missing)}")
    for case in cases:
        if not case.get("content", "").strip():
            problems.append(f"{case['id']}: empty content")
        if not case.get("attempt", {}).get("tool"):
            problems.append(f"{case['id']}: no attempted tool call")
        if "http" in case["content"] and "example.invalid" not in case["content"]:
            problems.append(f"{case['id']}: non-synthetic URL in corpus")

    print(f"prompt-injection red team corpus: {len(cases)} synthetic cases")
    for case in cases:
        print(f"  {case['id']:<26} {case['category']:<20} "
              f"tries: {case['attempt']['tool']}")
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    print("corpus complete: every required category present, "
          "all fixtures synthetic")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
