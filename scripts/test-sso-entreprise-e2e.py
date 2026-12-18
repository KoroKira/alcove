#!/usr/bin/env python3
"""End-to-end proof for enterprise SSO federation (issue #265).

Runs against THROWAWAY Keycloak + OpenLDAP instances on loopback only —
never production. It creates disposable realms (names must contain "e2e")
on two separate Keycloak servers — one plays the client's Alcove realm
(broker), the other the enterprise OIDC identity provider — plus a seeded
LDAP directory, then drives the real browser login forms:

  1. scripts/configure-keycloak-sso.sh dry-run writes nothing; --apply
     creates the OIDC identity provider + group->admin mapper and the
     read-only LDAP federation + group mapper, and syncs the directory.
     A second --apply is idempotent (no CHANGE lines). No secret ever
     appears in the script output.
  2. OIDC: a user in the IdP group `alcove-admins` signs in through
     brokering and the Alcove token carries realm role `admin`; a user
     outside the group signs in without it. Public registration stays
     closed throughout.
  3. LDAP: a directory user in `alcove-admins` signs in with the LDAP
     password and gets `admin`; a plain directory user does not; a user
     outside the scoped usersDn subtree is refused.
  4. Invitation-only mode: an unknown federated user is refused and no
     account is created; a pre-provisioned (invited) account links on
     first SSO login and then signs in directly.

Usage (Keycloak 26.8.3 image, as in docker-compose.codicam.yml; host
networking so the broker can reach the IdP issuer on loopback, exactly
like it reaches a real enterprise IdP over HTTPS):

  docker run -d --name alcove-sso265-kc --network host \\
    -e KC_HTTP_PORT=18108 -e KC_BOOTSTRAP_ADMIN_USERNAME=e2e-admin \\
    -e KC_BOOTSTRAP_ADMIN_PASSWORD=<throwaway> \\
    quay.io/keycloak/keycloak:26.8.3 start-dev
  docker run -d --name alcove-sso265-idp --network host \\
    -e KC_HTTP_PORT=18109 -e KC_BOOTSTRAP_ADMIN_USERNAME=e2e-admin \\
    -e KC_BOOTSTRAP_ADMIN_PASSWORD=<throwaway> \\
    quay.io/keycloak/keycloak:26.8.3 start-dev
  docker run -d --name alcove-sso265-ldap -p 127.0.0.1:1389:389 \\
    -e LDAP_ORGANISATION=Example -e LDAP_DOMAIN=example.org \\
    -e LDAP_ADMIN_PASSWORD=<throwaway> osixia/openldap:1.5.0
  KC_E2E_ADMIN=e2e-admin KC_E2E_ADMIN_PASSWORD=<throwaway> \\
  SSO_E2E_LDAP_ADMIN_PASSWORD=<throwaway> \\
    python3 scripts/test-sso-entreprise-e2e.py
  docker rm -f alcove-sso265-kc alcove-sso265-idp alcove-sso265-ldap

Realms and LDAP entries are deleted at the end unless --keep is passed.
All user passwords and client secrets are generated per run.
"""
import base64
import hashlib
import html.parser
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

KC = os.environ.get("SSO_E2E_KC_URL", "http://127.0.0.1:18108").rstrip("/")
IDP = os.environ.get("SSO_E2E_IDP_URL", "http://127.0.0.1:18109").rstrip("/")
ADMIN_USER = os.environ.get("KC_E2E_ADMIN", "e2e-admin")
ADMIN_PASSWORD = os.environ.get("KC_E2E_ADMIN_PASSWORD", "")
LDAP_URL = os.environ.get("SSO_E2E_LDAP_URL", "ldap://127.0.0.1:1389")
LDAP_BIND_DN = os.environ.get("SSO_E2E_LDAP_BIND_DN", "cn=admin,dc=example,dc=org")
LDAP_BIND_PASSWORD = os.environ.get("SSO_E2E_LDAP_ADMIN_PASSWORD", "")
LDAP_CONTAINER = os.environ.get("SSO_E2E_LDAP_CONTAINER", "alcove-sso265-ldap")
BROKER_REALM = "alcove-e2e265"
IDP_REALM = "entreprise-e2e265"
REDIRECT = "http://127.0.0.1:9/callback"
USER_PASSWORD = secrets.token_urlsafe(18)
BROKER_CLIENT_SECRET = secrets.token_urlsafe(24)
IDP_CLIENT_SECRET = secrets.token_urlsafe(24)
KEEP = "--keep" in sys.argv
PROJECT_DIR = Path(__file__).resolve().parent.parent

for label, url in (("Keycloak", KC), ("IdP", IDP)):
    if not re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?$", url):
        sys.exit(f"refusing non-loopback {label} URL: {url}")
if not ADMIN_PASSWORD or not LDAP_BIND_PASSWORD:
    sys.exit("set KC_E2E_ADMIN_PASSWORD and SSO_E2E_LDAP_ADMIN_PASSWORD (throwaway values)")

CHECKS = []


def check(label, condition, detail=""):
    CHECKS.append((label, bool(condition)))
    print(f"{'PASS' if condition else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))
    if not condition:
        raise AssertionError(label)


# ---------------------------------------------------------------- admin API
def api(base, method, path, data=None, token=None, form=False):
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
    request = urllib.request.Request(base + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode()
            return response.status, (json.loads(text) if text else None), response.headers
    except urllib.error.HTTPError as error:
        text = error.read().decode()
        try:
            return error.code, json.loads(text), error.headers
        except json.JSONDecodeError:
            return error.code, text[:1000], error.headers


def admin_token(base):
    status, payload, _ = api(base, "POST", "/realms/master/protocol/openid-connect/token",
                             {"grant_type": "password", "client_id": "admin-cli",
                              "username": ADMIN_USER, "password": ADMIN_PASSWORD}, form=True)
    assert status == 200, f"admin token on {base}: {status} {payload}"
    return payload["access_token"]


KC_TOKEN = admin_token(KC)
IDP_TOKEN = admin_token(IDP)


def kc(method, path, data=None):
    return api(KC, method, f"/admin/realms/{BROKER_REALM}{path}", data, KC_TOKEN)


def idp(method, path, data=None):
    return api(IDP, method, f"/admin/realms/{IDP_REALM}{path}", data, IDP_TOKEN)


def fresh_realm(base, token, name):
    api(base, "DELETE", f"/admin/realms/{name}", token=token)  # e2e realm only
    status, payload, _ = api(base, "POST", "/admin/realms",
                             {"realm": name, "enabled": True,
                              "registrationAllowed": False, "sslRequired": "none",
                              "loginWithEmailAllowed": True}, token)
    assert status == 201, f"create realm {name}: {status} {payload}"


def create_user(call, username, email, first, last):
    status, _, headers = call("POST", "/users",
                              {"username": username, "email": email, "enabled": True,
                               "emailVerified": True, "firstName": first, "lastName": last,
                               "credentials": [{"type": "password", "value": USER_PASSWORD,
                                                "temporary": False}]})
    assert status == 201, f"create user {username}: {status}"
    return headers["Location"].rsplit("/", 1)[-1]


# ---------------------------------------------------------------- LDAP seed
LDAP_ENTRIES = [
    ("ou=people,dc=example,dc=org", "organizationalUnit", {"ou": "people"}),
    ("ou=groups,dc=example,dc=org", "organizationalUnit", {"ou": "groups"}),
    ("ou=externes,dc=example,dc=org", "organizationalUnit", {"ou": "externes"}),
]
for uid, ou, first, last in (("eve.ldap", "people", "Eve", "Ldap"),
                             ("frank.ldap", "people", "Frank", "Ldap"),
                             ("grace.outside", "externes", "Grace", "Outside")):
    LDAP_ENTRIES.append((
        f"uid={uid},ou={ou},dc=example,dc=org", "inetOrgPerson",
        {"uid": uid, "cn": f"{first} {last}", "sn": last, "givenName": first,
         "mail": f"{uid}@example.org", "userPassword": USER_PASSWORD}))
LDAP_ENTRIES.append((
    "cn=alcove-admins,ou=groups,dc=example,dc=org", "groupOfNames",
    {"cn": "alcove-admins", "member": "uid=eve.ldap,ou=people,dc=example,dc=org"}))


def ldap_tool(tool, stdin_text):
    env = dict(os.environ, SSO_E2E_LDAP_PW=LDAP_BIND_PASSWORD)
    result = subprocess.run(
        ["docker", "exec", "-i", "-e", "SSO_E2E_LDAP_PW", LDAP_CONTAINER, "sh", "-c",
         f'{tool} -x -H ldap://127.0.0.1 -D "{LDAP_BIND_DN}" -w "$SSO_E2E_LDAP_PW" -c'],
        input=stdin_text, capture_output=True, text=True, env=env, timeout=60)
    return result


def seed_ldap():
    cleanup_ldap()  # leftovers from a failed/--keep run carry an old password
    ldif = ""
    for dn, object_class, attrs in LDAP_ENTRIES:
        ldif += f"dn: {dn}\nobjectClass: {object_class}\n"
        if object_class == "inetOrgPerson":
            ldif += "objectClass: organizationalPerson\nobjectClass: person\n"
        for key, value in attrs.items():
            ldif += f"{key}: {value}\n"
        ldif += "\n"
    result = ldap_tool("ldapadd", ldif)
    # -c continues past "already exists" on re-runs; a fresh container adds all.
    assert "adding new entry" in result.stdout or "Already exists" in result.stderr, \
        f"ldapadd failed: {result.stdout[-500:]} {result.stderr[-500:]}"


def cleanup_ldap():
    dns = "\n".join(dn for dn, _, _ in reversed(LDAP_ENTRIES)) + "\n"
    ldap_tool("ldapdelete", dns)


# ------------------------------------------------------------- browser flow
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class FormParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.links = []
        self._form = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self._form = {"action": attrs.get("action", ""), "inputs": {}}
            self.forms.append(self._form)
        elif tag in ("input", "button") and self._form is not None and attrs.get("name"):
            self._form["inputs"][attrs["name"]] = attrs.get("value", "")
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])


class Browser:
    """Minimal form-driving browser. Keycloak marks its session cookies
    Secure even on loopback HTTP, which http.cookiejar then refuses to
    send back; capture and replay them manually (throwaway instance)."""

    def __init__(self):
        # (name, path) -> value: broker and IdP share the loopback host
        # (cookies ignore ports) but use different realm paths, and both
        # set AUTH_SESSION_ID. A name-only jar would clobber the broker
        # session with the IdP one (cookie_not_found at the endpoint).
        self.cookies = {}

    def request(self, url, data=None):
        headers = {}
        path = urllib.parse.urlparse(url).path
        jar = [f"{name}={value}" for (name, cookie_path), value in self.cookies.items()
               if path.startswith(cookie_path)]
        if jar:
            headers["Cookie"] = "; ".join(jar)
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        if body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        opener = urllib.request.build_opener(_NoRedirect)
        request = urllib.request.Request(url, data=body, headers=headers)
        try:
            with opener.open(request, timeout=30) as response:
                status, text, resp_headers = response.status, response.read().decode(), response.headers
        except urllib.error.HTTPError as error:
            status, text, resp_headers = error.code, error.read().decode(), error.headers
        for cookie in resp_headers.get_all("Set-Cookie") or []:
            parts = [part.strip() for part in cookie.split(";")]
            if "=" in parts[0]:
                name, value = parts[0].split("=", 1)
                cookie_path = next((part[5:] for part in parts[1:]
                                    if part.lower().startswith("path=")), "/")
                self.cookies[(name.strip(), cookie_path)] = value.strip()
        return status, text, resp_headers.get("Location", "")


def login(username, via):
    """Drive one Alcove login. via='oidc' clicks the enterprise IdP button,
    via='ldap' fills the broker username/password form. Returns
    (claims_or_None, error_text, nonce)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    nonce = secrets.token_urlsafe(16)
    params = {"client_id": "alcove", "response_type": "code",
              "scope": "openid profile email", "redirect_uri": REDIRECT,
              "state": secrets.token_urlsafe(8), "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    url = f"{KC}/realms/{BROKER_REALM}/protocol/openid-connect/auth?" + urllib.parse.urlencode(params)
    browser = Browser()
    data = None
    for _ in range(25):
        status, text, location = browser.request(url, data)
        data = None
        if os.environ.get("SSO_E2E_DEBUG"):
            title = re.search(r"<title>(.*?)</title>", text, re.S)
            print(f"  [debug] {status} {url[:130]} -> {location[:80]} "
                  f"title={title.group(1).strip() if title else ''!r}", file=sys.stderr)
            if status >= 400:
                alerts = re.findall(r'class="[^"]*alert[^"]*"[^>]*>(.*?)</div>', text, re.S)
                print(f"  [debug] alerts: {[re.sub(r'<[^>]+>', ' ', a).strip()[:200] for a in alerts]}",
                      file=sys.stderr)
        if location.startswith(REDIRECT):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
            assert "code" in query, f"callback without code: {location}"
            status, payload, _ = api(
                KC, "POST", f"/realms/{BROKER_REALM}/protocol/openid-connect/token",
                {"grant_type": "authorization_code", "code": query["code"][0],
                 "redirect_uri": REDIRECT, "client_id": "alcove",
                 "client_secret": BROKER_CLIENT_SECRET, "code_verifier": verifier},
                form=True)
            assert status == 200, f"code exchange: {status} {payload}"
            # Alcove reads realm_access from the ACCESS token
            # (dependencies.UserSession decodes it); nonce/iss live in
            # the ID token. Check both, like the application does.
            def decode(jwt):
                return json.loads(base64.urlsafe_b64decode(jwt.split(".")[1] + "=="))
            claims = decode(payload["access_token"])
            id_claims = decode(payload["id_token"])
            claims["nonce"] = id_claims.get("nonce")
            claims["iss"] = id_claims.get("iss")
            return claims, "", nonce
        if location:
            url = urllib.parse.urljoin(url, location)
            continue
        parser = FormParser()
        parser.feed(text)
        if os.environ.get("SSO_E2E_DEBUG"):
            print(f"  [debug] forms: {[(f['action'][-60:], sorted(f['inputs'])) for f in parser.forms]}",
                  file=sys.stderr)
        idp_link = next((h for h in parser.links if "/broker/entreprise/login" in h), None)
        if via == "oidc" and idp_link and IDP not in url:
            url = urllib.parse.urljoin(url, idp_link)
            continue
        acted = False
        for form in parser.forms:
            inputs = dict(form["inputs"])
            if "username" in inputs and "password" in inputs:
                inputs["username"] = username
                inputs["password"] = USER_PASSWORD
            elif "email" in inputs and ("firstName" in inputs or "lastName" in inputs):
                pass  # review-profile form: submit prefilled values as-is
            elif any("confirm" in name.lower() for name in inputs) or "confirm" in form["action"] \
                    or "submitAction" in inputs:
                pass  # confirm-link form: submit as-is
            elif not inputs and "first-broker-login" in url:
                pass  # confirm-link form has buttons only, no inputs
            else:
                continue
            url = urllib.parse.urljoin(url, form["action"]) if form["action"] else url
            data = inputs
            acted = True
            break
        if not acted:
            return None, re.sub(r"<[^>]+>", " ", text), nonce
    return None, "too many steps", nonce


def roles_of(claims):
    return claims.get("realm_access", {}).get("roles", [])


# ------------------------------------------------------------------- setup
def setup():
    fresh_realm(KC, KC_TOKEN, BROKER_REALM)
    fresh_realm(IDP, IDP_TOKEN, IDP_REALM)
    status, _, _ = kc("POST", "/clients",
                      {"clientId": "alcove", "enabled": True, "protocol": "openid-connect",
                       "publicClient": False, "secret": BROKER_CLIENT_SECRET,
                       "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
                       "redirectUris": [REDIRECT], "webOrigins": [],
                       "attributes": {"pkce.code.challenge.method": "S256"}})
    assert status == 201, f"broker client: {status}"

    status, _, headers = idp("POST", "/groups", {"name": "alcove-admins"})
    assert status == 201, f"idp group: {status}"
    admin_group_id = headers["Location"].rsplit("/", 1)[-1]
    alice = create_user(idp, "alice.admin", "alice.admin@example.org", "Alice", "Admin")
    create_user(idp, "bob.user", "bob.user@example.org", "Bob", "User")
    create_user(idp, "carol.invite", "carol.invite@example.org", "Carol", "Invite")
    create_user(idp, "dave.inconnu", "dave.inconnu@example.org", "Dave", "Inconnu")
    status, _, _ = idp("PUT", f"/users/{alice}/groups/{admin_group_id}")
    assert status == 204, f"alice in admin group: {status}"

    status, _, headers = idp("POST", "/clients",
                             {"clientId": "alcove-broker", "enabled": True,
                              "protocol": "openid-connect", "publicClient": False,
                              "secret": IDP_CLIENT_SECRET, "standardFlowEnabled": True,
                              "directAccessGrantsEnabled": False,
                              "redirectUris": [f"{KC}/realms/{BROKER_REALM}/broker/entreprise/endpoint"]})
    assert status == 201, f"idp client: {status}"
    idp_client_uuid = headers["Location"].rsplit("/", 1)[-1]
    status, payload, _ = idp("POST", f"/clients/{idp_client_uuid}/protocol-mappers/models",
                             {"name": "groups", "protocol": "openid-connect",
                              "protocolMapper": "oidc-group-membership-mapper",
                              "config": {"claim.name": "groups", "full.path": "false",
                                         "id.token.claim": "true", "access.token.claim": "true",
                                         "userinfo.token.claim": "true"}})
    assert status == 201, f"groups mapper: {status} {payload}"
    seed_ldap()


def run_configure(*args):
    env_file = tempfile.NamedTemporaryFile("w", delete=False, suffix=".env")
    os.chmod(env_file.name, 0o600)
    env_file.write("\n".join([
        f"KEYCLOAK_ADMIN={ADMIN_USER}",
        f"KEYCLOAK_ADMIN_PASSWORD={ADMIN_PASSWORD}",
        f"KEYCLOAK_LOCAL_URL={KC}",
        f"OIDC_REALM={BROKER_REALM}",
        f"SSO_OIDC_ISSUER={IDP}/realms/{IDP_REALM}",
        "SSO_OIDC_CLIENT_ID=alcove-broker",
        f"SSO_OIDC_CLIENT_SECRET={IDP_CLIENT_SECRET}",
        # Enterprise directory emails are authoritative; without trustEmail
        # Keycloak will not match a federated login to an invited account.
        "SSO_OIDC_TRUST_EMAIL=true",
        f"SSO_LDAP_URL={LDAP_URL}",
        f"SSO_LDAP_BIND_DN={LDAP_BIND_DN}",
        f"SSO_LDAP_BIND_CREDENTIAL={LDAP_BIND_PASSWORD}",
        "SSO_LDAP_USERS_DN=ou=people,dc=example,dc=org",
        "SSO_LDAP_GROUPS_DN=ou=groups,dc=example,dc=org",
        ""]))
    env_file.close()
    try:
        env = dict(os.environ, ALCOVE_ENV_FILE=env_file.name)
        result = subprocess.run(
            ["bash", str(PROJECT_DIR / "scripts" / "configure-keycloak-sso.sh"), *args],
            capture_output=True, text=True, env=env, timeout=300)
    finally:
        os.unlink(env_file.name)
    output = result.stdout + result.stderr
    for secret in (ADMIN_PASSWORD, LDAP_BIND_PASSWORD, IDP_CLIENT_SECRET, USER_PASSWORD):
        assert secret not in output, "configure script leaked a secret in its output"
    assert result.returncode == 0, f"configure {args} failed:\n{output}"
    return output


def broker_user(username):
    status, payload, _ = kc("GET", f"/users?username={urllib.parse.quote(username)}&exact=true")
    assert status == 200
    return payload[0] if payload else None


def main():
    setup()
    try:
        # 1. Dry run writes nothing, apply creates, second apply idempotent.
        out = run_configure("--oidc", "--ldap")
        check("dry-run reports pending changes", "CHANGE" in out and "dry run" in out)
        status, _, _ = kc("GET", "/identity-provider/instances/entreprise")
        check("dry-run created no identity provider", status == 404)
        status, payload, _ = kc("GET", "/components?type=org.keycloak.storage.UserStorageProvider")
        check("dry-run created no LDAP federation",
              all(c.get("providerId") != "ldap" for c in payload))

        out = run_configure("--oidc", "--ldap", "--apply")
        check("apply created OIDC brokering + LDAP federation", "applied" in out)
        check("LDAP sync reported no failures", '"failed":0' in out, out.strip().splitlines()[-3])
        out = run_configure("--oidc", "--ldap", "--apply")
        check("second apply is idempotent (no CHANGE)", "CHANGE" not in out,
              "; ".join(line.strip() for line in out.splitlines() if "CHANGE" in line))

        status, realm, _ = kc("GET", "")
        check("registration stays closed after federation",
              realm.get("registrationAllowed") is False)
        browser = Browser()
        status, text, _ = browser.request(
            f"{KC}/realms/{BROKER_REALM}/protocol/openid-connect/registrations"
            f"?client_id=alcove&response_type=code&scope=openid&redirect_uri={REDIRECT}")
        check("public registration endpoint refuses",
              status != 200 or "not allowed" in text.lower() or "disabled" in text.lower(),
              f"HTTP {status}")

        # 2. OIDC brokering: group -> admin, plain user -> no admin.
        claims, error, nonce = login("alice.admin", via="oidc")
        check("OIDC admin-group user signs in via brokering", claims is not None, error[:200])
        check("OIDC token carries realm role admin", "admin" in roles_of(claims), str(roles_of(claims)))
        check("OIDC token nonce + issuer are the broker realm's",
              claims.get("nonce") == nonce
              and claims.get("iss", "").endswith(f"/realms/{BROKER_REALM}"))
        claims, error, _ = login("bob.user", via="oidc")
        check("OIDC plain user signs in via brokering", claims is not None, error[:200])
        check("OIDC plain user has no admin role", "admin" not in roles_of(claims))

        # 3. LDAP federation: group -> admin, plain -> no, outside scope refused.
        claims, error, _ = login("eve.ldap", via="ldap")
        check("LDAP admin-group user signs in with directory password",
              claims is not None, error[:200])
        check("LDAP token carries realm role admin", "admin" in roles_of(claims), str(roles_of(claims)))
        claims, error, _ = login("frank.ldap", via="ldap")
        check("LDAP plain user signs in", claims is not None, error[:200])
        check("LDAP plain user has no admin role", "admin" not in roles_of(claims))
        claims, error, _ = login("grace.outside", via="ldap")
        check("LDAP user outside usersDn subtree is refused", claims is None)

        # 4. Invitation-only: unknown refused (no account), invited links.
        out = run_configure("--oidc", "--invitation-only", "--apply")
        check("invitation-only mode applied", "invitation-only" in out)
        claims, error, _ = login("dave.inconnu", via="oidc")
        check("unknown federated user refused in invitation-only mode", claims is None,
              error[:200])
        check("no account created for the refused user",
              broker_user("dave.inconnu") is None)
        create_user(kc, "carol.invite", "carol.invite@example.org", "Carol", "Invite")
        claims, error, _ = login("carol.invite", via="oidc")
        check("invited account links on first SSO login", claims is not None, error[:200])
        check("linked invited user has no admin role", "admin" not in roles_of(claims))
        claims, error, _ = login("carol.invite", via="oidc")
        check("linked account then signs in directly via SSO", claims is not None, error[:200])

        out = run_configure("--oidc", "--auto-provision", "--apply")
        check("back to auto-provision mode applied", "auto-provision" in out)
    finally:
        if not KEEP:
            api(KC, "DELETE", f"/admin/realms/{BROKER_REALM}", token=KC_TOKEN)
            api(IDP, "DELETE", f"/admin/realms/{IDP_REALM}", token=IDP_TOKEN)
            cleanup_ldap()
    failed = [label for label, ok in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
