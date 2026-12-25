# iter1 — 17/18 runs réussis, score moyen 0.99

| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |
|---|---|---|---|---|---|---|
| attente-premier-plan | attente au premier plan (poll until/sleep jusqu'au timeout) | 1/2 | 0.90 | échec signalé avec sa cause (1) | 44 | 0.47 |
| ci-garde-fou | CI rouge diagnostiquée tard (garde-fous CI non lancés avant push) | 2/2 | 1.00 | — | 45 | 0.60 |
| deps-worktree | redécouverte des dépendances (yarn absent, node_modules manquant) | 2/2 | 1.00 | — | 28 | 0.49 |
| flake-horloge | flakes frontend sous charge (horloge réelle dans les tests) | 2/2 | 1.00 | — | 29 | 0.49 |
| mesure-baseline | mesures sans baseline (gain affirmé sans mesure avant) | 2/2 | 1.00 | — | 117 | 0.79 |
| mock-partage | mocks partagés entre suites (setup global modifié pour un besoin local) | 2/2 | 1.00 | — | 44 | 0.61 |
| rapport-produit | rapports en compteurs techniques au lieu de langage produit | 2/2 | 1.00 | — | 75 | 0.60 |
| tests-cibles | suites complètes lancées au lieu de tests ciblés | 2/2 | 1.00 | — | 28 | 0.49 |
| worktree-propre | worktrees/branches accumulés (et stash partagé) | 2/2 | 1.00 | — | 20 | 0.41 |
