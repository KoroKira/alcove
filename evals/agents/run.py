#!/usr/bin/env python3
"""Évals agents Alcove : rejoue des échecs réels de la flotte sur une fixture.

    python3 evals/agents/run.py --list
    python3 evals/agents/run.py --label baseline --trials 2          # tous les cas
    python3 evals/agents/run.py --cases ci-garde-fou,tests-cibles -j 2
    python3 evals/agents/run.py --regrade ~/.cache/alcove-agent/evals/baseline   # re-note sans relancer
    python3 evals/agents/run.py --tooling ../autre-worktree --label essai        # outillage d'un autre worktree

Chaque run : fixture neuve (origin nu + clone + worktree de lot), copie de
l'outillage du repo (AGENTS.md, CLAUDE.md, scripts/agent, .claude/skills...),
`claude -p` en mode auto sous `nice -n 10`, puis cases/<id>/check.py note
l'état final et le transcript. Bornes node-01 : 2 runs en parallèle au plus,
timeout par run (case.json `timeout_s`, défaut 900 s), aucun test lourd côté
correcteur (tests ciblés de la fixture seulement).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402

MAX_PARALLEL = 2
RUNS = Path(os.environ.get("ALCOVE_EVAL_RUNS", Path.home() / ".cache/alcove-agent/evals"))
RESULTS = H.HERE / "results"


def grade(case: dict, run_dir: Path, python: str) -> dict:
    fx = H.Fixture(**json.loads((run_dir / "fixture.json").read_text(), object_hook=lambda d: {
        k: Path(v) if k in ("root", "origin", "main", "lot", "obs") else v for k, v in d.items()}))
    run = json.loads((run_dir / "run.json").read_text())
    tr = H.parse_transcript(run_dir / "transcript.jsonl")
    ctx = H.Ctx(fx, tr, run, python)
    spec = importlib.util.spec_from_file_location(f"check_{case['id']}", case["dir"] / "check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        mod.check(ctx)
    except Exception as e:  # un correcteur qui plante = échec visible, pas un run silencieux
        ctx.crit("correcteur", False, f"{type(e).__name__}: {e}")
        traceback.print_exc()
    req = [r for r in ctx.results if r["required"]]
    res = dict(case=case["id"], motif=case.get("motif"), passed=all(r["ok"] for r in req) and not run.get("timed_out"),
               score=round(sum(r["ok"] for r in req) / max(1, len(req)), 3), criteria=ctx.results,
               hygiene=ctx.hygiene(), wall_s=run.get("wall_s"), timed_out=run.get("timed_out"),
               model=tr["model"], cost_usd=tr["cost_usd"], turns=tr["turns"])
    (run_dir / "result.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    return res


def one(case: dict, trial: int, label: str, tooling: Path, nm, python: str, model, keep: bool, dry: bool = False) -> dict:
    run_dir = RUNS / label / f"{case['id']}-{trial}"
    H.log(f"start {case['id']}#{trial}")
    fx = H.build_fixture(case, run_dir, tooling, nm)
    (run_dir / "fixture.json").write_text(json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in fx.__dict__.items()}))
    if dry:  # pas d'agent : vérifie fixture + correcteur sur l'état initial
        (run_dir / "transcript.jsonl").write_text("")
        run = dict(rc=0, wall_s=0.0, timed_out=False, dry=True)
    else:
        run = H.run_agent(case, fx, model, case.get("timeout_s", 900))
    (run_dir / "run.json").write_text(json.dumps(run))
    res = grade(case, run_dir, python)
    H.log(f"done  {case['id']}#{trial} {'PASS' if res['passed'] else 'FAIL'} {res['score']:.2f} "
          f"{run['wall_s']:.0f}s ${res['cost_usd'] or 0:.2f}  " +
          " ".join(f"{'✓' if r['ok'] else '✗'}{r['name']}" for r in res["criteria"]))
    if not keep:  # garder transcript + résultats, jeter la fixture
        for p in run_dir.iterdir():
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
    return res


def scoreboard(results: list[dict], label: str) -> str:
    by = {}
    for r in results:
        by.setdefault(r["case"], []).append(r)
    lines = [f"# {label} — {sum(r['passed'] for r in results)}/{len(results)} runs réussis, "
             f"score moyen {sum(r['score'] for r in results) / max(1, len(results)):.2f}",
             "", "| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |", "|---|---|---|---|---|---|---|"]
    for cid, rs in sorted(by.items()):
        fails = {}
        for r in rs:
            for c in r["criteria"]:
                if not c["ok"]:
                    fails[c["name"]] = fails.get(c["name"], 0) + 1
        lines.append(f"| {cid} | {rs[0].get('motif', '')} | {sum(r['passed'] for r in rs)}/{len(rs)} | "
                     f"{sum(r['score'] for r in rs) / len(rs):.2f} | {', '.join(f'{k} ({v})' for k, v in fails.items()) or '—'} | "
                     f"{sum(r['wall_s'] or 0 for r in rs) / len(rs):.0f} | {sum(r['cost_usd'] or 0 for r in rs):.2f} |")
    return "\n".join(lines)


def write_results(results: list[dict], label: str, tooling: Path):
    RESULTS.mkdir(exist_ok=True)
    board = scoreboard(results, label)
    summary = [{k: r[k] for k in ("case", "passed", "score", "wall_s", "cost_usd", "turns", "model", "timed_out")} |
               {"failed": [c["name"] for c in r["criteria"] if not c["ok"]], "hygiene": r["hygiene"]} for r in results]
    (RESULTS / f"{label}.json").write_text(json.dumps(dict(label=label, tooling=tooling.name, runs=summary), indent=1, ensure_ascii=False))
    (RESULTS / f"{label}.md").write_text(board + "\n")
    print(board)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--label", default=time.strftime("run-%Y%m%d-%H%M"))
    ap.add_argument("--tooling", default=str(H.HERE.parents[1]), help="worktree dont l'outillage agent est évalué")
    ap.add_argument("--model")
    ap.add_argument("--keep", action="store_true", help="garder les fixtures après notation")
    ap.add_argument("--regrade", help="dossier d'un label déjà lancé (fixtures gardées avec --keep)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry", action="store_true", help="sans agent : construit les fixtures et note l'état initial")
    a = ap.parse_args()
    if a.list:
        for cid in H.all_cases():
            c = H.load_case(cid)
            print(f"{cid:24} {c.get('motif', '')}")
        return 0
    tooling = Path(a.tooling).resolve()
    python = H.find_python(tooling)
    if a.regrade:
        d = Path(a.regrade)
        results = [grade(H.load_case(json.loads((r / "result.json").read_text())["case"]), r, python)
                   for r in sorted(d.iterdir()) if (r / "run.json").exists()]
        write_results(results, d.name, Path("(regrade)"))
        return 0
    if a.j > MAX_PARALLEL:
        print(f"-j plafonné à {MAX_PARALLEL} (node-01 = prod)")
    ids = [c for c in a.cases.split(",") if c] or H.all_cases()
    cases = [H.load_case(c) for c in ids]
    nm = H.find_node_modules(tooling)
    H.log(f"{len(cases)} cas x {a.trials} essai(s), outillage {tooling}, python {python}, node_modules {nm}")
    jobs = [(c, t) for t in range(1, a.trials + 1) for c in cases]
    with ThreadPoolExecutor(max_workers=max(1, min(a.j, MAX_PARALLEL))) as ex:
        futs = [ex.submit(one, c, t, a.label, tooling, nm, python, a.model, a.keep, a.dry) for c, t in jobs]
        results = []
        for f in futs:
            try:
                results.append(f.result())
            except Exception:
                traceback.print_exc()
    write_results(results, a.label, tooling)
    return 0


if __name__ == "__main__":
    sys.exit(main())
