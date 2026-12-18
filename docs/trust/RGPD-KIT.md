# Kit client RGPD : registre, AIPD, runbooks droits et violation

Statut : brouillon daté du 2026-12-18, à faire relire par un juriste/DPO.
Ce kit prépare le travail du client, responsable de traitement de son
instance ; il ne produit pas une « conformité RGPD incluse ». Le client
complète, arbitre et signe. Le mainteneur assiste selon l'offre et le
[DPA type](DPA-TYPE.md).

## 1. Rôles selon l'offre

| Offre | Client | Mainteneur |
| --- | --- | --- |
| Self-managed, aucun accès mainteneur | Responsable de traitement de son instance | Responsable de ses seuls traitements propres (site, démo, invitations de son instance personnelle) ; pas sous-traitant du client |
| Installation clé en main chez le client | Responsable de traitement | Sous-traitant pour migration, paramétrage, accès temporaires |
| Infogérance sur l'infrastructure du client | Responsable de traitement | Sous-traitant ; sous-traitants ultérieurs au registre |

Base légale, information des personnes, registre et AIPD éventuelle :
responsabilité du client. Le mainteneur fournit les faits techniques datés
de ce dossier.

## 2. Registre des traitements : fiche modèle Alcove

À adapter dans le registre du client (art. 30). Une fiche par finalité
réelle, pas une fiche « Alcove » fourre-tout.

| Champ | Exemple à adapter |
| --- | --- |
| Nom du traitement | Workspace collaboratif Alcove de `[organisation]` |
| Responsable | `[organisation, représentant, DPO le cas échéant]` |
| Finalités | `[rédaction et organisation documentaire, gestion de projet, révision, assistance IA encadrée, etc.]` |
| Base légale | `[à déterminer par le client : contrat, intérêt légitime, consentement, mission d'intérêt public...]` |
| Personnes concernées | `[salariés, membres, étudiants, partenaires]` |
| Catégories de données | Comptes et rôles, contenus des pads et pièces jointes, métadonnées, flashcards, journaux d'audit et logs, invitations |
| Données sensibles | `[aucune par défaut ; toute exception est un traitement séparé avec cadre écrit]` |
| Destinataires | Membres des workspaces selon les partages ; administrateurs désignés ; sous-traitants au registre |
| Sous-traitants | Renvoi au registre vivant de [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md) |
| Transferts hors UE | `[aucun par défaut ; sinon pays, prestataire et base juridique]` |
| Durées de conservation | Renvoi à la matrice [RETENTION-DONNEES.md](RETENTION-DONNEES.md), durées `[À FIXER]` complétées |
| Mesures de sécurité | Renvoi à l'annexe B du DPA et à [CONFORMITE.md](CONFORMITE.md), limites comprises |
| Droits et contact | `[point de contact droits, délai de réponse cible]` |

## 3. Aide AIPD (analyse d'impact, art. 35)

Une AIPD n'est pas automatique pour un workspace. Elle devient probable
lorsque plusieurs critères se cumulent : données sensibles, surveillance de
salariés, évaluation ou scoring de personnes, grande échelle, croisement de
données, usage innovant d'IA combiné à d'autres critères. La décision
d'AIPD et sa signature appartiennent au client avec son DPO ; ce qui suit
est le préremplissage technique, pas l'analyse.

### Description technique à fournir

- Instance auto-hébergée chez le client, comptes invitation-only, Keycloak
  OIDC, cloisonnement strict par workspace, un pad = un workspace.
- Agents MCP : clés scopées par workspace, écriture opt-in, aucun outil de
  suppression, expiration et révocation, verrous optimistes, approbations
  humaines opt-in par clé, budgets quotidiens par clé, journal par clé
  exportable et chaîné, délégation sous mandat borné, écritures idempotentes.
- IA : modèle local possible (Ollama) ou fournisseur tiers choisi et
  contracté par le client ; RAG avec citations ; provenance des captures.
- Export complet en formats ouverts, restore avec dry-run ; sauvegardes
  quotidiennes et restauration testée selon l'offre.

### Risques à évaluer par le client

| Risque | Questions pour le client et son DPO |
| --- | --- |
| Accès excessif d'un agent ou d'un connecteur | Quelles clés, quels workspaces, lecture ou écriture, qui approuve, qui révoque ? |
| Prompt injection via un pad ou une capture | Quel contenu non fiable entre dans le workspace, quelles écritures agent sont possibles sans validation humaine ? |
| Fuite vers un fournisseur IA tiers | Quel modèle, quel pays, quelle rétention fournisseur, quel DPA, quelle option locale ou UE ? |
| Surveillance disproportionnée des utilisateurs | Le journal d'audit sert à quoi, qui le lit, combien de temps, les personnes sont-elles informées ? |
| Effacement incomplet | Versions, embeddings, logs et sauvegardes bornées : les bornes sont-elles écrites et dites aux personnes ? |
| Usage haut risque ou interdit | L'usage réel touche-t-il RH, éducation, crédit, biométrie, émotions ? Voir [AI-ACT-ART50.md](AI-ACT-ART50.md) |
| Dépendance au mainteneur solo | Instance, données et clés chez le client ; runbook et export testés ; que se passe-t-il si le mainteneur disparaît ? |

### Mesures et limites à joindre

Reprendre l'état daté de [CONFORMITE.md](CONFORMITE.md) sans le durcir :
approbations humaines opt-in, budgets par clé (illimités sans plafond),
journal agent exportable et chaîné, délégation bornée, red team prompt
injection en CI sur corpus synthétique, MFA TOTP et effacement de compte
testé sont livrés dans le produit ; leur activation et leur preuve sur
l'instance du client, la relecture juriste/DPO et l'évaluation avec modèles
réels restent à faire. Ce ne sont pas des mesures acquises chez le client
tant qu'elles n'y sont ni activées ni prouvées.

## 4. Runbook droits des personnes

Délai de réponse : en principe un mois, prolongeable selon les conditions du
RGPD ; le client tient le registre des demandes. Le mainteneur assiste selon
le DPA. Vérifier l'identité du demandeur proportionnellement, sans collecter
de pièces excessives.

| Droit | Procédure Alcove | Limite à dire |
| --- | --- | --- |
| Accès | Export ZIP de l'utilisateur (menu principal ou `GET /api/pad/export/zip`) plus informations du registre ; voir [EXPORT.md](../EXPORT.md) | L'export couvre ce que l'utilisateur possède, pas les pads d'autrui partagés avec lui au-delà de ses accès |
| Portabilité | Même export, formats ouverts et enveloppes versionnées ; restore avec dry-run | Pads structurés en JSON Alcove, sans format normalisé |
| Rectification | Correction par l'utilisateur ou l'administrateur client ; versions conservées sur édition | L'historique de versions peut conserver l'ancienne valeur : durée et accès à borner |
| Effacement | Suppression des pads, purge corbeille, effacement de compte libre-service livré et testé (export proposé avant, identité Keycloak supprimée si le client admin est configuré, sinon signalée), révocation des clés ; voir [ACCOUNT_ERASURE.md](../ACCOUNT_ERASURE.md) | Sauvegardes déjà prises : effacement différé jusqu'à expiration de la rotation ; logs bornés par rotation ; bornes écrites dans [RETENTION-DONNEES.md](RETENTION-DONNEES.md), preuve par instance cliente restante |
| Limitation / opposition | Désactivation du compte ou des connecteurs concernés, gel des traitements contestés | À arbitrer par le client selon la base légale |
| Information | Mention d'information du client : finalités, base légale, destinataires, durées, droits, IA et agents utilisés | Mention IA spécifique : voir [AI-ACT-ART50.md](AI-ACT-ART50.md) |

Chaque demande traitée est journalisée : date, droit exercé, périmètre,
réponse, bornes d'effacement communiquées. Ne jamais promettre un effacement
instantané dans les sauvegardes déjà prises.

## 5. Runbook violation de données (côté client)

Procédure complète et rôles : [INCIDENTS.md](INCIDENTS.md). Points RGPD :

1. Le mainteneur sous-traitant notifie le client sans délai indu après
   connaissance, avec les faits datés.
2. Le client, avec son DPO, qualifie la violation et le risque pour les
   personnes.
3. Notification CNIL sous 72 h après connaissance si les conditions sont
   réunies ; notification tardive motivée le cas échéant.
4. Information des personnes sans délai indu si risque élevé, en langage
   clair : nature, conséquences probables, mesures prises, contact.
5. Documentation de toute violation, même non notifiée, dans le registre des
   violations du client.

## 6. Checklist avant mise en production chez un client

- [ ] Rôles écrits et DPA signé si installation ou infogérance.
- [ ] Registre des traitements complété, durées `[À FIXER]` arbitrées.
- [ ] Registre des sous-traitants rempli, daté, annexé ; aucun blanc.
- [ ] Mention d'information des utilisateurs publiée, IA et agents inclus.
- [ ] Décision AIPD tracée (réalisée, ou non requise avec motifs).
- [ ] Export testé par un utilisateur réel ; procédure droits répétée.
- [ ] Sauvegarde et restauration testées chez le client, dates consignées.
- [ ] Clés agent inventoriées : une par agent, scopées, expirables.
- [ ] Procédure incident relue, contacts et délais contractuels remplis.
- [ ] Limites connues de [CONFORMITE.md](CONFORMITE.md) communiquées sans
      les durcir.
