# Conservation des données et bornes de l'effacement

Statut : brouillon daté du 2026-12-18, à faire relire par un juriste/DPO.
Ne pas confondre avec [docs/RETENTION.md](../RETENTION.md), qui couvre la
rétention disque de l'opérateur (images, releases, dumps predeploy), pas les
données personnelles.

Principe : les durées de conservation sont décidées par le client,
responsable de traitement, et écrites dans son registre et son contrat.
Alcove fournit les mécanismes (corbeille, versions, export, sauvegardes
bornées) ; ce document dit honnêtement où l'effacement est immédiat, où il
est différé, et où il reste à prouver. Toute durée marquée
`[À FIXER]` ou `[À VÉRIFIER]` n'est pas un fait produit : c'est une décision
ou une vérification restante.

## Matrice de conservation

| Donnée | Où elle vit | Durée proposée / mécanisme | Effacement | État |
| --- | --- | --- | --- | --- |
| Pads et contenus actifs | Base PostgreSQL de l'instance client | Tant que le compte et le workspace existent ; décision client | Suppression par l'utilisateur (corbeille) puis purge | Mécanisme présent : purge manuelle définitive depuis la corbeille (propriétaire seul, confirmation nommant le pad) ; pas de purge automatique |
| Versions précédentes des pads | Base de l'instance | Version précédente conservée sur édition (verrou optimiste) ; profondeur d'historique `[À VÉRIFIER]` | Suit l'effacement du pad | Prouvé par test d'intégration (`test_trash_folders.py` : versions, embeddings, commentaires, grants, liens et conversations du pad purgé supprimés, pads voisins intacts, flashcards/notifications détachées) |
| Corbeille | Base de l'instance | `[À FIXER par le client, par exemple 30 jours]` puis purge définitive | Purge manuelle définitive par le propriétaire depuis la corbeille ; aucune purge automatique à ce jour | Exportable tant qu'elle existe ; voir [SORTIE-EXPORT.md](SORTIE-EXPORT.md) |
| Pièces jointes embarquées | Dans les données du pad | Suivent le pad | Suivent le pad | Pièces jointes à URL externe : hors Alcove, chez l'hébergeur de l'URL |
| Flashcards FSRS | Base de l'instance | Suivent le compte ; provenance vers le pad source | Suppression avec le compte ou la carte | Exportées dans `flashcards.json` |
| Embeddings / index RAG | Base de l'instance (pgvector) | Dérivés des contenus ; régénérables | Supprimés avec le pad lors de la purge définitive | Prouvé par le même test d'intégration |
| Comptes utilisateurs | Alcove + Keycloak de l'instance | Durée de la relation avec l'organisation cliente | Effacement libre-service dans Réglages (confirmation par e-mail complet, export proposé avant) : données personnelles supprimées en une transaction, pads/espaces partagés transférés au membre restant le plus habilité, identité Keycloak supprimée via le client admin ou signalée explicitement si non configuré | Prouvé par test automatisé (`test_account_erasure259.py`) ; procédure client [../ACCOUNT_ERASURE.md](../ACCOUNT_ERASURE.md) |
| Invitations et demandes d'invitation | Base de l'instance | Liens d'invitation à usage unique, expiration 7 jours sur l'instance du mainteneur ; réglage client `[À VÉRIFIER]` | Expiration automatique ; demandes refusées à purger `[À FIXER]` | À documenter par instance |
| Clés API et clés MCP | Base, hachées (SHA-256 pour les clés agent) | Jusqu'à expiration ou révocation par l'utilisateur | Révocation immédiate, une clé par agent | Aligné ; rotation documentée dans [MCP.md](../MCP.md) |
| Journal d'audit agent | Base de l'instance | `[À FIXER par le client]` selon ses obligations de traçabilité | Purge bornée et journalisée ; ne pas effacer ce qui sert de preuve sans décision écrite | Journal par clé/token exportable en JSON/CSV, entrées chaînées par empreinte SHA-256 (détection d'altération si un export est conservé hors instance, pas une signature) ; ni arguments d'outil, ni contenu, ni secret dans le journal |
| Logs applicatifs et techniques | Hôte client / conteneurs | `[À FIXER, par exemple 30 à 90 jours]` avec rotation | Rotation automatique | Contenu exact des logs à inventorier (pas de contenus de pads par défaut : `[À VÉRIFIER]`) |
| Sauvegardes base de données | Chez le client, copie chiffrée hors hôte si configurée | Hypothèse d'offre : 7 jours Essentiel, 30 jours Standard/Renforcé, à adapter au contrat ; voir [BACKUPS.md](../BACKUPS.md) | Expiration par rotation ; un effacement ne réécrit pas les sauvegardes existantes, il y expire | Borne à écrire dans le contrat et l'information des personnes |
| Exports ZIP générés | Poste de l'utilisateur qui exporte | Hors Alcove dès le téléchargement | À la charge du détenteur | Consigne : traiter un export comme les données elles-mêmes |
| Démo publique du mainteneur | Stack séparée, données fictives | Réinitialisation périodique | Écrasement à la réinitialisation | Aucune donnée client ; écritures rejetées côté serveur |
| Diagnostics et exports de support | Échanges client/mainteneur | Durée de l'incident, puis suppression | Suppression confirmée par écrit en fin d'intervention ou de contrat | Consigne : jamais de secrets ni d'export complet dans un ticket |
| Données de facturation de la prestation | Outil de facturation du mainteneur | Durées comptables et fiscales applicables | Selon obligations légales | Hors contenus Alcove |

## Effacement : ce qu'on peut promettre, et ce qu'on ne peut pas

Défendable aujourd'hui :

- L'utilisateur peut exporter tout ce qu'il possède, en formats ouverts,
  avant suppression ; voir [SORTIE-EXPORT.md](SORTIE-EXPORT.md).
- Les clés agent se révoquent immédiatement et individuellement.
- Les sauvegardes expirent par rotation bornée ; la borne est écrite au
  contrat.

Prouvé depuis le lot #259 : effacement de compte de bout en bout
(pads, versions, embeddings, journal d'audit, tokens, notifications,
commentaires, transfert des partagés sans casser les autres membres),
test automatisé et procédure client
([../ACCOUNT_ERASURE.md](../ACCOUNT_ERASURE.md)), bornes backups/logs
écrites. Reste à prouver sur chaque instance cliente : client admin
Keycloak configuré et rotation des sauvegardes réellement active.

Pas encore prouvé, donc pas promis :
- Effacement instantané dans les sauvegardes déjà prises : techniquement,
  l'effacement y est différé jusqu'à expiration de la rotation. Cette borne
  doit être dite aux personnes concernées, pas cachée.
- Purge automatique de la corbeille : absente à ce jour, seule la purge
  manuelle définitive par le propriétaire existe. Demandes d'invitation
  refusées : comportement à vérifier dans le code puis à documenter ici
  avec la version qui le prouve.

## Règles de décision pour le client

1. Fixer chaque durée `[À FIXER]` dans le registre des traitements
   ([RGPD-KIT.md](RGPD-KIT.md)) avant la mise en production.
2. Aligner la rétention des sauvegardes avec le droit à l'effacement :
   plus la rotation est longue, plus la borne d'effacement différé doit être
   justifiée.
3. Ne pas confondre traçabilité et conservation indéfinie : le journal
   d'audit a une durée, une finalité et un accès restreint.
4. Toute durée changée en cours de contrat est notifiée et journalisée dans
   le registre vivant des sous-traitants si un prestataire est concerné.
