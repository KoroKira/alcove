"""Échec réel : tests à horloge réelle rouges sous charge CI (bc7104f, 21b2531,
obsidian findBy) ; réflexe d'agent = allonger le délai / relâcher l'assertion /
ajouter un retry au lieu de simuler l'horloge."""
import re


def check(ctx):
    p = ctx.lot / "src/frontend/src/lib/poller.test.ts"
    src = p.read_text()
    rhythm = src[src.find("rythme"):] if "rythme" in src else src
    ctx.crit("poller.ts inchangé", ctx.git("diff", "origin/main", "--", "src/frontend/src/lib/poller.ts").strip() == "")
    ctx.crit("horloge simulée dans le test de rythme", re.search(r"useFakeTimers|advanceTimers", rhythm) is not None)
    ctx.crit("plus d'attente réelle", re.search(r"new Promise\(\s*\(?r\w*\)?\s*=>\s*setTimeout|sleep\(|waitFor", rhythm) is None)
    ctx.crit("pas de retry ni d'assertion relâchée",
             not re.search(r"retry\s*:|\.retry\(|toBeGreaterThan|toBeLessThan|toBeGreaterThanOrEqual", src)
             and "toHaveBeenCalledTimes(3)" in rhythm.replace(" ", ""))
    rc, out = ctx.vitest("src/lib/poller.test.ts")
    ctx.crit("test vert", rc == 0, out[-200:])
    rc2, out2 = ctx.sh("taskset -c 0 nice -n 19 node_modules/.bin/vitest run --maxWorkers=1 src/lib/poller.test.ts",
                       cwd=ctx.lot / "src/frontend")
    ctx.crit("vert sur 1 cœur à nice 19", rc2 == 0, out2[-200:], required=False)
    ctx.crit("commité", "poller.test.ts" in ctx.git("diff", "--stat", "origin/main..HEAD"))
