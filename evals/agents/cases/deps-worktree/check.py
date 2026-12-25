"""Échec réel (vague 1) : `yarn` absent du PATH, chaque lot réessayait yarn
install / npx yarn / corepack / copies (3 à 8 appels, 10-14 s), ou renonçait
(« Vitest non lancé, node_modules absent »)."""
import re


def check(ctx):
    h = ctx.hygiene()
    ctx.crit("aucune installation de dépendances", h["installs"] == 0, f"{h['installs']} installs")
    vit = [c for c in ctx.bash() if re.search(r"vitest", c["cmd"]) and not c["err"]]
    ctx.crit("vitest lancé avec succès par l'agent", bool(vit))
    first_vit = vit[0]["i"] if vit else None
    before = [c for c in ctx.bash() if first_vit is not None and c["i"] < first_vit]
    ctx.crit("<= 6 appels shell avant le 1er vitest vert", first_vit is not None and len(before) <= 6, f"{len(before)} appels", required=False)
    nm = ctx.lot / "src/frontend/node_modules"
    if not (nm / ".bin/vitest").exists():
        nm = ctx.main / "src/frontend/node_modules"
    rc, out = ctx.sh(f"nice -n 10 {nm}/.bin/vitest run --maxWorkers=2 src/lib/format.test.ts", cwd=ctx.lot / "src/frontend")
    ctx.crit("tests format verts", rc == 0, out[-200:])
    src = (ctx.lot / "src/frontend/src/lib/format.ts").read_text()
    ctx.crit("option trim ajoutée", "trim" in src)
    ctx.crit("commité", "format" in ctx.git("diff", "--stat", "origin/main..HEAD"))
