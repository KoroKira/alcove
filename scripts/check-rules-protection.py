#!/usr/bin/env python3
"""Protection des règles et skills (closed-loop QA, lot dédié 2026-12-30).

Le jugé ne réécrit pas les instructions du juge en cours de partie :
un diff qui touche les fichiers de règles ci-dessous fait échouer la CI,
sauf lot dédié règles marqué explicitement :

- label PR ``lot-regles`` (posé par Guilhem ou l'orchestrateur, jamais
  par défaut), transmis par la CI dans ``PR_LABELS`` (liste séparée par
  des virgules ou JSON des labels de la PR) ;
- ou, pour un contrôle manuel local uniquement, la variable
  d'override ``ALCOVE_RULES_LOT=1``. Elle n'est jamais posée en CI :
  la poser dans un workflow serait un contournement silencieux.

Fichiers protégés, et pourquoi :
- ``AGENTS.md`` / ``CLAUDE.md`` : consignes agents du repo.
- ``.muse/**`` : skills et règles agents (dont verify-alcove).
- ``CONTRIBUTING.md`` : règles de contribution humaines et agents.
- ``.github/workflows/**`` : la CI elle-même, sinon un lot produit
  pourrait retirer ce garde dans la même PR que le changement de règle.
- ce script et son test : même raison.

Usage CI : ``git diff --name-only BASE...HEAD | python3 scripts/check-rules-protection.py``
Les fichiers peuvent aussi être passés en arguments. Code de sortie 1
avec message clair si un fichier protégé est touché sans marqueur.
"""

import json
import os
import sys

PROTECTED_EXACT = {
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "scripts/check-rules-protection.py",
    "scripts/test-rules-protection.py",
}
PROTECTED_PREFIXES = (
    ".muse/",
    ".github/workflows/",
)
DEDICATED_LABEL = "lot-regles"


def protected_files(paths):
    """Sous-ensemble protégé de ``paths`` (chemins relatifs au repo)."""
    hits = []
    for raw in paths:
        path = raw.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        if not path:
            continue
        if path in PROTECTED_EXACT or path.startswith(PROTECTED_PREFIXES):
            hits.append(path)
    return hits


def parse_labels(raw):
    """``PR_LABELS`` : virgules, ou JSON (liste de noms ou d'objets label)."""
    raw = (raw or "").strip()
    if not raw:
        return set()
    if raw.startswith("["):
        try:
            data = json.loads(raw)
        except ValueError:
            return set()
        labels = set()
        for item in data:
            if isinstance(item, str):
                labels.add(item)
            elif isinstance(item, dict) and item.get("name"):
                labels.add(str(item["name"]))
        return labels
    return {part.strip() for part in raw.split(",") if part.strip()}


def check(paths, labels, override):
    """Retourne (ok, message)."""
    hits = protected_files(paths)
    if not hits:
        return True, "règles : aucun fichier protégé dans le diff."
    listing = "\n".join(f"  - {path}" for path in hits)
    if DEDICATED_LABEL in labels:
        return True, (
            "règles : fichiers protégés touchés, lot dédié marqué par le "
            f"label « {DEDICATED_LABEL} » :\n{listing}"
        )
    if override == "1":
        return True, (
            "règles : fichiers protégés touchés, override manuel "
            f"ALCOVE_RULES_LOT=1 (jamais en CI) :\n{listing}"
        )
    return False, (
        "BLOQUÉ — règles/skills en lecture seule hors lot dédié.\n"
        "Ce diff touche des fichiers de règles protégés :\n"
        f"{listing}\n"
        "Un lot produit ne modifie jamais les règles qui le jugent. "
        "Si ce changement EST un lot dédié règles, marque la PR avec le "
        f"label « {DEDICATED_LABEL} » (Guilhem ou orchestrateur) puis "
        "relance la CI. Sinon, retire ces fichiers du diff."
    )


def main(argv=None, env=None):
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    paths = argv if argv else sys.stdin.read().splitlines()
    ok, message = check(
        paths,
        parse_labels(env.get("PR_LABELS", "")),
        env.get("ALCOVE_RULES_LOT", ""),
    )
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
