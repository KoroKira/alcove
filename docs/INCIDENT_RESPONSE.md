# Vulnerability and incident procedure

State dated **2026-12-17**. This is the operating procedure behind the
public commitments in [SECURITY.md](../SECURITY.md). It is written for a
single maintainer and for the three deployment shapes Alcove is sold or
given in: **self-managed** (the client installs and operates alone),
**installation** (Guilhem installs on the client's infrastructure), and
**infogérance** (Guilhem operates an instance that stays on the client's
infrastructure, with revocable, logged access). There is no public SaaS
on the maintainer's infrastructure; his own instance is personal, demo
and invitations, and is covered by the same procedure as a self-managed
install.

Nothing here is a contractual SLA. The public targets are best effort:
**acknowledgement within 3 business days, triage within 7 days,
remediation best-effort by severity, no promised fix date.** A client
contract (installation or infogérance) may tighten these targets for
that client; it cannot loosen the disclosure ethics below.

## Roles

- **Reporter**: anyone who found a vulnerability. Channel: GitHub private
  vulnerability reporting (see `/.well-known/security.txt`). Never a
  public issue for an unpatched vulnerability.
- **Maintainer (Guilhem)**: triage, fix, release, disclosure. Single
  point of failure by design of the current phase; the mitigation is
  that the code is MIT, the instance and data live at the client, and
  the runbook/export let the client continue without him.
- **Client operator**: for self-managed installs, the client is the
  operator and owns patching, backups and notification duties for their
  own users. For installation/infogérance, responsibilities split as
  written in the contract and the DPA; by default the client remains
  responsible for their data and their users, Guilhem for the technical
  acts he performs on their infrastructure.

## Vulnerability intake

1. **Acknowledge** within 3 business days (Europe/Paris business days).
   Confirm receipt, name a single contact thread, ask only for what is
   missing to reproduce.
2. **Triage** within 7 days: reproduce or refute, identify affected
   versions and deployment shapes, rate severity (impact × exposure:
   unauthenticated RCE / auth bypass / cross-workspace data access are
   critical by default; see [THREAT_MODEL.md](THREAT_MODEL.md) for the
   trust boundaries used to judge this).
3. **Fix** best-effort by severity. The fix lands with a regression test
   where the bug class is testable, through the normal CI gates
   (audits, Trivy, gitleaks, CodeQL — see
   [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md)).
4. **Release**: patched version tagged, SBOMs regenerated from the tag,
   release notes state the security content plainly, including the
   unsigned-artefact status until signing exists.
5. **Disclose** after the fix is available: credit the reporter if they
   want it, describe affected versions and the upgrade path. No silent
   security fixes disguised as routine changes; no public detail before
   a fix or a mitigation exists, except when the vulnerability is
   already public or actively exploited — then mitigation guidance goes
   out first, immediately.
6. **Notify** installation/infogérance clients directly when a fix
   concerns their deployment shape, with the upgrade or mitigation
   steps for their instance. Self-managed users are reached through
   the [security journal](SECURITY_JOURNAL.md), GitHub Security
   Advisories and release notes (channels defined in
   [VERSIONS_SUPPORT.md](VERSIONS_SUPPORT.md); no in-app push, no
   mailing list today, no 24/7 on-call).

Dependency vulnerabilities follow the same path, with the SBOMs as the
inventory: a CVE is matched against the backend/frontend/image
components of the affected release, and the answer "not affected, here
is the component list" must be producible from the published SBOM.

## Incident on a running instance

An incident is a suspected compromise, data exposure, or loss of
integrity/availability on a real instance (maintainer's, demo, or a
client's under installation/infogérance).

1. **Contain first, understand second.** Revoke the suspected access
   (MCP keys, sessions, invitation links, operator access), isolate the
   affected service, and stop the bleeding before forensics. The demo
   stack can be shut down without user impact and is the first thing
   sacrificed.
2. **Preserve evidence.** Snapshot logs, audit records and configuration
   before rotating or rebuilding anything. Note times (Europe/Paris and
   UTC), who did what, and what was observed vs inferred.
3. **Eradicate and recover** from known-good state: redeploy from a
   tagged release, rotate every secret that could have been exposed
   (`.env`, Keycloak admin, database/Redis passwords, MCP keys, deploy
   keys), restore data from the verified backup chain if integrity is
   in doubt ([BACKUPS.md](BACKUPS.md)). Zero data loss is the default
   constraint; any exception is stated explicitly in the report.
4. **Communicate.** For a client instance: inform the client contact as
   soon as containment is underway, with what is known, what is not yet
   known, and the next update time; regulatory notification duties
   (e.g. GDPR personal-data breach) belong to the data controller as
   defined by the contract/DPA, and Guilhem supplies the technical
   facts and timeline to support it. For the maintainer's own instance:
   a dated note in the repository once users could be affected.
   Regulatory clocks that may apply to a future commercial qualification
   (for example CRA manufacturer reporting) are **not** claimed as met
   today; the qualification question is open with legal counsel and the
   procedure will be tightened to the applicable clock once it is
   answered.
5. **Post-mortem** within the following days: timeline, root cause,
   what the monitoring did and did not catch, corrective actions as
   tracked issues. Blameless, factual, and shared with affected clients.

## Support policy

- **Supported**: stable-channel releases inside their dated window
  (at least 12 months, at least 90 days after the successor;
  per-version dates in [`support.json`](../support.json), rules in
  [VERSIONS_SUPPORT.md](VERSIONS_SUPPORT.md)). Security fixes are made
  on `main` and released as a new stable version; there is no backport
  promise to older versions. Running a version past its
  `support_until` is running unsupported.
- **Self-managed**: community support, best effort, no SLA beyond the
  vulnerability targets above. The operator owns updates, backups and
  hardening ([SETUP.md](../SETUP.md),
  [SECURITY_HARDENING.md](SECURITY_HARDENING.md)).
- **Installation**: corrections of the installation itself for the
  period written in the contract; after that, updates are the client's
  act or an infogérance contract.
- **Infogérance**: update windows, backup verification, monitoring and
  response targets as written in the contract, business hours
  Europe/Paris, no night/weekend on-call. The client owns the
  infrastructure, accounts, backups and keys; Guilhem's access is
  revocable and is withdrawn at contract end.
- **End of support** for a version is announced at least 90 days
  ahead in [SECURITY_JOURNAL.md](SECURITY_JOURNAL.md) and release
  notes — never implicit. If Alcove itself were ever abandoned, the
  MIT code, the
  export formats and the client-side instance are the continuity plan,
  and that would be announced in the repository, not discovered.
