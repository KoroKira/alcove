#!/usr/bin/env python3
"""Tests fixtures pour scripts/check-trust-wording.py (#253, #274)."""
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "check_trust_wording", HERE / "check-trust-wording.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILURES = 0


def expect(name, cond):
    global FAILURES
    print(("ok - " if cond else "FAIL - ") + name)
    if not cond:
        FAILURES += 1


BASE = """# Brouillon à valider par un juriste, pas un avis juridique
## 3. Tableau des rôles par offre
## 5. Wording commercial
## 6. Questions précises au juriste
## 7. Risques si vente avant qualification
## 9. Sources officielles
"""

expect("brouillon propre accepté", not mod.check(BASE))
expect("mention juriste absente refusée",
       bool(mod.check(BASE.replace("à valider par un juriste", "validé"))))
expect("affirmation interdite refusée",
       bool(mod.check(BASE + "\nAlcove est conforme RGPD.\n")))
expect("mention niée acceptée",
       not mod.check(BASE + "\nNe jamais écrire conforme RGPD sans preuves.\n"))
expect("exemple cité entre guillemets accepté",
       not mod.check(BASE + "\n- « NIS2 compliant » à propos d'Alcove ;\n"))

real = (HERE.parent / "docs" / "trust" / "QUALIFICATION-JURIDIQUE.md")
expect("dossier du dépôt accepté",
       not mod.check(real.read_text(encoding="utf-8")))

A2A_BASE = """# Note de décision datée du 2026-12-18
Pas de code A2A maintenant. MCP reste le socle, sans pilote demandeur.
Jamais de SaaS public.
## 3. Utilité pour les offres
## 4. Coût solo
## 5. Sécurité
## 6. Délégation et traçabilité comparées
## 7. Critères de réouverture
"""

expect("note A2A propre acceptée",
       not mod.check(A2A_BASE, mod.A2A_REQUIRED,
                     mod.FORBIDDEN + mod.A2A_FORBIDDEN))
expect("décision A2A absente refusée",
       bool(mod.check(A2A_BASE.replace("Pas de code A2A maintenant.",
                                       "Code A2A bientôt."),
                      mod.A2A_REQUIRED, mod.FORBIDDEN + mod.A2A_FORBIDDEN)))
expect("claim A2A interdit refusé",
       bool(mod.check(A2A_BASE + "\nAlcove est A2A-ready.\n",
                      mod.A2A_REQUIRED, mod.FORBIDDEN + mod.A2A_FORBIDDEN)))
expect("claim A2A nié accepté",
       not mod.check(A2A_BASE + "\nNe jamais écrire A2A-ready.\n",
                     mod.A2A_REQUIRED, mod.FORBIDDEN + mod.A2A_FORBIDDEN))

a2a_real = (HERE.parent / "docs" / "trust" / "DECISION-A2A.md")
expect("note A2A du dépôt acceptée",
       not mod.check(a2a_real.read_text(encoding="utf-8"), mod.A2A_REQUIRED,
                     mod.FORBIDDEN + mod.A2A_FORBIDDEN))

raise SystemExit(1 if FAILURES else 0)
