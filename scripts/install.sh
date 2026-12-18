#!/usr/bin/env bash
# Alcove reproducible installation for a fresh VM (client self-managed or
# installed/managed by the operator on the client's own infrastructure).
# Alcove is never offered as a public SaaS: this script installs one private
# instance, invitation-only, on the machine where it runs.
#
# One command from a fresh clone:
#   bash scripts/install.sh --domain alcove.example.org \
#       --auth-domain auth.example.org --admin-email admin@example.org
#
# It is idempotent: re-running it keeps the existing .env, secrets, data and
# admin account, and only converges what is missing. Secrets are generated
# locally and never printed. See docs/INSTALL_CLIENT.md for the operator
# guide, prerequisites, limits (SMTP, models) and recovery procedures.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="${ALCOVE_ENV_FILE:-$PROJECT_DIR/.env}"
CREDENTIALS_FILE="$PROJECT_DIR/initial-admin-credentials.txt"
COMPOSE_BASE="$PROJECT_DIR/docker-compose.codicam.yml"
COMPOSE_INSTALL="$PROJECT_DIR/docker-compose.install.yml"
COMPOSE_BUILD="$PROJECT_DIR/docker-compose.install-build.yml"

COMMAND="install"
DRY_RUN=false
DOMAIN=""
AUTH_DOMAIN=""
ADMIN_EMAIL=""
ADMIN_USERNAME="admin"
ADMIN_NAME="Alcove Admin"
TLS_MODE="caddy"            # caddy (ACME) | internal (local CA) | external (own proxy)
TLS_EXPLICIT=false
ACME_EMAIL=""
ALCOVE_IMAGE_OPT=""
BUILD_FROM_SOURCE=false
PULL_POLICY=""
DATA_DIR_OPT=""
BACKUP_DIR_OPT=""
PROJECT_OPT=""
APP_PORT_OPT=""
KEYCLOAK_PORT_OPT=""
HTTP_PORT_OPT=""
HTTPS_PORT_OPT=""
PULL_MODELS=false
SKIP_BACKUP=false
BACKUP_TIMER="auto"         # auto | yes | no
FORCE_BACKUP_TIMER=false
SMTP_HOST=""
SMTP_PORT="587"
SMTP_USER=""
SMTP_FROM=""
SMTP_SSL=false
SMTP_STARTTLS=true
PURGE=false
CONFIRM_PURGE=false
ROLLBACK_IMAGE=""

log()  { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  bash scripts/install.sh [install] --domain <host> --admin-email <email> [options]
  bash scripts/install.sh status
  bash scripts/install.sh backup
  bash scripts/install.sh upgrade --image <new-image> [--skip-backup]
  bash scripts/install.sh rollback --image <previous-image>
  bash scripts/install.sh uninstall [--purge --confirm-purge] [--dry-run]

Install options:
  --domain <host>          Public Alcove hostname (required on first install)
  --auth-domain <host>     Public Keycloak hostname (default: auth.<domain>)
  --admin-email <email>    First Alcove admin account (required on first install)
  --admin-username <name>  Admin username (default: admin)
  --admin-name <name>      Admin display name (default: "Alcove Admin")
  --tls caddy|internal|external
                           caddy: automatic Let's Encrypt HTTPS (default,
                             needs public DNS + ports 80/443 reachable)
                           internal: Caddy local CA, for LAN/test only
                           external: no bundled proxy, bring your own HTTPS
  --acme-email <email>     Let's Encrypt contact (default: admin email)
  --image <image>          Pinned Alcove image (default: ghcr.io/korokira/alcove:main;
                             pin a published sha-<commit> tag for production)
  --build                  Build the Alcove image from this source tree instead
  --pull-policy <policy>   Compose pull policy for pad (e.g. never for a local image)
  --data-dir <path>        Persistent data (default: <repo>/data)
  --backup-dir <path>      Backups (default: <repo>/backups)
  --project <name>         Compose project name (default: alcove)
  --app-port <port>        Loopback Alcove port (default: 8000)
  --keycloak-port <port>   Loopback Keycloak port (default: 8080)
  --http-port <port>       Public HTTP port for Caddy (default: 80)
  --https-port <port>      Public HTTPS port for Caddy (default: 443)
  --pull-models            Also download the Ollama models (several GB)
  --skip-backup            Skip the initial verified backup
  --no-backup-timer        Do not install the daily systemd backup timer
  --force-backup-timer     Replace an existing alcove-backup systemd unit
  --smtp-host <host>       Configure Keycloak SMTP (enables password reset)
  --smtp-port <port>       SMTP port (default: 587)
  --smtp-user <user>       SMTP username; password via env ALCOVE_SMTP_PASSWORD
  --smtp-from <email>      SMTP From address (default: admin email)
  --smtp-ssl               SMTP over implicit TLS (usually port 465)
  --no-smtp-starttls       Disable SMTP STARTTLS
  --dry-run                Print the plan and write only the .env file; no Docker

Uninstall stops the stack and keeps data, backups and .env. --purge also
deletes DATA_DIR, and only with --confirm-purge and the install marker.
EOF
}

# ---------------------------------------------------------------- arguments
if [ $# -gt 0 ]; then
  case "$1" in
    install|status|backup|upgrade|rollback|uninstall) COMMAND="$1"; shift ;;
    -h|--help|help) usage; exit 0 ;;
    -*) COMMAND="install" ;;
    *) die "Unknown command: $1 (try --help)" ;;
  esac
fi
while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="${2:?--domain needs a value}"; shift 2 ;;
    --auth-domain) AUTH_DOMAIN="${2:?--auth-domain needs a value}"; shift 2 ;;
    --admin-email) ADMIN_EMAIL="${2:?--admin-email needs a value}"; shift 2 ;;
    --admin-username) ADMIN_USERNAME="${2:?--admin-username needs a value}"; shift 2 ;;
    --admin-name) ADMIN_NAME="${2:?--admin-name needs a value}"; shift 2 ;;
    --tls) TLS_MODE="${2:?--tls needs a value}"; TLS_EXPLICIT=true; shift 2 ;;
    --acme-email) ACME_EMAIL="${2:?--acme-email needs a value}"; shift 2 ;;
    --image) ALCOVE_IMAGE_OPT="${2:?--image needs a value}"; shift 2 ;;
    --build) BUILD_FROM_SOURCE=true; shift ;;
    --pull-policy) PULL_POLICY="${2:?--pull-policy needs a value}"; shift 2 ;;
    --data-dir) DATA_DIR_OPT="${2:?--data-dir needs a value}"; shift 2 ;;
    --backup-dir) BACKUP_DIR_OPT="${2:?--backup-dir needs a value}"; shift 2 ;;
    --project) PROJECT_OPT="${2:?--project needs a value}"; shift 2 ;;
    --app-port) APP_PORT_OPT="${2:?--app-port needs a value}"; shift 2 ;;
    --keycloak-port) KEYCLOAK_PORT_OPT="${2:?--keycloak-port needs a value}"; shift 2 ;;
    --http-port) HTTP_PORT_OPT="${2:?--http-port needs a value}"; shift 2 ;;
    --https-port) HTTPS_PORT_OPT="${2:?--https-port needs a value}"; shift 2 ;;
    --pull-models) PULL_MODELS=true; shift ;;
    --skip-backup) SKIP_BACKUP=true; shift ;;
    --no-backup-timer) BACKUP_TIMER="no"; shift ;;
    --force-backup-timer) FORCE_BACKUP_TIMER=true; shift ;;
    --smtp-host) SMTP_HOST="${2:?--smtp-host needs a value}"; shift 2 ;;
    --smtp-port) SMTP_PORT="${2:?--smtp-port needs a value}"; shift 2 ;;
    --smtp-user) SMTP_USER="${2:?--smtp-user needs a value}"; shift 2 ;;
    --smtp-from) SMTP_FROM="${2:?--smtp-from needs a value}"; shift 2 ;;
    --smtp-ssl) SMTP_SSL=true; SMTP_STARTTLS=false; shift ;;
    --no-smtp-starttls) SMTP_STARTTLS=false; shift ;;
    --purge) PURGE=true; shift ;;
    --confirm-purge) CONFIRM_PURGE=true; shift ;;
    --dry-run) DRY_RUN=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
done
# rollback reuses --image
ROLLBACK_IMAGE="$ALCOVE_IMAGE_OPT"

# ------------------------------------------------------------------ helpers
valid_host() {
  case "$1" in
    ''|.*|*.|*..*|*[!A-Za-z0-9.-]*) return 1 ;;
    *.*) return 0 ;;
    *) return 1 ;;
  esac
}
valid_port() {
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  [ "$1" -ge 1 ] && [ "$1" -le 65535 ]
}
valid_email() {
  case "$1" in *@*.*) return 0 ;; *) return 1 ;; esac
}
gen_secret() { openssl rand -hex 32; }

# Read one KEY=value from the env file without sourcing it (no code execution,
# no secret printed). Prints the value; used only for non-secret keys and for
# emptiness checks on secrets.
env_get() {
  [ -r "$ENV_FILE" ] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed "s/^'//; s/'\$//"
}
# Replace or append KEY=value atomically, keeping 0600. Value is never printed.
env_set() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
  if [ -r "$ENV_FILE" ]; then
    grep -v "^${key}=" "$ENV_FILE" > "$tmp" || true
  fi
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
}
is_placeholder() {
  case "$1" in ''|CHANGE_ME*|your_*|*REPLACE_WITH*) return 0 ;; *) return 1 ;; esac
}

compose_files() {
  # Colon-separated list understood by scripts/setup.sh and backup-codicam.sh.
  local files="$COMPOSE_BASE"
  if [ "$TLS_MODE" != "external" ]; then files="$files:$COMPOSE_INSTALL"; fi
  if [ "$BUILD_FROM_SOURCE" = true ]; then files="$files:$COMPOSE_BUILD"; fi
  printf '%s' "$files"
}
compose() {
  local args=() f
  local IFS=':'
  for f in $(compose_files); do args+=(-f "$f"); done
  unset IFS
  docker compose --env-file "$ENV_FILE" -p "$COMPOSE_PROJECT" "${args[@]}" "$@"
}

load_existing_env() {
  # Non-secret configuration already chosen by a previous run wins; flags may
  # only repeat it, never silently repoint a live instance.
  EXISTING_FRONTEND_URL="$(env_get FRONTEND_URL)"
  EXISTING_OIDC_URL="$(env_get OIDC_SERVER_URL)"
  COMPOSE_PROJECT="${PROJECT_OPT:-$(env_get COMPOSE_PROJECT_NAME)}"
  COMPOSE_PROJECT="${COMPOSE_PROJECT:-alcove}"
  DATA_DIR="${DATA_DIR_OPT:-$(env_get DATA_DIR)}"
  DATA_DIR="${DATA_DIR:-$PROJECT_DIR/data}"
  BACKUP_DIR="${BACKUP_DIR_OPT:-$(env_get BACKUP_DIR)}"
  BACKUP_DIR="${BACKUP_DIR:-$PROJECT_DIR/backups}"
  APP_PORT="${APP_PORT_OPT:-$(env_get APP_PORT)}"; APP_PORT="${APP_PORT:-8000}"
  KEYCLOAK_PORT="${KEYCLOAK_PORT_OPT:-$(env_get KEYCLOAK_PORT)}"; KEYCLOAK_PORT="${KEYCLOAK_PORT:-8080}"
  HTTP_PORT="${HTTP_PORT_OPT:-$(env_get HTTP_PORT)}"; HTTP_PORT="${HTTP_PORT:-80}"
  HTTPS_PORT="${HTTPS_PORT_OPT:-$(env_get HTTPS_PORT)}"; HTTPS_PORT="${HTTPS_PORT:-443}"
  INGRESS_NETWORK="$(env_get INGRESS_NETWORK)"
  INGRESS_NETWORK="${INGRESS_NETWORK:-${COMPOSE_PROJECT}-ingress}"
  # On re-runs without --tls, keep the mode recorded in the env file.
  if [ -n "$(env_get ALCOVE_TLS_MODE)" ] && [ "$TLS_EXPLICIT" != true ]; then
    TLS_MODE="$(env_get ALCOVE_TLS_MODE)"
  fi
}

check_prereqs() {
  local dep
  for dep in docker curl jq openssl; do
    command -v "$dep" >/dev/null 2>&1 || die "Missing dependency: $dep (see docs/INSTALL_CLIENT.md)"
  done
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is required (docker compose version)."
  if [ "$DRY_RUN" != true ]; then
    docker info >/dev/null 2>&1 || die "Cannot reach the Docker daemon. Start Docker and check this user may use it (Docker access equals host admin)."
  fi
  case "$(uname -s)" in
    Linux) ;;
    *) warn "Tested on Linux VMs; this host is $(uname -s)." ;;
  esac
  # Disk / RAM are warnings: a small VM still installs, it just runs slower.
  local free_kb mem_kb
  free_kb="$(df -Pk "$PROJECT_DIR" 2>/dev/null | awk 'NR==2 {print $4}')"
  if [ -n "${free_kb:-}" ] && [ "$free_kb" -lt 10485760 ]; then
    warn "Less than 10 GB free on the install filesystem; images, models and backups need room."
  fi
  mem_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || true)"
  if [ -n "${mem_kb:-}" ] && [ "$mem_kb" -lt 3800000 ]; then
    warn "Less than 4 GB RAM detected; Alcove + Keycloak + Ollama will be tight (8 GB recommended)."
  fi
}

port_busy() {
  # True if something already accepts TCP on 127.0.0.1:$1.
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}
check_ports() {
  [ "$DRY_RUN" = true ] && return 0
  # If our own stack is already running, its ports are expected to be busy.
  if [ -n "$(compose ps -a -q pad 2>/dev/null || true)" ]; then return 0; fi
  local p
  for p in "$APP_PORT" "$KEYCLOAK_PORT"; do
    if port_busy "$p"; then
      die "Port $p is already in use on 127.0.0.1. Choose another with --app-port/--keycloak-port; do not kill the other service blindly."
    fi
  done
  if [ "$TLS_MODE" != "external" ]; then
    for p in "$HTTP_PORT" "$HTTPS_PORT"; do
      if port_busy "$p"; then
        die "Port $p is already in use. Caddy needs it for HTTPS/ACME. Free it, pick --http-port/--https-port (ACME then needs external forwarding), or use --tls external with your existing proxy."
      fi
    done
  fi
}

# ------------------------------------------------------------- env creation
write_env_file() {
  local frontend_url="https://$DOMAIN" oidc_url="https://$AUTH_DOMAIN"
  local image="$ALCOVE_IMAGE_OPT"
  if [ "$BUILD_FROM_SOURCE" = true ]; then
    image="${image:-alcove:local}"
  else
    image="${image:-ghcr.io/korokira/alcove:main}"
  fi
  local pull_policy="$PULL_POLICY"
  if [ "$BUILD_FROM_SOURCE" = true ]; then pull_policy="${pull_policy:-never}"; fi
  pull_policy="${pull_policy:-always}"
  # The installer copies the selected Caddyfile into DATA_DIR (owned by the
  # caddy uid) so the proxy never depends on clone directory permissions.
  local caddyfile="$DATA_DIR/caddy/Caddyfile"
  local acme_email="${ACME_EMAIL:-$ADMIN_EMAIL}"
  acme_email="${acme_email:-admin@$DOMAIN}"
  local trusted=""
  [ "$TLS_MODE" != "external" ] && trusted="$INGRESS_SUBNET"

  local tmp
  tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
  {
    printf '%s\n' "# Alcove instance configuration, generated by scripts/install.sh."
    printf '%s\n' "# Contains secrets: keep 0600, never commit, never paste in a ticket."
    printf 'COMPOSE_PROJECT_NAME=%s\n' "$COMPOSE_PROJECT"
    printf 'ALCOVE_IMAGE=%s\n' "$image"
    printf 'ALCOVE_PULL_POLICY=%s\n' "$pull_policy"
    printf 'ALCOVE_TLS_MODE=%s\n' "$TLS_MODE"
    printf 'INGRESS_NETWORK=%s\n' "$INGRESS_NETWORK"
    printf 'APP_PORT=%s\n' "$APP_PORT"
    printf 'KEYCLOAK_PORT=%s\n' "$KEYCLOAK_PORT"
    printf 'HTTP_PORT=%s\n' "$HTTP_PORT"
    printf 'HTTPS_PORT=%s\n' "$HTTPS_PORT"
    printf 'FRONTEND_HOST=%s\n' "$DOMAIN"
    printf 'AUTH_HOST=%s\n' "$AUTH_DOMAIN"
    printf 'ACME_EMAIL=%s\n' "$acme_email"
    printf 'CADDYFILE=%s\n' "$caddyfile"
    printf 'FRONTEND_URL=%s\n' "$frontend_url"
    printf 'ALLOWED_ORIGINS=%s\n' "$frontend_url"
    printf 'ALLOWED_HOSTS=%s,localhost,127.0.0.1,pad\n' "$DOMAIN"
    printf 'ALCOVE_TRUSTED_PROXY_IPS=%s\n' "$trusted"
    printf 'REGISTRATION_CONTACT_EMAIL=%s\n' "$ADMIN_EMAIL"
    printf 'OIDC_SERVER_URL=%s\n' "$oidc_url"
    printf 'DATA_DIR=%s\n' "$DATA_DIR"
    printf 'BACKUP_DIR=%s\n' "$BACKUP_DIR"
    printf 'BACKUP_KEEP_DAYS=14\n'
    printf 'BACKUP_PRUNE=false\n'
    printf 'POSTGRES_USER=pad\nPOSTGRES_DB=pad\n'
    printf 'POSTGRES_PASSWORD=%s\n' "$(gen_secret)"
    printf 'REDIS_PASSWORD=%s\n' "$(gen_secret)"
    printf 'KEYCLOAK_DB_USER=keycloak\nKEYCLOAK_DB_NAME=keycloak\n'
    printf 'KEYCLOAK_DB_PASSWORD=%s\n' "$(gen_secret)"
    printf 'KEYCLOAK_ADMIN=admin\n'
    printf 'KEYCLOAK_ADMIN_PASSWORD=%s\n' "$(gen_secret)"
    printf 'OIDC_REALM=alcove\nOIDC_CLIENT_ID=alcove\n'
    # scripts/setup.sh creates the client and replaces this without printing it.
    printf 'OIDC_CLIENT_SECRET=CHANGE_ME_GENERATED_BY_SETUP\n'
    printf 'OLLAMA_DEFAULT_MODEL=llama3.2\n'
    printf 'MCP_OAUTH_ENABLED=false\nRAG_PGVECTOR=false\n'
  } > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
  log "Wrote $ENV_FILE (0600, secrets generated locally, not displayed)."
}

converge_existing_env() {
  # Fill placeholder secrets only when the matching data cannot exist yet;
  # changing a database password under an initialized database would lock
  # the instance out of its own data.
  local key value datadir
  for key in POSTGRES_PASSWORD REDIS_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_ADMIN_PASSWORD; do
    value="$(env_get "$key")"
    if is_placeholder "$value"; then
      case "$key" in
        POSTGRES_PASSWORD) datadir="$DATA_DIR/postgres" ;;
        KEYCLOAK_DB_PASSWORD) datadir="$DATA_DIR/keycloak-postgres" ;;
        *) datadir="" ;;
      esac
      if [ -n "$datadir" ] && [ -d "$datadir" ] && [ -n "$(ls -A "$datadir" 2>/dev/null)" ]; then
        die "$key is a placeholder but $datadir already contains a database. Restore the original .env from backup instead of generating a new secret."
      fi
      env_set "$key" "$(gen_secret)"
      log "Generated a local secret for $key (not displayed)."
    fi
  done
  # Keep recorded non-secret settings in sync with explicit flags.
  [ "$TLS_MODE" != "external" ] && env_set CADDYFILE "$DATA_DIR/caddy/Caddyfile"
  [ -n "$ALCOVE_IMAGE_OPT" ] && env_set ALCOVE_IMAGE "$ALCOVE_IMAGE_OPT"
  [ -n "$PULL_POLICY" ] && env_set ALCOVE_PULL_POLICY "$PULL_POLICY"
  if [ "$BUILD_FROM_SOURCE" = true ]; then
    [ -z "$ALCOVE_IMAGE_OPT" ] && env_set ALCOVE_IMAGE "alcove:local"
    [ -z "$PULL_POLICY" ] && env_set ALCOVE_PULL_POLICY "never"
  fi
  chmod 600 "$ENV_FILE"
}

prepare_dirs() {
  mkdir -p "$DATA_DIR"/{postgres,keycloak-postgres,redis,pads,cache,ollama,caddy/data,caddy/config} "$BACKUP_DIR"
  if [ "$TLS_MODE" = "internal" ]; then
    cp "$PROJECT_DIR/deploy/caddy/Caddyfile.internal" "$DATA_DIR/caddy/Caddyfile"
  elif [ "$TLS_MODE" = "caddy" ]; then
    cp "$PROJECT_DIR/deploy/caddy/Caddyfile" "$DATA_DIR/caddy/Caddyfile"
  fi
  chmod 700 "$DATA_DIR" "$BACKUP_DIR" 2>/dev/null || true
  # pad, ollama and caddy run as uid 10001. Redis entrypoint stays root
  # Group = operator group + setgid, so the operator can still read backups
  # and purge without root while containers own the files they create.
  # Redis cannot fix its own bind mount: cap_drop ALL in the compose keeps
  # its entrypoint as root without DAC_OVERRIDE, so the directory must be
  # root-owned or appendonly fails with Permission denied. Postgres
  # entrypoints (no cap_drop) chown their directories themselves.
  local gid; gid="$(id -g)"
  if [ "$(id -u)" = "0" ]; then
    chown -R "10001:$gid" "$DATA_DIR/pads" "$DATA_DIR/cache" "$DATA_DIR/ollama" "$DATA_DIR/caddy" 2>/dev/null || true
    chown -R "0:$gid" "$DATA_DIR/redis" 2>/dev/null || true
    chmod 2770 "$DATA_DIR/pads" "$DATA_DIR/cache" "$DATA_DIR/ollama" "$DATA_DIR/caddy" "$DATA_DIR/redis" 2>/dev/null || true
  elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo chown -R "10001:$gid" "$DATA_DIR/pads" "$DATA_DIR/cache" "$DATA_DIR/ollama" "$DATA_DIR/caddy" 2>/dev/null || true
    sudo chown -R "0:$gid" "$DATA_DIR/redis" 2>/dev/null || true
    sudo chmod 2770 "$DATA_DIR/pads" "$DATA_DIR/cache" "$DATA_DIR/ollama" "$DATA_DIR/caddy" "$DATA_DIR/redis" 2>/dev/null || true
  else
    warn "Cannot chown data subdirectories to the container uids (no root/sudo); containers may fail to write. Re-run with sudo available or chown $DATA_DIR/{pads,cache,ollama,caddy} to 10001 and $DATA_DIR/redis to root."
  fi
  if [ ! -e "$DATA_DIR/.alcove-install" ]; then
    printf 'project=%s\ndomain=%s\ncreated=%s\n' "$COMPOSE_PROJECT" "$DOMAIN" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$DATA_DIR/.alcove-install"
    chmod 600 "$DATA_DIR/.alcove-install"
  fi
}

ensure_ingress_network() {
  INGRESS_SUBNET="${ALCOVE_INGRESS_SUBNET:-172.30.0.0/24}"
  if docker network inspect "$INGRESS_NETWORK" >/dev/null 2>&1; then
    local subnet
    subnet="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "$INGRESS_NETWORK" 2>/dev/null || true)"
    [ -n "$subnet" ] && INGRESS_SUBNET="$subnet"
    log "Reusing Docker network $INGRESS_NETWORK ($INGRESS_SUBNET)."
    return 0
  fi
  if docker network create --subnet "$INGRESS_SUBNET" "$INGRESS_NETWORK" >/dev/null 2>&1; then
    log "Created Docker network $INGRESS_NETWORK ($INGRESS_SUBNET)."
  else
    # Subnet already used on this host: let Docker pick, then record reality.
    docker network create "$INGRESS_NETWORK" >/dev/null
    INGRESS_SUBNET="$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "$INGRESS_NETWORK")"
    log "Created Docker network $INGRESS_NETWORK ($INGRESS_SUBNET; preferred subnet was taken)."
  fi
}

# ---------------------------------------------------------------- Keycloak
kc_token() {
  local kc_url="http://127.0.0.1:$KEYCLOAK_PORT"
  # Trusted operator-owned file, shell-compatible assignments (see SETUP.md).
  local admin_user admin_password
  admin_user="$(env_get KEYCLOAK_ADMIN)"; admin_user="${admin_user:-admin}"
  admin_password="$(sed -n 's/^KEYCLOAK_ADMIN_PASSWORD=//p' "$ENV_FILE" | tail -n 1)"
  curl --fail --silent --show-error --max-time 20 -X POST \
    "$kc_url/realms/master/protocol/openid-connect/token" \
    --data-urlencode "username=$admin_user" \
    --data-urlencode "password=$admin_password" \
    --data-urlencode 'grant_type=password' \
    --data-urlencode 'client_id=admin-cli' | jq -er '.access_token'
}

ensure_admin_user() {
  [ -n "$ADMIN_EMAIL" ] || { log "No --admin-email given; skipping admin account step."; return 0; }
  local kc_url="http://127.0.0.1:$KEYCLOAK_PORT" realm="alcove" token
  token="$(kc_token)"
  # Alcove admin = realm role "admin" (realm_access.roles in the token).
  if ! curl --fail --silent --max-time 20 "$kc_url/admin/realms/$realm/roles/admin" \
       -H "Authorization: Bearer $token" >/dev/null 2>&1; then
    jq -n '{name:"admin",description:"Alcove administrator"}' |
      curl --fail --silent --show-error --max-time 20 -X POST \
        "$kc_url/admin/realms/$realm/roles" \
        -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
        --data-binary @- >/dev/null
    log "Created Keycloak realm role 'admin'."
  fi
  local user_id
  user_id="$(curl --fail --silent --show-error --max-time 20 \
    "$kc_url/admin/realms/$realm/users?username=$ADMIN_USERNAME&exact=true" \
    -H "Authorization: Bearer $token" | jq -r '.[0].id // empty')"
  if [ -z "$user_id" ]; then
    local first_name="${ADMIN_NAME%% *}" last_name="${ADMIN_NAME#* }"
    [ "$last_name" = "$ADMIN_NAME" ] && last_name="Admin"
    local temp_password
    temp_password="$(openssl rand -base64 24 | tr -d '\n')"
    jq -n --arg u "$ADMIN_USERNAME" --arg e "$ADMIN_EMAIL" \
      --arg f "$first_name" --arg l "$last_name" --arg p "$temp_password" \
      '{username:$u,email:$e,firstName:$f,lastName:$l,enabled:true,emailVerified:true,
        credentials:[{type:"password",value:$p,temporary:true}]}' |
      curl --fail --silent --show-error --max-time 20 -X POST \
        "$kc_url/admin/realms/$realm/users" \
        -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
        --data-binary @- >/dev/null
    {
      printf 'Alcove initial admin account (delete this file after first login)\n'
      printf 'URL: https://%s\n' "$DOMAIN"
      printf 'Username: %s\n' "$ADMIN_USERNAME"
      printf 'Email: %s\n' "$ADMIN_EMAIL"
      printf 'Temporary password: %s\n' "$temp_password"
      printf 'You will be asked to choose a new password at first login.\n'
    } > "$CREDENTIALS_FILE"
    chmod 600 "$CREDENTIALS_FILE"
    unset temp_password
    user_id="$(curl --fail --silent --show-error --max-time 20 \
      "$kc_url/admin/realms/$realm/users?username=$ADMIN_USERNAME&exact=true" \
      -H "Authorization: Bearer $token" | jq -r '.[0].id // empty')"
    log "Created admin account '$ADMIN_USERNAME'. Temporary password written to $CREDENTIALS_FILE (0600, not displayed)."
  else
    log "Admin account '$ADMIN_USERNAME' already exists; password left unchanged."
  fi
  [ -n "$user_id" ] || die "Could not find admin user after creation."
  local role_json
  role_json="$(curl --fail --silent --show-error --max-time 20 \
    "$kc_url/admin/realms/$realm/roles/admin" -H "Authorization: Bearer $token")"
  printf '[%s]' "$role_json" |
    curl --fail --silent --show-error --max-time 20 -X POST \
      "$kc_url/admin/realms/$realm/users/$user_id/role-mappings/realm" \
      -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
      --data-binary @- >/dev/null
  log "Admin role assigned to '$ADMIN_USERNAME'."
  unset token
}

configure_smtp() {
  [ -n "$SMTP_HOST" ] || return 0
  local kc_url="http://127.0.0.1:$KEYCLOAK_PORT" realm="alcove" token
  token="$(kc_token)"
  local from="${SMTP_FROM:-$ADMIN_EMAIL}"
  # Merge over the live realm representation, never a blind replace.
  local response_file http_code
  response_file="$(mktemp)"
  http_code="$(curl --fail --silent --show-error --max-time 20 "$kc_url/admin/realms/$realm" \
    -H "Authorization: Bearer $token" |
    jq --arg host "$SMTP_HOST" --arg port "$SMTP_PORT" --arg from "$from" \
       --arg user "$SMTP_USER" --arg password "${ALCOVE_SMTP_PASSWORD:-}" \
       --argjson ssl "$SMTP_SSL" --argjson starttls "$SMTP_STARTTLS" \
       '.resetPasswordAllowed = true
        | .smtpServer = ({host:$host, port:$port, from:$from,
            fromDisplayName:"Alcove", ssl:($ssl|tostring),
            starttls:($starttls|tostring), auth:(($user|length>0)|tostring)}
            + (if ($user|length>0) then {user:$user, password:$password} else {} end))' |
    curl --silent --show-error --max-time 20 -X PUT \
      "$kc_url/admin/realms/$realm" \
      -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
      --data-binary @- -o "$response_file" -w '%{http_code}')"
  unset token
  if [ "$http_code" != "204" ]; then
    cat "$response_file" >&2; rm -f "$response_file"
    die "Keycloak rejected the SMTP configuration (HTTP $http_code, response above)."
  fi
  rm -f "$response_file"
  log "Keycloak SMTP configured for $SMTP_HOST; password reset enabled. Send a test reset before relying on it."
}

# ------------------------------------------------------------------- health
wait_healthy() {
  local deadline=$((SECONDS + 300)) health=""
  log "Waiting for Alcove to become healthy (up to 5 minutes)..."
  while [ "$SECONDS" -lt "$deadline" ]; do
    local cid
    cid="$(compose ps -a -q pad 2>/dev/null || true)"
    if [ -n "$cid" ]; then
      health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || echo unknown)"
      [ "$health" = "healthy" ] && break
      if [ "$health" = "unhealthy" ]; then
        compose logs --tail 50 pad >&2 || true
        die "Alcove container is unhealthy. Logs above; data is untouched. Fix the cause and re-run install (idempotent), or uninstall to stop the stack."
      fi
    fi
    sleep 3
  done
  [ "$health" = "healthy" ] || die "Alcove did not become healthy in 5 minutes. Check: docker compose --env-file $ENV_FILE -p $COMPOSE_PROJECT -f $COMPOSE_BASE ps / logs pad. Re-running install is safe."
  curl --fail --silent --max-time 10 "http://127.0.0.1:$APP_PORT/api/app/config" >/dev/null \
    || die "Alcove answers on the container healthcheck but not on http://127.0.0.1:$APP_PORT/api/app/config"
  curl --fail --silent --max-time 10 \
    "http://127.0.0.1:$KEYCLOAK_PORT/realms/alcove/.well-known/openid-configuration" >/dev/null \
    || die "Keycloak realm discovery failed on http://127.0.0.1:$KEYCLOAK_PORT"
  log "Health: pad healthy, app config and Keycloak discovery answer locally."
}

check_https() {
  case "$TLS_MODE" in
    internal)
      curl --fail --silent --insecure --max-time 15 \
        --resolve "$DOMAIN:$HTTPS_PORT:127.0.0.1" "https://$DOMAIN:$HTTPS_PORT/api/app/config" >/dev/null \
        || die "HTTPS via Caddy (internal CA) failed for $DOMAIN:$HTTPS_PORT. Check: docker compose ... logs caddy"
      curl --fail --silent --insecure --max-time 15 \
        --resolve "$AUTH_DOMAIN:$HTTPS_PORT:127.0.0.1" \
        "https://$AUTH_DOMAIN:$HTTPS_PORT/realms/alcove/.well-known/openid-configuration" >/dev/null \
        || die "HTTPS via Caddy (internal CA) failed for $AUTH_DOMAIN:$HTTPS_PORT."
      log "Health: HTTPS answers for both hostnames (internal CA, test/LAN only)."
      ;;
    caddy)
      local _attempt
      for _attempt in $(seq 1 40); do
        if curl --fail --silent --max-time 10 "https://$DOMAIN/api/app/config" >/dev/null 2>&1 \
           && curl --fail --silent --max-time 10 \
              "https://$AUTH_DOMAIN/realms/alcove/.well-known/openid-configuration" >/dev/null 2>&1; then
          log "Health: public HTTPS answers for $DOMAIN and $AUTH_DOMAIN."
          return 0
        fi
        sleep 3
      done
      compose logs --tail 30 caddy >&2 || true
      die "Public HTTPS is not answering yet. The stack is running; the usual cause is DNS for $DOMAIN / $AUTH_DOMAIN not pointing at this VM, or ports 80/443 blocked upstream. Fix DNS/firewall, then re-run install (idempotent) to re-check. Caddy logs above."
      ;;
    external)
      warn "TLS is external: point your HTTPS proxy at 127.0.0.1:$APP_PORT ($DOMAIN) and 127.0.0.1:$KEYCLOAK_PORT ($AUTH_DOMAIN), preserving Host and X-Forwarded-* headers, then verify https://$DOMAIN yourself."
      ;;
  esac
}

run_initial_backup() {
  [ "$SKIP_BACKUP" = true ] && { log "Skipping initial backup (--skip-backup)."; return 0; }
  log "Creating and verifying the initial backup..."
  local out backup_dir
  out="$(ALCOVE_PROJECT_DIR="$PROJECT_DIR" ALCOVE_ENV_FILE="$ENV_FILE" \
    ALCOVE_COMPOSE_FILE="$(compose_files)" ALCOVE_COMPOSE_PROJECT="$COMPOSE_PROJECT" \
    bash "$SCRIPT_DIR/backup-codicam.sh")"
  printf '%s\n' "$out"
  backup_dir="$(printf '%s\n' "$out" | sed -n 's/^Backup complete: //p' | tail -n 1)"
  [ -n "$backup_dir" ] || die "Backup script did not report a directory."
  (cd "$backup_dir" && sha256sum -c SHA256SUMS >/dev/null) \
    || die "Initial backup checksum verification failed in $backup_dir"
  log "Initial backup verified: $backup_dir"
  warn "The backup contains secrets and personal data. Copy it encrypted off this VM; a backup on the same disk is not a backup."
}

install_backup_timer() {
  [ "$BACKUP_TIMER" = "no" ] && { log "Daily backup timer not installed (--no-backup-timer)."; return 0; }
  if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
    warn "systemd not detected: schedule scripts/backup-codicam.sh daily yourself (see docs/INSTALL_CLIENT.md)."
    return 0
  fi
  local unit=/etc/systemd/system/alcove-backup.service
  if [ -e "$unit" ] && ! grep -qF "$PROJECT_DIR/scripts/backup-codicam.sh" "$unit" \
     && [ "$FORCE_BACKUP_TIMER" != true ]; then
    warn "An alcove-backup.service already exists for another install; leaving it untouched. Re-run with --force-backup-timer to replace it."
    return 0
  fi
  local sudo=""
  if [ "$(id -u)" != "0" ]; then
    if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
      sudo="sudo"
    else
      warn "No passwordless sudo: daily backup timer not installed. Commands are in docs/INSTALL_CLIENT.md."
      return 0
    fi
  fi
  local tmpdir
  tmpdir="$(mktemp -d)"
  cat > "$tmpdir/alcove-backup.service" <<EOF
[Unit]
Description=Create and verify the daily Alcove backup
Wants=docker.service
After=docker.service

[Service]
Type=oneshot
User=root
UMask=0077
Nice=10
Environment=ALCOVE_PROJECT_DIR=$PROJECT_DIR
Environment=ALCOVE_ENV_FILE=$ENV_FILE
Environment=ALCOVE_COMPOSE_FILE=$(compose_files)
Environment=ALCOVE_COMPOSE_PROJECT=$COMPOSE_PROJECT
ExecStart=$PROJECT_DIR/scripts/backup-codicam.sh
EOF
  cat > "$tmpdir/alcove-backup.timer" <<'EOF'
[Unit]
Description=Daily Alcove backup schedule

[Timer]
OnCalendar=*-*-* 03:17:00
Persistent=true
RandomizedDelaySec=5m
Unit=alcove-backup.service

[Install]
WantedBy=timers.target
EOF
  $sudo install -o root -g root -m 644 "$tmpdir/alcove-backup.service" /etc/systemd/system/alcove-backup.service
  $sudo install -o root -g root -m 644 "$tmpdir/alcove-backup.timer" /etc/systemd/system/alcove-backup.timer
  rm -rf "$tmpdir"
  $sudo systemctl daemon-reload
  $sudo systemctl enable --now alcove-backup.timer >/dev/null
  log "Daily backup timer installed (03:17, Persistent)."
}

# ------------------------------------------------------------------ commands
cmd_install() {
  case "$TLS_MODE" in caddy|internal|external) ;; *) die "--tls must be caddy, internal or external" ;; esac
  load_existing_env
  local first_install=false
  [ -r "$ENV_FILE" ] || first_install=true

  if [ -n "$DOMAIN" ]; then
    valid_host "$DOMAIN" || die "Invalid --domain: $DOMAIN"
    if [ -n "$EXISTING_FRONTEND_URL" ] && [ "$EXISTING_FRONTEND_URL" != "https://$DOMAIN" ]; then
      die "This install already serves $EXISTING_FRONTEND_URL. Refusing to repoint it to $DOMAIN; edit $ENV_FILE deliberately if that is really intended."
    fi
  elif [ -n "$EXISTING_FRONTEND_URL" ]; then
    DOMAIN="${EXISTING_FRONTEND_URL#https://}"
  else
    die "--domain is required on first install."
  fi
  if [ -n "$AUTH_DOMAIN" ]; then
    valid_host "$AUTH_DOMAIN" || die "Invalid --auth-domain: $AUTH_DOMAIN"
    if [ -n "$EXISTING_OIDC_URL" ] && [ "$EXISTING_OIDC_URL" != "https://$AUTH_DOMAIN" ]; then
      die "This install already uses $EXISTING_OIDC_URL for Keycloak. Refusing to repoint it."
    fi
  elif [ -n "$EXISTING_OIDC_URL" ]; then
    AUTH_DOMAIN="${EXISTING_OIDC_URL#https://}"
  else
    AUTH_DOMAIN="auth.$DOMAIN"
  fi
  [ "$DOMAIN" != "$AUTH_DOMAIN" ] || die "--domain and --auth-domain must differ."
  if [ "$first_install" = true ] && [ -z "$ADMIN_EMAIL" ]; then
    die "--admin-email is required on first install (first Alcove admin account)."
  fi
  [ -z "$ADMIN_EMAIL" ] || valid_email "$ADMIN_EMAIL" || die "Invalid --admin-email: $ADMIN_EMAIL"
  case "$ADMIN_USERNAME" in *[!A-Za-z0-9_.-]*|'') die "Invalid --admin-username: $ADMIN_USERNAME" ;; esac
  for p in "$APP_PORT" "$KEYCLOAK_PORT" "$HTTP_PORT" "$HTTPS_PORT" "$SMTP_PORT"; do
    valid_port "$p" || die "Invalid port: $p"
  done
  if [ -n "$SMTP_USER" ] && [ -z "${ALCOVE_SMTP_PASSWORD:-}" ]; then
    die "--smtp-user given but ALCOVE_SMTP_PASSWORD is not set in the environment (never pass it as an argument)."
  fi
  case "$DATA_DIR" in /*) ;; *) die "--data-dir must be an absolute path" ;; esac
  case "$BACKUP_DIR" in /*) ;; *) die "--backup-dir must be an absolute path" ;; esac
  case "$DATA_DIR" in /|/home|/srv) die "Refusing unsafe --data-dir: $DATA_DIR" ;; esac

  check_prereqs

  log "Alcove install plan:"
  log "  Alcove:   https://$DOMAIN (loopback port $APP_PORT)"
  log "  Keycloak: https://$AUTH_DOMAIN (loopback port $KEYCLOAK_PORT)"
  log "  TLS:      $TLS_MODE"
  log "  Project:  $COMPOSE_PROJECT   Data: $DATA_DIR   Backups: $BACKUP_DIR"
  log "  Admin:    ${ADMIN_EMAIL:-<existing, unchanged>}"
  if [ "$TLS_MODE" = "caddy" ]; then
    log "  DNS for both hostnames must point at this VM and ports $HTTP_PORT/$HTTPS_PORT must be reachable for Let's Encrypt."
  fi

  if [ "$DRY_RUN" = true ]; then
    INGRESS_SUBNET="${ALCOVE_INGRESS_SUBNET:-172.30.0.0/24}"
    if [ "$first_install" = true ]; then
      write_env_file
    else
      log "Dry run: $ENV_FILE exists and would be kept (placeholder secrets filled only if data is empty)."
    fi
    log "Dry run: would create network $INGRESS_NETWORK, run scripts/setup.sh, ensure admin, health-check, initial backup. No Docker command was run."
    return 0
  fi

  check_ports
  ensure_ingress_network
  if [ "$first_install" = true ]; then
    write_env_file
  else
    converge_existing_env
    log "Keeping existing $ENV_FILE, data and secrets."
  fi
  prepare_dirs
  compose config --quiet || die "Compose configuration is invalid; see output above. Nothing was started."

  log "Starting the stack (first run pulls images; this is the slow part)..."
  ALCOVE_ENV_FILE="$ENV_FILE" \
  ALCOVE_COMPOSE_FILE="$(compose_files)" \
  ALCOVE_COMPOSE_PROJECT="$COMPOSE_PROJECT" \
    bash "$SCRIPT_DIR/setup.sh"

  if [ "$TLS_MODE" != "external" ]; then
    compose up -d caddy
  fi
  ensure_admin_user
  configure_smtp
  if [ "$PULL_MODELS" = true ]; then
    log "Downloading Ollama models (several GB)..."
    compose exec -T ollama ollama pull llama3.2
    compose exec -T ollama ollama pull nomic-embed-text
  fi
  wait_healthy
  check_https
  run_initial_backup
  install_backup_timer

  log ""
  log "Alcove is installed: https://$DOMAIN"
  if [ -r "$CREDENTIALS_FILE" ]; then
    log "First login: username '$ADMIN_USERNAME', temporary password in $CREDENTIALS_FILE"
    log "Delete that file after the first login and password change."
  fi
  log "Accounts are invitation-only; public registration is disabled."
  if [ -z "$SMTP_HOST" ]; then
    log "SMTP is not configured: password reset / email verification stay disabled until you configure it (docs/INSTALL_CLIENT.md)."
  fi
  if [ "$PULL_MODELS" != true ]; then
    log "AI models are not downloaded yet; chat/RAG stay unavailable until:"
    log "  docker compose --env-file .env -p $COMPOSE_PROJECT -f docker-compose.codicam.yml exec ollama ollama pull llama3.2"
    log "  (and nomic-embed-text; or re-run install with --pull-models)"
  fi
  compose ps
}

cmd_status() {
  load_existing_env
  [ -r "$ENV_FILE" ] || die "No $ENV_FILE: Alcove is not installed here yet."
  DOMAIN="${EXISTING_FRONTEND_URL#https://}"
  AUTH_DOMAIN="${EXISTING_OIDC_URL#https://}"
  compose ps
  log "Pinned image: $(env_get ALCOVE_IMAGE)"
  local version
  version="$(curl --fail --silent --max-time 10 \
    "http://127.0.0.1:$APP_PORT/api/ops/health" 2>/dev/null \
    | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
  log "Running version/build: ${version:-unknown (app not answering)}"
  log "Support window for your version: support.json / docs/VERSIONS_SUPPORT.md"
  if curl --fail --silent --max-time 10 "http://127.0.0.1:$APP_PORT/api/app/config" >/dev/null; then
    log "App config: OK (http://127.0.0.1:$APP_PORT)"
  else
    warn "App config: NOT answering on 127.0.0.1:$APP_PORT"
  fi
  if curl --fail --silent --max-time 10 \
    "http://127.0.0.1:$KEYCLOAK_PORT/realms/alcove/.well-known/openid-configuration" >/dev/null; then
    log "Keycloak discovery: OK"
  else
    warn "Keycloak discovery: NOT answering"
  fi
  local latest
  latest="$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20??-*' 2>/dev/null | sort | tail -n 1)"
  log "Latest backup: ${latest:-none found in $BACKUP_DIR}"
  log "URL: https://$DOMAIN"
}

cmd_backup() {
  load_existing_env
  [ -r "$ENV_FILE" ] || die "No $ENV_FILE: Alcove is not installed here yet."
  SKIP_BACKUP=false
  run_initial_backup
}

cmd_upgrade() {
  # Supported upgrade path (issue #271, docs/VERSIONS_SUPPORT.md):
  # verified backup first, previous image recorded, app container only,
  # health gate, automatic rollback to the previous image on failure.
  # Databases and data are never touched.
  load_existing_env
  [ -r "$ENV_FILE" ] || die "No $ENV_FILE: Alcove is not installed here yet."
  [ -n "$ROLLBACK_IMAGE" ] || die "upgrade needs --image <new-image> (pin a stable release: digest or sha-<commit> tag, see docs/VERSIONS_SUPPORT.md)."
  local previous
  previous="$(env_get ALCOVE_IMAGE)"
  [ -n "$previous" ] || die "No ALCOVE_IMAGE in $ENV_FILE: cannot record the current image for rollback."
  if [ "$ROLLBACK_IMAGE" = "$previous" ]; then
    die "Already running $previous: nothing to upgrade. Pick the new stable image."
  fi
  case "$ROLLBACK_IMAGE" in
    *:main|*:latest|*:main@*|*:latest@*)
      warn "Floating tag $ROLLBACK_IMAGE: you will not know exactly which build you run. Pin a digest or sha-<commit> tag (docs/VERSIONS_SUPPORT.md)." ;;
  esac
  if [ "$DRY_RUN" = true ]; then
    log "Dry run: would back up, then set ALCOVE_IMAGE from $previous to $ROLLBACK_IMAGE, restart pad only, wait for health, and roll back automatically to $previous if health fails. Databases and data untouched."
    return 0
  fi
  if [ "$SKIP_BACKUP" = true ]; then
    warn "Skipping the pre-upgrade backup (--skip-backup): rollback restores the image, not data written by the new version."
  else
    run_initial_backup
  fi
  cp "$ENV_FILE" "$ENV_FILE.pre-upgrade-$(date -u +%Y%m%dT%H%M%SZ)"
  chmod 600 "$ENV_FILE".pre-upgrade-*
  env_set ALCOVE_IMAGE "$ROLLBACK_IMAGE"
  log "Upgrading Alcove image: $previous -> $ROLLBACK_IMAGE (data and databases untouched)."
  if ! compose pull pad; then
    env_set ALCOVE_IMAGE "$previous"
    die "Pull of $ROLLBACK_IMAGE failed; ALCOVE_IMAGE restored to $previous, nothing was restarted."
  fi
  compose up -d --no-deps pad
  DOMAIN="${EXISTING_FRONTEND_URL#https://}"
  AUTH_DOMAIN="${EXISTING_OIDC_URL#https://}"
  if ( wait_healthy ); then
    log "Upgrade complete: now running $ROLLBACK_IMAGE."
    log "Rollback if needed: bash scripts/install.sh rollback --image $previous"
    log "Previous .env kept next to $ENV_FILE (contains secrets, delete when sure)."
    return 0
  fi
  warn "New image did not become healthy: rolling back automatically to $previous."
  env_set ALCOVE_IMAGE "$previous"
  compose up -d --no-deps pad
  if ( wait_healthy ); then
    die "Upgrade to $ROLLBACK_IMAGE failed its health check and was rolled back to $previous (healthy again). Data untouched; pre-upgrade backup and .env copy kept."
  fi
  die "Upgrade to $ROLLBACK_IMAGE failed AND rollback to $previous did not become healthy. Data untouched; restore from the pre-upgrade backup (docs/BACKUPS.md) and check compose logs."
}

cmd_rollback() {
  load_existing_env
  [ -r "$ENV_FILE" ] || die "No $ENV_FILE: Alcove is not installed here yet."
  [ -n "$ROLLBACK_IMAGE" ] || die "rollback needs --image <previous-image> (see runtime-image.txt in a backup)."
  local previous
  previous="$(env_get ALCOVE_IMAGE)"
  if [ "$DRY_RUN" = true ]; then
    log "Dry run: would set ALCOVE_IMAGE from $previous to $ROLLBACK_IMAGE and restart pad only. Databases and data untouched."
    return 0
  fi
  cp "$ENV_FILE" "$ENV_FILE.pre-rollback-$(date -u +%Y%m%dT%H%M%SZ)"
  chmod 600 "$ENV_FILE".pre-rollback-*
  env_set ALCOVE_IMAGE "$ROLLBACK_IMAGE"
  log "Rolling Alcove image back: $previous -> $ROLLBACK_IMAGE (data and databases untouched)."
  warn "If the newer version changed the database schema, an image rollback alone may not be compatible; see SETUP.md before proceeding in production."
  compose pull pad || warn "Pull failed; continuing if the image is already present locally."
  compose up -d --no-deps pad
  DOMAIN="${EXISTING_FRONTEND_URL#https://}"
  AUTH_DOMAIN="${EXISTING_OIDC_URL#https://}"
  wait_healthy
  log "Rollback complete. Previous .env kept next to $ENV_FILE (contains secrets, delete when sure)."
}

cmd_uninstall() {
  load_existing_env
  [ -r "$ENV_FILE" ] || die "No $ENV_FILE: nothing to uninstall here."
  if [ "$PURGE" = true ] && [ "$CONFIRM_PURGE" != true ]; then
    die "--purge deletes $DATA_DIR and requires --confirm-purge as well. Nothing was done."
  fi
  if [ "$DRY_RUN" = true ]; then
    log "Dry run: would stop project $COMPOSE_PROJECT (containers and backend network only)."
    log "Dry run: data ($DATA_DIR), backups ($BACKUP_DIR) and $ENV_FILE would be kept."
    [ "$PURGE" = true ] && log "Dry run: --purge would then delete $DATA_DIR (marker-checked). Backups and .env still kept."
    return 0
  fi
  log "Stopping Alcove project $COMPOSE_PROJECT (data, backups and .env are kept)..."
  compose down
  log "Stack stopped. Kept: $DATA_DIR, $BACKUP_DIR, $ENV_FILE"
  log "The external ingress network $INGRESS_NETWORK was left in place; remove it manually only if nothing else uses it."
  if [ "$PURGE" = true ]; then
    [ -r "$DATA_DIR/.alcove-install" ] || die "Refusing to purge $DATA_DIR: no .alcove-install marker. Delete it manually if you are sure."
    grep -q "^project=$COMPOSE_PROJECT\$" "$DATA_DIR/.alcove-install" \
      || die "Refusing to purge $DATA_DIR: marker belongs to another project."
    case "$DATA_DIR" in /|/home|/srv|'') die "Refusing unsafe purge path: $DATA_DIR" ;; esac
    if ! rm -rf -- "$DATA_DIR" 2>/dev/null; then
      # Container-owned files (postgres/redis uids) need root to delete.
      if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
        sudo rm -rf -- "$DATA_DIR"
      else
        die "Purge incomplete (container-owned files remain in $DATA_DIR). Remove it with sudo rm -rf if you are sure."
      fi
    fi
    log "Purged $DATA_DIR. Backups ($BACKUP_DIR) and $ENV_FILE were kept; delete them manually to fully erase this instance."
  fi
}

case "$COMMAND" in
  install) cmd_install ;;
  status) cmd_status ;;
  backup) cmd_backup ;;
  upgrade) cmd_upgrade ;;
  rollback) cmd_rollback ;;
  uninstall) cmd_uninstall ;;
esac
