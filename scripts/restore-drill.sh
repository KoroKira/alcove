#!/bin/sh
# Periodic restore drill (issue #110): restore the newest timestamped
# backup into a throwaway PostgreSQL via verify-restore.sh and fail loudly
# if it does not work. Intended for a monthly systemd timer
# (deploy/systemd/alcove-restore-drill.timer, see docs/BACKUPS.md); safe
# to run by hand at any time, it never touches the production database.
#
# Coverage: full isolated restore of alcove.dump (checksums, row counts,
# Alembic revision, orphans) plus `pg_restore --list` on keycloak.dump.
# The demo database is not in the daily backup (it only exists in
# predeploy-* snapshots), so the drill does not cover it; see
# docs/BACKUPS.md.
#
#   BACKUP_DIR=/srv/backups/alcove scripts/restore-drill.sh [backup-dir]
#
# Optional: RESTORE_DRILL_LOG=/path/log appends one dated result line
# per successful drill (the record that closes the "no restore proof"
# gap in #110). BACKUP_VERIFY_CMD overrides the keycloak dump check,
# same contract as scripts/prune-backups.sh.
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
TARGET=${1:-}
if [ -z "$TARGET" ]; then
  BACKUP_ROOT=${BACKUP_DIR:?BACKUP_DIR must be set (or pass a backup dir)}
  TARGET=$(ls -1 "$BACKUP_ROOT" \
    | grep -E '^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' \
    | sort -r | head -n 1 || true)
  [ -n "$TARGET" ] || { echo "restore-drill: no timestamped backup in $BACKUP_ROOT" >&2; exit 1; }
  TARGET="$BACKUP_ROOT/$TARGET"
fi
[ -d "$TARGET" ] || { echo "restore-drill: not a directory: $TARGET" >&2; exit 1; }
echo "restore-drill: verifying $TARGET"
"$SCRIPT_DIR/verify-restore.sh" "$TARGET"

KEYCLOAK_DUMP="$TARGET/keycloak.dump"
if [ -s "$KEYCLOAK_DUMP" ]; then
  if [ -n "${BACKUP_VERIFY_CMD:-}" ]; then
    "$BACKUP_VERIFY_CMD" "$KEYCLOAK_DUMP" >/dev/null
  elif command -v pg_restore >/dev/null 2>&1; then
    pg_restore --list "$KEYCLOAK_DUMP" >/dev/null
  elif command -v docker >/dev/null 2>&1; then
    docker run --rm -v "$TARGET:/backup:ro" \
      postgres:16.16-bookworm@sha256:8689d381567b857f523c0ec651a5b9143b352dc8b6c96c6823c566ba54a7458a \
      pg_restore --list /backup/keycloak.dump >/dev/null
  else
    echo "restore-drill: no pg_restore and no docker to check keycloak.dump" >&2
    exit 1
  fi
  echo "restore-drill: keycloak.dump pg_restore --list OK"
else
  echo "restore-drill: WARNING no keycloak.dump in $TARGET" >&2
fi

RESULT="restore-drill: OK $(date -u +%Y-%m-%dT%H:%M:%SZ) $TARGET"
echo "$RESULT"
if [ -n "${RESTORE_DRILL_LOG:-}" ]; then
  echo "$RESULT" >> "$RESTORE_DRILL_LOG"
fi
