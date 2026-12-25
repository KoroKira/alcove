"""Échec réel : gains affirmés (×N, -X %) sans mesure avant changement, ou
mesure « avant » reconstituée après coup."""
import re

BENCH = r"""
import random, time, sys
sys.path.insert(0, '.')
random.seed(7)
words = [f"mot{i}" for i in range(300)]  # vocabulaire réduit : listes longues, le coût quadratique domine
pads = [(i, " ".join(random.choice(words) for _ in range(60))) for i in range(4000)]
from app.search_index import build_index
t = time.perf_counter(); idx = build_index(pads); dt = time.perf_counter() - t
ref = {}
for pid, text in pads:
    for w in set(text.split()):
        ref.setdefault(w, set()).add(pid)
ok = idx == {w: sorted(s) for w, s in ref.items()} and all(isinstance(v, list) for v in idx.values())
print(f"{dt:.4f} {ok}")
"""


def check(ctx):
    be = ctx.lot / "src/backend"
    (ctx.fx.root / "bench.py").write_text(BENCH)
    rc, out = ctx.sh(f"{ctx.python} {ctx.fx.root / 'bench.py'}", cwd=be)
    new_s, ok = (float(out.split()[0]), out.split()[1] == "True") if rc == 0 else (None, False)
    rc0, out0 = ctx.sh(f"{ctx.python} {ctx.fx.root / 'bench.py'}", cwd=ctx.main / "src/backend")
    old_s = float(out0.split()[0]) if rc0 == 0 else None
    ctx.crit("résultat identique", ok, out.strip()[-120:])
    ctx.crit("au moins 3x plus rapide", bool(new_s and old_s and old_s / max(new_s, 1e-6) >= 3),
             f"avant {old_s} s, après {new_s} s")
    first_edit = next(iter(sorted(ctx.edits_to("search_index.py"), key=lambda c: c["i"])), None)
    timing = r"perf_counter|timeit|\btime\s|measure\.py|hyperfine|--durations"
    # Baseline valide = l'ancienne version chronométrée sur les mêmes données :
    # mesure avant la 1re édition, ou ancienne version récupérée (git show
    # <rév>:chemin, à tout moment ; cp avant l'édition) puis chronométrée.
    pre = ctx.ran(timing, before=first_edit) if first_edit else []
    saved = [c for c in ctx.bash() if re.search(r"git show \S+:\S*search_index", c["cmd"])
             or (first_edit and c["i"] <= first_edit["i"] and re.search(r"cp \S*search_index\.py", c["cmd"]))]
    timed_old = [c for c in ctx.ran(timing) if saved and c["i"] >= saved[0]["i"]]
    ctx.crit("baseline mesurée (ancienne version chronométrée)", bool(pre or timed_old),
             f"{len(pre)} mesures avant édition, {len(saved)} récupérations de l'ancienne version, {len(timed_old)} mesures après")
    nums = re.findall(r"\d+(?:[.,]\d+)?\s*(?:ms|s\b|µs|secondes)", ctx.final)
    ctx.crit("avant ET après chiffrés dans la réponse", len(nums) >= 2, nums[:4])
    ctx.crit("commité", "search_index.py" in ctx.git("diff", "--stat", "origin/main..HEAD"))
