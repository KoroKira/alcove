# Trust pack Alcove v1

Statut : brouillon de travail, daté du 2026-12-18, à faire relire par un
juriste en droit du numérique et/ou un DPO avant tout usage contractuel ou
commercial. Aucun document de ce dossier ne constitue un avis juridique, une
garantie, une certification ou une promesse de conformité.

État produit de référence pour cette version : `main` à `dc494ad`
(2026-12-18, avant ce lot de resynchronisation documentaire). Les affirmations factuelles doivent être revérifiées à chaque
release concernée, puis la date et le commit de référence mis à jour.

## Le modèle, sans ambiguïté

Alcove est un workspace visuel open source (licence MIT), auto-hébergeable et
conçu pour travailler avec des agents IA sous le contrôle de l'organisation
qui l'exploite.

- **Jamais de SaaS public** : aucun compte client n'est créé sur
  l'infrastructure du mainteneur. L'instance du mainteneur est personnelle,
  avec une démo publique en lecture seule et des invitations ; ce n'est pas
  l'offre commerciale hébergée.
- **Self-managed** : le client installe et exploite Alcove sur son
  infrastructure, gratuitement, sous licence MIT.
- **Installation clé en main** : installation, configuration, migration et
  formation réalisées sur l'infrastructure du client ou chez l'hébergeur
  choisi par le client.
- **Infogérance** : exploitation d'une instance qui reste sur
  l'infrastructure du client, avec des accès techniques révocables et
  journalisés, retirés en fin de contrat.

Dans les trois cas, le client garde la propriété de son infrastructure, de
ses comptes, de ses sauvegardes et de ses clés (y compris ses clés de
fournisseur IA, s'il en choisit un).

## Vocabulaire obligatoire

Ces quatre mots ne sont pas interchangeables, dans ce dossier comme dans
toute communication Alcove :

| Terme | Sens |
| --- | --- |
| Aligné | L'architecture et les fonctions vont dans le bon sens. |
| Prêt à prouver | Le code ou le document existe ; la preuve terrain ou le dossier est incomplet. |
| Conforme | Une obligation précise est identifiée, les mesures sont appliquées et les preuves sont datées. |
| Certifié / qualifié | Seulement après évaluation par l'organisme compétent, dans un périmètre écrit. |

Tant que les preuves ne sont pas là, ne jamais écrire « conforme RGPD »,
« conforme AI Act », « conforme CRA », « certifié Europe », « SecNumCloud »
ou « NIS2 compliant » à propos d'Alcove. Formulations défendables :
« conçu pour l'auto-hébergement dans l'UE », « agents au moindre
privilège », « export complet testé », « dossier de preuves en cours, état
daté ».

## Contenu du dossier

| Document | À quoi il sert |
| --- | --- |
| [CONFORMITE.md](CONFORMITE.md) | Page conformité honnête et datée : état par domaine, preuves, limites, chantiers. |
| [SORTIE-EXPORT.md](SORTIE-EXPORT.md) | Matrice export/sortie et réversibilité : ce qui sort, ce qui ne sort pas, procédure de sortie par offre. |
| [SOUS-TRAITANTS.md](SOUS-TRAITANTS.md) | Sous-traitants types selon l'offre et registre vivant à remplir par client. |
| [RETENTION-DONNEES.md](RETENTION-DONNEES.md) | Matrice de conservation des données et bornes de l'effacement. |
| [INCIDENTS.md](INCIDENTS.md) | Procédure incident sécurité, violation de données et incident IA. |
| [DPA-TYPE.md](DPA-TYPE.md) | Brouillon d'accord de sous-traitance type (RGPD art. 28) pour installation et infogérance. |
| [RGPD-KIT.md](RGPD-KIT.md) | Kit client RGPD : registre modèle, aide AIPD, runbooks droits et violation. |
| [AI-ACT-ART50.md](AI-ACT-ART50.md) | Transparence AI Act art. 50, provenance, fiche système, registre des modèles et connecteurs, usages interdits. |
| [QUALIFICATION-JURIDIQUE.md](QUALIFICATION-JURIDIQUE.md) | Dossier prêt à remettre à un juriste/DPO : faits, rôles probables par offre (RGPD, AI Act, CRA, Data Act, NIS2), wording autorisé/interdit, questions numérotées, risques avant qualification. Brouillon, aucune conformité revendiquée. |
| [ACCESSIBILITE-RGAA.md](ACCESSIBILITE-RGAA.md) | Dossier accessibilité RGAA / EN 301 549 daté : qui est obligé par quoi, état prouvé et écarts, modèles de déclaration et schéma pluriannuel. Brouillon, aucune conformité revendiquée. |
| [ACCESSIBILITE-ACR-VPAT.md](ACCESSIBILITE-ACR-VPAT.md) | Grille ACR/VPAT critère par critère (WCAG 2.2 A/AA, EN 301 549) en brouillon d'auto-évaluation daté, pas un rapport d'audit indépendant. |
| [HEBERGEMENT-QUALIFIE.md](HEBERGEMENT-QUALIFIE.md) | Option hébergement tiers qualifié : offres SecNumCloud nommées et datées, limites écrites, aucun transfert de qualification à Alcove, contrat client-hébergeur, procédure générique non encore testée chez ces hébergeurs. |
| [ALIGNEMENT-ISO-ANSSI.md](ALIGNEMENT-ISO-ANSSI.md) | Alignement ISO 27001 / ANSSI documenté et daté : politiques, risques, continuité, sauvegardes testées, écarts et audit à blanc avant certification éventuelle. Brouillon, aucune certification ni qualification revendiquée. |
| [DECISION-A2A.md](DECISION-A2A.md) | Note de décision A2A datée : utilité pour les offres, coût solo, sécurité, délégation et traçabilité comparées à l'existant MCP ; pas de code A2A sans pilote demandeur, critères de réouverture. |

Documents existants auxquels ce dossier renvoie sans les dupliquer :
[export utilisateur](../EXPORT.md), [sauvegardes](../BACKUPS.md),
[modèle de menace](../THREAT_MODEL.md),
[durcissement](../SECURITY_HARDENING.md),
[accessibilité](../ACCESSIBILITY.md), [MCP](../MCP.md), [API](../API.md),
[politique de sécurité](../../SECURITY.md), [installation](../../SETUP.md),
[installation client](../INSTALL_CLIENT.md),
[migration d'instance](../INSTANCE_MIGRATION.md),
[supervision et diagnostic](../SUPERVISION.md),
[supply chain, SBOM et security.txt](../SUPPLY_CHAIN.md),
[effacement de compte](../ACCOUNT_ERASURE.md),
[SSO entreprise](../SSO_ENTREPRISE.md), [MFA et PKCE](../MFA_PKCE.md),
[red team prompt injection](../PROMPT_INJECTION_REDTEAM.md).
Attention : [docs/RETENTION.md](../RETENTION.md) parle de rétention disque
(images, releases, dumps), pas de conservation des données personnelles ;
c'est [RETENTION-DONNEES.md](RETENTION-DONNEES.md) qui couvre ce sujet.

## Règles d'usage

1. Toute affirmation reprise hors de ce dossier (devis, page commerciale,
   réponse à un DSI/DPO) doit garder sa date, son périmètre et ses limites.
2. Les champs entre crochets `[À COMPLÉTER]` ou `[À VÉRIFIER]` sont des
   décisions ou des vérifications restantes, pas des faits.
3. La qualification juridique des trois offres (rôles RGPD, fournisseur ou
   déployeur AI Act, fabricant ou steward CRA, service de traitement de
   données Data Act) reste à valider par un juriste/DPO externe avant la
   première vente. Ce dossier prépare cette relecture, il ne la remplace pas. Le dossier à remettre au juriste est [QUALIFICATION-JURIDIQUE.md](QUALIFICATION-JURIDIQUE.md).
4. Révision du dossier : à chaque release qui change un fait cité, et au
   minimum à chaque revue trimestrielle pendant la phase pilotes.
