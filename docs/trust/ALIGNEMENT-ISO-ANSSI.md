# Alignement ISO 27001 / ANSSI : état documenté, écarts et audit à blanc

Statut : brouillon de travail daté du 2026-12-18, état produit de
référence `main` à `f05b1c0`. À faire relire par un auditeur sécurité
indépendant avant tout usage commercial ou contractuel. Ce document
n'est pas un avis juridique, pas un rapport d'audit et pas une preuve
de conformité à un référentiel quelconque.

## 1. Ce que ce document est, et ce qu'il n'est pas

Ce document fait trois choses, et seulement trois :

1. il inventorie les politiques, l'analyse de risques, la continuité et
   les sauvegardes qui existent déjà, avec leurs preuves datées ;
2. il les rapproche, thème par thème, des clauses et de l'annexe A de
   l'ISO/IEC 27001:2022 et des thèmes du guide d'hygiène informatique
   de l'ANSSI, en nommant les écarts au lieu de les masquer ;
3. il définit ce qu'un audit à blanc devrait vérifier avant d'envisager
   une certification éventuelle, et les conditions pour la lancer.

Ce qu'il n'est pas, sans ambiguïté :

- Alcove n'est pas certifié ISO 27001, et aucune démarche de
  certification n'est engagée à ce jour. Il n'existe pas de système de
  management de la sécurité de l'information (SMSI) formel, pas de
  déclaration d'applicabilité et pas d'audit interne au sens de la
  norme.
- Alcove n'est pas qualifié par l'ANSSI, sous aucun référentiel. La
  qualification ANSSI vise des produits et services évalués dans un
  périmètre écrit ; SecNumCloud vise des offres cloud, pas un logiciel
  auto-hébergé. Héberger Alcove chez un hébergeur qualifié ne rendrait
  pas Alcove qualifié.
- L'ISO 27001 est une preuve d'organisation volontaire, pas une
  conformité légale. Elle ne remplace ni le RGPD, ni l'AI Act, ni le
  CRA, dont l'état daté est dans [CONFORMITE.md](CONFORMITE.md).
- Le vocabulaire du trust pack s'applique ici comme ailleurs :
  « aligné » et « prêt à prouver » ne veulent pas dire « conforme »,
  et « certifié / qualifié » suppose une évaluation par l'organisme
  compétent. Voir [README.md](README.md).

La certification ne sera envisagée que si le revenu client la
justifie : un ou plusieurs clients qui l'exigent contractuellement, un
périmètre stable et un budget d'audit réel. En attendant, l'objectif
est d'être prêt à prouver, pas d'acheter un label.

## 2. Périmètre et responsabilité partagée

Le périmètre décrit ici est celui du modèle Alcove, qui ne change pas :

- **Jamais de SaaS public** : aucun compte client sur l'infrastructure
  du mainteneur. Son instance personnelle (démo lecture seule,
  invitations) n'est pas l'offre commerciale hébergée.
- **Self-managed** : le client installe et exploite Alcove seul,
  gratuitement, sous licence MIT.
- **Installation clé en main** : installation, configuration, migration
  et formation sur l'infrastructure du client ou l'hébergeur qu'il
  choisit.
- **Infogérance** : exploitation d'une instance qui reste chez le
  client, accès technique révocable et journalisé, retiré en fin de
  contrat.

Conséquence directe pour l'alignement : la sécurité se partage, et
aucune partie ne peut prouver à la place de l'autre.

| Domaine | Mainteneur (produit) | Client (instance) |
| --- | --- | --- |
| Code, dépendances, CI, SBOM | Fournit et prouve | Choisit la version épinglée, applique les mises à jour |
| Identité, MFA, SSO, rôles | Fournit les mécanismes testés | Active, impose, administre ses comptes |
| Hébergement, réseau, TLS, pare-feu | Documente le durcissement | Exploite et prouve son infrastructure |
| Sauvegardes et restauration | Fournit scripts et drill rejouables | Planifie, stocke hors hôte, teste chez lui |
| Données, clés IA, sous-traitants | Documente les choix et leurs effets | Choisit, contractualise, reste responsable de traitement |
| Incidents | Procédure et cibles best effort publiées | Détection locale, notifications légales qui lui incombent |
| Accès d'infogérance | Révocable, journalisé, borné au contrat | Accorde, contrôle, révoque |

Le mainteneur est aujourd'hui une personne seule. C'est le fait
organisationnel central de ce document : il borne ce qui peut être
promis (pas d'astreinte 24/7, pas de pénalités de disponibilité, pas
de séparation des tâches au sens d'une organisation certifiée) et il
doit être dit avant signature, pas découvert pendant un incident.
La mitigation structurelle est le modèle lui-même : code MIT, données
et instance chez le client, export complet et migration d'instance
documentés, donc continuité possible sans le mainteneur.

## 3. Politiques écrites : inventaire daté

| Politique / procédure | Document | État au 2026-12-18 |
| --- | --- | --- |
| Modèle, vocabulaire, règles du trust pack | [README.md](README.md) | Écrit 2026-12-17, brouillon à relire juriste/DPO |
| État de conformité honnête par domaine | [CONFORMITE.md](CONFORMITE.md) | Daté, mis à jour au fil des preuves |
| Signalement de vulnérabilité, cibles de réponse | [SECURITY.md](../../SECURITY.md) | Publié ; accusé 3 jours ouvrés, triage 7 jours, best effort, aucune date promise |
| Procédure vulnérabilité et incident (mainteneur) | [INCIDENT_RESPONSE.md](../INCIDENT_RESPONSE.md) | Écrite 2026-12-17, pas encore exercée en simulation |
| Incident sécurité, violation de données, incident IA | [INCIDENTS.md](INCIDENTS.md) | Brouillon 2026-12-17, à tester en exercice avant premier client |
| Versions supportées, notifications sécurité | [VERSIONS_SUPPORT.md](../VERSIONS_SUPPORT.md), [SECURITY_JOURNAL.md](../SECURITY_JOURNAL.md) | Publiés 2026-12-18, fenêtre datée par version, journal sans correctif silencieux |
| Durcissement opérateur | [SECURITY_HARDENING.md](../SECURITY_HARDENING.md) | État daté, actions opérateur restantes listées |
| Sauvegardes, rétention, restauration | [BACKUPS.md](../BACKUPS.md) | Procédure et drill ; voir section 6 |
| Installation et exploitation chez le client | [INSTALL_CLIENT.md](../INSTALL_CLIENT.md), [IAC_EXPLOITATION.md](../IAC_EXPLOITATION.md) | Playbook rejouable livré 2026-12-18 |
| Supervision et diagnostic | [SUPERVISION.md](../SUPERVISION.md) | Endpoints et bundle expurgé livrés 2026-12-18, chez le client |
| Supply chain, SBOM, signatures | [SUPPLY_CHAIN.md](../SUPPLY_CHAIN.md) | SBOM reproductibles ; signatures absentes, assumé par écrit |
| Sous-traitants types, DPA, RGPD, rétention | [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md), [DPA-TYPE.md](DPA-TYPE.md), [RGPD-KIT.md](RGPD-KIT.md), [RETENTION-DONNEES.md](RETENTION-DONNEES.md) | Brouillons à valider juriste/DPO |
| Export, sortie, migration d'instance | [SORTIE-EXPORT.md](SORTIE-EXPORT.md), [EXPORT.md](../EXPORT.md), [INSTANCE_MIGRATION.md](../INSTANCE_MIGRATION.md) | Export ouvert ; migration complète vérifiée 2026-12-18 |
| Effacement de compte et de données | [ACCOUNT_ERASURE.md](../ACCOUNT_ERASURE.md) | Effacement libre-service prouvé par test automatisé, bornes écrites ; preuve par instance cliente restante (Keycloak admin, rotation des sauvegardes) |
| Accessibilité | [ACCESSIBILITE-RGAA.md](ACCESSIBILITE-RGAA.md) | Dossier daté, aucune conformité revendiquée |

Écarts de politique, assumés : pas de politique de sécurité de
l'information signée au sens ISO (objectifs, engagement de direction,
revue), pas de charte d'usage interne, pas de politique de
classification des informations, pas de procédure disciplinaire ni de
vérification d'antécédents (sans objet pour un mainteneur solo, à
formaliser si l'équipe grandit), pas de plan de formation et
sensibilisation. Chaque document ci-dessus porte sa date et son
statut ; la revue du dossier est trimestrielle pendant la phase
pilotes et à chaque release qui change un fait cité
([README.md](README.md), règle 4).

## 4. Analyse de risques

L'analyse de risques produit existe sous forme de modèle de menace :
[THREAT_MODEL.md](../THREAT_MODEL.md) couvre actifs, acteurs,
frontières de confiance, synthèse STRIDE, surfaces d'attaque
(authentification, autorisation, jetons machine, surfaces publiques,
SSRF, webhooks, XSS, CSRF, uploads, LaTeX, IA/RAG, rate limiting,
journaux, supply chain, sauvegardes, cryptographie), un mapping OWASP
ASVS 4.0.3 et une liste priorisée de risques résiduels. La checklist
d'audit sécurité qui l'a produit a été vérifiée le 2026-12-16
(`49c9f5c`). Le red team prompt injection est rejoué en CI sur corpus
synthétique ([PROMPT_INJECTION_REDTEAM.md](../PROMPT_INJECTION_REDTEAM.md),
rapport daté 2026-12-18), avec ses limites écrites : pas d'évaluation
avec modèles réels.

Risques résiduels principaux, repris du modèle de menace et de l'état
du 2026-12-18, sans les adoucir :

| Risque | État | Traitement ou écart |
| --- | --- | --- |
| Mainteneur solo (indisponibilité, erreur, départ) | Structurel | Mitigé par MIT, données chez le client, export/migration ; pas de suppléant, pas d'astreinte |
| MFA admin non activé sur l'instance personnelle | Mécanisme livré et prouvé sur Keycloak isolé, activation = décision opérateur | À activer et prouver ; chez le client, activation documentée ([MFA_PKCE.md](../MFA_PKCE.md)) |
| Releases et images non signées | SBOM CycloneDX reproductibles présents | Signature (Sigstore keyless ou clé longue) : décision en attente, voir [SUPPLY_CHAIN.md](../SUPPLY_CHAIN.md) |
| CSP avec `unsafe-inline` et allowances CDN | Connu, tracé | Durcissement à faire ; un XSS stocké ne serait pas contenu par la CSP actuelle |
| Parseurs et fetchers dans le processus applicatif | Connu, tracé | Isolation à renforcer (yt-dlp, PDF, transcription) |
| Prompt injection vers un agent en écriture | Inhérent aux agents | Scopes étroits, approbations humaines, budgets, journal ; risque résiduel documenté, jamais nul |
| Jetons machine longue durée | Expiration, révocation, scopes par workspace | Durées par défaut à raccourcir, pas de liaison IP |
| Audit et alertes partiels | Journal agent par clé exportable et chaîné livré 2026-12-18 | Alertes et journal applicatif complet : partiels |
| Sauvegarde client non testée chez le client | Drill rejouable fourni | Preuve à produire chez chaque client, pas transférable depuis l'instance du mainteneur |
| Pas de revue externe indépendante | Aucun audit tiers à ce jour | Audit à blanc : section 9 |

Écarts d'analyse au sens ISO : pas de méthode de cotation formelle
(vraisemblance x impact chiffrés), pas de registre de risques tenu
dans le temps avec propriétaires et dates de revue, pas de critères
d'acceptation du risque écrits, pas de déclaration d'applicabilité
reliant chaque contrôle de l'annexe A à un risque ou à une exclusion
justifiée. Le modèle de menace est une bonne base technique ; ce
n'est pas encore le processus de gestion des risques d'un SMSI.

## 5. Continuité d'activité

Ce qui existe :

- **Reprise technique** : sauvegardes quotidiennes, copie chiffrée hors
  hôte et restauration isolée prouvées chez le mainteneur le
  2026-12-17 ([BACKUPS.md](../BACKUPS.md), [CONFORMITE.md](CONFORMITE.md)) ;
  drill de restauration rejouable (`scripts/restore-drill.sh`) et
  garde CI associée.
- **Reversibilité** : export utilisateur en formats ouverts sans
  secrets, procédure de sortie par offre
  ([SORTIE-EXPORT.md](SORTIE-EXPORT.md)), migration d'instance complète
  export/inspect/import vérifiée le 2026-12-18
  ([INSTANCE_MIGRATION.md](../INSTANCE_MIGRATION.md)).
- **Mises à jour et retour arrière** : installation idempotente,
  upgrade avec sauvegarde préalable, health gate et rollback
  ([IAC_EXPLOITATION.md](../IAC_EXPLOITATION.md),
  [VERSIONS_SUPPORT.md](../VERSIONS_SUPPORT.md)).
- **Supervision chez le client** : health/readiness publics sans
  détail, métriques protégées par jeton, bundle diagnostic expurgé
  ([SUPERVISION.md](../SUPERVISION.md)). Les alertes vont aux outils du
  client ; elles ne créent pas d'astreinte du mainteneur.
- **Continuité sans le mainteneur** : licence MIT, instance et données
  chez le client, documentation d'installation et d'exploitation
  rejouable. C'est la réponse honnête au risque de personne unique.

Ce qui n'existe pas, et ne doit pas être promis : aucun RTO/RPO
contractuel, aucun plan de continuité formalisé et exercé (scénarios,
rôles, communication de crise), aucun site de secours, aucune
astreinte nuit/week-end, aucune pénalité de disponibilité. Les cibles
de réponse publiées sont best effort en heures ouvrées Europe/Paris.
Un client qui a besoin d'engagements chiffrés doit les écrire au
contrat, avec le prix et les moyens correspondants, ou héberger et
exploiter lui-même avec ses propres engagements internes.

## 6. Sauvegardes testées

État prouvé, avec dates, chez le mainteneur uniquement :

- Sauvegarde quotidienne horodatée (base Alcove, base Keycloak,
  fichiers, configuration) avec sommes de contrôle et vérification
  `pg_restore --list` à la création ; état mesuré le 2026-12-16 dans
  [BACKUPS.md](../BACKUPS.md), y compris ses défauts d'alors
  (rétention cassée, copie hors hôte incomplète), écrits noir sur
  blanc plutôt que gommés.
- Première restauration isolée sur un vrai backup prouvée le
  2026-12-17, après un échec initial corrigé et gardé par un test CI.
- Copie chiffrée hors hôte et extraction/restauration prouvées le
  2026-12-17 ([CONFORMITE.md](CONFORMITE.md)).
- Outillage client : `scripts/restore-drill.sh` (restauration dans un
  PostgreSQL jetable isolé, checksums, comptages, révision de schéma,
  orphelins), timers systemd fournis, rétention en dry-run par défaut.

Limites : ces preuves valent pour l'instance du mainteneur, pas pour
une instance client. Chez le client, la sauvegarde n'est prouvée que
lorsque son drill a tourné chez lui, sur ses sauvegardes, avec un
rapport daté. La fréquence de drill, la rétention, le chiffrement et
le stockage hors site sont des décisions d'exploitation du client,
documentées mais pas imposables en self-managed. Un backup jamais
restauré n'est pas une preuve, et ce document ne le présentera jamais
comme tel.

## 7. Rapprochement ISO/IEC 27001:2022

Lecture par clauses du corps de la norme (4 à 10), puis par thèmes de
l'annexe A. États utilisés : « aligné » (l'architecture et les
fonctions vont dans le bon sens), « prêt à prouver » (le code ou le
document existe, la preuve terrain est incomplète), « partiel »,
« absent ». Aucun état ne vaut conformité à la clause.

| Clause | État | Preuve datée | Écart principal |
| --- | --- | --- | --- |
| 4. Contexte, périmètre, parties intéressées | Partiel | Modèle en trois offres et responsabilité partagée écrits (ce document, trust pack 2026-12-17) | Pas de périmètre SMSI approuvé, pas d'analyse formalisée des exigences des parties intéressées |
| 5. Leadership et politique | Partiel | [SECURITY.md](../../SECURITY.md) publié, cibles best effort assumées | Pas de politique SMSI signée, pas de rôles SMSI distincts (mainteneur solo), pas de revue de direction |
| 6. Planification et risques | Partiel | Modèle de menace STRIDE/ASVS vérifié 2026-12-16, risques résiduels priorisés | Pas de cotation formelle, pas de registre tenu, pas de déclaration d'applicabilité, objectifs peu mesurables |
| 7. Support (ressources, compétences, documentation) | Partiel | Documentation versionnée et datée dans le dépôt, guides opérateur | Pas de plan de formation/sensibilisation, gestion documentaire informelle, compétences = une personne |
| 8. Fonctionnement | Aligné, base | CI (tests, gitleaks, Trivy, audits de dépendances ; CodeQL en analyse), changements par PR, playbook IaC 2026-12-18, procédure incident | Pas de gestion du changement formalisée hors dépôt, fournisseurs suivis en brouillon, signatures de release absentes |
| 9. Évaluation des performances | Partiel | Supervision livrable 2026-12-18, scans CI, journal sécurité daté | Pas d'audit interne, pas d'indicateurs SMSI, pas de revue de direction |
| 10. Amélioration | Partiel | Issues tracées, journal sécurité sans correctif silencieux, post-mortems dans les docs datées | Pas de processus formel de non-conformité et d'action corrective |

Thèmes de l'annexe A, en résumé honnête :

| Thème | Ce qui existe | Ce qui manque |
| --- | --- | --- |
| 5. Organisationnel | Politiques écrites (section 3), procédure incident, versions supportées datées, sous-traitants types, continuité par reversibilité, journal agent chaîné | Politique SMSI, classification des informations, revue des accès formalisée, exercices d'incident, exigences fournisseurs contractualisées |
| 6. Personnel | Responsabilités écrites par offre, accès d'infogérance révocable et journalisé | Tout le reste est sans objet ou absent à une personne : sélection, formation, sensibilisation, processus disciplinaire, télétravail formalisé |
| 7. Physique | Périmètre physique chez le client par construction ; instance du mainteneur hors offre commerciale | Aucune preuve physique à fournir par le mainteneur ; à documenter côté client |
| 8. Technologique | Keycloak OIDC, PKCE S256 + nonce, MFA TOTP imposable aux admins, SSO OIDC/LDAP testés 2026-12-18, moindre privilège MCP/API (scopes, expiration, révocation, approbations humaines, budgets, journal exportable), non-root, rootfs lecture seule, réseaux internes, anti-SSRF, LaTeX sandboxé, sauvegardes et drill, SBOM, scans CI, effacement documenté | Signatures de release/images, MFA activé partout, CSP durcie, isolation des parseurs, DLP, filtrage web, journalisation et alertes complètes, revue externe |

## 8. Rapprochement ANSSI (hygiène informatique)

Le guide d'hygiène informatique de l'ANSSI est un socle de bonnes
pratiques, pas une certification. Rapprochement par ses thèmes, avec
la même honnêteté : ce qui relève du produit, ce qui relève de
l'exploitant de l'instance.

| Thème ANSSI | Produit Alcove | Reste à l'exploitant / écart |
| --- | --- | --- |
| Connaître son système d'information | SBOM CycloneDX reproductibles, inventaire d'images, versions et build visibles dans l'app | Inventaire de l'infrastructure du client, cartographie de son SI |
| Authentifier et contrôler les accès | OIDC/Keycloak, invitation-only, MFA TOTP, PKCE, rôles par workspace, clés machine scopées et révocables | Activation MFA, politique de mots de passe de l'annuaire, revue des comptes |
| Sécuriser les postes et les serveurs | Conteneurs non-root, rootfs lecture seule, capacités réduites, réseaux internes, durcissement documenté | Durcissement de l'hôte, chiffrement disque, antivirus/EDR du client |
| Sécuriser le réseau | Anti-SSRF, webhooks signés, surfaces publiques bornées, démo lecture seule isolée | Segmentation, pare-feu, TLS et reverse proxy du client |
| Administrer en sécurité | Accès d'infogérance révocable et journalisé, playbook d'exploitation rejouable | Comptes d'administration dédiés, bastion, journalisation d'administration du client |
| Gérer le nomadisme | Client desktop léger non signé, assumé par décision ; accès web standard | Politique d'appareils du client ; signature desktop non financée à ce jour |
| Maintenir à jour | Versions supportées datées, journal sécurité, upgrade avec rollback, audits de dépendances et Trivy en CI | Application effective des mises à jour chez le client, délais contractuels éventuels |
| Superviser, auditer, réagir | Health/métriques/diagnostic chez le client, journal agent chaîné, procédure incident, red team prompt injection en CI | SOC/supervision du client, exercice d'incident, audit externe |
| Sensibiliser | Documentation opérateur et utilisateur dans le dépôt | Formation et sensibilisation des utilisateurs : absentes, à construire avec les premiers clients |
| Sauvegarder et restaurer | Scripts, drill isolé rejouable, preuves datées chez le mainteneur | Planification, hors-site et drill chez chaque client |

Aucune ligne de ce tableau ne vaut qualification ANSSI, visa de
sécurité ou conformité à un référentiel ANSSI. Si un client exige une
qualification précise, c'est un chantier séparé, chiffré, dans le
périmètre du référentiel concerné, pas une extension de ce document.

## 9. Audit à blanc avant certification éventuelle

Un audit à blanc (pré-audit par un auditeur indépendant, sans valeur
de certification) n'a de sens que si les préconditions sont réunies :

1. **Déclencheur économique** : au moins un client ou un appel d'offres
   qui exige ou valorise explicitement la certification, et un budget
   couvrant audit, écarts et surveillance annuelle.
2. **Périmètre stable** : offres, rôles et responsabilité partagée
   figés par écrit ; savoir si le périmètre certifié serait
   l'organisation du mainteneur, une offre d'infogérance, ou autre
   chose. Sans périmètre, pas d'audit.
3. **Preuves transférables** : installation sur VM vierge par un tiers
   en temps mesuré, restauration testée chez un client, export/sortie
   chronométré, MFA activé et prouvé sur instance réelle.
4. **Écarts P0 fermés ou planifiés** : signatures de release, MFA,
   CSP, registre de risques tenu, déclaration d'applicabilité en
   brouillon, politique SMSI signée, au moins un exercice d'incident
   et un audit interne (même externe sous-traité) réalisés.

Déroulé attendu de l'audit à blanc : revue documentaire de ce dossier
et du trust pack, entretiens, échantillonnage de preuves (CI, journaux,
drills, changements), visite du périmètre retenu, rapport d'écarts
classés majeur/mineur avec effort estimé. Livrable utile : une liste
d'écarts chiffrée et un go/no-go argumenté, pas un badge.

Critères de non-lancement, à respecter même sous pression commerciale :
pas de certification promise à un client avant l'audit à blanc, pas de
date de certification annoncée, pas de wording « en cours de
certification » sans contrat d'audit signé, pas de périmètre flou
couvrant des instances clientes que le mainteneur ne contrôle pas.

## 10. Écarts prioritaires et revue

Avant même l'audit à blanc, dans l'ordre :

1. Activer et prouver le MFA admin sur l'instance personnelle, puis
   documenter la preuve datée.
2. Décider et livrer la signature des releases/images (ou écrire
   pourquoi non, durablement).
3. Tenir un registre de risques daté, revu trimestriellement, relié au
   modèle de menace ; brouillon de déclaration d'applicabilité.
4. Exercice d'incident simulé, compte rendu daté, actions correctives.
5. Preuves chez un tiers : installation VM vierge chronométrée,
   restauration et sortie chronométrées.
6. Politique de sécurité signée, objectifs mesurables, revue annuelle
   écrite même à une personne.
7. Durcissements tracés : CSP, isolation des parseurs, durées de
   jetons, alertes.

Revue de ce document : à chaque release qui change un fait cité, au
minimum trimestriellement pendant la phase pilotes, et immédiatement
après tout incident réel. Propriétaire : le mainteneur. Toute reprise
hors de ce dossier (devis, réponse à un DSI/RSSI, page commerciale)
doit garder la date, le périmètre et les limites, et ne jamais
transformer « aligné » en « conforme » ni « prêt à prouver » en
« certifié ».

## Sources de travail

- ISO/IEC 27001:2022, structure des clauses et thèmes de l'annexe A
  (lecture de travail, texte normatif non reproduit) :
  https://www.iso.org/standard/27001
- ANSSI, guide d'hygiène informatique :
  https://cyber.gouv.fr/publications/guide-dhygiene-informatique
- ANSSI, qualification de produits et services, référentiels :
  https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/comprendre-levaluation-de-securite/qualification-de-produit-et-services/referentiels-qualification/
- État daté et preuves internes : [CONFORMITE.md](CONFORMITE.md),
  [THREAT_MODEL.md](../THREAT_MODEL.md), [BACKUPS.md](../BACKUPS.md),
  [SUPPLY_CHAIN.md](../SUPPLY_CHAIN.md)
