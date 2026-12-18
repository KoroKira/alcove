#!/bin/sh
# Fixture tests for ops/alcove-ops.sh (issue #266). No Docker, no network,
# no real instance: a throwaway checkout skeleton whose scripts are stubs
# recording their arguments. Proves delegation to the existing building
# blocks, --check/--dry-run executing nothing mutating, refusal cases, and
# idempotent systemd unit rendering.
set -eu

OPS_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM
FAILURES=0

pass() { printf 'ok - %s\n' "$1"; }
fail() { printf 'FAIL - %s\n' "$1" >&2; FAILURES=$((FAILURES + 1)); }
check() { # check <name> <command...>
  _name=$1; shift
  if "$@" >/dev/null 2>&1; then pass "$_name"; else fail "$_name"; fi
}
check_not() {
  _name=$1; shift
  if "$@" >/dev/null 2>&1; then fail "$_name"; else pass "$_name"; fi
}
contains() { # contains <file> <fixed-string>
  grep -qF -- "$2" "$1"
}

# --- fixture checkout --------------------------------------------------------
FIX=$TMP/repo
mkdir -p "$FIX/scripts" "$FIX/deploy/systemd" "$TMP/systemd"
export STUB_LOG=$TMP/stub.log
: > "$STUB_LOG"
for s in install.sh harden-keycloak-realm.sh configure-keycloak-mfa.sh \
         restore-drill.sh prune-backups.sh; do
  cat > "$FIX/scripts/$s" <<'STUB'
#!/bin/sh
printf '%s %s\n' "$(basename "$0")" "$*" >> "$STUB_LOG"
STUB
  chmod +x "$FIX/scripts/$s"
done
cat > "$FIX/scripts/diagnostic-bundle.py" <<'STUB'
import os, sys
with open(os.environ["STUB_LOG"], "a") as fh:
    fh.write("diagnostic-bundle.py " + " ".join(sys.argv[1:]) + "\n")
STUB
for u in alcove-backup alcove-backup-prune alcove-restore-drill alcove-supervision-check; do
  cat > "$FIX/deploy/systemd/$u.service" <<EOF
[Service]
Environment=BACKUP_DIR=/srv/backups/alcove
ExecStart=/srv/alcove/current/scripts/run-$u.sh
WorkingDirectory=/srv/alcove
EOF
  printf '[Timer]\nUnit=%s.service\n' "$u" > "$FIX/deploy/systemd/$u.timer"
done
printf 'SECRET=never-printed\n' > "$FIX/.env"
chmod 600 "$FIX/.env"

export ALCOVE_OPS_REPO=$FIX
export ALCOVE_OPS_CONFIG=$TMP/no-such.conf
export ALCOVE_OPS_SYSTEMD_DIR=$TMP/systemd
export ALCOVE_DOMAIN=alcove.example.org
export ALCOVE_ADMIN_EMAIL=admin@example.org
unset ALCOVE_IMAGE ALCOVE_AUTH_DOMAIN ALCOVE_TLS ALCOVE_BACKUP_DIR ALCOVE_ENV_FILE || true
OPS="sh $OPS_DIR/alcove-ops.sh"
OUT=$TMP/out.txt

check "sh -n alcove-ops.sh" sh -n "$OPS_DIR/alcove-ops.sh"
check "sh -n test-ops.sh" sh -n "$OPS_DIR/test-ops.sh"

# --- plan: resolved config, secret never printed -----------------------------
$OPS plan > "$OUT"
check "plan shows domain" contains "$OUT" "alcove.example.org"
check_not "plan never prints .env contents" contains "$OUT" "never-printed"

# --- dry-run executes nothing, whatever the command --------------------------
: > "$STUB_LOG"
$OPS converge --dry-run > "$OUT"
check "dry-run converge delegates to install.sh" contains "$OUT" "install.sh install"
check "dry-run converge delegates to harden script" contains "$OUT" "harden-keycloak-realm.sh --apply"
check "dry-run converge delegates to supervision" contains "$OUT" "diagnostic-bundle.py --check"
check "dry-run executed no stub" test ! -s "$STUB_LOG"
check "dry-run installed no unit" test ! -e "$TMP/systemd/alcove-backup.service"

$OPS update --image example.invalid/alcove:sha-test --dry-run > "$OUT"
check "dry-run update prints upgrade" contains "$OUT" "install.sh upgrade --image example.invalid/alcove:sha-test"
$OPS rollback --image example.invalid/alcove:sha-old --dry-run > "$OUT"
check "dry-run rollback prints rollback" contains "$OUT" "install.sh rollback --image example.invalid/alcove:sha-old"
$OPS backup --verify --apply --dry-run > "$OUT"
check "dry-run backup prints restore drill" contains "$OUT" "restore-drill.sh"
check "dry-run backup prints prune --apply" contains "$OUT" "prune-backups.sh --apply"
check "dry-run still executed no stub" test ! -s "$STUB_LOG"

# --- check mode: read-only runs, mutating does not ---------------------------
: > "$STUB_LOG"
$OPS install --check > "$OUT"
check "check install executed no stub" test ! -s "$STUB_LOG"
$OPS harden --check > "$OUT"
check "check harden ran realm check (no --apply)" contains "$STUB_LOG" "harden-keycloak-realm.sh "
check_not "check harden did not apply" contains "$STUB_LOG" "--apply"
check "check harden reports .env perms ok" contains "$OUT" "permissions 600"
check "check harden installed no unit" test ! -e "$TMP/systemd/alcove-backup.service"
: > "$STUB_LOG"
$OPS supervision --check > "$OUT"
check "check supervision ran diagnostic --check" contains "$STUB_LOG" "diagnostic-bundle.py --check"

# --- harden --apply: units rendered for this checkout, idempotent ------------
$OPS harden --apply > "$OUT"
check "harden --apply installed unit" test -f "$TMP/systemd/alcove-backup.service"
check "unit rendered to checkout path" contains "$TMP/systemd/alcove-backup.service" "$FIX/scripts/run-alcove-backup.sh"
check_not "unit has no /srv/alcove left" contains "$TMP/systemd/alcove-backup.service" "/srv/alcove"
check "unit backup dir rendered" contains "$TMP/systemd/alcove-backup.service" "BACKUP_DIR=$FIX/backups"
cp "$TMP/systemd/alcove-backup.service" "$TMP/first.service"
$OPS harden --apply > "$OUT"
check "second harden is a no-op for units" contains "$OUT" "already up to date"
check "unit content unchanged on re-run" cmp -s "$TMP/first.service" "$TMP/systemd/alcove-backup.service"

# --- backup delegation ---------------------------------------------------------
: > "$STUB_LOG"
$OPS backup > "$OUT"
check "backup delegates to install.sh backup" contains "$STUB_LOG" "install.sh backup"
check "backup prunes in dry-run by default" contains "$STUB_LOG" "prune-backups.sh "
check_not "backup does not prune --apply by default" contains "$STUB_LOG" "prune-backups.sh --apply"
: > "$STUB_LOG"
$OPS backup --verify --apply > "$OUT"
check "backup --verify runs restore drill" contains "$STUB_LOG" "restore-drill.sh"
check "backup --apply prunes for real" contains "$STUB_LOG" "prune-backups.sh --apply"

# --- refusals ------------------------------------------------------------------
check_not "update without image refused" $OPS update --dry-run
check_not "rollback without image refused" $OPS rollback --dry-run
check_not "unknown command refused" $OPS frobnicate
check_not "unknown option refused" $OPS plan --frobnicate
rm "$FIX/.env"
check_not "first install without domain refused" \
  env ALCOVE_DOMAIN= ALCOVE_ADMIN_EMAIL= $OPS install --dry-run
printf 'SECRET=never-printed\n' > "$FIX/.env"; chmod 600 "$FIX/.env"

# --- config file, environment wins ---------------------------------------------
cat > "$TMP/ops.conf" <<'EOF'
ALCOVE_DOMAIN=from-config.example.org
EOF
ALCOVE_OPS_CONFIG=$TMP/ops.conf ALCOVE_DOMAIN= $OPS plan > "$OUT"
check "config file value used" contains "$OUT" "from-config.example.org"
ALCOVE_OPS_CONFIG=$TMP/ops.conf $OPS plan > "$OUT"
check "environment overrides config file" contains "$OUT" "alcove.example.org"

if [ "$FAILURES" -ne 0 ]; then
  printf '%s failure(s)\n' "$FAILURES" >&2
  exit 1
fi
printf 'all ops tests passed\n'
