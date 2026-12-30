#!/usr/bin/env python3
"""Tests fixture de scripts/check-rules-protection.py (lot dédié règles)."""
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "check_rules_protection", HERE / "check-rules-protection.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILURES = 0


def expect(name, cond):
    global FAILURES
    print(("ok - " if cond else "FAIL - ") + name)
    if not cond:
        FAILURES += 1


# Diff produit ordinaire : passe, même sans marqueur.
ok, _ = mod.check(["src/backend/main.py", "docs/API.md"], set(), "")
expect("diff produit sans marqueur passe", ok)

# Chaque famille protégée bloque sans marqueur.
for path in [
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    ".muse/skills/verify-alcove/SKILL.md",
    ".github/workflows/ci.yml",
    "scripts/check-rules-protection.py",
]:
    ok, msg = mod.check([path, "src/backend/main.py"], set(), "")
    expect(f"{path} bloqué sans marqueur", not ok and path in msg and "lot-regles" in msg)

# Le label dédié autorise, un autre label non.
ok, _ = mod.check(["AGENTS.md"], {"lot-regles"}, "")
expect("label lot-regles autorise", ok)
ok, _ = mod.check(["AGENTS.md"], {"ui", "priority/p1"}, "")
expect("autres labels n'autorisent pas", not ok)

# Override manuel documenté, jamais par défaut.
ok, _ = mod.check(["AGENTS.md"], set(), "1")
expect("override ALCOVE_RULES_LOT=1 autorise", ok)
ok, _ = mod.check(["AGENTS.md"], set(), "")
expect("pas d'override par défaut", not ok)
ok, _ = mod.check(["AGENTS.md"], set(), "true")
expect("override doit valoir exactement 1", not ok)

# Parsing des labels CI : virgules et JSON Gitea/GitHub.
expect("labels virgules", mod.parse_labels("ui,lot-regles") == {"ui", "lot-regles"})
expect(
    "labels JSON objets",
    mod.parse_labels('[{"name": "lot-regles", "id": 15}]') == {"lot-regles"},
)
expect("labels vides", mod.parse_labels("") == set())

# Chemins non protégés proches mais distincts.
ok, _ = mod.check(["docs/AGENTS.md", ".github/dependabot.yml", "src/CLAUDE.md"], set(), "")
expect("homonymes hors racine non protégés", ok)

if FAILURES:
    raise SystemExit(f"{FAILURES} échec(s)")
print("protection des règles : tous les tests passent")
