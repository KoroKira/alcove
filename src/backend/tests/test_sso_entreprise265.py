"""Static guards for enterprise SSO federation (issue #265).

The real proof is scripts/test-sso-entreprise-e2e.py, replayed against
throwaway Keycloak + OpenLDAP instances (25/25 checks on 2026-12-18):
OIDC brokering and LDAP federation, group -> admin role mapping,
invitation-only linking, registration staying closed. These tests keep
the shipped script and guide from silently regressing into an untested
promise (SAML/SCIM), a secret leak, or a reopened registration.
"""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "configure-keycloak-sso.sh"
E2E = REPO_ROOT / "scripts" / "test-sso-entreprise-e2e.py"
GUIDE = REPO_ROOT / "docs" / "SSO_ENTREPRISE.md"


def test_sso_script_and_guide_exist():
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK), "configure-keycloak-sso.sh must be executable"
    assert E2E.is_file()
    assert GUIDE.is_file()


def test_dry_run_is_the_default_and_apply_is_explicit():
    text = SCRIPT.read_text()
    assert "APPLY=false" in text
    assert "--apply" in text
    # Registration must stay closed: the script verifies and refuses.
    assert "registrationAllowed" in text


def test_secrets_are_never_printed():
    text = SCRIPT.read_text()
    for secret in ("SSO_OIDC_CLIENT_SECRET", "SSO_LDAP_BIND_CREDENTIAL",
                   "KEYCLOAK_ADMIN_PASSWORD"):
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("printf", "echo")):
                assert f"${secret}" not in line, f"{secret} printed: {line}"
    # Secrets are unset after use.
    assert "unset SSO_OIDC_CLIENT_SECRET" in text
    assert "unset SSO_LDAP_BIND_CREDENTIAL" in text


def test_invitation_only_uses_detect_existing_broker_user():
    # Disabling "Create User If Unique" alone also disables duplication
    # detection and invited users get refused instead of linked (proven
    # on the e2e instance); the detect-existing authenticator is required.
    text = SCRIPT.read_text()
    assert "idp-detect-existing-broker-user" in text
    assert "idp-create-user-if-unique" in text
    assert "DISABLED" in text


def test_group_to_admin_role_mapping_both_federations():
    text = SCRIPT.read_text()
    assert "oidc-role-idp-mapper" in text
    assert "group-ldap-mapper" in text
    # LDAP federation is read-only: Alcove never writes to the directory.
    assert '"READ_ONLY"' in text
    assert "syncRegistrations" in text


def test_guide_promises_only_tested_federations():
    guide = GUIDE.read_text()
    assert "SAML" in guide and "SCIM" in guide
    assert "non promis" in guide or "ne sont ni configurés ni promis" in guide
    # Client-infrastructure model, never a public SaaS.
    assert "jamais" in guide and "SaaS public" in guide
    # No compliance claim.
    for claim in ("conforme RGPD", "certifié Europe", "SecNumCloud compliant",
                  "NIS2 compliant"):
        assert claim not in guide


def test_e2e_refuses_non_loopback():
    text = E2E.read_text()
    assert "refusing non-loopback" in text
    assert "e2e" in text
