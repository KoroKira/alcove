#!/bin/sh
# Read-only collation-version check (issue #106 residual).
#
# After the Postgres 16.15 -> 16.16 image upgrade the pad and keycloak
# databases warn: "database was created using collation version 2.41, but
# the operating system provides version 2.36". Queries keep working, but
# indexes built under the old glibc collation can return wrong order for
# text comparisons until they are rebuilt. This script only reports;
# the fix (maintenance window, operator-run) is documented in
# docs/SECURITY_HARDENING.md:
#   REINDEX DATABASE pad;  ALTER DATABASE pad REFRESH COLLATION VERSION;
#
# Usage (from the release dir, same env as backup-codicam.sh):
#   scripts/check-collation.sh
# Exit 0 = no mismatch, 1 = mismatch found, 2 = could not check.
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PROJECT_DIR=${ALCOVE_PROJECT_DIR:-"$(dirname -- "$SCRIPT_DIR")"}
ENV_FILE=${ALCOVE_ENV_FILE:-"$PROJECT_DIR/.env"}
COMPOSE_FILE=${ALCOVE_COMPOSE_FILE:-"$PROJECT_DIR/docker-compose.codicam.yml"}
[ -r "$ENV_FILE" ] || { echo "Environment file not readable: $ENV_FILE" >&2; exit 2; }
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a
COMPOSE_PROJECT=${ALCOVE_COMPOSE_PROJECT:-${COMPOSE_PROJECT_NAME:-alcove}}
compose() {
  docker compose --env-file "$ENV_FILE" -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE" "$@"
}

check_db() {
  service=$1 user=$2 db=$3
  out=$(compose exec -T "$service" psql -q -U "$user" -d "$db" -tAc \
    "SELECT datname || ' stored=' || datcollversion || ' actual=' || pg_database_collation_actual_version(oid) FROM pg_database WHERE datname = '$db';" \
    2>/dev/null) || { echo "check-collation: cannot query $service/$db" >&2; return 2; }
  echo "$out"
  stored=$(echo "$out" | sed -n 's/.*stored=\([^ ]*\).*/\1/p')
  actual=$(echo "$out" | sed -n 's/.*actual=\([^ ]*\).*/\1/p')
  [ -n "$stored" ] && [ "$stored" = "$actual" ]
}

rc=0
check_db postgres "${POSTGRES_USER:-pad}" "${POSTGRES_DB:-pad}" || rc=1
check_db keycloak-postgres "${KEYCLOAK_DB_USER:-keycloak}" "${KEYCLOAK_DB_NAME:-keycloak}" || rc=1
if [ "$rc" -ne 0 ]; then
  echo "check-collation: MISMATCH (see docs/SECURITY_HARDENING.md, issue #106)" >&2
fi
exit "$rc"
