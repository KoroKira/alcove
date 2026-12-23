#!/usr/bin/env bash
# Apply the versioned Keycloak realm hardening (issue #108) to a running
# instance, idempotently. Desired settings live in deploy/keycloak/*.json;
# this script merges them over the live realm representation (GET, jq merge,
# PUT) so users, clients, keys and every unmanaged field are preserved.
#
# Default mode is a dry run: it prints, per realm, current vs desired for
# every managed key and changes nothing. Pass --apply to write.
#
# Credentials come from the central .env (KEYCLOAK_ADMIN /
# KEYCLOAK_ADMIN_PASSWORD) and are only ever sent to the loopback Keycloak
# URL; they are never printed. Run this on the host, not over the public
# hostname.
#
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/harden-keycloak-realm.sh
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/harden-keycloak-realm.sh --apply
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="${ALCOVE_ENV_FILE:-$PROJECT_DIR/.env}"
APPLY=false
case "${1:-}" in
  '') ;;
  --apply) APPLY=true ;;
  *) printf 'Usage: %s [--apply]\n' "$0" >&2; exit 2 ;;
esac

for dependency in curl jq; do
  command -v "$dependency" >/dev/null 2>&1 || { printf 'Missing dependency: %s\n' "$dependency" >&2; exit 1; }
done
[ -r "$ENV_FILE" ] || { printf 'Cannot read %s (set ALCOVE_ENV_FILE).\n' "$ENV_FILE" >&2; exit 1; }
# Trusted operator-owned configuration, same contract as scripts/setup.sh.
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
: "${KEYCLOAK_ADMIN:?Set KEYCLOAK_ADMIN in $ENV_FILE}"
: "${KEYCLOAK_ADMIN_PASSWORD:?Set KEYCLOAK_ADMIN_PASSWORD in $ENV_FILE}"

KC_URL="${KEYCLOAK_LOCAL_URL:-http://127.0.0.1:${KEYCLOAK_PORT:-8080}}"
APP_REALM="${OIDC_REALM:-alcove}"
case "$APP_REALM" in *[!A-Za-z0-9_.:-]*) printf 'Invalid realm name: %s\n' "$APP_REALM" >&2; exit 1 ;; esac

KC_TOKEN="$(curl --fail --silent --show-error --max-time 20 -X POST \
  "$KC_URL/realms/master/protocol/openid-connect/token" \
  --data-urlencode "username=$KEYCLOAK_ADMIN" \
  --data-urlencode "password=$KEYCLOAK_ADMIN_PASSWORD" \
  --data-urlencode 'grant_type=password' --data-urlencode 'client_id=admin-cli' \
  | jq -er '.access_token')"
unset KEYCLOAK_ADMIN_PASSWORD

# apply_realm <realm-name> <desired-json-file>
apply_realm() {
  local realm="$1" desired_file="$2" current desired merged
  desired="$(jq 'del(._comment)' "$desired_file")"
  current="$(curl --fail --silent --show-error --max-time 20 \
    "$KC_URL/admin/realms/$realm" -H "Authorization: Bearer $KC_TOKEN")"
  printf '\n== Realm %s ==\n' "$realm"
  # Report only the managed keys; never dump the whole representation
  # (it can carry SMTP credentials and client secrets).
  jq -n --argjson cur "$current" --argjson des "$desired" '
    $des | to_entries[] | .key as $k
    | if (($cur[$k] | if type == "array" then sort else . end) == (.value | if type == "array" then sort else . end))
      then "  ok      \($k) = \(.value | tojson)"
      else "  CHANGE  \($k): \($cur[$k] | tojson) -> \(.value | tojson)"
      end' -r
  if [ "$APPLY" != true ]; then
    printf '  (dry run, nothing written)\n'
    return 0
  fi
  merged="$(jq -n --argjson cur "$current" --argjson des "$desired" '$cur * $des')"
  printf '%s' "$merged" | curl --fail --silent --show-error --max-time 20 -X PUT \
    "$KC_URL/admin/realms/$realm" \
    -H "Authorization: Bearer $KC_TOKEN" -H 'Content-Type: application/json' \
    --data-binary @- >/dev/null
  # Verify by re-reading: every managed key must now match the desired file.
  current="$(curl --fail --silent --show-error --max-time 20 \
    "$KC_URL/admin/realms/$realm" -H "Authorization: Bearer $KC_TOKEN")"
  if jq -e -n --argjson cur "$current" --argjson des "$desired" \
       'all($des | to_entries[]; (($cur[.key] | if type == "array" then sort else . end) == (.value | if type == "array" then sort else . end)))' >/dev/null; then
    printf '  applied and verified.\n'
  else
    printf '  ERROR: realm %s does not match desired settings after PUT.\n' "$realm" >&2
    return 1
  fi
}

apply_realm master "$PROJECT_DIR/deploy/keycloak/master-realm.json"
apply_realm "$APP_REALM" "$PROJECT_DIR/deploy/keycloak/alcove-realm.json"
unset KC_TOKEN
if [ "$APPLY" != true ]; then
  printf '\nDry run only. Re-run with --apply to write these settings.\n'
fi
