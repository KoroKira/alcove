#!/usr/bin/env bash
# Dépendances de test sans réinstaller : réutilise un node_modules et un venv
# existants dont le lockfile correspond exactement à celui de ce worktree.
#
#   scripts/agent/deps.sh --check   # dit ce qui est disponible, ne modifie rien
#   scripts/agent/deps.sh           # + lie src/frontend/node_modules s'il manque
#   eval "$(scripts/agent/deps.sh --env)"   # exporte ALCOVE_PY (python du venv)
#
# node_modules : copie en liens durs (cp -al, ~0,7 s, 0 octet disque en plus)
# depuis un autre worktree au même yarn.lock (sha256). Les caches mutables
# (.vite, .cache) ne sont pas partagés. Ne jamais éditer un fichier de
# node_modules en place : il est partagé par lien dur.
# venv : cherche un venv dont toutes les versions épinglées de
# requirements.lock (+ pytest, pytest-asyncio, aiosqlite) sont installées,
# dans ce worktree, les autres worktrees, ~/.cache/alcove-agent ou les clones
# ~/projets/alcove*.
set -u
MODE=${1:-}
ROOT=$(git rev-parse --show-toplevel) || exit 2
FE="$ROOT/src/frontend"
BE="$ROOT/src/backend"
mapfile -t WORKTREES < <(git -C "$ROOT" worktree list --porcelain | sed -n 's/^worktree //p')

lock_hash() { sha256sum "$1" 2>/dev/null | cut -c1-16; }

find_node_modules() {
  local want w
  want=$(lock_hash "$FE/yarn.lock")
  for w in "${WORKTREES[@]}"; do
    [ "$w" = "$ROOT" ] && continue
    [ -x "$w/src/frontend/node_modules/.bin/vitest" ] || continue
    [ "$(lock_hash "$w/src/frontend/yarn.lock")" = "$want" ] && { echo "$w/src/frontend/node_modules"; return 0; }
  done
  return 1
}

venv_ok() {
  "$1" - "$BE/requirements.lock" <<'PY' 2>/dev/null
import re, sys, importlib.metadata as m
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
ver = lambda v: re.sub(r"(?<![\d])0+(\d)", r"\1", v)  # 2026.12.06 == 2026.12.6
have = {norm(d.metadata["Name"]): ver(d.version) for d in m.distributions()}
want = {}
for line in open(sys.argv[1]):
    g = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s\\;]+)", line)
    if g:
        want[norm(g.group(1))] = ver(g.group(2))
bad = [k for k, v in want.items() if have.get(k) != v]
missing_dev = [k for k in ("pytest", "pytest-asyncio", "aiosqlite") if k not in have]
sys.exit(1 if bad or missing_dev else 0)
PY
}

find_venv() {
  local w c
  for c in "${ALCOVE_PY:-}" "$BE/.venv/bin/python" "$ROOT/.venv/bin/python"; do
    [ -n "$c" ] && [ -x "$c" ] && venv_ok "$c" && { echo "$c"; return 0; }
  done
  # Worktrees de ce repo, puis venvs partagés et clones voisins (~/projets/alcove*).
  for w in "${WORKTREES[@]}" ~/.cache/alcove-agent ~/projets/alcove* ~/projets/alko*; do
    for c in "$w"/.venv*/bin/python "$w"/venv-*/bin/python "$w"/src/backend/.venv*/bin/python; do
      [ -x "$c" ] && venv_ok "$c" && { echo "$c"; return 0; }
    done
  done
  return 1
}

PY=$(find_venv) || PY=""
if [ "$MODE" = "--env" ]; then
  [ -n "$PY" ] && echo "export ALCOVE_PY='$PY'" || echo "echo 'aucun venv backend compatible (voir AGENTS.md)' >&2"
  exit 0
fi

if [ -n "$PY" ]; then
  echo "venv     : $PY"
else
  echo "venv     : aucun compatible avec requirements.lock ; créer UN venv partagé :"
  echo "           python3 -m venv ~/.cache/alcove-agent/venv-$(lock_hash "$BE/requirements.lock")"
  echo "           puis pip install --require-hashes -r src/backend/requirements.lock && pip install -r src/backend/requirements-dev.txt"
fi

if [ -x "$FE/node_modules/.bin/vitest" ]; then
  echo "frontend : node_modules présent"
elif SRC=$(find_node_modules); then
  if [ "$MODE" = "--check" ]; then
    echo "frontend : node_modules absent, réutilisable depuis $SRC (lancer scripts/agent/deps.sh)"
  else
    cp -al "$SRC" "$FE/node_modules" && rm -rf "$FE/node_modules/.vite" "$FE/node_modules/.cache"
    echo "frontend : node_modules lié depuis $SRC"
  fi
else
  YARN=$(ls ~/.cache/node/corepack/v1/yarn/*/bin/yarn.js 2>/dev/null | tail -1)
  echo "frontend : aucun node_modules au même yarn.lock ; installer (yarn n'est pas dans le PATH) :"
  echo "           cd src/frontend && nice -n 10 node ${YARN:-'<corepack yarn.js>'} install --frozen-lockfile --ignore-scripts --prefer-offline"
fi
