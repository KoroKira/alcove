# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security vulnerabilities.

Instead, use [GitHub's private vulnerability reporting](https://github.com/KoroKira/alcove/security/advisories/new) ("Report a vulnerability" on the Security tab).

Response targets (best effort, single maintainer — not a contractual SLA):
acknowledgement within **3 business days**, triage within **7 days**, then
remediation best-effort according to severity. **No fix date is promised.**
Please give us a reasonable window to fix before public disclosure; we will
credit reporters who want it.

The threat model, trust boundaries and OWASP ASVS mapping are in
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md); operator hardening state is in
[docs/SECURITY_HARDENING.md](docs/SECURITY_HARDENING.md). The incident
procedure (security incident, data breach, AI incident) and the dated
compliance state are in the [trust pack](docs/trust/README.md), as drafts
pending legal/DPO review.

## Scope & deployment model

Alcove runs in two shapes: the **hosted, invite-only instance** operated by
the maintainer (registration closed, accounts by single-use invitation,
Keycloak auth, public read-only demo on a separate stack), and
**self-hosted** installs. The threat model covers both. If you self-host
and expose Alcove on a network or the internet, you must at minimum:

- Change every default password in `.env` (`admin123`, `redis123`, …).
- Leave the embedded local terminal disabled (the default: `TTYD_URL` empty). Alcove no longer starts or installs `ttyd`. If you run one yourself, it is a real shell on the host machine: it must require authentication and must not be reachable from a web page you visit.
- Put the app behind HTTPS and authentication (Keycloak is included in the Docker setup).

Issues that only occur when these deployment rules are ignored are configuration problems, not vulnerabilities — but reports about unsafe defaults are always welcome.

## Embedded local terminal

Earlier versions of `scripts/run.sh` started `ttyd` automatically. This is no longer done. If you used it, stop any `ttyd` process still running on port 7681 (`lsof -i :7681`; `brew services list | grep ttyd`) and do not expose that port. A secure re-introduction (authenticated, same-origin) is planned.
