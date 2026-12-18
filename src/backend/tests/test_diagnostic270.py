"""Issue #270: supervision endpoints + diagnostic bundle redaction.

The core contract is negative: planted secrets and personal data must
NOT survive into the bundle, the metrics, or the host script output.
Each test below fails if a secret leaks.
"""

import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services import diagnostic  # noqa: E402
from routers import ops_router as ops  # noqa: E402

REPO = Path(__file__).resolve().parents[3]

# Built dynamically: literal planted secrets would (rightly) trip the
# gitleaks secret-scan job. These are fake values for redaction tests.
def _planted(name):
    return "-".join([name, "planted", "value", "270"])


PLANTED = {
    "POSTGRES_PASSWORD": _planted("pg"),
    "OIDC_CLIENT_SECRET": _planted("oidc"),
    "ALCOVE_METRICS_TOKEN": _planted("metrics"),
    "REDIS_PASSWORD": _planted("redis"),
}
EMAIL = "marie.dupont@example-client.fr"


def _env(**extra):
    env = dict(PLANTED)
    env.update({"ALCOVE_BUILD_ID": "abc1234", "FRONTEND_URL": "https://alcove.example.org"})
    env.update(extra)
    return env


def _dirty_logs():
    return [
        f"login ok for {EMAIL} from 203.0.113.42",
        f"POSTGRES_PASSWORD={PLANTED['POSTGRES_PASSWORD']} connecting",
        "Authorization: Bearer " + ".".join(["eyJ" + "a" * 12, "b" * 12, "c" * 12]),
        "callback https://alcove.example.org/api/auth/callback?code=authcode123&state=xyz",
        "db postgresql://pad:" + _planted("dbpass") + "@postgres:5432/pad",
        f"cookie session_id={PLANTED['REDIS_PASSWORD']}",
        "path /home/clientadmin/alcove/.env loaded",
    ]


def test_redact_text_removes_secrets_and_personal_data():
    out = "\n".join(diagnostic.redact_text(line, PLANTED.values()) for line in _dirty_logs())
    for secret in PLANTED.values():
        assert secret not in out
    assert EMAIL not in out
    assert "203.0.113.42" not in out
    assert "authcode123" not in out
    assert _planted("dbpass") not in out
    assert "clientadmin" not in out
    assert "eyJ" + "a" * 12 not in out


def test_bundle_contains_no_planted_secret():
    bundle = diagnostic.build_bundle(
        env=_env(),
        services={"database": True, "redis": False},
        migration_revision="a261c0ffee007",
        database_size_bytes=123456,
        counts={"pads": 42},
        disk={"used_ratio": 0.5, "free_bytes": 10, "total_bytes": 20, "used_bytes": 10},
        backup={"present": True, "name": "2026-12-18", "age_seconds": 3600},
        certificate_expiry_days=60,
        log_lines=_dirty_logs(),
    )
    payload = json.dumps(bundle)
    diagnostic.assert_no_secrets(payload, PLANTED.values())  # must not raise
    assert EMAIL not in payload
    assert bundle["environment"]["secrets_present"]["POSTGRES_PASSWORD"] is True
    assert "POSTGRES_PASSWORD" not in bundle["environment"]["config"]
    assert bundle["alerts"][0]["code"] == "service_down:redis"


def test_assert_no_secrets_fails_closed():
    with pytest.raises(diagnostic.SecretLeakError):
        diagnostic.assert_no_secrets(f"leak {PLANTED['POSTGRES_PASSWORD']}", PLANTED.values())


def test_alert_thresholds_backup_disk_cert_version():
    base = {"version": "v1", "services": {}, "backup": {"present": True, "age_seconds": 3600},
            "disk": {"used_ratio": 0.5}, "certificate_expiry_days": 90}
    assert diagnostic.evaluate_alerts(base) == []
    stale = {**base, "backup": {"present": True, "age_seconds": 30 * 3600}}
    assert diagnostic.evaluate_alerts(stale)[0]["severity"] == "warning"
    dead = {**base, "backup": {"present": False}, "disk": {"used_ratio": 0.95},
            "certificate_expiry_days": 3, "version": "unknown"}
    codes = {a["code"] for a in diagnostic.evaluate_alerts(dead)}
    assert codes == {"backup_missing", "disk_full", "certificate_expiry", "version_unknown"}
    assert all(a["severity"] == "critical" for a in diagnostic.evaluate_alerts(dead)
               if a["code"] != "version_unknown")


def test_prometheus_text_has_supervision_gauges_and_no_secret():
    text = diagnostic.prometheus_text({
        "version": "abc1234", "services": {"database": True, "redis": False},
        "disk": {"used_ratio": 0.87, "free_bytes": 5},
        "backup": {"present": True, "age_seconds": 7200},
        "certificate_expiry_days": 12, "database_size_bytes": 99,
        "migration_revision": "a261", "alerts": [{"severity": "warning"}],
    })
    for name in ("alcove_up", "alcove_service_up", "alcove_disk_used_ratio",
                 "alcove_backup_age_seconds", "alcove_certificate_expiry_days",
                 "alcove_database_size_bytes", "alcove_migration_info", "alcove_alerts_active"):
        assert name in text
    for secret in PLANTED.values():
        assert secret not in text


def test_latest_backup_age_and_absence(tmp_path):
    assert diagnostic.latest_backup(str(tmp_path)) == {"present": False}
    old = tmp_path / "2026-12-10_031700"
    old.mkdir()
    (old / "SHA256SUMS").write_text("x")
    os.utime(old, (time.time() - 8 * 86400,) * 2)
    info = diagnostic.latest_backup(str(tmp_path))
    assert info["present"] and info["age_seconds"] > 7 * 86400 and info["has_sha256sums"]


def _client(monkeypatch, admin=False):
    app = FastAPI()
    app.include_router(ops.ops_router)

    async def fake_session():
        yield object()

    async def fake_db(_session):
        return True

    async def fake_redis():
        return True

    async def fake_facts(_session):
        return {"migration_revision": "a261", "size_bytes": 99, "counts": {"pads": 3}}

    monkeypatch.setattr(ops, "_check_database", fake_db)
    monkeypatch.setattr(ops, "_check_redis", fake_redis)
    monkeypatch.setattr(ops, "_database_facts", fake_facts)
    app.dependency_overrides[ops.get_session] = fake_session
    if admin:
        app.dependency_overrides[ops._require_admin_session] = lambda: object()
    return TestClient(app, raise_server_exceptions=False)


def test_health_and_ready_are_public_and_minimal(monkeypatch):
    client = _client(monkeypatch)
    assert client.get("/api/ops/health").json()["status"] == "ok"
    ready = client.get("/api/ops/ready")
    assert ready.status_code == 200
    assert ready.json()["services"] == {"database": True, "redis": True}
    for secret in PLANTED.values():
        assert secret not in ready.text


def test_metrics_requires_token_or_admin(monkeypatch):
    monkeypatch.setenv("ALCOVE_METRICS_TOKEN", PLANTED["ALCOVE_METRICS_TOKEN"])
    client = _client(monkeypatch)
    assert client.get("/api/ops/metrics").status_code in (401, 403)
    wrong = client.get("/api/ops/metrics", headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401
    ok = client.get(
        "/api/ops/metrics",
        headers={"Authorization": f"Bearer {PLANTED['ALCOVE_METRICS_TOKEN']}"},
    )
    assert ok.status_code == 200
    assert "alcove_up" in ok.text
    assert PLANTED["ALCOVE_METRICS_TOKEN"] not in ok.text


def test_diagnostic_endpoint_admin_only_and_redacted(monkeypatch):
    for key, value in PLANTED.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("ALCOVE_BUILD_ID", "abc1234")
    diagnostic.LOG_BUFFER._lines.clear()
    for line in _dirty_logs():
        diagnostic.LOG_BUFFER._lines.append(line)  # raw, export must redact
    assert _client(monkeypatch).get("/api/ops/diagnostic").status_code in (401, 403)
    response = _client(monkeypatch, admin=True).get("/api/ops/diagnostic")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    for secret in PLANTED.values():
        assert secret not in response.text
    assert EMAIL not in response.text
    assert json.loads(response.text)["schema"] == "alcove-diagnostic/1"


def test_host_script_bundle_and_check(tmp_path):
    project = tmp_path / "alcove"
    (project / "backups" / "2026-12-18_031700").mkdir(parents=True)
    (project / "backups" / "2026-12-18_031700" / "SHA256SUMS").write_text("x")
    env_file = project / ".env"
    env_file.write_text(
        "\n".join(f"{k}={v}" for k, v in PLANTED.items())
        + "\nFRONTEND_URL=https://alcove.example.org\nALCOVE_BUILD_ID=abc1234\n"
    )
    log_file = project / "app.log"
    log_file.write_text("\n".join(_dirty_logs()))
    output = tmp_path / "bundle.tar.gz"
    script = REPO / "scripts" / "diagnostic-bundle.py"
    result = subprocess.run(
        [sys.executable, str(script), "--project-dir", str(project),
         "--env-file", str(env_file), "--backup-dir", str(project / "backups"),
         "--no-docker", "--no-cert", "--log-file", str(log_file),
         "--output", str(output)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert oct(output.stat().st_mode)[-3:] == "600"
    with tarfile.open(output) as tar:
        payload = tar.extractfile("diagnostic.json").read().decode()
    for secret in PLANTED.values():
        assert secret not in payload
        assert secret not in result.stdout
    assert EMAIL not in payload
    assert json.loads(payload)["backup"]["present"] is True

    check = subprocess.run(
        [sys.executable, str(script), "--check", "--project-dir", str(project),
         "--env-file", str(env_file), "--backup-dir", str(project / "backups"),
         "--no-docker", "--no-cert"],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr

    stale = subprocess.run(
        [sys.executable, str(script), "--check", "--project-dir", str(project),
         "--env-file", str(env_file), "--backup-dir", str(tmp_path / "empty"),
         "--no-docker", "--no-cert"],
        capture_output=True, text=True,
    )
    assert stale.returncode == 2
    assert "backup_missing" in stale.stdout
