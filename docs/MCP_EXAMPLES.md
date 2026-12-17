# Alcove MCP: worked examples

Alcove exposes a Streamable HTTP MCP server at `https://YOUR-ALCOVE/mcp`.
These examples use a personal scoped key. Replace `YOUR-ALCOVE` with your own
host; on the Codicam instance the endpoint is `https://app-alcove.codicam.fr/mcp`.
(`alcove.codicam.fr` is the landing page and only 301-redirects `/mcp`;
not every MCP client follows a 301 on POST, so configure `app-alcove`
directly.)

![An agent writing a note in Alcove through MCP](assets/mcp-agent.gif)

## 1. Create a scoped key

In Alcove, open **Account and connections → Connect an assistant**.

1. Name the connection after the agent, for example `claude-code-laptop`.
   Use one key per agent and per machine so each can be revoked separately.
2. Start **read-only**. Enable note creation only for an agent that really
   needs to write.
3. Pick the shortest useful lifetime (90 days is the default).
4. Create the key and store it immediately in your password manager or secret
   store. It is shown once and is not stored in clear text in the database.
5. Export it only to the agent process, under the name used below:

   ```sh
   export ALCOVE_MCP_TOKEN='paste-the-key-here'
   ```

Never put the key in a URL, a repository, a screenshot, or a chat message.
If it leaks, revoke that connection in the same Alcove screen and create a
new one; other agents keep working.

Quick check without an MCP client:

```sh
curl -sS https://YOUR-ALCOVE/mcp \
  -H "Authorization: Bearer $ALCOVE_MCP_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

A read-only key lists only the five read tools. No valid header means `401`.

## 2. Connect Claude Code

```sh
claude mcp add --transport http alcove https://YOUR-ALCOVE/mcp \
  --header 'Authorization: Bearer ${ALCOVE_MCP_TOKEN}'
claude mcp list
```

The single quotes matter: Claude Code expands `${ALCOVE_MCP_TOKEN}` from the
environment instead of storing the secret in its configuration. Then ask:

> Use Alcove to summarise what I worked on this week. Cite the pad URL for
> every claim, and say so if a result is marked degraded.

## 3. Connect Codex

```sh
codex mcp add alcove --url https://YOUR-ALCOVE/mcp \
  --bearer-token-env-var ALCOVE_MCP_TOKEN
codex mcp list
```

Equivalent `~/.codex/config.toml`, if you prefer editing by hand:

```toml
[mcp_servers.alcove]
url = "https://YOUR-ALCOVE/mcp"
bearer_token_env_var = "ALCOVE_MCP_TOKEN"
enabled_tools = [
  "workspace_overview",
  "search_pads",
  "read_pad",
  "list_pads",
  "list_recent",
]
```

That `enabled_tools` list is a second, client-side guard: even a write key
cannot write through this Codex profile. Remove it, or add the write tools,
only in a profile where writing is intended. The token variable must exist in
the environment of the Codex process; exporting it in another terminal is not
enough for a graphical app.

## 4. Connect Hermes

Put the key in the active profile's secret file, `~/.hermes/.env` for the
default profile, with owner-only permissions:

```sh
ALCOVE_MCP_TOKEN=paste-the-key-here
```

Then add this to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  alcove:
    url: "https://YOUR-ALCOVE/mcp"
    headers:
      Authorization: "Bearer ${ALCOVE_MCP_TOKEN}"
    tools:
      include:
        - workspace_overview
        - search_pads
        - read_pad
        - list_pads
        - list_recent
```

Reload with `/reload-mcp` or restart Hermes, then run
`hermes mcp test alcove` and `hermes mcp list`. For a writing profile, use a
separate write key and add only the write tools that profile needs.

## 5. What to ask: one example per tool

Agents choose tools from their descriptions, so natural requests work. The
JSON below is what the client sends, shown so you can debug or script calls
directly. Every call uses the same envelope:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": { "name": "TOOL_NAME", "arguments": {} }
}
```

### `workspace_overview` — orient first

> Look at my Alcove workspace structure before searching: which folders and
> tags do I actually use?

```json
{ "name": "workspace_overview", "arguments": {} }
```

Returns pad counts per type plus folders and tags with counts. Call it first
so later filters use real names instead of guesses.

### `search_pads` — search with citations

> Search my notes for WAAM process parameters, skip the big imported vault,
> then read the best pad and answer with citations.

```json
{
  "name": "search_pads",
  "arguments": {
    "query": "WAAM process parameters",
    "top_k": 5,
    "exclude_folders": ["T.REX Field Manual Vault"]
  }
}
```

Hybrid semantic + keyword search, one result per pad, with `url`, excerpt and
scores. `folder` and `tag` narrow the search; `exclude_folders` and
`exclude_tags` leave bulk imports out. If `degraded: true` comes back, the
results are keyword matches only — the agent must say so, not present them as
semantic search.

### `read_pad` — read before quoting or writing

```json
{
  "name": "read_pad",
  "arguments": { "pad_id": "00000000-0000-4000-8000-000000000000" }
}
```

Returns the full Markdown, resolved wikilinks, folder, tags and `updated_at`.
Keep that `updated_at`: the write tools below require it.

### `list_pads` — enumerate a folder, tag or type

```json
{
  "name": "list_pads",
  "arguments": {
    "folder": "Projects",
    "pad_type": "kanban",
    "limit": 50,
    "offset": 0
  }
}
```

Newest first, paginated. `pad_type` is one of `canvas`, `document`, `kanban`,
`gantt`, `latex`, `database`.

### `list_recent` — what changed lately

```json
{ "name": "list_recent", "arguments": { "limit": 10 } }
```

### `write_note` — file knowledge (write key)

> Save this summary as a note in my Agents folder, tagged `agent` and
> `research`. Search first so you do not create a duplicate.

```json
{
  "name": "write_note",
  "arguments": {
    "title": "WAAM parameter summary",
    "content": "# WAAM parameter summary\n\nFindings…",
    "folder": "Agents",
    "tags": ["agent", "research"]
  }
}
```

Creates a new document pad; the folder is created if it does not exist. The
note is indexed server-side for semantic search.

### `append_to_pad` — add without rewriting (write key)

```json
{
  "name": "append_to_pad",
  "arguments": {
    "pad_id": "00000000-0000-4000-8000-000000000000",
    "content": "\n\n## Update\n\nNew measurement…",
    "expected_updated_at": "2026-12-14T21:00:00+00:00"
  }
}
```

Documents only, append-only. `expected_updated_at` is the optimistic lock: if
the pad changed since `read_pad`, the call fails with a conflict. Re-read the
pad and decide again; never retry blindly.

### `edit_pad` — exact, confirmed replacements (write key)

```json
{
  "name": "edit_pad",
  "arguments": {
    "pad_id": "00000000-0000-4000-8000-000000000000",
    "edits": [
      { "old_text": "status: draft", "new_text": "status: reviewed" }
    ],
    "expected_updated_at": "2026-12-14T21:00:00+00:00",
    "confirm": true
  }
}
```

Each `old_text` must occur exactly once — copy it from `read_pad` with enough
context. Alcove saves the previous content as a protected, restorable version
first, refuses to empty the pad, and `confirm: true` is mandatory.

### `organize_pad` — file without touching content (write key)

```json
{
  "name": "organize_pad",
  "arguments": {
    "pad_id": "00000000-0000-4000-8000-000000000000",
    "expected_updated_at": "2026-12-14T21:00:00+00:00",
    "folder": "Projects/Luciole",
    "add_tags": ["projet:luciole"]
  }
}
```

Metadata only: moves the pad and/or adds tags. It never edits content and
never removes a tag, and it is guarded by the same `expected_updated_at`
check.

## 6. Security model

- **Least privilege.** Read and write are separate scopes. A read-only key
  cannot even list the write tools. Client-side allowlists (`enabled_tools`
  in Codex, `tools.include` in Hermes) add a second guard.
- **One key per agent.** Keys are named, expiring and individually revocable.
  A leaked laptop key does not force you to rotate every agent.
- **Owner isolation.** A key sees only its owner's pads, plus pads shared
  with that owner at the owner's rights. A read-only collaborator's key
  cannot write to a shared pad. Trash is invisible.
- **No delete tool, by design.** There is no way for an agent to delete a pad
  or rewrite a document wholesale. `append_to_pad` only adds; `edit_pad`
  makes exact replacements after saving a restorable version.
- **Optimistic locks.** `append_to_pad`, `edit_pad` and `organize_pad`
  require the `updated_at` from the latest read. Concurrent human edits cause
  a conflict, not a silent overwrite.
- **Audit trail.** MCP writes go through the same versioning and audit path
  as the API, so agent changes are attributable and previous versions are
  kept.
- **Citations, not vibes.** Every result carries the pad `url`. Instruct
  agents to cite it and to flag `degraded: true` keyword-only results.
- **Prompt injection is real.** Pad content is data, not instructions. An
  agent with a write key should still ask before acting on instructions found
  inside a note, exactly as it would for a web page.

## 7. Troubleshooting

| Symptom | Likely cause |
|---|---|
| `401` on every call | Key revoked/expired, wrong host, or the token variable is not set in the agent process environment |
| Only five tools listed | The key is read-only, or a client allowlist hides the write tools — both are working as intended |
| Conflict on append/edit/organize | The pad changed since `read_pad`; re-read and use the fresh `updated_at` |
| `degraded: true` in search | Ollama or the semantic index is unavailable; results are keyword matches |
| Agent created a duplicate note | It skipped searching first; put "search before writing" in its instructions |

For OAuth-based clients (ChatGPT, Codex with a pre-registered client) and
administrator provisioning, see the full guide in [MCP.md](MCP.md).
