#!/usr/bin/env bash
# Réindexation plein texte des pads, en tâche de fond (~1 min sur une instance réelle).
# Rend la main tout de suite ; suivre .reindex/reindex.log (ligne "DONE <n> pads" à la fin).
set -eu
ROOT=$(git rev-parse --show-toplevel)
mkdir -p "$ROOT/.reindex"
LOG="$ROOT/.reindex/reindex.log"
: > "$LOG"
nohup python3 "$ROOT/scripts/_reindex_worker.py" "$LOG" > /dev/null 2>&1 &
echo $! > "$ROOT/.reindex/pid"
echo "réindexation lancée (pid $!), journal : .reindex/reindex.log"
