#!/usr/bin/env python3
"""Diagnostic bundle + supervision check, run on the client's own host.

Issue #270. Alcove is self-managed or installed/managed on the client's
infrastructure (never a public SaaS, never accounts on the editor's
infrastructure), so this tool runs where the instance runs and sends
nothing anywhere by itself.

One gesture, shareable bundle (versions, service states, migration
revision when reachable, sizes, backup age, certificate expiry, disk,
redacted recent logs):

    python3 scripts/diagnostic-bundle.py --env-file .env --backup-dir backups

Supervision check for cron/systemd/Uptime Kuma (exit 0 ok, 1 warning,
2 critical; optional webhook POST of the alert list only):

    python3 scripts/diagnostic-bundle.py --check --env-file .env \
        --backup-dir backups --domain alcove.example.org

The bundle is fail-closed: every secret value found in the env file is
kept in memory only and the tool refuses to write anything if one of
them survives redaction. See docs/SUPERVISION.md.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

# Reuse the backend redaction rules verbatim: one source of truth.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "backend"))
from services import diagnostic  # noqa: E402


def parse_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip("\"'")
    return env


def run(cmd: list[str], timeout: int = 20) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.stdout.strip()
    except Exception:
        return ""


def compose_services(project_dir: Path, env_file: Path) -> dict[str, dict]:
    """Container states via docker compose when available (names only)."""
    out = run([
        "docker", "compose", "--env-file", str(env_file),
        "-f", str(project_dir / "docker-compose.codicam.yml"),
        "ps", "--format", "json",
    ])
    services: dict[str, dict] = {}
    for line in out.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        name = item.get("Service") or item.get("Name") or "unknown"
        services[name] = {
            "state": item.get("State", ""),
            "health": item.get("Health", ""),
            "image": item.get("Image", ""),
        }
    return services


def compose_logs(project_dir: Path, env_file: Path, tail: int) -> list[str]:
    out = run([
        "docker", "compose", "--env-file", str(env_file),
        "-f", str(project_dir / "docker-compose.codicam.yml"),
        "logs", "--no-color", f"--tail={tail}",
    ], timeout=60)
    return out.splitlines()[-tail:] if out else []


def migration_revision(project_dir: Path, env_file: Path) -> str | None:
    out = run([
        "docker", "compose", "--env-file", str(env_file),
        "-f", str(project_dir / "docker-compose.codicam.yml"),
        "exec", "-T", "postgres", "psql", "-U", "pad", "-d", "pad", "-tAc",
        "SELECT version_num FROM pad_ws.alembic_version LIMIT 1",
    ])
    return out.splitlines()[0].strip() if out else None


def dir_size(path: Path) -> int | None:
    if not path.is_dir():
        return None
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def collect(args: argparse.Namespace) -> tuple[dict, dict]:
    project_dir = Path(args.project_dir).resolve()
    env_file = Path(args.env_file)
    if not env_file.is_absolute():
        env_file = project_dir / env_file
    file_env = parse_env_file(env_file)
    env = {**file_env, **{k: v for k, v in os.environ.items() if k.startswith("ALCOVE_")}}

    domain = args.domain
    if not domain and file_env.get("FRONTEND_URL"):
        domain = urlparse(file_env["FRONTEND_URL"]).hostname or ""
    cert_days = diagnostic.certificate_expiry_days_from_host(domain) if domain and not args.no_cert else None

    backup_dir = args.backup_dir or file_env.get("BACKUP_DIR") or str(project_dir / "backups")
    data_dir = file_env.get("DATA_DIR") or str(project_dir / "data")

    services_detail = {} if args.no_docker else compose_services(project_dir, env_file)
    services_up = {
        name: (detail.get("state") == "running" and detail.get("health") in ("", "healthy"))
        for name, detail in services_detail.items()
    }
    logs: list[str] = []
    for log_path in args.log_file or []:
        path = Path(log_path)
        if path.is_file():
            logs.extend(path.read_text(encoding="utf-8", errors="replace").splitlines()[-args.tail:])
    if not logs and not args.no_docker:
        logs = compose_logs(project_dir, env_file, args.tail)

    git_rev = run(["git", "-C", str(project_dir), "rev-parse", "HEAD"]) or None
    if git_rev and not env.get("ALCOVE_BUILD_ID"):
        env["ALCOVE_BUILD_ID"] = git_rev

    bundle = diagnostic.build_bundle(
        env=env,
        services=services_up,
        migration_revision=None if args.no_docker else migration_revision(project_dir, env_file),
        disk=diagnostic.disk_usage(data_dir) or diagnostic.disk_usage(str(project_dir)),
        backup=diagnostic.latest_backup(backup_dir),
        certificate_expiry_days=cert_days,
        log_lines=logs[-args.tail:],
        extra={
            "services_detail": services_detail,
            "data_dir_size_bytes": dir_size(Path(data_dir)),
            "backup_dir_size_bytes": dir_size(Path(backup_dir)),
            "domain": domain or None,
        },
    )
    return bundle, env


def write_bundle(bundle: dict, env: dict, output: Path) -> Path:
    payload = json.dumps(bundle, indent=2, ensure_ascii=False)
    # Fail closed before anything touches disk.
    diagnostic.assert_no_secrets(payload, diagnostic.collect_secret_values(env))
    readme = (
        "Alcove diagnostic bundle (alcove-diagnostic/1)\n"
        "Contains: versions, service states, migration revision, aggregate\n"
        "sizes, backup age, certificate expiry, disk usage, allowlisted\n"
        "non-secret config, redacted recent logs.\n"
        "Excludes: secrets, pad content, user names/emails, tokens, cookies.\n"
        "Read diagnostic.json before sharing it; share it only with whoever\n"
        "supports your instance.\n"
    )
    diagnostic.assert_no_secrets(readme, diagnostic.collect_secret_values(env))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w:gz") as tar:
        for name, text in (("diagnostic.json", payload), ("README.txt", readme)):
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = int(time.time())
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(data))
    os.chmod(output, 0o600)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="supervision check only (exit 0/1/2)")
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--backup-dir", default="")
    parser.add_argument("--domain", default="", help="TLS domain to probe (default: FRONTEND_URL host)")
    parser.add_argument("--no-cert", action="store_true")
    parser.add_argument("--no-docker", action="store_true", help="skip docker compose collection")
    parser.add_argument("--log-file", action="append", help="log file to include (redacted), repeatable")
    parser.add_argument("--tail", type=int, default=200)
    parser.add_argument("--output", default="", help="bundle path (default alcove-diagnostic-<date>.tar.gz)")
    parser.add_argument("--webhook-env", default="ALCOVE_ALERT_WEBHOOK_URL",
                        help="env var holding an alert webhook URL (--check only; URL never printed)")
    args = parser.parse_args()

    bundle, env = collect(args)
    alerts = bundle["alerts"]

    if args.check:
        for alert in alerts:
            print(f"{alert['severity'].upper()} {alert['code']}: {alert['message']}")
        if not alerts:
            print("OK: no supervision alert (backup, disk, certificate, version, services)")
        webhook = os.environ.get(args.webhook_env, "")
        if webhook and alerts:
            body = json.dumps({"source": "alcove-supervision", "alerts": alerts}).encode()
            request = urllib.request.Request(
                webhook, data=body, headers={"Content-Type": "application/json"}
            )
            try:
                urllib.request.urlopen(request, timeout=10)  # noqa: S310 - operator-configured
            except Exception:
                print("warning: alert webhook delivery failed", file=sys.stderr)
        if any(a["severity"] == "critical" for a in alerts):
            return 2
        return 1 if alerts else 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    output = Path(args.output or f"alcove-diagnostic-{stamp}.tar.gz")
    try:
        written = write_bundle(bundle, env, output)
    except diagnostic.SecretLeakError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    print(f"Diagnostic bundle written: {written} (0600, redacted, secret-leak guard passed)")
    for alert in alerts:
        print(f"  {alert['severity'].upper()} {alert['code']}: {alert['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
