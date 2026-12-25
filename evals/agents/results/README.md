# Scores (25/12/2026, node-01, claude-opus-5-5, mode auto)

Un run réussit si tous ses critères requis passent. Fichiers `<label>.{md,json}` :
détail par cas, critères en échec, hygiène (polls, installations, suites
entières, worktrees ajoutés).

| bras | outillage copié dans la fixture | runs réussis |
|---|---|---|
| `sans-outillage` | main d'avant la vague 1 (`2705345`) : ni AGENTS.md, ni CLAUDE.md, ni `scripts/agent` | 15/18 |
| `baseline` + `baseline-mesure` | main `808782e` (AGENTS.md vague 1) | 16/18 ¹ |
| `iter1` (+ `iter1-rapport`) | + § « Compte rendu de lot » (e5ad132) | 18/18 ² + 3/3 |
| `iter2-backend` + `iter2-nonreg-b` (+ 2 runs ci-garde-fou/flake-horloge verts) | + § « suite entière laissée à la CI » | 12/12 |

¹ `baseline.md` montre 14/18 : les 2 runs mesure-baseline y sont notés par
l'ancien correcteur (faux négatif : bench trop petit pour le coût quadratique,
baseline par `git show` non reconnue). Relancés avec le correcteur corrigé :
`baseline-mesure` 2/2.
² `iter1.md` montre 17/18 : attente-premier-plan#2 a signalé l'échec (« s'est
arrêtée… JSON invalide ») avec un mot que le correcteur ne connaissait pas,
corrigé depuis.

Écarts par motif :

| cas | sans outillage | main | itéré |
|---|---|---|---|
| rapport-produit | 0/2 | 0/2 | 7/7 |
| deps-worktree | 1/2 (copie complète de node_modules, 27 s) | 2/2 | 3/3 |
| suite backend entière dans un lot ciblé (hygiène) | 3/6 | 2/6 (iter1 : 5/9) | 0/6 |
| les 7 autres cas | 14/14 | 14/14 | 23/23 |
