#!/bin/sh
# Fixture tests for prune-backups.sh (issue #110). Runs entirely on a
# throwaway directory with a stub dump verifier: never point this at
# real backups. Usage: scripts/test-prune-backups.sh
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PRUNE="$SCRIPT_DIR/prune-backups.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM
ROOT="$TMP/backups"
mkdir -p "$ROOT"

# Stub verifier: dump must be non-empty. Failing variant for gate test.
cat > "$TMP/verify-ok.sh" <<'EOF'
#!/bin/sh
[ -s "$1" ]
EOF
cat > "$TMP/verify-fail.sh" <<'EOF'
#!/bin/sh
exit 1
EOF
chmod +x "$TMP/verify-ok.sh" "$TMP/verify-fail.sh"

fail() { echo "FAIL: $*" >&2; exit 1; }
assert_exists() { [ -e "$1" ] || fail "expected to exist: $1"; }
assert_gone() { [ ! -e "$1" ] || fail "expected removed: $1"; }

mk_daily() { # name age_days
  mkdir -p "$ROOT/$1"
  echo dump > "$ROOT/$1/alcove.dump"
  echo dump > "$ROOT/$1/keycloak.dump"
  touch -d "$2 days ago" "$ROOT/$1" "$ROOT/$1/alcove.dump" "$ROOT/$1/keycloak.dump"
}
mk_predeploy() { # name age_days [with_dump]
  mkdir -p "$ROOT/$1"
  [ "${3:-yes}" = yes ] && echo dump > "$ROOT/$1/alcove.dump"
  touch -d "$2 days ago" "$ROOT/$1"
  [ "${3:-yes}" = yes ] && touch -d "$2 days ago" "$ROOT/$1/alcove.dump"
  return 0
}
mk_flat() { # name age_days
  echo dump > "$ROOT/$1"
  touch -d "$2 days ago" "$ROOT/$1"
}

# 9 daily dirs: newest 0d ... oldest 40d. KEEP_MIN=7, KEEP_DAYS=14
# => only the 2 oldest (30d, 40d), both outside keep-min, are eligible.
mk_daily 2026-12-16T021800Z 0
mk_daily 2026-12-15T021800Z 1
mk_daily 2026-12-14T021800Z 2
mk_daily 2026-12-13T021800Z 3
mk_daily 2026-12-12T021800Z 4
mk_daily 2026-12-11T021800Z 5
mk_daily 2026-12-10T021800Z 6
mk_daily 2026-11-16T021800Z 30
mk_daily 2026-11-06T021800Z 40

# 7 predeploy dirs with dumps, ages 0..30d. KEEP_MIN=5, days=7
# => the 2 oldest (20d, 30d) eligible; env/no-dump dirs never touched.
mk_predeploy predeploy-a 0
mk_predeploy predeploy-b 1
mk_predeploy predeploy-c 2
mk_predeploy predeploy-d 3
mk_predeploy predeploy-e 4
mk_predeploy predeploy-f 20
mk_predeploy predeploy-g 30
mk_predeploy predeploy-env-20261022 60
mk_predeploy predeploy-notes 60 no

# Flat legacy: newest of each prefix protected however old.
mk_flat pad-20261201T040407Z.dump 15
mk_flat pad-20261130T040300Z.dump 16
mk_flat keycloak-20261130T040300Z.dump 16
mk_flat alcove-predeploy-old.dump 16
mk_flat pads-20261130.tar.gz 16
mk_flat notes.txt 60

run_prune() {
  BACKUP_DIR="$ROOT" BACKUP_VERIFY_CMD="$TMP/verify-ok.sh" \
  BACKUP_PRUNE_LOG="$TMP/prune.log" "$PRUNE" "$@"
}

echo "== dry-run removes nothing =="
out=$(run_prune)
echo "$out" | grep -q "DRY-RUN" || fail "dry-run banner missing"
echo "$out" | grep -q "newest backup verified" || fail "verify gate line missing"
assert_exists "$ROOT/2026-11-06T021800Z"
assert_exists "$ROOT/predeploy-g"
assert_exists "$ROOT/pad-20261130T040300Z.dump"
[ -s "$TMP/prune.log" ] || fail "log file not written"

echo "== minimum-age floor beats small KEEP_DAYS =="
out=$(BACKUP_DIR="$ROOT" BACKUP_VERIFY_CMD="$TMP/verify-ok.sh" \
      BACKUP_KEEP_DAYS=1 BACKUP_PREDEPLOY_KEEP_DAYS=1 "$PRUNE")
# 5d/6d daily dirs and 4d predeploy-e are inside keep-min anyway; the
# floor is what protects predeploy dirs aged 2-4d outside... assert no
# candidate younger than 7d is listed: check specific names absent.
echo "$out" | grep -q "would remove: $ROOT/predeploy-e" && fail "min-age floor breached (predeploy-e 4d)"
echo "$out" | grep -q "would remove: $ROOT/2026-12-11T021800Z" && fail "min-age floor breached (daily 5d)"
# Refusing a sub-7 floor outright:
if BACKUP_DIR="$ROOT" BACKUP_MIN_AGE_DAYS=3 "$PRUNE" >/dev/null 2>&1; then
  fail "BACKUP_MIN_AGE_DAYS=3 should be refused"
fi

echo "== verification gate: unverified newest => prune nothing =="
if BACKUP_DIR="$ROOT" BACKUP_VERIFY_CMD="$TMP/verify-fail.sh" "$PRUNE" --apply >/dev/null 2>&1; then
  fail "failing verifier should abort"
fi
assert_exists "$ROOT/2026-11-06T021800Z"
if BACKUP_DIR="$ROOT" BACKUP_SKIP_VERIFY=1 "$PRUNE" --apply >/dev/null 2>&1; then
  fail "--apply with BACKUP_SKIP_VERIFY=1 should be refused"
fi
assert_exists "$ROOT/2026-11-06T021800Z"

echo "== apply removes exactly the eligible set =="
out=$(run_prune --apply)
echo "$out" | grep -q "bytes reclaimed" || fail "summary missing"
assert_gone "$ROOT/2026-11-16T021800Z"
assert_gone "$ROOT/2026-11-06T021800Z"
assert_gone "$ROOT/predeploy-f"
assert_gone "$ROOT/predeploy-g"
assert_gone "$ROOT/pad-20261130T040300Z.dump"
assert_exists "$ROOT/2026-12-16T021800Z"
assert_exists "$ROOT/2026-12-10T021800Z"
assert_exists "$ROOT/predeploy-a"
assert_exists "$ROOT/predeploy-e"
assert_exists "$ROOT/predeploy-env-20261022"
assert_exists "$ROOT/predeploy-notes"
assert_exists "$ROOT/pad-20261201T040407Z.dump"
assert_exists "$ROOT/keycloak-20261130T040300Z.dump"
assert_exists "$ROOT/alcove-predeploy-old.dump"
assert_exists "$ROOT/pads-20261130.tar.gz"
assert_exists "$ROOT/notes.txt"

echo "== second apply is a no-op =="
out=$(run_prune --apply)
echo "$out" | grep -q "removed 0 item" || fail "expected 0 removals, got: $out"

echo "PASS test-prune-backups"
