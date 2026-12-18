#!/usr/bin/env bash
# Configure MFA (TOTP) + PKCE S256 enforcement on a running Keycloak
# (issue #257). Companion to scripts/harden-keycloak-realm.sh, which owns
# the scalar realm settings (including the OTP policy in
# deploy/keycloak/*.json); this script owns what a realm merge cannot
# express safely: required actions, the browser-flow recovery-code
# execution, the OIDC client PKCE attribute, the `admin` realm role and
# per-admin TOTP enrolment.
#
# Default mode is a dry run: it reports current vs desired and changes
# nothing. --apply writes and verifies. --enforce-admins (only with
# --apply) additionally assigns the CONFIGURE_TOTP required action to
# every user holding the `admin` realm role who has no OTP credential
# yet, so their next login cannot complete before enrolment. It never
# removes a credential and never touches passwords.
#
# ORDER MATTERS for PKCE: deploy the Alcove backend that sends
# code_challenge first, then --apply here. Enforcing
# pkce.code.challenge.method=S256 on the client before that deploy
# would refuse every login.
#
# Credentials come from the central .env (KEYCLOAK_ADMIN /
# KEYCLOAK_ADMIN_PASSWORD, the master-realm bootstrap administrator) and
# are only ever sent to the loopback Keycloak URL; they are never
# printed. Run this on the host, not over the public hostname. The
# limited operator account used for day-to-day user management cannot
# run this: it has no rights over clients or authentication flows.
#
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-mfa.sh
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-mfa.sh --apply
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-mfa.sh --apply --enforce-admins
#
# --realm NAME / --client ID override OIDC_REALM / OIDC_CLIENT_ID.
# --skip-client leaves the OIDC client alone (e.g. --realm master, where
# there is no Alcove client; master admins are enrolled the same way,
# but think twice: losing the bootstrap admin factor locks the whole
# instance, see docs/MFA_PKCE.md).
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="${ALCOVE_ENV_FILE:-$PROJECT_DIR/.env}"
APPLY=false
ENFORCE_ADMINS=false
SKIP_CLIENT=false
REALM_OVERRIDE=""
CLIENT_OVERRIDE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=true ;;
    --enforce-admins) ENFORCE_ADMINS=true ;;
    --skip-client) SKIP_CLIENT=true ;;
    --realm) shift; REALM_OVERRIDE="${1:?--realm needs a name}" ;;
    --client) shift; CLIENT_OVERRIDE="${1:?--client needs an id}" ;;
    *) printf 'Usage: %s [--apply] [--enforce-admins] [--realm NAME] [--client ID] [--skip-client]\n' "$0" >&2; exit 2 ;;
  esac
  shift
done
if [ "$ENFORCE_ADMINS" = true ] && [ "$APPLY" != true ]; then
  printf '%s\n' '--enforce-admins requires --apply (dry run first, read the report).' >&2
  exit 2
fi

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
REALM="${REALM_OVERRIDE:-${OIDC_REALM:-alcove}}"
CLIENT_ID="${CLIENT_OVERRIDE:-${OIDC_CLIENT_ID:-alcove}}"
case "$REALM:$CLIENT_ID" in *[!A-Za-z0-9_.:-]*) printf 'Invalid realm or client id.\n' >&2; exit 1 ;; esac

KC_TOKEN="$(curl --fail --silent --show-error --max-time 20 \
  "$KC_URL/realms/master/protocol/openid-connect/token" \
  --data-urlencode "username=$KEYCLOAK_ADMIN" \
  --data-urlencode "password=$KEYCLOAK_ADMIN_PASSWORD" \
  --data-urlencode 'grant_type=password' --data-urlencode 'client_id=admin-cli' \
  | jq -er '.access_token')"
unset KEYCLOAK_ADMIN_PASSWORD

api() { # api <method> <path> [json-body]
  local method="$1" path="$2" body="${3:-}"
  if [ -n "$body" ]; then
    printf '%s' "$body" | curl --fail --silent --show-error --max-time 20 -X "$method" \
      "$KC_URL/admin/realms/$REALM$path" \
      -H "Authorization: Bearer $KC_TOKEN" -H 'Content-Type: application/json' \
      --data-binary @-
  else
    curl --fail --silent --show-error --max-time 20 -X "$method" \
      "$KC_URL/admin/realms/$REALM$path" \
      -H "Authorization: Bearer $KC_TOKEN"
  fi
}
api_status() { # api_status <path> -> http code, body discarded
  curl --silent --show-error --max-time 20 -o /dev/null -w '%{http_code}' \
    "$KC_URL/admin/realms/$REALM$1" -H "Authorization: Bearer $KC_TOKEN"
}
report() { # report <label> <current> <desired>
  if [ "$2" = "$3" ]; then
    printf '  ok      %s = %s\n' "$1" "$3"
  else
    printf '  CHANGE  %s: %s -> %s\n' "$1" "$2" "$3"
  fi
}

printf '== Realm %s (Keycloak %s) ==\n' "$REALM" "$KC_URL"
realm_json="$(api GET '')"
browser_flow="$(printf '%s' "$realm_json" | jq -r '.browserFlow // "browser"')"
report 'otpPolicyType' "$(printf '%s' "$realm_json" | jq -r '.otpPolicyType // "unset"')" 'totp'
report 'otpPolicyDigits' "$(printf '%s' "$realm_json" | jq -r '.otpPolicyDigits // "unset"')" '6'
report 'otpPolicyPeriod' "$(printf '%s' "$realm_json" | jq -r '.otpPolicyPeriod // "unset"')" '30'
# Keycloak omits otpPolicyCodeReusable when false (the default): unset == false.
report 'otpPolicyCodeReusable' "$(printf '%s' "$realm_json" | jq -r '.otpPolicyCodeReusable // false')" 'false'
if [ "$(printf '%s' "$realm_json" | jq -r '.otpPolicyType // "unset"')" != 'totp' ]; then
  printf '  note    OTP policy scalars are owned by deploy/keycloak/*.json;\n'
  printf '          apply them with scripts/harden-keycloak-realm.sh --apply first.\n'
fi
printf '  info    browserFlow = %s\n' "$browser_flow"

# --- Required actions: TOTP + recovery codes activable, never default ---
# defaultAction=true would force enrolment on every new account; the
# imposition target is admins only (per-user assignment below), everyone
# else opts in from the account console.
required_actions="$(api GET '/authentication/required-actions')"
for alias in CONFIGURE_TOTP CONFIGURE_RECOVERY_AUTHN_CODES; do
  current="$(printf '%s' "$required_actions" | jq -r --arg a "$alias" \
    'map(select(.alias == $a))[0] | if . == null then "absent" else "enabled=\(.enabled) default=\(.defaultAction)" end')"
  report "requiredAction $alias" "$current" 'enabled=true default=false'
  if [ "$current" = 'absent' ]; then
    printf '  ERROR   %s is not provided by this Keycloak; MFA cannot be configured.\n' "$alias" >&2
    exit 1
  fi
  if [ "$APPLY" = true ] && [ "$current" != 'enabled=true default=false' ]; then
    body="$(printf '%s' "$required_actions" | jq -c --arg a "$alias" \
      'map(select(.alias == $a))[0] | .enabled = true | .defaultAction = false')"
    api PUT "/authentication/required-actions/$alias" "$body" >/dev/null
    printf '          applied.\n'
  fi
done

# --- Browser flow: conditional 2FA must exist, recovery codes usable ---
executions="$(api GET "/authentication/flows/$browser_flow/executions")"
otp_form="$(printf '%s' "$executions" | jq -r \
  'map(select(.providerId == "auth-otp-form"))[0].requirement // "absent"')"
report 'browser flow OTP Form' "$otp_form" 'ALTERNATIVE'
if [ "$otp_form" = 'absent' ] || [ "$otp_form" = 'DISABLED' ]; then
  printf '  ERROR   the %s flow never asks for OTP; configured TOTP would not be challenged.\n' "$browser_flow" >&2
  printf '          Restore the stock conditional-2FA subflow in the console, then re-run.\n' >&2
  exit 1
fi
recovery_form="$(printf '%s' "$executions" | jq -r \
  'map(select(.providerId == "auth-recovery-authn-code-form"))[0].requirement // "absent"')"
report 'browser flow Recovery Code Form' "$recovery_form" 'ALTERNATIVE'
if [ "$APPLY" = true ] && [ "$recovery_form" != 'ALTERNATIVE' ] && [ "$recovery_form" != 'absent' ]; then
  body="$(printf '%s' "$executions" | jq -c \
    'map(select(.providerId == "auth-recovery-authn-code-form"))[0]
     | {id: .id, requirement: "ALTERNATIVE"}')"
  api PUT "/authentication/flows/$browser_flow/executions" "$body" >/dev/null
  printf '          applied (recovery codes become a usable fallback).\n'
fi

# --- OIDC client: PKCE S256 enforced server-side by Keycloak ---
if [ "$SKIP_CLIENT" != true ]; then
  client_json="$(api GET "/clients?clientId=$CLIENT_ID" | jq -c '.[0] // empty')"
  if [ -z "$client_json" ]; then
    printf '  ERROR   client %s not found in realm %s.\n' "$CLIENT_ID" "$REALM" >&2
    exit 1
  fi
  client_uuid="$(printf '%s' "$client_json" | jq -r '.id')"
  pkce_current="$(printf '%s' "$client_json" | jq -r '.attributes["pkce.code.challenge.method"] // "unset"')"
  report "client $CLIENT_ID pkce.code.challenge.method" "$pkce_current" 'S256'
  if [ "$APPLY" = true ] && [ "$pkce_current" != 'S256' ]; then
    body="$(printf '%s' "$client_json" | jq -c \
      '.attributes = ((.attributes // {}) + {"pkce.code.challenge.method": "S256"})')"
    api PUT "/clients/$client_uuid" "$body" >/dev/null
    printf '          applied. Logins without a PKCE challenge are now refused.\n'
  fi
fi

# --- Admin realm role: Alcove is_admin checks it; fresh realms lack it ---
role_status="$(api_status '/roles/admin')"
if [ "$role_status" = '200' ]; then
  report 'realm role admin' 'present' 'present'
elif [ "$role_status" = '404' ]; then
  report 'realm role admin' 'absent' 'present'
  if [ "$APPLY" = true ]; then
    api POST '/roles' '{"name":"admin","description":"Alcove administrator (MFA imposed, issue #257)"}' >/dev/null
    printf '          created (assign it to operator accounts in the console).\n'
  fi
else
  printf '  ERROR   cannot inspect realm role admin (HTTP %s).\n' "$role_status" >&2
  exit 1
fi

# --- Admins: who has OTP, who would be forced to enrol ---
if [ "$role_status" = '200' ]; then
  admins="$(api GET '/roles/admin/users?max=500')"
  printf '%s' "$admins" | jq -r '.[] | .id + " " + .username' | while read -r user_id username; do
    credentials="$(api GET "/users/$user_id/credentials")"
    has_otp="$(printf '%s' "$credentials" | jq -r 'any(.[]; .type == "otp")')"
    user_json="$(api GET "/users/$user_id")"
    pending="$(printf '%s' "$user_json" | jq -r '(.requiredActions // []) | index("CONFIGURE_TOTP") != null')"
    if [ "$has_otp" = 'true' ]; then
      printf '  ok      admin %s: OTP credential present\n' "$username"
    elif [ "$pending" = 'true' ]; then
      printf '  ok      admin %s: CONFIGURE_TOTP already required at next login\n' "$username"
    elif [ "$ENFORCE_ADMINS" = true ]; then
      body="$(printf '%s' "$user_json" | jq -c \
        '.requiredActions = (((.requiredActions // []) + ["CONFIGURE_TOTP"]) | unique)')"
      api PUT "/users/$user_id" "$body" >/dev/null
      printf '  CHANGE  admin %s: CONFIGURE_TOTP required at next login (applied)\n' "$username"
    else
      printf '  CHANGE  admin %s: no OTP, enrolment not yet imposed (--enforce-admins)\n' "$username"
    fi
  done
fi

unset KC_TOKEN
if [ "$APPLY" != true ]; then
  printf '\nDry run only. Re-run with --apply to write, then --apply --enforce-admins\n'
  printf 'when every admin is ready to enrol (docs/MFA_PKCE.md).\n'
else
  printf '\nApplied. Verify with a fresh login before enforcing on admins.\n'
fi
