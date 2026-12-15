"""Static guards for the public demo stack (docker-compose.demo.yml).

Incident 2026-12-15, two deploy-time hotfixes that must stay upstream:

1. The demo nginx proxied to the bare service name ``pad``. The proxy also
   sits on the shared ingress network, where the production pad registers
   the same ``pad`` alias, so Docker DNS resolved ``pad`` to both
   containers and demo-alcove intermittently served the production app
   (``demoMode:false``). The upstream must be the demo-specific name
   ``alcove-demo-pad``, declared as a network alias on the demo pad.
2. The demo Redis ``sh -c`` command bypasses the image entrypoint
   privilege drop; with ``cap_drop: [ALL]`` root has no DAC_OVERRIDE and
   cannot read an existing 999-owned ``dump.rdb`` (mode 600), so Redis
   crash-looped on restart. It must run as the image redis user 999:1000.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE = (REPO_ROOT / "docker-compose.demo.yml").read_text(encoding="utf-8")
NGINX_CONF = (REPO_ROOT / "deploy/demo/default.conf.template").read_text(encoding="utf-8")


def service_block(name: str) -> str:
    """Return the raw text of one service in docker-compose.demo.yml."""
    lines = COMPOSE.splitlines()
    start = next(i for i, line in enumerate(lines) if line == f"  {name}:")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.strip() and not line.startswith("    "):
            end = i
            break
    return "\n".join(lines[start:end])


def test_demo_nginx_proxies_to_demo_specific_upstream():
    targets = re.findall(r"proxy_pass\s+http://([^;\s]+);", NGINX_CONF)
    assert len(targets) >= 2, "expected /api/ and / locations to proxy"
    assert set(targets) == {"alcove-demo-pad:8000"}, targets


def test_demo_pad_declares_unambiguous_alias():
    block = service_block("pad")
    assert "container_name: alcove-demo-pad" in block
    assert re.search(r"aliases:\s*\[alcove-demo-pad\]", block), block


def test_demo_redis_runs_as_redis_user():
    block = service_block("redis")
    # Context that makes the user pin load-bearing; if either goes away the
    # pin should be revisited, not silently kept.
    assert "cap_drop: [ALL]" in block
    assert "sh -c" in block
    assert re.search(r'^\s+user:\s*"999:1000"\s*$', block, re.MULTILINE), block
