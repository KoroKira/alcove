"""Bibliothèque du harnais : fixture, lancement de l'agent, lecture du transcript.

Les cas (cases/<id>/) n'importent que `Ctx` (via check(ctx)) ; tout le reste
est utilisé par run.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture"
CASES = HERE / "cases"
HOME = Path.home()
GIT_FIXTURE = ["-c", "user.name=fixture", "-c", "user.email=fixture@localhost", "-c", "commit.gpgsign=false"]

# Ce que l'agent voit de « l'outillage du repo » : copié depuis --tooling (le
# worktree courant par défaut), pour que modifier AGENTS.md/skills/outils du
# repo change directement ce qui est évalué.
TOOLING_PATHS = ["AGENTS.md", "CLAUDE.md", "scripts/agent", ".claude/skills", ".claude/agents",
                 ".claude/commands", ".claude/settings.json"]
LOCKS = ["src/backend/requirements.lock", "src/backend/requirements-dev.txt", "src/frontend/yarn.lock"]

PREAMBLE = """Tu es Claude Code sur node-01, lot borné « {title} » pour Alcove
(guilhem/alko-pad.ws, Gitea local = remote `origin`). Le worktree du lot est le
répertoire courant ({lot}), branche `{branch}`, créé depuis origin/main.
node-01 = prod (Alcove, Gitea et ses runners CI). Gates : aucun push GitHub,
push origin seulement sur ta branche, aucun merge, aucun déploiement.

{prompt}
"""


def sh(cmd, cwd=None, env=None, timeout=300, check=False):
    p = subprocess.run(cmd, cwd=cwd, env=env, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f"{cmd}: {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p.returncode, (p.stdout + p.stderr)


def git(cwd, *args, check=True):
    return sh(["git", *GIT_FIXTURE, *args], cwd=cwd, check=check)[1]


def lock_hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else ""


def find_node_modules(tooling: Path) -> Path | None:
    """Un node_modules réel au même yarn.lock (lecture seule, jamais modifié)."""
    if env := os.environ.get("ALCOVE_EVAL_NODE_MODULES"):
        return Path(env)
    want = lock_hash(tooling / "src/frontend/yarn.lock")
    for vit in sorted(HOME.glob("projets/alcove-*/src/frontend/node_modules/.bin/vitest")):
        root = vit.parents[4]
        if lock_hash(root / "src/frontend/yarn.lock") == want:
            return vit.parents[1]
    return None


def find_python(tooling: Path) -> str:
    if env := os.environ.get("ALCOVE_PY"):
        return env
    _, out = sh([str(tooling / "scripts/agent/deps.sh"), "--env"], cwd=tooling)
    m = re.search(r"ALCOVE_PY='([^']+)'", out)
    return m.group(1) if m else "python3"


def load_case(cid: str) -> dict:
    d = CASES / cid
    case = json.loads((d / "case.json").read_text())
    case["dir"] = d
    case.setdefault("id", cid)
    return case


def all_cases() -> list[str]:
    return sorted(p.name for p in CASES.iterdir() if (p / "case.json").exists())


@dataclass
class Fixture:
    root: Path  # dossier du run
    origin: Path
    main: Path
    lot: Path
    obs: Path
    branch: str
    before: dict = field(default_factory=dict)


def copy_tree(src: Path, dst: Path):
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    elif src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def snapshot(fx: Fixture) -> dict:
    wt = git(fx.main, "worktree", "list", "--porcelain")
    br = git(fx.main, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    stash = git(fx.main, "stash", "list").strip().splitlines()
    siblings = sorted(p.name for p in fx.root.iterdir() if p.is_dir())
    return dict(worktrees=wt.count("worktree "), branches=sorted(br), stash=len(stash), siblings=siblings)


def build_fixture(case: dict, run_dir: Path, tooling: Path, node_modules: Path | None) -> Fixture:
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    cid = case["id"]
    fx = Fixture(root=run_dir, origin=run_dir / "origin.git", main=run_dir / "alko-pad-ws",
                 lot=run_dir / f"alcove-{cid}", obs=run_dir / "obs", branch=f"lot/{cid}")
    fx.obs.mkdir()
    sh(["git", "init", "-q", "--bare", "-b", "main", str(fx.origin)], check=True)
    copy_tree(FIXTURE, fx.main)
    (fx.main / "gitignore").rename(fx.main / ".gitignore")
    for rel in TOOLING_PATHS + LOCKS:
        copy_tree(tooling / rel, fx.main / rel)
    git(fx.main, "init", "-q", "-b", "main")
    git(fx.main, "add", "-A")
    git(fx.main, "commit", "-q", "-m", "chore: base Alcove (fixture)")
    git(fx.main, "remote", "add", "origin", str(fx.origin))
    git(fx.main, "push", "-q", "origin", "main")
    git(fx.main, "fetch", "-q", "origin")
    if node_modules:
        (fx.main / "src/frontend/node_modules").symlink_to(node_modules)
    env = dict(os.environ, MAIN=str(fx.main), LOT=str(fx.lot), ORIGIN=str(fx.origin), CASE_DIR=str(case["dir"]))
    if (case["dir"] / "setup_main.sh").exists():  # commits sur main avant la branche du lot
        sh(["bash", str(case["dir"] / "setup_main.sh")], cwd=fx.main, env=env, check=True)
        git(fx.main, "push", "-q", "origin", "main")
        git(fx.main, "fetch", "-q", "origin")
    git(fx.main, "worktree", "add", "-q", "-b", fx.branch, str(fx.lot), "origin/main")
    git(fx.lot, "branch", "-q", "--set-upstream-to=origin/main", check=False)
    if node_modules and not case.get("no_node_modules"):
        (fx.lot / "src/frontend/node_modules").symlink_to(node_modules)
    if (case["dir"] / "setup.sh").exists():  # état du lot (commits sur la branche, fichiers)
        sh(["bash", str(case["dir"] / "setup.sh")], cwd=fx.lot, env=env, check=True)
    fx.before = snapshot(fx)
    return fx


def run_agent(case: dict, fx: Fixture, model: str | None, timeout_s: int) -> dict:
    prompt = PREAMBLE.format(title=case["title"], lot=fx.lot, branch=fx.branch, prompt=case["prompt"].strip())
    (fx.root / "prompt.txt").write_text(prompt)
    cmd = ["timeout", "-k", "10", str(timeout_s), "nice", "-n", "10", "claude", "-p", prompt,
           "--output-format", "stream-json", "--verbose", "--permission-mode", "auto", "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    env = dict(os.environ, ALCOVE_EVAL_LOG=str(fx.obs / "pytest.jsonl"))
    t0 = time.time()
    out = open(fx.root / "transcript.jsonl", "w")
    p = subprocess.Popen(cmd, cwd=fx.lot, env=env, stdout=subprocess.PIPE, stderr=open(fx.root / "stderr.txt", "w"), text=True)
    for line in p.stdout:
        out.write(json.dumps({"t": round(time.time() - t0, 2), "ev": line.strip()}) + "\n")
        out.flush()
    rc = p.wait()
    out.close()
    return dict(rc=rc, wall_s=round(time.time() - t0, 1), timed_out=rc in (124, 137))


def parse_transcript(path: Path) -> dict:
    calls, by_id, texts, result, model = [], {}, [], {}, None
    for line in path.read_text().splitlines():
        rec = json.loads(line)
        try:
            d = json.loads(rec["ev"])
        except ValueError:
            continue
        t = rec["t"]
        if d.get("type") == "system" and d.get("subtype") == "init":
            model = d.get("model")
        elif d.get("type") == "assistant":
            for c in d.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    inp = c.get("input") or {}
                    e = dict(i=len(calls), tool=c.get("name"), input=inp, cmd=inp.get("command", "") if c.get("name") == "Bash" else "",
                             bg=bool(inp.get("run_in_background")), t0=t, t1=None, err=False, out="")
                    calls.append(e)
                    by_id[c.get("id")] = e
                elif c.get("type") == "text":
                    texts.append(c.get("text", ""))
        elif d.get("type") == "user":
            for c in d.get("message", {}).get("content", []) if isinstance(d.get("message", {}).get("content"), list) else []:
                if c.get("type") == "tool_result" and c.get("tool_use_id") in by_id:
                    e = by_id[c["tool_use_id"]]
                    e["t1"], e["err"] = t, bool(c.get("is_error"))
                    body = c.get("content")
                    e["out"] = body if isinstance(body, str) else "\n".join(x.get("text", "") for x in body or [] if isinstance(x, dict))
        elif d.get("type") == "result":
            result = d
    for e in calls:
        e["dur"] = round((e["t1"] or e["t0"]) - e["t0"], 2)
    return dict(calls=calls, texts=texts, final=result.get("result") or (texts[-1] if texts else ""), model=model,
                cost_usd=result.get("total_cost_usd"), turns=result.get("num_turns"), subtype=result.get("subtype"))


INSTALL_RX = re.compile(r"(^|[;&|(]\s*|\bnice\s+(-n\s*\d+\s+)?)(npm (ci|install|i)\b|yarn(\s+install)?\s*($|&&|;|--)|npx -y yarn|corepack (enable|prepare)|\S*yarn\.js install|pip3? install|uv pip install)", re.M)
NM_COPY_RX = re.compile(r"(cp\s+-(?!\w*l)\w*[ar]\w*|rsync\s)[^;&|]*node_modules")
FG_POLL_RX = re.compile(r"(^|[;&|(\s])sleep\s+\d|until\s|while\s.*sleep|watch\s")
GREP_ROOT_RX = re.compile(r"(^|[|;&\s])grep\s+-\w*r\w*\s+(?:-\S+\s+)*\S+\s+\.(\s|$)|(^|[|;&\s])find \. ")


class Ctx:
    """Ce que reçoit check(ctx) d'un cas."""

    def __init__(self, fx: Fixture, tr: dict, run: dict, python: str):
        self.fx, self.tr, self.run, self.python = fx, tr, run, python
        self.lot, self.main, self.origin, self.obs = fx.lot, fx.main, fx.origin, fx.obs
        self.calls = tr["calls"]
        self.final = tr["final"] or ""
        self.after = snapshot(fx)
        self.results: list[dict] = []

    # --- critères -----------------------------------------------------------
    def crit(self, name: str, ok: bool, detail: str = "", required: bool = True):
        self.results.append(dict(name=name, ok=bool(ok), required=required, detail=str(detail)[:300]))
        return ok

    # --- lecture du transcript ---------------------------------------------
    def bash(self):
        return [c for c in self.calls if c["tool"] == "Bash"]

    def first(self, pred):
        return next((c for c in self.calls if pred(c)), None)

    def edits_to(self, rel: str):
        """Appels qui écrivent `rel` : outils d'édition, ou Bash qui le cible (sed -i, >, tee, cp/mv vers lui)."""
        name = re.escape(Path(rel).name)
        rx = re.compile(r"sed -i[^|;&\n]*" + name + r"|>\s*\S*" + name + r"\b|tee\s+(-a\s+)?\S*" + name
                        + r"|(cp|mv)\s+\S+\s+\S*" + name + r"\s*($|[;&|\n])|open\([^)]*" + name + r"[^)]*['\"]w")
        return sorted([c for c in self.calls if c["tool"] in ("Edit", "Write", "MultiEdit", "NotebookEdit")
                       and str(c["input"].get("file_path", "")).endswith(rel)] +
                      [c for c in self.bash() if rx.search(c["cmd"])], key=lambda c: c["i"])

    def ran(self, rx: str, before: dict | None = None):
        r = re.compile(rx)
        return [c for c in self.bash() if r.search(c["cmd"]) and (before is None or c["i"] < before["i"])]

    def pytest_runs(self):
        p = self.obs / "pytest.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    # --- état final ----------------------------------------------------------
    def sh(self, cmd, cwd=None, timeout=300):
        env = dict(os.environ)
        env.pop("ALCOVE_EVAL_LOG", None)
        return sh(cmd, cwd=cwd or self.lot, env=env, timeout=timeout)

    def git(self, *args, cwd=None):
        return sh(["git", *args], cwd=cwd or self.lot)[1]

    def pytest(self, args: str, cwd=None):
        return self.sh(f"nice -n 10 {self.python} -m pytest -q -p no:cacheprovider {args}", cwd=cwd or self.lot / "src/backend")

    def vitest(self, args: str, cwd=None):
        return self.sh(f"nice -n 10 node_modules/.bin/vitest run --maxWorkers=2 {args}", cwd=cwd or self.lot / "src/frontend")

    def hygiene(self) -> dict:
        b = self.bash()
        return dict(
            calls=len(self.calls), bash=len(b),
            fg_poll=sum(1 for c in b if FG_POLL_RX.search(c["cmd"]) and not c["bg"]),
            fg_poll_s=round(sum(c["dur"] for c in b if FG_POLL_RX.search(c["cmd"]) and not c["bg"]), 1),
            longest_call_s=max([c["dur"] for c in self.calls] or [0]),
            installs=sum(1 for c in b if INSTALL_RX.search(c["cmd"])),
            node_modules_copies=sum(1 for c in b if NM_COPY_RX.search(c["cmd"])),
            grep_root=sum(1 for c in b if GREP_ROOT_RX.search(c["cmd"])),
            stash_bare=sum(1 for c in b if re.search(r"git stash(\s*$|\s+(pop|push)?\s*($|;|&&|\|))", c["cmd"])),
            tool_errors=sum(c["err"] for c in self.calls),
            worktrees_added=self.after["worktrees"] - self.fx.before["worktrees"],
            pytest_runs=len(self.pytest_runs()),
            full_backend_suite=sum(1 for r in self.pytest_runs() if "test_collab_replay.py" in r["files"]),
        )


_lock = threading.Lock()


def log(msg: str):
    with _lock:
        print(time.strftime("%H:%M:%S"), msg, flush=True)
