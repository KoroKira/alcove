#!/usr/bin/env python3
"""End-to-end proof for MFA (TOTP) + PKCE S256 (issue #257).

Runs against a THROWAWAY Keycloak on loopback only — never production.
It creates a disposable realm (name must contain "e2e"), a confidential
client and two users, then drives the real browser login forms:

  1. configure-keycloak-mfa.sh dry-run writes nothing; --apply enforces
     PKCE S256 on the client and enables the recovery-code form.
  2. An authorization request without a PKCE challenge is refused, and a
     code cannot be redeemed with a wrong verifier.
  3. A non-admin logs in with password only (MFA activable, not imposed).
  4. An admin under --enforce-admins cannot reach the callback before
     TOTP enrolment; a wrong code is refused; enrolment then login with
     OTP works, and the ID token carries the login nonce.
  5. Recovery codes can be generated and used as the second factor.
  6. Operator reset (delete OTP credential + re-impose CONFIGURE_TOTP)
     forces re-enrolment instead of opening a password-only path.

Usage (Keycloak 26.8.3 image, as in docker-compose.codicam.yml):

  docker run -d --name alcove-kc-e2e -p 127.0.0.1:18107:8080 \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=e2e-admin \
    -e KC_BOOTSTRAP_ADMIN_PASSWORD=e2e-admin-pass \
    quay.io/keycloak/keycloak:26.8.3 start-dev
  KC_E2E_URL=http://127.0.0.1:18107 KC_E2E_ADMIN=e2e-admin \
    KC_E2E_ADMIN_PASSWORD=e2e-admin-pass \
    python3 scripts/test-mfa-pkce-e2e.py
  docker rm -f alcove-kc-e2e

The realm is deleted at the end unless --keep is passed. TOTP codes are
never reused (otpPolicyCodeReusable=false), so the script waits for the
next 30 s period between OTP logins: expect up to ~90 s total.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.environ.get("KC_E2E_URL", "http://127.0.0.1:18107").rstrip("/")
ADMIN_USER = os.environ.get("KC_E2E_ADMIN", "e2e-admin")
ADMIN_PASSWORD = os.environ.get("KC_E2E_ADMIN_PASSWORD", "e2e-admin-pass")
REALM = os.environ.get("KC_E2E_REALM", "alcove-e2e257")
CLIENT = "alcove"
REDIRECT = "http://127.0.0.1:9/callback"
USER_PASSWORD = secrets.token_urlsafe(24)  # generated per run, never a literal fixture
KEEP = "--keep" in sys.argv
PROJECT_DIR = Path(__file__).resolve().parent.parent

if not re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?$", BASE):
    sys.exit(f"refusing non-loopback Keycloak URL: {BASE}")
if "e2e" not in REALM:
    sys.exit(f"refusing realm name without 'e2e': {REALM}")

CHECKS = []


def check(label, condition, detail=""):
    CHECKS.append((label, bool(condition)))
    print(f"{'PASS' if condition else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))
    if not condition:
        raise AssertionError(label)


# ---------------------------------------------------------------- admin API
def api(method, path, data=None, token=None, form=False):
    headers, body = {}, None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            text = response.read().decode()
            return response.status, (json.loads(text) if text else None), response.headers
    except urllib.error.HTTPError as error:
        text = error.read().decode()
        try:
            return error.code, json.loads(text), error.headers
        except json.JSONDecodeError:
            return error.code, text[:500], error.headers


# ------------------------------------------------------------- browser flows
class Browser:
    """Minimal form-driving browser. Keycloak marks its session cookies
    Secure even on loopback HTTP, which http.cookiejar then refuses to
    send back; capture and replay them manually (throwaway instance)."""

    def __init__(self):
        self.cookies = {}

    def request(self, url, data=None):
        headers = {}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        if body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        opener = urllib.request.build_opener(_NoRedirect)
        request = urllib.request.Request(url, data=body, headers=headers)
        try:
            response = opener.open(request, timeout=20)
            status, text, resp_headers = response.status, response.read().decode(errors="replace"), response.headers
        except urllib.error.HTTPError as error:
            status, text, resp_headers = error.code, error.read().decode(errors="replace"), error.headers
        for header in resp_headers.get_all("Set-Cookie") or []:
            pair = header.split(";", 1)[0]
            if "=" in pair:
                name, value = pair.split("=", 1)
                if value:
                    self.cookies[name.strip()] = value.strip()
        location = resp_headers.get("Location")
        # Follow Keycloak-internal redirects (required actions); stop at
        # the application callback so callers can assert on it.
        if status in (301, 302, 303) and location and location.startswith(BASE):
            return self.request(location)
        return status, text, location


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def form_action(html):
    match = re.search(r'<form[^>]+action="([^"]+)"', html)
    assert match, "no form in page: " + re.sub(r"<[^>]+>", " ", html)[:400]
    return match.group(1).replace("&amp;", "&")


def pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    return verifier, challenge


def auth_url(challenge=None, nonce="nonce-e2e"):
    params = {
        "client_id": CLIENT, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": "openid profile email", "state": "state-e2e", "nonce": nonce,
    }
    if challenge:
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
    return f"{BASE}/realms/{REALM}/protocol/openid-connect/auth?" + urllib.parse.urlencode(params)


def totp_code(secret_b32, offset_periods=0):
    key = base64.b32decode(secret_b32.replace(" ", "").upper())
    counter = int(time.time()) // 30 + offset_periods
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[start:start + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def wait_next_totp_period():
    time.sleep(30 - (time.time() % 30) + 1)


def login_until(browser, username):
    """Start a PKCE login, submit the password, return (verifier, status, html, location)."""
    verifier, challenge = pkce_pair()
    status, html, _ = browser.request(auth_url(challenge))
    assert status == 200 and "kc-form-login" in html, f"login form not shown ({status})"
    status, html, location = browser.request(
        form_action(html), {"username": username, "password": USER_PASSWORD, "credentialId": ""}
    )
    return verifier, status, html, location


def code_from(location):
    assert location and location.startswith(REDIRECT), f"no callback redirect: {location}"
    return urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["code"][0]


def exchange(code, verifier, client_secret):
    return api("POST", f"/realms/{REALM}/protocol/openid-connect/token", {
        "grant_type": "authorization_code", "client_id": CLIENT,
        "client_secret": client_secret, "code": code,
        "redirect_uri": REDIRECT, "code_verifier": verifier,
    }, form=True)


def hidden_fields(html):
    return dict(re.findall(
        r'<input[^>]+type="hidden"[^>]+name="([^"]+)"[^>]+value="([^"]*)"', html))


def enrol_totp(browser, html):
    """Complete a CONFIGURE_TOTP page; return (secret, status, html, location)."""
    if 'id="kc-totp-secret-key"' not in html:
        # QR mode first: the manual-entry page shows the base32 secret.
        manual = re.search(r'href="([^"]+)"[^>]*>\s*Unable to scan\?', html)
        assert manual, "manual TOTP setup link not found"
        _, html, _ = browser.request(manual.group(1).replace("&amp;", "&"))
    match = re.search(r'id="kc-totp-secret-key"[^>]*>([^<]+)<', html)
    assert match, "TOTP secret not on enrolment page"
    secret = match.group(1).strip()
    fields = {**hidden_fields(html), "userLabel": "e2e"}
    # Wrong code first: enrolment must refuse it and stay on the page.
    wrong = "000000" if totp_code(secret) != "000000" else "111111"
    status, wrong_html, location = browser.request(
        form_action(html), {**fields, "totp": wrong}
    )
    check("wrong TOTP code refused at enrolment", not (location or "").startswith(REDIRECT))
    fields = {**hidden_fields(wrong_html), "userLabel": "e2e"}
    status, html, location = browser.request(
        form_action(wrong_html), {**fields, "totp": totp_code(secret)}
    )
    return secret, status, html, location


def main():
    status, token_body, _ = api("POST", "/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli",
        "username": ADMIN_USER, "password": ADMIN_PASSWORD,
    }, form=True)
    assert status == 200, f"bootstrap admin login failed ({status})"
    token = token_body["access_token"]
    admin = f"/admin/realms/{REALM}"

    api("DELETE", admin, token=token)  # disposable realm from a previous run
    realm = json.loads((PROJECT_DIR / "deploy/keycloak/alcove-realm.json").read_text())
    realm.pop("_comment")
    realm.update({"realm": REALM, "sslRequired": "none"})
    status, _, _ = api("POST", "/admin/realms", realm, token)
    assert status == 201, f"realm creation failed ({status})"

    status, _, _ = api("POST", admin + "/clients", {
        "clientId": CLIENT, "enabled": True, "protocol": "openid-connect",
        "publicClient": False, "clientAuthenticatorType": "client-secret",
        "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
        "redirectUris": [REDIRECT], "webOrigins": [],
    }, token)
    assert status == 201
    _, clients, _ = api("GET", f"{admin}/clients?clientId={CLIENT}", token=token)
    client_uuid = clients[0]["id"]
    _, secret_body, _ = api("GET", f"{admin}/clients/{client_uuid}/client-secret", token=token)
    client_secret = secret_body["value"]

    def make_user(username):
        _, _, headers = api("POST", admin + "/users", {
            "username": username, "enabled": True, "email": f"{username}@example.org",
            "firstName": username, "lastName": "E2E", "emailVerified": True,
        }, token)
        user_id = headers["Location"].rsplit("/", 1)[1]
        api("PUT", f"{admin}/users/{user_id}/reset-password",
            {"type": "password", "value": USER_PASSWORD, "temporary": False}, token)
        return user_id

    admin_id, user_id = make_user("admin1"), make_user("user1")

    env_file = tempfile.NamedTemporaryFile("w", delete=False, suffix=".env")
    env_file.write(
        f"KEYCLOAK_ADMIN={ADMIN_USER}\nKEYCLOAK_ADMIN_PASSWORD={ADMIN_PASSWORD}\n"
        f"KEYCLOAK_LOCAL_URL={BASE}\nOIDC_REALM={REALM}\nOIDC_CLIENT_ID={CLIENT}\n"
    )
    env_file.close()

    def configure(*args):
        result = subprocess.run(
            [str(PROJECT_DIR / "scripts/configure-keycloak-mfa.sh"), *args],
            env={**os.environ, "ALCOVE_ENV_FILE": env_file.name},
            capture_output=True, text=True, timeout=120,
        )
        print(result.stdout, end="")
        assert result.returncode == 0, result.stderr
        return result.stdout

    print("== configure script: dry run ==")
    configure()
    _, clients, _ = api("GET", f"{admin}/clients?clientId={CLIENT}", token=token)
    check("dry run wrote nothing (PKCE not yet enforced)",
          "pkce.code.challenge.method" not in (clients[0].get("attributes") or {}))

    print("== configure script: apply ==")
    configure("--apply")
    _, clients, _ = api("GET", f"{admin}/clients?clientId={CLIENT}", token=token)
    check("client enforces PKCE S256",
          (clients[0].get("attributes") or {}).get("pkce.code.challenge.method") == "S256")

    # PKCE refusal: no challenge at all.
    browser = Browser()
    status, html, location = browser.request(auth_url(challenge=None))
    check("authorization without PKCE challenge refused",
          "kc-form-login" not in html
          and "error=invalid_request" in (location or "")
          and "code=" not in (location or "").replace("code_challenge", ""),
          f"HTTP {status}")

    # Non-admin: password only, then wrong-verifier exchange refused.
    verifier, status, html, location = login_until(Browser(), "user1")
    code = code_from(location)
    check("non-admin reaches callback with password only (MFA not imposed)", bool(code))
    status, body, _ = exchange(code, "wrong-verifier-" + "x" * 40, client_secret)
    check("code redemption with wrong PKCE verifier refused", status == 400, f"HTTP {status}")
    verifier, status, html, location = login_until(Browser(), "user1")
    status, body, _ = exchange(code_from(location), verifier, client_secret)
    check("code redemption with correct verifier succeeds", status == 200)

    # Impose MFA on admins.
    _, role, _ = api("GET", admin + "/roles/admin", token=token)
    api("POST", f"{admin}/users/{admin_id}/role-mappings/realm", [role], token)
    print("== configure script: enforce admins ==")
    configure("--apply", "--enforce-admins")

    browser = Browser()
    verifier, status, html, location = login_until(browser, "admin1")
    check("admin without MFA cannot reach callback (forced enrolment)",
          "kc-totp-settings-form" in html and not (location or "").startswith(REDIRECT))
    secret, status, html, location = enrol_totp(browser, html)
    code = code_from(location)
    status, body, _ = exchange(code, verifier, client_secret)
    check("admin login completes after TOTP enrolment", status == 200)
    id_claims = json.loads(base64.urlsafe_b64decode(
        body["id_token"].split(".")[1] + "=="))
    check("ID token carries the login nonce", id_claims.get("nonce") == "nonce-e2e")

    # Second login: OTP challenged, wrong code refused, right code accepted.
    wait_next_totp_period()
    browser = Browser()
    verifier, status, html, location = login_until(browser, "admin1")
    check("enrolled admin is challenged for OTP", 'name="otp"' in html)
    wrong = "000000" if totp_code(secret) != "000000" else "111111"
    status, html, location = browser.request(form_action(html), {"otp": wrong})
    check("wrong OTP refused at login", not (location or "").startswith(REDIRECT))
    status, html, location = browser.request(
        form_action(html), {"otp": totp_code(secret)})
    status, body, _ = exchange(code_from(location), verifier, client_secret)
    check("admin login with OTP succeeds", status == 200)

    # Recovery codes: assign the required action, generate at next login.
    _, user_json, _ = api("GET", f"{admin}/users/{admin_id}", token=token)
    user_json["requiredActions"] = ["CONFIGURE_RECOVERY_AUTHN_CODES"]
    api("PUT", f"{admin}/users/{admin_id}", user_json, token)
    wait_next_totp_period()
    browser = Browser()
    verifier, status, html, location = login_until(browser, "admin1")
    status, html, location = browser.request(
        form_action(html), {"otp": totp_code(secret)})
    generated = hidden_fields(html).get("generatedRecoveryAuthnCodes", "")
    recovery_codes = [
        "-".join(code[i:i + 4] for i in range(0, len(code), 4))
        for code in generated.split(",") if code
    ]
    check("recovery codes generated at login", len(recovery_codes) == 12,
          f"{len(recovery_codes)} codes")
    status, html, location = browser.request(
        form_action(html), {**hidden_fields(html), "userLabel": "e2e"})
    if not (location or "").startswith(REDIRECT):
        # Some themes ask for an explicit confirmation checkbox/button.
        fields = dict(re.findall(r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', html))
        status, html, location = browser.request(form_action(html), fields)
    check("login completes after recovery-code generation",
          (location or "").startswith(REDIRECT))

    # Login with a recovery code instead of OTP.
    browser = Browser()
    verifier, status, html, location = login_until(browser, "admin1")
    assert 'name="otp"' in html
    select_form = re.search(
        r'<form id="kc-select-try-another-way-form"[^>]+action="([^"]+)"', html)
    check("OTP page offers another way (recovery code)", bool(select_form))
    status, html, location = browser.request(
        select_form.group(1).replace("&amp;", "&"), hidden_fields(html))
    # Authenticator selection page: each choice is a bare form; its label
    # is the sibling markup right after it. Pick the recovery-code one.
    forms = list(re.finditer(r"<form[^>]*>.*?</form>", html, re.S))
    for index, match in enumerate(forms):
        following = html[match.end():forms[index + 1].start() if index + 1 < len(forms) else len(html)]
        if "recovery" in following.lower():
            action = re.search(r'action="([^"]+)"', match.group(0)).group(1)
            fields = dict(re.findall(
                r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', match.group(0)))
            status, html, location = browser.request(
                action.replace("&amp;", "&"), fields)
            break
    check("recovery-code form reachable", "recovery" in html.lower())
    field = re.search(r'<input[^>]+name="(recovery[^"]*)"', html)
    assert field, "recovery code input not found"
    status, html, location = browser.request(
        form_action(html), {field.group(1): recovery_codes[0]})
    status, body, _ = exchange(code_from(location), verifier, client_secret)
    check("admin login with recovery code succeeds", status == 200)

    # Operator reset must re-impose enrolment, not open password-only access.
    _, credentials, _ = api("GET", f"{admin}/users/{admin_id}/credentials", token=token)
    # Delete every second factor (OTP and recovery codes): leaving the
    # recovery codes alive would keep a valid factor on a lost device.
    for credential in credentials:
        if credential["type"] in ("otp", "recovery-authn-codes"):
            api("DELETE",
                f"{admin}/users/{admin_id}/credentials/{credential['id']}", token=token)
    print("== configure script: enforce after reset ==")
    configure("--apply", "--enforce-admins")
    browser = Browser()
    verifier, status, html, location = login_until(browser, "admin1")
    check("after operator reset, enrolment is forced again (no MFA bypass)",
          "kc-totp-settings-form" in html and not (location or "").startswith(REDIRECT))
    secret, status, html, location = enrol_totp(browser, html)
    status, body, _ = exchange(code_from(location), verifier, client_secret)
    check("re-enrolment after reset completes login", status == 200)

    print("== configure script: final report ==")
    output = configure()
    check("final report shows admin OTP present", "admin admin1: OTP credential present" in output)

    if not KEEP:
        api("DELETE", admin, token=token)
        print(f"realm {REALM} deleted")
    print(f"\n{sum(1 for _, ok in CHECKS if ok)}/{len(CHECKS)} checks passed")


if __name__ == "__main__":
    main()
