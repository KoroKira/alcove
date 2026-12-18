# Accord de sous-traitance type (RGPD art. 28) : brouillon

Statut : **brouillon de travail du 2026-12-17, sans valeur contractuelle**.
À faire relire et adapter par un juriste en droit du numérique et/ou un DPO
avant toute signature. Les champs `[À COMPLÉTER]` et les options entre
crochets sont des décisions restantes. Ce modèle vise les offres
« installation clé en main chez le client » et « infogérance sur
l'infrastructure du client ». Il ne s'applique pas au self-managed sans accès
du mainteneur, où celui-ci n'est pas sous-traitant du client.

## 1. Parties et rôles

- Le **Client**, `[raison sociale, forme, adresse, représentant]`, est
  responsable de traitement pour les données traitées dans son instance
  Alcove.
- Le **Prestataire**, `[identité juridique du mainteneur, statut, adresse,
  représentant]`, agit comme sous-traitant au sens de l'article 28 du RGPD,
  uniquement sur instruction documentée du Client.
- Si le Prestataire détermine lui-même des finalités ou des moyens pour une
  partie des données, il devient responsable ou co-responsable pour cette
  partie ; les parties s'interdisent de créer cette situation sans avenant
  écrit. En particulier, voir l'article 6.

## 2. Objet, durée, nature et finalité

- Objet : `[installation / migration / paramétrage / infogérance / support]`
  d'une instance Alcove hébergée sur l'infrastructure du Client ou de
  l'hébergeur choisi par le Client. Aucune donnée du Client n'est hébergée
  sur l'infrastructure personnelle du Prestataire et aucun compte client
  n'y est créé.
- Durée : celle du contrat principal `[référence]`, plus les obligations de
  sortie de l'article 10.
- Nature des opérations : accès technique d'administration, migration de
  contenus à la demande, configuration des rôles et des connecteurs,
  vérification des sauvegardes, restauration de test, support aux référents
  du Client, selon le périmètre écrit au contrat.
- Finalité : permettre au Client d'exploiter son workspace Alcove. Aucune
  autre finalité.

## 3. Catégories de données et de personnes

À préciser en annexe A pour chaque client. Catégories types : contenus des
pads et pièces jointes, métadonnées d'organisation, comptes et rôles,
flashcards, journaux d'audit et logs techniques, données de contact des
référents. Personnes concernées types : salariés, membres, étudiants ou
partenaires du Client selon son usage. Données sensibles : exclues sauf
cadre écrit spécifique ; l'hébergement de données de santé est hors
périmètre du présent modèle.

## 4. Instructions du Client

Le Prestataire ne traite les données que sur instruction documentée du
Client (contrat, tickets, demandes écrites des référents désignés), y compris
pour les transferts hors UE le cas échéant. Si une instruction lui paraît
enfreindre le RGPD, il en informe le Client avant exécution, sauf urgence de
sécurité documentée a posteriori.

## 5. Confidentialité et accès

- Accès techniques nominatifs, révocables, journalisés, limités au périmètre
  et à la durée nécessaires. Une clé par agent ou connecteur, jamais de clé
  partagée anonyme.
- Les personnes autorisées par le Prestataire sont soumises à une obligation
  de confidentialité. Liste des accès en vigueur tenue à jour et communiquée
  au Client sur demande.
- Aucun accès aux contenus au-delà de ce qu'exige l'intervention ; les
  diagnostics se font sans secrets et, par défaut, sans contenus.

## 6. Interdiction de réutilisation et d'entraînement

Le Prestataire s'interdit, pour les données du Client : tout entraînement ou
fine-tuning de modèle, toute réutilisation à des fins d'analytics, de
prospection ou d'amélioration de produit, toute divulgation à des tiers hors
sous-traitants ultérieurs autorisés. Les fournisseurs de modèle IA sont
choisis et contractés par le Client, avec ses clés ; le Prestataire
n'active aucun modèle tiers sans instruction écrite et registre à jour
(voir [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md) et
[AI-ACT-ART50.md](AI-ACT-ART50.md)).

## 7. Mesures de sécurité (art. 32)

Mesures types à confirmer en annexe B selon l'instance réelle : chiffrement
en transit (HTTPS), authentification Keycloak OIDC et invitation-only,
cloisonnement par workspace, clés agent scopées, expirables et révocables,
absence d'outil de suppression pour les agents MCP, verrous optimistes et
versions, durcissement des conteneurs (non-root, rootfs lecture seule,
cap_drop, réseaux internes), sauvegardes quotidiennes et restauration
testée, journalisation, PKCE S256 sur le login web, MFA TOTP activable et
imposable aux admins (activation à confirmer en annexe B pour l'instance
réelle), approbations humaines opt-in et budgets par clé agent, journal
par clé exportable et chaîné, délégation sous mandat borné. Limites connues
à la date du brouillon : approbations désactivées par défaut, budgets
illimités sans plafond configuré, chaînage du journal sans valeur de
signature, pas de revue de sécurité externe. Ces limites sont dites au
Client ; elles ne doivent pas
être gommées du contrat signé sans preuve nouvelle.

## 8. Sous-traitants ultérieurs

Le Prestataire ne recourt à un sous-traitant ultérieur ayant accès aux
données du Client qu'avec l'autorisation du Client, selon le registre
vivant annexé. Tout ajout ou remplacement est notifié avant mise en service,
avec délai d'objection `[À FIXER]` ; voir
[SOUS-TRAITANTS.md](SOUS-TRAITANTS.md). Le Prestataire impose à ses
sous-traitants ultérieurs des obligations au moins équivalentes et reste
responsable de leur exécution.

## 9. Assistance au Client

Le Prestataire assiste raisonnablement le Client, compte tenu de la nature
du traitement : exercice des droits des personnes (export, rectification,
effacement, voir [RGPD-KIT.md](RGPD-KIT.md)), sécurité, notification de
violation, analyse d'impact. Les demandes qui dépassent le périmètre du
contrat font l'objet d'un devis ; l'assistance en cas de violation avérée
n'est pas conditionnée à un devis préalable `[à valider juridiquement]`.

## 10. Violation de données

Le Prestataire notifie le Client sans délai indu après avoir pris
connaissance d'une violation affectant ses données, délai maximal
`[À FIXER, en tenant compte des heures ouvrées et de l'absence d'astreinte]`,
avec les informations disponibles et leurs mises à jour. La notification à
l'autorité de contrôle et aux personnes concernées relève du Client ; le
Prestataire lui fournit les éléments techniques datés. Procédure détaillée :
[INCIDENTS.md](INCIDENTS.md).

## 11. Sortie et fin de contrat

À la fin du contrat, au choix du Client : remise des accès, des sauvegardes
et du runbook ; export de contrôle ; révocation des accès du Prestataire
sous `[À FIXER, objectif 5 jours ouvrés]` ; suppression des copies
éventuelles détenues par le Prestataire (diagnostics, exports de support)
avec confirmation écrite, sauf obligation légale de conservation. Les
sauvegardes chez le Client expirent selon la rotation convenue ; voir
[RETENTION-DONNEES.md](RETENTION-DONNEES.md) et
[SORTIE-EXPORT.md](SORTIE-EXPORT.md). Aucun frais de sortie n'est appliqué
hors assistance expressément devisée ; si le service est qualifié de
service de traitement de données au sens du Data Act, les clauses de
switching applicables sont ajoutées par avenant après validation juridique.

## 12. Audit

Le Client peut auditer le respect du présent accord, directement ou par un
tiers mandaté soumis à confidentialité, avec préavis raisonnable
`[À FIXER]`, en heures ouvrées, sans perturber l'exploitation. Le
Prestataire met à disposition les informations nécessaires : registre des
accès, registre des sous-traitants, journal d'incidents, preuves de
restauration. Aucune certification n'est revendiquée à la date du brouillon ;
un audit ne peut donc pas s'appuyer sur un certificat inexistant.

## 13. Transferts hors UE

Par défaut, aucun transfert hors UE des données du Client par le Prestataire.
Tout transfert lié à un choix du Client (hébergeur, modèle IA, connecteur)
est inscrit au registre avec sa base juridique, avant activation.

## Annexe A : description du traitement

`[À COMPLÉTER par client : finalités, catégories de données et de personnes,
durées de conservation par catégorie, périmètre d'accès du Prestataire,
canaux d'instruction, référents.]`

## Annexe B : mesures techniques et organisationnelles

`[À COMPLÉTER par instance : hébergement et pays, authentification, rôles,
sauvegardes et rotation, journalisation et rétention des logs, chiffrement,
procédure incident, limites connues à la date de signature.]`

## Annexe C : sous-traitants ultérieurs autorisés

Registre vivant de [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md), rempli, daté et
signé ou paraphé. « Aucun » est une réponse valable ; un tableau vide ne
l'est pas.
