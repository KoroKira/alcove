# Alcove : état de conformité, page honnête

Date d'état : 2026-12-17. État produit de référence : `main` à `545900f`.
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
| Modèle de déploiement | Aligné | Self-host Docker documenté ([SETUP.md](../../SETUP.md)), licence MIT, démo lecture seule isolée | Installation reproductible sur VM vierge par un tiers, en temps mesuré : pas encore prouvée |
| Données chez le client | Aligné | Instance, comptes, sauvegardes et clés IA chez le client dans les trois offres | Dépend des choix du client (hébergeur, fournisseur IA) ; voir [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md) |
| Export et sortie | Aligné | Export ZIP versionné en formats ouverts, sans secrets, restore avec dry-run ; voir [EXPORT.md](../EXPORT.md) et [SORTIE-EXPORT.md](SORTIE-EXPORT.md) | Migration d'instance complète (comptes, rôles, partages, configuration, Keycloak) : manquante |
| Agents MCP au moindre privilège | Aligné | 11 outils MCP, écriture opt-in, aucun outil de suppression, clés scopées par workspace, expiration et révocation, verrous optimistes, versions conservées ; voir [MCP.md](../MCP.md) | Approbations humaines des écritures, budgets par clé, journal agent exportable : manquants |
| Audit des actions agent | Prêt à prouver | Audit transactionnel présent | Couverture partielle ; pas encore de journal utilisateur par agent, d'anti-altération ni d'alertes |
| Prompt injection | Partiel | Corpus synthétique rejoué en CI (job bloquant `prompt-injection-redteam` + rejeu PostgreSQL), marquage systématique `content_trust: untrusted`, limites écrites dans [PROMPT_INJECTION_REDTEAM.md](../PROMPT_INJECTION_REDTEAM.md) | Pas d'évaluation avec modèles réels ; un agent en écriture dans son budget/workspace reste un risque résiduel documenté |
| Identité et accès | Aligné, base | Keycloak OIDC, invitation-only, un pad = un workspace strict | PKCE S256 + nonce du login web livrés et prouvés sur Keycloak isolé ; MFA TOTP activable et imposable aux admins livré (config + script + doc), activation sur une instance = décision opérateur, pas encore faite sur l'instance personnelle ; SSO entreprise OIDC fédéré et LDAP lecture seule documentés et testés de bout en bout le 2026-12-18 (guide + script idempotent + preuve rejouable, docs/SSO_ENTREPRISE.md) ; SAML/SCIM hérités de Keycloak mais non documentés ni testés comme promesse Alcove, Entra/Okta/AD réels à valider chez le premier client |
| Sécurité runtime | Aligné | Non-root, rootfs lecture seule, cap_drop, réseaux internes, anti-SSRF, LaTeX sandboxé ; [modèle de menace](../THREAT_MODEL.md), [durcissement](../SECURITY_HARDENING.md) | Revue externe indépendante : non réalisée |
| Sauvegardes et restauration | Aligné chez le mainteneur | Sauvegardes quotidiennes, copie chiffrée hors hôte, extraction et restauration prouvées le 2026-12-17 ; voir [BACKUPS.md](../BACKUPS.md) | À transformer en procédure client rejouable et testée chez chaque client |
| Supply chain | Prêt à prouver | CI avec gitleaks, Trivy, audits de dépendances, CodeQL | SBOM par release, signature d'images et provenance de build : manquants |
| Vulnérabilités | Aligné, base | [SECURITY.md](../../SECURITY.md) : signalement privé, accusé cible 3 jours ouvrés, triage 7 jours, correction best effort, aucune date promise | Ce sont des cibles best effort d'un mainteneur solo, pas un SLA contractuel |
| RGPD | Prêt à prouver | Ce trust pack : DPA type art. 28, registre modèle, aide AIPD, runbooks droits/violation, matrice de conservation | Brouillons non relus par un juriste/DPO ; effacement de bout en bout (versions, embeddings, logs, backups) à prouver par test |
| AI Act art. 50 | Prêt à prouver | [AI-ACT-ART50.md](AI-ACT-ART50.md) : transparence, provenance, fiche système, registre modèles/connecteurs, usages interdits | Mention IA + provenance des réponses chat livrées dans le produit (2026-12-18, #255) ; marquage machine et provenance des autres sorties générées (résumés, cartes, digest, agents) : à formaliser |
| AI Act haut risque | Exclu par défaut | Alcove générique n'est pas haut risque en soi ; usages haut risque exclus contractuellement sauf dossier complet | L'usage client peut basculer (RH, éducation, crédit, biométrie, émotions) ; voir usages interdits |
| CRA | À qualifier | Lecture de travail et chantiers identifiés (SBOM, releases signées, divulgation coordonnée) | Qualification fabricant/steward/hors champ selon la tarification réelle : point juridique numéro un, non tranché |
| Data Act / réversibilité | Aligné en self-managed | Export ouvert et procédure de sortie documentés | En infogérance, qualification en service de traitement de données et clauses de switching : à valider juridiquement |
| Accessibilité | Prêt à prouver | Axe WCAG en CI, navigation clavier, session VoiceOver iPhone réelle ; voir [ACCESSIBILITY.md](../ACCESSIBILITY.md) | Déclaration RGAA/EN 301 549 et audit desktop : à prouver |
| Internationalisation | Aligné, finitions | fr/en/de/es/zh-CN | Relecture native es/zh en cours |
| Desktop | Prêt à prouver | Build Tauri, login débloqué en fenêtre complète | Non signé par décision ; test sur OS réel du client restant |

## Ce qui doit arriver avant de durcir le vocabulaire

1. Note de qualification juridique des trois offres par un juriste/DPO
   externe (RGPD, AI Act, CRA, Data Act) et validation du wording commercial.
2. Preuves transférables chez un client : installation VM vierge chronométrée,
   restauration testée chez le client, export/sortie chronométré.
3. Gouvernance agent complète : approbations humaines, journal par clé,
   budgets, red team prompt injection en CI.
4. SBOM et releases/images signées ; MFA admin activé et prouvé sur instance client (mécanisme livré, preuve isolée faite).
5. Effacement compte et données de bout en bout, testé, bornes écrites.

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
