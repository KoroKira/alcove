#!/usr/bin/env python3
"""Scan the third-party images pinned in the compose files (issue #112).

The built pad/LaTeX images are scanned by the `image-scan` CI job with a
hard gate (any CRITICAL, any fixable HIGH/CRITICAL, any secret): we build
those, so a fix is always in our hands (apt-get upgrade layer, dependency
bump). Third-party compose images (postgres, redis, keycloak, ...) are
different: we cannot rebuild them, only bump the digest pin when upstream
publishes a rebuilt image, and some pins are data-sensitive (redis
8.12.2 wrote the current dump format, forward-only; postgres/pgvector
carry the production data). A "fixable" finding here means the distro
package fix exists, not that a rebuilt upstream image exists yet.

Measured 2026-12-16 (trivy 0.77.0, DB of the day) on the 7 digest-pinned
third-party images referenced by the compose files, after the same-day
pin-bump lot (nginx 1.31.11-alpine, postgres 16.16-bookworm rebuilt
digest, keycloak 26.8.3, coder v2.40.2): 116 fixable HIGH rows total
(204 before), fixable CRITICAL only on pgvector/postgres (gosu Go
stdlib, no patched upstream rebuild yet; pgvector 1.0.0 scans the same),
unfixed CRITICAL/HIGH on the Debian-based postgres/pgvector. Blocking CI
on fixable HIGH would be permanently red and would pressure unsafe pin
bumps, so the gate is deliberately narrower and documented:

  - report (always printed, never silent): per image, CRITICAL/HIGH split
    fixable vs no-fix-yet, MEDIUM/LOW/UNKNOWN counts, secret count, and
    the unique fixable CRITICAL/HIGH CVE ids;
  - blocking: a fixable CRITICAL that is not listed in the dated baseline
    (scripts/third-party-image-scan-baseline.json, one entry per
    image-digest + CVE, with expiry and statement; past expiry the entry
    stops applying and the job goes red until the pin is bumped or the
    entry is consciously renewed);
  - blocking: a secret finding not listed the same way (the one current
    entry is the Debian snakeoil key shipped inside the postgres image);
  - advisory only: HIGH (fixable or not) and unfixed CRITICAL. Promotion
    criterion: once a pin-bump lot brings fixable HIGH to zero, flip HIGH
    to blocking in the same PR that proves it;
  - blocking: a third-party compose image that is not digest-pinned
    (extraction refuses to guess), so a new service cannot slip in
    unscanned.

The image list is extracted from the compose files, never hard-coded:
adding a digest-pinned third-party service to any docker-compose*.yml
adds it to this scan automatically. Our own images (alcove*, the GHCR
alcove image) are excluded here because `image-scan` builds and scans
them; Dockerfile base images are covered the same way.

Usage: scan_third_party_images.py [--trivy ./trivy] [--list-only]
Exit code: 0 = gate green, 1 = blocking finding / unpinned image /
scan error, 2 = usage or baseline error.
"""

import argparse
import datetime
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = Path(__file__).resolve().parent / "third-party-image-scan-baseline.json"

IMAGE_RE = re.compile(r"""^\s*image:\s*["']?([^\s"']+)""", re.MULTILINE)
VAR_DEFAULT_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*:-(.+)\}$")
# Images we build ourselves; scanned by the image-scan job, not here.
OWN_PREFIXES = ("alcove", "alcove-latex", "ghcr.io/korokira/alcove")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")


def _is_own(ref: str) -> bool:
    return any(
        ref == prefix or ref.startswith(prefix + ":") or ref.startswith(prefix + "@")
        for prefix in OWN_PREFIXES
    )


def extract_image_refs(root: Path):
    """Return (third_party_digest_pinned, unpinned_third_party) from compose files."""
    third_party = set()
    unpinned = set()
    for compose in sorted(root.rglob("docker-compose*.y*ml")):
        if ".git" in compose.parts or "node_modules" in compose.parts:
            continue
        for ref in IMAGE_RE.findall(compose.read_text(encoding="utf-8")):
            match = VAR_DEFAULT_RE.match(ref)
            if match:
                ref = match.group(1)
            if _is_own(ref):
                continue
            if "@sha256:" in ref:
                third_party.add(ref)
            else:
                unpinned.add(ref)
    return sorted(third_party), sorted(unpinned)


def load_baseline(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"{path}: 'entries' must be a list")
    for entry in entries:
        for field in ("image", "expires", "statement"):
            if not entry.get(field):
                raise ValueError(f"{path}: baseline entry missing {field!r}: {entry}")
        if bool(entry.get("vulnerability_id")) == bool(entry.get("secret_rule")):
            raise ValueError(
                f"{path}: entry needs exactly one of vulnerability_id / secret_rule: {entry}"
            )
        datetime.date.fromisoformat(entry["expires"])  # raises on bad date
    return entries


def summarize(report: dict):
    """Per-image counts from one trivy JSON report."""
    counts = Counter()
    fixable = Counter()
    crit_high_ids = {"CRITICAL": set(), "HIGH": set()}
    blocking_candidates = []  # (cve_id, pkg) fixable CRITICAL rows
    secrets = []  # (rule_id, target)
    for result in report.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            severity = vuln.get("Severity", "UNKNOWN")
            counts[severity] += 1
            if vuln.get("FixedVersion"):
                fixable[severity] += 1
                if severity in crit_high_ids:
                    crit_high_ids[severity].add(vuln["VulnerabilityID"])
                if severity == "CRITICAL":
                    blocking_candidates.append(
                        (vuln["VulnerabilityID"], vuln.get("PkgName", "?"))
                    )
        for secret in result.get("Secrets") or []:
            secrets.append((secret.get("RuleID", "?"), result.get("Target", "?")))
    return {
        "counts": counts,
        "fixable": fixable,
        "fixable_ids": crit_high_ids,
        "fixable_critical_rows": blocking_candidates,
        "secrets": secrets,
    }


def evaluate_gate(image_summaries, baseline_entries, today: datetime.date):
    """Return (blocking_messages, notes). image_summaries: {ref: summarize()}."""
    blocking = []
    notes = []
    live_vuln = set()
    live_secret = set()
    for entry in baseline_entries:
        if datetime.date.fromisoformat(entry["expires"]) < today:
            notes.append(
                f"baseline entry EXPIRED {entry['expires']}: {entry['image']} "
                f"{entry.get('vulnerability_id') or entry.get('secret_rule')} "
                f"({entry['statement']})"
            )
            continue
        if entry.get("vulnerability_id"):
            live_vuln.add((entry["image"], entry["vulnerability_id"]))
        else:
            live_secret.add((entry["image"], entry["secret_rule"], entry.get("target", "")))
    matched = set()
    for ref, summary in image_summaries.items():
        for cve_id, pkg in sorted(set(summary["fixable_critical_rows"])):
            if (ref, cve_id) in live_vuln:
                matched.add((ref, cve_id))
                notes.append(f"baseline (expiring): {ref} {cve_id} in {pkg}")
            else:
                blocking.append(f"fixable CRITICAL not in baseline: {ref} {cve_id} in {pkg}")
        for rule_id, target in sorted(set(summary["secrets"])):
            if (ref, rule_id, target) in live_secret:
                matched.add((ref, rule_id, target))
                notes.append(f"baseline (expiring): {ref} secret {rule_id} at {target}")
            else:
                blocking.append(f"secret not in baseline: {ref} {rule_id} at {target}")
    for entry in baseline_entries:
        key = (
            (entry["image"], entry["vulnerability_id"])
            if entry.get("vulnerability_id")
            else (entry["image"], entry["secret_rule"], entry.get("target", ""))
        )
        if key in live_vuln | live_secret and key not in matched:
            notes.append(f"baseline entry no longer matches any finding (stale): {key}")
    return blocking, notes


def scan_image(trivy: str, ref: str) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".json", delete=True) as tmp:
        proc = subprocess.run(
            [
                trivy, "image", "--scanners", "vuln,secret",
                "--ignorefile", "", "--exit-code", "0", "--no-progress",
                "--list-all-pkgs=false", "--format", "json",
                "--output", tmp.name, ref,
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"trivy failed on {ref} (rc={proc.returncode}): {proc.stderr[-2000:]}"
            )
        return json.loads(Path(tmp.name).read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--trivy", default="./trivy")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--list-only", action="store_true",
                        help="print the extracted image list and exit")
    parser.add_argument("--today", type=datetime.date.fromisoformat,
                        default=datetime.date.today(),
                        help="override today's date (baseline expiry tests)")
    args = parser.parse_args(argv)

    third_party, unpinned = extract_image_refs(args.root)
    print(f"third-party digest-pinned images in compose files: {len(third_party)}")
    for ref in third_party:
        print(f"  {ref}")
    if unpinned:
        print("BLOCKING: third-party compose images without a digest pin:")
        for ref in unpinned:
            print(f"  {ref}")
        return 1
    if args.list_only:
        return 0
    if not third_party:
        print("BLOCKING: no third-party image extracted; extraction is broken")
        return 1

    try:
        baseline = load_baseline(args.baseline)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"baseline error: {exc}")
        return 2

    summaries = {}
    for ref in third_party:
        try:
            summaries[ref] = summarize(scan_image(args.trivy, ref))
        except (RuntimeError, json.JSONDecodeError) as exc:
            print(f"BLOCKING: {exc}")
            return 1
        s = summaries[ref]
        cells = []
        for severity in SEVERITIES:
            total = s["counts"].get(severity, 0)
            fixed = s["fixable"].get(severity, 0)
            cells.append(f"{severity} {total} (fixable {fixed}, unfixed {total - fixed})")
        print(f"\n{ref}")
        print("  " + "; ".join(cells) + f"; secrets {len(s['secrets'])}")
        for severity in ("CRITICAL", "HIGH"):
            ids = sorted(s["fixable_ids"][severity])
            if ids:
                print(f"  fixable {severity} CVEs ({len(ids)}): {', '.join(ids)}")

    blocking, notes = evaluate_gate(summaries, baseline, args.today)
    print("\nbaseline notes:")
    for note in notes:
        print(f"  {note}")
    if blocking:
        print("\nBLOCKING findings:")
        for message in blocking:
            print(f"  {message}")
        return 1
    print(
        "\ngate green: no fixable CRITICAL and no secret outside the dated "
        "baseline (HIGH and unfixed CRITICAL above are advisory, see header)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
