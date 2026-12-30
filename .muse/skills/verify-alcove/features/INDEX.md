# Carte des fonctions Alcove — index et ordre de balayage

Ouvrir un seul fichier de zone pour le lot sous test. Pour une régression
complète, balayer dans cet ordre : du socle vers les surfaces, parce qu'un
socle cassé rend les captures suivantes mensongères.

1. [partage-droits](partage-droits.md) — qui voit quoi, étranger, viewer.
2. [dashboard-cartes](dashboard-cartes.md) — bibliothèque, cartes, bannières.
3. [pad-document](pad-document.md) — document, widgets, historique.
4. [kanban-gantt](kanban-gantt.md) — tableaux, relations, planning.
5. [graphe](graphe.md) — wikilinks, thèmes, concepts.
6. [recherche-cmdk](recherche-cmdk.md) — Cmd+K, réponses sourcées, exact.
7. [capture-inbox](capture-inbox.md) — capture mobile, inbox, sources suivies.
8. [templates-blocs](templates-blocs.md) — variables, blocs dynamiques.
9. [imports](imports.md) — DOCX/PDF/Confluence, Recall, bookmarks.
10. [revision-fsrs](revision-fsrs.md) — file, quiz, examen oral, Listen.
11. [agents-mcp-api](agents-mcp-api.md) — MCP scopé, API v1, approbations.
12. [reglages-i18n](reglages-i18n.md) — réglages, langues, thèmes.
13. [mobile](mobile.md) — 390/360, tactile, PWA, share target.

Règle de maintenance : une PR qui change une surface met à jour son fichier
de zone dans la même PR. Une carte périmée est pire que pas de carte.
