"""HTTP client for the Alcove ``/api/v1`` surface.

Stdlib only. Authentication uses a scoped API token sent as
``Authorization: Bearer <token>`` (see ``application/api_tokens.py`` on the
server). The token is never included in error messages or logs.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Optional

from . import __version__

# A transport turns (method, url, headers, body) into (status, headers, body).
# Tests inject a fake one; production uses urllib.
Transport = Callable[
    [str, str, "dict[str, str]", Optional[bytes]],
    "tuple[int, dict[str, str], bytes]",
]


class AlcoveError(Exception):
    """Base class for user-facing CLI errors."""

    exit_code = 1


class ConfigError(AlcoveError):
    """Missing or invalid local configuration / usage."""

    exit_code = 2


class AuthError(AlcoveError):
    """401/403 from the server (bad, expired or under-scoped token)."""

    exit_code = 3


class NotFoundError(AlcoveError):
    exit_code = 4


class NetworkError(AlcoveError):
    exit_code = 5


class ApiError(AlcoveError):
    """Any other non-2xx response."""

    exit_code = 1


def _urllib_transport(timeout: float) -> Transport:
    def transport(method, url, headers, body):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers or {}), error.read()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise NetworkError(
                f"Could not reach Alcove at {url} ({reason}). "
                "Check ALCOVE_BASE_URL / --base-url and that the server is up."
            ) from error

    return transport


class AlcoveClient:
    """Thin wrapper over the versioned REST API."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        transport: Optional[Transport] = None,
    ) -> None:
        if not token:
            raise ConfigError(
                "No API token configured. Set ALCOVE_API_TOKEN (or add "
                "token = \"...\" to the config file). See cli/README.md for "
                "how to create a scoped token."
            )
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._transport = transport or _urllib_transport(timeout)

    # -- low level ---------------------------------------------------------

    def _scrub(self, text: str) -> str:
        """Defence in depth: the token must never reach the terminal."""
        return text.replace(self._token, "<redacted>") if self._token else text

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        payload: Optional[dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "User-Agent": f"alcove-cli/{__version__}",
        }
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        status, _headers, raw = self._transport(method, url, headers, body)
        if 200 <= status < 300:
            if not raw:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as error:
                raise ApiError(
                    f"Alcove returned a non-JSON response (HTTP {status}) from {url}."
                ) from error
        raise self._error_for(status, raw, url)

    def _error_for(self, status: int, raw: bytes, url: str) -> AlcoveError:
        code, message, required_scope = "", "", ""
        try:
            detail = json.loads(raw.decode("utf-8")).get("detail")
        except (ValueError, UnicodeDecodeError, AttributeError):
            detail = None
        if isinstance(detail, dict):
            code = str(detail.get("code") or "")
            message = str(detail.get("message") or "")
            required_scope = str(detail.get("required_scope") or "")
        elif isinstance(detail, str):
            message = detail
        elif isinstance(detail, list) and detail:  # FastAPI validation errors
            first = detail[0] if isinstance(detail[0], dict) else {}
            message = str(first.get("msg") or "Validation error")
        message = self._scrub(message) or f"HTTP {status}"

        if status == 401:
            return AuthError(
                f"Authentication failed: {message}. Check ALCOVE_API_TOKEN — "
                "the token may be expired or revoked; create a new scoped "
                "token (see cli/README.md)."
            )
        if status == 403 and code == "insufficient_scope":
            scope = required_scope or "?"
            return AuthError(
                f"Token lacks the required scope '{scope}': {message}. "
                "Create a token including that scope (see cli/README.md)."
            )
        if status == 403:
            return AuthError(f"Forbidden: {message}.")
        if status == 404:
            return NotFoundError(f"Not found: {message} ({url}).")
        if status == 422:
            return ApiError(f"Request rejected by the server: {message}.")
        return ApiError(f"Alcove API error (HTTP {status}): {message}.")

    # -- endpoints ----------------------------------------------------------

    def me(self) -> dict[str, Any]:
        return self._request("GET", "/me")

    def list_pads(self) -> list[dict[str, Any]]:
        return self._request("GET", "/pads")

    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self._request("GET", "/search", params={"q": query, "limit": limit})

    def create_document_pad(
        self,
        title: str,
        content: str,
        *,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create a markdown document pad (the CLI capture path)."""
        return self._request(
            "POST",
            "/pads",
            payload={"display_name": title, "pad_type": "document", "content": content},
            idempotency_key=idempotency_key or str(uuid.uuid4()),
        )

    def get_pad(self, pad_id: str) -> dict[str, Any]:
        return self._request("GET", f"/pads/{urllib.parse.quote(pad_id, safe='')}")
