# Alcove : état de conformité, page honnête

Date d'état : 2026-12-18. État produit de référence : `main` à `dc494ad`
(avant ce lot de resynchronisation documentaire).
Statut : brouillon à faire relire par un juriste/DPO. Cette page décrit un
état daté et ses limites ; elle ne promet ni conformité ni certification.

## Ce qu'Alcove n'est pas

- Pas un SaaS public : aucun compte client sur l'infrastructure du
  mainteneur. Les offres sont le self-managed gratuit (MIT), l'installation
  clé en main chez le client et l'infogérance sur l'infrastructure du client.
- Pas « conforme RGPD / AI Act / CRA » : aucune de ces conformités n'est
  revendiquée à ce jour. Le dossier de preuves est en cours, et cette page
  en est l'état daté.
- Pas SecNumCloud, pas HDS, pas ISO 27001, pas NIS2 : aucune qualification
  ou certification de ce type n'a été obtenue pour Alcove. Héberger Alcove
  chez un hébergeur qualifié SecNumCloud ne rendrait pas Alcove qualifié ;
  la qualification vise l'offre cloud du prestataire, pas le logiciel
  auto-hébergé.
  L'alignement ISO 27001 / ANSSI documenté, ses écarts et l'audit à blanc
  préalable sont dans [ALIGNEMENT-ISO-ANSSI.md](ALIGNEMENT-ISO-ANSSI.md).
- Pas un hébergement de données de santé ou de données sensibles réglementées
  sans cadre adapté et écrit.
- Pas une astreinte 24/7 : support en heures ouvrées Europe/Paris, selon le
  contrat.

## Vocabulaire

Aligné : l'architecture va dans le bon sens. Prêt à prouver : code ou
document présent, preuve terrain ou dossier incomplet. Conforme : obligation
précise, mesures appliquées, preuves datées. Certifié/qualifié : seulement
après évaluation par l'organisme compétent, dans un périmètre écrit.
Définitions complètes dans [README.md](README.md).

## État par domaine au 2026-12-18

| Domaine | État | Preuve disponible | Limite ou chantier |
| --- | --- | --- | --- |
| Modèle de déploiement | Aligné | Self-host Docker documenté ([SETUP.md](../../SETUP.md)), licence MIT, démo lecture seule isolée ; installation reproductible en une commande prouvée en drill isolé ([INSTALL_CLIENT.md](../INSTALL_CLIENT.md)) | Drill par un tiers sur VM vierge, en temps mesuré, avec ACME et SMTP réels : pas encore prouvé |
| Données chez le client | Aligné | Instance, comptes, sauvegardes et clés IA chez le client dans les trois offres | Dépend des choix du client (hébergeur, fournisseur IA) ; voir [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md) |
| Export et sortie | Aligné | Export ZIP versionné en formats ouverts, sans secrets, restore avec dry-run ([EXPORT.md](../EXPORT.md), [SORTIE-EXPORT.md](SORTIE-EXPORT.md)) ; migration d'instance complète livrée et vérifiée le 2026-12-18 : bundle avec bases Alcove et Keycloak (comptes, rôles, partages, configuration), manifeste versionné et pertes explicites ([INSTANCE_MIGRATION.md](../INSTANCE_MIGRATION.md)) | Le bundle de migration contient secrets et hashes : à protéger comme l'instance ; Redis, modèles Ollama et certificats/DNS ne migrent pas ; test de sortie chronométré chez un client pilote restant |
| Agents MCP au moindre privilège | Aligné | 11 outils MCP, écriture opt-in, aucun outil de suppression, clés scopées par workspace, expiration et révocation, verrous optimistes, versions conservées ; approbations humaines opt-in par clé MCP/token API (mode proposition, aperçu avant/après, #260), budgets quotidiens par clé avec alertes à 80 % et 100 % (#262), journal par clé exportable (#261), délégation sous mandat borné et expirant (#275), écritures idempotentes (#264) ; voir [MCP.md](../MCP.md) et [API.md](../API.md) | Approbations désactivées par défaut et lectures immédiates ; sans plafond configuré, une clé reste illimitée ; `pads:share` incompatible avec le mode proposition ; délégation intra-instance et intra-compte uniquement |
| Audit des actions agent | Prêt à prouver | Journal par clé/token exportable en JSON/CSV, entrées chaînées par empreinte SHA-256, révocation de clé à effet immédiat (#261) | Le chaînage détecte une altération si un export est conservé hors instance ; ce n'est pas une signature ; ni arguments d'outil, ni contenu, ni secret dans le journal ; alertes de sécurité générales et journal applicatif complet : partiels (seules les alertes budget 80 %/100 % sont livrées) |
| Prompt injection | Partiel | Corpus synthétique rejoué en CI (job bloquant `prompt-injection-redteam` + rejeu PostgreSQL), marquage systématique `content_trust: untrusted`, limites écrites dans [PROMPT_INJECTION_REDTEAM.md](../PROMPT_INJECTION_REDTEAM.md) | Pas d'évaluation avec modèles réels ; un agent en écriture dans son budget/workspace reste un risque résiduel documenté |
| Identité et accès | Aligné, base | Keycloak OIDC, invitation-only, un pad = un workspace strict | PKCE S256 + nonce du login web livrés et prouvés sur Keycloak isolé ; MFA TOTP activable et imposable aux admins livré (config + script + doc), activation sur une instance = décision opérateur, pas encore faite sur l'instance personnelle ; SSO entreprise OIDC fédéré et LDAP lecture seule documentés et testés de bout en bout le 2026-12-18 (guide + script idempotent + preuve rejouable, docs/SSO_ENTREPRISE.md) ; SAML/SCIM hérités de Keycloak mais non documentés ni testés comme promesse Alcove, Entra/Okta/AD réels à valider chez le premier client |
| Sécurité runtime | Aligné | Non-root, rootfs lecture seule, cap_drop, réseaux internes, anti-SSRF, LaTeX sandboxé ; [modèle de menace](../THREAT_MODEL.md), [durcissement](../SECURITY_HARDENING.md) | Revue externe indépendante : non réalisée |
| Sauvegardes et restauration | Aligné chez le mainteneur | Sauvegardes quotidiennes, copie chiffrée hors hôte, extraction et restauration prouvées le 2026-12-17 ; voir [BACKUPS.md](../BACKUPS.md) | À transformer en procédure client rejouable et testée chez chaque client |
| Supply chain | Prêt à prouver | CI avec gitleaks, Trivy, audits de dépendances, CodeQL ; SBOM CycloneDX reproductibles et `security.txt` (RFC 9116) livrés ([SUPPLY_CHAIN.md](../SUPPLY_CHAIN.md)) | Signatures de release et d'images et provenance de build : manquantes, choix Sigstore keyless ou clé longue en attente de décision |
| Vulnérabilités | Aligné, base | [SECURITY.md](../../SECURITY.md) : signalement privé, accusé cible 3 jours ouvrés, triage 7 jours, correction best effort, aucune date promise | Ce sont des cibles best effort d'un mainteneur solo, pas un SLA contractuel |
| RGPD | Prêt à prouver | Ce trust pack : DPA type art. 28, registre modèle, aide AIPD, runbooks droits/violation, matrice de conservation ; effacement de compte libre-service livré et prouvé par test automatisé, bornes backups/logs écrites (#259, [ACCOUNT_ERASURE.md](../ACCOUNT_ERASURE.md)) | Brouillons non relus par un juriste/DPO ; sur chaque instance cliente, client admin Keycloak configuré et rotation des sauvegardes active restent à prouver ; l'effacement dans les sauvegardes déjà prises reste différé jusqu'à expiration |
| AI Act art. 50 | Prêt à prouver | [AI-ACT-ART50.md](AI-ACT-ART50.md) : transparence, provenance, fiche système, registre modèles/connecteurs, usages interdits ; mention IA et provenance livrées pour le chat et les autres sorties générées (cartes, quiz, suggestions, résumés, digests, rapport de recherche), pads créés par un agent marqués, relecture humaine traçable (2026-12-18, #255) | Marquage lisible par machine au sens strict, identité de l'agent au-delà du canal de création, relecture « corrigée » distincte de « relue » et rétro-marquage des contenus antérieurs : à formaliser ; état partiel |
| AI Act haut risque | Exclu par défaut | Alcove générique n'est pas haut risque en soi ; usages haut risque exclus contractuellement sauf dossier complet | L'usage client peut basculer (RH, éducation, crédit, biométrie, émotions) ; voir usages interdits |
| CRA | À qualifier | Lecture de travail et chantiers identifiés (SBOM, releases signées, divulgation coordonnée) | Qualification fabricant/steward/hors champ selon la tarification réelle : point juridique numéro un, non tranché |
| Data Act / réversibilité | Aligné en self-managed | Export ouvert et procédure de sortie documentés | En infogérance, qualification en service de traitement de données et clauses de switching : à valider juridiquement |
| Accessibilité | Prêt à prouver | Axe WCAG en CI, navigation clavier, session VoiceOver iPhone réelle ; voir [ACCESSIBILITY.md](../ACCESSIBILITY.md) | Déclaration RGAA/EN 301 549 et audit desktop : à prouver |
| Internationalisation | Aligné, finitions | fr/en/de/es/zh-CN | Relecture native es/zh en cours |
| Desktop | Prêt à prouver | Build Tauri, login débloqué en fenêtre complète | Non signé par décision ; test sur OS réel du client restant |
| Supervision et diagnostic | Prêt à prouver | Endpoints health/readiness publics sans détail, métriques Prometheus protégées par jeton ou session admin, bundle diagnostic expurgé et fail-closed, chez le client (#270, [SUPERVISION.md](../SUPERVISION.md)) | Aucune remontée vers le mainteneur et pas d'astreinte : les alertes vont aux outils et personnes du client ; âge de sauvegarde et expiration de certificat seulement si l'opérateur configure les montages prévus |

## Ce qui doit arriver avant de durcir le vocabulaire

1. Note de qualification juridique des trois offres par un juriste/DPO
   externe (RGPD, AI Act, CRA, Data Act) et validation du wording commercial.
2. Preuves transférables chez un client : installation VM vierge par un tiers
   chronométrée avec ACME/SMTP réels (drill isolé déjà prouvé), restauration
   testée chez le client, export/sortie chronométré.
3. Gouvernance agent activée et prouvée chez le client : les mécanismes
   (approbations, journal par clé, budgets, délégation, idempotence, red team
   prompt injection en CI) sont livrés, mais approbations et budgets sont
   opt-in et le red team ne fait pas intervenir de modèle réel.
4. Releases/images signées (SBOM CycloneDX déjà livrés, choix de signature en
   attente) ; MFA admin activé et prouvé sur instance client (mécanisme
   livré, preuve isolée faite).
5. Effacement compte prouvé par test et bornes écrites ; reste la preuve par
   instance cliente (Keycloak admin configuré, rotation des sauvegardes
   active).

Chaque ligne du tableau ne pourra passer à « conforme » que pour une
obligation précise, avec mesures appliquées et preuves datées, ou à
« certifié/qualifié » qu'après évaluation par l'organisme compétent.

## Sources officielles de travail

Lecture de travail du 2026-12-17, pas un conseil juridique définitif :

- AI Act, transparence art. 50 :
  https://digital-strategy.ec.europa.eu/en/policies/guidelines-ai-transparency-obligations
- AI Act, calendrier d'application :
  https://digital-strategy.ec.europa.eu/en/policies/enforcement-ai-act
- CRA, résumé et rôles :
  https://digital-strategy.ec.europa.eu/en/policies/cra-summary
- Data Act, Commission européenne :
  https://commission.europa.eu/news-and-media/news/data-act-enters-force-what-it-means-you-2024-01-11_en
- CNIL, identifier son rôle responsable/sous-traitant :
  https://www.cnil.fr/fr/rgpd-comment-bien-identifier-son-role
- CNIL, gérer la sous-traitance :
  https://www.cnil.fr/fr/securite-gerer-la-sous-traitance
- Accessibilité numérique, obligations et déclaration :
  https://accessibilite.numerique.gouv.fr/obligations/mentions-et-pages-obligatoires/
- ANSSI, qualification et référentiels :
  https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/comprendre-levaluation-de-securite/qualification-de-produit-et-services/referentiels-qualification/
