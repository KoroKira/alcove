# Public read-only demo

Alcove can run as a public, read-only demo: visitors land directly in a
seeded fictional workspace (document, canvas, kanban, Gantt, LaTeX,
database), explore everything, and cannot change anything. The workspace
resets periodically.

## How it works

- `ALCOVE_DEMO_MODE=true` requires `PAD_DEV_MODE=true` (auto-login as the
  single local user, no Keycloak). The app refuses to start in demo mode
  without it, so a production deployment can never silently become a demo.
- **Read-only is enforced server-side**, not just hidden in the UI: every
  `POST`/`PUT`/`PATCH`/`DELETE` returns `403` except a short allowlist of
  read-only POSTs (logout/refresh, RAG k-NN, related pads). MCP writes,
  ingest, AI generation, pad edits, API-token/MCP-key creation and
  workspace control are all blocked. WebSocket scene mutations are
  rejected too; pointer presence still works.
- The frontend shows a "public demo — read-only" banner from
  `GET /api/app/config` (`demoMode`).
- **Seed + reset:** on startup, and then every
  `ALCOVE_DEMO_RESET_INTERVAL_HOURS` (default `6`, `0` disables the
  periodic reset), the demo user's pads are deleted and recreated from
  the fictional seed in `src/backend/services/demo_mode.py` with stable
  IDs. Manual reset, inside the pad container:

  ```bash
  python scripts/seed_demo.py
  ```

## Deploy

Use a dedicated host/VM or at least dedicated volumes — **never** point
the demo at a production database, the reset deletes the demo user's pads.

```bash
cat > .env <<'EOF'
FRONTEND_URL=https://demo.example.org
POSTGRES_PASSWORD=change-me-to-a-long-random-value
DEMO_REDIS_PASSWORD=change-me-as-well
ALCOVE_DEMO_RESET_INTERVAL_HOURS=6
EOF
docker compose -f docker-compose.demo.yml up -d --build
```

The pad container publishes no port and runs non-root (uid 10001) with a
read-only root filesystem, all capabilities dropped and CPU/memory/PID
limits; Postgres and Redis live on an internal network with no internet
egress, and Redis requires `DEMO_REDIS_PASSWORD`. The bundled nginx proxy
is the only entry point (it joins your external `alcove_ingress` network,
override with `INGRESS_NETWORK`); put your TLS reverse proxy (Caddy,
nginx, Cloudflare Tunnel, …) in front of it and make sure
`FRONTEND_URL`/`ALLOWED_ORIGINS` match the public origin exactly — the
dev-mode host guard rejects unknown `Host` headers.

Two names in this stack are load-bearing. The nginx proxy targets
`alcove-demo-pad` (a network alias declared on the demo pad service), never
the bare service name `pad`: the proxy also joins the shared ingress
network, where a production pad registers the same `pad` alias, and Docker
DNS would then resolve the demo upstream to both containers. And the demo
Redis runs as `user: "999:1000"` (the image redis user) because its `sh -c`
command bypasses the entrypoint privilege drop; as root with
`cap_drop: [ALL]` it cannot read an existing 999-owned `dump.rdb` and
crash-loops on restart.

No Ollama runs in the demo stack on purpose: anonymous AI generation is a
compute-abuse magnet, so the AI panel shows its offline state. If you
really want it, add an Ollama service, point `OLLAMA_URL` at it, and put
rate limiting in your reverse proxy.

## Checklist before going public

- [ ] Dedicated database/volumes, real `POSTGRES_PASSWORD` and `DEMO_REDIS_PASSWORD`
- [ ] TLS in front, `FRONTEND_URL` = public origin
- [ ] Try to edit a pad, create a pad, and call `POST /mcp`: all `403`
- [ ] Banner visible, seed pads present after a restart
- [ ] Reverse-proxy rate limiting on `/api/*`
- [ ] Link the hosted demo from the README hero (README currently links
      this document and states the hosted demo is not live yet; swap in the
      public URL only once the host resolves and serves the demo)
