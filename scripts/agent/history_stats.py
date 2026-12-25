#!/usr/bin/env python3
"""Agrégats de temps d'attente des agents (Claude Code + Codex), stdlib only.

Lit les transcripts en lecture seule et n'imprime que des agrégats et des
*signatures* de commandes (2-3 premiers mots, arguments masqués) : aucun
contenu de message, aucun argument libre, aucune sortie d'outil.

    python3 scripts/agent/history_stats.py                 # tout l'historique
    python3 scripts/agent/history_stats.py --filter alko   # projets dont le chemin contient "alko"
    python3 scripts/agent/history_stats.py --json out.json # agrégats machine

Mesure : durée = horodatage tool_result - horodatage tool_use (Claude) ou
create_time sortie - create_time appel (Codex). Inclut l'attente d'approbation
de permission éventuelle et la latence d'écriture du transcript ; les appels
parallèles d'un même tour se chevauchent (la somme surestime le mur).
"""
from __future__ import annotations

import argparse
import ast
import collections
import glob
import json
import os
import re
import statistics
import sys
from datetime import datetime

HOME = os.path.expanduser("~")
SECRETISH = re.compile(r"(?i)(token|secret|passw|apikey|api_key|bearer|authorization|cookie)")
CATS = [
    ("sleep/poll", re.compile(r"(^|[;&|(\s])(sleep|watch)\s|until\s|while\s.*sleep|wait_for|timeout\s+\d+\s+bash")),
    ("docker-build", re.compile(r"docker\s+(compose\s+.*)?build|docker\s+buildx|compose\s+.*--build")),
    ("docker", re.compile(r"\bdocker\b|\bpodman\b")),
    ("e2e/playwright", re.compile(r"playwright|chromium|e2e")),
    ("test-py", re.compile(r"\bpytest\b|python3? -m pytest|unittest")),
    ("test-js", re.compile(r"vitest|\bnpm (run )?test|npx jest|\bjest\b|node --test")),
    ("build-js", re.compile(r"vite build|npm run build|\btsc\b|npm run (typecheck|lint)|eslint")),
    ("install", re.compile(r"npm (ci|install|i)\b|pip3? install|uv pip|apt(-get)? ")),
    ("search", re.compile(r"(^|[|;&\s])(grep|rg|find|fd|ag|locate)\s")),
    ("git-remote", re.compile(r"git (push|fetch|pull|clone|ls-remote)|\btea\b|\bgh\b|curl .*gitea|api/v1/repos")),
    ("git", re.compile(r"\bgit\b")),
    ("http", re.compile(r"\bcurl\b|\bwget\b|httpie")),
    ("ollama/llm", re.compile(r"ollama|claude -p|codex exec")),
    ("python", re.compile(r"\bpython3?\b")),
    ("node", re.compile(r"\bnode\b|\bnpx\b|\bnpm\b")),
]


def category(cmd: str) -> str:
    cmd = re.sub(r"<<-?\s*'?(\w+)'?.*", "<<HEREDOC", cmd, flags=re.S)  # corps de heredoc = script, pas commande
    for name, rx in CATS:
        if rx.search(cmd):
            return name
    return "other-shell"


def signature(cmd: str) -> str:
    """Forme anonymisée : premiers mots du premier segment utile."""
    cmd = re.sub(r"'[^']*'|\"[^\"]*\"", "Q", cmd)
    cmd = re.sub(r"<<-?\s*'?(\w+)'?.*", "<<HEREDOC", cmd, flags=re.S)
    segs = [s.strip() for s in re.split(r"&&|\|\||;|\n", cmd) if s.strip()]
    segs = [s for s in segs if not re.match(r"^(cd|export|set|source|\.|echo|printf|true|nice)\b", s)] or segs or [""]
    toks = []
    for t in segs[0].split():
        if t in ("nice", "-n", "10", "timeout", "env", "sudo", "time") or re.match(r"^\w+=", t):
            continue
        if SECRETISH.search(t) or len(t) > 40:
            t = "ARG"
        t = re.sub(r"\d+", "N", t)
        t = re.sub(r"^(/home/[^/]+|~)", "~", t)
        toks.append(t)
        if len(toks) >= 3:
            break
    return " ".join(toks) or "?"


def ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def full_vs_targeted(cmd: str) -> str | None:
    m = re.search(r"pytest\b(.*)", cmd)
    if m:
        rest = m.group(1).split("|")[0]
        target = [a for a in rest.split() if not a.startswith("-") and ("/" in a or a.endswith(".py") or "::" in a)]
        dir_only = target and all(re.fullmatch(r"[\w./-]*tests/?", a) for a in target)
        return "py-full" if (not target or dir_only) else "py-targeted"
    m = re.search(r"vitest(?: run)?(.*)|npm (?:run )?test(.*)", cmd)
    if m:
        rest = (m.group(1) or m.group(2) or "").split("|")[0]
        has = any(not a.startswith("-") and a not in ("run", "--") for a in rest.split())
        return "js-targeted" if has else "js-full"
    return None


def claude_calls(paths):
    for f in paths:
        project = f.split("/projects/")[-1].split("/")[0]
        uses, res = {}, {}
        try:
            fh = open(f, errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                t = ts(d.get("timestamp", ""))
                msg = d.get("message") or {}
                content = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(content, list):
                    continue
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_use":
                        uses[c["id"]] = (t, c.get("name"), c.get("input") or {}, d.get("sessionId"))
                    elif c.get("type") == "tool_result":
                        tur = d.get("toolUseResult") if isinstance(d.get("toolUseResult"), dict) else {}
                        body = c.get("content")
                        size = len(body) if isinstance(body, str) else sum(len(x.get("text", "")) for x in body or [] if isinstance(x, dict))
                        res[c.get("tool_use_id")] = (t, bool(c.get("is_error")), size, tur)
        for uid, (t0, name, inp, sess) in uses.items():
            if uid not in res:
                continue
            t1, err, size, tur = res[uid]
            if t0 is None or t1 is None:
                continue
            cmd = inp.get("command", "") if name == "Bash" else ""
            yield dict(src="claude", project=project, session=sess, tool=name, dur=max(0.0, t1 - t0), err=err,
                       size=size, cmd=cmd, bg=bool(inp.get("run_in_background") or tur.get("backgroundTaskId")),
                       timed_out=bool(tur.get("timedOutAfterMs")), interrupted=bool(tur.get("interrupted")),
                       lines=tur.get("file", {}).get("numLines") if isinstance(tur.get("file"), dict) else None, t0=t0)


def codex_calls(paths):
    for f in paths:
        calls, outs, cwd = {}, {}, "?"
        with open(f, errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                p = d.get("payload")
                if not isinstance(p, dict):
                    continue
                if d.get("type") == "session_meta":
                    cwd = p.get("cwd") or "?"
                meta = p.get("internal_chat_message_metadata_passthrough")
                try:
                    ct = ast.literal_eval(meta).get("create_time") if isinstance(meta, str) else None
                except Exception:
                    ct = None
                if p.get("type") in ("custom_tool_call", "function_call"):
                    calls[p.get("call_id")] = (ct, p.get("name"), p.get("input") or p.get("arguments") or "")
                elif p.get("type") in ("custom_tool_call_output", "function_call_output"):
                    out = str(p.get("output", ""))
                    wall = re.search(r"Wall time ([\d.]+) seconds", out)
                    bad = re.search(r"(?:exit(?:ed with)? code|Exit code:?)\s*([1-9]\d*)", out)
                    outs[p.get("call_id")] = (ct, float(wall.group(1)) if wall else None, len(out), bool(bad))
        project = "codex:" + cwd.replace(HOME, "~")
        for cid, (t0, name, inp) in calls.items():
            if cid not in outs:
                continue
            t1, wall, size, bad = outs[cid]
            dur = wall if wall is not None else (t1 - t0 if t0 and t1 else None)
            if dur is None:
                continue
            cmds = re.findall(r"`([^`]{2,})`", inp) if isinstance(inp, str) else []
            cmd = " ; ".join(cmds) if cmds else (inp if name == "exec_command" else "")
            yield dict(src="codex", project=project, session=f, tool=name, dur=max(0.0, dur), err=bad,
                       size=size, cmd=cmd, bg=False, timed_out=False, interrupted=False, lines=None, t0=t0)


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--filter", default="", help="sous-chaîne du projet/cwd (ex. alko, alcove)")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", help="écrit les agrégats dans ce fichier")
    a = ap.parse_args()

    cl = glob.glob(f"{HOME}/.claude/projects/**/*.jsonl", recursive=True)
    cx = glob.glob(f"{HOME}/.codex/sessions/**/*.jsonl", recursive=True)
    rows = [r for r in list(claude_calls(cl)) + list(codex_calls(cx)) if a.filter in r["project"]]
    # > 1 h : session abandonnée / approbation jamais donnée, pas une attente d'outil réelle.
    stale = [r for r in rows if r["dur"] > 3600]
    rows = [r for r in rows if r["dur"] <= 3600]
    if stale:
        print(f"(écartés : {len(stale)} appels > 1 h, outils {sorted({r['tool'] for r in stale})})")
    if not rows:
        print("aucun appel trouvé")
        return 1
    out = {}
    tot = sum(r["dur"] for r in rows)
    sessions = len({(r["src"], r["session"]) for r in rows})
    print(f"# {len(rows)} appels d'outils, {sessions} sessions, attente cumulée {tot/3600:.1f} h"
          f" (claude {sum(r['dur'] for r in rows if r['src']=='claude')/3600:.1f} h,"
          f" codex {sum(r['dur'] for r in rows if r['src']=='codex')/3600:.1f} h)")
    out["total_s"], out["calls"], out["sessions"] = tot, len(rows), sessions

    def table(title, key, rs, n=a.top):
        g = collections.defaultdict(list)
        for r in rs:
            g[key(r)].append(r["dur"])
        items = sorted(g.items(), key=lambda kv: -sum(kv[1]))[:n]
        print(f"\n## {title}\n{'clé':44} {'n':>5} {'total min':>9} {'p50 s':>7} {'p95 s':>7} {'max s':>7}")
        for k, v in items:
            print(f"{str(k)[:44]:44} {len(v):5} {sum(v)/60:9.1f} {statistics.median(v):7.1f} {pct(v,.95):7.1f} {max(v):7.1f}")
        out[title] = [dict(key=k, n=len(v), total_s=sum(v), p50=statistics.median(v), p95=pct(v, .95), max=max(v)) for k, v in items]

    table("par outil", lambda r: f"{r['src']}:{r['tool']}", rows)
    sh = [r for r in rows if r["cmd"]]
    table("shell par catégorie", lambda r: category(r["cmd"]), sh)
    table("shell par signature (top attente)", lambda r: signature(r["cmd"]), sh)
    table("par projet", lambda r: r["project"][-44:], rows, 12)

    slow = [r for r in sh if r["dur"] >= 30]
    print(f"\n## appels shell >= 30 s : {len(slow)} ({sum(r['dur'] for r in slow)/60:.0f} min,"
          f" {100*sum(r['dur'] for r in slow)/max(1,sum(r['dur'] for r in sh)):.0f}% de l'attente shell)")
    tests = collections.defaultdict(list)
    for r in sh:
        k = full_vs_targeted(r["cmd"])
        if k:
            tests[k].append(r["dur"])
    print("\n## suites de tests : entières vs ciblées")
    for k, v in sorted(tests.items()):
        print(f"{k:12} n={len(v):4} total={sum(v)/60:6.1f} min p50={statistics.median(v):6.1f}s max={max(v):7.1f}s")
    out["tests"] = {k: dict(n=len(v), total_s=sum(v)) for k, v in tests.items()}

    sig = collections.Counter(signature(r["cmd"]) for r in sh)
    print("\n## commandes les plus répétées")
    for k, n in sig.most_common(a.top):
        print(f"{n:5}  {k}")
    errs = collections.Counter((r["tool"], category(r["cmd"]) if r["cmd"] else "-") for r in rows if r["err"])
    print(f"\n## erreurs d'outils : {sum(errs.values())} / {len(rows)}")
    for k, n in errs.most_common(10):
        print(f"{n:5}  {k}")
    print(f"\n## timeouts : {sum(r['timed_out'] for r in rows)}, interrompus : {sum(r['interrupted'] for r in rows)},"
          f" en arrière-plan : {sum(r['bg'] for r in rows)}")
    big = [r for r in rows if r["size"] > 40000]
    print(f"## résultats > 40 ko renvoyés au modèle : {len(big)} (par outil : "
          f"{dict(collections.Counter(r['tool'] for r in big))})")
    reads = [r["lines"] for r in rows if r["tool"] == "Read" and r["lines"]]
    if reads:
        print(f"## Read : {len(reads)} lectures, p50 {statistics.median(reads)} lignes, >= 1000 lignes : {sum(x >= 1000 for x in reads)}")
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(out, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
