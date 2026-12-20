# External Security Audit Checklist

This document prepares Alcove for an external security review by summarizing the system threat model, mapping OWASP ASVS verification controls to source modules, and documenting automated CI security checks.

## 1. Threat Model

Alcove operates as a **multi-user, invitation-only** self-hosted workspace application, with an optional **read-only public demo** deployed on a separate stack.

### Assets
- **User content**: Pads, canvases, workspaces, uploaded/ingested files, LaTeX artifacts, and backups stored in PostgreSQL and local/sync directories.
- **Credentials & tokens**: Keycloak/OIDC access & refresh tokens, Redis-backed sessions (`src/backend/domain/session.py`), invitation tokens, and scoped MCP OAuth / API keys (`src/backend/services/mcp_api_key_service.py`).
- **Execution & AI resources**: Coder workspace sandboxes (`src/backend/coder.py`), LaTeX compilation sandbox, and LLM/AI endpoints gated by `src/backend/services/ai_admission.py`.

### Trust Boundaries & Mitigations
| Boundary | Threats | Current Controls |
|---|---|---|
| Public Demo / Browser -> FastAPI (`src/backend/main.py`) | CSRF, Host-header injection, CORS abuse, brute-force/DoS, demo write/escalation | Demo hardening (read-only isolation), security headers & rate limiting, `CORSMiddleware` (`ALLOWED_ORIGINS`), `DevHostGuard` (`src/backend/services/host_guard.py`) |
| Client -> Auth & Invitations (`src/backend/routers/auth_router.py`, `dependencies.py`) | Token forgery, unauthorized sign-up, session hijacking | Invitation-only onboarding, OIDC/Keycloak JWT verification, Redis session store (`domain/session.py`), `UserSession` dependency |
| User -> Pad / Workspace APIs (`routers/pad_router.py`, `workspace_router.py`, `ws_router.py`) | IDOR / broken object-level authorization | Centralized `authorize` / `authorize_read` checks (`src/backend/application/authorization.py`) |
| Ingest / Uploads / LaTeX (`routers/ingest_router.py`, `routers/latex_router.py`) | SSRF, malicious uploads, LaTeX command/file injection | SSRF guards on URL ingest, upload validation/limits, isolated LaTeX sandboxing |
| MCP Client -> MCP Server (`routers/mcp_router.py`, `mcp_keys_router.py`) | Over-privileged or leaked OAuth/API tokens | MCP OAuth & dedicated scoped API key lifecycle (`services/mcp_api_key_service.py`), isolated from OIDC login |
| Logs, Backups & Observability (`logging_filters.py`, `error_logging.py`) | Secret leakage in access logs or unguarded backup data | `RedactAccessLogQuery` filter on `uvicorn.access` (`src/backend/main.py`), scoped backup handling |
| Host / Network (`docker-compose*.yml`, `SECURITY.md`) | Exposed DB/Redis ports, unauthenticated `ttyd` | Loopback-only DB/Redis bindings, `TTYD_URL` disabled by default |

## 2. OWASP ASVS Checklist Mapped to Code

| ASVS Area | Control | Mapped Code / Config |
|---|---|---|
| **V2 Authentication** | OIDC / JWT validation and token lifecycle | `src/backend/dependencies.py`, `src/backend/domain/session.py`, `src/backend/routers/auth_router.py` |
| **V2 / V13 API Keys** | Dedicated scoped MCP API keys separate from user sessions | `src/backend/services/mcp_api_key_service.py`, `src/backend/routers/mcp_keys_router.py` |
| **V3 Session Management** | Server-side session storage in Redis, explicit dev-mode gating | `src/backend/cache/`, `src/backend/dependencies.py` (`PAD_DEV_MODE`) |
| **V4 Access Control** | Object-level read/write/admin checks on pads and workspaces | `src/backend/application/authorization.py` (`authorize`, `authorize_read`, `PadAction`) |
| **V5 Input & Upload Validation** | Typed Pydantic/FastAPI request schemas, ingest/LaTeX endpoints | `src/backend/routers/ingest_router.py`, `src/backend/routers/latex_router.py`, `src/backend/routers/pad_router.py` |
| **V7 Error Handling & Logging** | Redact sensitive query parameters from HTTP access logs | `src/backend/logging_filters.py` (`RedactAccessLogQuery`), `src/backend/error_logging.py` |
| **V13 API & WebSockets** | Origin/host validation and authenticated WebSocket upgrades | `src/backend/main.py`, `src/backend/services/host_guard.py`, `src/backend/routers/ws_router.py` |
| **V14 Configuration & Supply Chain** | Dependency vulnerability scanning and secret detection in CI | `.github/workflows/ci.yml`, `.gitleaks.toml`, `.gitleaksignore` |

## 3. CI Dependency & Secret Scanning Verification

Verified in `.github/workflows/ci.yml`:
- **Python dependencies**: `pip-audit -r src/backend/requirements.txt` (runs in CI dependency audit job).
- **Frontend dependencies**: `yarn audit --groups dependencies --level high` (runs in `src/frontend`).
- **Secret scanning**: `gitleaks detect --source . --config .gitleaks.toml --redact --verbose` (runs in `secret-scan` job with `fetch-depth: 0` and pinned SHA-256 binary verification).

## 4. Disclosure Process & Response Targets

Vulnerability reporting channels and best-effort response targets (3 business days acknowledgement, 7 days triage, best-effort remediation with no contractual SLA) are defined in [SECURITY.md](../SECURITY.md).
