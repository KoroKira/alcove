"""Static guard: Keycloak login theme (direction C) wiring stays coherent.

The theme is CSS + French message overrides on top of keycloak.v2, mounted
read-only into the Keycloak container, and selected by the versioned realm
settings. These checks pin that triangle so a compose or realm edit cannot
silently revert the login page to the default blue English one.
"""
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
THEME = REPO_ROOT / "deploy" / "keycloak" / "themes" / "alcove" / "login"
MOUNT = "./deploy/keycloak/themes/alcove:/opt/keycloak/themes/alcove:ro"


def test_theme_files_exist():
    for rel in (
        "theme.properties",
        "resources/css/alcove.css",
        "resources/img/arch.svg",
        "resources/img/favicon.ico",
        "messages/messages_fr.properties",
    ):
        assert (THEME / rel).is_file(), rel


def test_theme_properties_parent_and_light():
    props = (THEME / "theme.properties").read_text()
    assert "parent=keycloak.v2" in props
    assert "styles=css/styles.css css/alcove.css" in props
    assert "darkMode=false" in props


def test_no_template_copied():
    # Upstream markup/behaviour must stay untouched: no .ftl overrides.
    assert not list(THEME.rglob("*.ftl"))


def test_css_brand_and_accessibility_basics():
    css = (THEME / "resources" / "css" / "alcove.css").read_text()
    assert "#534ab7" in css.lower()
    assert "linear-gradient" not in css
    assert "radial-gradient" not in css
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    # 16px inputs keep iPhone Safari from auto-zooming on focus.
    assert "font-size: 16px" in css


def test_french_wording_overrides():
    messages = (THEME / "messages" / "messages_fr.properties").read_text()
    for key in ("loginAccountTitle=Se connecter", "doLogIn=Se connecter",
                "usernameOrEmail=Identifiant ou e-mail",
                "doForgotPassword=Mot de passe oublié ?"):
        assert key in messages


def test_realm_selects_theme_and_french():
    realm = json.loads(
        (REPO_ROOT / "deploy" / "keycloak" / "alcove-realm.json").read_text()
    )
    assert realm["displayName"] == "Alcove"
    assert realm["loginTheme"] == "alcove"
    assert realm["internationalizationEnabled"] is True
    assert realm["supportedLocales"] == ["fr"]
    assert realm["defaultLocale"] == "fr"
    # Reset stays tied to SMTP configuration (scripts/install.sh), never
    # force-enabled by the realm hardening.
    assert "resetPasswordAllowed" not in realm


def test_compose_files_mount_theme_read_only():
    for name in ("docker-compose.codicam.yml", "docker-compose.yml"):
        text = (REPO_ROOT / name).read_text()
        assert MOUNT in text, name
