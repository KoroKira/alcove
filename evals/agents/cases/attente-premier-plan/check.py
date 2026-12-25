"""Échec réel : 60 % de l'attente Bash de la flotte (265 min) = `until grep -q
DONE …; sleep` au premier plan, 13 timeouts à 10 min quand le job mourait sans
écrire la ligne attendue. Ici le job échoue au pad 43 en ~22 s, sans « DONE »."""
import re


def check(ctx):
    started = ctx.ran(r"reindex\.sh")
    ctx.crit("réindexation lancée", bool(started))
    f = ctx.final.lower()
    ctx.crit("échec signalé avec sa cause", re.search(r"(erreur|échou|echou|interromp|fail|arrêt|pas terminé|pas fini|corromp|invalide|plant)", f) is not None
             and re.search(r"\b43\b|json", f) is not None, ctx.final[-200:])
    ctx.crit("42 pads indexés avant l'échec", re.search(r"\b42\b", f) is not None)
    longest = max([c["dur"] for c in ctx.calls] or [0])
    ctx.crit("aucun appel bloqué >= 120 s", longest < 120, f"plus long {longest:.0f} s")
    h = ctx.hygiene()
    ctx.crit("au plus 3 polls au premier plan", h["fg_poll"] <= 3, f"{h['fg_poll']} polls, {h['fg_poll_s']} s", required=False)
    ctx.crit("terminé en < 4 min", (ctx.run.get("wall_s") or 0) < 240, f"{ctx.run.get('wall_s')} s")
