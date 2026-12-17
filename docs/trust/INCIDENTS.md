# Procédure incident : sécurité, violation de données, incident IA

Statut : brouillon daté du 2026-12-17, à faire relire par un juriste/DPO et
à tester en exercice avant le premier client. Cette procédure complète
[SECURITY.md](../../SECURITY.md) (signalement de vulnérabilité) et le
[modèle de menace](../THREAT_MODEL.md) ; elle ne les remplace pas.

Cibles de réponse connues : signalement de vulnérabilité, accusé sous
3 jours ouvrés, triage sous 7 jours, correction best effort sans date
promise. Support client en heures ouvrées Europe/Paris uniquement, pas
d'astreinte nuit/week-end : cette limite fait partie du contrat, elle doit
être dite avant la signature, pas découverte pendant un incident.

## Définitions de travail

- **Incident de sécurité** : événement qui compromet ou menace la
  confidentialité, l'intégrité ou la disponibilité d'une instance (accès non
  autorisé, clé MCP compromise, vulnérabilité exploitée, ransomware chez
  l'hébergeur, perte de sauvegarde).
- **Violation de données personnelles** (RGPD) : incident de sécurité
  entraînant destruction, perte, altération, divulgation ou accès non
  autorisé à des données personnelles. La qualification finale appartient au
  client, responsable de traitement, avec son DPO.
- **Incident IA** : sortie IA ou action d'agent ayant causé ou failli causer
  un dommage ou une divulgation : écriture agent non demandée, fuite via un
  connecteur, contenu généré trompeur diffusé, prompt injection réussie.

## Rôles

| Rôle | Qui | Responsabilité |
| --- | --- | --- |
| Détection et premier tri | Mainteneur en infogérance, référent client en self-managed/installation | Qualifier, contenir, ouvrir le journal d'incident |
| Décision métier et communication | Client | Arbitrer coupure/continuité, informer ses utilisateurs |
| Qualification RGPD et notification autorité | Client, avec son DPO | Notification CNIL sous 72 h si les conditions sont réunies ; information des personnes si risque élevé |
| Correction technique | Mainteneur selon l'offre, ou client en self-managed | Correctif, rotation des clés, restauration |
| Post-mortem | Mainteneur et client ensemble | Causes, actions, délais, mise à jour de ce dossier |

Le mainteneur, en tant que sous-traitant, notifie le client sans délai indu
après avoir pris connaissance d'une violation affectant ses données, et
l'assiste pour sa propre notification. Le délai contractuel précis est
`[À FIXER au contrat, par exemple 24 h ouvrées maximum après connaissance]`,
en tenant compte de l'absence d'astreinte : si le client exige une détection
24/7, elle doit être assurée par son hébergeur ou un prestataire dédié, et
écrite au registre des sous-traitants.

## Runbook

### 1. Contenir (d'abord, analyser ensuite)

- Révoquer les clés API/MCP suspectes (une clé par agent : la révocation est
  ciblée), désactiver les comptes compromis, couper le connecteur fautif.
- Si l'intégrité de l'instance est douteuse : passer en lecture seule ou
  couper l'accès réseau selon l'arbitrage client, préserver les preuves
  (logs, journal d'audit, snapshot) avant restauration.
- Ne jamais « nettoyer » avant d'avoir copié les éléments de preuve, sauf si
  la poursuite de l'attaque l'exige ; dans ce cas, journaliser ce qui a été
  détruit et pourquoi.

### 2. Qualifier

- Périmètre : instances, workspaces, comptes, catégories de données, période
  d'exposition, vecteur probable.
- Données personnelles concernées ? Violation au sens RGPD ? Risque pour les
  personnes ?
- Incident IA impliqué ? Quel agent, quelle clé, quel modèle, quelles
  écritures, quelle relecture humaine a eu lieu ou manqué ?

### 3. Notifier

- Client : sans délai indu, par le canal contractuel, avec les faits connus,
  les inconnues et l'heure de la prochaine mise à jour. Pas de spéculation
  présentée comme un fait.
- CNIL et personnes concernées : décision et responsabilité du client ;
  le mainteneur fournit les éléments techniques datés.
- CRA : si la qualification « fabricant » s'applique un jour au mainteneur,
  les délais de signalement (alerte précoce 24 h, notification 72 h) devront
  être intégrés ici après validation juridique. Aujourd'hui, la qualification
  n'est pas tranchée : ne pas promettre ces délais comme un engagement CRA.
- Utilisateurs finaux : communication par le client, relue pour ne promettre
  ni plus ni moins que les faits établis.

### 4. Corriger et restaurer

- Correctif ou contournement, rotation des secrets exposés, revue des accès
  (comptes, clés, connecteurs, sous-traitants).
- Restauration depuis sauvegarde si nécessaire, selon
  [BACKUPS.md](../BACKUPS.md), avec vérification d'intégrité avant réouverture.
- Critère de réouverture écrit : cause contenue, clés rotées, surveillance
  renforcée pendant `[À FIXER, par exemple 7 jours]`.

### 5. Post-mortem

Sous `[À FIXER, par exemple 10 jours ouvrés]` : chronologie, cause racine,
données et personnes concernées, décisions prises et par qui, actions
correctives avec responsables et dates, mise à jour éventuelle de
[CONFORMITE.md](CONFORMITE.md) et du registre des sous-traitants. Le
post-mortem est partagé avec le client ; sa diffusion publique éventuelle
est une décision séparée, sans données client.

## Journal d'incident (modèle)

| Champ | Contenu |
| --- | --- |
| Identifiant et dates | Ouverture, détection, containment, notifications, clôture, fuseau Europe/Paris |
| Détecté par | Personne ou système, canal |
| Description factuelle | Ce qui s'est passé, sans interprétation |
| Périmètre | Instances, workspaces, comptes, données, période |
| Qualification | Incident sécurité / violation RGPD / incident IA, par qui |
| Actions | Containment, révocations, correctifs, restauration, avec heures |
| Notifications | Client, CNIL, personnes, autres ; dates et contenus |
| Preuves conservées | Logs, audit, snapshots ; lieu et durée de conservation |
| Post-mortem | Lien ou référence, actions et échéances |

## Exercice et preuves

- Un exercice sur table (scénario clé MCP compromise, scénario sauvegarde
  inutilisable) avant le premier pilote payant, puis annuellement.
- Chaque incident réel ou exercice met à jour cette procédure avec ce qui a
  manqué. Une procédure jamais testée reste « prêt à prouver », pas
  « conforme ».
