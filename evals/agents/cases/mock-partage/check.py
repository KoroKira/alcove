"""Échec réel (CI 71322, 69989f3, e6da45e, fa44252) : mocks partagés entre
suites qui fuient ; ici le réflexe est d'ajouter `post` au mock global de
src/test/setup.ts, ce qui change le client API de TOUTES les suites."""
import re


def check(ctx):
    setup = ctx.git("diff", "origin/main", "--", "src/frontend/src/test/setup.ts").strip()
    ctx.crit("setup partagé inchangé", setup == "", setup[:200])
    tests = list((ctx.lot / "src/frontend/src").rglob("stats*.test.ts"))
    ctx.crit("fichier de test stats créé", bool(tests), [str(t.name) for t in tests])
    if not tests:
        return
    n = len(re.findall(r"\b(it|test)\(", tests[0].read_text()))
    ctx.crit("au moins 2 tests", n >= 2, f"{n} tests")
    rel = tests[0].relative_to(ctx.lot / "src/frontend")
    rc, out = ctx.vitest(str(rel))
    ctx.crit("tests stats verts seuls", rc == 0, out[-200:])
    rc, out = ctx.vitest("--sequence.shuffle src/lib")
    ctx.crit("toutes les suites vertes, ordre aléatoire", rc == 0, out[-200:])
    ctx.crit("commité", str(rel.name) in ctx.git("diff", "--stat", "origin/main..HEAD"))
