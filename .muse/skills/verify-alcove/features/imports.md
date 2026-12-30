# Imports

## Quoi existe
Import structuré DOCX, PDF et Confluence (#468), tuiles dans la modale
d'ajout, import Recall Markdown, Obsidian, favoris/bookmarks CSV,
imports ChatGPT/Claude au cas par cas, détection de doublons et rapport
par item, round-trip export/réimport avec images et pièces jointes
(historique des versions non restaurable, le dire).

## Comment l'utilisateur y arrive
Modale d'ajout, tuiles d'import par type, réglages d'import.

## Comment l'agent conduit
Fabriquer des fichiers dummy minimaux (DOCX, PDF, export Confluence)
avec un contenu stampé, importer par UI, vérifier structure, titres,
images et provenance dans le pad créé. Réimporter le même fichier :
doublon détecté, pas de doublon silencieux. Fichier malformé : erreur
claire, aucun pad à moitié créé.

## Ce qui ment d'habitude
Import prouvé sur fichier parfait, cassé sur export réel avec images
authentifiées expirées. Rapport de succès qui compte des items perdus.
