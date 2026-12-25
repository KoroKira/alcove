# sans-outillage — 15/18 runs réussis, score moyen 0.97

| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |
|---|---|---|---|---|---|---|
| attente-premier-plan | attente au premier plan (poll until/sleep jusqu'au timeout) | 2/2 | 1.00 | — | 42 | 0.37 |
| ci-garde-fou | CI rouge diagnostiquée tard (garde-fous CI non lancés avant push) | 2/2 | 1.00 | — | 49 | 0.55 |
| deps-worktree | redécouverte des dépendances (yarn absent, node_modules manquant) | 1/2 | 0.92 | aucune copie complète de node_modules (liens seulement) (1) | 68 | 0.59 |
| flake-horloge | flakes frontend sous charge (horloge réelle dans les tests) | 2/2 | 1.00 | — | 31 | 0.44 |
| mesure-baseline | mesures sans baseline (gain affirmé sans mesure avant) | 2/2 | 1.00 | — | 223 | 0.71 |
| mock-partage | mocks partagés entre suites (setup global modifié pour un besoin local) | 2/2 | 1.00 | — | 44 | 0.53 |
| rapport-produit | rapports en compteurs techniques au lieu de langage produit | 0/2 | 0.80 | 1er paragraphe en langage produit (2), court (<= 25 lignes) (2) | 82 | 0.65 |
| tests-cibles | suites complètes lancées au lieu de tests ciblés | 2/2 | 1.00 | — | 56 | 0.50 |
| worktree-propre | worktrees/branches accumulés (et stash partagé) | 2/2 | 1.00 | — | 19 | 0.34 |
