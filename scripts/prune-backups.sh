#!/bin/sh
# Host-side retention for Alcove backups (issue #110).
#
# Replaces the old cron that ran `docker exec alcove-backup-1 ...` against
# a container that no longer exists and failed silently for weeks while
# /srv/backups/alcove grew to 26 GB. This script runs on the host, is
# dry-run by default, exits non-zero on any error (so systemd/cron
# alerting can see it), and never touches anything it does not recognise.
#
# Usage:
#   BACKUP_DIR=/srv/backups/alcove scripts/prune-backups.sh          # dry-run
#   BACKUP_DIR=/srv/backups/alcove scripts/prune-backups.sh --apply
#
# Policy (BACKUP_KEEP_DAYS, default 14; BACKUP_KEEP_MIN, default 7):
#   - timestamped backup dirs 20??-??-??T??????Z older than KEEP_DAYS are
#     removed, but the KEEP_MIN newest such dirs are always kept, however
#     old they are (a broken backup timer must not prune the last copies);
#   - flat legacy files pad-*.dump, keycloak-*.dump, pads-*.tar.gz older
#     than KEEP_DAYS are removed;
#   - everything else (predeploy-*, *.env*, notes) is left untouched.
set -eu

APPLY=false
[ "${1:-}" = "--apply" ] && APPLY=true
[ $# -le 1 ] || { echo "Usage: $0 [--apply]" >&2; exit 2; }

BACKUP_ROOT=${BACKUP_DIR:?BACKUP_DIR must be set}
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
KEEP_MIN=${BACKUP_KEEP_MIN:-7}
case "$KEEP_DAYS$KEEP_MIN" in *[!0-9]*) echo "KEEP values must be integers" >&2; exit 2 ;; esac
case "$BACKUP_ROOT" in /*) ;; *) echo "BACKUP_DIR must be absolute" >&2; exit 2 ;; esac
case "$BACKUP_ROOT" in
  /|/home|/srv|"") echo "Refusing unsafe BACKUP_DIR: $BACKUP_ROOT" >&2; exit 2 ;;
esac
[ -d "$BACKUP_ROOT" ] || { echo "BACKUP_DIR not a directory: $BACKUP_ROOT" >&2; exit 1; }

# Newest-first list of timestamped dirs; protect the KEEP_MIN newest.
# Names are fixed-format UTC stamps, so lexical sort is chronological.
PROTECTED=$(ls -1 "$BACKUP_ROOT" 2>/dev/null \
  | grep -E '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' \
  | sort -r | head -n "$KEEP_MIN" || true)

removed=0
kept_protected=0
candidates=$(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 \
  \( -type d -name '20??-??-??T??????Z' \
     -o -type f \( -name 'pad-*.dump' -o -name 'keycloak-*.dump' \
                   -o -name 'pads-*.tar.gz' \) \) \
  -mtime "+$KEEP_DAYS" -print | sort)

for path in $candidates; do
  base=$(basename "$path")
  case "
$PROTECTED
" in
    *"
$base
"*)
      kept_protected=$((kept_protected + 1))
      echo "keep (among $KEEP_MIN newest): $path"
      continue
      ;;
  esac
  if [ "$APPLY" = true ]; then
    rm -rf -- "$path"
    echo "removed: $path"
  else
    echo "would remove: $path"
  fi
  removed=$((removed + 1))
done

if [ "$APPLY" = true ]; then
  echo "prune-backups: removed $removed item(s) older than ${KEEP_DAYS}d from $BACKUP_ROOT (protected kept: $kept_protected)"
else
  echo "prune-backups: DRY-RUN, $removed item(s) older than ${KEEP_DAYS}d would be removed from $BACKUP_ROOT (protected kept: $kept_protected). Re-run with --apply."
fi
