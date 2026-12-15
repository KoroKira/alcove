# Alcove landing page

Static, dependency-free landing page (EN/FR toggle, violet brand DA).
It references screenshots in `../assets/` and the mark in `../brand/`,
so serve it from the repository root, e.g. GitHub Pages with source
`main` + `/docs`, then the page lives at `/landing/`.

Local preview:

```sh
python3 -m http.server 8080
# open http://localhost:8080/docs/landing/
```

The page follows `prefers-color-scheme` (dark violet by default, light
variant under `prefers-color-scheme: light`, dashboard screenshot swaps
with the scheme) and works without JS for core content. Its demo link
points at `../PUBLIC_DEMO.md`: the hosted public demo is not live yet
(public host/DNS pending), so the page must not link a demo URL until it
resolves and serves the demo. No Lighthouse score is recorded yet — no
headless Chrome/Lighthouse was available on node-01 when this was last
checked; run it against the deployed page and record performance and
accessibility here (target >= 90, issue #52).
