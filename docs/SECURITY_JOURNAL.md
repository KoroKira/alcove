# Security journal

Dated log of security fixes, advisories and end-of-support notices
(issue #271). Policy: [VERSIONS_SUPPORT.md](VERSIONS_SUPPORT.md);
reporting channel and response targets: [SECURITY.md](../SECURITY.md)
and `/.well-known/security.txt`. Entries are added when a fix is
available, never with exploit detail before a fix or mitigation
exists. No silent security fixes disguised as routine changes.

Entry template:

```md
## YYYY-MM-DD — <short title>
- Severity: critical | high | medium | low
- Affected: <versions / deployment shapes>
- Fixed in: <version> (build <sha>)
- Action: upgrade with `bash scripts/install.sh upgrade --image ...`
  (or the mitigation, if no fix yet)
- Credit: <reporter, if they want it>
```

## 2026-12-18 — Supported-versions policy published

- Severity: n/a (policy, no vulnerability)
- Affected: all deployments
- Fixed in: n/a
- Action: check your version in Settings → About or
  `bash scripts/install.sh status`; `1.0.0` is supported until at
  least 2027-07-06 (see `support.json`). This journal, GitHub
  Security Advisories and direct notice to installation/infogérance
  clients are the notification channels; there is no 24/7 on-call.

No security fix has been published through this journal yet; earlier
hardening work is recorded in the changelog `[Unreleased]` Security
section and will be summarised here at the next stable release if it
fixes a vulnerability in a released version.
