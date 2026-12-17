# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security vulnerabilities.

Instead, use [GitHub's private vulnerability reporting](https://github.com/KoroKira/alcove/security/advisories/new) ("Report a vulnerability" on the Security tab). The same channel is published in `/.well-known/security.txt` (RFC 9116) on the maintainer's instance.

Response targets (best effort, single maintainer — not a contractual SLA):
acknowledgement within **3 business days**, triage within **7 days**, then
remediation best-effort according to severity. **No fix date is promised.**
Please give us a reasonable window to fix before public disclosure; we will
credit reporters who want it. The full intake, disclosure and incident
procedure is in [docs/INCIDENT_RESPONSE.md](docs/INCIDENT_RESPONSE.md).

The threat model, trust boundaries and OWASP ASVS mapping are in
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md); operator hardening state is in
[docs/SECURITY_HARDENING.md](docs/SECURITY_HARDENING.md). The incident
procedure (security incident, data breach, AI incident) and the dated
compliance state are in the [trust pack](docs/trust/README.md), as drafts
pending legal/DPO review; the SBOM, image-inventory and
release-signature state is in [docs/SUPPLY_CHAIN.md](docs/SUPPLY_CHAIN.md).

## Supported versions

| Version | Supported |
|---|---|
| Latest release and `main` | Yes — security fixes land here |
| Anything older | No — upgrade; there is no backport promise |

Alcove is a single-maintainer project. Fixes are released as a new version;
running an old version is running unsupported.

## Scope & deployment model

Alcove is **self-managed open source** (MIT): you install and operate it on
your own infrastructure. Guilhem also offers installation and infogérance
**on the client's infrastructure**, with revocable, logged access. There is
**no public SaaS**: nobody creates an account on the maintainer's
infrastructure as a commercial service. His own instance is personal, with
a public read-only demo on a separate stack and invitation-only accounts;
it is not a hosted product.

If you self-host and expose Alcove on a network or the internet, you must
at minimum:

- Change every default password in `.env` (`admin123`, `redis123`, …).
- Leave the embedded local terminal disabled (the default: `TTYD_URL` empty). Alcove no longer starts or installs `ttyd`. If you run one yourself, it is a real shell on the host machine: it must require authentication and must not be reachable from a web page you visit.
- Put the app behind HTTPS and authentication (Keycloak is included in the Docker setup).
- Replace the `Canonical:` lines (and the `Contact:` line, if you run your
  own disclosure channel) in the shipped `security.txt` with your own
  hostname and channel: as shipped, it describes the maintainer's
  instance, not yours.

Issues that only occur when these deployment rules are ignored are configuration problems, not vulnerabilities — but reports about unsafe defaults are always welcome.

## Supply chain, in one paragraph

Every release can ship CycloneDX SBOMs generated deterministically from
the lockfiles (`scripts/generate_sbom.py`, standard library only), CI
blocks on dependency audits, Trivy filesystem/image scans, gitleaks and
CodeQL, and images are pinned by digest. **Releases and images are not
cryptographically signed yet** — there is no signing key today, and
[docs/SUPPLY_CHAIN.md](docs/SUPPLY_CHAIN.md) states exactly what can be
verified instead and what decision is pending. Do not trust any source
claiming signed Alcove artefacts until that page says otherwise.

## Embedded local terminal

Earlier versions of `scripts/run.sh` started `ttyd` automatically. This is no longer done. If you used it, stop any `ttyd` process still running on port 7681 (`lsof -i :7681`; `brew services list | grep ttyd`) and do not expose that port. A secure re-introduction (authenticated, same-origin) is planned.
