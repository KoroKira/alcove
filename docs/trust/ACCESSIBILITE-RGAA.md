# Accessibilité RGAA / EN 301 549 : dossier, état daté et modèles

Statut : brouillon de travail daté du 2026-12-18, état produit de
référence `main` à `fc7affa` (plus le correctif titre de page de la
branche `docs/rgaa-en301549-272`). À faire relire avant tout usage
contractuel ou publication. Ce document ne déclare **aucune conformité
RGAA ou EN 301 549** : il cartographie ce qui est prouvé, ce qui ne
l'est pas, et ce qu'il reste à auditer. Issue de suivi : #272 (prolonge
#33, ne la double pas). Preuves produit détaillées :
[ACCESSIBILITY.md](../ACCESSIBILITY.md). Grille critère par critère :
[ACCESSIBILITE-ACR-VPAT.md](ACCESSIBILITE-ACR-VPAT.md).

Vocabulaire, comme dans tout le trust pack : aligné / prêt à prouver /
conforme / certifié ne sont pas interchangeables. Tant qu'un audit
complet daté (échantillon RGAA, critères testés un à un, taux calculé)
n'existe pas, les formulations défendables sont « accessibilité
travaillée et prouvée par lots, dossier RGAA en cours, état daté »,
jamais « conforme RGAA », « conforme EN 301 549 » ou « accessible AA ».

## Qui est obligé, et par quoi

Alcove n'est pas un SaaS public : self-managed gratuit (MIT),
installation clé en main chez le client, ou infogérance sur
l'infrastructure du client. L'obligation d'accessibilité vise
l'organisation qui met le service à disposition de ses usagers ou
agents, pas l'auteur du logiciel libre en tant que tel :

- **Client public français** (État, collectivité, établissement
  public…) : obligation RGAA (loi du 11 février 2005 art. 47, décret
  n° 2019-768) dès lors qu'il déploie Alcove pour ses agents ou
  usagers. C'est lui qui publie déclaration, schéma pluriannuel et plan
  d'actions pour **son** instance. Ce dossier lui fournit la matière
  produit (état, écarts, méthode) ; il ne se substitue pas à son audit.
- **Client privé** : l'Acte européen sur l'accessibilité (directive
  (UE) 2019/882, applicable depuis le 28 juin 2025) vise certains
  produits et services grand public ; un Alcove B2B auto-hébergé n'est
  en général pas visé directement. L'exigence arrive le plus souvent
  **par contrat** (marché public, clause EN 301 549 d'un grand compte),
  d'où la grille ACR/VPAT jointe, format attendu dans ces réponses.
- **Instance du mainteneur** (personnelle, démo lecture seule,
  invitations) : pas d'obligation RGAA propre identifiée à ce jour ;
  la déclaration modèle ci-dessous reste un brouillon non publié, à
  ne publier qu'après validation explicite du mainteneur et, idéalement,
  un audit complet qui donne un taux mesuré.

Cible technique : WCAG 2.2 niveau AA. Précision honnête : la norme
harmonisée EN 301 549 v3.2.1 renvoie encore à WCAG 2.1 AA (chapitre 9) ;
viser 2.2 AA couvre 2.1 AA et anticipe la révision, sans autoriser à
écrire « conforme EN 301 549 » avant audit. Le RGAA 4.1 (106 critères,
13 thématiques) est la déclinaison française de WCAG 2.1 AA avec des
tests propres ; un audit RGAA complet et un audit WCAG 2.2 AA se
recouvrent largement mais ne sont pas le même livrable.

## Périmètre et échantillon de cet état

Écrans et parcours couverts par les preuves existantes (détail et dates
dans [ACCESSIBILITY.md](../ACCESSIBILITY.md)) :

- Application web : portail de connexion (la page d'identifiants elle-même
  est hébergée par Keycloak, hors de ce dépôt), dashboard, pad document
  (Monaco), pad kanban, réglages (dont restauration), palette Cmd+K,
  modèles de document, historique, pomodoro, capture rapide, vue
  partagée : 12 écrans au harnais axe-core.
- Parcours clavier complet joué en vrai Chromium : dashboard → Cmd+K →
  document → édition → kanban (déplacement de carte) → réglages/compte →
  aide raccourcis (`scripts/keyboard-journey.py`, 36/36 le 2026-12-17).
- Session réelle VoiceOver iPhone sur l'application de production le
  2026-12-16 (navigation par balayage, ouverture de pad, recherche).
- Landing publique (`docs/landing/index.html`) : lue dans ce lot
  (langue déclarée et bascule FR/EN qui met à jour `<html lang>`,
  alternatives textuelles des captures, `prefers-reduced-motion`),
  pas encore passée au harnais axe ni au zoom.

Hors périmètre de cet état, à auditer avant toute déclaration chiffrée :
page d'identifiants Keycloak (thème, langue, erreurs), client desktop
Tauri, pads canvas/Gantt/graphe/base de données/flashcards/LaTeX/
présentation au lecteur d'écran, exports (PDF/HTML) comme documents,
contenus créés par les utilisateurs (leur accessibilité relève de
l'organisation qui les publie), zoom 200/400 % et reflow, mode couleurs
forcées (Windows High Contrast), contrôle vocal, plage braille.

## Preuves datées disponibles

| Preuve | Date | Ce qu'elle établit | Limite |
| --- | --- | --- | --- |
| Harnais axe-core 4.11 (tags WCAG 2.0/2.1 A+AA), 12 écrans, serious/critical bloquants en CI | 2026-12-16, **rejoué le 2026-12-18 sur `fc7affa` : 12/12 écrans clean, 20 tests du fichier verts** | Noms/rôles, structure, ARIA valide sur l'échantillon | jsdom : contraste, taille de cible et reflow non mesurables (« incomplete »), écrans mockés |
| Axe en vrai Chromium, instance dev isolée seedée, thèmes clair et sombre de la marque | 2026-12-16 | 0 violation serious/critical sur les écrans mesurés, contraste réel inclus | Thème par défaut + sombre marque seulement, pas les 14 thèmes en navigateur |
| Contraste par tokens : `--ap-text2` ≥ 4,5:1 sur bg0/bg1/bg2 dans les 14 thèmes, garde-fou anti-régression | 2026-12-16, tests rejoués verts le 2026-12-18 (`contrastTokens`, `themes/index`) | Le texte secondaire ne peut plus retomber sous AA par token | Ne prouve ni les couleurs choisies par l'utilisateur (cartes, Gantt) ni chaque paire ponctuelle |
| Parcours clavier automatisé en vrai Chromium, indicateur de focus vérifié à chaque étape | 2026-12-17, 36/36 | Login→Cmd+K→édition→kanban→réglages sans souris, pièges de focus limités aux modales, Échap et restauration du focus | Pas rejoué dans ce lot ; hors CI (instance seedée + Playwright requis) |
| Session VoiceOver iPhone réelle (mainteneur) | 2026-12-16 | Navigation mobile par balayage utilisable, aucun élément muet ou incompréhensible signalé | Courte et guidée, iOS seulement ; ne dit rien de NVDA/VoiceOver desktop |
| Titre de page par vue (RGAA 8.5) | 2026-12-18, ce lot | `<title>` suit le pad/dashboard/graphe/chat ouvert, testé | À déployer ; avant ce lot le titre restait statique |

## Cartographie par thématique RGAA 4.1

État au 2026-12-18. « Prouvé par lot » = preuve datée ci-dessus sur
l'échantillon ; « partiel » = fait sur une partie du périmètre ou avec
un écart connu ; « non prouvé » = pas de preuve, pas forcément un
défaut. Aucune ligne ne vaut conformité du critère au sens d'un audit
RGAA complet.

| # | Thématique RGAA | État | Preuve / écart principal |
| --- | --- | --- | --- |
| 1 | Images | Partiel | Alternatives sur la landing et les icônes (boutons nommés) ; contenu des pads canvas et du graphe sans alternative textuelle (voir ci-dessous) ; images utilisateur sans contrôle d'alternative |
| 2 | Cadres | Non prouvé | Peu d'iframes produit ; embeds et aperçu HTML à inventorier et titrer |
| 3 | Couleurs | Prouvé par lot | Contraste AA corrigé et verrouillé par tests (14 thèmes, tokens) ; information jamais par la seule couleur sur kanban/Gantt (libellés présents) ; couleurs libres utilisateur non garanties |
| 4 | Multimédia | Non prouvé | Pas de vidéo produit ; lecture audio (TTS) et médias importés : sous-titres/transcriptions non traités |
| 5 | Tableaux | Partiel | Pad base de données en vrai `<table>` avec `<th>` ; `scope`/résumé et navigation lecteur d'écran non vérifiés |
| 6 | Liens | Partiel | Liens nommés sur l'échantillon axe ; intitulés explicites hors contexte non audités partout |
| 7 | Scripts | Prouvé par lot | Composants ARIA testés (palette combobox, dialogues modaux, live regions toasts/kanban) ; widgets canvas/graphe/Gantt-drag sans équivalent complet |
| 8 | Éléments obligatoires | Partiel → corrigé ce lot | `<html lang>` synchronisé avec la langue d'interface (testé, y compris quand Excalidraw l'écrase) ; titre de page par vue ajouté le 2026-12-18 ; validité HTML et changements de langue dans le contenu non audités |
| 9 | Structuration | Prouvé par lot | Landmarks étiquetés, lien d'évitement, hiérarchie de titres dashboard/sidebar, listes ; ordre de titres de chaque pad non audité un à un |
| 10 | Présentation | Partiel | Focus visible violet global, `prefers-reduced-motion`, responsive mobile ; zoom 200/400 %, reflow 320 px, espacement du texte et couleurs forcées **non prouvés** |
| 11 | Formulaires | Partiel | Étiquettes réelles (pas placeholder seul) sur l'échantillon, erreurs annoncées par toasts ; `autocomplete`, suggestions d'erreur et formulaires Keycloak non audités |
| 12 | Navigation | Prouvé par lot | Plusieurs moyens d'accès (dashboard, sidebar, Cmd+K), ordre de tabulation et pièges vérifiés par le parcours automatisé ; plan du site / page d'aide au sens RGAA absents (aide raccourcis Cmd+/ présente) |
| 13 | Consultation | Partiel | Pas de clignotement, pas de limite de temps produit hors session Keycloak ; ouverture de nouvelles fenêtres et contenus en mouvement non inventoriés |

Correspondance EN 301 549 : chapitre 9 (web) ≈ WCAG, voir la grille
ACR/VPAT ; chapitre 11 (logiciel) concerne le client desktop Tauri et
l'app web comme logiciel, non audité ; chapitre 10 (documents non-web)
concerne les exports, non audité ; chapitre 12 (documentation et
support) : cette documentation et le canal de signalement ci-dessous
en sont le début, pas la preuve complète. Chapitres 5 à 8 et 13
(matériel, voix, vidéo, relais) : sans objet pour Alcove, à confirmer
dans la grille.

## Alternatives des surfaces visuelles (point dur connu)

- **Kanban** : alternative clavier réelle et prouvée (dialogue de carte,
  sélecteur de colonne, déplacement annoncé en live region). Le
  glisser-déposer reste souris/tactile, avec équivalent : c'est le
  modèle à généraliser.
- **Gantt** : tâches ouvrables au clavier (bouton nommé, panneau détail
  étiqueté, progression en curseur nommé) ; redimensionnement et
  déplacement des barres par glisser sans équivalent clavier identifié,
  pas de vue tableau textuelle des tâches/dates. Écart documenté, pas
  de refonte dans ce lot.
- **Canvas (Excalidraw)** : chrome étiquetée et atteignable au clavier,
  contenu du dessin sans alternative textuelle ni navigation clavier
  par élément. Limite assumée et écrite depuis #33 ; toute déclaration
  doit la lister en contenu non accessible, avec contournement proposé
  (export, description par l'auteur, pad document lié).
- **Graphe de connaissance** : canvas `role="img"` nommé « Graphe de
  connaissance », recherche étiquetée, légende textuelle ; pas de liste
  textuelle des nœuds/liens navigable au clavier. Même traitement :
  écart listé, contournement par dashboard/recherche.
- **Base de données, flashcards, LaTeX, présentation, terminal** :
  surfaces présentes, non passées au harnais ni au lecteur d'écran dans
  cet état ; à ajouter à l'échantillon avant tout taux.

## Écarts principaux, par priorité

1. **Aucun audit complet** : pas de taux RGAA mesuré, pas de session
   lecteur d'écran desktop (NVDA/Windows, VoiceOver/macOS) sur le
   protocole en 9 étapes de [ACCESSIBILITY.md](../ACCESSIBILITY.md).
   C'est le bloqueur de toute déclaration autre que « non conforme ».
2. **Zoom et reflow non prouvés** : 200 % et 400 %, reflow à 320 px CSS,
   espacement du texte (WCAG 1.4.4/1.4.10/1.4.12), couleurs forcées.
3. **Canvas et graphe sans alternative de contenu** ; Gantt sans
   équivalent clavier du glisser ni vue tableau.
4. **Périmètre non échantillonné** : Keycloak, desktop Tauri, pads
   base/flashcards/LaTeX/présentation, exports, landing au harnais.
5. **Formulaires** : `autocomplete`, identification et suggestion
   d'erreur systématiques, authentification accessible (WCAG 3.3.8,
   MFA TOTP incluse) non audités.
6. **Cibles et gestes** : boutons icônes 36 px (≥ 24 px WCAG 2.2 AA),
   mais puces/liens denses non mesurés ; gestes de glisser hors kanban
   sans alternative (WCAG 2.5.7).

## Déclaration d'accessibilité : brouillon modèle (ne pas publier tel quel)

> **Déclaration d'accessibilité — [nom du service / de l'instance]**
>
> [L'organisation] s'engage à rendre son service accessible
> conformément à l'article 47 de la loi n° 2005-102 du 11 février 2005.
> Cette déclaration s'applique à [URL de l'instance Alcove].
>
> **État de conformité : non conforme.** Aucun audit RGAA complet n'a
> encore été réalisé sur cette instance ; le taux de conformité n'est
> donc pas mesuré. Un état daté des preuves et écarts connus est publié
> dans le dossier accessibilité du produit (état du 2026-12-18) et un
> plan d'actions est en cours. [Ne passer à « partiellement conforme »
> qu'avec un taux mesuré entre 50 % et 99 % issu d'un audit complet,
> et à « totalement conforme » qu'à 100 %.]
>
> **Contenus non accessibles connus** : contenu des pads canvas
> (dessin sans alternative textuelle), graphe de connaissance (pas de
> liste textuelle des liens), déplacement/redimensionnement des barres
> Gantt par glisser-déposer, [compléter après audit]. Contournements :
> [export, description par l'auteur, assistance du référent].
>
> **Établissement de cette déclaration** : [date], sur la base de
> [auto-évaluation / audit par …]. Technologies utilisées : HTML, CSS,
> JavaScript (React), [Keycloak pour l'authentification]. Environnement
> de test : [navigateurs, lecteurs d'écran, versions]. Pages vérifiées :
> [échantillon].
>
> **Retour d'information et contact** : si vous n'arrivez pas à accéder
> à un contenu, écrivez à [adresse du référent accessibilité] en
> décrivant le problème ; réponse sous [délai].
>
> **Voies de recours** : si vous constatez un défaut d'accessibilité
> vous empêchant d'accéder à un contenu et que vous n'obtenez pas de
> réponse satisfaisante, vous pouvez saisir le Défenseur des droits
> (formulaire en ligne, délégué territorial, ou courrier postal gratuit
> sans affranchissement : Défenseur des droits, Libre réponse 71120,
> 75342 Paris CEDEX 07).

Pour l'instance du mainteneur : ce brouillon ne se publie qu'après sa
validation explicite, avec un contact réel et une date ; publier
« partiellement conforme » sans taux mesuré serait exactement le
wording interdit par ce dossier.

## Schéma pluriannuel et plan d'actions : modèles pour un client

À adapter par l'organisation déployante (obligation RGAA : schéma
pluriannuel de 3 ans maximum, plan d'actions annuel, bilan). Le
mainteneur fournit l'état produit ; les engagements de moyens et de
dates sont ceux du client.

Schéma pluriannuel (modèle, T0 = mise en service de l'instance) :

- **Année 1** : audit RGAA complet de l'instance (échantillon ci-dessous),
  déclaration publiée avec taux mesuré, référent accessibilité nommé,
  canal de signalement ouvert, correctifs des écarts bloquants,
  sensibilisation des auteurs de contenu (alternatives, titres).
- **Année 2** : alternatives canvas/graphe/Gantt selon la feuille de
  route produit, audit de contrôle, intégration de l'accessibilité aux
  critères d'acceptation des évolutions et des marchés.
- **Année 3** : audit complet de renouvellement, bilan du schéma,
  nouveau schéma ; cible : taux mesuré en progression, écarts restants
  listés avec contournements.

Plan d'actions annuel (modèle, première année) :

| Échéance | Action | Preuve attendue |
| --- | --- | --- |
| T0 + 1 mois | Nommer le référent, ouvrir le canal de signalement, publier la déclaration « non conforme » datée | Page déclaration en ligne |
| T0 + 3 mois | Audit complet (interne formé ou prestataire) sur l'échantillon RGAA | Rapport critère par critère, taux |
| T0 + 6 mois | Corriger les écarts bloquants et majeurs, retester | Rapport de contre-visite |
| T0 + 9 mois | Former les auteurs de contenu, gabarits de pads accessibles | Supports et liste des formés |
| T0 + 12 mois | Bilan annuel publié, plan de l'année 2 | Bilan en ligne |

Côté produit, les chantiers qui débloquent les clients sont ceux des
« Écarts principaux » ci-dessus, dans cet ordre ; ils vivent dans les
issues #33 et #272, pas dans des promesses de date de ce document.

## Méthode d'audit rejouable

1. **Échantillon** : pages obligatoires RGAA (accueil/dashboard,
   contact, mentions, déclaration, aide) + un exemplaire de chaque type
   d'écran et de pad (document, kanban, Gantt, canvas, base, flashcards,
   LaTeX, graphe, réglages, compte, palette, onboarding, connexion
   Keycloak, landing) + parcours complets (créer, éditer, déplacer,
   partager, exporter, restaurer).
2. **Automatisé, à chaque release touchant la navigation** :
   `yarn vitest run src/a11y/` (axe 12 écrans + garde-fous contraste),
   `src/themes/index.test.ts` (contraste 14 thèmes), axe en vrai
   Chromium sur instance dev seedée (clair et sombre), et
   `scripts/keyboard-journey.py` (parcours clavier 36 contrôles).
   L'automatisé ne couvre qu'une partie des critères : un axe « clean »
   ne vaut ni taux RGAA ni conformité.
3. **Manuel clavier** : parcours complet sans souris, focus visible et
   non masqué (WCAG 2.4.11), aucun piège hors modales, alternatives aux
   glisser-déposer, taille des cibles denses.
4. **Manuel lecteur d'écran** : protocole 9 étapes de
   [ACCESSIBILITY.md](../ACCESSIBILITY.md) en NVDA + Chrome/Edge
   (Windows) et VoiceOver + Safari (macOS), versions notées ; refaire
   le balayage VoiceOver iPhone et TalkBack Android. Juger les
   annonces réelles (palette, déplacement kanban, toasts, erreurs),
   pas seulement la présence d'attributs.
5. **Visuel** : zoom navigateur 200 % puis 400 %, reflow 320 px,
   espacement du texte forcé, couleurs forcées Windows, contraste des
   éléments non textuels (bordures de champs, icônes, focus) dans les
   thèmes réellement déployés.
6. **Notation** : chaque critère RGAA de l'échantillon noté conforme /
   non conforme / non applicable, taux = critères conformes / critères
   applicables ; grille ACR/VPAT mise à jour en parallèle. Dater,
   versionner (commit ou release), publier les écarts restants.

## Reste exact pour fermer #272 et #33

- Session lecteur d'écran desktop (NVDA et/ou VoiceOver macOS) sur le
  protocole 9 étapes : ferme le dernier point de #33.
- Zoom 200/400 %, reflow, espacement, couleurs forcées : mesurés et
  corrigés ou listés.
- Échantillon élargi au harnais et au manuel : Gantt, base, flashcards,
  LaTeX, graphe, présentation, landing, Keycloak, desktop.
- Alternatives ou contournements documentés et testés pour canvas,
  graphe et glisser Gantt.
- Audit complet chiffré (taux RGAA) par une personne formée ou un
  prestataire, puis seulement : déclaration publiée après validation du
  mainteneur (instance perso) ou par le client (son instance), schéma
  et plan datés.
