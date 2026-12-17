# Alcove landing page

Static, dependency-free landing page (EN/FR toggle, violet brand DA
`#534AB7` / `#AFA9EC`, matte surfaces: no gradients, glass or glow).
This repository is the **source of truth** for the landing content;
the copy served in production is a synced snapshot, never edited
in place.

## Hosts

- `alcove.codicam.fr` — this landing page only. It 301-redirects
  `/api`, `/mcp` and `/ws` to the app host, but clients must not
  rely on that (not every MCP client follows a 301 on POST).
- `app-alcove.codicam.fr` — the app, its API and the MCP endpoint
  (`https://app-alcove.codicam.fr/mcp`, see `../MCP.md`). The
  invitation-request form on this page posts to
  `https://app-alcove.codicam.fr/api/invitations/request`; the
  landing CSP (`deploy/landing/default.conf`) allows that origin in
  `connect-src`, and the app must allow `https://alcove.codicam.fr`
  in `ALLOWED_ORIGINS` for the cross-origin POST to pass CORS.
- `demo-alcove.codicam.fr` — read-only demo.
- Access is invite-only: the page offers an invitation *request*
  form, never open registration.

## Syncing to production

The landing container (`docker-compose.landing.yml`) serves
`/srv/alcove/landing/site` read-only. The page references
`../assets/` and `../brand/`, which resolve to `/assets` and
`/brand` once `index.html` sits at the site root, so the mapping is:

| Repository | Served site |
|---|---|
| `docs/landing/index.html` | `index.html` |
| `docs/assets/` | `assets/` |
| `docs/brand/` | `brand/` |

Use `scripts/sync-landing.sh`: dry-run by default (prints the diff,
writes nothing), `--apply` to copy after backing up the target.
It never deletes files from the target.

## Local preview

The page references screenshots in `../assets/` and the mark in
`../brand/`, so serve it from the repository root:

```sh
python3 -m http.server 8080
# open http://localhost:8080/docs/landing/
```

The page follows `prefers-color-scheme` (dark violet by default,
light variant under `prefers-color-scheme: light`, dashboard
screenshot swaps with the scheme) and works without JS for core
content. No Lighthouse score is recorded yet — no headless
Chrome/Lighthouse was available on node-01 when this was last
checked; run it against the deployed page and record performance
and accessibility here (target >= 90, issue #52).
