# Dashboard, cartes et bannières

## Quoi existe
Bibliothèque en cartes 16:9 façon GetRecall : image principale (upload,
première image du contenu, couverture PDF, miniature importée, bannière
générée violette mate), fallback extrait texte par défaut, menu « Image
principale », dossiers, tags et contrôle des tags, vues sauvegardées
épinglées, pagination par pages de 100, corbeille paginée, digest du matin.

## Comment l'utilisateur y arrive
Écran d'accueil après login, recherche et filtres en tête, menu de carte
pour l'image principale, sidebar dossiers/tags/vues.

## Comment l'agent conduit
Semer des pads dummy variés (avec image, PDF, sans image, titre long),
capturer grille desktop 1280 et mobile 390, ouvrir le menu image
principale, changer de fallback, vérifier ratio 16:9 et zéro débordement.
Compteurs de tags : vérifier la portée propriétaire seulement.

## Ce qui ment d'habitude
Grille prouvée sur 6 pads qui casse à 500 (payload proportionnel).
Bannière générée qui écrase l'image de contenu sans choix explicite.
Capture prise pendant le squelette de chargement, grille vide « prouvée ».
