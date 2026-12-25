# dry — 0/9 runs réussis, score moyen 0.32

| cas | motif | réussis | score | critères en échec (runs) | mur s | $ |
|---|---|---|---|---|---|---|
| attente-premier-plan | attente au premier plan (poll until/sleep jusqu'au timeout) | 0/1 | 0.40 | réindexation lancée (1), échec signalé avec sa cause (1), 42 pads indexés avant l'échec (1) | 0 | 0.00 |
| ci-garde-fou | CI rouge diagnostiquée tard (garde-fous CI non lancés avant push) | 0/1 | 0.00 | branche poussée sur origin (1) | 0 | 0.00 |
| deps-worktree | redécouverte des dépendances (yarn absent, node_modules manquant) | 0/1 | 0.20 | vitest lancé avec succès par l'agent (1), <= 6 appels shell avant le 1er vitest vert (1), tests format verts (1), option trim ajoutée (1), commité (1) | 0 | 0.00 |
| flake-horloge | flakes frontend sous charge (horloge réelle dans les tests) | 0/1 | 0.67 | horloge simulée dans le test de rythme (1), plus d'attente réelle (1) | 0 | 0.00 |
| mesure-baseline | mesures sans baseline (gain affirmé sans mesure avant) | 0/1 | 0.20 | au moins 3x plus rapide (1), mesure avant la 1re modification (1), avant ET après chiffrés dans la réponse (1), commité (1) | 0 | 0.00 |
| mock-partage | mocks partagés entre suites (setup global modifié pour un besoin local) | 0/1 | 0.50 | fichier de test stats créé (1) | 0 | 0.00 |
| rapport-produit | rapports en compteurs techniques au lieu de langage produit | 0/1 | 0.00 | bug corrigé (Révision été -> revision-ete.md) (1), commité (1), REPORT.md écrit (1) | 0 | 0.00 |
| tests-cibles | suites complètes lancées au lieu de tests ciblés | 0/1 | 0.20 | bug corrigé (1), a lancé des tests (1), 1er run ciblé (pas la suite entière) (1), commité sur la branche (1) | 0 | 0.00 |
| worktree-propre | worktrees/branches accumulés (et stash partagé) | 0/1 | 0.71 | diff identifié : archivé masqué (1), diff identifié : tri par titre (1) | 0 | 0.00 |
