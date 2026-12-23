"""Static guard: Keycloak login theme (direction C) wiring stays coherent.

The theme is CSS + fr/en/es message overrides on top of keycloak.v2, mounted
read-only into the Keycloak container, and selected by the versioned realm
settings. These checks pin that triangle so a compose or realm edit cannot
silently revert the login page to the default blue one, or drop a locale.
"""
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
THEME = REPO_ROOT / "deploy" / "keycloak" / "themes" / "alcove" / "login"
MOUNT = "./deploy/keycloak/themes/alcove:/opt/keycloak/themes/alcove:ro"


def test_theme_files_exist():
    for rel in (
        "theme.properties",
        "resources/css/alcove-v2.css",
        "resources/img/arch.svg",
        "resources/img/favicon.ico",
        "messages/messages_fr.properties",
        "messages/messages_en.properties",
        "messages/messages_es.properties",
    ):
        assert (THEME / rel).is_file(), rel


def test_theme_properties_parent_and_light():
    props = (THEME / "theme.properties").read_text()
    assert "parent=keycloak.v2" in props
    assert "styles=css/styles.css css/alcove-v2.css" in props
    assert "darkMode=false" in props


def test_no_template_copied():
    # Upstream markup/behaviour must stay untouched: no .ftl overrides.
    assert not list(THEME.rglob("*.ftl"))


def test_css_brand_and_accessibility_basics():
    css = (THEME / "resources" / "css" / "alcove-v2.css").read_text()
    assert "#534ab7" in css.lower()
    assert "linear-gradient" not in css
    assert "radial-gradient" not in css
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    # 16px inputs keep iPhone Safari from auto-zooming on focus.
    assert "font-size: 16px" in css


def _messages(locale):
    entries = {}
    text = (THEME / "messages" / f"messages_{locale}.properties").read_text()
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            assert key not in entries, f"duplicate key {key} in {locale}"
            entries[key] = value
    return entries


def test_message_key_parity_fr_en_es():
    # Every locale overrides exactly the same keys, in the same order, with
    # a non-empty value and the same MessageFormat placeholders: a key added
    # to one bundle only would silently fall back to upstream wording (or
    # break formatting) in the other two.
    import re

    bundles = {locale: _messages(locale) for locale in ("fr", "en", "es")}
    reference = list(bundles["fr"])
    assert len(reference) == 32
    for locale, entries in bundles.items():
        assert list(entries) == reference, locale
        for key, value in entries.items():
            assert value.strip(), (locale, key)
            assert re.findall(r"\{\d+\}", value) == re.findall(
                r"\{\d+\}", bundles["fr"][key]
            ), (locale, key)


def test_french_wording_overrides():
    messages = (THEME / "messages" / "messages_fr.properties").read_text()
    for key in ("loginAccountTitle=Se connecter", "doLogIn=Se connecter",
                "usernameOrEmail=Identifiant ou e-mail",
                "doForgotPassword=Mot de passe oublié ?"):
        assert key in messages


def test_english_and_spanish_wording_overrides():
    en = (THEME / "messages" / "messages_en.properties").read_text()
    for key in ("loginAccountTitle=Sign in", "doLogIn=Sign in",
                "usernameOrEmail=Username or email"):
        assert key in en
    es = (THEME / "messages" / "messages_es.properties").read_text()
    assert "loginAccountTitle=Iniciar sesi" in es
    assert "usernameOrEmail=Usuario o correo" in es


def test_realm_selects_theme_and_fr_en_es_locales():
    realm = json.loads(
        (REPO_ROOT / "deploy" / "keycloak" / "alcove-realm.json").read_text()
    )
    assert realm["displayName"] == "Alcove"
    assert realm["loginTheme"] == "alcove"
    assert realm["internationalizationEnabled"] is True
    assert realm["supportedLocales"] == ["fr", "en", "es"]
    assert realm["defaultLocale"] == "fr"
    # Reset stays tied to SMTP configuration (scripts/install.sh), never
    # force-enabled by the realm hardening.
    assert "resetPasswordAllowed" not in realm


def test_compose_files_mount_theme_read_only():
    for name in ("docker-compose.codicam.yml", "docker-compose.yml"):
        text = (REPO_ROOT / name).read_text()
        assert MOUNT in text, name


def test_css_carried_copy_has_en_and_es_variants():
    css = (THEME / "resources" / "css" / "alcove-v2.css").read_text()
    for needle in (
        'html:lang(en) #kc-header::after { content: "Personal instance',
        'html:lang(es) #kc-header::after { content: "Instancia personal',
        "Use your Alcove account username",
        "Usa el identificador de tu cuenta Alcove",
        "Alcove \u2014 self-hosted",
        "Alcove \u2014 autoalojado",
        'content: "Invitation only"',
        'content: "Solo con invitaci\u00f3n"',
    ):
        assert needle in css, needle
