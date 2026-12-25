#!/usr/bin/env bash
# Préflight agent en un appel (< 1 s) : charge, RAM, swap, disque, branche,
# venv backend et node_modules frontend utilisables pour CE worktree.
#
#   scripts/agent/preflight.sh          # rapport ; code 1 si la machine est trop chargée
#   scripts/agent/preflight.sh --quiet  # seulement les alertes
#
# Seuils (surchargeables) : PREFLIGHT_MAX_LOAD (défaut 70 % des cœurs),
# PREFLIGHT_MAX_DISK (défaut 90 %). Au-delà : tests ciblés seulement, pas de
# suite complète, pas de build docker.
set -u
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "pas dans un worktree git"; exit 2; }
QUIET=${1:-}
cores=$(nproc)
max_load=${PREFLIGHT_MAX_LOAD:-$(( cores * 7 / 10 ))}
max_disk=${PREFLIGHT_MAX_DISK:-90}
read -r l1 l5 l15 _ < /proc/loadavg
avail_mb=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
swap_used_mb=$(awk '/SwapTotal/{t=$2} /SwapFree/{f=$2} END{print int((t-f)/1024)}' /proc/meminfo)
disk=$(df --output=pcent "$ROOT" | tail -1 | tr -dc '0-9')
branch=$(git -C "$ROOT" branch --show-current)
dirty=$(git -C "$ROOT" status --porcelain | wc -l)
busy=0

say() { [ "$QUIET" = "--quiet" ] || echo "$@"; }
warn() { echo "ALERTE: $*"; busy=1; }

say "charge   : $l1 / $l5 / $l15 sur $cores cœurs (seuil $max_load)"
say "RAM dispo: ${avail_mb} Mio, swap utilisé ${swap_used_mb} Mio ; disque ${disk} %"
say "branche  : ${branch:-détachée}, $dirty fichier(s) modifié(s)"
awk -v l="$l1" -v m="$max_load" 'BEGIN{exit !(l>m)}' && warn "charge $l1 > $max_load : tests ciblés seulement, nice -n 10"
[ "$avail_mb" -lt 4096 ] && warn "moins de 4 Gio de RAM dispo : pas de suite vitest complète"
[ "$disk" -ge "$max_disk" ] && warn "disque à ${disk} % : pas de nouveau node_modules/venv, pas de build docker"
case "$branch" in main|master) warn "sur $branch : crée une branche avant de committer";; esac

# Gros consommateurs hors repo (Factorio, ollama/llama, rendus ffmpeg…) : le
# goulot est souvent là, pas dans le code.
say "top CPU  : $(ps -eo pcpu=,comm= --sort=-pcpu | head -4 | awk '{printf "%s %s%%  ", $2, $1}')"

deps=$("$ROOT/scripts/agent/deps.sh" --check 2>&1) || true
say "$deps"
exit $busy
