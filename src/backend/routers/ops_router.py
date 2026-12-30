"""Supervision endpoints for the client's own monitoring (issue #270).

- ``GET /api/ops/health``  liveness, public, no dependency. Reports the
  version, the served commit SHA (``sha``, from ``ALCOVE_BUILD_ID``)
  and the build date when known, so a deploy can verify the SHA
  actually serving (scripts/check-served-sha.py). No secret.
- ``GET /api/ops/ready``   readiness (database + Redis), public booleans
  only, 503 when a dependency is down. Safe for Uptime Kuma / a load
  balancer on the client's infrastructure.
- ``GET /api/ops/metrics`` Prometheus text. Requires either the
  ``ALCOVE_METRICS_TOKEN`` bearer token (for the client's Prometheus,
  which has no Alcove session) or an Alcove admin session. Without a
  configured token and without an admin session: 401, no data.
- ``GET /api/ops/diagnostic`` admin-only JSON bundle, redacted and
  fail-closed (see services/diagnostic.py). One gesture for the client
  admin; the host-side equivalent is scripts/diagnostic-bundle.py.

Nothing here phones home: supervision stays on the client's machine.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import json
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from dependencies import require_admin
from services import diagnostic

ops_router = APIRouter(prefix="/api/ops", tags=["ops"])
logger = logging.getLogger(__name__)


def _version() -> str:
    return os.getenv("ALCOVE_VERSION") or os.getenv("ALCOVE_BUILD_ID") or "unknown"


def _sha() -> str:
    # SHA du commit réellement servi, séparé de la version : une SemVer
    # dans ALCOVE_VERSION ne doit jamais masquer le commit déployé
    # (vérification post-déploiement, scripts/check-served-sha.py).
    return os.getenv("ALCOVE_BUILD_ID") or "unknown"


async def _check_database(session: AsyncSession) -> bool:
    try:
        await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=3)
        return True
    except Exception as exc:
        logger.warning("ops database check failed (%s)", exc.__class__.__name__)
        return False


async def _check_redis() -> bool:
    try:
        from cache import RedisClient

        client = await asyncio.wait_for(RedisClient.get_instance(), timeout=3)
        return bool(await asyncio.wait_for(client.ping(), timeout=3))
    except Exception as exc:
        logger.warning("ops redis check failed (%s)", exc.__class__.__name__)
        return False


async def _database_facts(session: AsyncSession) -> dict:
    """Migration revision, size, aggregate counts. Best effort, no content."""
    facts: dict = {"migration_revision": None, "size_bytes": None, "counts": {}}
    for query in (
        "SELECT version_num FROM pad_ws.alembic_version LIMIT 1",
        "SELECT version_num FROM alembic_version LIMIT 1",
    ):
        try:
            row = await session.execute(text(query))
            value = row.scalar_one_or_none()
            facts["migration_revision"] = str(value) if value else None
            break
        except Exception:
            await session.rollback()
    try:
        row = await session.execute(
            text("SELECT pg_database_size(current_database())")
        )
        facts["size_bytes"] = int(row.scalar_one())
    except Exception:
        await session.rollback()
    for label, table in (("pads", "pads"), ("workspaces", "workspaces"), ("users", "users")):
        for query in (f"SELECT count(*) FROM pad_ws.{table}", f"SELECT count(*) FROM {table}"):
            try:
                row = await session.execute(text(query))
                facts["counts"][label] = int(row.scalar_one())
                break
            except Exception:
                await session.rollback()
    return facts


def _host_metrics() -> dict:
    data_dir = os.getenv("SYNC_DIR") or "/data/pads"
    return {
        "disk": diagnostic.disk_usage(data_dir) or diagnostic.disk_usage("/"),
        # Only when the operator explicitly mounts the backup dir
        # read-only and points ALCOVE_BACKUP_DIR at it; the app never
        # needs backup contents, only the newest directory's age.
        "backup": diagnostic.latest_backup(os.getenv("ALCOVE_BACKUP_DIR")),
        "certificate_expiry_days": diagnostic.certificate_expiry_days_from_file(
            os.getenv("ALCOVE_TLS_CERT_FILE")
        ),
    }


@ops_router.get("/health")
async def health():
    return {
        "status": "ok",
        "version": _version(),
        "sha": _sha(),
        "build_date": os.getenv("ALCOVE_BUILD_DATE") or None,
    }


@ops_router.get("/ready")
async def ready(session: AsyncSession = Depends(get_session)):
    database_up, redis_up = await asyncio.gather(
        _check_database(session), _check_redis()
    )
    ok = database_up and redis_up
    body = {
        "status": "ready" if ok else "not_ready",
        "version": _version(),
        "services": {"database": database_up, "redis": redis_up},
    }
    return JSONResponse(body, status_code=200 if ok else 503)


async def _require_admin_session(request: Request):
    """Admin session, but 401 (not 500) when there is no cookie at all.

    The shared AuthDependency opens Redis before checking the cookie, so
    an unauthenticated probe during a Redis outage would 500. Supervision
    endpoints must answer cleanly exactly when things are broken.
    """
    if not request.cookies.get("session_id"):
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        return await require_admin(request)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Session store unavailable")


async def _require_metrics_access(request: Request) -> None:
    token = os.getenv("ALCOVE_METRICS_TOKEN", "")
    header = request.headers.get("authorization", "")
    if token and header.startswith("Bearer "):
        if hmac.compare_digest(header[len("Bearer "):], token):
            return
        raise HTTPException(status_code=401, detail="Invalid metrics token")
    # Fall back to an Alcove admin session (raises 401/403 itself).
    await _require_admin_session(request)


@ops_router.get("/metrics")
async def metrics(request: Request, session: AsyncSession = Depends(get_session)):
    await _require_metrics_access(request)
    database_up, redis_up = await asyncio.gather(
        _check_database(session), _check_redis()
    )
    facts = await _database_facts(session) if database_up else {
        "migration_revision": None, "size_bytes": None, "counts": {}
    }
    host = _host_metrics()
    data = {
        "version": _version(),
        "services": {"database": database_up, "redis": redis_up},
        "database_size_bytes": facts["size_bytes"],
        "migration_revision": facts["migration_revision"],
        **host,
    }
    data["alerts"] = diagnostic.evaluate_alerts(data)
    return PlainTextResponse(
        diagnostic.prometheus_text(data),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@ops_router.get("/diagnostic")
async def diagnostic_bundle(
    request: Request,
    session: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin_session),
):
    database_up, redis_up = await asyncio.gather(
        _check_database(session), _check_redis()
    )
    facts = await _database_facts(session) if database_up else {
        "migration_revision": None, "size_bytes": None, "counts": {}
    }
    bundle = diagnostic.build_bundle(
        env=dict(os.environ),
        services={"database": database_up, "redis": redis_up},
        migration_revision=facts["migration_revision"],
        database_size_bytes=facts["size_bytes"],
        counts=facts["counts"],
        log_lines=diagnostic.LOG_BUFFER.lines(),
        **_host_metrics(),
    )
    payload = json.dumps(bundle, indent=2, ensure_ascii=False)
    try:
        diagnostic.assert_no_secrets(
            payload, diagnostic.collect_secret_values(dict(os.environ))
        )
    except diagnostic.SecretLeakError:
        # Fail closed: no bundle is better than a leaking bundle.
        raise HTTPException(
            status_code=500,
            detail="Diagnostic bundle refused by the secret-leak guard; nothing was emitted",
        )
    return PlainTextResponse(
        payload,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="alcove-diagnostic.json"',
            "Cache-Control": "no-store",
        },
    )
