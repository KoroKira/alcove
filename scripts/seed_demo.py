#!/usr/bin/env python3
"""Manually reset the public demo workspace to its fictional seed.

Run inside the pad container, e.g.:

    docker compose -f docker-compose.demo.yml exec pad python scripts/seed_demo.py

Refuses to run unless ALCOVE_DEMO_MODE=true, so it can never wipe a
real workspace by accident.
"""

import asyncio
import os
import sys

# Repo layout: <root>/scripts/seed_demo.py + <root>/src/backend.
# Container layout: /app/scripts/seed_demo.py + backend files in /app.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _candidate in (os.path.join(_HERE, "..", "src", "backend"), os.path.join(_HERE, "..")):
    if os.path.isdir(os.path.join(_candidate, "services")):
        sys.path.insert(0, os.path.abspath(_candidate))
        os.chdir(os.path.abspath(_candidate))
        break


async def main() -> int:
    if os.getenv("ALCOVE_DEMO_MODE", "false").lower() != "true":
        print("Refusing: ALCOVE_DEMO_MODE is not true.", file=sys.stderr)
        return 2
    from database import init_db
    from database.database import async_session
    from services.demo_mode import seed_demo_workspace

    await init_db()
    async with async_session() as session:
        count = await seed_demo_workspace(session)
    print(f"Demo workspace reset: {count} pads seeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
