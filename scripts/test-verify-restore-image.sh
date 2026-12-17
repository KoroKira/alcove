#!/bin/sh
# Regression guard (issue #110): the restore drill scratch image must be the
# pgvector image production runs, digest included. A plain postgres image
# has no `vector` extension and cannot restore a production dump (the drill
# failed exactly that way on 2026-12-17 while CI stayed green, because CI
# restores into its pgvector service via VERIFY_PG_HOST).
set -eu
cd "$(dirname "$0")/.."
PIN=$(grep -oE 'pgvector/pgvector:[^[:space:]]+' docker-compose.codicam.yml | head -n 1)
[ -n "$PIN" ] || { echo "FAIL: no pgvector pin in docker-compose.codicam.yml"; exit 1; }
grep -Fq "SCRATCH_IMAGE=\${VERIFY_PG_IMAGE:-$PIN}" scripts/verify-restore.sh \
  || { echo "FAIL: verify-restore.sh scratch default != production pin $PIN"; exit 1; }
if grep -qE 'docker run .*postgres:' scripts/verify-restore.sh; then
  echo "FAIL: verify-restore.sh still runs a plain postgres scratch image"; exit 1
fi
echo "PASS test-verify-restore-image ($PIN)"
