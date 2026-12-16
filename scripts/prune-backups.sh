#!/bin/sh
# Host-side retention for Alcove backups (issue #110).
#
# Replaces the old cron that ran `docker exec alcove-backup-1 ...` against
# a container that no longer exists and failed silently while
# /srv/backups/alcove grew unbounded (35 GB measured 2026-12-16: 23 daily
# dirs / 14 GB, 55 predeploy dirs / 12 GB, 33 flat dumps / 9.4 GB).
# This script runs on the host, is dry-run by default, exits non-zero on
# any error (so systemd OnFailure alerting can see it), and never touches
# anything it does not recognise.
#
# Usage:
#   BACKUP_DIR=/srv/backups/alcove scripts/prune-backups.sh          # dry-run
#   BACKUP_DIR=/srv/backups/alcove scripts/prune-backups.sh --apply
#
# Safety gates, all checked before anything is removed:
#   - the newest timestamped daily backup must exist and verify
#     (alcove.dump + keycloak.dump non-empty, SHA256SUMS if present, and
#     `pg_restore --list` on both dumps); if it does not, prune nothing
#     and exit 1. The last verified backup is therefore never deleted.
#   - minimum age floor: nothing younger than BACKUP_MIN_AGE_DAYS
#     (default 7, values below 7 are refused) is ever eligible, however
#     small the keep-days settings are.
#   - BACKUP_SKIP_VERIFY=1 is honoured in dry-run only (loud warning);
#     combined with --apply it is refused.
#
# Policy:
#   - daily dirs 20??-??-??T??????Z older than BACKUP_KEEP_DAYS (14) are
#     removed, but the BACKUP_KEEP_MIN (7) newest are always kept;
#   - predeploy-* dirs that contain alcove.dump and are older than
#     BACKUP_PREDEPLOY_KEEP_DAYS (7) are removed, but the
#     BACKUP_PREDEPLOY_KEEP_MIN (5) newest such dirs are always kept.
#     predeploy dirs without alcove.dump (env snapshots, notes) and any
#     name containing "env" are never touched;
#   - flat legacy files pad-*.dump, keycloak-*.dump, alcove-*.dump,
#     pads-*.tar.gz older than BACKUP_KEEP_DAYS are removed, but the
#     newest file of each prefix group is always kept;
#   - everything else is left untouched.
#
# Optional: BACKUP_PRUNE_LOG=/path/log appends every line to that file.
# BACKUP_VERIFY_CMD=/path/cmd overrides dump verification (called once
# per dump file, must exit 0); used by scripts/test-prune-backups.sh.
set -eu

APPLY=false
[ "${1:-}" = "--apply" ] && APPLY=true
[ $# -le 1 ] || { echo "Usage: $0 [--apply]" >&2; exit 2; }
if [ "$APPLY" = false ] && [ -n "${1:-}" ]; then
  echo "Usage: $0 [--apply]" >&2; exit 2
fi

BACKUP_ROOT=${BACKUP_DIR:?BACKUP_DIR must be set}
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
KEEP_MIN=${BACKUP_KEEP_MIN:-7}
MIN_AGE_DAYS=${BACKUP_MIN_AGE_DAYS:-7}
PREDEPLOY_KEEP_DAYS=${BACKUP_PREDEPLOY_KEEP_DAYS:-7}
PREDEPLOY_KEEP_MIN=${BACKUP_PREDEPLOY_KEEP_MIN:-5}
for v in "$KEEP_DAYS" "$KEEP_MIN" "$MIN_AGE_DAYS" \
         "$PREDEPLOY_KEEP_DAYS" "$PREDEPLOY_KEEP_MIN"; do
  case "$v" in ''|*[!0-9]*) echo "keep/min-age values must be integers" >&2; exit 2 ;; esac
done
[ "$KEEP_MIN" -ge 1 ] || { echo "BACKUP_KEEP_MIN must be >= 1" >&2; exit 2; }
[ "$PREDEPLOY_KEEP_MIN" -ge 1 ] || { echo "BACKUP_PREDEPLOY_KEEP_MIN must be >= 1" >&2; exit 2; }
[ "$MIN_AGE_DAYS" -ge 7 ] || { echo "Refusing BACKUP_MIN_AGE_DAYS=$MIN_AGE_DAYS (< 7): minimum-age floor" >&2; exit 2; }
case "$BACKUP_ROOT" in /*) ;; *) echo "BACKUP_DIR must be absolute" >&2; exit 2 ;; esac
case "$BACKUP_ROOT" in
  /|/home|/srv|/srv/backups|/etc|/usr|/var|"")
    echo "Refusing unsafe BACKUP_DIR: $BACKUP_ROOT" >&2; exit 2 ;;
esac
[ -d "$BACKUP_ROOT" ] || { echo "BACKUP_DIR not a directory: $BACKUP_ROOT" >&2; exit 1; }
[ ! -L "$BACKUP_ROOT" ] || { echo "Refusing symlinked BACKUP_DIR: $BACKUP_ROOT" >&2; exit 2; }
if [ "$APPLY" = true ] && [ "${BACKUP_SKIP_VERIFY:-}" = "1" ]; then
  echo "Refusing --apply with BACKUP_SKIP_VERIFY=1" >&2; exit 2
fi

# Effective ages: the minimum-age floor always wins.
EFF_KEEP_DAYS=$KEEP_DAYS
[ "$EFF_KEEP_DAYS" -lt "$MIN_AGE_DAYS" ] && EFF_KEEP_DAYS=$MIN_AGE_DAYS
EFF_PREDEPLOY_DAYS=$PREDEPLOY_KEEP_DAYS
[ "$EFF_PREDEPLOY_DAYS" -lt "$MIN_AGE_DAYS" ] && EFF_PREDEPLOY_DAYS=$MIN_AGE_DAYS

LOG_FILE=${BACKUP_PRUNE_LOG:-}
if [ -n "$LOG_FILE" ]; then
  log_parent=$(dirname -- "$LOG_FILE")
  [ -d "$log_parent" ] || { echo "BACKUP_PRUNE_LOG parent missing: $log_parent" >&2; exit 1; }
fi
log() {
  line="$(date -u +%Y-%m-%dT%H:%M:%SZ) prune-backups: $*"
  echo "$line"
  [ -z "$LOG_FILE" ] || echo "$line" >> "$LOG_FILE"
}

# --- Gate: newest daily backup must exist and verify -------------------
NEWEST=$(ls -1 "$BACKUP_ROOT" \
  | grep -E '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' \
  | sort -r | head -n 1 || true)
[ -n "$NEWEST" ] || { log "ERROR no timestamped daily backup in $BACKUP_ROOT; pruning nothing"; exit 1; }
NEWEST_DIR="$BACKUP_ROOT/$NEWEST"
for dump in alcove.dump keycloak.dump; do
  [ -s "$NEWEST_DIR/$dump" ] || { log "ERROR newest backup $NEWEST missing/empty $dump; pruning nothing"; exit 1; }
done

verify_dump() {
  # $1 = dump path inside a backup dir, $2 = its dir, $3 = basename
  if [ -n "${BACKUP_VERIFY_CMD:-}" ]; then
    "$BACKUP_VERIFY_CMD" "$1" >/dev/null
  elif command -v pg_restore >/dev/null 2>&1; then
    pg_restore --list "$1" >/dev/null
  elif command -v docker >/dev/null 2>&1; then
    docker run --rm -v "$2:/backup:ro" \
      postgres:16.16-bookworm@sha256:cd0e9518bda5f2ea667ff84d22795d089720c883f288e215d97ce57437e8ef37 \
      pg_restore --list "/backup/$3" >/dev/null
  else
    echo "no pg_restore and no docker available to verify dumps" >&2
    return 1
  fi
}

if [ "${BACKUP_SKIP_VERIFY:-}" = "1" ]; then
  log "WARNING BACKUP_SKIP_VERIFY=1: newest backup $NEWEST NOT verified (dry-run only)"
else
  if [ -r "$NEWEST_DIR/SHA256SUMS" ]; then
    (cd "$NEWEST_DIR" && sha256sum -c SHA256SUMS >/dev/null) \
      || { log "ERROR checksum mismatch in newest backup $NEWEST; pruning nothing"; exit 1; }
  fi
  for dump in alcove.dump keycloak.dump; do
    verify_dump "$NEWEST_DIR/$dump" "$NEWEST_DIR" "$dump" \
      || { log "ERROR pg_restore --list failed on $NEWEST/$dump; pruning nothing"; exit 1; }
  done
  log "newest backup verified (pg_restore --list): $NEWEST"
fi

# --- Protected sets ------------------------------------------------------
# KEEP_MIN newest daily dirs (lexical sort = chronological for UTC stamps).
PROTECTED_DAILY=$(ls -1 "$BACKUP_ROOT" \
  | grep -E '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' \
  | sort -r | head -n "$KEEP_MIN" || true)

# Newest predeploy dirs containing alcove.dump, by mtime.
PROTECTED_PREDEPLOY=$(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
    -name 'predeploy-*' ! -name '*env*' \
    -exec test -f '{}/alcove.dump' ';' -printf '%T@ %f\n' \
  | sort -rn | head -n "$PREDEPLOY_KEEP_MIN" | cut -d' ' -f2- || true)

# Newest flat file of each prefix group, by mtime.
PROTECTED_FLAT=""
for prefix in 'pad-*.dump' 'keycloak-*.dump' 'alcove-*.dump' 'pads-*.tar.gz'; do
  newest_flat=$(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type f \
      -name "$prefix" -printf '%T@ %f\n' \
    | sort -rn | head -n 1 | cut -d' ' -f2- || true)
  [ -z "$newest_flat" ] || PROTECTED_FLAT="$PROTECTED_FLAT
$newest_flat"
done

is_protected() {
  # $1 = basename, $2 = newline-separated protected list
  case "
$2
" in
    *"
$1
"*) return 0 ;;
    *) return 1 ;;
  esac
}

# --- Candidates ----------------------------------------------------------
CANDIDATES=$(mktemp)
trap 'rm -f "$CANDIDATES"' EXIT INT TERM
{
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
    -name '20??-??-??T??????Z' -mtime "+$EFF_KEEP_DAYS" -print
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
    -name 'predeploy-*' ! -name '*env*' \
    -exec test -f '{}/alcove.dump' ';' \
    -mtime "+$EFF_PREDEPLOY_DAYS" -print
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type f \
    \( -name 'pad-*.dump' -o -name 'keycloak-*.dump' \
       -o -name 'alcove-*.dump' -o -name 'pads-*.tar.gz' \) \
    -mtime "+$EFF_KEEP_DAYS" -print
} | sort > "$CANDIDATES"

removed=0
kept_protected=0
bytes=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  base=$(basename -- "$path")
  if is_protected "$base" "$PROTECTED_DAILY" \
     || is_protected "$base" "$PROTECTED_PREDEPLOY" \
     || is_protected "$base" "$PROTECTED_FLAT"; then
    kept_protected=$((kept_protected + 1))
    log "keep (protected newest): $path"
    continue
  fi
  size=$(du -sb -- "$path" | cut -f1)
  bytes=$((bytes + size))
  if [ "$APPLY" = true ]; then
    rm -rf -- "$path"
    log "removed: $path ($size bytes)"
  else
    log "would remove: $path ($size bytes)"
  fi
  removed=$((removed + 1))
done < "$CANDIDATES"

if [ "$APPLY" = true ]; then
  log "removed $removed item(s), $bytes bytes reclaimed from $BACKUP_ROOT (protected kept: $kept_protected, daily>${EFF_KEEP_DAYS}d keep-min=$KEEP_MIN, predeploy>${EFF_PREDEPLOY_DAYS}d keep-min=$PREDEPLOY_KEEP_MIN)"
else
  log "DRY-RUN, $removed item(s), $bytes bytes would be reclaimed from $BACKUP_ROOT (protected kept: $kept_protected, daily>${EFF_KEEP_DAYS}d keep-min=$KEEP_MIN, predeploy>${EFF_PREDEPLOY_DAYS}d keep-min=$PREDEPLOY_KEEP_MIN). Re-run with --apply."
fi
