#!/usr/bin/env bash
# Configure enterprise SSO federation on a running Keycloak (issue #265):
# OIDC identity brokering (Entra ID / Okta / Keycloak / any OIDC IdP) and/or
# LDAP user federation (read-only), with group -> Alcove `admin` role mapping.
#
# Alcove is never a public SaaS: this runs on the CLIENT's own instance
# (self-managed, or installed/managed by the operator on the client's
# infrastructure). The client's directory stays the source of truth for
# accounts; Alcove keeps invitation-only registration closed
# (registrationAllowed=false is verified, never reopened here).
#
# Default mode is a dry run: it reports current vs desired and changes
# nothing. --apply writes and verifies. Re-running --apply is idempotent.
#
# Two OIDC provisioning modes (choose explicitly, see docs/SSO_ENTREPRISE.md):
#   --auto-provision (default)  first SSO login creates the Alcove account.
#                               Access is controlled at the IdP: only assign
#                               the Alcove application to the allowed groups.
#   --invitation-only           first SSO login can only LINK an account that
#                               already exists in the realm (created by admin
#                               invitation). Unknown federated users are
#                               refused and no account is created. This clones
#                               the first-broker-login flow and disables
#                               "Create User If Unique" in the clone.
#
# Credentials and secrets come from the central .env (KEYCLOAK_ADMIN /
# KEYCLOAK_ADMIN_PASSWORD for the master-realm bootstrap administrator, plus
# the SSO_* variables below) and are only ever sent to the loopback Keycloak
# URL; they are never printed. Run this on the host, not over the public
# hostname. The limited operator account cannot run this: it has no rights
# over identity providers or user federation.
#
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --oidc
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --oidc --apply
#   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --ldap --apply
#
# OIDC variables (in the env file):
#   SSO_OIDC_ISSUER          e.g. https://login.microsoftonline.com/<tenant>/v2.0
#                            (discovery document is fetched BY KEYCLOAK, so the
#                            issuer must be reachable from the Keycloak host)
#   SSO_OIDC_CLIENT_ID       client id registered at the enterprise IdP
#   SSO_OIDC_CLIENT_SECRET   its secret (never printed, never committed)
#   SSO_OIDC_ALIAS           broker alias, default "entreprise"
#                            redirect URI to register at the IdP:
#                            https://<auth-domain>/realms/<realm>/broker/<alias>/endpoint
#   SSO_OIDC_DISPLAY_NAME    login button label, default "SSO entreprise"
#   SSO_OIDC_ADMIN_GROUP     IdP group claim value mapped to Alcove admin,
#                            default "alcove-admins"
#   SSO_OIDC_GROUPS_CLAIM    claim carrying groups, default "groups"
#   SSO_OIDC_SCOPES          default "openid profile email"
#   SSO_OIDC_TRUST_EMAIL     default "false" (only enable if the IdP verifies
#                            email ownership for every account)
#
# LDAP variables (in the env file):
#   SSO_LDAP_URL             ldaps://directory.example.org:636 (ldap:// is only
#                            accepted for loopback/private test directories and
#                            is reported as a warning: bind credentials and user
#                            passwords would cross the network in clear text)
#   SSO_LDAP_BIND_DN         read-only service account DN
#   SSO_LDAP_BIND_CREDENTIAL its password (never printed, never committed)
#   SSO_LDAP_USERS_DN        subtree that scopes who may sign in,
#                            e.g. ou=people,dc=example,dc=org
#   SSO_LDAP_GROUPS_DN       subtree holding groups, e.g. ou=groups,dc=example,dc=org
#   SSO_LDAP_ADMIN_GROUP     LDAP group (cn) whose members get Alcove admin,
#                            default "alcove-admins"
#   SSO_LDAP_NAME            federation name, default "annuaire-entreprise"
#   SSO_LDAP_USERNAME_ATTRIBUTE  default "uid" (sAMAccountName for Active Directory)
#   SSO_LDAP_UUID_ATTRIBUTE      default "entryUUID" (objectGUID for AD)
#   SSO_LDAP_USER_OBJECT_CLASSES default "inetOrgPerson" (person,organizationalPerson,user for AD)
#   SSO_LDAP_VENDOR              default "other" ("ad" for Active Directory)
#   SSO_LDAP_SEARCH_FILTER       optional extra filter, e.g. (memberOf=cn=alcove-users,...)
#   SSO_LDAP_GROUP_OBJECT_CLASSES default "groupOfNames" ("group" for Active Directory,
#                                not tested against a real AD, see docs)
#
# SAML and SCIM are deliberately NOT configured or promised here: they are
# not tested as an Alcove feature (docs/SSO_ENTREPRISE.md, limits section).
set -euo pipefail
umask 077

ENV_FILE="${ALCOVE_ENV_FILE:-.env}"
APPLY=false
DO_OIDC=false
DO_LDAP=false
INVITATION_ONLY=false
REALM_OVERRIDE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=true ;;
    --oidc) DO_OIDC=true ;;
    --ldap) DO_LDAP=true ;;
    --invitation-only) INVITATION_ONLY=true ;;
    --auto-provision) INVITATION_ONLY=false ;;
    --realm) shift; REALM_OVERRIDE="${1:?--realm needs a name}" ;;
    *) printf 'Usage: %s [--oidc] [--ldap] [--apply] [--invitation-only|--auto-provision] [--realm NAME]\n' "$0" >&2; exit 2 ;;
  esac
  shift
done
if [ "$DO_OIDC" != true ] && [ "$DO_LDAP" != true ]; then
  printf '%s\n' 'Choose at least one of --oidc / --ldap (dry run first, read the report).' >&2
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
case "$REALM" in *[!A-Za-z0-9_.-]*) printf 'Invalid realm name.\n' >&2; exit 1 ;; esac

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
    printf '%s' "$body" | curl --fail --silent --show-error --max-time 30 -X "$method" \
      "$KC_URL/admin/realms/$REALM$path" \
      -H "Authorization: Bearer $KC_TOKEN" -H 'Content-Type: application/json' \
      --data-binary @-
  else
    curl --fail --silent --show-error --max-time 30 -X "$method" \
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

printf '== Realm %s (Keycloak %s, %s) ==\n' "$REALM" "$KC_URL" \
  "$([ "$APPLY" = true ] && echo apply || echo dry-run)"

# --- Invitation-only guard: federation must never reopen registration ---
realm_json="$(api GET '')"
registration="$(printf '%s' "$realm_json" | jq -r '.registrationAllowed // false')"
report 'registrationAllowed (invitation-only)' "$registration" 'false'
if [ "$registration" != 'false' ]; then
  printf '  ERROR   public registration is open on this realm. Close it first\n' >&2
  printf '          (scripts/harden-keycloak-realm.sh --apply), then re-run.\n' >&2
  exit 1
fi

# --- Admin realm role: Alcove is_admin checks it; fresh realms lack it ---
if [ "$(api_status '/roles/admin')" = '200' ]; then
  report 'realm role admin' 'present' 'present'
else
  report 'realm role admin' 'absent' 'present'
  if [ "$APPLY" = true ]; then
    api POST '/roles' '{"name":"admin","description":"Alcove administrator (SSO group mapping, issue #265)"}' >/dev/null
    printf '          created.\n'
  fi
fi

# ===================================================================== OIDC
if [ "$DO_OIDC" = true ]; then
  : "${SSO_OIDC_ISSUER:?Set SSO_OIDC_ISSUER in $ENV_FILE}"
  : "${SSO_OIDC_CLIENT_ID:?Set SSO_OIDC_CLIENT_ID in $ENV_FILE}"
  : "${SSO_OIDC_CLIENT_SECRET:?Set SSO_OIDC_CLIENT_SECRET in $ENV_FILE}"
  OIDC_ALIAS="${SSO_OIDC_ALIAS:-entreprise}"
  OIDC_DISPLAY="${SSO_OIDC_DISPLAY_NAME:-SSO entreprise}"
  OIDC_ADMIN_GROUP="${SSO_OIDC_ADMIN_GROUP:-alcove-admins}"
  OIDC_GROUPS_CLAIM="${SSO_OIDC_GROUPS_CLAIM:-groups}"
  OIDC_SCOPES="${SSO_OIDC_SCOPES:-openid profile email}"
  OIDC_TRUST_EMAIL="${SSO_OIDC_TRUST_EMAIL:-false}"
  case "$OIDC_ALIAS" in *[!A-Za-z0-9_.-]*) printf 'Invalid SSO_OIDC_ALIAS.\n' >&2; exit 1 ;; esac
  case "$SSO_OIDC_ISSUER" in
    https://*) ;;
    http://127.0.0.1*|http://localhost*)
      printf '  warn    plain-HTTP issuer on loopback (test directory only).\n' ;;
    *) printf 'ERROR   SSO_OIDC_ISSUER must be https:// (loopback http is test-only).\n' >&2; exit 1 ;;
  esac
  if [ "$INVITATION_ONLY" = true ]; then
    FIRST_BROKER_FLOW='alcove-first-broker-invitation'
  else
    FIRST_BROKER_FLOW='first broker login'
  fi

  if [ "$INVITATION_ONLY" = true ] && [ "$OIDC_TRUST_EMAIL" != 'true' ]; then
    printf '  warn    invitation-only linking matches invited accounts by email;\n'
    printf '          with SSO_OIDC_TRUST_EMAIL=false Keycloak treats the federated\n'
    printf '          email as unverified and invited users will be refused instead\n'
    printf '          of linked (proven on the e2e instance, issue #265). Enable\n'
    printf '          trustEmail only if the enterprise IdP verifies email ownership.\n'
  fi
  printf '== OIDC brokering: alias %s, issuer %s, mode %s ==\n' \
    "$OIDC_ALIAS" "$SSO_OIDC_ISSUER" \
    "$([ "$INVITATION_ONLY" = true ] && echo invitation-only || echo auto-provision)"

  # Discovery is fetched by Keycloak itself (import-config is a read-only
  # parse; it also proves the issuer is reachable from the Keycloak host,
  # which the token exchange will need anyway).
  imported="$(api POST '/identity-provider/import-config' \
    "$(jq -nc --arg url "${SSO_OIDC_ISSUER%/}/.well-known/openid-configuration" \
      '{providerId:"oidc", fromUrl:$url}')")" || {
    printf '  ERROR   Keycloak cannot fetch the discovery document of %s.\n' "$SSO_OIDC_ISSUER" >&2
    printf '          Check network/DNS from the Keycloak host, then re-run.\n' >&2
    exit 1
  }

  # --- Invitation-only first-broker-login flow (clone, create disabled) ---
  if [ "$INVITATION_ONLY" = true ]; then
    flow_exists="$(api GET '/authentication/flows' | jq -r --arg a "$FIRST_BROKER_FLOW" \
      'map(select(.alias == $a)) | length')"
    report "flow $FIRST_BROKER_FLOW" \
      "$([ "$flow_exists" = '0' ] && echo absent || echo present)" 'present'
    if [ "$APPLY" = true ] && [ "$flow_exists" = '0' ]; then
      api POST '/authentication/flows/first%20broker%20login/copy' \
        "$(jq -nc --arg n "$FIRST_BROKER_FLOW" '{newName:$n}')" >/dev/null
      printf '          cloned from "first broker login".\n'
      flow_exists=1
    fi
    if [ "$flow_exists" != '0' ]; then
      executions="$(api GET "/authentication/flows/$FIRST_BROKER_FLOW/executions")"
      create_req="$(printf '%s' "$executions" | jq -r \
        'map(select(.providerId == "idp-create-user-if-unique"))[0].requirement // "absent"')"
      report '  Create User If Unique (unknown users refused)' "$create_req" 'DISABLED'
      if [ "$APPLY" = true ] && [ "$create_req" != 'DISABLED' ]; then
        body="$(printf '%s' "$executions" | jq -c \
          'map(select(.providerId == "idp-create-user-if-unique"))[0]
           | {id: .id, requirement: "DISABLED"}')"
        api PUT "/authentication/flows/$FIRST_BROKER_FLOW/executions" "$body" >/dev/null
        printf '          applied.\n'
      fi
    elif [ "$APPLY" != true ]; then
      printf '  CHANGE  Create User If Unique: (flow to clone) -> DISABLED\n'
    fi
    # Duplication detection lives in "Create User If Unique": disabling it
    # alone also disables detection, and invited users are refused instead
    # of linked (proven on the e2e instance). The stock
    # idp-detect-existing-broker-user authenticator restores detection
    # without creation: it fails the flow when no account matches the
    # federated email/username, and hands the existing account to the
    # Handle Existing Account subflow when one does. It must run first.
    if [ "$flow_exists" != '0' ]; then
      detect_id="$(printf '%s' "$executions" | jq -r \
        'map(select(.providerId == "idp-detect-existing-broker-user"))[0].id // empty')"
      report '  Detect Existing Broker User (first, REQUIRED)' \
        "$([ -n "$detect_id" ] && echo present || echo absent)" 'present'
      if [ "$APPLY" = true ] && [ -z "$detect_id" ]; then
        api POST "/authentication/flows/$FIRST_BROKER_FLOW/executions/execution" \
          '{"provider":"idp-detect-existing-broker-user"}' >/dev/null
        executions="$(api GET "/authentication/flows/$FIRST_BROKER_FLOW/executions")"
        detect_id="$(printf '%s' "$executions" | jq -r \
          'map(select(.providerId == "idp-detect-existing-broker-user"))[0].id')"
        api PUT "/authentication/flows/$FIRST_BROKER_FLOW/executions" \
          "$(jq -nc --arg id "$detect_id" '{id:$id, requirement:"REQUIRED"}')" >/dev/null
        # Raise to the top of the flow (bounded loop, one step per call).
        for _ in 1 2 3 4 5 6 7 8 9 10; do
          first_id="$(api GET "/authentication/flows/$FIRST_BROKER_FLOW/executions" \
            | jq -r 'map(select(.level == 0))[0].id')"
          [ "$first_id" = "$detect_id" ] && break
          api POST "/authentication/flows/$FIRST_BROKER_FLOW/executions/$detect_id/raise-priority" >/dev/null
        done
        executions="$(api GET "/authentication/flows/$FIRST_BROKER_FLOW/executions")"
        printf '          added at the top of the flow.\n'
      fi
    elif [ "$APPLY" != true ]; then
      printf '  CHANGE  Detect Existing Broker User: (flow to clone) -> present, first, REQUIRED\n'
    fi
    # Linking an invited account relies on the Review Profile step to detect
    # the existing account with the same email. With the stock
    # update.profile.on.first.login=missing, a complete IdP profile skips
    # that step, no duplication is detected, and the invited user is refused
    # instead of linked (proven on the e2e instance, issue #265). Force "on"
    # in the cloned flow: invited users confirm their profile once, then
    # confirm the link and re-authenticate with their Alcove password.
    if [ "$flow_exists" != '0' ]; then
      review_config_id="$(printf '%s' "$executions" | jq -r \
        'map(select(.providerId == "idp-review-profile"))[0].authenticationConfig // empty')"
      if [ -n "$review_config_id" ]; then
        review_config="$(api GET "/authentication/config/$review_config_id")"
        review_mode="$(printf '%s' "$review_config" | jq -r \
          '.config["update.profile.on.first.login"] // "missing"')"
        report '  Review Profile update.profile.on.first.login' "$review_mode" 'on'
        if [ "$APPLY" = true ] && [ "$review_mode" != 'on' ]; then
          api PUT "/authentication/config/$review_config_id" \
            "$(printf '%s' "$review_config" | jq -c \
              '.config["update.profile.on.first.login"] = "on"')" >/dev/null
          printf '          applied.\n'
        fi
      fi
    elif [ "$APPLY" != true ]; then
      printf '  CHANGE  Review Profile update.profile.on.first.login: (flow to clone) -> on\n'
    fi
  fi

  # --- Identity provider instance ---
  idp_status="$(api_status "/identity-provider/instances/$OIDC_ALIAS")"
  if [ "$idp_status" = '200' ]; then
    current_idp="$(api GET "/identity-provider/instances/$OIDC_ALIAS")"
  elif [ "$idp_status" = '404' ]; then
    current_idp='null'
  else
    printf '  ERROR   cannot inspect identity provider %s (HTTP %s).\n' "$OIDC_ALIAS" "$idp_status" >&2
    exit 1
  fi
  # Desired representation. The client secret is merged in only for the
  # write; every comparison/report below uses a secret-free projection.
  desired_idp="$(printf '%s' "$imported" | jq -c \
    --arg alias "$OIDC_ALIAS" --arg display "$OIDC_DISPLAY" \
    --arg flow "$FIRST_BROKER_FLOW" --arg trust "$OIDC_TRUST_EMAIL" \
    --arg client "$SSO_OIDC_CLIENT_ID" --arg scopes "$OIDC_SCOPES" \
    '{
       alias: $alias, displayName: $display, providerId: "oidc",
       enabled: true, updateProfileFirstLoginMode: "missing",
       trustEmail: ($trust == "true"), storeToken: false,
       addReadTokenRoleOnCreate: false, authenticateByDefault: false,
       linkOnly: false, firstBrokerLoginFlowAlias: $flow,
       config: (. + {
         clientId: $client, clientAuthMethod: "client_secret_post",
         defaultScope: $scopes, syncMode: "FORCE",
         validateSignature: "true", useJwksUrl: "true",
         disableUserInfo: "false", pkceEnabled: "true",
         pkceMethod: "S256"
       })
     }')"
  # Merge over the existing config so operator-added keys survive; managed
  # keys above always win.
  if [ "$current_idp" != 'null' ]; then
    desired_idp="$(printf '%s' "$desired_idp" | jq -c --argjson cur "$current_idp" \
      '.config = (($cur.config // {}) + .config)')"
  fi
  # Keycloak adds internalId/types on read and omits updateProfileFirstLoginMode
  # when it holds the default ("missing"); normalize before comparing.
  projection='del(.internalId, .types, .config.clientSecret)
    | .updateProfileFirstLoginMode //= "missing"
    | .config |= with_entries(select(.key | test("secret|credential"; "i") | not))'
  current_proj="$(printf '%s' "$current_idp" | jq -cS "$projection" 2>/dev/null || echo null)"
  desired_proj="$(printf '%s' "$desired_idp" | jq -cS "$projection")"
  if [ "$current_proj" = "$desired_proj" ]; then
    printf '  ok      identity provider %s matches desired config\n' "$OIDC_ALIAS"
  else
    printf '  CHANGE  identity provider %s: %s -> desired config (secret not shown)\n' \
      "$OIDC_ALIAS" "$([ "$current_idp" = 'null' ] && echo absent || echo drifted)"
    if [ "$APPLY" = true ]; then
      write_idp="$(printf '%s' "$desired_idp" | jq -c --arg secret "$SSO_OIDC_CLIENT_SECRET" \
        '.config.clientSecret = $secret')"
      if [ "$current_idp" = 'null' ]; then
        api POST '/identity-provider/instances' "$write_idp" >/dev/null
      else
        api PUT "/identity-provider/instances/$OIDC_ALIAS" "$write_idp" >/dev/null
      fi
      unset write_idp
      printf '          applied. Redirect URI registered at the IdP must be:\n'
      printf '          https://<auth-domain>/realms/%s/broker/%s/endpoint\n' "$REALM" "$OIDC_ALIAS"
    fi
  fi
  unset SSO_OIDC_CLIENT_SECRET

  # --- Group claim -> Alcove admin role mapper ---
  # syncMode FORCE on both the provider and the mapper: leaving the group at
  # the IdP removes the admin role at the next SSO login.
  mapper_name='groupe-admin-vers-role-admin'
  mappers="$(api GET "/identity-provider/instances/$OIDC_ALIAS/mappers" 2>/dev/null || echo '[]')"
  current_mapper="$(printf '%s' "$mappers" | jq -c --arg n "$mapper_name" \
    'map(select(.name == $n))[0] // null')"
  desired_mapper="$(jq -nc --arg alias "$OIDC_ALIAS" --arg name "$mapper_name" \
    --arg claim "$OIDC_GROUPS_CLAIM" --arg value "$OIDC_ADMIN_GROUP" \
    '{name:$name, identityProviderAlias:$alias,
      identityProviderMapper:"oidc-role-idp-mapper",
      config:{syncMode:"FORCE", claim:$claim, "claim.value":$value, role:"admin"}}')"
  mapper_matches="$(printf '%s' "$current_mapper" | jq -r --argjson want "$desired_mapper" \
    'if . == null then "no"
     elif .identityProviderMapper == $want.identityProviderMapper
       and .config.claim == $want.config.claim
       and .config["claim.value"] == $want.config["claim.value"]
       and .config.role == $want.config.role
       and .config.syncMode == "FORCE" then "yes" else "no" end')"
  report "mapper $mapper_name ($OIDC_GROUPS_CLAIM=$OIDC_ADMIN_GROUP -> role admin)" \
    "$([ "$mapper_matches" = 'yes' ] && echo present || echo absent-or-drifted)" 'present'
  if [ "$APPLY" = true ] && [ "$mapper_matches" != 'yes' ]; then
    if [ "$current_mapper" = 'null' ]; then
      api POST "/identity-provider/instances/$OIDC_ALIAS/mappers" "$desired_mapper" >/dev/null
    else
      mapper_id="$(printf '%s' "$current_mapper" | jq -r '.id')"
      api PUT "/identity-provider/instances/$OIDC_ALIAS/mappers/$mapper_id" \
        "$(printf '%s' "$desired_mapper" | jq -c --arg id "$mapper_id" '.id = $id')" >/dev/null
    fi
    printf '          applied.\n'
  fi
fi

# ===================================================================== LDAP
if [ "$DO_LDAP" = true ]; then
  : "${SSO_LDAP_URL:?Set SSO_LDAP_URL in $ENV_FILE}"
  : "${SSO_LDAP_BIND_DN:?Set SSO_LDAP_BIND_DN in $ENV_FILE}"
  : "${SSO_LDAP_BIND_CREDENTIAL:?Set SSO_LDAP_BIND_CREDENTIAL in $ENV_FILE}"
  : "${SSO_LDAP_USERS_DN:?Set SSO_LDAP_USERS_DN in $ENV_FILE}"
  : "${SSO_LDAP_GROUPS_DN:?Set SSO_LDAP_GROUPS_DN in $ENV_FILE}"
  LDAP_NAME="${SSO_LDAP_NAME:-annuaire-entreprise}"
  LDAP_ADMIN_GROUP="${SSO_LDAP_ADMIN_GROUP:-alcove-admins}"
  case "$SSO_LDAP_URL" in
    ldaps://*) ;;
    ldap://127.0.0.1*|ldap://localhost*|ldap://10.*|ldap://192.168.*|ldap://172.1[6-9].*|ldap://172.2[0-9].*|ldap://172.3[01].*)
      printf '  warn    plain ldap:// on a private address: bind credential and\n'
      printf '          user passwords cross that network in clear text. Prefer ldaps://.\n' ;;
    *) printf 'ERROR   SSO_LDAP_URL must be ldaps:// (ldap:// is private-network test only).\n' >&2; exit 1 ;;
  esac

  printf '== LDAP federation: %s, users under %s ==\n' "$LDAP_NAME" "$SSO_LDAP_USERS_DN"

  # Read-only federation: Alcove never writes to the client directory, never
  # registers users into it, and only the usersDn subtree can sign in.
  desired_config="$(jq -nc \
    --arg url "$SSO_LDAP_URL" --arg bindDn "$SSO_LDAP_BIND_DN" \
    --arg usersDn "$SSO_LDAP_USERS_DN" \
    --arg usernameAttr "${SSO_LDAP_USERNAME_ATTRIBUTE:-uid}" \
    --arg uuidAttr "${SSO_LDAP_UUID_ATTRIBUTE:-entryUUID}" \
    --arg objectClasses "${SSO_LDAP_USER_OBJECT_CLASSES:-inetOrgPerson}" \
    --arg vendor "${SSO_LDAP_VENDOR:-other}" \
    --arg searchFilter "${SSO_LDAP_SEARCH_FILTER:-}" \
    '{
       enabled: ["true"], priority: ["0"], editMode: ["READ_ONLY"],
       syncRegistrations: ["false"], vendor: [$vendor],
       usernameLDAPAttribute: [$usernameAttr], rdnLDAPAttribute: [$usernameAttr],
       uuidLDAPAttribute: [$uuidAttr], userObjectClasses: [$objectClasses],
       connectionUrl: [$url], usersDn: [$usersDn], authType: ["simple"],
       bindDn: [$bindDn], searchScope: ["2"], useTruststoreSpi: ["ldapsOnly"],
       connectionPooling: ["true"], pagination: ["true"],
       allowKerberosAuthentication: ["false"], batchSizeForSync: ["1000"],
       fullSyncPeriod: ["-1"], changedSyncPeriod: ["-1"],
       cachePolicy: ["DEFAULT"], importEnabled: ["true"],
       validatePasswordPolicy: ["false"], trustEmail: ["false"],
       usePasswordModifyExtendedOp: ["false"]
     } + (if $searchFilter == "" then {} else {customUserSearchFilter: [$searchFilter]} end)')"

  components="$(api GET '/components?type=org.keycloak.storage.UserStorageProvider')"
  current_ldap="$(printf '%s' "$components" | jq -c --arg n "$LDAP_NAME" \
    'map(select(.name == $n and .providerId == "ldap"))[0] // null')"
  # Compare without the bind credential (masked by Keycloak on read).
  ldap_matches="$(printf '%s' "$current_ldap" | jq -r --argjson want "$desired_config" \
    'if . == null then false
     else (. as $cur | ($want | to_entries
           | map(select(.value != ($cur.config[.key] // null))) | length) == 0)
     end | if . then "yes" else "no" end')"
  report "user federation $LDAP_NAME (READ_ONLY, import on login/sync)" \
    "$([ "$ldap_matches" = 'yes' ] && echo present || echo absent-or-drifted)" 'present'

  ldap_id="$(printf '%s' "$current_ldap" | jq -r '.id // empty')"
  if [ "$APPLY" = true ]; then
    write_config="$(printf '%s' "$desired_config" | jq -c --arg cred "$SSO_LDAP_BIND_CREDENTIAL" \
      '.bindCredential = [$cred]')"
    if [ -z "$ldap_id" ]; then
      api POST '/components' "$(jq -nc --arg name "$LDAP_NAME" --argjson config "$write_config" \
        '{name:$name, providerId:"ldap",
          providerType:"org.keycloak.storage.UserStorageProvider", config:$config}')" >/dev/null
      ldap_id="$(api GET '/components?type=org.keycloak.storage.UserStorageProvider' \
        | jq -r --arg n "$LDAP_NAME" 'map(select(.name == $n and .providerId == "ldap"))[0].id')"
      printf '          created.\n'
    elif [ "$ldap_matches" != 'yes' ]; then
      api PUT "/components/$ldap_id" "$(printf '%s' "$current_ldap" | jq -c \
        --argjson config "$write_config" '.config = $config')" >/dev/null
      printf '          applied.\n'
    fi
    unset write_config
  fi
  unset SSO_LDAP_BIND_CREDENTIAL

  # --- LDAP group -> Keycloak group -> Alcove admin role ---
  # The group mapper keeps membership in sync from the directory; the
  # Keycloak group of the same name carries the realm role `admin`, so the
  # directory group name stays the client's choice.
  printf '== LDAP group %s -> role admin ==\n' "$LDAP_ADMIN_GROUP"
  groups_json="$(api GET '/groups?max=200')"
  kc_group="$(printf '%s' "$groups_json" | jq -c --arg n "$LDAP_ADMIN_GROUP" \
    'map(select(.name == $n))[0] // null')"
  report "Keycloak group $LDAP_ADMIN_GROUP" \
    "$([ "$kc_group" = 'null' ] && echo absent || echo present)" 'present'
  if [ "$APPLY" = true ] && [ "$kc_group" = 'null' ]; then
    api POST '/groups' "$(jq -nc --arg n "$LDAP_ADMIN_GROUP" '{name:$n}')" >/dev/null
    kc_group="$(api GET '/groups?max=200' | jq -c --arg n "$LDAP_ADMIN_GROUP" \
      'map(select(.name == $n))[0]')"
    printf '          created.\n'
  fi
  if [ "$kc_group" != 'null' ]; then
    group_id="$(printf '%s' "$kc_group" | jq -r '.id')"
    has_role="$(api GET "/groups/$group_id/role-mappings/realm" \
      | jq -r 'map(select(.name == "admin")) | length')"
    report "  group $LDAP_ADMIN_GROUP carries realm role admin" \
      "$([ "$has_role" = '0' ] && echo no || echo yes)" 'yes'
    if [ "$APPLY" = true ] && [ "$has_role" = '0' ]; then
      admin_role="$(api GET '/roles/admin')"
      api POST "/groups/$group_id/role-mappings/realm" \
        "$(printf '%s' "$admin_role" | jq -c '[{id:.id, name:.name}]')" >/dev/null
      printf '          applied.\n'
    fi
  fi

  mapper_name='groupe-admin-ldap'
  desired_mapper_config="$(jq -nc --arg groupsDn "$SSO_LDAP_GROUPS_DN" \
    --arg groupClasses "${SSO_LDAP_GROUP_OBJECT_CLASSES:-groupOfNames}" \
    '{
       "groups.dn": [$groupsDn],
       "group.name.ldap.attribute": ["cn"],
       "group.object.classes": [$groupClasses],
       "membership.ldap.attribute": ["member"],
       "membership.attribute.type": ["DN"],
       "membership.user.ldap.attribute": ["uid"],
       "mode": ["READ_ONLY"],
       "user.roles.retrieve.strategy": ["LOAD_GROUPS_BY_MEMBER_ATTRIBUTE"],
       "memberof.ldap.attribute": ["memberOf"],
       "groups.path": ["/"],
       "drop.non.existing.groups.during.sync": ["true"],
       "preserve.group.inheritance": ["false"],
       "ignore.missing.groups": ["false"]
     }')"
  if [ -n "$ldap_id" ]; then
    sub_components="$(api GET "/components?parent=$ldap_id&type=org.keycloak.storage.ldap.mappers.LDAPStorageMapper")"
  else
    sub_components='[]'
  fi
  current_mapper="$(printf '%s' "$sub_components" | jq -c --arg n "$mapper_name" \
    'map(select(.name == $n and .providerId == "group-ldap-mapper"))[0] // null')"
  mapper_matches="$(printf '%s' "$current_mapper" | jq -r --argjson want "$desired_mapper_config" \
    'if . == null then false
     else (. as $cur | ($want | to_entries
           | map(select(.value != ($cur.config[.key] // null))) | length) == 0)
     end | if . then "yes" else "no" end')"
  report "mapper $mapper_name (groups under $SSO_LDAP_GROUPS_DN)" \
    "$([ "$mapper_matches" = 'yes' ] && echo present || echo absent-or-drifted)" 'present'
  if [ "$APPLY" = true ] && [ "$mapper_matches" != 'yes' ]; then
    if [ "$current_mapper" = 'null' ]; then
      api POST '/components' "$(jq -nc --arg name "$mapper_name" --arg parent "$ldap_id" \
        --argjson config "$desired_mapper_config" \
        '{name:$name, providerId:"group-ldap-mapper",
          providerType:"org.keycloak.storage.ldap.mappers.LDAPStorageMapper",
          parentId:$parent, config:$config}')" >/dev/null
    else
      mapper_id="$(printf '%s' "$current_mapper" | jq -r '.id')"
      api PUT "/components/$mapper_id" "$(printf '%s' "$current_mapper" | jq -c \
        --argjson config "$desired_mapper_config" '.config = $config')" >/dev/null
    fi
    printf '          applied.\n'
  fi

  # --- Initial sync (apply only): imports users/groups, proves bind+search ---
  if [ "$APPLY" = true ]; then
    printf '  sync    triggering full LDAP sync (import, read-only)...\n'
    sync_result="$(api POST "/user-storage/$ldap_id/sync?action=triggerFullSync")"
    printf '  sync    %s\n' "$(printf '%s' "$sync_result" | jq -c \
      '{added:.added, updated:.updated, removed:.removed, failed:.failed}')"
    mapper_id="$(api GET "/components?parent=$ldap_id&type=org.keycloak.storage.ldap.mappers.LDAPStorageMapper" \
      | jq -r --arg n "$mapper_name" 'map(select(.name == $n))[0].id // empty')"
    if [ -n "$mapper_id" ]; then
      # Group membership is also resolved at login
      # (LOAD_GROUPS_BY_MEMBER_ATTRIBUTE); the explicit mapper sync only
      # pre-imports it, so report a refusal instead of failing the run.
      group_sync_status="$(curl --silent --show-error --max-time 60 -o /tmp/.alcove-group-sync.json \
        -w '%{http_code}' -X POST \
        "$KC_URL/admin/realms/$REALM/user-storage/$ldap_id/mappers/$mapper_id/sync?direction=fedToKeycloak" \
        -H "Authorization: Bearer $KC_TOKEN")"
      if [ "$group_sync_status" = '200' ]; then
        printf '  sync    groups %s\n' "$(jq -c \
          '{added:.added, updated:.updated, removed:.removed, failed:.failed}' \
          /tmp/.alcove-group-sync.json)"
      else
        printf '  warn    group mapper sync refused (HTTP %s); membership will be\n' "$group_sync_status"
        printf '          resolved at each login instead. Verify with a test login.\n'
      fi
      rm -f /tmp/.alcove-group-sync.json
    fi
  else
    printf '  note    dry run: no sync. --apply triggers a full sync and reports counts.\n'
  fi
fi

printf '== %s ==\n' "$([ "$APPLY" = true ] && echo 'applied (re-run is idempotent)' || 'dry run only, nothing written; re-run with --apply')"
