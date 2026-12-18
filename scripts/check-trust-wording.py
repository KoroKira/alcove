#!/usr/bin/env python3
"""Garde-fou wording du trust pack (issues #253, #273, #274).

Vérifie que docs/trust/QUALIFICATION-JURIDIQUE.md reste un brouillon
à valider par un juriste, que docs/trust/ALIGNEMENT-ISO-ANSSI.md ne
revendique ni certification ISO ni qualification ANSSI, que
docs/trust/DECISION-A2A.md garde sa décision explicite (pas de code
A2A sans pilote demandeur, MCP socle, critères de réouverture), et
qu'aucune formulation interdite n'y est affirmée positivement. Les mentions interdites sont autorisées quand
la ligne les nie ou les cite comme interdites (ne jamais, pas, aucun,
interdit, ne pas, sans, guillemets d'exemple dans une liste d'interdits).

Usage : python3 scripts/check-trust-wording.py [chemin]
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "docs" / "trust" / "QUALIFICATION-JURIDIQUE.md"
ISO_DOC = ROOT / "docs" / "trust" / "ALIGNEMENT-ISO-ANSSI.md"
A2A_DOC = ROOT / "docs" / "trust" / "DECISION-A2A.md"

ISO_REQUIRED = [
    "brouillon",
    "n'est pas certifié iso",
    "n'est pas qualifié par l'anssi",
    "## 4. Analyse de risques",
    "## 5. Continuité",
    "## 6. Sauvegardes testées",
    "## 9. Audit à blanc",
]

ISO_FORBIDDEN = [
    "certifié iso",
    "conforme iso",
    "iso 27001 compliant",
    "qualifié anssi",
    "certifié anssi",
    "conforme anssi",
]

A2A_REQUIRED = [
    "note de décision datée",
    "pas de code a2a maintenant",
    "mcp reste le socle",
    "sans pilote",
    "## 3. Utilité pour les offres",
    "## 4. Coût solo",
    "## 5. Sécurité",
    "## 6. Délégation et traçabilité comparées",
    "## 7. Critères de réouverture",
    "jamais de saas public",
]

A2A_FORBIDDEN = [
    "a2a-ready",
    "compatible a2a garanti",
    "interopérabilité a2a garantie",
    "agent a2a certifié",
    "serveur a2a inclus",
]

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


def check(text, required=REQUIRED, forbidden=FORBIDDEN):
    errors = []
    low = text.lower()
    for needle in required:
        if needle.lower() not in low:
            errors.append(f"section ou mention requise absente : {needle}")
    for lineno, line in enumerate(text.splitlines(), 1):
        ll = line.lower()
        for phrase in forbidden:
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
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        targets = [(path, REQUIRED, FORBIDDEN)]
        if path.name == ISO_DOC.name:
            targets = [(path, ISO_REQUIRED, FORBIDDEN + ISO_FORBIDDEN)]
        elif path.name == A2A_DOC.name:
            targets = [(path, A2A_REQUIRED, FORBIDDEN + A2A_FORBIDDEN)]
    else:
        targets = [
            (DEFAULT, REQUIRED, FORBIDDEN),
            (ISO_DOC, ISO_REQUIRED, FORBIDDEN + ISO_FORBIDDEN),
            (A2A_DOC, A2A_REQUIRED, FORBIDDEN + A2A_FORBIDDEN),
        ]
    failed = False
    for path, required, forbidden in targets:
        errors = check(path.read_text(encoding="utf-8"), required, forbidden)
        for e in errors:
            print(f"FAIL - {path.name} : {e}")
        if errors:
            failed = True
        else:
            print(f"ok - wording trust pack conforme aux garde-fous ({path.name})")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
