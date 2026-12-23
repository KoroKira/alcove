import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from routers.invitations_router import (
    AcceptIn,
    RequestIn,
    _invite_locale,
    _locale_from_accept_language,
    accept_invitation,
    hash_token,
    invite_page,
    normalize_email,
    request_invitation,
)

def test_email_normalized_and_token_hashed():
    assert normalize_email("  Foo@Example.COM ") == "foo@example.com"
    assert hash_token("secret-token") != "secret-token"
    assert len(hash_token("secret-token")) == 64
    with pytest.raises(HTTPException):
        normalize_email("not-an-email")

def test_honeypot_stores_nothing():
    class DB:
        def add(self, x): raise AssertionError("must not store")
    req = SimpleNamespace(headers={}, client=SimpleNamespace(host="1.2.3.4"))
    out = asyncio.run(request_invitation(RequestIn(email="a@b.co", website="spam"), req, DB()))
    assert out["status"] == "received"

def test_expired_or_reused_invitation_refused():
    inv = SimpleNamespace(accepted_at=None, revoked_at=None,
                          expires_at=datetime.now(timezone.utc) - timedelta(days=1), email="a@b.co")
    class DB:
        async def scalar(self, stmt): return inv
    with pytest.raises(HTTPException) as e:
        asyncio.run(accept_invitation(AcceptIn(token="x"*30, password="long-enough-password"), DB()))
    assert e.value.status_code == 400
    inv.expires_at = datetime.now(timezone.utc) + timedelta(days=1)
    inv.accepted_at = datetime.now(timezone.utc)
    with pytest.raises(HTTPException):
        asyncio.run(accept_invitation(AcceptIn(token="x"*30, password="long-enough-password"), DB()))


def test_keycloak_admin_token_requests_kc_admin_api_scope(monkeypatch):
    # Keycloak 26.8.2+ Admin API audience check: without the kc-admin-api
    # scope the service-account token is rejected with 401 despite correct
    # realm-management roles. Guard the explicit scope request.
    import services.keycloak_admin as ka
    seen = {}
    class Resp:
        def __init__(self, code, payload=None, headers=None):
            self.status_code = code; self._payload = payload or {}; self.headers = headers or {}
        def json(self): return self._payload
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, data=None, headers=None, json=None):
            if url.endswith("/token"):
                seen["token_data"] = data
                return Resp(200, {"access_token": "t"})
            seen["user_json"] = json
            return Resp(201, headers={"location": "http://kc/admin/realms/alcove/users/uid-1"})
    monkeypatch.setattr(ka.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("OIDC_SERVER_URL", "http://kc")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_ID", "alcove-invites")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_SECRET", "test-only")
    uid = asyncio.run(ka.create_user("a@b.co", "password-123", "A B"))
    assert uid == "uid-1"
    assert seen["token_data"]["scope"] == "kc-admin-api"
    assert "attributes" not in seen["user_json"]


def test_accept_language_negotiation_fr_en_es():
    assert _locale_from_accept_language("es-ES,es;q=0.9,en;q=0.8") == "es"
    assert _locale_from_accept_language("en-US,en;q=0.9,fr;q=0.8") == "en"
    assert _locale_from_accept_language("fr-CA") == "fr"
    assert _locale_from_accept_language("de-DE,de;q=0.9,es;q=0.5") == "es"
    assert _locale_from_accept_language("fr;q=0,en;q=0.5") == "en"
    assert _locale_from_accept_language("de-DE,zh-CN;q=0.9") is None
    assert _locale_from_accept_language("") is None
    assert _locale_from_accept_language(None) is None
    # Explicit valid lang wins; invalid/absent falls back to the header,
    # then to French (realm/app default).
    assert _invite_locale("es", "en") == "es"
    assert _invite_locale("de", "en") == "en"
    assert _invite_locale("", "de-DE") == "fr"
    assert _invite_locale() == "fr"


@pytest.mark.parametrize(
    "header,lang,needle",
    [
        ("fr-FR,fr;q=0.9", "fr", "Rejoindre"),
        ("en-GB,en;q=0.9", "en", "Join"),
        ("es-ES,es;q=0.9", "es", "Únete a"),
        ("de-DE,de;q=0.9", "fr", "Rejoindre"),
        (None, "fr", "Rejoindre"),
    ],
)
def test_invite_page_localized(header, lang, needle):
    headers = {"accept-language": header} if header else {}
    response = asyncio.run(invite_page(SimpleNamespace(headers=headers)))
    body = response.body.decode()
    assert f'<html lang="{lang}">' in body
    assert needle in body
    assert response.headers["content-language"] == lang
    assert response.headers["vary"] == "Accept-Language"
    # The page reports its rendered language back on acceptance, so the
    # account (and its reset e-mails) inherit it.
    assert "lang:document.documentElement.lang" in body


def test_invite_page_error_strings_localized():
    es = asyncio.run(
        invite_page(SimpleNamespace(headers={"accept-language": "es"}))
    ).body.decode()
    assert "Invitación no válida o caducada." in es
    assert "Creando la cuenta" in es
    assert "Invitation invalid or expired" not in es
    fr = asyncio.run(
        invite_page(SimpleNamespace(headers={"accept-language": "fr"}))
    ).body.decode()
    assert "Invitation invalide ou expirée." in fr
    assert "Créer mon compte" in fr


def _accept_db(inv):
    class DB:
        async def scalar(self, stmt):
            return inv

        async def commit(self):
            pass

    return DB()


def _valid_inv():
    return SimpleNamespace(
        accepted_at=None,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        email="a@b.co",
        created_by=None,
        keycloak_user_id=None,
    )


def test_accept_error_localized_by_lang_then_header():
    inv = _valid_inv()
    inv.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            accept_invitation(
                AcceptIn(token="x" * 30, password="password-1234", lang="es"),
                _accept_db(inv),
            )
        )
    assert e.value.detail == "Invitación no válida o caducada."
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            accept_invitation(
                AcceptIn(token="x" * 30, password="password-1234"),
                _accept_db(inv),
                request=SimpleNamespace(headers={"accept-language": "en-US"}),
            )
        )
    assert e.value.detail == "Invitation invalid or expired."
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            accept_invitation(
                AcceptIn(token="x" * 30, password="password-1234", lang="de"),
                _accept_db(inv),
            )
        )
    assert e.value.detail == "Invitation invalide ou expirée."


def test_accept_passes_locale_to_keycloak_user(monkeypatch):
    import routers.invitations_router as invitations

    seen = {}

    async def fake_create_user(email, password, name="", locale=None):
        seen.update(email=email, name=name, locale=locale)
        return "uid-9"

    monkeypatch.setattr(invitations, "create_user", fake_create_user)
    inv = _valid_inv()
    out = asyncio.run(
        accept_invitation(
            AcceptIn(token="x" * 30, password="password-1234", name="A B", lang="es"),
            _accept_db(inv),
        )
    )
    assert out == {"status": "created", "email": "a@b.co"}
    assert seen == {"email": "a@b.co", "name": "A B", "locale": "es"}
    assert inv.keycloak_user_id == "uid-9"
    assert inv.accepted_at is not None


def test_accept_keycloak_errors_localized_without_internal_text(monkeypatch):
    import routers.invitations_router as invitations
    from services.keycloak_admin import KeycloakAdminError

    async def already_exists(email, password, name="", locale=None):
        raise KeycloakAdminError("account already exists")

    monkeypatch.setattr(invitations, "create_user", already_exists)
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            accept_invitation(
                AcceptIn(token="x" * 30, password="password-1234", lang="fr"),
                _accept_db(_valid_inv()),
            )
        )
    assert e.value.status_code == 409
    assert e.value.detail == "Un compte existe déjà avec cet e-mail."

    async def broken(email, password, name="", locale=None):
        raise KeycloakAdminError("keycloak user creation failed")

    monkeypatch.setattr(invitations, "create_user", broken)
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            accept_invitation(
                AcceptIn(token="x" * 30, password="password-1234", lang="es"),
                _accept_db(_valid_inv()),
            )
        )
    assert e.value.status_code == 502
    assert e.value.detail == "No se pudo crear la cuenta."
    assert "keycloak" not in e.value.detail.lower()


@pytest.mark.parametrize("locale,expected", [("es", {"locale": ["es"]}),
                                             ("en", {"locale": ["en"]}),
                                             ("fr", {"locale": ["fr"]}),
                                             ("de", None),
                                             ("zh-CN", None),
                                             (None, None)])
def test_create_user_sets_locale_attribute_only_for_realm_locales(
    monkeypatch, locale, expected
):
    # The locale attribute is what makes Keycloak send password-reset
    # e-mails in the user's language; only realm locales may be stored.
    import services.keycloak_admin as ka

    seen = {}

    class Resp:
        def __init__(self, code, payload=None, headers=None):
            self.status_code = code
            self._payload = payload or {}
            self.headers = headers or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, headers=None, json=None):
            if url.endswith("/token"):
                return Resp(200, {"access_token": "t"})
            seen["user_json"] = json
            return Resp(
                201,
                headers={"location": "http://kc/admin/realms/alcove/users/uid-1"},
            )

    monkeypatch.setattr(ka.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("OIDC_SERVER_URL", "http://kc")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_ID", "alcove-invites")
    monkeypatch.setenv("KEYCLOAK_ADMIN_CLIENT_SECRET", "test-only")
    uid = asyncio.run(ka.create_user("a@b.co", "password-123", "A B", locale=locale))
    assert uid == "uid-1"
    if expected is None:
        assert "attributes" not in seen["user_json"]
    else:
        assert seen["user_json"]["attributes"] == expected
