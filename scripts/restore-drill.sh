#!/bin/sh
# Periodic restore drill (issue #110): restore the newest timestamped
# backup into a throwaway PostgreSQL via verify-restore.sh and fail loudly
# if it does not work. Intended for a monthly systemd timer (see
# docs/BACKUPS.md); safe to run by hand at any time, it never touches the
# production database.
#
#   BACKUP_DIR=/srv/backups/alcove scripts/restore-drill.sh [backup-dir]
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
TARGET=${1:-}
if [ -z "$TARGET" ]; then
  BACKUP_ROOT=${BACKUP_DIR:?BACKUP_DIR must be set (or pass a backup dir)}
  TARGET=$(ls -1 "$BACKUP_ROOT" \
    | grep -E '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' \
    | sort -r | head -n 1)
  [ -n "$TARGET" ] || { echo "restore-drill: no timestamped backup in $BACKUP_ROOT" >&2; exit 1; }
  TARGET="$BACKUP_ROOT/$TARGET"
fi
[ -d "$TARGET" ] || { echo "restore-drill: not a directory: $TARGET" >&2; exit 1; }
echo "restore-drill: verifying $TARGET"
"$SCRIPT_DIR/verify-restore.sh" "$TARGET"
echo "restore-drill: OK $(date -u +%Y-%m-%dT%H:%M:%SZ) $TARGET"
