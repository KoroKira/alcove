#!/usr/bin/env python3
"""Mesure mur + CPU + RAM *cumulée* d'une commande et de tous ses descendants.

`/usr/bin/time -v` ne donne que le pic RSS du plus gros processus ; une suite
vitest à 19 workers en lance des dizaines. Ici on échantillonne /proc toutes
les 0,5 s et on somme le RSS de l'arbre (stdlib, Linux uniquement).

    python3 scripts/agent/measure.py -- npx vitest run --maxWorkers=4
"""
import os
import resource
import subprocess
import sys
import time


def tree_rss_kb(root: int) -> tuple[int, int]:
    children: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as fh:
                ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
            with open(f"/proc/{d}/statm") as fh:
                rss[int(d)] = int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1024
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(d))
    total, n, stack = 0, 0, [root]
    while stack:
        p = stack.pop()
        total += rss.get(p, 0)
        n += 1
        stack.extend(children.get(p, []))
    return total, n


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        print(__doc__)
        return 2
    t0 = time.monotonic()
    proc = subprocess.Popen(argv)
    peak, peak_n = 0, 0
    while proc.poll() is None:
        kb, n = tree_rss_kb(proc.pid)
        if kb > peak:
            peak, peak_n = kb, n
        time.sleep(0.5)
    wall = time.monotonic() - t0
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = r.ru_utime + r.ru_stime
    print(f"[measure] exit={proc.returncode} wall={wall:.1f}s cpu={cpu:.1f}s "
          f"cores~{cpu / max(wall, 1e-6):.1f} peak_tree_rss={peak / 1024:.0f}MiB ({peak_n} procs)",
          file=sys.stderr)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
