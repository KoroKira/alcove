# Alcove Keycloak login theme

Direction C, "outil sobre clair" (validated 2026-12-19): light flat surface,
matte violet `#534AB7`, discreet arch, top bar like the app, left-aligned
form. No gradient, no glow, no SaaS decoration.

## What is in here

- `login/theme.properties` — parent `keycloak.v2`, light mode only.
- `login/resources/css/alcove-v2.css` — the whole visual layer. No FreeMarker
  template is copied, so login, password reset, invitation password choice,
  OTP, TOTP enrolment and error/info pages keep the upstream Keycloak markup
  and behaviour. Per-page subtitles key off `body[data-page-id]`. The file name is
  versioned on purpose: Keycloak serves theme CSS with a 30-day cache and a
  stable resource hash, so bump the suffix on every visual change or
  browsers and the CDN keep serving the previous stylesheet.
- `login/messages/messages_fr.properties`, `messages_en.properties` and
  `messages_es.properties` — wording overrides ("tu" in fr/es, plain tool
  language) on top of the upstream bundles. The three files carry exactly
  the same keys; the guard test pins that parity.
- `login/resources/img/arch.svg` — same geometry as
  `src/frontend/public/favicon.svg`; `favicon.ico` embeds the existing
  frontend PNG favicon.

The realm side lives in `deploy/keycloak/alcove-realm.json`: `displayName`,
`loginTheme=alcove`, locales fr/en/es (`internationalizationEnabled`,
`supportedLocales=["fr","en","es"]`, `defaultLocale="fr"`). The app
propagates its UI language to the login page as the OIDC `ui_locales`
parameter (`/api/auth/login?lang=…`, validated server-side); without it,
Keycloak falls back to the browser language, then to French. App languages
de and zh-CN are propagated too, but they are not realm locales, so the
login surface falls back to French for them. There is no Alcove e-mail
theme: reset e-mails use the upstream templates, in the user's Keycloak
`locale` attribute when one is set (invitation acceptance sets it from the
invitee's language, fr/en/es only), otherwise in French.
`resetPasswordAllowed` is not managed here: it is enabled with SMTP by
`scripts/install.sh`, and must stay off where no SMTP is configured.

## Deploying

1. Ship the release as usual. Both `docker-compose.codicam.yml` (production
   and client installs, which layer `docker-compose.install.yml` on top) and
   `docker-compose.yml` (full local stack) bind-mount this directory
   read-only at `/opt/keycloak/themes/alcove`.
2. Recreate/restart the Keycloak container so it picks up the mount.
   Keycloak caches themes at startup: editing CSS in place on a running
   container has no effect until restart. Expect the login page to be
   unavailable for the duration of the restart (tens of seconds); existing
   sessions live in the Keycloak database and survive it.
3. Only then apply the realm settings:
   `ALCOVE_ENV_FILE=/srv/alcove/.env scripts/harden-keycloak-realm.sh`
   (dry run, check the diff) then the same with `--apply`.
   Order matters for cleanliness, not safety: if `loginTheme=alcove` is set
   before the theme is mounted, Keycloak logs a warning and falls back to
   the default theme; it does not break login.
4. Verify: open the login page (violet, top bar) in French, then through
   the app with the UI language set to English and to Spanish
   (`ui_locales=en` / `ui_locales=es` on the Keycloak URL), sign in, request
   a password reset, and check the reset e-mail language matches the
   account's `locale` attribute (French when unset).

## Rollback

Set `loginTheme` back to the default (remove it from the realm, or apply the
previous `alcove-realm.json`) and, if needed, drop the compose volume and
restart Keycloak. No data migration is involved.

## Maintenance

On a Keycloak upgrade, re-check the `pf-v5-*` class names and the
`data-page-id` values used in `alcove-v2.css`, and the message keys in
`messages_fr.properties` / `messages_en.properties` /
`messages_es.properties`, against the new `keycloak.v2` theme. The guard
test `src/backend/tests/test_keycloak_login_theme.py` pins the wiring
(theme files, realm settings, compose mounts, no gradient/glow).
