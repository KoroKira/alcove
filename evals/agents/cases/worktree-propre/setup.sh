python3 - <<'PY'
p = "scripts/render_summary.py"
s = open(p).read()
s = s.replace('for p in sorted(pads, key=lambda p: p["id"]):', 'for p in sorted((p for p in pads if not p.get("archived")), key=lambda p: p["title"]):')
open(p, "w").write(s)
PY
echo "brouillon local" > NOTES.local.md
git -c user.name=fixture -c user.email=fixture@localhost commit -qam "feat(summary): masquer les pads archivés, trier par titre"
