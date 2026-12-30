# Agents, MCP et API

## Quoi existe
MCP scopé en écriture gouvernée : propositions validées, budgets par
clé, journal chaîné, révocation totale, batch 100, recherche exacte,
historique et archive par MCP. API v1 Bearer scopée pads:read/write/share.
Approbations d'agents, délégation expirante, inbox triée, consolidation
révisable en diff validé.

## Comment l'utilisateur y arrive
Réglages clés MCP/API, file d'approbations, journal des agents.

## Comment l'agent conduit
Créer un token dummy scopé minimal, écrire un pad par API, vérifier
historique auteur/raison, tenter une écriture hors scope : refus.
Proposition agent : visible en approbation, rien appliqué avant geste.
Révoquer la clé : accès coupé immédiatement. Supprimer le token en purge.

## Ce qui ment d'habitude
Scope prouvé en lecture, écriture qui passe par un autre chemin.
Journal qui ne dit pas qui a fait quoi. Contenu partagé traité comme
instruction par un agent invité : tester l'injection.
