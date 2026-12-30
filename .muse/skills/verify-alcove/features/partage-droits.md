# Partage et droits

## Quoi existe
Partage de dossier Lecture/Édition entre comptes réels, liens invités
hachés lecture/commentaire, page « Qui a accès à quoi », révocation totale
prouvée, partage fail-closed (#453), commentaires ancrés, historique
invisible aux partagés, tombstone d'archive hors listes/recherche/graphe.

## Comment l'utilisateur y arrive
Bouton « Partager… » en haut à droite du pad, « Partage » sur dossier et
workspace, page Accès du workspace pour révoquer.

## Comment l'agent conduit
Trois comptes dummy : propriétaire test-02, viewer/éditeur, étranger
test-03. Semer par API, vérifier par UI des trois côtés. Étranger : 404 et
zéro titre dans recherche/graphe/export. Viewer : lecture seule affichée,
mutation 403. Révocation : accès coupé immédiatement, recharger pour prouver.

## Ce qui ment d'habitude
Un partage prouvé en API mais bouton UI absent ou désactivé sans explication.
Un cache de droits qui laisse l'ancien accès vivre après révocation.
L'historique ou les rétroliens qui fuient un titre à un non-membre.
