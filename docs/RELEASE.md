# Releasing Alcove

Checklist for cutting a release and deploying it to production. The rule that
overrides everything else: **no deployment without green tests, a verified
backup, and a ready rollback — and zero data loss.**

## Versioning

- The app (frontend package) follows SemVer; currently `1.0.0`.
- The CLI (`0.1.0`) and the MCP server (`1.1.0`) version on **separate
  cycles** and are not bumped in lockstep with the app. Only bump a component
  when that component actually changes.
- The `v1.0.0` tag already exists (commit `fffd082`). **Never move or
  re-create an existing tag.** The next release gets a new version number.
- Every release is documented in [../CHANGELOG.md](../CHANGELOG.md): move the
  `[Unreleased]` entries under the new version heading with the release date.

## Before cutting

- [ ] CI green on `main`: backend tests, database integration, frontend,
      dependency audit, trivy fs scan, image scan (built pad and LaTeX
      sidecar images: any CRITICAL, any fixable HIGH/CRITICAL outside
      the expiring ignores in `.trivyignore-image.yaml` /
      `.trivyignore-latex-image.yaml`, any baked-in secret), secret scan.
      (`rag-eval` and `benchmark-quick` are advisory and `build-and-push`
      GHCR is non-blocking; note their status, but they do not gate the
      release.)
- [ ] CHANGELOG `[Unreleased]` section reviewed and moved under the new
      version heading, dated.
- [ ] Version bumped where it belongs (app / CLI / MCP server independently).
- [ ] Known limitations still accurate (e.g. Excalidraw fork #28, JSONB
      removal #26).
- [ ] SBOMs generated from the release commit and attached to the
      release: `python3 scripts/generate_sbom.py --commit <sha>` plus
      the Trivy image SBOMs of the built pad/LaTeX images
      ([SUPPLY_CHAIN.md](SUPPLY_CHAIN.md)). List their SHA-256 in the
      release notes; regenerating from the tag must reproduce them.
- [ ] Signature status stated honestly in the release notes: releases
      and images are **not signed yet** (no signing key; see
      SUPPLY_CHAIN.md). Never imply signed artefacts before the signing
      decision is taken and proven on a real release.
- [ ] `support.json` updated: new version row (release date,
      `support_until` = release + 12 months minimum), previous rows
      still honour the 90-days-after-successor rule;
      `python3 scripts/check-support-policy.py` green. Security fixes
      in this release get a dated [SECURITY_JOURNAL.md](SECURITY_JOURNAL.md)
      entry and, once published, a GitHub Security Advisory
      ([VERSIONS_SUPPORT.md](VERSIONS_SUPPORT.md)).
- [ ] `security.txt` not expired (both copies:
      `src/frontend/public/.well-known/security.txt` and
      `docs/landing/.well-known/security.txt`); renew the `Expires:`
      date if the release crosses it.

## Backup gate (mandatory before any production deploy)

- [ ] Borg backup verified: latest archive completed successfully and
      listable, restore test done. Do not deploy while a backup is running.
- [ ] Fresh database dump of the day taken and verified
      (`pg_restore --list` on the dump).
- [ ] No purge of old releases or `.env` files without a verified Borg
      archive.

## Deploy

- [ ] Build/tag the release image (`sha-<short-sha>` if the GHCR image is not
      available) and pin it via `ALCOVE_IMAGE` in the central
      `/srv/alcove/.env` (the `.env` lives outside releases).
- [ ] Keep the previous release directory and the rollback symlink pointing
      at it, ready to flip back.
- [ ] Always deploy with the explicit project name:
      `docker compose -p alcove ...` — omitting `-p alcove` once created a
      stray project on the same bind mounts.
- [ ] Demo stack: always pass its env file,
      `docker compose --env-file /srv/alcove/demo/.env ...` — forgetting it
      caused a demo crash-loop (Postgres password mismatch).
- [ ] Keep only the last 5 releases.

## Verify after deploy

- [ ] All containers `healthy`, zero errors in the logs.
- [ ] Login works end-to-end (OIDC/Keycloak) — test with the dummy demo
      account, never with personal credentials.
- [ ] Canvas opens and syncs; demo writes are rejected (`403`).
- [ ] pgvector state sane (`RAG_PGVECTOR`, vector count, no `NULL`
      embeddings) when the release touches RAG.
- [ ] Landing, app and demo hostnames answer `200` (demo may `307`).

## Rollback

- [ ] Flip the `current` symlink back to the previous release and restart
      with `docker compose -p alcove up -d`.
- [ ] Re-verify health, login and canvas after rollback.
- [ ] If data was written by the bad release, restore from the pre-deploy
      dump only as a last resort and say so explicitly in the incident
      report.

## Tagging and publishing

- [ ] Tag the release commit (`vX.Y.Z`) on Gitea.
- [ ] **GitHub push, tag publication and any external announcement are done
      by Guilhem's hand only** — commits pushed to GitHub must be signed and
      authored by him. Agents prepare; they never publish.
- [ ] Update the roadmap issues / release notes links after publishing.
