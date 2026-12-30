# Pad document

## Quoi existe
Document Markdown, wikilinks, sommaire, widgets (habitudes, flashcards,
Mermaid, maths, tableaux), blocs synchronisés, vérification datée,
highlights et boîte Surlignages, résumé cité vérifié mot pour mot,
historique façon git (diff, restore, auteur, raison), duplication,
export, LaTeX, canvas Excalidraw, terminal et base de données en pads.

## Comment l'utilisateur y arrive
Clic sur une carte, Cmd+N pour créer, menus du pad pour historique,
partage, vérification, résumé.

## Comment l'agent conduit
Créer par UI au moins une fois, semer le reste par API. Taper du Markdown,
vérifier le rendu, ouvrir l'historique après deux éditions, restaurer,
contrôler que le restore snapshot l'état courant. Viewer : aucune
affordance d'édition visible.

## Ce qui ment d'habitude
Rendu prouvé en fixture jsdom, cassé en vrai navigateur (widgets en
listes/citations, ancres de sommaire). Autosave qui écrase un contenu
relu en échec. XSS stocké via Markdown ou widget : tester un payload.
