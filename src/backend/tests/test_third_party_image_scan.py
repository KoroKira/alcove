"""Third-party compose image scan (issue #112).

The gate logic lives in scripts/scan_third_party_images.py: extraction
from the compose files (never a hard-coded list), report per image, and
a deliberately narrow blocking threshold (fixable CRITICAL / secret
outside a dated, per-image baseline; HIGH advisory because upstream
rebuild cadence and data-sensitive pins are not ours to force). These
tests pin that behaviour without running trivy.
"""

import datetime
import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "scan_third_party_images.py"
BASELINE = REPO_ROOT / "scripts" / "third-party-image-scan-baseline.json"

_spec = importlib.util.spec_from_file_location("scan_third_party_images", SCRIPT)
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)

TODAY = datetime.date(2026, 12, 16)
IMG = "redis:8.12.2-alpine@sha256:" + "a" * 64


def _report(vulns=(), secrets=()):
    return {
        "Results": [
            {
                "Target": "test",
                "Vulnerabilities": list(vulns),
                "Secrets": list(secrets),
            }
        ]
    }


def _vuln(cve, severity, fixed="1.0.1"):
    return {
        "VulnerabilityID": cve,
        "PkgName": "pkg",
        "Severity": severity,
        "FixedVersion": fixed,
    }


def test_extraction_from_real_compose_files():
    third_party, unpinned = scan.extract_image_refs(REPO_ROOT)
    assert unpinned == []
    # 7 unique digest-pinned third-party images on 2026-12-16; the count
    # may grow with a new service, it must never silently shrink to zero
    # or lose the data-sensitive pins.
    assert len(third_party) >= 7
    joined = "\n".join(third_party)
    for expected in (
        "pgvector/pgvector:",
        "postgres:16",
        "redis:8.12.2-alpine@sha256:",
        "quay.io/keycloak/keycloak:",
        "ollama/ollama:",
        "nginx:",
        "ghcr.io/coder/coder:",
    ):
        assert expected in joined, expected
    # Our own images are scanned built, not here.
    assert "alcove" not in joined.replace("ghcr.io/coder/coder", "")


def test_extraction_flags_unpinned_third_party(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  a:\n    image: redis:latest\n"
        "  b:\n    image: alcove:local\n"
        "  c:\n    image: ${ALCOVE_IMAGE:-ghcr.io/korokira/alcove:main}\n"
        f"  d:\n    image: {IMG}\n"
    )
    third_party, unpinned = scan.extract_image_refs(tmp_path)
    assert third_party == [IMG]
    assert unpinned == ["redis:latest"]


def test_fixable_critical_blocks_outside_baseline():
    summaries = {IMG: scan.summarize(_report([_vuln("CVE-1", "CRITICAL")]))}
    blocking, _ = scan.evaluate_gate(summaries, [], TODAY)
    assert len(blocking) == 1 and "CVE-1" in blocking[0]


def test_baseline_entry_covers_until_expiry_then_blocks():
    summaries = {IMG: scan.summarize(_report([_vuln("CVE-1", "CRITICAL")]))}
    entry = {
        "image": IMG,
        "vulnerability_id": "CVE-1",
        "expires": "2027-01-15",
        "statement": "pin-bump lot",
    }
    blocking, notes = scan.evaluate_gate(summaries, [entry], TODAY)
    assert blocking == [] and any("baseline" in n for n in notes)
    # Past expiry the entry stops applying: red until bump or renewal.
    blocking, notes = scan.evaluate_gate(
        summaries, [entry], datetime.date(2027, 1, 16)
    )
    assert len(blocking) == 1
    assert any("EXPIRED" in n for n in notes)
    # A different digest (pin bumped) is not covered by the old entry.
    other = "redis:8.12.2-alpine@sha256:" + "b" * 64
    summaries = {other: scan.summarize(_report([_vuln("CVE-1", "CRITICAL")]))}
    blocking, _ = scan.evaluate_gate(summaries, [entry], TODAY)
    assert len(blocking) == 1


def test_high_and_unfixed_critical_are_advisory():
    report = _report(
        [
            _vuln("CVE-2", "HIGH"),
            _vuln("CVE-3", "HIGH", fixed=""),
            _vuln("CVE-4", "CRITICAL", fixed=""),
        ]
    )
    summary = scan.summarize(report)
    assert summary["counts"]["HIGH"] == 2
    assert summary["fixable"]["HIGH"] == 1
    blocking, _ = scan.evaluate_gate({IMG: summary}, [], TODAY)
    assert blocking == []


def test_secret_blocks_unless_baselined():
    report = _report(secrets=[{"RuleID": "private-key"}])
    # Target comes from the result block.
    summaries = {IMG: scan.summarize(report)}
    blocking, _ = scan.evaluate_gate(summaries, [], TODAY)
    assert len(blocking) == 1 and "private-key" in blocking[0]
    entry = {
        "image": IMG,
        "secret_rule": "private-key",
        "target": "test",
        "expires": "2027-01-15",
        "statement": "upstream default",
    }
    blocking, _ = scan.evaluate_gate(summaries, [entry], TODAY)
    assert blocking == []


def test_real_baseline_is_dated_and_matches_extracted_images():
    entries = scan.load_baseline(BASELINE)
    third_party, _ = scan.extract_image_refs(REPO_ROOT)
    assert entries, "baseline must not be silently emptied while findings exist"
    for entry in entries:
        assert entry["image"] in third_party, entry
        assert entry["statement"]
        # Expiry is a forcing function, not a parking lot: <= ~6 weeks out
        # from the 2026-12-16 measurement, renewed consciously if needed.
        assert datetime.date.fromisoformat(entry["expires"]) <= datetime.date(
            2027, 1, 31
        ), entry
