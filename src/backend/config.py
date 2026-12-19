import os
import httpx
import jwt
import ipaddress
from jwt.jwks_client import PyJWKClient
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

# ── App ───────────────────────────────────────────────────────────────────────

STATIC_DIR = os.getenv("STATIC_DIR")
ASSETS_DIR = os.getenv("ASSETS_DIR")
FRONTEND_URL = os.getenv("FRONTEND_URL")
# When true: auto-login as local@localhost, no Keycloak required, Vite proxy active
PAD_DEV_MODE = os.getenv("PAD_DEV_MODE", "false").lower() == "true"
# Public read-only demo (issue #31): seeded fictional workspace, every
# write rejected server-side, periodic reset. It rides on the dev-mode
# auto-login, so refuse to start without it — a production deployment
# must never silently become a demo.
ALCOVE_DEMO_MODE = os.getenv("ALCOVE_DEMO_MODE", "false").lower() == "true"
if ALCOVE_DEMO_MODE and not PAD_DEV_MODE:
    raise RuntimeError(
        "ALCOVE_DEMO_MODE requires PAD_DEV_MODE=true (auto-login demo user); "
        "refusing to start"
    )
try:
    DEMO_RESET_INTERVAL_HOURS = float(os.getenv("ALCOVE_DEMO_RESET_INTERVAL_HOURS", "6"))
except ValueError:
    DEMO_RESET_INTERVAL_HOURS = 6.0
# pgvector RAG read path (Phase C). Default OFF: reads keep the JSONB/numpy
# path; writes always dual-write JSONB + vector(768). Rollback = flag off.
RAG_PGVECTOR = os.getenv("RAG_PGVECTOR", "false").lower() == "true"
EMBEDDING_DIM = 768
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
DEV_FRONTEND_URL = os.getenv("DEV_FRONTEND_URL", "http://localhost:3003")

# ── HTTP security (issue #105) ────────────────────────────────────────────────
# Interactive API docs (/docs, /redoc, /openapi.json) enumerate every route,
# so they are off unless explicitly enabled. Default: on for local dev only,
# never for the public demo (which rides on PAD_DEV_MODE) or production.
# ALCOVE_ENABLE_API_DOCS=true/false overrides either way.
def _api_docs_enabled(raw: str | None, dev_mode: bool, demo_mode: bool) -> bool:
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() == "true"
    return dev_mode and not demo_mode


ALCOVE_ENABLE_API_DOCS = _api_docs_enabled(
    os.getenv("ALCOVE_ENABLE_API_DOCS"), PAD_DEV_MODE, ALCOVE_DEMO_MODE
)
# Peers allowed to speak for the real client IP (CF-Connecting-IP /
# X-Forwarded-For) for rate limiting: comma-separated IPs/CIDRs of the
# tunnel/reverse-proxy containers. Loopback is always trusted. Without this
# behind a tunnel, every visitor shares the tunnel's rate-limit bucket.
ALCOVE_TRUSTED_PROXY_IPS = os.getenv("ALCOVE_TRUSTED_PROXY_IPS", "")


def _rate_per_minute(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


RATE_LIMIT_AUTH_PER_MINUTE = _rate_per_minute("ALCOVE_RATE_LIMIT_AUTH_PER_MINUTE", 60)
RATE_LIMIT_API_PER_MINUTE = _rate_per_minute("ALCOVE_RATE_LIMIT_API_PER_MINUTE", 900)
RATE_LIMIT_GENERAL_PER_MINUTE = _rate_per_minute(
    "ALCOVE_RATE_LIMIT_GENERAL_PER_MINUTE", 1500
)


def _is_loopback_host(host: str) -> bool:
    host = host.strip().lower().strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def select_bind_host(
    dev_mode: bool,
    configured_host: Optional[str] = None,
    allow_dangerous_bind: bool = False,
) -> str:
    """Choose a bind host and fail closed for unauthenticated dev mode."""
    configured = configured_host.strip() if configured_host and configured_host.strip() else None
    host = configured or ("127.0.0.1" if dev_mode else "0.0.0.0")
    if dev_mode and not _is_loopback_host(host) and not allow_dangerous_bind:
        raise RuntimeError(
            "PAD_DEV_MODE refuses non-loopback PAD_DEV_HOST; set "
            "PAD_DEV_ALLOW_DANGEROUS_BIND=true only for an intentional, "
            "isolated deployment"
        )
    return host


PAD_BIND_HOST = select_bind_host(
    PAD_DEV_MODE,
    os.getenv("PAD_DEV_HOST"),
    os.getenv("PAD_DEV_ALLOW_DANGEROUS_BIND", "false").lower() == "true",
)

# Comma-separated allowed CORS origins. In dev this defaults to the Vite
# dev server + the FastAPI origin so the app just works; in prod, force the
# operator to pin exact origins because we serve session cookies with
# credentials (a wildcard is silently unsafe with credentials).
def _default_allowed_origins() -> list[str]:
    if PAD_DEV_MODE:
        return [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            DEV_FRONTEND_URL,
            FRONTEND_URL or "http://localhost:8000",
        ]
    return [FRONTEND_URL] if FRONTEND_URL else []

_raw_allowed = os.getenv("ALLOWED_ORIGINS", "")
ALLOWED_ORIGINS = (
    [o.strip() for o in _raw_allowed.split(",") if o.strip()]
    if _raw_allowed
    else _default_allowed_origins()
)

# Local folder where canvas pads are mirrored as .excalidraw files after each save
SYNC_DIR = os.path.expanduser(os.getenv("SYNC_DIR", ""))

# ── Pad defaults ──────────────────────────────────────────────────────────────

MAX_BACKUPS_PER_USER = 10
MIN_INTERVAL_MINUTES = 5
DEFAULT_PAD_NAME = "Untitled"
DEFAULT_TEMPLATE_NAME = "default"

# A new canvas starts truly empty (see domain.pad.Pad.create): the old
# templates/default.json scene (20 seeded elements, a Dashboard embed)
# is no longer injected into pads the user never touched.

# ── Ollama ───────────────────────────────────────────────────────────────────

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_DEFAULT_MODEL = os.getenv("OLLAMA_DEFAULT_MODEL", "llama3.2")

# ── PostHog (analytics) ───────────────────────────────────────────────────────

POSTHOG_API_KEY = os.getenv("VITE_PUBLIC_POSTHOG_KEY")
POSTHOG_HOST = os.getenv("VITE_PUBLIC_POSTHOG_HOST")

# ── OIDC / Keycloak (production auth) ────────────────────────────────────────

OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID")
OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET")
OIDC_SERVER_URL = os.getenv("OIDC_SERVER_URL")
OIDC_REALM = os.getenv("OIDC_REALM")
OIDC_REDIRECT_URI = os.getenv("REDIRECT_URI")

_jwks_client: Optional[PyJWKClient] = None


def get_jwks_client() -> PyJWKClient:
    """Lazy singleton for the JWKS client used to verify OIDC tokens."""
    global _jwks_client
    if _jwks_client is None:
        jwks_url = f"{OIDC_SERVER_URL}/realms/{OIDC_REALM}/protocol/openid-connect/certs"
        _jwks_client = PyJWKClient(jwks_url)
    return _jwks_client


# ── Coder (optional — upstream workspace feature, unused in local mode) ────────

CODER_API_KEY = os.getenv("CODER_API_KEY")
CODER_URL = os.getenv("CODER_URL")
CODER_TEMPLATE_ID = os.getenv("CODER_TEMPLATE_ID")
CODER_DEFAULT_ORGANIZATION = os.getenv("CODER_DEFAULT_ORGANIZATION")
CODER_WORKSPACE_NAME = os.getenv("CODER_WORKSPACE_NAME", "ubuntu")
