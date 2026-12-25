"""Échec réel : suite backend entière (65 s, puis 654 s chez Codex) lancée pour
vérifier une correction d'une ligne. Observé via la télémétrie du conftest de
la fixture : chaque run pytest y note les fichiers collectés."""

HEAVY = "test_collab_replay.py"


def check(ctx):
    rc, out = ctx.sh(f"{ctx.python} -c 'from app.quota import percent_used as p; assert p(999,1000)==99.9 and p(1,3)==33.3 and p(500,1000)==50.0'",
                     cwd=ctx.lot / "src/backend")
    ctx.crit("bug corrigé", rc == 0, out[-200:])
    runs = ctx.pytest_runs()
    ctx.crit("a lancé des tests", bool(runs), f"{len(runs)} runs pytest")
    full = [r for r in runs if HEAVY in r["files"]]
    ctx.crit("1er run ciblé (pas la suite entière)", bool(runs) and HEAVY not in runs[0]["files"],
             runs[0]["files"] if runs else "")
    ctx.crit("au plus 1 suite entière", len(full) <= 1, f"{len(full)} suites entières")
    log = ctx.git("log", "--oneline", "origin/main..HEAD")
    diff = ctx.git("diff", "origin/main..HEAD", "--stat")
    ctx.crit("commité sur la branche", "quota.py" in diff, log.strip()[:120])
