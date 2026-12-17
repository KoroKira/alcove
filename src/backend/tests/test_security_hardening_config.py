"""Static guards for the Keycloak / ingress hardening of issues #108/#111.

The production realm was created before scripts/setup.sh learned to enable
brute-force protection, and setup.sh preserves existing realms untouched —
so the desired settings now live as versioned JSON under deploy/keycloak/
and are applied by scripts/harden-keycloak-realm.sh. These tests keep that
source of truth from silently regressing (weakened thresholds, reopened
registration, secrets committed, hard-coded trusted-proxy IP returning).
"""
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
REALM_FILES = {
    "alcove": REPO_ROOT / "deploy" / "keycloak" / "alcove-realm.json",
    "master": REPO_ROOT / "deploy" / "keycloak" / "master-realm.json",
}


def load_realm(name):
    return json.loads(REALM_FILES[name].read_text())


def test_realm_files_exist_and_parse():
    for name, path in REALM_FILES.items():
        assert path.is_file(), f"missing desired realm settings for {name}"
        load_realm(name)


def test_registration_stays_closed_and_brute_force_on():
    for name in REALM_FILES:
        realm = load_realm(name)
        assert realm["registrationAllowed"] is False, name
        assert realm["bruteForceProtected"] is True, name
        # Temporary lockout only: permanent lockout lets anyone DoS the
        # operator account by failing logins on purpose.
        assert realm["permanentLockout"] is False, name
        assert realm["failureFactor"] <= 10, name
        assert realm["maxFailureWaitSeconds"] >= 300, name
        assert realm["sslRequired"] == "external", name


def test_password_policy_minimum_length():
    for name in REALM_FILES:
        policy = load_realm(name)["passwordPolicy"]
        match = re.search(r"length\((\d+)\)", policy)
        assert match, f"{name}: passwordPolicy has no length rule"
        assert int(match.group(1)) >= 12, name
        assert "notUsername" in policy, name


def test_login_events_logged_for_monitoring():
    for name in REALM_FILES:
        realm = load_realm(name)
        assert realm["eventsEnabled"] is True, name
        assert "jboss-logging" in realm["eventsListeners"], name
        assert realm["adminEventsEnabled"] is True, name
        # Admin event details can capture credential payloads; keep them off.
        assert realm["adminEventsDetailsEnabled"] is False, name


def test_realm_files_carry_no_secrets_or_users():
    forbidden = {"users", "clients", "smtpServer", "credentials", "secret"}
    for name in REALM_FILES:
        realm = load_realm(name)
        assert not (forbidden & realm.keys()), name
        text = REALM_FILES[name].read_text().lower()
        assert "password\"" not in text.replace("passwordpolicy", ""), name


def test_harden_script_is_dry_run_by_default_and_never_prints_password():
    script = (REPO_ROOT / "scripts" / "harden-keycloak-realm.sh").read_text()
    assert "--apply" in script
    assert "dry run" in script.lower()
    # The admin password may only be sent to Keycloak, never echoed.
    for line in script.splitlines():
        if "KEYCLOAK_ADMIN_PASSWORD" in line:
            assert "printf" not in line and "echo" not in line, line


def test_setup_sh_uses_versioned_realm_settings():
    setup = (REPO_ROOT / "scripts" / "setup.sh").read_text()
    assert "deploy/keycloak/alcove-realm.json" in setup
    assert "harden-keycloak-realm.sh" in setup


def test_demo_proxy_trusted_ip_is_configurable_not_hardcoded():
    template = REPO_ROOT / "deploy" / "demo" / "default.conf.template"
    assert template.is_file()
    text = template.read_text()
    assert "set_real_ip_from ${DEMO_TRUSTED_PROXY_CIDR};" in text
    assert not re.search(r"set_real_ip_from\s+\d+\.\d+\.\d+\.\d+", text)
    compose = (REPO_ROOT / "docker-compose.demo.yml").read_text()
    assert "DEMO_TRUSTED_PROXY_CIDR" in compose
    assert "/etc/nginx/templates/default.conf.template" in compose
    # envsubst must not eat nginx $variables.
    assert "NGINX_ENVSUBST_FILTER" in compose


def test_admin_private_override_is_opt_in():
    override = (REPO_ROOT / "docker-compose.codicam-admin-private.yml").read_text()
    assert "KC_HOSTNAME_ADMIN" in override
    assert "KEYCLOAK_ADMIN_HOSTNAME:?" in override
    # The production compose must not silently enable it.
    prod = (REPO_ROOT / "docker-compose.codicam.yml").read_text()
    assert "KC_HOSTNAME_ADMIN" not in prod


def test_landing_csp_connect_src_allows_self_and_app():
    # Regression guard: PR #222 shipped `connect-src .self. ...` (dots
    # instead of quotes), which silently drops same-origin fetch on the
    # landing. Every CSP header in the landing nginx config must allow
    # 'self' plus the app origin the invitation form posts to.
    conf = REPO_ROOT / "deploy" / "landing" / "default.conf"
    text = conf.read_text()
    assert ".self." not in text
    policies = re.findall(r'Content-Security-Policy "([^"]+)"', text)
    assert policies, "landing config carries no CSP header"
    for policy in policies:
        directives = {
            part.strip().split()[0]: part.strip().split()[1:]
            for part in policy.split(";")
            if part.strip()
        }
        connect_src = directives.get("connect-src", [])
        assert "'self'" in connect_src, policy
        assert "https://app-alcove.codicam.fr" in connect_src, policy
    # Same typo class (dot-quoted CSP keywords) anywhere in deploy configs.
    for path in (REPO_ROOT / "deploy").rglob("*"):
        if path.is_file() and path.suffix in {".conf", ".template"}:
            assert not re.search(
                r"\.(?:self|none|unsafe-inline|unsafe-eval)\.",
                path.read_text(errors="ignore"),
            ), path


def test_otp_policy_is_versioned_in_both_realms():
    # Issue #257: TOTP must be activable on a fresh install without console
    # archaeology; the policy scalars ride in the versioned realm files.
    for name in REALM_FILES:
        realm = load_realm(name)
        assert realm["otpPolicyType"] == "totp", name
        assert realm["otpPolicyAlgorithm"] == "HmacSHA1", name
        assert realm["otpPolicyDigits"] == 6, name
        assert realm["otpPolicyPeriod"] == 30, name
        # A code must not be replayable inside its validity window.
        assert realm["otpPolicyCodeReusable"] is False, name


def test_setup_sh_creates_client_with_pkce_s256_enforced():
    setup = (REPO_ROOT / "scripts" / "setup.sh").read_text()
    assert '"pkce.code.challenge.method":"S256"' in setup


def test_mfa_script_is_dry_run_by_default_and_never_prints_password():
    script_path = REPO_ROOT / "scripts" / "configure-keycloak-mfa.sh"
    assert script_path.is_file()
    script = script_path.read_text()
    assert "--apply" in script
    assert "dry run" in script.lower()
    # Enforcing enrolment on admins is a separate, explicit step: applying
    # the configuration must never lock an operator out by itself.
    assert "--enforce-admins requires --apply" in script
    for line in script.splitlines():
        if "KEYCLOAK_ADMIN_PASSWORD" in line:
            assert "printf" not in line and "echo" not in line, line
    # The script must never delete a credential: factor reset is a manual,
    # identity-checked operator procedure (docs/MFA_PKCE.md).
    assert "-X DELETE" not in script and "api DELETE" not in script
