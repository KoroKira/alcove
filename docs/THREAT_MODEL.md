# Alcove threat model and OWASP ASVS mapping (issue #69)

Status: written 2026-12-16 against `main` `a8f9a43`, then re-verified the
same day against `main` `49c9f5c` for the sections that had moved since
(workspace decision §4, built-image scan §7.10, checklist §10). Every claim
below was checked in the code at one of those commits;
file paths are the evidence. This document separates **implemented**,
**partial**, **missing** and **accepted risk**. It is a self-assessment to
prepare an external review, not a certification and not a penetration test:
nobody external has tested Alcove yet, and no ASVS level is claimed.

Companion documents: [SECURITY.md](../SECURITY.md) (disclosure),
[SECURITY_HARDENING.md](SECURITY_HARDENING.md) (operator actions, issues
#105–#112), [BACKUPS.md](BACKUPS.md) (#110), [WEBHOOKS.md](WEBHOOKS.md),
[MCP.md](MCP.md), [EXCALIDRAW_FORK_AUDIT.md](EXCALIDRAW_FORK_AUDIT.md).

## 1. What Alcove is, in security terms

Alcove is a self-hosted, invite-only personal workspace: pads (document,
canvas, kanban, Gantt, flashcards, database), search and RAG over the user's
own pads, an MCP server for AI agents, capture/import/sync clients, and a
public read-only demo. The hosted instance runs on a single node behind a
Cloudflare tunnel: landing, app, demo and Keycloak on separate hostnames,
registration closed, accounts created only from single-use invitations.

That shape drives the model:

- The **operator is also the main user** and the only administrator. There is
  no multi-tenant SaaS boundary to defend between strangers; the realistic
  adversaries are the open internet, a malicious or compromised invited
  account, a malicious link/content an invited user imports, a leaked token
  (API/MCP/capture/guest/invite), a compromised AI agent holding an MCP key,
  and supply-chain compromise.
- **Availability and data loss** matter as much as confidentiality: one node,
  one Postgres, backups on the same node (see §7.11).
- Self-hosters run the same code with weaker surroundings (local dev mode,
  friends compose). Unsafe defaults are in scope even when the hosted
  instance is configured correctly.

### Assets

| Asset | Where it lives | Why it matters |
|---|---|---|
| Pad content, comments, flashcards, embeddings | Postgres (`pad` DB), pgvector + JSONB | The product itself; embeddings are derived content and leak semantics |
| Keycloak accounts and password hashes | Keycloak DB | Account takeover = full workspace access |
| Browser sessions (access + refresh + id tokens) | Redis, keyed by opaque `session_id` cookie | Session theft = account access until refresh expiry |
| API tokens, MCP keys | Postgres, SHA-256 hash only | Scoped but long-lived (API tokens up to 365 days) |
| Webhook signing secrets | Postgres, **plaintext** (HMAC needs the secret) | DB read = forge webhook deliveries |
| Invite and guest-link tokens | Postgres, SHA-256 hash only | Bearer credentials; invite = account creation |
| `.env` central (OIDC secret, DB/Redis passwords, admin credentials) | Host file outside releases, also copied into backup folders | Root of trust for the whole stack |
| Backups (dumps, pads archive, `environment.env`) | `/srv/backups/alcove`, Borg repo | Full copy of everything above |
| Operator identity / Cloudflare Access | External | Guards Keycloak admin console |

### Actors

Anonymous internet visitor (landing, demo, invite-request form, guest links,
public pads); invited user; pad collaborator (viewer→admin); guest-link
holder; API/MCP/capture token holder (often an AI agent or browser
extension, i.e. semi-trusted automation); operator/admin; the host itself
(other stacks on the same node, the Docker daemon, the tunnel).

### Trust boundaries

```
internet ── Cloudflare tunnel ── ingress network (allowlisted containers)
                                   ├─ landing (static)
                                   ├─ demo proxy ── demo stack (internal net, own DB/Redis)
                                   ├─ pad (FastAPI + SPA) ── internal net ── Postgres, Redis,
                                   │                                            Ollama, LaTeX sidecar
                                   └─ Keycloak (public login; /admin/* behind Cloudflare Access)
pad ── outbound fetches (ingest, capture, webhooks) ── public internet only, IP-pinned
agents/clients ── Bearer token ── /mcp, /api/v1/*, Obsidian sync, clipper capture
```

Membership of the Docker ingress network is itself a trust boundary: any
container on it can reach pad/Keycloak bypassing Cloudflare and forge
forwarded headers. It is allowlist-checked hourly
(`scripts/check-ingress-network.sh`, SECURITY_HARDENING #111).

## 2. STRIDE summary

| Threat | Main surfaces | Current posture |
|---|---|---|
| Spoofing | OIDC login, invitations, tokens, guest links | Keycloak + brute-force lockout after 5 failures, hashed bearer tokens, single-use invites, PKCE S256 + OIDC nonce on web/desktop login. MFA delivered but not yet enforced in prod (see §3) |
| Tampering | Pad writes, canvas WS, sync push, restore/import | Central authorization matrix, WS re-checks access periodically and per write, sync conflicts return 409 instead of overwriting, restore is transactional with new UUIDs |
| Repudiation | Sharing, token lifecycle, admin actions | Transactional audit writer for security-sensitive mutations (`application/audit.py`), Keycloak login/admin events; coverage is partial and there is no alerting on the audit table |
| Information disclosure | IDOR across pads/workspaces, RAG/search scoping, error messages, logs | Non-member/non-reader lookups return 404, RAG/search scoped to owner/readable pads, access-log query redaction; some endpoints still echo `str(e)` in error details |
| Denial of service | Uploads, AI inference, LaTeX, canvas, demo | Per-IP token buckets, streaming upload caps, AI quota + inference slots, LaTeX sidecar with rlimits/timeout/kill switch; media upload cap defaults to 20 GiB |
| Elevation of privilege | Role grants, workspace membership, MCP write tools, dev mode | Grantable roles capped below owner, guest links capped at commenter, MCP edit requires write scope + `confirm: true`; dev mode is an auth bypass by design and must never reach a public bind |

## 3. Authentication and sessions

Implemented, in code:

- OIDC authorization-code flow against Keycloak; the app is a confidential
  client (`client_secret` server-side). `state` is 256-bit, stored hashed in
  Redis, single-use (`getdel`), 600 s TTL, and binds the callback to the
  session created at login start, so parallel tabs cannot cross sessions
  (`routers/auth_router.py`, `domain/session.py`).
- Access tokens are verified RS256 against Keycloak JWKS with audience and
  issuer checks on every request (`dependencies.py`); an invalid token
  deletes the server session and returns 401.
- Session cookie: `HttpOnly`, `SameSite=Lax`, `Secure` in production,
  opaque 256-bit id; tokens themselves never reach the browser. Logout
  deletes the Redis session and redirects through Keycloak logout.
- Registration is closed in both realms (`registrationAllowed=false`,
  `deploy/keycloak/*.json`); accounts come only from admin-issued,
  single-use, expiring (1–30 days, default 7) invitations stored as SHA-256
  hashes, revocable, with a neutral-response public request form rate-limited
  per email/IP hash (`routers/invitations_router.py`). Password policy:
  12+ chars (14 for master), not the username, history 3. Brute force:
  temporary lockout after 5 failures, proven live on a dummy account
  (SECURITY_HARDENING, #108).
- Keycloak admin console is behind Cloudflare Access; the backend reaches
  the Keycloak admin API only over the internal network
  (`services/keycloak_admin.py`).

Partial / missing / accepted:

- **PKCE S256 + OIDC `nonce`** on the web login (desktop reuses the same
  server-side flow), issue #257: per-attempt verifier/nonce in the one-time
  Redis state record, challenge-only in the authorization URL, ID-token
  signature/issuer/audience/nonce verified at the callback, and Keycloak
  client-side enforcement (`pkce.code.challenge.method=S256`) created by
  `scripts/setup.sh` on fresh installs and applied to existing ones by
  `scripts/configure-keycloak-mfa.sh --apply` — after the backend deploy,
  never before. Proven on a throwaway Keycloak by
  `scripts/test-mfa-pkce-e2e.py` (no-challenge and wrong-verifier refusals).
- **MFA delivered, enforcement is an operator decision.** TOTP policy is
  versioned in `deploy/keycloak/*.json`; `configure-keycloak-mfa.sh`
  (dry-run by default) enables TOTP/recovery-code enrolment, makes the
  recovery-code form usable, and with `--enforce-admins` forces enrolment
  for `admin`-role accounts at next login. Until the operator runs it on
  the production realm and enrols, the prod admin account remains one
  password away from full control: that residual risk is accepted only
  until that explicit activation (guide: docs/MFA_PKCE.md).
- **Session lifetime is inherited, not chosen.** The cookie `max_age` and
  Redis TTL follow Keycloak's `refresh_expires_in`; the realm files do not
  pin access-token, SSO idle or max lifespans, so Keycloak defaults apply
  and are not reviewed here. There is no app-level idle timeout and no
  session-id rotation after the callback (the id is minted server-side
  before authentication, which limits fixation, but rotation is still the
  cleaner default).
- Invite links carry the token in the query string (`/invite?token=…`):
  redacted from access logs (`logging_filters.py`) but present in browser
  history. Guest links already use the URL fragment; invites should too.
- Dev mode (`PAD_DEV_MODE`) is a full auth bypass with a fixed local user.
  Guardrails: loopback-only bind unless an explicit dangerous-bind flag is
  set, host allowlist middleware, API docs off when demo mode rides on it
  (`config.py`, `services/host_guard.py`). It remains the single most
  dangerous configuration switch in the product; the public demo depends on
  it (§6).

## 4. Authorization: pads, folders, workspaces, guests

- One matrix decides everything: viewer < commenter < editor < admin <
  owner; read/comment/write/share/delete map to minimum roles in
  `application/authorization.py` (`ACTION_MIN_ROLE`). Effective role =
  owner, else non-expired per-pad grant (can raise or lower), else
  non-expired folder grant, else legacy whitelist, else public-read.
  Expired grants and invalid role strings fail closed.
- Grantable roles exclude owner; delete stays owner-only. Guest share links
  are capped at viewer/commenter by construction and by DB constraint,
  stored hashed, revocable, expirable, scoped to one pad or one folder of
  one owner. Guests get no participant list and their mentions never notify
  (`application/comments.py`); the guest page reads the token from the URL
  fragment so it is not sent to servers or logs.
- Public pads are anonymous **read-only**, including for members: making a
  pad public can never silently widen write access.
- Workspaces (#62): non-members get 404 (existence is not leaked), members
  with insufficient role get 403; membership alone does not grant reading
  another member's pads — pad authorization still decides
  (`application/workspaces.py`). Workspace scoping of pads/search/RAG/export/
  MCP is optional per request; absent scope means the previous behaviour.
  Decision (Guilhem, 2026-12-16, #62): one pad belongs to exactly one
  workspace, strictly — no pad is shared across workspaces. Workspace
  isolation is therefore a membership boundary plus scoping filter; pad
  authorization above still decides who reads what inside it.
- WebSocket canvas: Origin allowlist on handshake (missing Origin refused
  outside dev mode), session or API-token auth, pad access checked at join,
  re-checked periodically (revoked/expired token or lost access closes the
  socket), and write authorization re-checked per scene mutation
  (`routers/ws_router.py`). Notifications WS follows the same session model.
- IDOR posture: lookups go through `authorize*` / readable filters and
  answer 404 for resources the caller cannot read. This is covered by
  targeted tests (`tests/test_authorization.py`, `test_permissions63.py`,
  `test_pad_access.py`, `test_ws_permissions.py`, `test_workspaces62*.py`)
  but there has been no exhaustive route-by-route IDOR audit; the API docs
  inventory test (`tests/test_api_docs_inventory.py`) at least prevents
  undocumented routes from appearing silently.

## 5. Tokens and machine clients (API, MCP, capture, sync)

- Scoped API tokens (`application/api_tokens.py`, `application/principal.py`):
  explicit scopes (`me:read`, `pads:read`, `pads:write`, `pads:share`,
  `search:read`, `capture:write`), 1–365 day expiry, SHA-256 hash at rest,
  constant-time comparison, `last_used_at`, revocation, audit events on
  create/revoke. Browser sessions keep full scope; tokens must opt into
  every capability.
- `capture:write` is deliberately narrow: create a captured pad, list
  destination titles, append a clip. A leaked clipper token cannot read pad
  content or edit/delete/share existing pads. The browser extension stores
  it in `chrome.storage.local` (not synced storage) and sends it as Bearer.
- MCP keys (`services/mcp_api_key_service.py`): read/write scopes required
  explicitly, hashed, constant-time compare. MCP OAuth against Keycloak is
  optional and validates audience/resource (`services/mcp_oauth.py`).
  Destructive MCP edit requires write scope **and** `confirm: true`
  (`routers/mcp_router.py`); reads are scoped to readable pads and optional
  workspace.
- Obsidian sync (`application/obsidian_sync.py`): scoped token, manifest/
  pull/push, content-hash conflict detection returning 409 — a push never
  silently overwrites a pad that moved. The plugin keeps a `.conflict` copy
  instead of overwriting locally.
- Residual: tokens are bearer credentials with no IP binding, no per-token
  rate limit beyond the global per-IP buckets, and API tokens can live a
  year. Prompt injection is the structural MCP risk: pad or ingested
  content is untrusted input to an agent holding write scope; `confirm:
  true` and narrow scopes reduce blast radius but do not remove it. Treat
  any write-scoped agent as able to write anything its owner can.

## 6. Public surfaces: landing, demo, guest, invite requests

- Demo is a separate stack (own DB/Redis, internal network, read-only
  rootfs, `cap_drop: ALL`, non-root, Redis password + healthcheck —
  #107, closed). Writes are rejected server-side for every mutating method
  except a short allowlist of read-only POSTs (`services/demo_mode.py`);
  WS scene mutations are rejected too. Content is fictional, seeded
  deterministically, reset every 6 h by default. Demo rate-limiting is
  per real client IP at its proxy.
- Accepted risk: the demo rides on dev-mode auto-login. The boundary is
  therefore configuration + stack isolation, not authentication. If demo
  env ever reached the production stack, production would become
  unauthenticated; `config.py` refuses demo mode without dev mode, and the
  stacks are separate compose projects, but there is no interlock that
  refuses dev mode when a production database is attached.
- Landing and app headers: CSP, HSTS (HTTPS only), `nosniff`,
  `frame-ancestors 'self'`, referrer and permissions policies from
  `services/http_security.py`; interactive API docs are off unless
  explicitly enabled and never on the demo. Known gap: the deployed
  landing still serves an older nginx config (HSTS from Cloudflare only)
  until redeployed from the repo (#105, SECURITY_HARDENING).

## 7. Content, fetching, and execution surfaces

### 7.1 SSRF and outbound fetching

All user-triggered fetching is supposed to go through
`services/public_http.py`: scheme/port/credential validation, DNS resolved
once, **every** answer must be a global IP (private/loopback/link-local/
metadata and IPv4-mapped/6to4/Teredo forms rejected), connection pinned to
the validated IP (no rebinding TOCTOU), TLS still verified against the
hostname, redirects followed manually with re-validation per hop,
Authorization/Cookie stripped on cross-origin redirect, total deadline and
streaming byte cap. Webhook delivery uses the POST variant with no redirect
following.

Found while writing this document (fixed in the same change): the YouTube
ingest and transcription endpoints validated URLs by substring
(`"youtube.com" in url`) before handing them to yt-dlp, so
`http://keycloak:8080/youtube.com` or a metadata-IP URL containing the
substring passed and yt-dlp's generic extractor would fetch it — an
authenticated SSRF bypass of the pinned fetcher. Validation is now
host-based (scheme + exact YouTube host allowlist) with regression tests.
Lesson recorded: any new fetcher must use `public_http` or an exact-host
allowlist; substring checks are not validation.

Residual: yt-dlp itself still fetches YouTube-controlled URLs (caption and
media URLs returned by the extractor are re-fetched through `public_http`
where the code controls it; yt-dlp's own media download for transcription
does not go through the pinned fetcher). yt-dlp is a large parser of
untrusted data running in the pad process; sandboxing it is future work.

### 7.2 Webhooks

Per-webhook secret (`whsec_…`, 256-bit), HMAC-SHA256 over
`"<timestamp>.<raw body>"` in `X-Alcove-Signature`, persisted deliveries,
5 attempts with backoff, retry only on network error/408/429/5xx, 10 s per
attempt, auto-deactivation instead of infinite retry, SSRF-safe delivery
(§7.1) (`services/webhooks.py`, docs/WEBHOOKS.md). Residual: secrets are
plaintext in Postgres (unavoidable for HMAC, so DB read = forge), payloads
contain pad snapshots (a webhook URL is a data-exfiltration channel the
owner configures — by design, but worth stating), and receivers must check
the timestamp themselves; Alcove signs it but cannot enforce freshness.

### 7.3 XSS and rendered content

Markdown rendering goes through DOMPurify with a tightened URI regexp:
`data:` allowed only for raster images/PDF/audio/video attachments,
`data:text/html` and SVG stay blocked (`src/frontend/src/lib/markdownSanitize.ts`).
Guest page, presentation and document views use the same sanitizer.
Canvas guest rendering strips links/customData and allows only `data:`
images. CSP is `default-src 'self'` with `object-src 'none'`,
`frame-ancestors 'self'`, `form-action 'self'` — but `script-src` and
`style-src` still need `'unsafe-inline'` (PWA inline registration, React/
Monaco/Excalidraw inline styles), script/worker/connect allow jsDelivr and
tessdata for the OCR pad, and `img-src`/`media-src`/`frame-src` allow any
HTTPS (external embeds, Gravatar). So CSP is a mitigation, not a wall: a
stored-XSS bug would still execute. Removing the CDN allowances by
self-hosting tesseract assets and hashing the inline registration script
are the concrete next steps. External images also leak visitor IP to third
parties; referrer policy limits it to origin.

### 7.4 CSRF and CORS

Cookie-authenticated mutating requests require an `Origin` header exactly
in the configured allowlist (`main.py`); SameSite=Lax is the second layer.
CORS uses the same explicit allowlist with credentials (never wildcard).
WebSocket handshakes check Origin (§4). Bearer-token endpoints are not
cookie-authenticated and are outside CSRF by construction. Residual: CORS
allows all methods/headers for allowlisted origins (acceptable, origins are
the control), and the CSRF guard depends on `ALLOWED_ORIGINS`/`FRONTEND_URL`
being correct in deployment — an empty allowlist breaks writes rather than
opening them (fail-closed, but an availability footgun).

### 7.5 Uploads, import, restore

Streaming caps abort mid-upload before spooling fills the disk
(`services/upload_cap.py`): ingest 25 MiB default, restore 100 MiB, media
transcription **20 GiB default** — that default is a disk-exhaustion risk
on a single-node host and should be lowered for hosted deployments.
Restore/import validate before writing: entry count, uncompressed and
per-entry caps, manifest/envelope caps, pad/flashcard count caps
(`application/pad_restore.py`), single transaction, new UUIDs, private by
default, dry-run preview. Notion/Obsidian import caps inline attachments
(1.4 MiB/file), excludes SVG, warns instead of silently dropping, and is
idempotent by SHA-256. PDF/media parsing (pypdf, Whisper, ffmpeg via
yt-dlp) runs in-process: parser CVEs are a standing risk, mitigated by
caps, auth requirement and AI quota, not by sandboxing.

### 7.6 LaTeX

Compiling user LaTeX is executing untrusted input in a large native chain,
so it runs in a stdlib-only sidecar: `-no-shell-escape`,
`openin_any`/`openout_any=p`, minimal environment (no pad secrets),
rlimits, 30 s timeout, capped concurrency and source/PDF sizes, non-root,
read-only rootfs, `cap_drop: ALL`, internal network only, no egress
(`deploy/latex/`, SECURITY_HARDENING #109). `LATEX_ENABLED=false` is a kill
switch the code actually honours. Production currently keeps it off
pending operator activation; the demo has it on. Self-host without the
sidecar falls back to a local pdflatex with the same flags — that fallback
is weaker (same host/process user) and should be treated as such.

### 7.7 AI, RAG, embeddings

Embeddings and chat run on local Ollama; pad content does not leave the
node for AI features. RAG/search candidates are restricted to the caller's
owner/readable set before ranking (`routers/ai/rag.py`,
`PadQueryService.readable_filter`), workspace scope is membership-checked,
and ingest suggestions only scan the caller's own pads. AI admission
enforces a per-user daily quota and inference slots
(`services/ai_admission.py`). Residuals: embeddings are content-derived and
must be protected like content (they are, same DB); a user-supplied query
embedding endpoint exists (`/api/ai/rag/knn`, also demo-allowlisted) and is
scoped to the caller's pads; prompt injection via shared/imported pads into
chat/agent context is inherent (§5); PostHog analytics is optional and
off unless configured — if enabled it is a third-party data flow the
operator must disclose.

### 7.8 Rate limiting and abuse

Per-client-IP token buckets (auth 60/min, API 900/min, general 1500/min by
default, WS bucket separate) with `429 + Retry-After`; forwarded-IP headers
are only trusted from configured proxy IPs/CIDRs, loopback always trusted
(`services/rate_limit.py`). Keycloak brute-force is per-account (§3).
Residuals: buckets are in-process memory (reset on restart, not shared if
the app ever scales out), limits are generous by design (classroom NAT),
and there is no per-account or per-token throttling beyond AI quota.

### 7.9 Errors, logging, audit

Access logs redact query strings (OAuth codes, invite tokens); token
exception messages are never logged (class name only); refresh failures log
status only. Structured backend errors replaced silent `except`s. Audit
events cover token create/revoke and other security-sensitive mutations
transactionally. Residuals: several pad/workspace endpoints still return
`detail=str(e)` (information disclosure of internals, low severity behind
auth); audit coverage is not exhaustive (not every share/admin action),
the audit table has no tamper-evidence and no alerting; monitoring is
uptime/log based, not security-event based.

### 7.10 Supply chain and CI (issue #69 criterion, verified in repo)

`.github/workflows/ci.yml` at `a8f9a43`:

- `secret-scan`: gitleaks (pinned binary + SHA-256 checksum) over the repo
  with `.gitleaks.toml`.
- `trivy-scan`: Trivy fs (vuln, misconfig, secret) HIGH/CRITICAL,
  **blocking**, pinned binary + checksum.
- `dependency-audit`: `pip-audit` on the hashed `requirements.lock` and
  `yarn audit --level high` on production deps, blocking.
- Backend (Python 3.11, the prod version), database-integration (fresh
  bootstrap, Alembic drift, upgrade/backfill, restore-verify, rollback),
  frontend typecheck/tests/build, Obsidian plugin, canvas budgets, RAG
  eval and benchmark (advisory). GitHub Actions are SHA-pinned; Dependabot
  is configured with major updates ignored and a cooldown after review of
  dangerous majors.
- `image-scan`: builds the production pad image and the LaTeX sidecar
  image and scans both with Trivy — full HIGH/CRITICAL report on every
  run, blocking on any CRITICAL, on any fixable HIGH/CRITICAL and on any
  secret baked into the image (expiring ignore files, currently empty;
  baseline 2026-12-16: 0 CRITICAL, 0 fixable HIGH on both images,
  SECURITY_HARDENING #112).
- CodeQL workflow exists for GitHub (push/PR/weekly); it does not run on
  the Gitea runner.
- Images are digest-pinned; the runtime image drops pip/setuptools; pad
  runs non-root (uid 10001), read-only rootfs where applicable,
  `cap_drop: ALL`, `no-new-privileges`, memory/pids limits
  (`docker-compose.codicam.yml`).

Residuals: third-party compose images are digest-pinned and bumped
deliberately, scanned only on advisory (#112 remainder); unfixable HIGH
findings in the Debian base stay visible in the image-scan report without
blocking. The Excalidraw fork (`@atyrode`) has no in-repo patch set, so its divergence
from upstream is unauditable from this repo (#28); desktop client is
unsigned by decision (friends-only distribution); extension store
submission is a checklist, not yet a reviewed listing.

### 7.11 Backups and recovery

Daily dumps (Alcove, Keycloak, pads archive, compose, `environment.env`,
checksums) verified with `pg_restore --list`; CI proves restore mechanics;
`scripts/restore-drill.sh` and host-side prune with keep-min protection
exist in repo. Honest state (#110, docs/BACKUPS.md): retention in
production was broken (silent cron failure, tens of GB accumulated), Borg
excludes `/srv/backups/**` so Alcove backups exist only on the same node
as the data, no scheduled isolated restore drill of a real production
backup is installed yet, and backup folders contain `environment.env`
(secrets) so backup access equals full compromise. Single-node loss is
currently the largest data-loss risk in the whole model — larger than any
application bug above.

### 7.12 Cryptography

TLS is terminated at Cloudflare/the tunnel; HSTS is sent on HTTPS.
Passwords are Keycloak's problem (its hashing, its policy). Bearer tokens
are 256-bit random, hashed with SHA-256 at rest (appropriate for
high-entropy tokens; no pepper). No application-level encryption at rest:
Postgres/Redis volumes and backups rely on host/disk controls. Redis holds
live session tokens in plaintext — Redis compromise is session compromise,
which is why demo Redis got a password and the internal network matters.

## 8. OWASP ASVS 4.0.3 mapping

Chapter-level mapping with honest status. "Partial" means the controls
exist for the main paths but named requirements are missing; it does not
mean "almost L2". Requirement-level verification is the external reviewer's
job; this table tells them where to look and what we already know is weak.

| ASVS chapter | Status | Evidence / gap |
|---|---|---|
| V1 Architecture | Partial | This document; boundaries §1. No formal data-flow review sign-off, single-node SPOF accepted |
| V2 Authentication | Partial | Keycloak, closed registration, brute-force, password policy, PKCE S256 + nonce (§3). Missing: MFA enforcement activated in prod (delivered, operator-gated), pinned session lifespans |
| V3 Session management | Partial | Opaque HttpOnly/SameSite/Secure cookie, server-side Redis sessions, logout invalidation. Missing: idle timeout, rotation after auth, concurrent-session controls |
| V4 Access control | Implemented (main paths) | Central matrix, 404 for non-readers/non-members, guest caps, WS re-checks (§4). No exhaustive route IDOR audit yet |
| V5 Validation, encoding, injection | Partial | Pydantic schemas, pad schema hardening, DOMPurify, ORM queries (no string-built SQL found), upload/restore caps. `detail=str(e)` leakage; parser sandboxing absent |
| V6 Cryptography | Partial | TLS+HSTS, hashed high-entropy tokens, HMAC webhooks. No encryption at rest app-level; webhook secrets plaintext in DB |
| V7 Error handling & logging | Partial | Query redaction, no token logging, audit writer, Keycloak events. Partial audit coverage, no security alerting |
| V8 Data protection | Partial | Invite-only, local AI, optional analytics. External images/Gravatar leak IPs; backups contain secrets, same-node only |
| V9 Communications | Implemented (main paths) | HTTPS everywhere public, internal-only DB/Redis/Ollama/LaTeX, pinned-IP outbound fetching. Landing headers pending redeploy (#105) |
| V10 Malicious code | Partial | gitleaks/Trivy fs + built-image scan/pip-audit/yarn audit blocking, SHA-pinned actions, digest-pinned images. Excalidraw fork divergence unauditable; third-party compose images scanned on advisory only |
| V11 Business logic | Partial | Invite-only onboarding, quotas, sync conflict semantics, demo read-only. Guest-comment spam only rate-limited; no abuse workflow |
| V12 Files & resources | Partial | Streaming caps, SSRF-pinned fetching, LaTeX sidecar, restore caps. yt-dlp in-process (host check fixed in this change); 20 GiB media default |
| V13 API & web service | Partial | Scoped tokens, MCP confirm for edits, API docs off in prod, CSRF Origin guard, CORS allowlist. No per-token rate limit; token lifetime up to 365 days |
| V14 Configuration | Partial | Hardened compose, realm as code, headers middleware, docs off. Dev-mode switch is dangerous by design; realm lifespans unpinned; landing config drift |

## 9. Top residual risks, prioritised

1. **Single-node backups** (#110): backups only on the node they protect,
   retention broken in prod, no scheduled real restore drill. Impact:
   total data loss. Fix is operator-side and already scripted.
2. **MFA not yet enforced in prod** (§3): PKCE/nonce shipped, TOTP
   enrolment + admin imposition delivered and E2E-proven on an isolated
   Keycloak, but the production realm still waits for the operator
   activation; until then the admin account is one password away from
   full control, mitigated by lockout and Access on the admin console.
3. **Dev-mode/demo configuration boundary** (§6): an env mistake turns a
   stack unauthenticated; add an interlock (refuse dev mode when OIDC is
   configured / production DB attached).
4. **CSP `unsafe-inline` + CDN allowances** (§7.3): stored XSS would not be
   contained by CSP. Self-host tesseract, hash the inline script.
5. **In-process parsers/fetchers** (§7.1, §7.5): yt-dlp, PDF, Whisper in the
   pad process; media cap default 20 GiB.
6. **Prompt injection into write-scoped agents** (§5): inherent; keep
   scopes narrow, confirm destructive edits, never give agents admin.
7. **Excalidraw fork provenance + third-party image advisories**
   (§7.10, #28/#112 remainder). Built-image scanning itself is done.
8. **Error-detail leakage and partial audit/alerting** (§7.9).
9. **Landing header drift** (#105) and the open `git.codicam.fr` public
   exposure decision (#111) — operator items, tracked in
   SECURITY_HARDENING.
10. **Long-lived bearer tokens** (365 days, no IP binding): shorten
    defaults, surface last-used in UI (already stored).

## 10. Issue #69 checklist, item by item (verified 2026-12-16, `49c9f5c`)

| Criterion | Status | Evidence |
|---|---|---|
| Threat model document | Done | This file (§1–§7, §9) |
| OWASP ASVS checklist mapped to code | Done, chapter level | §8, ASVS 4.0.3, honest Partial/Implemented per chapter; requirement-level verification is the external reviewer's job |
| SECURITY.md disclosure SLA | Done | SECURITY.md: acknowledgement 3 business days, triage 7 days, remediation best-effort by severity, no promised fix date (soft SLA decided by Guilhem 2026-12-16); hosted invite-only + self-hosted scope stated |
| Dependency and secret scanning in CI verified | Done | `.github/workflows/ci.yml` at `49c9f5c`: `secret-scan` (gitleaks, full history), `dependency-audit` (pip-audit on hashed lock + yarn audit high), `trivy-scan` (fs, HIGH/CRITICAL blocking), `image-scan` (built pad + LaTeX images, blocking thresholds §7.10). None carries `continue-on-error` |

Operator remainders — **not** done, not claimed done, tracked in
SECURITY_HARDENING.md / BACKUPS.md: landing redeploy for complete headers
(#105), Postgres glibc collation maintenance window (#106), LaTeX sidecar
activation in prod + control compile (#109), backup retention/prune timers
and off-node copy (#110, the top residual risk §9.1), public exposure
decision for `git.codicam.fr` (#111), MFA activation on the production
realm (§3, delivered in repo, operator-gated). Nothing in this list blocks an external review; all of it should be
handed to the reviewer as known state.

## 11. Disclosure and review process

Reporting, scope and response targets live in [SECURITY.md](../SECURITY.md).
This document must be updated when a new surface ships (new fetcher, new
token type, new public route, new parser) — the PR that adds the surface
updates the relevant section, or states why it does not. Re-verify the
ASVS table after any external review and record findings here with their
disposition (fixed / accepted with reason / wontfix).
