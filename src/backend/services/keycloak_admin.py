"""Minimal Keycloak Admin API client for invite acceptance.

Uses a dedicated confidential client with service account limited to
realm-management/manage-users plus the built-in kc-admin-api client scope
(required since Keycloak 26.8.2, which enforces an Admin API audience
check). No bootstrap admin password in the app.
"""
import os
import httpx

class KeycloakAdminError(Exception):
    pass

class KeycloakAdminNotConfigured(KeycloakAdminError):
    pass

# Realm locales (deploy/keycloak/alcove-realm.json supportedLocales). The
# Keycloak user ``locale`` attribute drives the language of upstream
# e-mails (password reset) and of the login page for that user, so it is
# only ever set to a locale the realm actually serves.
SUPPORTED_LOCALES = frozenset({"fr", "en", "es"})

def _config():
    base = os.getenv("OIDC_INTERNAL_URL") or os.getenv("OIDC_SERVER_URL")
    realm = os.getenv("OIDC_REALM", "alcove")
    client_id = os.getenv("KEYCLOAK_ADMIN_CLIENT_ID", "")
    secret = os.getenv("KEYCLOAK_ADMIN_CLIENT_SECRET", "")
    if not base or not client_id or not secret:
        raise KeycloakAdminNotConfigured("invitation service not configured")
    return base.rstrip("/"), realm, client_id, secret

async def create_user(
    email: str, password: str, name: str = "", locale: str = None
) -> str:
    """Create the invited user; ``locale`` (fr/en/es) is stored as the
    Keycloak ``locale`` user attribute in the same Admin API call, so
    password-reset e-mails go out in the invitee's language. No extra
    request, no migration: existing users are untouched and keep the
    realm default (fr) until they set a locale themselves. An
    unsupported/absent locale simply omits the attribute."""
    base, realm, client_id, secret = _config()
    first, _, last = (name or "").strip().partition(" ")
    async with httpx.AsyncClient(timeout=15) as client:
        token_res = await client.post(
            f"{base}/realms/{realm}/protocol/openid-connect/token",
            data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret, "scope": "kc-admin-api"},
        )
        if token_res.status_code != 200:
            raise KeycloakAdminError("keycloak admin authentication failed")
        token = token_res.json().get("access_token")
        payload = {
            "username": email,
            "email": email,
            "firstName": first or email.split("@")[0],
            "lastName": last or "-",
            "enabled": True,
            "emailVerified": True,
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }
        if locale in SUPPORTED_LOCALES:
            payload["attributes"] = {"locale": [locale]}
        res = await client.post(
            f"{base}/admin/realms/{realm}/users",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
        if res.status_code == 409:
            raise KeycloakAdminError("account already exists")
        if res.status_code not in (200, 201):
            raise KeycloakAdminError("keycloak user creation failed")
        location = res.headers.get("location", "")
        return location.rstrip("/").rsplit("/", 1)[-1] if location else ""


async def delete_user(keycloak_user_id: str) -> None:
    """Delete the identity itself (issue #259).

    Raises KeycloakAdminNotConfigured when the admin client is not set
    up (dev/self-managed without it) so the caller can bound that case
    explicitly instead of pretending the identity is gone. A 404 means
    the identity is already gone: that is success for erasure.
    """
    base, realm, client_id, secret = _config()
    async with httpx.AsyncClient(timeout=15) as client:
        token_res = await client.post(
            f"{base}/realms/{realm}/protocol/openid-connect/token",
            data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret, "scope": "kc-admin-api"},
        )
        if token_res.status_code != 200:
            raise KeycloakAdminError("keycloak admin authentication failed")
        token = token_res.json().get("access_token", "")
        res = await client.delete(
            f"{base}/admin/realms/{realm}/users/{keycloak_user_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if res.status_code not in (200, 204, 404):
            raise KeycloakAdminError("keycloak user deletion failed")
