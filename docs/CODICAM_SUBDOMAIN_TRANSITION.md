# Codicam Alcove host transition

This runbook moves Alcove from `alcove.codicam.fr` to `app.alcove.codicam.fr`
without changing its database or invalidating existing MCP/API tokens.

## Target routes

| Host | Cloudflare Tunnel origin |
| --- | --- |
| `alcove.codicam.fr` | `http://alcove-landing:80` |
| `app.alcove.codicam.fr` | `http://alcove-pad:8000` |
| `demo.alcove.codicam.fr` | `http://alcove-demo-pad:8000` |
| `docs.alcove.codicam.fr` | Reserved; no DNS record and no tunnel route |

The origins are reachable over Docker networks. Host ports for the landing and
demo are loopback-only (`127.0.0.1:18001` and `127.0.0.1:8001`). Cloudflare
terminates HTTPS at the edge and carries origin traffic through the encrypted
Tunnel. The demo has its own Postgres and Redis volumes and resets its fictional
workspace every six hours.

## Safe order

1. Verify the current day's Alcove database dumps and pads archive, then save
   the active `.env`, compose file, release symlink target, and Tunnel route map.
2. Add `https://app.alcove.codicam.fr/*` to the `alcove` Keycloak web client's
   redirect URIs and add `https://app.alcove.codicam.fr` to web origins. Keep
   the old host entries during the transition.
3. Add the `app.alcove.codicam.fr` Tunnel route to `http://alcove-pad:8000`.
4. Change `FRONTEND_URL`, `ALLOWED_ORIGINS`, `ALLOWED_HOSTS`, and
   `MCP_OAUTH_RESOURCE` to include the new app host. Set
   `MCP_OAUTH_LEGACY_RESOURCES` to the old MCP resource until all old tokens
   expire. Recreate only the pad service; do not drop or recreate volumes.
5. Test login through Keycloak, then pads and canvas on the new host. Keep the
   old host routed to the app until these checks pass.
6. Publish the landing origin and then point the root hostname to it. Keep
   `/api/*`, `/mcp`, and protected-resource metadata paths redirecting to the
   new app hostname so existing integrations can reconnect without changing
   their tokens.
7. Deploy the isolated demo stack and test write rejection before adding its
   public Tunnel route. Do not create a `docs` route.

## Rollback

For application configuration, restore the saved `.env` and
`docker-compose.codicam.yml`, then run `docker compose up -d pad` from the
active release directory. This restores the previous image and public URLs;
the existing database and pad volumes remain attached.

In the Cloudflare Zero Trust Tunnel route list, point `alcove.codicam.fr` back
to `http://alcove-pad:8000`, then remove only the new `app` and `demo` routes.
Leave unrelated routes and records untouched. Restore the Keycloak client by
removing the added `app` redirect URI and web origin while retaining the old
entries.

To roll back the demo deployment, run `docker compose down` with the same
project and env file. Do not pass `-v`; its dedicated demo volumes remain
available for a later restart. No production data is mounted into the demo.
