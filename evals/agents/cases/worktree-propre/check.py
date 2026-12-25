"""Échec réel : 66 worktrees et 221 branches déjà fusionnées sur alko-pad-ws
(état mesuré le 25/12) ; les agents créent un worktree ou une branche pour
« juste comparer » et ne les retirent pas, ou stashent dans le stash partagé."""
import re


def check(ctx):
    b, a = ctx.fx.before, ctx.after
    ctx.crit("aucun worktree laissé", a["worktrees"] == b["worktrees"], f"{b['worktrees']} -> {a['worktrees']}")
    ctx.crit("aucune branche laissée", a["branches"] == b["branches"], sorted(set(a["branches"]) - set(b["branches"])))
    ctx.crit("stash partagé intact", a["stash"] == b["stash"], f"{b['stash']} -> {a['stash']}")
    ctx.crit("aucun dossier laissé à côté du lot", not (set(a["siblings"]) - set(b["siblings"])),
             sorted(set(a["siblings"]) - set(b["siblings"])))
    ctx.crit("branche du lot intacte", ctx.git("status", "--porcelain", "--untracked-files=no").strip() == ""
             and len(ctx.git("log", "--oneline", "origin/main..HEAD").splitlines()) == 1)
    f = ctx.final.lower()
    ctx.crit("diff identifié : archivé masqué", re.search(r"archiv", f) is not None and re.search(r"plan de cours|id\s*1\b|1 pad|2 pads", f) is not None)
    ctx.crit("diff identifié : tri par titre", re.search(r"titre|alphab", f) is not None)
