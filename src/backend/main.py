import os
import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Optional
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession

import posthog
import httpx
from fastapi import FastAPI, Request, Depends, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from database import init_db, engine
from config import (
    STATIC_DIR, ASSETS_DIR, POSTHOG_API_KEY, POSTHOG_HOST,
    PAD_DEV_MODE, ALCOVE_DEMO_MODE, DEMO_RESET_INTERVAL_HOURS,
    DEV_FRONTEND_URL, SYNC_DIR, FRONTEND_URL, ALLOWED_ORIGINS,
    PAD_BIND_HOST, ALCOVE_ENABLE_API_DOCS, ALCOVE_TRUSTED_PROXY_IPS,
    RATE_LIMIT_AUTH_PER_MINUTE, RATE_LIMIT_API_PER_MINUTE,
    RATE_LIMIT_GENERAL_PER_MINUTE,
)
from cache import RedisClient
from services.host_guard import DevHostGuard, build_allowed_hosts
from services.http_security import SecurityHeadersMiddleware
from services.rate_limit import RateLimitMiddleware, parse_trusted_proxies
from services.access_log import AccessLogMiddleware
from services.i18n import ErrorDetailI18nMiddleware
from services.upload_cap import RequestBodyCapMiddleware
from services.compression import (
    ApiGzipMiddleware,
    COMPRESSIBLE_EXTENSIONS,
    preferred_static_encodings,
)
from dependencies import UserSession, optional_auth
from routers.auth_router import auth_router
from routers.users_router import users_router
from routers.workspace_router import workspace_router
from routers.pad_router import pad_router
from routers.restore_router import restore_router
from routers.app_router import app_router
from routers.ws_router import ws_router
from routers.ai import ai_router
from routers.ingest_router import ingest_router
from routers.research_router import research_router
from routers.latex_router import latex_router
from routers.invitations_router import invitations_router, invite_page_router
from routers.review_router import review_router
from routers.templates_router import templates_router
from routers.notifications_router import notifications_router
from routers.workspaces_router import workspaces_router
from routers.webhooks_router import webhooks_router
from routers.comments_router import comments_router
from routers.tag_control_router import tag_control_router
from routers.folder_compile_router import folder_compile_router
from database.database import get_session
from database.models.user_model import UserStore
from database.models import PadStore
from domain.pad import Pad
from workers.canvas_worker import CanvasWorker
from domain.user import User
from application.authorization import authorize_read
from logging_filters import RedactAccessLogQuery

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)


logging.getLogger("uvicorn.access").addFilter(RedactAccessLogQuery())

# Issue #270: keep the last redacted log lines in memory so the admin
# diagnostic bundle works without host/Docker access.
from services.diagnostic import install_log_buffer
install_log_buffer()
logger = logging.getLogger(__name__)

if POSTHOG_API_KEY:
    posthog.project_api_key = POSTHOG_API_KEY
    posthog.host = POSTHOG_HOST


@asynccontextmanager
async def lifespan(app: FastAPI):
    if PAD_DEV_MODE:
        mode = "serving static build" if HAS_STATIC_BUILD else "Vite proxy active"
        logger.warning(
            "Running in dev mode (PAD_DEV_MODE=true) — auth is bypassed, %s; bind host=%s",
            mode,
            PAD_BIND_HOST,
        )

    if SYNC_DIR:
        os.makedirs(SYNC_DIR, exist_ok=True)
        logger.info("Pad sync directory: %s", SYNC_DIR)

    await init_db()
    logger.info("Database ready")

    demo_reset_task = None
    if ALCOVE_DEMO_MODE:
        # Seed the fictional workspace now, then reset it periodically so
        # any session-state writes (open tabs, ...) never accumulate.
        import asyncio
        from database.database import async_session as _demo_session
        from services.demo_mode import seed_demo_workspace

        async def _reset_demo():
            async with _demo_session() as session:
                await seed_demo_workspace(session)

        await _reset_demo()
        logger.warning(
            "Public read-only demo mode: writes rejected, reset every %sh",
            DEMO_RESET_INTERVAL_HOURS,
        )
        if DEMO_RESET_INTERVAL_HOURS > 0:
            async def _demo_reset_loop():
                while True:
                    await asyncio.sleep(DEMO_RESET_INTERVAL_HOURS * 3600)
                    try:
                        await _reset_demo()
                    except Exception:
                        logger.exception("Demo workspace reset failed")

            demo_reset_task = asyncio.create_task(_demo_reset_loop())

    await RedisClient.get_instance()
    logger.info("Redis ready")

    await CanvasWorker.get_instance()
    logger.info("Canvas worker started")

    webhook_poller_task = None
    if not ALCOVE_DEMO_MODE:
        import asyncio

        from services.webhooks import run_delivery_poller, webhooks_enabled

        if webhooks_enabled():
            webhook_poller_task = asyncio.create_task(run_delivery_poller())

    # Followed sources (#506): periodic due-check poller, same shape as
    # the webhook delivery poller above. Demo mode never fetches an
    # external feed on the public instance's behalf.
    source_poller_task = None
    if not ALCOVE_DEMO_MODE:
        import asyncio

        from services.source_feeds import run_source_check_poller, source_feeds_enabled

        if source_feeds_enabled():
            source_poller_task = asyncio.create_task(run_source_check_poller())

    # Pads never indexed (written before server-side indexing, or while
    # Ollama was down) get their semantic chunks in the background.
    from services.pad_indexing import schedule_backfill
    schedule_backfill()

    yield

    if demo_reset_task is not None:
        demo_reset_task.cancel()
    if webhook_poller_task is not None:
        webhook_poller_task.cancel()
    if source_poller_task is not None:
        source_poller_task.cancel()
    await CanvasWorker.shutdown_instance()
    await RedisClient.close()
    await engine.dispose()


# API docs enumerate all routes: served only when ALCOVE_ENABLE_API_DOCS
# resolves true (local dev by default, never demo/production — issue #105).
app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if ALCOVE_ENABLE_API_DOCS else None,
    redoc_url="/redoc" if ALCOVE_ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if ALCOVE_ENABLE_API_DOCS else None,
)

# A built frontend (dist/index.html) can be present even in dev mode — e.g. the
# "friends" Docker image bundles PAD_DEV_MODE=true (auto-login, no Keycloak) with
# the static production build instead of proxying to a Vite dev server. Whichever
# is true, prefer serving the static build over proxying. Computed here (before
# the CORS setup below) because it also tells us whether an empty allowlist is
# actually a misconfiguration: a statically-served frontend is same-origin and
# never needs CORS at all.
HAS_STATIC_BUILD = bool(STATIC_DIR) and os.path.isfile(os.path.join(STATIC_DIR, "index.html"))



# --- Frontend cache policy (GraphView preload incident, 2026-12-18) ---
# Hashed Vite assets are content-addressed: cache them forever.
# The HTML shell, PWA manifest and service-worker scripts name the
# current build, so they must revalidate on every load; a shell
# cached by an edge/service worker points at chunks of a previous
# build. Previously no Cache-Control was sent at all (etag only).
_HASHED_ASSET_RE = re.compile(
    r"-[A-Za-z0-9_-]{8,}\.(?:js|css|mjs|woff2?|png|jpe?g|svg|webp|avif|gif|ico)$"
)
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
SHELL_CACHE_CONTROL = "no-cache"
NO_STORE_CACHE_CONTROL = "no-store"


def frontend_cache_control(path: str) -> str:
    """Cache-Control for a frontend static path (URL or file path)."""
    name = os.path.basename(path.split("?")[0])
    if name in {"sw.js", "registerSW.js"} or (
        name.startswith("sw-") and name.endswith(".js")
    ):
        return NO_STORE_CACHE_CONTROL
    if name in {"index.html", "manifest.webmanifest"}:
        return SHELL_CACHE_CONTROL
    if "/assets/" in path.replace(os.sep, "/") and _HASHED_ASSET_RE.search(name):
        return IMMUTABLE_CACHE_CONTROL
    return SHELL_CACHE_CONTROL


def _RequestHeaders(scope):
    from starlette.datastructures import Headers

    return Headers(scope=scope)


class FrontendStaticFiles(StaticFiles):
    """StaticFiles that stamps the frontend cache policy above.

    Serves the build-time precompressed sibling the client accepts
    best (``.br`` before ``.gz``, perf lots 2026-12-19/20):
    self-hosted instances have no Cloudflare edge to compress for
    them, and precompression costs no per-request CPU. The build
    only emits a ``.br`` sibling when it beats the ``.gz`` one.
    Range requests and clients accepting neither keep the identity
    file; the variant carries its own ETag/Last-Modified (from the
    variant stat) plus Vary, so conditional requests never mix
    encodings.
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):
        import mimetypes

        headers = scope.get("headers", [])
        has_range = any(k.lower() == b"range" for k, _ in headers)
        ext = os.path.splitext(str(full_path))[1].lower()
        if status_code == 200 and not has_range and ext in COMPRESSIBLE_EXTENSIONS:
            variant = None
            for encoding in preferred_static_encodings(headers):
                suffix = ".br" if encoding == b"br" else ".gz"
                variant_path = f"{full_path}{suffix}"
                try:
                    variant_stat = os.stat(variant_path)
                except OSError:
                    continue
                variant = (encoding.decode("ascii"), variant_path, variant_stat)
                break
            if variant is not None:
                encoding_name, variant_path, variant_stat = variant
                media_type = {
                    ".js": "application/javascript",
                    ".mjs": "application/javascript",
                    ".css": "text/css",
                    ".html": "text/html",
                    ".svg": "image/svg+xml",
                    ".json": "application/json",
                    ".webmanifest": "application/manifest+json",
                    ".txt": "text/plain",
                }.get(ext) or mimetypes.guess_type(str(full_path))[0]
                response = FileResponse(
                    variant_path,
                    status_code=status_code,
                    stat_result=variant_stat,
                    media_type=media_type or "application/octet-stream",
                )
                if self.is_not_modified(response.headers, _RequestHeaders(scope)):
                    # NotModifiedResponse lives in starlette.staticfiles,
                    # not starlette.responses: importing it from the
                    # latter raised ImportError on every conditional
                    # variant revalidation, answering 500 instead of 304.
                    # The service-worker precache revalidates the shell
                    # assets exactly this way, so its install failed
                    # and phones kept the previous build (2026-12-20).
                    from starlette.staticfiles import NotModifiedResponse

                    not_modified = NotModifiedResponse(response.headers)
                    not_modified.headers["Cache-Control"] = frontend_cache_control(
                        scope.get("path", str(full_path))
                    )
                    not_modified.headers["Content-Encoding"] = encoding_name
                    not_modified.headers["Vary"] = "Accept-Encoding"
                    return not_modified
                response.headers["Cache-Control"] = frontend_cache_control(
                    scope.get("path", str(full_path))
                )
                response.headers["Content-Encoding"] = encoding_name
                response.headers["Vary"] = "Accept-Encoding"
                return response
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = frontend_cache_control(
            scope.get("path", str(full_path))
        )
        response.headers["Vary"] = "Accept-Encoding"
        return response


def mount_frontend_root_assets(app: FastAPI, static_dir: str) -> None:
    """Expose Vite's root-level public and PWA files at their referenced URLs."""
    def current_worker() -> Response:
        worker = os.path.join(static_dir, "sw.js")
        if not os.path.isfile(worker):
            return Response(status_code=404)
        return FileResponse(
            worker,
            media_type="application/javascript",
            headers={"Cache-Control": "no-store", "Service-Worker-Allowed": "/"},
        )

    @app.api_route("/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def service_worker() -> Response:
        return current_worker()

    @app.api_route("/sw-{build_id}.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def legacy_service_worker(build_id: str) -> Response:
        # Existing browsers registered a build-specific URL. Serve the current
        # worker there so it can replace their old precache and load fresh HTML.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", build_id):
            return Response(status_code=404)
        return current_worker()

    app.mount("/", FrontendStaticFiles(directory=static_dir), name="frontend-root")

# CORS: `allow_origins=["*"]` with `allow_credentials=True` is silently unsafe
# — the browser strips the credentials on wildcarded responses, so it *seems*
# to work locally while breaking real cross-origin auth. We now use an explicit
# allowlist from config; the operator can override via ALLOWED_ORIGINS env.
if not ALLOWED_ORIGINS and not HAS_STATIC_BUILD:
    logger.warning(
        "CORS: ALLOWED_ORIGINS is empty and no static frontend build is being "
        "served from this process, so the frontend must be on a different "
        "origin. Every browser-side cross-origin call WILL be blocked until "
        "you set FRONTEND_URL or ALLOWED_ORIGINS in the env."
    )
# Bound request bodies while they stream in (issue #109 + lot A):
# Starlette spools multipart to disk / buffers JSON in RAM before the
# endpoint runs, so endpoint caps alone cannot stop a giant body from
# filling the disk or memory. Default 4 MiB for state-changing routes
# (ALCOVE_MAX_REQUEST_BYTES), larger capped exceptions for the upload
# routes. Added before CORS so CORS (and the headers/rate-limit stack
# added later) stay outside it.
app.add_middleware(RequestBodyCapMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


if PAD_DEV_MODE:
    # Unauthenticated dev mode: only answer to the names the operator expects
    # (loopback, FRONTEND_URL, configured origins, ALLOWED_HOSTS=a.example,b.example).
    app.add_middleware(
        DevHostGuard,
        allowed=build_allowed_hosts(
            [FRONTEND_URL, DEV_FRONTEND_URL, *ALLOWED_ORIGINS],
            os.getenv("ALLOWED_HOSTS", ""),
        ),
    )


@app.middleware("http")
async def reject_demo_writes(request: Request, call_next):
    """Public demo is read-only at the server boundary (issue #31)."""
    if ALCOVE_DEMO_MODE:
        from services.demo_mode import demo_write_blocked

        if demo_write_blocked(request.method, request.url.path):
            return Response(
                content='{"detail": "Public demo is read-only"}',
                status_code=403,
                media_type="application/json",
            )
    return await call_next(request)


@app.middleware("http")
async def reject_cross_origin_cookie_writes(request: Request, call_next):
    """CSRF guard for every cookie-authenticated state-changing endpoint."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.cookies.get("session_id"):
        origin = request.headers.get("origin")
        if not origin or origin not in ALLOWED_ORIGINS:
            return Response(content="Cross-origin request rejected", status_code=403)
    return await call_next(request)

_trusted_proxies = parse_trusted_proxies(ALCOVE_TRUSTED_PROXY_IPS)
if not PAD_DEV_MODE and not _trusted_proxies:
    logger.warning(
        "Rate limiting keys on the socket peer and ALCOVE_TRUSTED_PROXY_IPS "
        "is empty: behind a tunnel/reverse proxy every visitor will share "
        "one bucket. Set it to the proxy container IP/CIDR."
    )
app.add_middleware(
    RateLimitMiddleware,
    auth_per_minute=RATE_LIMIT_AUTH_PER_MINUTE,
    api_per_minute=RATE_LIMIT_API_PER_MINUTE,
    general_per_minute=RATE_LIMIT_GENERAL_PER_MINUTE,
    trusted_proxies=_trusted_proxies,
    # Demo login is an auto-login, not a credential check, and the demo
    # nginx already limits per real client IP; an app-level auth bucket
    # keyed on the proxy peer would throttle all demo visitors together.
    auth_enabled=not ALCOVE_DEMO_MODE,
)
app.add_middleware(
    SecurityHeadersMiddleware,
    # CSP would break Vite HMR; it applies whenever we serve the built SPA
    # (production, demo, friends/self-host static builds).
    csp_enabled=not PAD_DEV_MODE or HAS_STATIC_BUILD,
    frontend_url=FRONTEND_URL,
    posthog_host=POSTHOG_HOST,
)

# Error-detail i18n (lot A 2026-12-23): translate JSON error
# `detail` strings per Accept-Language (fr/en/es). Added before the
# gzip middleware so it stays inside it and always sees the identity
# body; outside the rate-limit/demo layers so their JSON errors are
# translated too. No header = byte-identical responses.
app.add_middleware(ErrorDetailI18nMiddleware)

# Origin gzip for API JSON (perf lot 2026-12-19): the edge does this
# on the hosted instance, self-hosted installs get it here. Static
# files use build-time .gz variants instead (FrontendStaticFiles).
app.add_middleware(ApiGzipMiddleware)

# Structured access log, outermost so rate-limit/security rejections
# are logged too: route template/status/duration only, no
# query/headers/body, so the next memory spike names its route.
app.add_middleware(AccessLogMiddleware)

if not PAD_DEV_MODE or HAS_STATIC_BUILD:
    app.mount("/assets", FrontendStaticFiles(directory=ASSETS_DIR), name="assets")
    app.mount("/static", FrontendStaticFiles(directory=STATIC_DIR), name="static")


async def serve_index_html(
    request: Request = None,
    response: Response = None,
    pad_id: Optional[UUID] = None,
) -> Response:
    """
    Serve the SPA entry point.
    In dev mode, proxies to the Vite dev server so HMR works through port 8000.
    In production, serves the built dist/index.html.
    Optionally sets a pending_pad_id cookie so the frontend can open the right pad on load.
    """
    def _set_pending_pad(resp: Response) -> Response:
        if pad_id is not None:
            _secure = bool(FRONTEND_URL and FRONTEND_URL.startswith("https://"))
            resp.set_cookie("pending_pad_id", str(pad_id), httponly=True, samesite="lax", secure=_secure)
        return resp

    if PAD_DEV_MODE and not HAS_STATIC_BUILD:
        path = request.url.path if request else "/"
        url = f"{DEV_FRONTEND_URL}{path}"
        # Keep the query string: /capture?url=...&text=... (bookmarklet,
        # PWA share target) is meaningless without its parameters.
        if request is not None and request.url.query:
            url += f"?{request.url.query}"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                proxy = await client.get(url)
                return _set_pending_pad(Response(
                    content=proxy.content,
                    status_code=proxy.status_code,
                    media_type=proxy.headers.get("content-type"),
                ))
        except Exception as e:
            logger.error("Vite proxy error for %s: %s", url, e)
            return Response(content=f"Dev server unreachable: {e}", status_code=502)
    else:
        # Serve the precompressed shell variant the client accepts
        # best (.br before .gz, perf lot 2026-12-20): index.html was
        # the one shell file still shipped raw on every navigation
        # (1 829 B raw vs 682 B brotli measured on the prod build).
        # Cache-Control stays no-cache and the pending-pad cookie is
        # set on the variant response exactly as on the identity one.
        index_path = os.path.join(STATIC_DIR, "index.html")
        headers = request.headers.raw if request is not None else []
        for encoding in preferred_static_encodings(headers):
            suffix = ".br" if encoding == b"br" else ".gz"
            variant_path = f"{index_path}{suffix}"
            if os.path.isfile(variant_path):
                return _set_pending_pad(FileResponse(
                    variant_path,
                    media_type="text/html",
                    headers={
                        "Cache-Control": SHELL_CACHE_CONTROL,
                        "Content-Encoding": encoding.decode("ascii"),
                        "Vary": "Accept-Encoding",
                    },
                ))
        return _set_pending_pad(FileResponse(
            index_path,
            headers={
                "Cache-Control": SHELL_CACHE_CONTROL,
                "Vary": "Accept-Encoding",
            },
        ))


@app.get("/pad/{pad_id}")
async def read_pad(
    pad_id: UUID,
    request: Request,
    response: Response,
    user: Optional[UserSession] = Depends(optional_auth),
    session: AsyncSession = Depends(get_session),
):
    # Unauthenticated: let the frontend handle the auth redirect
    if not user:
        return await serve_index_html(request, response, pad_id)

    try:
        store = await PadStore.get_by_id(session, pad_id)
        if not store or not await authorize_read(session, user, store):
            return await serve_index_html(request, response)
        pad = await Pad.get_by_id(session, pad_id, fresh_store=store)
        if not pad:
            return await serve_index_html(request, response)
        return await serve_index_html(request, response, pad_id)
    except Exception as e:
        logger.warning("Error checking pad access for %s: %s", pad_id, e)
        return await serve_index_html(request, response, pad_id)


@app.api_route("/guest", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/guest/{token}", methods=["GET", "HEAD"], include_in_schema=False)
async def read_guest(request: Request, token: str = ""):
    """Guest share-link page (issue #63).

    Serves the SPA like ``/capture``; the frontend renders the guest
    view and resolves the token through the API. Generated links put
    the token in the URL fragment (``/guest#<token>``) so it never
    reaches server logs; the ``/guest/<token>`` path form is accepted
    for hand-built links. The token is deliberately not validated
    here: unknown, expired and revoked links must look identical.
    """
    return await serve_index_html(request)


@app.api_route("/capture/share", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/capture", methods=["GET", "HEAD"], include_in_schema=False)
async def read_capture(request: Request):
    """Zero-friction capture page (bookmarklet target, PWA share target).

    Serves the SPA like ``/``; the frontend renders the lightweight capture
    page for this path and handles auth itself, so a shared link opened
    while logged out still shows what would be captured.
    """
    return await serve_index_html(request)


# GET+HEAD explicitly: FastAPI @app.get does not implicitly add HEAD, so
# HEAD / fell through to the StaticFiles mount below and 404ed in prod
# while GET / served the SPA (health checks / unfurlers use HEAD).
@app.api_route("/", methods=["GET", "HEAD"])
async def read_root(request: Request, auth: Optional[UserSession] = Depends(optional_auth)):
    if PAD_DEV_MODE and not auth:
        return RedirectResponse("/api/auth/login")
    return await serve_index_html(request)


app.include_router(auth_router, prefix="/api/auth")
app.include_router(users_router, prefix="/api/users")
app.include_router(workspace_router, prefix="/api/workspace")
app.include_router(pad_router, prefix="/api/pad")
app.include_router(restore_router, prefix="/api/pad")
app.include_router(app_router, prefix="/api/app")
app.include_router(ws_router)
app.include_router(ai_router)
app.include_router(ingest_router)
app.include_router(research_router)
app.include_router(latex_router)
app.include_router(invitations_router, prefix="/api/invitations")
app.include_router(invite_page_router)
app.include_router(review_router)
app.include_router(templates_router)
app.include_router(notifications_router, prefix="/api/notifications")
app.include_router(workspaces_router, prefix="/api/workspaces")
app.include_router(comments_router, prefix="/api/pad")
app.include_router(tag_control_router)
app.include_router(folder_compile_router)
from routers.mcp_router import mcp_router, mcp_metadata_router
from routers.mcp_keys_router import mcp_keys_router
from routers.agent_approvals_router import agent_approvals_router
app.include_router(mcp_router)
app.include_router(agent_approvals_router)
app.include_router(mcp_metadata_router)
app.include_router(mcp_keys_router)
from routers.agent_journal_router import agent_journal_router
app.include_router(agent_journal_router)
from routers.capture_inbox_router import capture_inbox_router
app.include_router(capture_inbox_router)
app.include_router(webhooks_router)
from routers.source_feeds_router import source_feeds_router
app.include_router(source_feeds_router)
from routers.saved_views_router import saved_views_router
app.include_router(saved_views_router)
from api.v1.router import v1_router
app.include_router(v1_router)
from routers.ops_router import ops_router
app.include_router(ops_router)

# Vite's PWA plugin emits the manifest, service-worker registration script,
# service worker, Workbox runtime, and app icons at the dist root. The HTML
# references those paths from `/`, while the existing mounts only expose them
# under `/static`; serve the root build artifacts after API routes are mounted.
if HAS_STATIC_BUILD:
    mount_frontend_root_assets(app, STATIC_DIR)


if PAD_DEV_MODE and not HAS_STATIC_BUILD:
    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    async def vite_proxy(request: Request, path: str):
        """Forward all unmatched GET requests to the Vite dev server (port 3003)."""
        url = f"{DEV_FRONTEND_URL}/{path}"
        if request.url.query:
            url += f"?{request.url.query}"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(url, headers={"Accept": request.headers.get("Accept", "*/*")})
                return Response(
                    content=resp.content,
                    status_code=resp.status_code,
                    media_type=resp.headers.get("content-type"),
                )
        except Exception as e:
            return Response(content=f"Vite proxy error: {e}", status_code=502)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=PAD_BIND_HOST, port=8000, reload=True, ws_max_size=2 * 1024 * 1024)
