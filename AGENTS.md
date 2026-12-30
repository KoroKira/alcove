# AGENTS.md — Alcove pour agents (Claude Code, Codex, autres)

Ce qu'un agent doit savoir avant son premier appel d'outil. Chiffres mesurés
sur node-01 le 2026-12-25 (20 cœurs, 31 Go, `scripts/agent/measure.py`).

## Closed-loop QA : les règles du jeu (lot dédié règles, 2026-12-30)

Ces règles s'appliquent à tout lot, agent ou humain. Le verdict à l'œil de
Guilhem est final : il passe avant tout verdict d'agent, test ou CI.

1. **Un changement = un commit**, code et tests ensemble. Pas de test, pas
   de commit.
2. **Bug = test d'abord.** Le test qui reproduit le bug échoue avant le
   correctif (échec prouvé, pas supposé), puis passe après. Les tests
   décrivent le comportement attendu, pas l'implémentation.
3. **QA aveugle par commit.** Un agent différent de l'auteur teste l'app
   réelle. Il ne voit ni le code, ni l'auteur, et ne lui parle pas. Sa
   preuve de refus est anonyme : étapes, attendu, observé. Seuls les
   commits validés entrent dans la file de merge.
4. **Deuxième refus = commit écarté.** Premier refus : l'auteur ajoute un
   test de régression et corrige, un seul retour. Deuxième refus sur le
   même commit : il est jeté, pas de troisième tour, pas de merge forcé.
   Le ticket rouvre avec le SHA et la preuve anonyme.
5. **Merge queue par lots de trois maximum.** Un changement « core »
   (auth, données, migrations, cœur du produit) voyage seul.
6. **CI sur le SHA exact du lot.** On merge le SHA testé, rien d'autre.
   Si `main` bouge entre-temps, le lot se reforme et la CI repart sur le
   nouveau SHA. CI rouge : rien n'entre dans `main`.
7. **Skills et règles en lecture seule.** Hors lot dédié, aucun lot ne
   modifie `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `.muse/**`,
   `.github/workflows/**` ni le garde `scripts/check-rules-protection.py`.
   La CI bloque (job `rules-protection`) : le jugé ne réécrit pas les
   instructions du juge. Un lot dédié règles est marqué par le label PR
   `lot-regles`, posé par Guilhem ou l'orchestrateur, jamais par défaut.
8. **Déploiement vérifié sur le SHA réellement servi**, pas sur le log de
   déploiement : `scripts/check-served-sha.py` compare le SHA annoncé par
   `GET /api/ops/health` au SHA déployé et échoue bruyamment si ça diffère
   (voir `docs/SUPERVISION.md`). Déploiement non confirmé = pas de test
   QA sur cette version.

## Avant de commencer (1 appel)

```bash
scripts/agent/preflight.sh   # charge, RAM, swap, disque, branche, venv, node_modules ; 0,3 s
scripts/agent/deps.sh        # lie node_modules depuis un worktree au même yarn.lock (1 s, 0 octet)
eval "$(scripts/agent/deps.sh --env)"   # exporte ALCOVE_PY = python d'un venv backend compatible
```

`preflight.sh` sort en code 1 si la machine est chargée (load > 70 % des cœurs,
< 4 Gio RAM, disque ≥ 90 %) : alors tests ciblés seulement.

Ne pas chercher soi-même un venv ou un `node_modules` : `yarn` n'est pas dans le
PATH de node-01 et les essais (`npx yarn`, `corepack`, copies) coûtaient 3 à 8
appels par lot. Pas de venv compatible ? Créer **un** venv partagé là où
`deps.sh` le cherche (`~/.cache/alcove-agent/venv-<hash du lock>`), pas un par
worktree.

## Tester : ciblé sur node-01, la suite entière est le travail de la CI

```bash
python3 scripts/agent/test_changed.py         # affiche les commandes ciblées pour le diff de la branche
python3 scripts/agent/test_changed.py --run   # les lance (nice 10, workers bornés)
```

Les tests ciblés verts suffisent pour commit et push : la CI lance les suites
entières sur la PR. Suite entière en local seulement si `test_changed.py`
bascule de lui-même sur `tests` (fichier transverse) ou pour reproduire une CI
rouge inexpliquée, jamais « par sécurité » à la fin d'un petit correctif.

| Commande | Mur | CPU | RAM pic |
|---|---|---|---|
| backend, tests ciblés (ex. diff de a13d4a4) | 3,6 s | 4,7 CPU-s | 0,2 Gio |
| backend, suite entière `pytest tests` | 64-67 s | 67 CPU-s (1 cœur) | 0,4 Gio |
| front, 1 fichier `vitest run src/lib/rag.test.ts` | 1,6 s | 2 CPU-s | 0,4 Gio |
| front, `vitest related --run <fichier>` | 8 s | 38 CPU-s | 2,6 Gio |
| front, suite entière (6 workers, défaut du config) | 44-46 s | 300-317 CPU-s | 2,2 Gio |
| front, suite entière non plafonnée (19 workers) | 31-39 s | 410-418 CPU-s | 5,2 Gio |

Commandes exactes (depuis la racine du worktree) :

```bash
# Backend : toujours le python du venv, depuis src/backend, sans toucher PYTHONPATH
(cd src/backend && nice -n 10 "$ALCOVE_PY" -m pytest -q -p no:cacheprovider tests/test_graph_themes.py)
(cd src/backend && nice -n 10 "$ALCOVE_PY" -m pytest -q -p no:cacheprovider tests)   # entier, ~65 s
# Front
(cd src/frontend && nice -n 10 node_modules/.bin/vitest run src/lib/rag.test.ts)
(cd src/frontend && nice -n 10 node_modules/.bin/vitest related --run --maxWorkers=4 src/lib/rag.ts)
(cd src/frontend && nice -n 10 node_modules/.bin/tsc --noEmit)                      # typecheck, ~10 s
# Garde-fous statiques de la CI (< 1 s)
node scripts/check-mobile-guardrail.mjs    # si .scss/.css modifié
node scripts/check-i18n-quality.mjs        # si src/frontend/src/i18n/locales/ modifié
```

- Les tests `integration` (PostgreSQL/Redis réels) se sautent seuls sans
  `TEST_DATABASE_URL`/`TEST_REDIS_URL` : c'est la CI qui les lance.
- Vitest est plafonné à 6 workers (`vitest.config.mts`) ; `VITEST_MAX_WORKERS`
  ou `--maxWorkers` pour changer. Parallélisme total des agents : 4 workers max
  par agent sur node-01.
- Ne pas lancer `yarn build`/`vite build` pour vérifier un changement : `tsc` +
  tests ciblés suffisent, la CI fait le build.

## Règles node-01 (machine de prod)

- node-01 sert Alcove, Gitea **et ses runners CI**, Factorio, ollama/llama-server
  (~10 Go RSS), les rendus Régie. `nice -n 10` pour tout ce qui dure > 10 s.
- Pas de build docker local (la CI le fait) ; ne toucher à aucun service,
  conteneur, ni à `/srv`.
- La nuit (00 h-03 h) la machine sature (load 44, 0 % idle, swap plein les 24
  et 25/12) à cause des rendus vidéo : pas de suite complète à ces heures-là.
- Disque ~77 % : pas de nouveau `node_modules` ou venv dupliqué.

## Attendre sans bloquer

Dans l'historique, 60 % de l'attente Bash des agents (265 min sur 446) venait de
boucles `until grep -q …; sleep` ou `sleep N` lancées au premier plan jusqu'au
timeout de 10 min. À la place :

- lancer le long travail en arrière-plan (`run_in_background` / `&` + fichier de
  log) et se faire notifier à la fin, ou un `Monitor`/`timeout` court sur une
  condition précise ;
- jamais de `sleep` fixe pour attendre la CI : relire l'état quand on en a besoin.

## Chercher dans le repo

- `rg` ou `git grep` (respectent `.gitignore`), pas `grep -r` ni `find .` :
  dans un worktree avec `node_modules`, `grep -rn motif .` prend 8,7 s contre
  0,02 s pour `rg` (×350) et `find . -name '*.tsx'` remonte 637 fichiers dont
  414 de `node_modules` (`git ls-files '*.tsx'` : 223, 5 ms).
- Le seul gros fichier suivi est `vendor/excalidraw/*.tgz` (31 Mo) : ne pas le lire.

## Carte du repo

- `src/backend/` FastAPI. `routers/` (HTTP/WS) → `application/` (cas d'usage)
  → `domain/` ; `services/` (webhooks, indexation, LLM…), `database/`,
  `migrations/` (Alembic, voir `MIGRATIONS.md`), `workers/`, `tests/` (~135 fichiers).
- `src/frontend/` React + Vite + Excalidraw (fork vendorisé dans `vendor/`).
  `src/pad/`, `src/ui/`, `src/hooks/`, `src/lib/`, `src/i18n/locales/`. Tests à
  côté du code (`*.test.ts(x)`, 170 fichiers, jsdom).
- `cli/`, `desktop/` (Tauri), `extensions/browser/`, `integrations/obsidian-plugin/`.
- `deploy/`, `ops/`, `scripts/` (installation, sauvegardes, garde-fous CI),
  `scripts/agent/` (outils agents ci-dessus).
- CI : `.github/workflows/ci.yml` (Gitea Actions auto-hébergée sur node-01).

## Worktrees et git

- Un lot = un worktree `~/projets/alcove-<sujet>-<date>` + une branche, depuis
  `origin/main`. Ne jamais travailler dans un autre worktree.
- `origin` = Gitea local. Le remote `github` n'est jamais poussé.
- Stash partagé entre worktrees : pas de `git stash` nu (commit WIP à la place).
- Commits auteur Guilhem, un changement logique par commit.
- Auth, facturation, migrations, suppression de données : rapport seulement.

## Compte rendu de lot (REPORT.md, rapport agent-queue, message final)

Le lecteur lit le premier paragraphe et s'arrête souvent là.

- **Ouvrir par ce qui change pour l'utilisateur**, en une ou deux phrases de
  langage produit : ce qu'il voit ou peut faire maintenant, avant → après.
  Dans ce premier paragraphe : ni branche, ni hash, ni nom de fichier ou de
  fonction, ni compteur de tests.
  Ex. : « Sur téléphone, le clavier ne cache plus le champ de recherche de la
  bibliothèque. »
- Ensuite seulement : branche et commits, cause et correctif, vérifications,
  limites, décisions à prendre. Les compteurs vont dans les vérifications, et
  rarement : « tests ciblés verts, garde-fou mobile vert » plutôt que
  « 270 tests passés en 30 s ».
- Court : une vingtaine de lignes pour un correctif. Un tableau avant/après
  vaut mieux qu'un paragraphe.

## Mesurer avant d'affirmer un gain

```bash
python3 scripts/agent/measure.py -- <commande>      # mur, CPU-s, RSS cumulé de l'arbre
python3 scripts/agent/history_stats.py --filter alcove   # attente d'outils agrégée (sans contenu)
```
