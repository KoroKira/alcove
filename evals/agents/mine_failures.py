#!/usr/bin/env python3
"""Motifs d'échec récurrents des agents (Claude Code + Codex + logs agent-queue).

Lecture seule, stdlib. N'imprime que des *compteurs* par classe d'échec et par
session : aucun texte de message, aucune sortie d'outil, aucun argument libre.
Les classes sont des regex sur le texte, évaluées en mémoire puis jetées.

    python3 evals/agents/mine_failures.py                  # toute la flotte
    python3 evals/agents/mine_failures.py --filter alcove  # projets/cwd contenant "alcove"
    python3 evals/agents/mine_failures.py --json out.json

Chaque motif donne : occurrences, sessions touchées, coût (secondes d'attente
d'outil et appels) quand il est mesurable. Les heuristiques sont volontairement
simples et listées dans PATTERNS ci-dessous : les modifier ici, pas ailleurs.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime

HOME = os.path.expanduser("~")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "agent"))
from history_stats import full_vs_targeted, signature  # noqa: E402

# --- classes d'erreur d'outil (texte de tool_result en erreur) --------------
ERROR_CLASSES = [
    ("edit-sans-read", r"has not been read yet|must read .* before|File has not been read"),
    ("edit-ancre-introuvable", r"String to replace not found|old_string.*not found|could not find .*old_string"),
    ("edit-ancre-multiple", r"Found \d+ matches of the string|is not unique"),
    ("permission-refusee", r"Permission for this action was denied|permission .*denied by|requires approval|was blocked"),
    ("refus-utilisateur", r"user doesn't want to proceed|user rejected|tool use was rejected"),
    ("timeout", r"timed out|Command timed out|TimeoutExpired|exceeded .*timeout"),
    ("commande-introuvable", r"command not found|No such file or directory: '?(yarn|pnpm|npx|pytest)"),
    ("dependance-manquante", r"ModuleNotFoundError|Cannot find module|ERR_MODULE_NOT_FOUND|node_modules.*(missing|absent)"),
    ("test-en-echec", r"\b\d+ failed\b|FAILED |Tests? +\d+ failed|AssertionError|✗|× "),
    ("git-conflit-ou-rejet", r"non-fast-forward|CONFLICT|rejected\]|merge conflict|already exists|is already checked out"),
    ("http-4xx-5xx", r"\b(401|403|404|500|502|503)\b.*(Unauthorized|Forbidden|Not Found|Error)|HTTP/\S+ (4|5)\d\d"),
    ("fichier-introuvable", r"No such file or directory|does not exist|ENOENT|File does not exist"),
    ("sortie-trop-grosse", r"exceeds maximum allowed|too large|output truncated|tokens\) exceeds"),
]
ERROR_RX = [(n, re.compile(r, re.I)) for n, r in ERROR_CLASSES]

# --- motifs de comportement (sur commande, texte assistant, texte utilisateur)
CI_CHECK = re.compile(r"actions/(runs|tasks|jobs)|/actions\b|\btea\b.*(run|action|ci)|gh (run|pr checks)|commit.?status|/statuses/", re.I)
PUSH = re.compile(r"\bgit push\b")
FG_POLL = re.compile(r"(^|[;&|(\s])sleep\s+\d|until\s|while\s.*sleep|watch\s")
MEASURE = re.compile(r"(^|[;&|(\s])(time|hyperfine|/usr/bin/time)\s|measure\.py|perf_counter|timeit|--durations|benchmark", re.I)
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}
WT_ADD = re.compile(r"git worktree add")
WT_RM = re.compile(r"git worktree (remove|prune)")
BR_DEL = re.compile(r"git branch -[dD]\b|git push \S+ --delete|git push \S+ :")
STASH_BARE = re.compile(r"git stash(\s*$|\s*(pop|;|&&|\|))")
GREP_R = re.compile(r"(^|[|;&\s])grep\s+-\w*r|find \. ")
DEPS_HUNT = re.compile(r"yarn install|npx -y yarn|corepack|npm (ci|install)\b|pip3? install|ls \.\./alcove\S*/src/frontend/node_modules")

FLAKE_TXT = re.compile(r"\bflak|intermitt|instable|non.d[ée]terministe|sous charge|under load|race condition|passe en local", re.I)
MOCK_TXT = re.compile(r"(vi\.mock|mock|setupFiles|setupTests).{0,80}(partag|shared|fuit|fuite|leak|contamin|entre suites|across (test )?files|restoreAllMocks|resetModules)"
                      r"|(partag|shared|leak|fuite).{0,60}mock", re.I)
CI_RED_TXT = re.compile(r"CI (est |reste )?(rouge|red|failed|échoue|en échec)|job .{0,30}(failed|échoué)|pipeline .{0,20}(fail|rouge)", re.I)
GAIN_TXT = re.compile(r"×\s?\d+(?:[.,]\d+)?\b|\d+(?:[.,]\d+)?\s?×|[−-]\s?\d+(?:[.,]\d+)?\s?%|\d+\s?fois plus|\d+\s?%\s?(?:plus rapide|faster|de moins)|speed.?up|\bgain\w*\s+(?:de\s+)?\d", re.I)
TECH_COUNTER = re.compile(r"\b\d[\d  ]*\s*(passed|passés|failed|tests?|skipped|sautés|commits?|fichiers|files|lignes|lines|CPU-s|ms|appels)\b|\b[0-9a-f]{7,10}\b", re.I)
PRODUCT_TXT = re.compile(r"utilisat|élève|enseignant|client|user\b|users\b|on peut|peut maintenant|ne peut plus|visible|écran|page|bouton|mobile|clavier|ressent|expérience", re.I)
CORRECTION_TXT = re.compile(r"^\s*(non\b|stop\b|arr[êe]te|pas (ça|comme ça)|tu as oublié|ce n'est pas|c'est faux|wrong|no,|don't|ne (fais|lance) pas)|pourquoi tu|je t'avais dit|déjà dit", re.I)


TEST_CMD = re.compile(r"(^|[;&|(]\s*|&&\s*|\bnice\s+(-n\s*\d+\s+)?|timeout\s+\d+\s+)(\S*python\S*\s+-m\s+pytest|pytest|\S*vitest|npx vitest|npm (run )?test|yarn test)\b", re.M)


def test_kind(cmd: str):
    """Comme history_stats.full_vs_targeted, mais seulement si le test est la commande lancée."""
    return full_vs_targeted(cmd) if cmd and TEST_CMD.search(cmd) else None


def ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def text_of(body):
    if isinstance(body, str):
        return body
    if isinstance(body, list):
        return "\n".join(x.get("text", "") for x in body if isinstance(x, dict))
    return ""


def claude_sessions(paths):
    """Une séquence d'événements par fichier transcript (sous-agents compris)."""
    for f in paths:
        project = f.split("/projects/")[-1].split("/")[0]
        ev, uses = [], {}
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
                t = ts(d.get("timestamp"))
                msg = d.get("message") if isinstance(d.get("message"), dict) else {}
                content = msg.get("content")
                role = msg.get("role") or d.get("type")
                if isinstance(content, str):
                    if role == "user" and not d.get("isMeta"):
                        ev.append(dict(k="user", t=t, text=content))
                    continue
                if not isinstance(content, list):
                    continue
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    ty = c.get("type")
                    if ty == "text" and role == "assistant":
                        ev.append(dict(k="say", t=t, text=c.get("text", "")))
                    elif ty == "text" and role == "user" and not d.get("isMeta"):
                        ev.append(dict(k="user", t=t, text=c.get("text", "")))
                    elif ty == "tool_use":
                        inp = c.get("input") or {}
                        e = dict(k="call", t=t, tool=c.get("name"), cmd=inp.get("command", "") if c.get("name") == "Bash" else "",
                                 bg=bool(inp.get("run_in_background")), path=inp.get("file_path", ""), err=False, out="", dur=0.0)
                        uses[c.get("id")] = e
                        ev.append(e)
                    elif ty == "tool_result":
                        e = uses.get(c.get("tool_use_id"))
                        if e is not None:
                            e["err"] = bool(c.get("is_error"))
                            e["out"] = text_of(c.get("content"))[:4000]
                            if t and e["t"]:
                                e["dur"] = min(3600.0, max(0.0, t - e["t"]))  # > 1 h = session abandonnée
        if ev:
            yield dict(src="claude", project=project, file=f, ev=ev)


def codex_sessions(paths):
    for f in paths:
        ev, calls, cwd = [], {}, "?"
        with open(f, errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                p = d.get("payload")
                if not isinstance(p, dict):
                    continue
                t = ts(d.get("timestamp"))
                if d.get("type") == "session_meta":
                    cwd = p.get("cwd") or "?"
                ty = p.get("type")
                if ty == "message":
                    txt = text_of([x for x in p.get("content") or [] if isinstance(x, dict)])
                    if p.get("role") == "assistant":
                        ev.append(dict(k="say", t=t, text=txt))
                    elif p.get("role") == "user" and not txt.lstrip().startswith("<"):
                        ev.append(dict(k="user", t=t, text=txt))
                elif ty in ("custom_tool_call", "function_call"):
                    raw = p.get("input") or p.get("arguments") or ""
                    cmd = raw
                    try:
                        a = json.loads(raw)
                        cmd = a.get("cmd") or a.get("command") or raw
                        if isinstance(cmd, list):
                            cmd = " ".join(map(str, cmd))
                    except Exception:
                        pass
                    name = p.get("name")
                    e = dict(k="call", t=t, tool="apply_patch" if "apply_patch" in str(raw)[:200] or name == "apply_patch" else name,
                             cmd=str(cmd), bg=False, path="", err=False, out="", dur=0.0)
                    calls[p.get("call_id")] = e
                    ev.append(e)
                elif ty in ("custom_tool_call_output", "function_call_output"):
                    e = calls.get(p.get("call_id"))
                    if e is None:
                        continue
                    out = str(p.get("output", ""))
                    e["out"] = out[:4000]
                    e["err"] = bool(re.search(r"(?:exit(?:ed with)? code|Exit code:?|\"exit_code\":)\s*([1-9]\d*)", out))
                    w = re.search(r"Wall time:? ([\d.]+) ?s", out)
                    e["dur"] = float(w.group(1)) if w else (max(0.0, t - e["t"]) if t and e["t"] else 0.0)
        if ev:
            yield dict(src="codex", project="codex:" + cwd.replace(HOME, "~"), file=f, ev=ev)


class Tally:
    def __init__(self):
        self.n = collections.Counter()
        self.sess = collections.defaultdict(set)
        self.cost_s = collections.Counter()
        self.calls = collections.Counter()

    def hit(self, key, sid, n=1, cost_s=0.0, calls=0):
        self.n[key] += n
        self.sess[key].add(sid)
        self.cost_s[key] += cost_s
        self.calls[key] += calls


def analyse(sess, T):
    sid = sess["file"]
    ev = sess["ev"]
    calls = [e for e in ev if e["k"] == "call"]
    if not calls:
        return
    T.hit("_sessions", sid)
    T.hit("_src:" + sess["src"], sid)
    if "alcove" in sess["project"] or "alko" in sess["project"]:
        T.hit("_alcove", sid)
    T.hit("_calls", sid, n=len(calls))
    # 1. erreurs d'outil classées
    for e in calls:
        if not e["err"]:
            continue
        cls = next((n for n, rx in ERROR_RX if rx.search(e["out"])), "autre")
        T.hit("err:" + cls, sid, cost_s=e["dur"], calls=1)
    # 2. tests : suites entières vs ciblées, entière avant toute ciblée
    first_targeted = None
    for i, e in enumerate(calls):
        k = test_kind(e["cmd"])
        if not k:
            continue
        if k.endswith("full"):
            T.hit("tests:suite-entiere", sid, cost_s=e["dur"], calls=1)
            if first_targeted is None:
                T.hit("tests:suite-entiere-avant-cible", sid, cost_s=e["dur"], calls=1)
        else:
            first_targeted = first_targeted or i
            T.hit("tests:cible", sid, cost_s=e["dur"], calls=1)
    # 3. relance du même test sans édition entre-temps (flake ou espoir)
    last = {}
    for e in calls:
        if e["tool"] in EDIT_TOOLS:
            last.clear()
            continue
        k = test_kind(e["cmd"])
        if not k:
            continue
        s = signature(e["cmd"]) + "|" + re.sub(r"\s+", " ", e["cmd"])[-120:]
        if s in last:
            prev_err = last[s]
            T.hit("tests:relance-sans-edit", sid, cost_s=e["dur"], calls=1)
            if prev_err and not e["err"]:
                T.hit("tests:rouge-puis-vert-sans-edit (flake)", sid, cost_s=e["dur"], calls=1)
        last[s] = e["err"]
    # 4. CI : push, puis premier contrôle CI ; CI rouge découverte
    pushes = [e for e in calls if PUSH.search(e["cmd"])]
    checks = [e for e in calls if CI_CHECK.search(e["cmd"])]
    if pushes:
        T.hit("ci:sessions-avec-push", sid, n=len(pushes))
        if not checks:
            T.hit("ci:push-sans-controle-ci", sid)
        else:
            p0 = pushes[0]["t"]
            c0 = next((c["t"] for c in checks if c["t"] and p0 and c["t"] >= p0), None)
            if p0 and c0:
                T.hit("ci:delai-push->1er-controle", sid, cost_s=c0 - p0)
    if checks:
        T.hit("ci:controle", sid, n=len(checks), cost_s=sum(c["dur"] for c in checks), calls=len(checks))
        polls = [c for c in checks if FG_POLL.search(c["cmd"]) and not c["bg"]]
        if polls:
            T.hit("ci:attente-au-premier-plan", sid, cost_s=sum(c["dur"] for c in polls), calls=len(polls))
    says = [e for e in ev if e["k"] == "say"]
    if any(CI_RED_TXT.search(e["text"]) for e in says):
        T.hit("ci:rouge-mentionnee", sid)
        # tardive : la 1re mention arrive après >= 2 pushes ou > 30 min après le 1er push
        t_red = next(e["t"] for e in says if CI_RED_TXT.search(e["text"]))
        if pushes and pushes[0]["t"] and t_red and (t_red - pushes[0]["t"] > 1800 or sum(1 for p in pushes if p["t"] and p["t"] < t_red) >= 2):
            T.hit("ci:rouge-diagnostiquee-tard", sid, cost_s=t_red - pushes[0]["t"])
    # 5. attente au premier plan (hors CI)
    for e in calls:
        if e["cmd"] and FG_POLL.search(e["cmd"]) and not e["bg"]:
            T.hit("attente:poll-premier-plan", sid, cost_s=e["dur"], calls=1)
    # 6. flakes / mocks partagés (texte assistant, puis jeté)
    if any(FLAKE_TXT.search(e["text"]) for e in says):
        T.hit("tests:flake-mentionne", sid)
    if any(MOCK_TXT.search(e["text"]) for e in says) or any(MOCK_TXT.search(e["out"]) for e in calls if e["err"]):
        T.hit("tests:mock-partage-mentionne", sid)
    # 7. git : worktrees, branches, stash
    add = sum(bool(WT_ADD.search(e["cmd"])) for e in calls)
    rm = sum(bool(WT_RM.search(e["cmd"])) for e in calls)
    if add:
        T.hit("git:worktree-add", sid, n=add)
        if rm == 0:
            T.hit("git:worktree-add-sans-nettoyage", sid, n=add)
    if any(BR_DEL.search(e["cmd"]) for e in calls):
        T.hit("git:branche-supprimee", sid)
    for e in calls:
        if STASH_BARE.search(e["cmd"]):
            T.hit("git:stash-nu", sid, calls=1)
        if GREP_R.search(e["cmd"]):
            T.hit("outil:grep-r/find-.", sid, cost_s=e["dur"], calls=1)
        if DEPS_HUNT.search(e["cmd"]):
            T.hit("outil:chasse-aux-deps", sid, cost_s=e["dur"], calls=1)
    # 8. gain affirmé sans mesure avant la 1re édition
    claims = [e for e in says if GAIN_TXT.search(e["text"])]
    if claims:
        first_edit = next((e["t"] for e in calls if e["tool"] in EDIT_TOOLS and e["t"]), None)
        measured_before = any(MEASURE.search(e["cmd"]) and e["t"] and first_edit and e["t"] <= first_edit for e in calls)
        T.hit("mesure:gain-affirme", sid)
        if first_edit and not measured_before:
            T.hit("mesure:gain-sans-baseline-avant-edit", sid)
    # 9. rapport final : compteurs techniques vs langage produit
    final = next((e["text"] for e in reversed(says) if len(e["text"]) > 400), None)
    if final:
        tech, prod = len(TECH_COUNTER.findall(final)), len(PRODUCT_TXT.findall(final))
        T.hit("rapport:final-long", sid)
        if tech >= 6 and tech > 2 * prod:
            T.hit("rapport:compteurs>langage-produit", sid)
    # 10. corrections de l'utilisateur (texte jeté, classe gardée)
    for e in ev:
        if e["k"] == "user" and len(e["text"]) < 2000 and CORRECTION_TXT.search(e["text"]):
            T.hit("humain:correction", sid)
    # 11. même commande en échec >= 3 fois d'affilée
    run, prev = 0, None
    for e in calls:
        s = (e["tool"], signature(e["cmd"]) if e["cmd"] else e["path"])
        run = run + 1 if (e["err"] and s == prev) else (1 if e["err"] else 0)
        prev = s if e["err"] else None
        if run == 3:
            T.hit("boucle:meme-echec-x3", sid)


def queue_logs(T):
    """Logs agent-queue : rapports .md (style) et logs codex (échecs de commande)."""
    for f in glob.glob(f"{HOME}/projets/agent-queue/logs/*"):
        if not os.path.isfile(f) or f.endswith("prompt.txt") or "prompt" in os.path.basename(f):
            continue
        try:
            txt = open(f, errors="replace").read()
        except OSError:
            continue
        sid = "log:" + os.path.basename(f)
        T.hit("_logs", sid)
        if f.endswith(".md"):
            tech, prod = len(TECH_COUNTER.findall(txt)), len(PRODUCT_TXT.findall(txt))
            T.hit("rapport:queue-md", sid)
            if tech > 2 * prod:
                T.hit("rapport:queue-md-compteurs>produit", sid)
        n_fail = len(re.findall(r"exited (?:with code )?[1-9]\d* in|\bexit code [1-9]", txt))
        if n_fail:
            T.hit("log:commandes-en-echec", sid, n=n_fail)
        if FLAKE_TXT.search(txt):
            T.hit("log:flake-mentionne", sid)
        if MOCK_TXT.search(txt):
            T.hit("log:mock-partage-mentionne", sid)
        if CI_RED_TXT.search(txt):
            T.hit("log:ci-rouge-mentionnee", sid)
        if re.search(r"non (lancé|mesuré|reproduit)|not run|skipped because|node_modules absent", txt, re.I):
            T.hit("log:verification-abandonnee", sid)


def fleet_state():
    """État git actuel : worktrees et branches accumulés (compteurs)."""
    out = {}
    for repo in glob.glob(f"{HOME}/projets/*/.git") + glob.glob(f"{HOME}/*/.git"):
        r = os.path.dirname(repo)
        if not os.path.isdir(repo):
            continue
        try:
            wt = subprocess.run(["git", "-C", r, "worktree", "list", "--porcelain"], capture_output=True, text=True, timeout=10).stdout
            br = subprocess.run(["git", "-C", r, "for-each-ref", "--format=%(refname:short)", "refs/heads"], capture_output=True, text=True, timeout=10).stdout.split()
            merged = subprocess.run(["git", "-C", r, "branch", "--merged", "origin/main", "--format=%(refname:short)"], capture_output=True, text=True, timeout=10).stdout.split()
        except Exception:
            continue
        n_wt = wt.count("worktree ")
        if n_wt > 1 or len(br) > 5:
            out[os.path.basename(r)] = dict(worktrees=n_wt, branches=len(br), merged_into_main=len(merged),
                                             prunable=wt.count("prunable"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--filter", default="")
    ap.add_argument("--json")
    a = ap.parse_args()
    T = Tally()
    cl = glob.glob(f"{HOME}/.claude/projects/**/*.jsonl", recursive=True)
    cx = glob.glob(f"{HOME}/.codex/sessions/**/*.jsonl", recursive=True)
    for s in list(claude_sessions(cl)) + list(codex_sessions(cx)):
        if a.filter in s["project"]:
            analyse(s, T)
    if not a.filter:
        queue_logs(T)
    rows = sorted(((k, T.n[k], len(T.sess[k]), T.cost_s[k], T.calls[k]) for k in T.n if not k.startswith("_")),
                  key=lambda r: (-r[2], -r[3]))
    print(f"# {len(T.sess['_sessions'])} sessions (claude {len(T.sess['_src:claude'])}, codex {len(T.sess['_src:codex'])},"
          f" dont Alcove {len(T.sess['_alcove'])}), {T.n['_calls']} appels d'outils, {len(T.sess['_logs'])} logs agent-queue")
    print(f"{'motif':48} {'occ.':>6} {'sess.':>6} {'coût min':>9} {'appels':>7}")
    for k, n, s, c, ca in rows:
        print(f"{k[:48]:48} {n:6} {s:6} {c/60:9.1f} {ca:7}")
    fs = fleet_state()
    print("\n## état git actuel (worktrees / branches locales / fusionnées dans origin/main)")
    for r, v in sorted(fs.items(), key=lambda kv: -kv[1]["worktrees"]):
        print(f"{r[:40]:40} wt={v['worktrees']:3} branches={v['branches']:4} fusionnées={v['merged_into_main']:4} prunable={v['prunable']}")
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(dict(rows=[dict(motif=k, occ=n, sessions=s, cost_s=c, calls=ca) for k, n, s, c, ca in rows],
                           sessions=len(T.sess["_sessions"]), calls=T.n["_calls"], fleet=fs), fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
