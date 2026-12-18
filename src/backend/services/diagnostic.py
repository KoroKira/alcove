"""Supervision + diagnostic bundle primitives (issue #270).

Pure standard library on purpose: the same module is imported by the
backend (``/api/ops/*``) and by ``scripts/diagnostic-bundle.py`` running
on the client's own host, so the redaction rules can never drift between
the two paths. No FastAPI, no config, no database imports here.

Model (non-negotiable, see docs/SUPERVISION.md): Alcove is self-managed
or installed/managed on the client's infrastructure. There is no public
SaaS and no account on the editor's infrastructure, so supervision data
stays on the client's machine and the diagnostic bundle is produced by
the client admin, for whoever they choose to send it to.

Redaction contract: a bundle must contain no secret and no personal
content beyond aggregate counts. ``assert_no_secrets`` is the fail-closed
gate: callers collect every secret value they know about (environment
values of secret-looking keys) and refuse to emit the bundle if any of
them survives redaction. Tests prove this with planted secrets.
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import ssl
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import urlparse

REDACTED = "[redacted]"

logger = logging.getLogger(__name__)

# Keys whose values are secrets wherever they appear (env, logs, URLs).
SECRET_KEY_RE = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key|credential|"
    r"cookie|session[_-]?id|authorization|auth[_-]?key|dsn|database[_-]?url|"
    r"webhook[_-]?url|signing|encryption[_-]?key|access[_-]?key)",
    re.IGNORECASE,
)

# Environment keys safe to report verbatim (flags, model names, ports).
# Everything else is reported as present/absent only, never by value.
SAFE_ENV_KEYS = (
    "ALCOVE_BUILD_ID",
    "ALCOVE_VERSION",
    "PAD_DEV_MODE",
    "ALCOVE_DEMO_MODE",
    "RAG_PGVECTOR",
    "LATEX_ENABLED",
    "MCP_OAUTH_ENABLED",
    "MCP_OAUTH_WRITE_ENABLED",
    "OLLAMA_DEFAULT_MODEL",
    "EMBEDDING_MODEL",
    "OIDC_REALM",
    "POSTGRES_DB",
    "API_WORKERS",
)

# Secret-looking keys whose mere presence is operationally useful.
KNOWN_SECRET_KEYS = (
    "POSTGRES_PASSWORD",
    "KEYCLOAK_DB_PASSWORD",
    "REDIS_PASSWORD",
    "OIDC_CLIENT_SECRET",
    "KEYCLOAK_ADMIN_CLIENT_SECRET",
    "ALCOVE_METRICS_TOKEN",
    "CODER_API_KEY",
)

_PEM_RE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
    re.DOTALL,
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie)\s*[:=]\s*[^\s,;]+(?:\s+[^\s,;]+)?"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
_URL_USERINFO_RE = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/@\s:]+:[^/@\s]+@", re.IGNORECASE)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:password|passwd|secret|token|api[_-]?key|code|state|"
    r"access[_-]?token|refresh[_-]?token|session[_-]?id)=)[^&\s\"']+"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|"
    r"private[_-]?key|credential|cookie|session[_-]?id|signing|"
    r"encryption[_-]?key|access[_-]?key)[A-Za-z0-9_.-]*)"
    r"(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;\"']+)"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
# Long opaque tokens (API keys, session ids). A 40-char hex git SHA is
# operationally useful and not a secret, so pure hex is only redacted
# from 64 chars (sha256-shaped secrets / keys).
_LONG_TOKEN_RE = re.compile(r"\b(?=[A-Za-z0-9_\-+/=]{40,}\b)(?![0-9a-f]{40}\b)[A-Za-z0-9_\-+/=]{40,}\b")
_HOME_RE = re.compile(r"(/home/|/Users/)[^/\s\"']+")


def _redact_ipv4(match: re.Match) -> str:
    ip = match.group(0)
    if ip.startswith("127.") or ip == "0.0.0.0":
        return ip
    return "[ip]"


def redact_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Remove secrets and personal identifiers from free text (logs)."""
    if not text:
        return text
    out = _PEM_RE.sub(REDACTED, text)
    out = _AUTH_HEADER_RE.sub(lambda m: f"{m.group(1)}: {REDACTED}", out)
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", out)
    out = _JWT_RE.sub(REDACTED, out)
    out = _URL_USERINFO_RE.sub(r"\1" + REDACTED + "@", out)
    out = _QUERY_SECRET_RE.sub(r"\1" + REDACTED, out)
    out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _EMAIL_RE.sub("[email]", out)
    out = _IPV4_RE.sub(_redact_ipv4, out)
    out = _LONG_TOKEN_RE.sub(REDACTED, out)
    out = _HOME_RE.sub(r"\1<user>", out)
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, REDACTED)
    return out


def collect_secret_values(env: Mapping[str, str]) -> list[str]:
    """Every env value that must never appear in a bundle (in memory only)."""
    values = []
    for key, value in env.items():
        if value and len(value) >= 4 and SECRET_KEY_RE.search(key):
            values.append(value)
    return values


class SecretLeakError(RuntimeError):
    """Raised instead of emitting a bundle that still contains a secret."""


def assert_no_secrets(payload: str, secrets: Iterable[str]) -> None:
    for secret in secrets:
        if secret and len(secret) >= 4 and secret in payload:
            # Never include the secret itself in the error.
            raise SecretLeakError(
                "diagnostic bundle refused: a configured secret value "
                "survived redaction; nothing was emitted"
            )


def env_summary(env: Mapping[str, str]) -> dict[str, Any]:
    """Allowlisted config values + presence flags. No other values, ever."""
    config = {k: env[k] for k in SAFE_ENV_KEYS if env.get(k)}
    # Frontend origin: host only (the domain is in every URL the client
    # shares anyway; paths/query could carry tokens).
    frontend = env.get("FRONTEND_URL", "")
    if frontend:
        host = urlparse(frontend).hostname
        if host:
            config["FRONTEND_HOST"] = host
    present = {k: bool(env.get(k)) for k in KNOWN_SECRET_KEYS}
    return {"config": config, "secrets_present": present}


def disk_usage(path: str) -> Optional[dict[str, Any]]:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    ratio = usage.used / usage.total if usage.total else 0.0
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "used_ratio": round(ratio, 4),
    }


def latest_backup(backup_dir: Optional[str], now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """Age of the newest timestamped backup directory (basename only)."""
    if not backup_dir:
        return None
    root = Path(backup_dir)
    if not root.is_dir():
        return {"present": False}
    candidates = [p for p in root.iterdir() if p.is_dir() and re.match(r"20\d\d-", p.name)]
    if not candidates:
        return {"present": False}
    newest = max(candidates, key=lambda p: p.stat().st_mtime)
    age = (now or time.time()) - newest.stat().st_mtime
    return {
        "present": True,
        "name": newest.name,
        "age_seconds": int(age),
        "has_sha256sums": (newest / "SHA256SUMS").is_file(),
    }


def certificate_expiry_days_from_file(cert_file: Optional[str]) -> Optional[float]:
    if not cert_file or not os.path.isfile(cert_file):
        return None
    try:
        decoded = ssl._ssl._test_decode_cert(cert_file)  # stdlib, PEM only
        not_after = decoded.get("notAfter")
        if not not_after:
            return None
        expiry = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=timezone.utc
        )
    except Exception as exc:
        logger.warning("certificate file unreadable (%s)", exc.__class__.__name__)
        return None
    return round((expiry - datetime.now(timezone.utc)).total_seconds() / 86400, 2)


def certificate_expiry_days_from_host(host: str, port: int = 443, timeout: float = 5.0) -> Optional[float]:
    """TLS handshake against the client's own domain (host script only)."""
    try:
        context = ssl.create_default_context()
        with context.wrap_socket(__import__("socket").create_connection((host, port), timeout=timeout), server_hostname=host) as sock:
            cert = sock.getpeercert()
        not_after = cert.get("notAfter")
        if not not_after:
            return None
        expiry = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=timezone.utc
        )
    except Exception as exc:
        logger.warning("certificate probe failed (%s)", exc.__class__.__name__)
        return None
    return round((expiry - datetime.now(timezone.utc)).total_seconds() / 86400, 2)


# ---------------------------------------------------------------- alerts

DEFAULT_THRESHOLDS = {
    "backup_max_age_hours": 26.0,      # daily backup + margin
    "backup_critical_age_hours": 50.0,  # two missed runs
    "disk_warn_ratio": 0.85,
    "disk_critical_ratio": 0.92,
    "cert_warn_days": 21.0,
    "cert_critical_days": 7.0,
}


def evaluate_alerts(metrics: Mapping[str, Any], thresholds: Optional[Mapping[str, float]] = None) -> list[dict[str, str]]:
    """Pure threshold evaluation shared by metrics, bundle and --check."""
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    alerts: list[dict[str, str]] = []

    def add(severity: str, code: str, message: str) -> None:
        alerts.append({"severity": severity, "code": code, "message": message})

    for service, up in (metrics.get("services") or {}).items():
        if up is False:
            add("critical", f"service_down:{service}", f"service {service} is down")
    backup = metrics.get("backup")
    if backup is not None:
        if not backup.get("present"):
            add("critical", "backup_missing", "no timestamped backup found")
        else:
            age_h = backup.get("age_seconds", 0) / 3600
            if age_h > t["backup_critical_age_hours"]:
                add("critical", "backup_stale", f"latest backup is {age_h:.1f}h old")
            elif age_h > t["backup_max_age_hours"]:
                add("warning", "backup_stale", f"latest backup is {age_h:.1f}h old")
    disk = metrics.get("disk")
    if disk:
        ratio = disk.get("used_ratio", 0)
        if ratio >= t["disk_critical_ratio"]:
            add("critical", "disk_full", f"disk {ratio:.0%} used")
        elif ratio >= t["disk_warn_ratio"]:
            add("warning", "disk_full", f"disk {ratio:.0%} used")
    cert_days = metrics.get("certificate_expiry_days")
    if cert_days is not None:
        if cert_days < t["cert_critical_days"]:
            add("critical", "certificate_expiry", f"TLS certificate expires in {cert_days:.1f} days")
        elif cert_days < t["cert_warn_days"]:
            add("warning", "certificate_expiry", f"TLS certificate expires in {cert_days:.1f} days")
    if not metrics.get("version") or metrics.get("version") in ("local", "unknown"):
        add("warning", "version_unknown", "running version/build id is not pinned")
    return alerts


# ------------------------------------------------------------- prometheus

def _label(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(value))[:80]


def prometheus_text(metrics: Mapping[str, Any]) -> str:
    lines: list[str] = []

    def gauge(name: str, help_text: str, samples: list[tuple[str, float]]) -> None:
        if not samples:
            return
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        for labels, value in samples:
            lines.append(f"{name}{labels} {value}")

    version = _label(metrics.get("version") or "unknown")
    gauge("alcove_up", "Alcove process is up (1).", [(f'{{version="{version}"}}', 1)])
    services = metrics.get("services") or {}
    gauge(
        "alcove_service_up",
        "Dependency reachable from Alcove (1) or not (0).",
        [(f'{{service="{_label(k)}"}}', 1 if v else 0) for k, v in sorted(services.items()) if v is not None],
    )
    disk = metrics.get("disk")
    if disk:
        gauge("alcove_disk_used_ratio", "Used ratio of the data filesystem.", [("", disk["used_ratio"])])
        gauge("alcove_disk_free_bytes", "Free bytes on the data filesystem.", [("", disk["free_bytes"])])
    backup = metrics.get("backup")
    if backup is not None:
        gauge("alcove_backup_present", "A timestamped backup exists (1).", [("", 1 if backup.get("present") else 0)])
        if backup.get("present"):
            gauge("alcove_backup_age_seconds", "Age of the latest timestamped backup.", [("", backup["age_seconds"])])
    if metrics.get("certificate_expiry_days") is not None:
        gauge("alcove_certificate_expiry_days", "Days until the TLS certificate expires.", [("", metrics["certificate_expiry_days"])])
    if metrics.get("database_size_bytes") is not None:
        gauge("alcove_database_size_bytes", "Alcove database size in bytes.", [("", metrics["database_size_bytes"])])
    if metrics.get("migration_revision"):
        gauge("alcove_migration_info", "Current database migration revision.", [(f'{{revision="{_label(metrics["migration_revision"])}"}}', 1)])
    alerts = metrics.get("alerts") or []
    gauge(
        "alcove_alerts_active",
        "Active supervision alerts by severity.",
        [(f'{{severity="{sev}"}}', sum(1 for a in alerts if a["severity"] == sev)) for sev in ("warning", "critical")],
    )
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------ log capture

class RedactingRingBuffer(logging.Handler):
    """Keep the last N log lines, redacted at capture time.

    The diagnostic endpoint must work without Docker/host access (the
    client admin may only have the Alcove admin account), so recent logs
    come from memory. Redaction runs twice: here, and again at export
    with the live secret values.
    """

    def __init__(self, capacity: int = 200):
        super().__init__(level=logging.INFO)
        self._lines: deque[str] = deque(maxlen=capacity)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._lines.append(redact_text(self.format(record))[:2000])
        except Exception as exc:  # logging must never crash the app
            self.handleError(record)
            _ = exc

    def lines(self) -> list[str]:
        return list(self._lines)


LOG_BUFFER = RedactingRingBuffer()


def install_log_buffer() -> RedactingRingBuffer:
    root = logging.getLogger()
    if LOG_BUFFER not in root.handlers:
        root.addHandler(LOG_BUFFER)
    return LOG_BUFFER


# ---------------------------------------------------------------- bundle

def build_bundle(
    *,
    env: Mapping[str, str],
    services: Optional[Mapping[str, Optional[bool]]] = None,
    migration_revision: Optional[str] = None,
    database_size_bytes: Optional[int] = None,
    counts: Optional[Mapping[str, int]] = None,
    disk: Optional[Mapping[str, Any]] = None,
    backup: Optional[Mapping[str, Any]] = None,
    certificate_expiry_days: Optional[float] = None,
    log_lines: Iterable[str] = (),
    extra: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Assemble the shareable diagnostic bundle (already redacted)."""
    secrets = collect_secret_values(env)
    version = env.get("ALCOVE_VERSION") or env.get("ALCOVE_BUILD_ID") or "unknown"
    metrics: dict[str, Any] = {
        "version": version,
        "services": dict(services or {}),
        "disk": dict(disk) if disk else None,
        "backup": dict(backup) if backup else None,
        "certificate_expiry_days": certificate_expiry_days,
        "database_size_bytes": database_size_bytes,
        "migration_revision": migration_revision,
    }
    bundle: dict[str, Any] = {
        "schema": "alcove-diagnostic/1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "version": version,
        "runtime": {
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.machine()}",
        },
        "services": metrics["services"],
        "database": {
            "migration_revision": migration_revision,
            "size_bytes": database_size_bytes,
            # Aggregate counts only: never pad titles, user names, emails.
            "counts": dict(counts or {}),
        },
        "disk": metrics["disk"],
        "backup": metrics["backup"],
        "certificate_expiry_days": certificate_expiry_days,
        "alerts": evaluate_alerts(metrics),
        "environment": env_summary(env),
        "recent_logs_redacted": [redact_text(line, secrets) for line in log_lines],
        "contains": (
            "versions, service states, migration revision, aggregate sizes/counts, "
            "allowlisted non-secret config, redacted recent logs"
        ),
        "excludes": "secrets, pad content, user names/emails, tokens, cookies",
    }
    if extra:
        bundle["host"] = extra
    return bundle
