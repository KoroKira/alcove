# Codicam Alcove host transition

This runbook moves Alcove from `alcove.codicam.fr` to `app.alcove.codicam.fr`
without changing its database or invalidating existing MCP/API tokens.

## Target routes

| Host | Cloudflare Tunnel origin |
| --- | --- |
| `alcove.codicam.fr` | `http://alcove-landing:80` |
| `app.alcove.codicam.fr` | `http://alcove-pad:8000` |
| `demo.alcove.codicam.fr` | `http://alcove-demo-proxy:80` |
| `docs.alcove.codicam.fr` | Reserved; no DNS record and no tunnel route |

The origins are reachable over Docker networks. The landing and demo pad use
loopback-only host ports (`127.0.0.1:18001` and `127.0.0.1:8001`). The demo pad
is not attached to the Tunnel ingress network;
only its Nginx proxy is. That proxy trusts `CF-Connecting-IP` only from the
current `codicam-cloudflared` container address (`172.23.0.5`) and enforces
local request limits because the Cloudflare zone's
single rate-limit rule is already used by another service. The app rejects all
demo writes with HTTP 403. The demo has its own Postgres and Redis volumes and
resets its fictional workspace every six hours.

Cloudflare Universal SSL on this zone does not cover the multi-level `app` and
`demo` names. Use Cloudflare for SaaS custom hostnames for those two names and
the fallback-origin-through-Tunnel design. Do not publish either DNS target
until each custom hostname certificate reports active. Keep TLS at the edge;
the origin remains reachable only through the Tunnel and Docker networks.

## Safe order

1. Verify the current day's Alcove database dumps and pads archive, then save
   the active `.env`, compose file, release symlink target, and Tunnel route map.
2. Add `https://app.alcove.codicam.fr/*` to the `alcove` Keycloak web client's
   redirect URIs and add `https://app.alcove.codicam.fr` to web origins. Keep
   the old host entries during the transition.
3. Configure the SaaS fallback origin through the existing Tunnel, then add
   the `app.alcove.codicam.fr` Tunnel route to `http://alcove-pad:8000`. Add
   the demo route to `http://alcove-demo-proxy:80`; never route the Tunnel
   directly to the demo pad.
4. Create only the `app` and `demo` custom hostnames. Wait until both edge
   certificates are active and verify the HTTPS handshakes before changing the
   corresponding DNS targets. Do not create a `docs` hostname or DNS record.
5. Change `FRONTEND_URL`, `ALLOWED_ORIGINS`, `ALLOWED_HOSTS`, and
   `MCP_OAUTH_RESOURCE` to include the new app host. Set
   `MCP_OAUTH_LEGACY_RESOURCES` to the old MCP resource until all old tokens
   expire. Recreate only the pad service; do not drop or recreate volumes.
6. Test login through Keycloak, then pads and canvas on the new host. Keep the
   old host routed to the app until these checks pass.
7. Publish the landing origin and then point the root hostname to it. Keep
   `/api/*`, `/mcp`, and protected-resource metadata paths redirecting to the
   new app hostname so existing integrations can reconnect without changing
   their tokens.
8. Deploy the isolated demo stack and test read access, rate limiting, and
   write rejection before adding its
   public Tunnel route. Do not create a `docs` route.

## Rollback

For application configuration, restore the saved `.env` and
`docker-compose.codicam.yml`, then run `docker compose up -d pad` from the
active release directory. This restores the previous image and public URLs;
the existing database and pad volumes remain attached.

In the Cloudflare Zero Trust Tunnel route list, point `alcove.codicam.fr` back
to `http://alcove-pad:8000`, then remove only the new `app` and `demo` routes
and custom hostnames. Restore only the Alcove DNS records to their saved values.
Leave unrelated routes and records untouched. Restore the Keycloak client by
removing the added `app` redirect URI and web origin while retaining the old
entries.

To roll back the demo deployment, run `docker compose down` with the same
project and env file. Do not pass `-v`; its dedicated demo volumes remain
available for a later restart. No production data is mounted into the demo.
