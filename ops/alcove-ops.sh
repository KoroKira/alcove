#!/bin/sh
# Alcove IaC playbook (issue #266): one replayable entry point for
# installation and day-2 operations on the client's own infrastructure.
#
# Alcove is self-managed (free, MIT) or installed/managed by the operator
# on the client's infrastructure. Never a public SaaS, never user accounts
# on the publisher's infrastructure. This script therefore runs ON the
# client machine, inside the Alcove checkout, and only orchestrates the
# existing, already-tested building blocks -- it duplicates none of them:
#
#   install     -> scripts/install.sh install        (#258, idempotent)
#   harden      -> scripts/harden-keycloak-realm.sh  (dry-run by default)
#                  scripts/configure-keycloak-mfa.sh (dry-run by default)
#                  deploy/systemd/*.timer rendered for this checkout
#   backup      -> scripts/install.sh backup
#                  scripts/restore-drill.sh          (--verify)
#                  scripts/prune-backups.sh          (dry-run unless --apply)
#   supervision -> scripts/diagnostic-bundle.py --check (#270)
#   update      -> scripts/install.sh upgrade        (#271, auto-rollback)
#   rollback    -> scripts/install.sh rollback       (#271)
#   status      -> scripts/install.sh status
#
# Modes (Ansible-style):
#   --check    run every read-only verification for real, print every
#              mutating step without executing it. Changes nothing.
#   --dry-run  print everything, execute nothing at all.
# Mutating steps are also printed (prefixed "+") before they run, so the
# operator log always shows exactly what was done. Secrets are never read
# or printed here: the .env file is only stat'ed (existence, permissions).
#
# Configuration: environment variables, or a non-secret shell file
# (default ops/alcove-ops.conf, see ops/alcove-ops.conf.example;
# override with ALCOVE_OPS_CONFIG). Never put secrets in that file.
# Operator guide: docs/IAC_EXPLOITATION.md
set -eu
umask 077

OPS_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR=${ALCOVE_OPS_REPO:-$(dirname -- "$OPS_DIR")}

# --- configuration (environment wins over the config file) -----------------
CONFIG_FILE=${ALCOVE_OPS_CONFIG:-$OPS_DIR/alcove-ops.conf}
if [ -f "$CONFIG_FILE" ]; then
  # Remember environment values so they override the file.
  _env_domain=${ALCOVE_DOMAIN-} _env_auth=${ALCOVE_AUTH_DOMAIN-}
  _env_admin=${ALCOVE_ADMIN_EMAIL-} _env_image=${ALCOVE_IMAGE-}
  _env_tls=${ALCOVE_TLS-} _env_backup=${ALCOVE_BACKUP_DIR-}
  _env_envfile=${ALCOVE_ENV_FILE-}
  # shellcheck disable=SC1090
  . "$CONFIG_FILE"
  [ -n "$_env_domain" ] && ALCOVE_DOMAIN=$_env_domain
  [ -n "$_env_auth" ] && ALCOVE_AUTH_DOMAIN=$_env_auth
  [ -n "$_env_admin" ] && ALCOVE_ADMIN_EMAIL=$_env_admin
  [ -n "$_env_image" ] && ALCOVE_IMAGE=$_env_image
  [ -n "$_env_tls" ] && ALCOVE_TLS=$_env_tls
  [ -n "$_env_backup" ] && ALCOVE_BACKUP_DIR=$_env_backup
  [ -n "$_env_envfile" ] && ALCOVE_ENV_FILE=$_env_envfile
fi
ALCOVE_DOMAIN=${ALCOVE_DOMAIN-}
ALCOVE_AUTH_DOMAIN=${ALCOVE_AUTH_DOMAIN-}
ALCOVE_ADMIN_EMAIL=${ALCOVE_ADMIN_EMAIL-}
ALCOVE_IMAGE=${ALCOVE_IMAGE-}
ALCOVE_TLS=${ALCOVE_TLS-}
ALCOVE_BACKUP_DIR=${ALCOVE_BACKUP_DIR:-$REPO_DIR/backups}
ALCOVE_ENV_FILE=${ALCOVE_ENV_FILE:-$REPO_DIR/.env}
SYSTEMD_DIR=${ALCOVE_OPS_SYSTEMD_DIR:-/etc/systemd/system}
UNITS=${ALCOVE_OPS_UNITS:-"alcove-backup alcove-backup-prune alcove-restore-drill alcove-supervision-check"}

MODE=apply          # apply | check | dry-run
APPLY=false         # explicit --apply (harden units, prune)
VERIFY=false        # backup --verify (restore drill)
SKIP_BACKUP=false   # update --skip-backup (passed through, discouraged)
IMAGE_OPT=""

log()  { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage: ops/alcove-ops.sh <command> [--check|--dry-run] [options]

Commands (each delegates to the existing scripts, see header):
  plan         Print resolved configuration and the step list. Read-only.
  install      Install or converge the instance (idempotent).
  harden       Keycloak realm/MFA hardening + systemd timers.
               Read-only checks by default; --apply writes.
  backup       Take a verified backup now.
               --verify also runs the isolated restore drill.
               --apply additionally prunes old backups (retention policy).
  supervision  Host supervision check (exit 0 ok, 1 warning, 2 critical).
  update       Upgrade to --image <pinned-image> (backup + health gate +
               automatic rollback, see docs/VERSIONS_SUPPORT.md).
  rollback     Roll back to --image <previous-image>.
  status       Instance status.
  converge     install + harden --apply + supervision, in order.

Modes:
  --check      Read-only verifications run; mutating steps only printed.
  --dry-run    Everything printed, nothing executed.

Options:
  --image <image>   Pinned image for update/rollback (or ALCOVE_IMAGE).
  --apply           Authorise the writing part of harden/backup.
  --verify          With backup: isolated restore drill after the backup.
  --skip-backup     With update: skip the pre-upgrade backup (discouraged).

Configuration: environment or ops/alcove-ops.conf (non-secret only).
Guide: docs/IAC_EXPLOITATION.md
EOF
}

# --- execution helpers ------------------------------------------------------
# print_cmd <args...>: shell-quoted one-liner for the operator log.
print_cmd() {
  printf '+'
  for _a in "$@"; do printf ' %s' "$_a"; done
  printf '\n'
}
# run_mutating: executes unless --check/--dry-run.
run_mutating() {
  print_cmd "$@"
  if [ "$MODE" != apply ]; then
    log "  [$MODE] not executed"
    return 0
  fi
  "$@"
}
# run_readonly: executes unless --dry-run (in --check it really verifies).
run_readonly() {
  print_cmd "$@"
  if [ "$MODE" = dry-run ]; then
    log "  [dry-run] not executed"
    return 0
  fi
  "$@"
}

require_script() {
  [ -f "$REPO_DIR/$1" ] || die "missing $REPO_DIR/$1 -- run from an Alcove checkout"
}

# --- steps ------------------------------------------------------------------
cmd_plan() {
  log "Alcove IaC plan (issue #266) -- mode: $MODE"
  log "  checkout        : $REPO_DIR"
  log "  domain          : ${ALCOVE_DOMAIN:-<unset: set ALCOVE_DOMAIN>}"
  log "  auth domain     : ${ALCOVE_AUTH_DOMAIN:-<default auth.<domain>>}"
  log "  admin email     : ${ALCOVE_ADMIN_EMAIL:-<unset: set ALCOVE_ADMIN_EMAIL>}"
  log "  image           : ${ALCOVE_IMAGE:-<install.sh default; pin for production>}"
  log "  tls             : ${ALCOVE_TLS:-<install.sh default: caddy>}"
  log "  env file        : $ALCOVE_ENV_FILE (contents never read here)"
  log "  backup dir      : $ALCOVE_BACKUP_DIR"
  log "  systemd dir     : $SYSTEMD_DIR"
  log "  systemd timers  : $UNITS"
  if [ -f "$ALCOVE_ENV_FILE" ]; then
    log "  env file state  : present"
  else
    log "  env file state  : absent (first install will generate it, mode 600)"
  fi
  log "Steps: install -> harden -> backup(+verify) -> supervision;"
  log "       update/rollback on demand. 'converge' runs the first, second"
  log "       and fourth. Nothing here touches DNS, a cloud account, or any"
  log "       machine other than this one."
}

cmd_install() {
  require_script scripts/install.sh
  if [ ! -f "$ALCOVE_ENV_FILE" ]; then
    [ -n "$ALCOVE_DOMAIN" ] || die "first install needs ALCOVE_DOMAIN (see ops/alcove-ops.conf.example)"
    [ -n "$ALCOVE_ADMIN_EMAIL" ] || die "first install needs ALCOVE_ADMIN_EMAIL"
  fi
  set -- bash "$REPO_DIR/scripts/install.sh" install
  [ -n "$ALCOVE_DOMAIN" ] && set -- "$@" --domain "$ALCOVE_DOMAIN"
  [ -n "$ALCOVE_AUTH_DOMAIN" ] && set -- "$@" --auth-domain "$ALCOVE_AUTH_DOMAIN"
  [ -n "$ALCOVE_ADMIN_EMAIL" ] && set -- "$@" --admin-email "$ALCOVE_ADMIN_EMAIL"
  [ -n "$ALCOVE_TLS" ] && set -- "$@" --tls "$ALCOVE_TLS"
  [ -n "$ALCOVE_IMAGE" ] && set -- "$@" --image "$ALCOVE_IMAGE"
  # install.sh is idempotent: re-running converges, keeps .env/data/admin.
  run_mutating "$@"
}

# Render one systemd unit for this checkout: the shipped units point at
# /srv/alcove(/current) and /srv/backups/alcove; rewrite those prefixes.
render_unit() { # <src> <dst>
  sed -e "s|/srv/backups/alcove|$ALCOVE_BACKUP_DIR|g" \
      -e "s|/srv/alcove/current|$REPO_DIR|g" \
      -e "s|/srv/alcove|$REPO_DIR|g" "$1" > "$2"
}

cmd_harden() {
  require_script scripts/harden-keycloak-realm.sh
  require_script scripts/configure-keycloak-mfa.sh
  # .env permissions: presence and mode only, never the contents.
  if [ -f "$ALCOVE_ENV_FILE" ]; then
    _perms=$(stat -c '%a' "$ALCOVE_ENV_FILE" 2>/dev/null || stat -f '%Lp' "$ALCOVE_ENV_FILE")
    case "$_perms" in
      600|400) log "ok - $ALCOVE_ENV_FILE permissions $_perms" ;;
      *) warn "$ALCOVE_ENV_FILE permissions $_perms, expected 600 (chmod 600)" ;;
    esac
  else
    warn "$ALCOVE_ENV_FILE absent: run install first"
  fi
  # Keycloak hardening scripts are dry-run by default, --apply writes.
  if [ "$APPLY" = true ]; then
    run_mutating bash "$REPO_DIR/scripts/harden-keycloak-realm.sh" --apply
    run_mutating bash "$REPO_DIR/scripts/configure-keycloak-mfa.sh" --apply
  else
    run_readonly bash "$REPO_DIR/scripts/harden-keycloak-realm.sh"
    run_readonly bash "$REPO_DIR/scripts/configure-keycloak-mfa.sh"
  fi
  # systemd timers (backup, prune, restore drill, supervision).
  _tmp=$(mktemp -d)
  trap 'rm -rf "$_tmp"' EXIT INT TERM
  for _unit in $UNITS; do
    for _ext in service timer; do
      _src="$REPO_DIR/deploy/systemd/$_unit.$_ext"
      _dst="$SYSTEMD_DIR/$_unit.$_ext"
      [ -f "$_src" ] || die "missing unit $_src"
      render_unit "$_src" "$_tmp/$_unit.$_ext"
      if [ -f "$_dst" ] && cmp -s "$_tmp/$_unit.$_ext" "$_dst"; then
        log "ok - $_dst already up to date"
      elif [ "$APPLY" = true ]; then
        run_mutating install -m 644 "$_tmp/$_unit.$_ext" "$_dst"
      else
        log "would install $_dst (re-run harden with --apply)"
      fi
    done
  done
  if [ "$APPLY" = true ]; then
    if [ "$SYSTEMD_DIR" = /etc/systemd/system ] && command -v systemctl >/dev/null 2>&1; then
      run_mutating systemctl daemon-reload
      for _unit in $UNITS; do
        run_mutating systemctl enable --now "$_unit.timer"
      done
    else
      log "note: units written to $SYSTEMD_DIR; systemctl not run"
      log "      (non-standard systemd dir or systemctl absent)"
    fi
  fi
  rm -rf "$_tmp"
  trap - EXIT INT TERM
}

cmd_backup() {
  require_script scripts/install.sh
  run_mutating bash "$REPO_DIR/scripts/install.sh" backup
  if [ "$VERIFY" = true ]; then
    require_script scripts/restore-drill.sh
    # Isolated restore of the newest backup into a throwaway PostgreSQL;
    # never touches the production database (docs/BACKUPS.md). Classified
    # mutating for --check purposes because it starts containers.
    print_cmd env "BACKUP_DIR=$ALCOVE_BACKUP_DIR" sh "$REPO_DIR/scripts/restore-drill.sh"
    if [ "$MODE" = apply ]; then
      BACKUP_DIR=$ALCOVE_BACKUP_DIR sh "$REPO_DIR/scripts/restore-drill.sh"
    else
      log "  [$MODE] not executed"
    fi
  fi
  # Retention: prune-backups.sh is dry-run by default and refuses to delete
  # the last verified backup; --apply here is the only way to really prune.
  require_script scripts/prune-backups.sh
  if [ "$APPLY" = true ]; then
    print_cmd env "BACKUP_DIR=$ALCOVE_BACKUP_DIR" sh "$REPO_DIR/scripts/prune-backups.sh" --apply
    if [ "$MODE" = apply ]; then
      BACKUP_DIR=$ALCOVE_BACKUP_DIR sh "$REPO_DIR/scripts/prune-backups.sh" --apply
    else
      log "  [$MODE] not executed"
    fi
  else
    print_cmd env "BACKUP_DIR=$ALCOVE_BACKUP_DIR" sh "$REPO_DIR/scripts/prune-backups.sh"
    if [ "$MODE" = dry-run ]; then
      log "  [dry-run] not executed"
    else
      BACKUP_DIR=$ALCOVE_BACKUP_DIR sh "$REPO_DIR/scripts/prune-backups.sh"
    fi
  fi
}

cmd_supervision() {
  require_script scripts/diagnostic-bundle.py
  set -- python3 "$REPO_DIR/scripts/diagnostic-bundle.py" --check \
    --env-file "$ALCOVE_ENV_FILE" --backup-dir "$ALCOVE_BACKUP_DIR"
  [ -n "$ALCOVE_DOMAIN" ] && set -- "$@" --domain "$ALCOVE_DOMAIN"
  run_readonly "$@"
}

cmd_update() {
  require_script scripts/install.sh
  _image=${IMAGE_OPT:-$ALCOVE_IMAGE}
  [ -n "$_image" ] || die "update needs --image <pinned-image> (digest or sha-<commit> tag, docs/VERSIONS_SUPPORT.md)"
  set -- bash "$REPO_DIR/scripts/install.sh" upgrade --image "$_image"
  [ "$SKIP_BACKUP" = true ] && set -- "$@" --skip-backup
  run_mutating "$@"
}

cmd_rollback() {
  require_script scripts/install.sh
  _image=${IMAGE_OPT:-$ALCOVE_IMAGE}
  [ -n "$_image" ] || die "rollback needs --image <previous-image> (see runtime-image.txt in a backup)"
  run_mutating bash "$REPO_DIR/scripts/install.sh" rollback --image "$_image"
}

cmd_status() {
  require_script scripts/install.sh
  run_readonly bash "$REPO_DIR/scripts/install.sh" status
}

cmd_converge() {
  cmd_install
  APPLY=true
  cmd_harden
  cmd_supervision
}

# --- arguments ---------------------------------------------------------------
[ $# -ge 1 ] || { usage >&2; exit 2; }
COMMAND=$1; shift
while [ $# -gt 0 ]; do
  case "$1" in
    --check) MODE=check; shift ;;
    --dry-run) MODE=dry-run; shift ;;
    --apply) APPLY=true; shift ;;
    --verify) VERIFY=true; shift ;;
    --skip-backup) SKIP_BACKUP=true; shift ;;
    --image) [ $# -ge 2 ] || die "--image needs a value"; IMAGE_OPT=$2; shift 2 ;;
    -h|--help|help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

case "$COMMAND" in
  plan) cmd_plan ;;
  install) cmd_install ;;
  harden) cmd_harden ;;
  backup) cmd_backup ;;
  supervision) cmd_supervision ;;
  update) cmd_update ;;
  rollback) cmd_rollback ;;
  status) cmd_status ;;
  converge) cmd_converge ;;
  -h|--help|help) usage ;;
  *) usage >&2; die "unknown command: $COMMAND" ;;
esac
