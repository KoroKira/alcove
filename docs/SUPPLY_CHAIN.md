# Supply chain: SBOM, image inventory and release signatures

State dated **2026-12-17**. This page says what is actually produced and
verifiable today, and what is not. It is part of the "security, sellable"
lot (roadmap P0 #5): Alcove is self-managed open source, or installed /
operated by Guilhem **on the client's infrastructure** (installation,
infogérance). There is no public SaaS on the maintainer's infrastructure,
so every artefact below must be checkable by the client, on their side,
without trusting a hosted service.

## SBOMs (CycloneDX 1.5, generated from the lockfiles)

`scripts/generate_sbom.py` (Python standard library only, no download, no
third-party tool) turns the lockfiles already in the repository into three
deterministic CycloneDX 1.5 documents:

| File | Source of truth | Contents |
|---|---|---|
| `alcove-backend.cdx.json` | `src/backend/requirements.lock` | Every pinned Python package (direct + transitive), its distribution SHA-256 hashes from the lock, dependency edges inverted from pip-compile's `via` records |
| `alcove-frontend.cdx.json` | `src/frontend/yarn.lock` + `package.json` | Every locked npm package with its SHA-512 integrity hash; direct copies distinguished from older transitive copies of the same name |
| `alcove-images.cdx.json` | `Dockerfile`, `deploy/latex/Dockerfile`, `docker-compose*.yml` | Every referenced container image, with digest and the files referencing it; locally built tags are flagged `alcove:pinned-by-digest=false` |

```sh
python3 scripts/generate_sbom.py --output-dir dist/sbom --commit "$(git rev-parse HEAD)"
python3 scripts/generate_sbom.py --check        # validate, write nothing
python3 scripts/test-generate-sbom.py           # fixture + determinism tests
```

Reproducibility: components and edges are sorted, no wall-clock timestamp
is embedded, and the serial number is a UUIDv5 of the canonical component
list. Same tree in, byte-identical files out; CI generates the SBOMs twice
and diffs them. Each document records the SHA-256 of its source lockfile,
so a client can check that an SBOM matches the tree it claims to describe.
At the time of writing the counts are 81 backend, 858 frontend and 13
image components; the script prints the live counts and file hashes on
every run.

### Honest limits

- **Licences are not in the lockfiles**, so the SBOMs claim none. The
  licence inventory lives in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
  and is not yet machine-joined to the SBOM.
- **The frontend SBOM is the full locked set** (production + build/dev).
  `yarn.lock` does not record which transitive packages are dev-only, and
  its v1 hoisting does not record which of several locked versions of a
  name a given parent resolved to; edges point at every locked version of
  the dependency name. Both facts are declared in the document's
  properties rather than guessed away. For vulnerability triage this is a
  superset, which is the safe direction.
- **The images SBOM inventories references, not layers.** It does not
  enumerate OS packages inside the images (Debian packages upgraded at
  build time, TeX Live in the LaTeX sidecar). The layer-level inventory is
  produced in CI by the pinned Trivy binary
  (`trivy image --format cyclonedx`) for the two images Alcove builds
  itself (pad and LaTeX sidecar), in the `image-scan` job; the job prints
  component counts and SHA-256 of both image SBOMs on every run. The
  third-party compose images (PostgreSQL, Redis, Keycloak, …) are
  digest-pinned and covered by the `third-party-image-scan` job.
- **Separate artefacts are out of scope**: the CLI (no runtime
  dependencies), the Tauri desktop shell and the Obsidian plugin are not
  in these three SBOMs. They get their own inventory when they are
  distributed as products, not before.

## What CI already enforces

- Dependency audits blocking: `pip-audit` on `requirements.lock`,
  `yarn audit --level high` on the frontend (job `dependency-audit`).
- Trivy filesystem scan (vuln/misconfig/secret, HIGH/CRITICAL blocking),
  image scans of the built pad + LaTeX images (any CRITICAL, any fixable
  HIGH/CRITICAL outside expiring ignores, any baked-in secret blocking),
  third-party image scan with a dated baseline, gitleaks secret scan,
  CodeQL. Details and thresholds are commented in
  `.github/workflows/ci.yml`; operator state is in
  [SECURITY_HARDENING.md](SECURITY_HARDENING.md).
- Base images and compose images are pinned by digest; the backend
  installs with `--require-hashes`; the frontend installs with
  `--frozen-lockfile --ignore-scripts`.

## Release signatures: not yet, and what stands in the meantime

**Alcove releases and container images are not cryptographically signed
today.** There is no signing key, no cosign/Sigstore setup, and the GHCR
image built by `.github/workflows/docker-build.yml` carries no signature
or build-provenance attestation. Claiming otherwise would be exactly the
kind of badge-before-proof this project refuses.

What a client can verify today, without any key:

1. The release tag points at a commit; the SBOMs generated from that
   commit record the lockfile hashes, and regenerating them from the
   tagged tree must reproduce the published files byte for byte
   (SHA-256 printed by the generator, to be listed in the release notes).
2. Images are consumed by digest (`name:tag@sha256:…`), never by floating
   tag, in every compose file; a digest either matches the bytes or the
   pull fails.
3. CI results for the tagged commit (audits, Trivy, gitleaks, CodeQL)
   are the dated evidence for that tree.

Planned, in order, once Guilhem arbitrates the key question (this is a
decision, not a coding task): signing identity (Sigstore keyless from the
GitHub release workflow vs a long-lived key held by Guilhem for Gitea-side
releases), transparency-log implications for self-hosted clients,
verification instructions in SETUP.md, then signed SBOM + image digests
attached to each release. Until that decision is taken and proven on a
real release, the release checklist ([RELEASE.md](RELEASE.md)) requires
the unsigned status to be stated in the release notes.

## security.txt

`/.well-known/security.txt` (RFC 9116) is served by the app itself
(`src/frontend/public/.well-known/security.txt`, copied into the built
frontend) and by the landing site (`docs/landing/.well-known/security.txt`,
synced by `scripts/sync-landing.sh`, routed explicitly in
`deploy/landing/default.conf`). It points at GitHub private vulnerability
reporting and at [SECURITY.md](../SECURITY.md), and expires
**2027-06-17**; renewing it is a release-checklist item. Self-hosting
operators should replace the `Canonical:` lines with their own hostname
(and the `Contact:` line if they run their own disclosure channel): the
file as shipped describes the maintainer's instance, not theirs.
