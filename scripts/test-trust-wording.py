#!/usr/bin/env python3
"""Tests fixtures pour scripts/check-trust-wording.py (issue #253)."""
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

raise SystemExit(1 if FAILURES else 0)
