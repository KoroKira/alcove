#!/usr/bin/env bash
# Read-only audit of the shared ingress network (issue #111).
#
# Every container on this network can reach the production pad and Keycloak
# directly, bypassing Cloudflare, and can forge X-Forwarded-For /
# CF-Connecting-IP towards them. Membership must therefore stay limited to
# the Alcove entry points and the tunnel. This script lists the members and
# fails (exit 1) when a container outside the allowlist is attached, so it
# can run from cron/monitoring. It never modifies anything.
#
#   scripts/check-ingress-network.sh
#   INGRESS_NETWORK=alcove_ingress \
#   INGRESS_ALLOWLIST="cloudflared alcove-pad alcove-keycloak alcove-demo-proxy alcove-landing" \
#     scripts/check-ingress-network.sh
set -euo pipefail

NETWORK="${INGRESS_NETWORK:-alcove_ingress}"
# Container names expected on the network. Adjust per deployment; anything
# else is reported as foreign. Entries are shell patterns (Compose appends
# replica suffixes such as alcove-pad-1).
ALLOWLIST="${INGRESS_ALLOWLIST:-*cloudflared* alcove-pad* alcove-keycloak* alcove-demo-proxy alcove-landing}"

command -v docker >/dev/null 2>&1 || { printf 'docker not found\n' >&2; exit 2; }
if ! members="$(docker network inspect "$NETWORK" \
      --format '{{range .Containers}}{{.Name}}{{"\n"}}{{end}}' 2>/dev/null)"; then
  printf 'Ingress network %s not found (nothing to audit).\n' "$NETWORK" >&2
  exit 2
fi

status=0
printf 'Network %s members:\n' "$NETWORK"
while IFS= read -r name; do
  [ -n "$name" ] || continue
  allowed=false
  for pattern in $ALLOWLIST; do
    # shellcheck disable=SC2254
    case "$name" in $pattern) allowed=true; break ;; esac
  done
  if [ "$allowed" = true ]; then
    printf '  ok       %s\n' "$name"
  else
    printf '  FOREIGN  %s (can reach pad/Keycloak bypassing Cloudflare)\n' "$name"
    status=1
  fi
done <<EOF
$members
EOF
if [ "$status" -ne 0 ]; then
  printf 'Foreign container(s) on %s. If one is legitimate, add it to INGRESS_ALLOWLIST;\n' "$NETWORK" >&2
  printf 'otherwise detach it: docker network disconnect %s <container>\n' "$NETWORK" >&2
fi
exit "$status"
