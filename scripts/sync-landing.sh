#!/usr/bin/env bash
# Sync the landing page content from this repository (source of truth)
# to the directory served by the landing container.
#
# Layout mapping (the page references ../assets and ../brand, which
# resolve to /assets and /brand when index.html sits at the site root):
#   docs/landing/index.html          -> <target>/index.html
#   docs/landing/.well-known/        -> <target>/.well-known/ (security.txt)
#   docs/assets/                     -> <target>/assets/
#   docs/brand/                      -> <target>/brand/
#
# Dry-run by default: prints what would change, writes nothing.
# Pass --apply to copy. Nothing is ever deleted from the target
# (backups such as index.html.bak-* are preserved); review the
# dry-run output and take a backup of the target before applying
# to production.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
target="${ALCOVE_LANDING_SITE:-/srv/alcove/landing/site}"
apply=0
for arg in "$@"; do
  case "$arg" in
    --apply) apply=1 ;;
    --target=*) target="${arg#--target=}" ;;
    *) echo "usage: $0 [--apply] [--target=DIR]" >&2; exit 2 ;;
  esac
done

for src in docs/landing/index.html docs/landing/.well-known/security.txt docs/assets docs/brand; do
  if [ ! -e "$repo_root/$src" ]; then
    echo "missing source: $repo_root/$src" >&2; exit 1
  fi
done
if [ ! -d "$target" ]; then
  echo "target does not exist: $target" >&2; exit 1
fi

# --checksum: report content changes only, not mtime/owner noise
# (the served copy is root-owned, the repo checkout is not).
rsync_opts=(-rl --checksum --itemize-changes)
if [ "$apply" -eq 0 ]; then
  rsync_opts+=(--dry-run)
  echo "dry-run (no writes): $repo_root -> $target"
else
  echo "applying: $repo_root -> $target"
fi

rsync "${rsync_opts[@]}" "$repo_root/docs/landing/index.html" "$target/index.html"
mkdir -p "$target/.well-known"
rsync "${rsync_opts[@]}" "$repo_root/docs/landing/.well-known/security.txt" "$target/.well-known/security.txt"
rsync "${rsync_opts[@]}" "$repo_root/docs/assets/" "$target/assets/"
rsync "${rsync_opts[@]}" "$repo_root/docs/brand/" "$target/brand/"

if [ "$apply" -eq 0 ]; then
  echo "re-run with --apply to copy (back up $target first)"
fi
