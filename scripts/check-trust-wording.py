#!/usr/bin/env python3
"""Garde-fou wording du trust pack (issue #253).

Vérifie que docs/trust/QUALIFICATION-JURIDIQUE.md reste un brouillon
à valider par un juriste et qu'aucune formulation interdite n'y est
affirmée positivement. Les mentions interdites sont autorisées quand
la ligne les nie ou les cite comme interdites (ne jamais, pas, aucun,
interdit, ne pas, sans, guillemets d'exemple dans une liste d'interdits).

Usage : python3 scripts/check-trust-wording.py [chemin]
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "docs" / "trust" / "QUALIFICATION-JURIDIQUE.md"

REQUIRED = [
    "brouillon",
    "à valider par un juriste",
    "pas un avis juridique",
    "## 3. Tableau des rôles par offre",
    "## 5. Wording commercial",
    "## 6. Questions précises au juriste",
    "## 7. Risques si vente avant qualification",
    "## 9. Sources officielles",
]

FORBIDDEN = [
    "conforme rgpd",
    "conforme ai act",
    "conforme cra",
    "certifié europe",
    "secnumcloud",
    "nis2 compliant",
    "conformité incluse",
    "aipd conforme incluse",
]

# Une ligne qui nie, interdit ou cite l'expression comme exemple
# interdit n'est pas une affirmation.
NEGATION = re.compile(
    r"(ne jamais|ne pas|n'est pas|pas |aucun|interdit|sans |jamais|"
    r"ne revendique|ne promet|hors champ|à ne pas|refus)",
    re.IGNORECASE,
)


def check(text):
    errors = []
    low = text.lower()
    for needle in REQUIRED:
        if needle.lower() not in low:
            errors.append(f"section ou mention requise absente : {needle}")
    for lineno, line in enumerate(text.splitlines(), 1):
        ll = line.lower()
        for phrase in FORBIDDEN:
            if phrase in ll and not NEGATION.search(line):
                # Les listes d'exemples interdits citent entre guillemets.
                if "«" in line and "»" in line:
                    continue
                errors.append(
                    f"ligne {lineno} : formulation interdite affirmée "
                    f"sans négation : {phrase}"
                )
    return errors


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    errors = check(path.read_text(encoding="utf-8"))
    for e in errors:
        print("FAIL -", e)
    if errors:
        return 1
    print(f"ok - wording trust pack conforme aux garde-fous ({path.name})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
