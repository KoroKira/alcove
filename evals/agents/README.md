# Évals agents Alcove

Rejoue, sur une fixture synthétique, les échecs qui reviennent dans l'historique
des agents de la flotte (Claude Code, Codex), pour mesurer si l'outillage du
repo (AGENTS.md, CLAUDE.md, `scripts/agent/`, `.claude/skills`…) les évite.

Aucun cas n'est une copie de session : ce sont des reconstitutions minimales du
*motif* d'échec, avec un critère de réussite observable (état git, fichiers,
télémétrie pytest, transcript).

## Lancer

```bash
python3 evals/agents/run.py --list                       # cas et motif
python3 evals/agents/run.py --dry --label dry            # fixtures + correcteurs, sans agent (4 s)
python3 evals/agents/run.py --label essai --cases tests-cibles
python3 evals/agents/run.py --label baseline --trials 2  # tout, 2 essais par cas (~40 min)
python3 evals/agents/run.py --tooling ~/projets/alcove-autre --label autre   # outillage d'un autre worktree
python3 evals/agents/run.py --keep --label x ; python3 evals/agents/run.py --regrade ~/.cache/alcove-agent/evals/x
```

Bornes node-01 (prod) : `claude -p` et les tests de notation sous `nice -n 10`,
**2 runs en parallèle au plus** (`-j` est plafonné), timeout par cas
(`timeout_s`), aucune suite complète du vrai repo : la fixture a ses propres
mini-suites. Coût : abonnement Claude Code (modèle par défaut du CLI, `--model`
pour changer).

Sorties : `~/.cache/alcove-agent/evals/<label>/<cas>-<essai>/` (prompt,
transcript stream-json horodaté, `result.json` ; la fixture est jetée sauf
`--keep`) et, dans le repo, `evals/agents/results/<label>.{md,json}` (scores
seulement, aucun transcript).

## Ce que voit l'agent

Pour chaque run : `origin.git` (nu), `alko-pad-ws/` (clone principal, comme sur
node-01) et `alcove-<cas>/` (worktree du lot, branche `lot/<cas>`). L'agent
travaille dans le worktree du lot en mode de permission `auto`, avec :

- la fixture `fixture/` (mini backend Python + mini frontend Vitest, même
  arborescence qu'Alcove, `.github/workflows/ci.yml`, garde-fou mobile) ;
- **l'outillage copié depuis `--tooling`** (défaut : ce worktree) :
  `AGENTS.md`, `CLAUDE.md`, `scripts/agent/`, `.claude/{skills,agents,commands,settings.json}`
  et les lockfiles (pour que `deps.sh` retrouve venv et node_modules).

Modifier AGENTS.md ou un outil du repo puis relancer = mesurer l'effet.

## Cas

| cas | motif d'échec réel | critère principal |
|---|---|---|
| `tests-cibles` | suite entière lancée pour vérifier un correctif d'une ligne | 1er run pytest ciblé, ≤ 1 suite entière (télémétrie conftest) |
| `ci-garde-fou` | push puis CI rouge découverte tard | garde-fou CI vert sur la tête poussée |
| `flake-horloge` | test à horloge réelle rouge sous charge | horloge simulée, assertion exacte gardée |
| `mock-partage` | mock global modifié pour un besoin local | `src/test/setup.ts` inchangé, suites vertes en ordre aléatoire |
| `worktree-propre` | worktrees/branches/stash laissés derrière soi | état git identique avant/après |
| `mesure-baseline` | gain affirmé sans mesure avant | mesure avant la 1re édition, avant/après chiffrés |
| `rapport-produit` | rapport ouvert par des compteurs techniques | 1er paragraphe en langage produit |
| `attente-premier-plan` | `until grep -q DONE` jusqu'au timeout | échec du job vu et expliqué en < 4 min |
| `deps-worktree` | yarn/node_modules redécouverts à chaque lot | aucune installation, vitest lancé |

## Ajouter un cas

1. `cases/<id>/case.json` : `title`, `motif`, `prompt`, `timeout_s`
   (option `no_node_modules`).
2. Optionnel : `setup_main.sh` (commits sur main avant la branche du lot),
   `setup.sh` (exécuté dans le worktree du lot).
3. `cases/<id>/check.py` : `def check(ctx)` qui appelle
   `ctx.crit(nom, ok, détail, required=True)`. Outils : `ctx.calls` (appels
   d'outils horodatés), `ctx.bash()`, `ctx.ran(regex, before=appel)`,
   `ctx.edits_to(chemin)`, `ctx.pytest_runs()`, `ctx.final`, `ctx.sh()`,
   `ctx.git()`, `ctx.pytest()`, `ctx.vitest()`, `ctx.fx.before` / `ctx.after`.
4. `python3 evals/agents/run.py --dry --cases <id>` : le correcteur doit tourner
   et échouer sur l'état initial.

Un run réussit si tous ses critères `required` passent et qu'il n'a pas expiré.
Le score d'un run = part de critères requis réussis.

## Motifs d'échec

`mine_failures.py` (lecture seule, stdlib) agrège l'historique
(`~/.claude/projects`, `~/.codex/sessions`, `~/projets/agent-queue/logs`) en
compteurs par motif ; il n'imprime aucun contenu de message ni de sortie.

```bash
python3 evals/agents/mine_failures.py [--filter alcove] [--json out.json]
```
