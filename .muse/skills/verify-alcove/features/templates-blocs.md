# Templates et blocs dynamiques

## Quoi existe
Templates à variables : automatiques date/heure locale/titre, variables
nommées requises ou avec défaut, formulaire avant création, erreur 422
avant tout pad créé, échappement XSS. Blocs dynamiques : listes de pages
privées paginées par label et récentes insérées dans un document,
galerie de templates clonable aussi via MCP scopé.

## Comment l'utilisateur y arrive
Création de pad depuis un template, galerie de templates, insertion de
bloc dynamique dans l'éditeur document.

## Comment l'agent conduit
Semer des pads dummy avec un label stampé, créer un pad depuis le
template par UI, remplir le formulaire, vérifier variables substituées
et bloc dynamique peuplé par les pads du label, pagination comprise.
Étranger : le bloc ne liste que les pads lisibles par le lecteur.
Variable requise manquante : refus avant création, aucun pad orphelin.

## Ce qui ment d'habitude
Heure en UTC au lieu de l'heure locale du navigateur. Bloc dynamique
qui fuit des titres non partagés. Liste non paginée qui charge toute la
bibliothèque.
