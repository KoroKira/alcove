# Qualification juridique des offres Alcove : dossier pour juriste / DPO

Statut : **brouillon de travail daté du 2026-12-18, à valider par un juriste
en droit du numérique et/ou un DPO externe avant toute offre publique ou
vente.** Ce document n'est pas un avis juridique, ne constitue ni une note
de qualification, ni une garantie, ni une promesse de conformité. Il prépare
la relecture externe demandée par l'issue interne #253 : il expose les faits,
les qualifications probables, les options et les questions, pour que le
juriste tranche vite et par écrit.

État produit de référence : `main` à `dc494ad` (2026-12-18). Les faits
produit ci-dessous renvoient au trust pack daté du 2026-12-18
([README.md](README.md), [CONFORMITE.md](CONFORMITE.md)) ; ils doivent être
revérifiés à la date de la note du juriste.

Vocabulaire : aligné / prêt à prouver / conforme / certifié-qualifié sont
quatre niveaux distincts, définis dans [README.md](README.md). Aucune
formulation de ce dossier ne revendique un niveau « conforme » ou
« certifié » pour Alcove, pour quelque régime que ce soit.

## 1. Ce qui est demandé au juriste (livrable attendu)

1. Une **note écrite datée** qualifiant chaque offre de la section 3 au
   regard du RGPD, de l'AI Act, du CRA et du Data Act, et, à titre
   secondaire, de NIS2, de l'accessibilité et des règles françaises
   d'exercice (statut, assurance, formation).
2. Des **décisions écrites** explicites sur les deux points structurants :
   qualification **fabricant / steward / hors champ CRA** selon la
   tarification réelle envisagée, et qualification **fournisseur / déployeur
   AI Act** du mainteneur et du client.
3. Le **tableau des rôles par offre** validé ou corrigé (section 3).
4. Le **wording commercial** validé ou corrigé (section 5), offre par offre.
5. La liste des **points ouverts** et des conditions préalables à la première
   vente (contrats types, assurance, statut), avec ce qui peut attendre le
   premier pilote et ce qui ne le peut pas.

Tant que cette note n'existe pas, la règle interne est : aucune offre
publique, aucun prix public, aucun engagement contractuel de conformité.

## 2. Faits à qualifier

### 2.1 Le produit

Alcove est un workspace visuel open source sous licence MIT (pads typés,
kanban, Gantt, LaTeX, flashcards FSRS, capture avec provenance, agents MCP
gouvernés, assistant IA avec citations). Il s'installe en Docker sur
l'infrastructure de l'organisation qui l'exploite. Aucun modèle IA n'est
fourni : le client choisit un modèle local (par exemple Ollama sur sa
machine) ou un fournisseur tiers, avec ses propres clés et son propre
contrat fournisseur. Le mainteneur est une personne seule à ce jour ;
l'instance qu'il exploite est personnelle (démo publique en lecture seule,
invitations), ce n'est pas une offre commerciale hébergée.

Faits techniques pertinents pour la qualification, détaillés et datés dans
le trust pack : comptes sur invitation, Keycloak OIDC, cloisonnement strict
par workspace, clés agent MCP scopées, expirables et révocables, écriture
agent opt-in, aucun outil de suppression pour les agents, export complet en
formats ouverts testé, migration d'instance complète, approbations humaines
opt-in, budgets et journal par clé agent, délégation sous mandat borné,
mention d'interaction IA et provenance des sorties générées livrées dans le
produit le 2026-12-18, SBOM CycloneDX reproductibles et security.txt,
politique de support datée par version (au moins 12 mois par release stable,
voir [../VERSIONS_SUPPORT.md](../VERSIONS_SUPPORT.md)). Limites connues,
également écrites dans [CONFORMITE.md](CONFORMITE.md) : pas de revue de
sécurité externe, approbations et budgets agent opt-in (désactivés ou
illimités par défaut), chaînage du journal sans valeur de signature,
marquage lisible par machine des sorties IA à formaliser, releases et
images non signées à ce jour.

### 2.2 Les offres envisagées

Modèle non négociable, à ne pas contredire dans la qualification :

- **Jamais de SaaS public**, jamais de comptes utilisateurs sur
  l'infrastructure du mainteneur, pas de freemium hébergé, pas de prix par
  siège, pas de licence propriétaire, pas de fonctions verrouillées dans le
  gratuit.
- **Offre A, self-managed** : le client installe et exploite Alcove seul,
  gratuitement, sous licence MIT. Aucun accès du mainteneur.
- **Offre B, installation clé en main** : installation, configuration,
  migration de contenus et formation, sur l'infrastructure du client ou chez
  l'hébergeur choisi et contracté par le client. Accès temporaires, bornés.
- **Offre C, infogérance / support** : exploitation récurrente d'une
  instance qui reste chez le client, accès technique révocable et
  journalisé, retiré en fin de contrat. Le client reste propriétaire de
  l'infrastructure, des comptes, des sauvegardes et des clés. Support aux
  référents du client, en heures ouvrées ; pas d'astreinte 24/7, pas de
  pénalités de disponibilité.
- **Offre D, formation / audit** : formation des référents et utilisateurs,
  audit d'instance ou d'usages agents, sans accès durable aux données
  (accès ponctuel encadré si l'audit l'exige).
- **Offre E, migration** : reprise de contenus depuis un outil tiers
  (export, transformation, import, vérification), ponctuelle, souvent vendue
  avec l'offre B mais qualifiable séparément car elle manipule les données
  du client en masse.

Non-objectifs écrits : pas de fourniture de modèles IA, pas de haut risque
AI Act promis sans dossier complet (exclusion contractuelle et technique par
défaut), pas d'hébergement de données de santé, pas de développement sur
mesure illimité, pas de support illimité aux utilisateurs finaux.

### 2.3 Hypothèses de tarification à tester

La qualification CRA et, dans une moindre mesure, AI Act dépend de la
tarification réelle. Trois structures sont à qualifier séparément :

- **T1** : logiciel gratuit MIT pour tous ; seuls des services (B, C, D, E)
  sont facturés, au forfait ou au temps passé.
- **T2** : abonnement de support / maintenance facturé pour l'instance du
  client, sans licence logicielle distincte.
- **T3** : toute variante où l'accès au logiciel, à des mises à jour ou à
  des fonctions serait conditionné à un paiement. Écartée par le modèle
  actuel, mais à qualifier pour connaître la frontière exacte à ne pas
  franchir.

## 3. Tableau des rôles par offre (probable, à valider)

Lecture de travail du 2026-12-18, pas une qualification. « Probable » veut
dire : c'est l'hypothèse que le juriste est prié de confirmer, corriger ou
invalider, offre par offre.

| Offre | RGPD | AI Act | CRA | Data Act | NIS2 |
| --- | --- | --- | --- | --- | --- |
| A. Self-managed MIT, aucun accès mainteneur | Client responsable de traitement de son instance ; mainteneur responsable de ses seuls traitements propres (site, démo, invitations de son instance personnelle), pas sous-traitant du client | Mainteneur potentiellement fournisseur du système s'il le met sur le marché sous son nom, y compris gratuitement et en open source ; client déployeur | Probablement hors champ si le logiciel n'est réellement pas monétisé ; pas d'exemption open source générale | Probablement hors champ ; l'export ouvert est un argument produit, pas une obligation Data Act | Hors champ direct probable pour le mainteneur (taille, secteur) ; les clients régulés répercuteront leurs exigences par contrat |
| B. Installation clé en main chez le client | Client responsable ; mainteneur sous-traitant (art. 28) pour migration, paramétrage, accès temporaires ; DPA requis | Fournisseur / déployeur comme en A, sauf rebranding ou modification substantielle par le client | Zone grise : facturer l'installation ne monétise pas automatiquement le logiciel, mais fournir Alcove dans une prestation commerciale peut créer un risque fabricant ; dépend de T1/T2/T3 | Faible si prestation ponctuelle sur infrastructure client ; à confirmer | Idem A ; clauses chaîne d'approvisionnement possibles chez un client régulé |
| C. Infogérance sur infrastructure client | Client responsable ; mainteneur sous-traitant, sous-traitants ultérieurs au registre ; DPA requis | Idem B, plus assistance contractuelle (logs, provenance, incidents) envers le déployeur | Risque fabricant le plus élevé si produit, mises à jour et support sont vendus ensemble, surtout en T2 | À qualifier : service de traitement de données ou simple prestation d'exploitation sur l'infrastructure du client ? Si oui, clauses de changement de fournisseur | Idem A, avec exigences contractuelles renforcées probables (notification d'incident, mesures de sécurité) |
| D. Formation / audit | Client responsable ; mainteneur sous-traitant seulement si l'audit accède à des données personnelles, sinon hors champ pour les contenus (reste responsable de ses données de facturation et de contact) | Pas de rôle propre si aucun système n'est mis sur le marché ni déployé pour le compte du client ; à confirmer si l'audit configure des usages IA | Hors champ probable : aucun produit fourni | Hors champ probable | Hors champ direct probable |
| E. Migration de contenus | Client responsable ; mainteneur sous-traitant pendant la migration, y compris pour les copies temporaires de travail, à détruire ou restituer en fin de prestation | Pas de rôle propre, sauf si la migration active ou paramètre des fonctions IA pour le client | Hors champ probable si aucun produit n'est fourni dans la prestation ; zone grise si vendue avec B | Faible ; restitution et effacement des copies à encadrer contractuellement dans tous les cas | Hors champ direct probable |

Piège transversal, déjà interdit par défaut dans le
[DPA type](DPA-TYPE.md) : réutiliser des données client pour de l'analytics,
de l'entraînement de modèle, de la prospection ou de l'amélioration produit
ferait basculer le mainteneur en responsable ou co-responsable de traitement
pour cette partie. L'interdiction doit rester contractuelle et technique.

## 4. Analyse par régime : options et recommandation argumentée

### 4.1 RGPD (règlement (UE) 2016/679)

État : le trust pack contient déjà un [DPA type art. 28](DPA-TYPE.md), un
[kit client](RGPD-KIT.md) (registre modèle, aide AIPD, runbooks droits et
violation), une [matrice de conservation](RETENTION-DONNEES.md), un
[registre de sous-traitants types](SOUS-TRAITANTS.md) et une
[procédure incidents](INCIDENTS.md). Tous sont des brouillons non relus.

Points de qualification :

- La qualification suit les faits, pas l'intitulé du contrat (critère CNIL :
  qui décide du pourquoi et du comment). Les rôles du tableau sont donc à
  confronter aux accès réels de chaque offre, en particulier : qui choisit
  l'hébergeur, qui détient les clés de chiffrement et les sauvegardes, qui
  peut lire les contenus, qui décide des durées de conservation.
- En offre C, le mainteneur qui déciderait seul des mises à jour, des
  rétentions ou des connecteurs activés pourrait glisser vers une
  co-responsabilité sur ces traitements. Recommandation : instructions
  documentées du client pour tout changement de moyen essentiel, journal des
  accès, et clause d'interdiction de réutilisation déjà présente dans le
  DPA type.
- Le fournisseur de modèle IA tiers, quand le client en choisit un, est le
  sous-traitant (ou co-responsable selon ses conditions) du client, pas du
  mainteneur, tant que le contrat et les clés sont ceux du client. À
  confirmer, ainsi que le cas du modèle local où aucun tiers ne reçoit les
  prompts.
- Effacement : versions, embeddings, logs et sauvegardes bornent
  l'effacement immédiat. Les bornes écrites dans
  [RETENTION-DONNEES.md](RETENTION-DONNEES.md) doivent être validées comme
  défendables face à une demande d'effacement, offre par offre.
- AIPD : pas automatique pour un workspace, probable si données sensibles,
  surveillance de salariés, scoring, grande échelle ou IA innovante se
  cumulent. Le kit préremplit la partie technique ; la décision et la
  signature restent au client. Ne jamais vendre une « AIPD incluse ».

Options pour le DPA : (i) DPA type du trust pack corrigé par le juriste,
annexé à chaque contrat B/C/E ; (ii) clauses contractuelles types de la
Commission (décision d'exécution (UE) 2021/915) adaptées ; (iii) DPA du
client accepté après revue. Recommandation : (i), car il décrit les accès
réels et les limites connues, avec (iii) en repli négocié ligne à ligne.

### 4.2 AI Act (règlement (UE) 2024/1689)

Calendrier vérifié le 2026-12-18 sur les sources officielles citées en
section 9 : les obligations de transparence de l'article 50 s'appliquent
depuis le 2026-08-02 ; le délai de grâce pour le marquage des systèmes
génératifs déjà sur le marché s'est terminé en décembre 2026 ; les règles
haut risque de l'annexe III s'appliquent à partir du 2027-12-02. L'article
50 n'est donc plus un chantier « à venir » : il est applicable maintenant,
y compris aux systèmes open source, l'exclusion open source du règlement ne
couvrant pas l'article 50.

Points de qualification :

- **Fournisseur** : développer un système d'IA et le mettre sur le marché ou
  le mettre en service sous son nom, contre paiement ou gratuitement, fait
  de son auteur un fournisseur (art. 3). Alcove intègre des fonctions IA
  (assistant, résumés, flashcards générées, RAG, agents) autour d'un modèle
  tiers ou local. Hypothèse de travail : le mainteneur est fournisseur du
  système Alcove, le client est déployeur, le fournisseur du modèle reste
  fournisseur du modèle à usage général le cas échéant. Intégrer un modèle
  tiers ne fait pas automatiquement du mainteneur un fournisseur de modèle ;
  entraîner ou fine-tuner un modèle et le mettre sur le marché changerait la
  qualification, ce qui est exclu du modèle.
- Conséquences si fournisseur : information d'interaction IA (art. 50.1),
  marquage lisible par machine des contenus synthétiques (art. 50.2),
  documentation et instructions au déployeur, coopération avec les
  autorités. État produit : mention IA visible et provenance par réponse
  livrées le 2026-12-18 ([AI-ACT-ART50.md](AI-ACT-ART50.md)) ; marquage
  lisible par machine au sens strict encore à formaliser. C'est l'écart
  produit numéro un si la qualification fournisseur est confirmée.
- **Déployeur** : le client informe ses utilisateurs, encadre les usages,
  supervise, et porte les obligations de l'art. 50.3 et 50.4 quand elles
  s'appliquent à ses usages (émotions, biométrie, hypertrucages, textes
  d'intérêt public sans relecture). Ces usages sont exclus par défaut dans
  Alcove ; le contrat doit le dire et prévoir la suspension en cas d'usage
  nouveau touchant la liste d'exclusion.
- **Haut risque** : Alcove générique n'est pas haut risque en soi ; l'usage
  du déployeur peut le devenir (recrutement, éducation, crédit, biométrie).
  Options : (i) exclusion contractuelle et technique par défaut, sans
  dossier haut risque ; (ii) dossier haut risque complet pour un segment
  donné. Recommandation : (i), cohérent avec les non-objectifs ; tout usage
  haut risque client est un refus ou un projet séparé chiffré avec dossier.
- **Rebranding / modification substantielle** par un client ou un tiers :
  peut déplacer la qualification de fournisseur vers celui qui met le
  système sur le marché sous son nom ou le modifie substantiellement.
  À traiter dans la politique de marque et les contrats B/C.
- Code de pratique transparence et lignes directrices de la Commission sur
  l'article 50 (publiées en 2026) : adhésion volontaire au code ou
  démonstration de moyens équivalents. Question au juriste : l'adhésion
  est-elle proportionnée pour un mainteneur solo, et que vaut-elle comme
  preuve ?

### 4.3 CRA (règlement (UE) 2024/2847, cyber-résilience)

Calendrier vérifié le 2026-12-18 : les obligations de signalement des
fabricants (art. 14, vulnérabilités activement exploitées et incidents
graves, via la plateforme de signalement unique) s'appliquent depuis le
2026-09-11, y compris aux produits déjà sur le marché ; le reste du
règlement s'applique à partir du 2027-12-11. La Commission a publié en 2026
des orientations d'application, dont une section sur le logiciel libre.

Points de qualification, c'est le point juridique numéro un :

- Le CRA vise les **produits avec éléments numériques** mis à disposition sur
  le marché dans le cadre d'une **activité commerciale**, contre paiement ou
  gratuitement. Le logiciel libre qui n'est pas monétisé par son fabricant
  n'est pas fourni dans le cadre d'une activité commerciale ; il sort donc
  du champ. Tout dépend de ce qui compte comme monétisation : prix du
  logiciel, accès ou maintenance conditionnés à un paiement, dons
  équivalant en pratique à un prix. La frontière exacte entre T1 (services
  seuls facturés), T2 (abonnement de support) et T3 (accès conditionné) est
  la question centrale à trancher.
- Le statut d'**open-source software steward** (art. 3 et 24) vise une
  **personne morale** qui soutient systématiquement et durablement le
  développement d'un logiciel libre destiné à des activités commerciales,
  sans le mettre sur le marché ; régime allégé, politique de cybersécurité
  documentée, coopération, signalement à partir du 2027-12-11, pas
  d'amendes administratives. Conséquence pratique à confirmer : un
  mainteneur en entreprise individuelle (personne physique) ne peut
  probablement pas être steward ; le choix de forme d'exercice (section
  4.8) et la qualification CRA sont donc liés.
- Si **fabricant** : évaluation des risques, exigences essentielles de
  l'annexe I, documentation technique, SBOM, gestion des vulnérabilités,
  période de support annoncée (en principe au moins cinq ans sauf usage
  attendu plus court), évaluation de conformité et marquage CE à partir du
  2027-12-11, signalement art. 14 dès maintenant. Tension à arbitrer : la
  politique de support actuelle annonce au moins 12 mois par release stable
  ([../VERSIONS_SUPPORT.md](../VERSIONS_SUPPORT.md)) ; si la qualification
  fabricant est retenue, cette durée et son financement doivent être
  repensés avant toute vente, pas après.
- **Classification** : Alcove, workspace générique auto-hébergé, relève
  probablement de la catégorie par défaut plutôt que des catégories
  importantes ou critiques des annexes III et IV, mais certains composants
  (authentification, gestion d'identité via Keycloak, navigateur ou client
  desktop Tauri) pourraient changer l'analyse. À confirmer composant par
  composant, y compris le client desktop non signé distribué entre amis.
- Alcove est-il un produit, un service, ou les deux selon l'offre ? Un
  logiciel installé chez le client n'est pas un simple service web accédé
  par navigateur ; les orientations 2026 de la Commission distinguent les
  deux. L'offre C, où le mainteneur exploite et met à jour, rapproche en
  outre le produit d'une fourniture continue.

Options : (i) rester strictement en T1 et documenter la non-monétisation du
logiciel ; (ii) assumer la qualification fabricant et construire le dossier
CRA complet avant 2027-12-11, avec période de support financée ; (iii)
créer une personne morale steward si le modèle s'y prête. Recommandation de
travail : (i) tant que le juriste n'a pas tranché, en préparant dès
maintenant ce qui sert dans tous les cas (SBOM, divulgation coordonnée dans
[../../SECURITY.md](../../SECURITY.md), support annoncé, procédure de
signalement testée) ; (ii) seulement si un segment client l'exige et le
finance.

### 4.4 Data Act (règlement (UE) 2023/2854)

Applicable depuis le 2025-09-12. Le chapitre sur le changement de
fournisseur vise les **services de traitement de données** (en pratique, les
services cloud et assimilés) : clauses contractuelles de sortie, délais,
assistance, suppression après sortie, suppression progressive des frais de
changement, avec fin des frais de changement pour les services concernés au
2027-01-12 selon la lecture de travail de la roadmap du 2026-12-17, à
revérifier par le juriste.

Points de qualification :

- En offre A, pas de service fourni par le mainteneur : hors champ probable,
  l'export ouvert reste un argument anti-enfermement.
- En offre C, la question est de savoir si exploiter une instance sur
  l'infrastructure du client, avec les comptes et les clés du client, fait
  du mainteneur un fournisseur de service de traitement de données, ou un
  simple prestataire d'exploitation. Le fait que les données ne transitent
  pas par l'infrastructure du mainteneur plaide pour la seconde lecture,
  sans la garantir.
- Dans les deux cas, la recommandation est d'écrire contractuellement ce que
  le Data Act imposerait si il s'appliquait : sortie sans frais hors
  assistance devisée, export de contrôle, remise des accès et du runbook,
  révocation des accès, suppression des copies du prestataire. C'est déjà la
  ligne du [DPA type](DPA-TYPE.md) art. 11 et de
  [SORTIE-EXPORT.md](SORTIE-EXPORT.md) ; le juriste doit dire si cela suffit
  ou si les clauses types du règlement doivent être reprises telles quelles.
- Actifs portables à lister par contrat : contenus, comptes et rôles,
  partages, configuration, journaux, sauvegardes. La migration d'instance
  complète est un chantier produit identifié dans
  [CONFORMITE.md](CONFORMITE.md) ; ne pas promettre contractuellement ce que
  l'export actuel ne contient pas.

### 4.5 NIS2 (directive (UE) 2022/2555) et transposition française

NIS2 vise des entités par secteur et par taille : en règle générale, entités
essentielles à partir de 250 personnes ou de seuils financiers élevés,
entités importantes dès 50 personnes ou des seuils financiers inférieurs,
dans les secteurs listés, avec des cas visés quelle que soit la taille.
Un mainteneur solo hors de ces secteurs est probablement hors champ direct.
En France, la loi de transposition (loi dite Résilience) a été adoptée
définitivement le 15 décembre 2026 selon les sources consultées le
2026-12-18 ; promulgation au Journal officiel et décrets d'application
restent à vérifier à la date de la note, ce dossier ne les tient pas pour
acquis.

Conséquences pratiques même hors champ direct :

- Les clients régulés (collectivités, santé, énergie, numérique) imposeront
  par contrat des exigences de chaîne d'approvisionnement : mesures de
  sécurité, notification d'incident dans des délais courts, droit d'audit,
  parfois référentiels type ReCyF de l'ANSSI. Le contrat C doit prévoir des
  délais de notification compatibles avec les heures ouvrées et l'absence
  d'astreinte, ou refuser les engagements incompatibles.
- Ne jamais écrire « NIS2 compliant » ni équivalent à propos d'Alcove ou du
  mainteneur : la conformité NIS2 est celle d'une entité régulée, pas d'un
  logiciel. Wording défendable en section 5.
- SecNumCloud et HDS ne qualifient pas Alcove : ce sont des qualifications
  d'offres cloud ou d'hébergement de données de santé d'un prestataire, pas
  d'un logiciel auto-hébergé.
  Héberger Alcove chez un hébergeur qualifié ne rend pas Alcove qualifié.
  Aucune promesse de ce type, dans aucune offre.

### 4.6 Accessibilité

L'acte européen sur l'accessibilité vise une liste fermée de services aux
consommateurs ; un workspace B2B auto-hébergé est rarement visé directement,
mais les clients publics répercuteront le RGAA / EN 301 549 par contrat.
État produit : axe WCAG en CI, navigation clavier, session VoiceOver réelle
([../ACCESSIBILITY.md](../ACCESSIBILITY.md)) ; déclaration d'accessibilité et
audit desktop restent à prouver. Question au juriste : quelle déclaration
publier, pour quelles offres, sans promettre un niveau non audité ?

### 4.7 Responsabilité, contrats, propriété intellectuelle

- Le logiciel MIT est fourni sans garantie au sens de la licence ; les
  prestations B/C/D/E, elles, engagent une responsabilité contractuelle.
  Le contrat de prestation doit distinguer les deux sans tenter d'exclure ce
  que le droit français ne permet pas d'exclure (faute lourde, dol, atteinte
  aux personnes, obligations essentielles).
- Points à arbitrer par le juriste : obligation de moyens ou de résultat
  par prestation, plafond de responsabilité (par exemple un multiple des
  sommes payées sur une période), exclusion des dommages indirects,
  garantie de conformité de la prestation, délais et pénalités éventuelles
  (le modèle refuse les pénalités de disponibilité), force majeure,
  résiliation et réversibilité, droit applicable et juridiction.
- Sauvegardes et restauration en offre C : qui est responsable si une
  sauvegarde du client est inexploitable, si le client refuse une mise à
  jour de sécurité, si un connecteur tiers fuit des données ? La matrice de
  responsabilité par incident doit être écrite avant le premier pilote, en
  cohérence avec [INCIDENTS.md](INCIDENTS.md).
- Marque et nom : la licence MIT couvre le code, pas le nom Alcove ni le
  logo. Politique de marque à écrire : usage du nom par les forks et les
  clients en marque blanche, lien avec la qualification fournisseur AI Act
  et fabricant CRA en cas de rebranding.
- Contributions externes : licence des contributions entrantes, traçabilité,
  et effet sur la qualification si un contributeur devient co-mainteneur.
- Sous-traitance de développement ou d'exploitation par le mainteneur
  (prestataires, agents IA utilisés pour produire du code ou de la
  documentation) : transparence envers le client, confidentialité, et
  question de savoir ce qui doit figurer au registre des sous-traitants.

### 4.8 Assurance et forme d'exercice

- **RC professionnelle** : à souscrire avant le premier client payant,
  couvrant au minimum les prestations B/C/E avec accès à des systèmes et
  données clients. Questions : garanties cyber et atteinte aux données
  incluses ou en option, plafonds adaptés à un client PME puis à un client
  régulé, exclusions (données de santé, usages haut risque), effet d'une
  activité exercée en parallèle d'un emploi salarié ou d'études.
- **Forme d'exercice** : entreprise individuelle (micro-entreprise ou réel),
  société unipersonnelle, ou portage salarial pour les premiers pilotes.
  Critères à chiffrer par le juriste ou un expert-comptable : seuils de
  chiffre d'affaires et de TVA, protection du patrimoine personnel,
  capacité à signer des DPA et des marchés publics, et lien avec le CRA
  (steward réservé aux personnes morales, section 4.3) et avec la
  crédibilité face à un DSI/DPO. Ce dossier ne donne aucun seuil chiffré :
  ils doivent être vérifiés à la date de création.
- **Formation** (offre D) : vendre de la formation professionnelle en France
  peut exiger une déclaration d'activité et, pour certains financements, une
  certification qualité (Qualiopi). Options : formation vendue comme
  prestation d'accompagnement non finançable, ou démarche de certification.
  Recommandation de travail : commencer sans financement public, le dire
  clairement dans l'offre, et ne lancer la certification que si un segment
  client la demande.
- **Marchés publics** : collectivités et universités sont des cibles
  ultérieures ; les exigences (assurance, références, clauses RGPD et
  sécurité, parfois hébergement qualifié) doivent être listées par le
  juriste pour savoir ce qui est rédhibitoire à taille solo.

## 5. Wording commercial : autorisé et interdit, par offre

À valider ligne par ligne par le juriste. Règle générale : toute affirmation
garde sa date, son périmètre et ses limites ; aligné, prêt à prouver,
conforme et certifié ne sont jamais interchangeables.

Interdit dans toutes les offres, tant que les preuves datées et, le cas
échéant, l'évaluation par l'organisme compétent ne sont pas là :

- « conforme RGPD », « conforme AI Act », « conforme CRA », « certifié
  Europe », « SecNumCloud », « HDS », « NIS2 compliant », « ISO 27001 »
  à propos d'Alcove ou du mainteneur ;
- « AIPD conforme incluse », « conformité incluse », « zéro risque »,
  « vos données ne fuiteront jamais » ;
- « hébergement souverain » sans dire qui héberge, où, et sous quel contrat ;
- tout SLA de disponibilité, astreinte 24/7 ou pénalité que le modèle
  refuse ;
- « support illimité », « utilisateurs illimités supportés » si le support
  ne vise que les référents.

| Offre | Formulations défendables (à valider) | À ne pas écrire |
| --- | --- | --- |
| A. Self-managed | « Logiciel libre MIT, auto-hébergeable, conçu pour l'auto-hébergement dans l'UE » ; « aucun compte chez le mainteneur » ; « export complet en formats ouverts, testé, état daté » ; « modèle IA au choix du client, local possible » | « Prêt pour la production sans compétence technique » ; « sécurisé par défaut » sans périmètre ; toute promesse de support |
| B. Installation | « Installation et migration sur votre infrastructure ou chez votre hébergeur » ; « accès temporaires, journalisés, retirés en fin de mission » ; « dossier de preuves daté remis à la livraison » | « Installation conforme RGPD/AI Act/CRA » ; « mise en conformité incluse » |
| C. Infogérance | « Exploitation sur votre infrastructure, accès révocables et journalisés, vous gardez comptes, sauvegardes et clés » ; « sortie sans frais hors assistance devisée, export de contrôle » ; « support aux référents en heures ouvrées » | « Infogérance souveraine certifiée » ; « disponibilité garantie » ; « nous hébergeons vos données » (faux dans ce modèle) |
| D. Formation / audit | « Formation de vos référents, audit d'usages agents avec rapport daté » ; « formation non finançable par les fonds publics » si c'est le cas | « Formation certifiante » sans certification ; « audit de conformité » si l'audit ne qualifie pas juridiquement |
| E. Migration | « Reprise de vos contenus, vérification par échantillon et par comptage, copies de travail détruites ou restituées » | « Migration sans perte garantie » sans périmètre de vérification écrit |

Formulation de synthèse défendable, déjà utilisée dans le trust pack :
« conçu pour l'auto-hébergement dans l'UE, agents au moindre privilège,
export complet testé, dossier de preuves en cours, état daté ».

## 6. Questions précises au juriste

Chaque question attend une réponse écrite, même courte. La recommandation de
travail est donnée pour être confirmée ou infirmée, pas pour être recopiée.

**RGPD**

- Q1. Les rôles RGPD du tableau section 3 sont-ils exacts pour chaque offre,
  au vu des accès réels décrits section 2 ? Où le mainteneur risque-t-il une
  co-responsabilité, et quelle clause ou quel réglage l'évite ?
- Q2. Le DPA type du trust pack couvre-t-il les mentions obligatoires de
  l'article 28.3, et que faut-il y corriger avant signature ? Délai maximal
  de notification de violation au client compatible avec les heures ouvrées ?
- Q3. Le fournisseur de modèle IA choisi et contracté par le client est-il
  bien hors de la chaîne de sous-traitance du mainteneur ? Que change un
  modèle local ? Que change le fait que le mainteneur configure le
  connecteur ?
- Q4. Les bornes d'effacement écrites (versions, embeddings, logs,
  sauvegardes) sont-elles défendables, et comment doivent-elles être dites
  aux personnes concernées ?

**AI Act**

- Q5. Le mainteneur est-il fournisseur du système Alcove au sens de l'AI Act,
  y compris pour la diffusion gratuite open source (offre A) et pour la
  démo publique ? À partir de quel fait exact la qualification naît-elle ?
- Q6. Si fournisseur : quelles obligations de l'article 50 pèsent sur lui
  aujourd'hui, le marquage lisible par machine est-il exigible sur les
  sorties Alcove (résumés, flashcards, digests, écritures d'agents), et
  l'état produit daté du 2026-12-18 suffit-il ou que manque-t-il ?
- Q7. Quelles obligations pèsent sur le client déployeur, et quelles clauses
  le contrat B/C doit-il contenir pour les lui transmettre sans les assumer
  à sa place (usages interdits, haut risque, information des utilisateurs) ?
- Q8. Rebranding ou modification substantielle par un client : à quelles
  conditions la qualification de fournisseur se déplace-t-elle, et que doit
  dire la politique de marque ?
- Q9. Adhésion au code de pratique transparence ou moyens équivalents :
  que recommandez-vous à taille solo, et quelle valeur probante ?

**CRA**

- Q10. Pour chacune des tarifications T1, T2, T3 : le logiciel est-il
  monétisé au sens du CRA ? Le mainteneur est-il fabricant, steward ou hors
  champ ? C'est la décision écrite prioritaire.
- Q11. Si fabricant : à partir de quand le signalement de l'article 14
  s'applique-t-il aux versions déjà diffusées, quelle période de support
  faut-il annoncer, et la politique actuelle de 12 mois par release est-elle
  tenable ? Classification du produit et de ses composants (Keycloak,
  client desktop) ?
- Q12. Si hors champ ou steward : quelles preuves de non-monétisation ou
  quelle politique de cybersécurité faut-il tenir pour que la qualification
  reste vraie quand les revenus de services grandissent ?
- Q13. Le statut de steward exige-t-il une personne morale, et que change le
  choix de forme d'exercice (section 4.8) à la qualification CRA globale ?

**Data Act, NIS2, accessibilité**

- Q14. L'offre C fait-elle du mainteneur un fournisseur de service de
  traitement de données au sens du Data Act ? Si oui, quelles clauses de
  changement de fournisseur sont obligatoires, et les clauses de sortie
  actuelles suffisent-elles ?
- Q15. Le mainteneur est-il hors champ direct NIS2, y compris après la
  transposition française ? Quelles clauses de chaîne d'approvisionnement
  un client régulé imposera-t-il, et lesquelles refuser à taille solo ?
- Q16. Quelle déclaration d'accessibilité publier, pour quelles offres,
  sans promettre un niveau non audité ?

**Contrats, responsabilité, exercice**

- Q17. Structure contractuelle recommandée : conditions générales de
  prestation + DPA + annexes par offre, ou contrat cadre + bons de commande ?
  Clauses de responsabilité, plafond, dommages indirects, garantie :
  rédaction défendable en droit français pour un prestataire solo ?
- Q18. Matrice de responsabilité par incident en offre C (sauvegarde
  inexploitable, mise à jour refusée, connecteur tiers, agent en écriture) :
  qui porte quoi, et comment l'écrire ?
- Q19. Assurance RC professionnelle et cyber : garanties minimales avant le
  premier pilote payant, plafonds, exclusions à surveiller ?
- Q20. Forme d'exercice recommandée pour démarrer, seuils et TVA vérifiés à
  date, protection du patrimoine, compatibilité avec un emploi ou des
  études en parallèle, et effet sur Q10-Q13 ?
- Q21. Formation : déclaration d'activité, Qualiopi, financement public :
  que faut-il pour vendre l'offre D légalement dès le premier pilote ?
- Q22. Marchés publics : quelles exigences sont rédhibitoires à taille solo,
  et lesquelles se préparent dès maintenant à faible coût ?

**Wording et séquence**

- Q23. Le tableau de wording section 5 est-il validé ligne par ligne ?
  Quelles formulations ajouter ou retirer, offre par offre ?
- Q24. Que peut-on vendre, à qui, avant la note complète, par exemple un
  pilote gratuit ou une installation à prix coûtant avec clause
  d'expérimentation ? Où est la ligne rouge ?
- Q25. Quels documents doivent exister avant la première facture, avant le
  premier client régulé, avant toute communication publique des offres ?

## 7. Risques si vente avant qualification

- **Requalification subie** : vendre en T2 sans le savoir peut faire naître
  des obligations de fabricant CRA, dont le signalement de l'article 14 déjà
  applicable depuis le 2026-09-11, sans procédure ni période de support
  financée. La qualification se juge sur les faits et la tarification, pas
  sur l'intention.
- **Article 50 déjà applicable** : diffuser ou vendre un système dont les
  sorties générées ne sont pas marquées comme exigé expose à des sanctions
  et, plus sûrement, à un refus DSI/DPO au premier audit client.
- **RGPD sans DPA signé** : accès à des données clients sans contrat
  article 28, ou réutilisation même involontaire des données, expose le
  mainteneur et le client, et détruit l'argument central du produit.
- **Responsabilité non bornée** : sans plafond ni matrice d'incident, un
  incident de sauvegarde ou de connecteur chez un client peut coûter plus
  que le chiffre d'affaires de l'année, sans assurance si la RC pro n'est
  pas encore souscrite.
- **Wording trop fort** : une page commerciale promettant une conformité non
  prouvée crée une obligation contractuelle et un risque de pratique
  commerciale trompeuse, en plus du risque réputationnel pour un produit
  vendu sur la confiance.
- **Forme d'exercice inadaptée** : facturer avant de choisir la forme peut
  fermer des options (steward CRA, marchés publics, assurance) ou exposer le
  patrimoine personnel.

## 8. Séquence recommandée et décisions du mainteneur

1. Envoyer ce dossier, avec le trust pack, à un juriste numérique / DPO
   externe ; demander la note sur les questions Q1 à Q25, avec les deux
   décisions écrites CRA et AI Act en tête.
2. Décisions qui appartiennent au mainteneur, à préparer en parallèle :
   budget de la note, structure tarifaire visée (T1 d'abord), forme
   d'exercice, assurance, plafond d'instances en infogérance à taille solo.
3. Corriger le trust pack, le DPA type et le wording selon la note, dater la
   correction, et seulement ensuite ouvrir une offre pilote écrite.
4. Préparer dans tous les cas ce qui sert quelle que soit la qualification :
   SBOM par release, releases signées, procédure de signalement testée,
   marquage machine des sorties IA, export et sortie chronométrés chez un
   client pilote.

Pièces à joindre à l'envoi au juriste : ce dossier, [README.md](README.md),
[CONFORMITE.md](CONFORMITE.md), [DPA-TYPE.md](DPA-TYPE.md),
[RGPD-KIT.md](RGPD-KIT.md), [AI-ACT-ART50.md](AI-ACT-ART50.md),
[SOUS-TRAITANTS.md](SOUS-TRAITANTS.md), [SORTIE-EXPORT.md](SORTIE-EXPORT.md),
[../VERSIONS_SUPPORT.md](../VERSIONS_SUPPORT.md),
[../../SECURITY.md](../../SECURITY.md) et la licence MIT du dépôt.

## 9. Sources officielles de travail

Vérifiées le 2026-12-18 pour ce brouillon. Elles fondent la lecture de
travail ; elles ne remplacent pas la note du juriste sur les contrats et la
tarification réels.

- RGPD, règlement (UE) 2016/679, notamment art. 4, 26, 28, 32 à 36 :
  texte officiel EUR-Lex, à citer par le juriste dans sa note.
- CNIL, identifier son rôle responsable / sous-traitant (page mise à jour le
  2025-06-06) : https://www.cnil.fr/fr/rgpd-comment-bien-identifier-son-role
- CNIL, qualifications des acteurs du cloud :
  https://www.cnil.fr/fr/quelles-qualifications-pour-les-acteurs-de-linformatique-en-nuage-cloud
- AI Act, règlement (UE) 2024/1689, notamment art. 3, 25 et 50 ; calendrier
  d'application et article 50 applicable depuis le 2026-08-02, Commission
  européenne :
  https://digital-strategy.ec.europa.eu/en/policies/enforcement-ai-act
- AI Act, lignes directrices de la Commission sur les obligations de
  transparence de l'article 50 :
  https://digital-strategy.ec.europa.eu/en/policies/guidelines-ai-transparency-obligations
- CRA, règlement (UE) 2024/2847, notamment art. 2, 3, 13, 14, 24 et 71 ;
  résumé et rôles, Commission européenne :
  https://digital-strategy.ec.europa.eu/en/policies/cra-summary
- CRA, logiciel libre, monétisation et stewards, Commission européenne :
  https://digital-strategy.ec.europa.eu/en/policies/cra-open-source
- CRA, obligations de signalement applicables depuis le 2026-09-11,
  Commission européenne :
  https://digital-strategy.ec.europa.eu/en/policies/cra-reporting
- Data Act, règlement (UE) 2023/2854, applicable depuis le 2025-09-12,
  synthèse EUR-Lex :
  https://eur-lex.europa.eu/FR/legal-content/summary/rules-on-fair-access-to-and-use-of-data-data-act.html
- NIS2, directive (UE) 2022/2555 ; organisations concernées, seuils et
  secteurs, ANSSI / MesServicesCyber :
  https://messervices.cyber.gouv.fr/conseils-cyber/directive-nis2-mon-organisation-est-elle-concernee
- Accessibilité numérique, obligations et déclaration :
  https://accessibilite.numerique.gouv.fr/obligations/mentions-et-pages-obligatoires/

Non vérifié à la date de ce brouillon, à confirmer par le juriste : texte
promulgué au Journal officiel de la loi française de transposition NIS2
(adoption définitive rapportée le 2026-12-15 par des sources secondaires
consultées le 2026-12-18) et ses décrets ; seuils chiffrés de
micro-entreprise et de TVA à la date de création ; conditions exactes
Qualiopi ; date exacte de fin des frais de changement Data Act pour les
services concernés.
