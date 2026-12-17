# Sous-traitants types selon l'offre

Statut : brouillon daté du 2026-12-17, à faire relire par un juriste/DPO.
Ce document décrit des catégories types, pas des prestataires nommés : aucun
nom n'est inventé ici. Pour chaque client, le registre vivant ci-dessous est
rempli avec les prestataires réels, daté, et annexé au contrat et au
[DPA type](DPA-TYPE.md).

## Rôles probables, à valider juridiquement

| Offre | Responsable de traitement | Sous-traitant | Remarque |
| --- | --- | --- | --- |
| Self-managed MIT, aucun accès du mainteneur | Le client, pour son instance | Aucun vis-à-vis du mainteneur ; le client contracte ses propres prestataires | Le mainteneur reste responsable de ses seuls traitements propres (site, démo, invitations de son instance personnelle) |
| Installation clé en main chez le client | Le client | Le mainteneur, pour la migration, le paramétrage et les accès temporaires | DPA art. 28 requis ; accès bornés dans le temps |
| Infogérance sur l'infrastructure du client | Le client | Le mainteneur ; sous-traitants ultérieurs selon le registre | DPA art. 28 requis ; accès révocables et journalisés |

Piège transversal : réutiliser des données client pour de l'analytics, de
l'entraînement de modèle ou de la prospection ferait basculer le mainteneur
en responsable ou co-responsable pour cette partie. C'est interdit par
défaut, contractuellement et techniquement ; voir [DPA-TYPE.md](DPA-TYPE.md).

## Catégories types par offre

| Catégorie | Self-managed | Installation clé en main | Infogérance | Données potentiellement exposées |
| --- | --- | --- | --- | --- |
| Hébergeur / infrastructure | Choisi et contracté par le client | Chez le client ou son hébergeur choisi | Chez le client ou son hébergeur choisi | Contenus, base, sauvegardes selon le modèle d'hébergement |
| Mainteneur Alcove (installation/support) | Aucun accès | Accès temporaires de migration et paramétrage | Accès technique révocable et journalisé | Selon le périmètre d'intervention écrit |
| Fournisseur de modèle IA | Au choix du client : local (Ollama) ou tiers avec ses clés | Idem, choix et clés du client | Idem, choix et clés du client | Prompts et extraits de pads envoyés au modèle, si modèle tiers |
| Fournisseur d'embeddings / RAG | Idem modèle IA | Idem | Idem | Extraits de contenus indexés, si service tiers |
| Connecteurs MCP tiers | Installés par le client | Selon cadrage écrit | Selon registre | Données accessibles à chaque connecteur, scopées par workspace |
| Envoi d'e-mail (SMTP) | Serveur du client ou son prestataire | Idem | Idem | Adresses, invitations, notifications |
| Nom de domaine, DNS, certificats TLS | Prestataires du client | Idem | Idem | Métadonnées techniques, pas de contenus |
| Sauvegarde hors hôte | Cible choisie par le client | Procédure livrée, cible chez le client | Vérification et restauration testée selon contrat | Sauvegardes chiffrées |
| Supervision / monitoring | Au choix du client | Si au périmètre | Selon contrat, bundle diagnostic sans secrets | Métriques techniques ; jamais de contenus par défaut |
| Support et ticketing | Communauté, best effort | Canal convenu au contrat | Canal convenu au contrat | Ce que le client joint à ses demandes ; consigne : pas de secrets ni d'exports complets dans les tickets |
| Paiement / facturation | Sans objet | Prestataire du mainteneur pour la facturation de la prestation | Idem | Données de facturation du client, hors contenus Alcove |

Règles qui s'appliquent dans tous les cas :

- Aucune donnée client n'est hébergée sur l'infrastructure personnelle du
  mainteneur ; pas de compte client chez lui.
- Modèle IA local possible : avec Ollama sur la machine du client, prompts et
  notes ne quittent pas son infrastructure. Tout modèle tiers est un choix
  écrit du client, avec ses clés, son DPA fournisseur et sa rétention
  fournisseur vérifiés avant activation ; voir le registre modèles dans
  [AI-ACT-ART50.md](AI-ACT-ART50.md).
- Chaque connecteur MCP est un accès à inventorier : qui, quel workspace,
  lecture ou écriture, expiration. Une clé par agent, révocable séparément.

## Registre vivant par client (modèle à remplir)

Une ligne par prestataire réel. Ne jamais laisser ce tableau vide dans un
contrat signé : « aucun » est une réponse valable, un blanc ne l'est pas.

| Prestataire (raison sociale) | Rôle / service | Données traitées | Pays d'hébergement et de traitement | Transfert hors UE ? Base | DPA / clauses signés le | Rétention chez le prestataire | Date d'ajout | Notification client le |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [À COMPLÉTER] | Hébergement | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] |
| [À COMPLÉTER] | Modèle IA (ou « local, aucun prestataire ») | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] |
| [À COMPLÉTER] | SMTP | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] |
| [À COMPLÉTER] | Sauvegarde hors hôte | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] |
| [À COMPLÉTER] | Supervision | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] | [À COMPLÉTER] |

## Changements de sous-traitant

Brouillon de règle à valider dans le contrat : tout ajout ou remplacement de
sous-traitant ultérieur ayant accès à des données client est notifié au
client avant sa mise en service, avec un délai d'objection écrit
`[À FIXER, par exemple 15 ou 30 jours]`. En cas d'objection fondée et non
résolue, le client peut résilier la partie concernée selon les modalités du
contrat. Les changements sans accès aux données (par exemple un outil interne
de facturation) sont journalisés dans le registre sans notification préalable,
sauf clause contraire.

## Ce qui reste à prouver

- Registre rempli et daté pour le premier pilote, annexé au DPA signé.
- Pour chaque modèle IA tiers proposé : pays, rétention fournisseur, DPA,
  option locale ou UE documentées avant activation.
- Procédure d'objection testée au moins une fois en conditions réelles ou en
  exercice.
