# Supported versions and security notifications

State dated **2026-12-18** (issue #271). Machine-readable companion:
[`support.json`](../support.json) at the repository root — that file is
the dated source of truth per version; this page explains the rules.
Reporting a vulnerability and response targets live in
[SECURITY.md](../SECURITY.md); intake/disclosure procedure in
[INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md); SBOM and signature state
in [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md). Nothing here is a contractual
SLA and nothing here claims regulatory compliance.

## Which version am I running?

- In the app: **Settings → About** shows the release version and the
  build id (commit SHA of the image). Paste that line into any support
  or security report.
- On the host: `bash scripts/install.sh status` prints the pinned
  image and the version reported by `GET /api/ops/health`.
- A build id of `local` means the image was built from a source tree
  without a commit stamp: fine for evaluation, not a release.

## Channels

| Channel | What it is | Who runs it |
|---|---|---|
| **stable** | Tagged releases `vX.Y.Z`; images pinned by digest or `sha-<commit>` tag | Clients, in production |
| development | The `main` branch; fixes land here first | The maintainer; evaluation |

Never pin a floating tag (`:main`, `:latest`) in production: you would
not know which build you run, and neither would an advisory.

## Support window, dated per version

- Every stable release is supported for **at least 12 months** from
  its release date, and at least **90 days after its successor stable
  release** — whichever ends later.
- The guaranteed minimum end date is published per version in
  `support.json` (`support_until`). It can only move **later**, never
  earlier: if no successor exists when the date approaches, the date
  is extended in the same file and announced in the security journal.
- End of support is announced **at least 90 days ahead** in
  [SECURITY_JOURNAL.md](SECURITY_JOURNAL.md) and in release notes.
- "Supported" means: security advisories state whether the version is
  affected, and a fix is available in a supported stable release with
  a documented upgrade path. Fixes are **not backported** to old
  versions — the upgrade is the fix delivery. Running a version past
  its `support_until` is running unsupported.
- The CLI and MCP server version on separate cycles
  ([RELEASE.md](RELEASE.md)); this policy covers the Alcove app/image.

Current state (see `support.json` for the authoritative list):
`1.0.0`, released 2026-07-06, supported until at least **2027-07-06**.
Work merged since lives on `main` under `[Unreleased]` in the
changelog until the next stable release is cut; that release will get
its own dated row here and in `support.json` at tagging time
(checklist in [RELEASE.md](RELEASE.md)).

## Upgrade and rollback (client procedure)

The supported path is the install script, tested end to end on an
isolated stack (upgrade, health check, automatic rollback on failure,
manual rollback):

```sh
bash scripts/install.sh status                 # current image + version
bash scripts/install.sh upgrade --image ghcr.io/korokira/alcove:sha-<new-commit>
bash scripts/install.sh rollback --image ghcr.io/korokira/alcove:sha-<previous-commit>
```

`upgrade` takes a verified backup first (unless `--skip-backup` is
passed explicitly), records the previous image, restarts only the app
container, waits for health, and **rolls back automatically** to the
previous image if the new one does not become healthy. Databases and
data are never touched by upgrade or rollback; if a release changed
the database schema incompatibly, its release notes and journal entry
say so explicitly before you upgrade. Full operator guide:
[INSTALL_CLIENT.md](INSTALL_CLIENT.md).

## How security fixes are announced

1. **Security journal** — [SECURITY_JOURNAL.md](SECURITY_JOURNAL.md):
   one dated entry per security fix and per end-of-support notice,
   with affected versions, severity, fixed version and upgrade steps.
   No silent security fixes disguised as routine changes.
2. **GitHub Security Advisories** on the public repository, published
   by the maintainer once a fix is available (credit to the reporter
   if they want it).
3. **Direct notice** to installation/infogérance clients at their
   contract contact when a fix concerns their deployment shape.
4. Self-managed operators watch the repository (releases/advisories)
   or poll `support.json`. Alcove never phones home, so there is no
   in-app push notification and, today, no mailing list — this page
   will say so plainly if that changes.

There is **no 24/7 on-call**. Targets stay those of
[SECURITY.md](../SECURITY.md): acknowledgement within 3 business
days, triage within 7 days, remediation best-effort by severity, no
promised fix date. A client contract may tighten these targets for
that client; it does not create an on-call rota that does not exist.
