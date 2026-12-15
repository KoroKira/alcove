# Pad comments

Threaded comments on any pad (issue #73): one-level threads, replies,
@mentions, author edit/delete (soft), resolve/reopen, and notifications
through the in-app center. Agents can read threads over MCP with the
read-only `read_pad_comments` tool (see [MCP.md](MCP.md)).

## Permission model

Comments reuse pad sharing as-is:

| Who | Read threads | Comment / reply | Edit / delete | Resolve / reopen |
|---|---|---|---|---|
| Pad owner | yes | yes | own only | any thread |
| Editor | yes | yes | own only | any thread |
| Viewer | yes | yes | own only | own threads |
| Public-pad visitor (no membership) | yes | no | no | no |
| No pad access | pad looks nonexistent (404) | no | no | no |

Mentions only target people with pad access (owner + members, or the
legacy whitelist on pre-membership pads). Mentioning someone without
access is rejected; an `@name` that matches no participant stays plain
text. Mention and reply/resolve events land in the notification center
(`mention` / `comment` types, per-type preferences apply).

## REST API (internal, session-authenticated)

These endpoints serve the web UI and are not part of the public
`/api/v1` contract documented in [API.md](API.md).

```
GET    /api/pad/{pad_id}/comments?include_resolved=true
POST   /api/pad/{pad_id}/comments
PATCH  /api/pad/{pad_id}/comments/{comment_id}
DELETE /api/pad/{pad_id}/comments/{comment_id}          (soft delete)
POST   /api/pad/{pad_id}/comments/{comment_id}/resolve  {"resolved": true}
```

`GET` returns `{threads, participants, can_comment, role,
current_user_id, open_count}`. Each thread is a root comment with a
`replies` array (replying to a reply joins its thread: depth is capped
at one level). Roots may carry `anchor_id` / `anchor_label` naming the
block or element under discussion; the label is snapshotted so the
thread stays readable after the content moves.

Create/update body:

```json
{
  "body": "ping @bob, can you check this?",
  "parent_id": null,
  "anchor_id": "block-42",
  "anchor_label": "Introduction",
  "mention_user_ids": ["<user-uuid>"]
}
```

`body` is 1–4000 characters. Mentions are the union of
`mention_user_ids` (validated against pad access) and `@username`
tokens matching a participant; at most 20 per comment. Editing only
notifies newly mentioned users. Deleting clears the body and keeps the
row so replies keep their context.
