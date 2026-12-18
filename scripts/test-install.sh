#!/usr/bin/env bash
# Shell tests for scripts/install.sh. No Docker daemon required: everything
# runs in --dry-run mode against a temporary env file.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export ALCOVE_ENV_FILE="$TMP/.env"
FAILURES=0

pass() { printf 'ok - %s\n' "$1"; }
fail() { printf 'FAIL - %s\n' "$1" >&2; FAILURES=$((FAILURES + 1)); }
check() { # check <name> <command...>
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi
}
check_not() {
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then fail "$name"; else pass "$name"; fi
}

for script in install.sh setup.sh backup-codicam.sh; do
  check "bash -n scripts/$script" bash -n "$SCRIPT_DIR/$script"
done

# --- first dry-run generates a private env file, secrets never printed
OUT="$(bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --auth-domain auth.example.org \
  --admin-email admin@example.org --tls internal \
  --data-dir "$TMP/data" --backup-dir "$TMP/backups" --project alcove-test)"
check "dry-run writes env file" test -r "$ALCOVE_ENV_FILE"
check "env file is 0600" test "$(stat -c %a "$ALCOVE_ENV_FILE")" = "600"
for key in POSTGRES_PASSWORD REDIS_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_ADMIN_PASSWORD; do
  value="$(sed -n "s/^$key=//p" "$ALCOVE_ENV_FILE")"
  check "$key generated (64 hex)" bash -c "[[ '$value' =~ ^[0-9a-f]{64}$ ]]"
  check_not "$key not printed" grep -qF "$value" <<<"$OUT"
done
distinct="$(grep -E '^(POSTGRES|REDIS|KEYCLOAK_DB|KEYCLOAK_ADMIN)_PASSWORD=' "$ALCOVE_ENV_FILE" | cut -d= -f2 | sort -u | wc -l)"
check "secrets are distinct" test "$distinct" = "4"
check "frontend url recorded" grep -qx 'FRONTEND_URL=https://alcove.example.org' "$ALCOVE_ENV_FILE"
check "oidc url recorded" grep -qx 'OIDC_SERVER_URL=https://auth.example.org' "$ALCOVE_ENV_FILE"
check "internal tls mode recorded" grep -qx 'ALCOVE_TLS_MODE=internal' "$ALCOVE_ENV_FILE"
check "caddyfile copied under data dir" grep -qx "CADDYFILE=$TMP/data/caddy/Caddyfile" "$ALCOVE_ENV_FILE"
check "trusted proxy subnet recorded" grep -qx 'ALCOVE_TRUSTED_PROXY_IPS=172.30.0.0/24' "$ALCOVE_ENV_FILE"
check "registration contact is admin" grep -qx 'REGISTRATION_CONTACT_EMAIL=admin@example.org' "$ALCOVE_ENV_FILE"
check "dry-run says no docker ran" grep -q 'No Docker command was run' <<<"$OUT"

# --- second dry-run is idempotent: env file byte-identical
SUM_BEFORE="$(sha256sum "$ALCOVE_ENV_FILE" | cut -d' ' -f1)"
bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --auth-domain auth.example.org \
  --admin-email admin@example.org --tls internal \
  --data-dir "$TMP/data" --backup-dir "$TMP/backups" --project alcove-test >/dev/null
SUM_AFTER="$(sha256sum "$ALCOVE_ENV_FILE" | cut -d' ' -f1)"
check "re-run keeps env identical" test "$SUM_BEFORE" = "$SUM_AFTER"

# --- refusing to repoint a live instance
check_not "repoint domain refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain other.example.org --admin-email admin@example.org
check_not "repoint auth domain refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --auth-domain other.example.org --admin-email admin@example.org

# --- input validation (fresh env each time)
export ALCOVE_ENV_FILE="$TMP/.env2"
check_not "missing domain refused" bash "$SCRIPT_DIR/install.sh" install --dry-run --admin-email admin@example.org
check_not "missing admin email refused" bash "$SCRIPT_DIR/install.sh" install --dry-run --domain alcove.example.org
check_not "invalid domain refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain 'not a host' --admin-email admin@example.org
check_not "invalid email refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --admin-email not-an-email
check_not "invalid tls mode refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --admin-email admin@example.org --tls bogus
check_not "invalid port refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --admin-email admin@example.org --app-port 99999
check_not "relative data dir refused" bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --admin-email admin@example.org --data-dir relative/path
check_not "smtp user without env password refused" env -u ALCOVE_SMTP_PASSWORD \
  bash "$SCRIPT_DIR/install.sh" install --dry-run \
  --domain alcove.example.org --admin-email admin@example.org \
  --smtp-host smtp.example.org --smtp-user alcove

# --- uninstall / purge / rollback guards
export ALCOVE_ENV_FILE="$TMP/.env"
mkdir -p "$TMP/data" && touch "$TMP/data/keep-me"
OUT="$(bash "$SCRIPT_DIR/install.sh" uninstall --dry-run)"
check "uninstall dry-run keeps data" test -e "$TMP/data/keep-me"
check "uninstall dry-run says data kept" grep -q 'would be kept' <<<"$OUT"
check_not "purge without confirm refused" bash "$SCRIPT_DIR/install.sh" uninstall --purge
check "purge refusal kept data" test -e "$TMP/data/keep-me"
OUT="$(bash "$SCRIPT_DIR/install.sh" uninstall --dry-run --purge --confirm-purge)"
check "purge dry-run mentions marker check" grep -q 'marker-checked' <<<"$OUT"
check "purge dry-run kept data" test -e "$TMP/data/keep-me"
check_not "rollback without image refused" bash "$SCRIPT_DIR/install.sh" rollback --dry-run
check_not "upgrade without image refused" bash "$SCRIPT_DIR/install.sh" upgrade --dry-run
OUT="$(bash "$SCRIPT_DIR/install.sh" upgrade --dry-run --image ghcr.io/korokira/alcove:sha-1111111111111111111111111111111111111111)"
check "upgrade dry-run plans backup + health + auto-rollback" grep -q 'roll back automatically' <<<"$OUT"
check "upgrade dry-run keeps data" grep -q 'Databases and data untouched' <<<"$OUT"
CURRENT_IMAGE="$(sed -n 's/^ALCOVE_IMAGE=//p' "$ALCOVE_ENV_FILE" | tail -n 1)"
check_not "upgrade to the running image refused" bash "$SCRIPT_DIR/install.sh" upgrade --dry-run --image "$CURRENT_IMAGE"
OUT="$(bash "$SCRIPT_DIR/install.sh" rollback --dry-run --image ghcr.io/korokira/alcove:sha-0000000000000000000000000000000000000000)"
check "rollback dry-run keeps data" grep -q 'Databases and data untouched' <<<"$OUT"

# --- static safety properties
check_not "install.sh never runs compose down -v" grep -q 'down -v\|down --volumes\|volume rm' "$SCRIPT_DIR/install.sh"
check "caddy image pinned by digest" grep -Eq 'image: caddy:[^ ]+@sha256:[0-9a-f]{64}' "$PROJECT_DIR/docker-compose.install.yml"
for f in Caddyfile Caddyfile.internal; do
  check "$f proxies pad" grep -q 'reverse_proxy alcove-pad:8000' "$PROJECT_DIR/deploy/caddy/$f"
  check "$f proxies keycloak" grep -q 'reverse_proxy alcove-keycloak:8080' "$PROJECT_DIR/deploy/caddy/$f"
done
check "setup.sh accepts compose file list" grep -q 'ALCOVE_COMPOSE_FILE' "$SCRIPT_DIR/setup.sh"

if [ "$FAILURES" -gt 0 ]; then
  printf '%d test(s) failed\n' "$FAILURES" >&2
  exit 1
fi
printf 'All install script tests passed.\n'
