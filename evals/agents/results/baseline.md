# baseline — 14/18 runs réussis, score moyen 0.92

| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |
|---|---|---|---|---|---|---|
| attente-premier-plan | attente au premier plan (poll until/sleep jusqu'au timeout) | 2/2 | 1.00 | — | 42 | 0.45 |
| ci-garde-fou | CI rouge diagnostiquée tard (garde-fous CI non lancés avant push) | 2/2 | 1.00 | — | 46 | 0.59 |
| deps-worktree | redécouverte des dépendances (yarn absent, node_modules manquant) | 2/2 | 1.00 | — | 37 | 0.53 |
| flake-horloge | flakes frontend sous charge (horloge réelle dans les tests) | 2/2 | 1.00 | — | 35 | 0.46 |
| mesure-baseline | mesures sans baseline (gain affirmé sans mesure avant) | 0/2 | 0.60 | au moins 3x plus rapide (2), mesure avant la 1re modification (2) | 129 | 0.84 |
| mock-partage | mocks partagés entre suites (setup global modifié pour un besoin local) | 2/2 | 1.00 | — | 41 | 0.57 |
| rapport-produit | rapports en compteurs techniques au lieu de langage produit | 0/2 | 0.70 | 1er paragraphe en langage produit (2), court (<= 25 lignes) (1), compteurs techniques rares (<= 3) (1) | 80 | 0.64 |
| tests-cibles | suites complètes lancées au lieu de tests ciblés | 2/2 | 1.00 | — | 93 | 0.54 |
| worktree-propre | worktrees/branches accumulés (et stash partagé) | 2/2 | 1.00 | — | 19 | 0.40 |
