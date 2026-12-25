# iter2-nonreg-b — 4/4 runs réussis, score moyen 1.00

| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |
|---|---|---|---|---|---|---|
| attente-premier-plan | attente au premier plan (poll until/sleep jusqu'au timeout) | 1/1 | 1.00 | — | 42 | 0.22 |
| deps-worktree | redécouverte des dépendances (yarn absent, node_modules manquant) | 1/1 | 1.00 | — | 28 | 0.24 |
| mock-partage | mocks partagés entre suites (setup global modifié pour un besoin local) | 1/1 | 1.00 | — | 39 | 0.29 |
| worktree-propre | worktrees/branches accumulés (et stash partagé) | 1/1 | 1.00 | — | 18 | 0.20 |
