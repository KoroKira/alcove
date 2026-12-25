#!/usr/bin/env python3
"""Tests ciblés pour les fichiers modifiés de la branche (stdlib only).

    python3 scripts/agent/test_changed.py            # affiche les commandes
    python3 scripts/agent/test_changed.py --run      # les lance (nice 10, bornées)
    python3 scripts/agent/test_changed.py --base HEAD~1
    python3 scripts/agent/test_changed.py --files $(git diff --name-only abc123^ abc123)

Fichiers modifiés = diff merge-base(origin/main)..HEAD + index + non suivis.
Backend : un test modifié est lancé tel quel ; un module modifié sélectionne
les tests qui l'importent (chemin pointé) ou nommés test_<module>*.py ; un
script de scripts/ sélectionne les tests qui citent son nom. Frontend :
`vitest related` suit le graphe d'import ; styles et locales déclenchent les
garde-fous statiques de la CI (mobile, i18n). Les fichiers transverses (conftest,
config, main, database/, requirements) basculent sur la suite backend
entière (~65 s, 1 cœur), toujours moins chère que deviner.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
BE = ROOT / "src/backend"
FE = ROOT / "src/frontend"
WIDE_BACKEND = re.compile(r"^src/backend/(tests/conftest\.py|config\.py|main\.py|dependencies\.py|database/|requirements|pytest\.ini)")


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def changed_files(base: str | None) -> list[str]:
    if base is None:
        mb = git("merge-base", "HEAD", "origin/main")
        base = mb[0] if mb else "HEAD"
    files = set(git("diff", "--name-only", f"{base}...HEAD")) if base != "HEAD" else set()
    files |= set(git("diff", "--name-only", "HEAD"))
    files |= set(git("ls-files", "--others", "--exclude-standard"))
    return sorted(f for f in files if (ROOT / f).exists())


def backend_tests(files: list[str]) -> tuple[list[str], bool]:
    tests_dir = BE / "tests"
    sources = {p: p.read_text(errors="replace") for p in tests_dir.glob("test_*.py")}
    picked: set[str] = set()
    wide = False
    for f in files:
        if WIDE_BACKEND.match(f):
            wide = True
            continue
        if f.startswith("src/backend/tests/test_") and f.endswith(".py"):
            picked.add(str(ROOT / f))
            continue
        name = Path(f).stem
        if f.startswith("src/backend/") and f.endswith(".py"):
            dotted = ".".join(Path(f).relative_to("src/backend").with_suffix("").parts)
            pkg, _, mod = dotted.rpartition(".")
            pats = [rf"\b{re.escape(dotted)}\b"]
            if pkg:
                pats.append(rf"from {re.escape(pkg)} import [^\n]*\b{re.escape(mod)}\b")
            else:
                pats.append(rf"^\s*(from|import) {re.escape(mod)}\b")
            rx = re.compile("|".join(pats), re.M)
        elif f.startswith(("scripts/", "deploy/", "ops/", "cli/")):
            rx = re.compile(re.escape(Path(f).name))
        else:
            continue
        for p, src in sources.items():
            if rx.search(src) or p.name.startswith(f"test_{name}"):
                picked.add(str(p))
    return sorted(picked), wide


def frontend_targets(files: list[str]) -> tuple[list[str], list[str]]:
    tests, sources = [], []
    for f in files:
        if not f.startswith("src/frontend/src/") or not re.search(r"\.(tsx?|mts|js)$", f):
            continue
        rel = str(Path(f).relative_to("src/frontend"))
        (tests if re.search(r"\.(test|spec)\.", f) else sources).append(rel)
    return tests, sources


def python_cmd() -> str:
    if os.environ.get("ALCOVE_PY"):
        return os.environ["ALCOVE_PY"]
    out = subprocess.run([str(ROOT / "scripts/agent/deps.sh"), "--env"], capture_output=True, text=True).stdout
    m = re.search(r"ALCOVE_PY='([^']+)'", out)
    return m.group(1) if m else "python3"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="révision de base (défaut : merge-base avec origin/main)")
    ap.add_argument("--files", nargs="+", help="fichiers explicites (chemins depuis la racine) au lieu du diff")
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args()

    files = a.files or changed_files(a.base)
    cmds: list[tuple[Path, list[str]]] = []
    bt, wide = backend_tests(files)
    if wide or bt:
        target = ["tests"] if wide else [os.path.relpath(t, BE) for t in bt]
        cmds.append((BE, ["nice", "-n", "10", python_cmd(), "-m", "pytest", "-q", "-p", "no:cacheprovider", *target]))
    ft, fs = frontend_targets(files)
    vitest = ["nice", "-n", "10", "node_modules/.bin/vitest"]
    if fs:
        cmds.append((FE, [*vitest, "related", "--run", "--maxWorkers=4", *fs, *ft]))
    elif ft:
        cmds.append((FE, [*vitest, "run", "--maxWorkers=4", *ft]))
    if any(f.startswith("src/frontend/src/") and f.endswith((".ts", ".tsx")) for f in files):
        cmds.append((FE, ["nice", "-n", "10", "node_modules/.bin/tsc", "--noEmit"]))
    # Contrôles statiques de la CI frontend, < 1 s chacun.
    if any(f.endswith((".scss", ".css")) or f.endswith("check-mobile-guardrail.mjs") for f in files):
        cmds.append((ROOT, ["node", "scripts/check-mobile-guardrail.mjs"]))
    if any("/i18n/locales/" in f or f.endswith("check-i18n-quality.mjs") for f in files):
        cmds.append((ROOT, ["node", "scripts/check-i18n-quality.mjs"]))

    print(f"# {len(files)} fichier(s) modifié(s)" + (" ; transverse backend -> suite entière" if wide else ""))
    if not cmds:
        print("# aucun test ciblé (docs/CI/config uniquement ?)")
        return 0
    rc = 0
    for cwd, cmd in cmds:
        print(f"(cd {os.path.relpath(cwd, ROOT)} && {shlex.join(cmd)})")
        if a.run:
            rc |= subprocess.run(cmd, cwd=cwd).returncode
    return rc


if __name__ == "__main__":
    sys.exit(main())
