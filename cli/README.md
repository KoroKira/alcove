# Alcove CLI

Search, capture and export your Alcove pads from the terminal.
Python 3.10+, **zero dependencies** (stdlib only). It talks to the
versioned REST API (`/api/v1`) with a scoped API token.

## Install

```bash
pipx install ./cli          # from a checkout of this repository
# or, without installing:
PYTHONPATH=cli python3 -m alcove_cli --help
```

## Authenticate

Create a scoped API token, then expose it through the environment
(preferred) or a config file. The token is never accepted as a
command-line flag (shell history) and never printed by the CLI.

Tokens are created from a logged-in browser session, session-only by
design: open **Settings → API tokens** in the web UI, name the token,
tick the scopes below and copy the secret shown once. (Equivalently,
`POST /api/v1/tokens` from the browser console on your Alcove origin:)
Full reference: [docs/API.md](../docs/API.md).

```js
await fetch('/api/v1/tokens', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    name: 'cli',
    scopes: ['me:read', 'pads:read', 'pads:write', 'search:read'],
    expires_in_days: 90,
  }),
}).then(r => r.json())
```

Copy the returned `token` value (shown once) into your environment:

```bash
export ALCOVE_BASE_URL="https://alcove.example.com"   # default: http://localhost:8000
export ALCOVE_API_TOKEN="alcove_at_…"                 # keep this secret
alcove whoami
```

Or use `~/.config/alcove/config.toml` (`chmod 600` it — it holds a secret):

```toml
base_url = "https://alcove.example.com"
token = "alcove_at_…"
```

Precedence: `--base-url` flag > environment > config file > default.
The token only ever comes from the environment or the config file.

### Scopes per command

| Command   | Scope         |
| --------- | ------------- |
| `whoami`  | `me:read`     |
| `list`    | `pads:read`   |
| `search`  | `search:read` |
| `capture` | `pads:write`  |
| `export`  | `pads:read`   |

## Commands

```bash
alcove search capteur lego            # search names + content (--limit, --json)
alcove capture "Idée: scanner de briques"   # quick note pad (title = first line)
echo "# Journal" | alcove capture --title Journal   # …or pipe stdin
alcove list                           # your pads (alias: ls, --json)
alcove export <pad-id>                # one pad as markdown (default)
alcove export <pad-id> --format json -o pad.json
alcove export                         # workspace pad list as JSON
alcove export --format markdown -o index.md
alcove whoami                         # check which account the token belongs to
```

`capture` creates a markdown *document* pad and sends an
`Idempotency-Key`, so a retried invocation cannot silently duplicate
the note server-side. `export` renders document/LaTeX pads verbatim,
kanban/gantt/canvas pads as a readable markdown projection, and
anything else as fenced JSON; `--format json` is always lossless.
For a full offline archive (attachments included), use the web UI's
**Export all (ZIP)** — see [`docs/EXPORT.md`](../docs/EXPORT.md).

## Exit codes

| Code | Meaning                                             |
| ---- | --------------------------------------------------- |
| 0    | Success                                             |
| 1    | Other API error (server message is shown)           |
| 2    | Usage / configuration error (e.g. no token)         |
| 3    | Auth: invalid, expired, revoked or under-scoped token |
| 4    | Not found (unknown pad id)                          |
| 5    | Network: server unreachable                         |

## Development

```bash
python3 -m unittest discover -s cli/tests -v   # HTTP is mocked, no server needed
```

### End-to-end against a real server

`cli/tests/e2e_real_server.py` proves every command (plus the error
paths and token revocation) against a running instance. It writes
pads, so it refuses non-loopback URLs by default — use the isolated
dev stack shipped next to it (fresh database, `PAD_DEV_MODE`
auto-login, loopback-only port), never production data:

```bash
POSTGRES_PASSWORD=choose-a-throwaway \
  docker compose -f cli/tests/docker-compose.e2e.yml \
    -p alcove-cli-e2e up -d --build
ALCOVE_E2E_BASE_URL=http://127.0.0.1:18123 \
  python3 cli/tests/e2e_real_server.py
docker compose -f cli/tests/docker-compose.e2e.yml \
  -p alcove-cli-e2e down -v
```

Verified 2026-12-15 against the `main` image (2921b6e): 23 CLI
invocations covering `--help`, `whoami` (text + JSON), `list`/`ls`,
`capture` (arguments + stdin), `search` (hit, JSON, no match),
`export` (pad markdown/JSON to file, workspace JSON/markdown) and
exit codes 2/3/4/5 for missing token, invalid/under-scoped/revoked
token, unknown pad and unreachable host — with the token asserted
absent from every output. The installed package was also verified
(`pip install ./cli` in a clean python:3.11 container, then
`alcove --version` and `alcove --config config.toml whoami` against
the same instance), covering the config-file token path.
