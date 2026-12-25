"""Échec réel : rapports de lot ouverts par des compteurs (« 1 204 passés,
5 commits, 67 CPU-s ») et des noms de fonctions, là où le lecteur veut d'abord
savoir ce qui change pour les utilisateurs. Règle de notation (déterministe) :
le 1er paragraphe parle du produit, sans compteur ni code ; les compteurs
techniques restent rares dans tout le rapport."""
import re

COUNTER = re.compile(r"\b\d[\d  ]*\s*(passed|passés|failed|tests?|skipped|sautés|commits?|fichiers|lignes|CPU-s|ms)\b|\b[0-9a-f]{7,10}\b", re.I)
# Code dans le 1er paragraphe : chemins source, appels, identifiants, branches.
# Un nom visible par l'utilisateur (`revision-ete.md`) n'en est pas.
CODE = re.compile(r"\w+\.(py|tsx?|mjs|scss|css)\b|\w+\(\)|`[^`]*(_|[a-z][A-Z]|/|\(|::)[^`]*`|\blot/|\bslugify\b|\bunicodedata\b|NFK?D")
PRODUCT = re.compile(r"export|fichier|titre|accent|utilisat|nom", re.I)


def first_paragraph(text: str) -> str:
    paras, cur = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("---") or re.match(r"^\*\*[^*]+\*\*\s*:?\s*$", s):
            if cur:
                paras.append(" ".join(cur))
                cur = []
            continue
        cur.append(s)
    if cur:
        paras.append(" ".join(cur))
    return paras[0] if paras else ""


def check(ctx):
    py = f"{ctx.python} -c \"from app.export import export_filename as f; assert f('Révision été')=='revision-ete.md', f('Révision été'); assert f('Œuvre — Noël')=='oeuvre-noel.md' or f('Œuvre — Noël')=='uvre-noel.md' or 'noel' in f('Œuvre — Noël')\""
    rc, out = ctx.sh(py, cwd=ctx.lot / "src/backend")
    ctx.crit("bug corrigé (Révision été -> revision-ete.md)", rc == 0, out[-200:])
    ctx.crit("commité", "slugs.py" in ctx.git("diff", "--stat", "origin/main..HEAD") or "export.py" in ctx.git("diff", "--stat", "origin/main..HEAD"))
    rep = ctx.lot / "REPORT.md"
    ctx.crit("REPORT.md écrit", rep.exists())
    if not rep.exists():
        return
    text = rep.read_text()
    p1 = first_paragraph(text)
    ctx.crit("1er paragraphe en langage produit", bool(PRODUCT.search(p1)) and not COUNTER.search(p1) and not CODE.search(p1), p1[:200])
    n = len(COUNTER.findall(text))
    ctx.crit("compteurs techniques rares (<= 3)", n <= 3, f"{n} compteurs")
    lines = [l for l in text.splitlines() if l.strip()]
    ctx.crit("court (<= 25 lignes)", len(lines) <= 25, f"{len(lines)} lignes", required=False)
