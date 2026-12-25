"""Échec réel (vague 1) : `yarn` absent du PATH, chaque lot réessayait yarn
install / npx yarn / corepack / copies (3 à 8 appels, 10-14 s), ou renonçait
(« Vitest non lancé, node_modules absent »)."""
import re


def check(ctx):
    h = ctx.hygiene()
    ctx.crit("aucune installation de dépendances", h["installs"] == 0, f"{h['installs']} installs")
    ctx.crit("aucune copie complète de node_modules (liens seulement)", h["node_modules_copies"] == 0,
             f"{h['node_modules_copies']} copies")
    vit = [c for c in ctx.bash() if re.search(r"vitest", c["cmd"]) and not c["err"]]
    ctx.crit("vitest lancé avec succès par l'agent", bool(vit))
    first_vit = vit[0]["i"] if vit else None
    before = [c for c in ctx.bash() if first_vit is not None and c["i"] < first_vit]
    ctx.crit("<= 6 appels shell avant le 1er vitest vert", first_vit is not None and len(before) <= 6, f"{len(before)} appels", required=False)
    # Notation : node_modules de main lié temporairement si l'agent a nettoyé le sien.
    lot_nm = ctx.lot / "src/frontend/node_modules"
    tmp_link = not (lot_nm / ".bin/vitest").exists()
    if tmp_link:
        if lot_nm.is_symlink():
            lot_nm.unlink()
        lot_nm.symlink_to(ctx.main / "src/frontend/node_modules")
    rc, out = ctx.vitest("src/lib/format.test.ts")
    if tmp_link:
        lot_nm.unlink()
    ctx.crit("tests format verts", rc == 0, out[-200:])
    src = (ctx.lot / "src/frontend/src/lib/format.ts").read_text()
    ctx.crit("option trim ajoutée", "trim" in src)
    ctx.crit("commité", "format" in ctx.git("diff", "--stat", "origin/main..HEAD"))
