"""PKCE S256 + OIDC nonce on the web login (issue #257).

The desktop shell reuses the same server-side ``/api/auth/login`` flow, so
these tests cover both clients. The verifier/nonce must stay server-side in
the one-time state record; only the S256 challenge and the nonce may appear
in the authorization URL.
"""
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.responses import RedirectResponse

from domain.session import Session, code_challenge_s256, generate_code_verifier
from routers.auth_router import callback

OIDC_CONFIG = {
    "server_url": "https://auth.example.org",
    "realm": "alcove",
    "client_id": "alcove",
    "client_secret": "test-secret",
    "redirect_uri": "https://app.example.org/api/auth/callback",
}


def test_code_challenge_matches_rfc7636_appendix_b_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert code_challenge_s256(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_generated_verifier_is_rfc7636_shaped_and_unique():
    verifiers = {generate_code_verifier() for _ in range(50)}
    assert len(verifiers) == 50
    for verifier in verifiers:
        assert 43 <= len(verifier) <= 128
        assert re.fullmatch(r"[A-Za-z0-9\-._~]+", verifier)


def test_auth_url_carries_s256_challenge_and_nonce_never_the_verifier():
    session = Session(redis_client=None, oidc_config=OIDC_CONFIG)
    verifier = generate_code_verifier()
    url = session.get_auth_url("state-1", code_challenge_s256(verifier), "nonce-1")
    params = parse_qs(urlparse(url).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"] == [code_challenge_s256(verifier)]
    assert params["nonce"] == ["nonce-1"]
    assert params["state"] == ["state-1"]
    assert verifier not in url


@pytest.mark.asyncio
async def test_callback_without_pkce_verifier_is_rejected_before_token_exchange():
    # A state record minted before PKCE shipped (or tampered with) must not
    # redeem a code: the user is sent back to login to start a fresh attempt.
    session = SimpleNamespace(
        consume_oauth_state=AsyncMock(
            return_value={"session_id": "s1", "return_mode": "default"}
        )
    )
    response = await callback(
        request=SimpleNamespace(), code="code", state="state", session_domain=session
    )
    assert isinstance(response, RedirectResponse)
    assert response.status_code == 303
    assert response.headers["location"] == "/?auth_error=state"


def _session_with_signing_key(private_key):
    session = Session(redis_client=None, oidc_config=OIDC_CONFIG)
    signing_key = SimpleNamespace(key=private_key.public_key())
    session._get_jwks_client = lambda: SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: signing_key
    )
    return session


def _id_token(private_key, **overrides):
    now = int(time.time())
    claims = {
        "sub": "user-1",
        "aud": "alcove",
        "azp": "alcove",
        "iss": "https://auth.example.org/realms/alcove",
        "iat": now,
        "exp": now + 300,
        "nonce": "nonce-1",
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256")


def test_id_token_nonce_accepted_only_on_exact_match():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    session = _session_with_signing_key(private_key)
    assert session.verify_id_token_nonce(_id_token(private_key), "nonce-1") is True
    assert session.verify_id_token_nonce(_id_token(private_key), "other") is False
    assert (
        session.verify_id_token_nonce(_id_token(private_key, nonce="forged"), "nonce-1")
        is False
    )
    assert session.verify_id_token_nonce("", "nonce-1") is False
    assert session.verify_id_token_nonce(_id_token(private_key), "") is False


def test_id_token_nonce_rejects_wrong_audience_issuer_and_azp():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    session = _session_with_signing_key(private_key)
    for overrides in (
        {"aud": "someone-else"},
        {"iss": "https://evil.example.org/realms/alcove"},
        {"azp": "someone-else"},
    ):
        assert (
            session.verify_id_token_nonce(_id_token(private_key, **overrides), "nonce-1")
            is False
        )
