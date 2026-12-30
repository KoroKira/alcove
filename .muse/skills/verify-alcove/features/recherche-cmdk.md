# Recherche et Cmd+K

## Quoi existe
Cmd+K hybride plein texte + sémantique pgvector, réponses sourcées
extractives avec refus explicite sans source, filtres de périmètre
date/source/tag/dossier, sauvegarde de réponse en pad, recherche exacte
et comptage d'occurrences anti-ReDoS, recherche dans pièces jointes
PDF/DOCX/EPUB avec citations, personas dont tuteur socratique, chat web
sur URL explicites citées.

## Comment l'utilisateur y arrive
Cmd+K partout, barre de recherche du dashboard, panneau chat.

## Comment l'agent conduit
Semer un pad contenant un terme unique stampé, chercher le terme,
vérifier citation cliquable vers le passage. Chercher un terme absent :
refus explicite, pas de réponse générique. Étranger : zéro résultat sur
le terme stampé. Mesurer le temps sur bibliothèque dummy large.

## Ce qui ment d'habitude
Réponse sourcée qui cite un pad que l'utilisateur n'a pas le droit de
lire. Synonyme seul qui refuse alors qu'une source existe : le noter,
ne pas le maquiller. Latence qui explose avec la taille de bibliothèque.
