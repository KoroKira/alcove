# Grille ACR / VPAT Alcove (brouillon daté)

Format : Accessibility Conformance Report, modèle VPAT 2.5 INT
(International), tables WCAG 2.2 A/AA et EN 301 549. État daté du
2026-12-18, produit de référence `main` à `fc7affa` (+ correctif titre
de page, branche `docs/rgaa-en301549-272`). Périmètre, preuves et
méthode : [ACCESSIBILITE-RGAA.md](ACCESSIBILITE-RGAA.md) et
[ACCESSIBILITY.md](../ACCESSIBILITY.md).

Ceci est un **brouillon d'auto-évaluation**, pas un rapport d'audit
indépendant et pas une déclaration de conformité. Niveaux utilisés,
au sens VPAT : **Supports** (le critère est satisfait sur le périmètre
évalué), **Partially Supports** (une partie du périmètre ou des
exceptions connues), **Does Not Support** (majorité non satisfaite),
**Not Applicable**, **Not Evaluated** (pas encore testé ; ne pas lire
comme un succès). Aucune ligne « Supports » ne doit être reprise hors
de ce document sans sa date et son périmètre.

Méthodes d'évaluation : axe-core 4.11 en CI sur 12 écrans (tags WCAG
2.0/2.1 A+AA, rejoué propre le 2026-12-18), axe en Chromium réel
(2026-12-16), tests de contraste par tokens sur 14 thèmes, parcours
clavier automatisé en Chromium 36/36 (2026-12-17), session VoiceOver
iPhone réelle (2026-12-16), lecture de code ciblée (2026-12-18).
Non encore évalué : lecteur d'écran desktop, zoom/reflow, couleurs
forcées, Keycloak, desktop Tauri, exports.

## WCAG 2.2 niveau A

| Critère | Niveau | Remarques (2026-12-18) |
| --- | --- | --- |
| 1.1.1 Contenu non textuel | Partially Supports | Icônes et boutons nommés (57 IconButtons audités), landing avec alternatives ; contenu des pads canvas et du graphe sans alternative textuelle |
| 1.2.1 Audio/vidéo seul (préenregistré) | Not Applicable | Pas de média préenregistré produit ; médias importés par l'utilisateur hors périmètre |
| 1.2.2 Sous-titres (préenregistré) | Not Applicable | Idem ; pas de lecteur vidéo produit |
| 1.2.3 Audiodescription ou média de remplacement | Not Applicable | Idem |
| 1.3.1 Information et relations | Partially Supports | Landmarks, titres, listes, tableau base de données en `<table>` ; relations dans canvas/graphe/Gantt non exposées |
| 1.3.2 Ordre séquentiel logique | Partially Supports | Ordre de tabulation vérifié par parcours automatisé ; ordre de lecture lecteur d'écran desktop non entendu |
| 1.3.3 Caractéristiques sensorielles | Partially Supports | Instructions par libellés ; revue systématique non faite |
| 1.4.1 Utilisation de la couleur | Partially Supports | Kanban/Gantt doublés de libellés ; couleurs libres utilisateur et légendes à re-vérifier écran par écran |
| 1.4.2 Contrôle du son | Not Applicable | Aucun son automatique connu |
| 2.1.1 Clavier | Partially Supports | Parcours principal complet au clavier prouvé ; dessin canvas, glisser Gantt et graphe sans équivalent complet |
| 2.1.2 Pas de piège au clavier | Supports | Pièges limités aux dialogues modaux, Échap et restauration du focus testés (parcours 2026-12-17) |
| 2.1.4 Raccourcis clavier caractère seul | Not Evaluated | Raccourcis en combinaisons (Cmd+K…) ; inventaire caractère-seul et désactivation à vérifier, Monaco inclus |
| 2.2.1 Réglage du délai | Partially Supports | Pas de délai produit ; expiration de session Keycloak et avertissement non évalués |
| 2.2.2 Mettre en pause, arrêter, masquer | Partially Supports | `prefers-reduced-motion` global ; pomodoro et animations ponctuelles non inventoriés |
| 2.3.1 Pas plus de trois flashs | Supports | Aucun contenu clignotant produit connu |
| 2.4.1 Contourner des blocs | Supports | Lien d'évitement premier arrêt de tabulation, landmarks étiquetés |
| 2.4.2 Titre de page | Supports | Titre par vue ajoutée le 2026-12-18 (pad/dashboard/graphe/chat), testé ; avant : titre statique |
| 2.4.3 Parcours du focus | Partially Supports | Vérifié sur le parcours automatisé ; pas sur tous les pads |
| 2.4.4 Fonction du lien (selon le contexte) | Partially Supports | Échantillon axe propre ; revue des intitulés hors contexte non faite |
| 3.1.1 Langue de la page | Supports | `<html lang>` synchronisé avec la langue d'interface, testé (fr/en/de/es/zh-CN) |
| 3.2.1 Au focus | Supports | Aucun changement de contexte au focus connu sur l'échantillon |
| 3.2.2 À la saisie | Partially Supports | Sauvegarde automatique sans changement de contexte ; revue complète non faite |
| 3.3.1 Identification des erreurs | Partially Supports | Erreurs annoncées (toasts role alert/status) ; identification champ par champ non systématique |
| 3.3.2 Étiquettes ou instructions | Partially Supports | Étiquettes réelles sur l'échantillon ; formulaires hors échantillon non audités |
| 4.1.2 Nom, rôle et valeur | Partially Supports | Composants ARIA testés (palette, dialogues, selects) ; widgets visuels (canvas/graphe/Gantt) partiels |

## WCAG 2.2 niveau AA

| Critère | Niveau | Remarques (2026-12-18) |
| --- | --- | --- |
| 1.2.4 Sous-titres (en direct) | Not Applicable | Pas de direct produit |
| 1.2.5 Audiodescription (préenregistré) | Not Applicable | Pas de vidéo préenregistrée produit |
| 1.3.4 Orientation | Supports | Interface responsive portrait/paysage, pas de verrouillage d'orientation connu |
| 1.3.5 Identifier la finalité de la saisie | Partially Supports | `autocomplete` non audité ; identifiants hébergés par Keycloak |
| 1.4.3 Contraste (minimum) | Partially Supports | AA corrigé et verrouillé par tests (tokens, 14 thèmes ; Chromium clair/sombre marque 2026-12-16) ; pas chaque surface × thème en navigateur, couleurs utilisateur exclues |
| 1.4.4 Redimensionnement du texte | Not Evaluated | Zoom 200 % non mesuré |
| 1.4.5 Texte sous forme d'image | Supports | Texte réel partout dans l'interface ; captures de la landing doublées de légendes |
| 1.4.10 Redistribution (reflow) | Not Evaluated | 320 px CSS / zoom 400 % non mesurés ; responsive mobile existant mais pas la preuve reflow |
| 1.4.11 Contraste des éléments non textuels | Partially Supports | Anneau de focus violet visible ; bordures de champs et icônes non mesurées systématiquement |
| 1.4.12 Espacement du texte | Not Evaluated | Non testé |
| 1.4.13 Contenu au survol ou au focus | Not Evaluated | Infobulles et aperçus au survol non audités (rejetable/survolable/persistant) |
| 2.4.5 Accès multiples | Supports | Dashboard, sidebar, recherche et Cmd+K |
| 2.4.6 En-têtes et étiquettes | Partially Supports | Titres et étiquettes descriptifs sur l'échantillon ; revue complète non faite |
| 2.4.7 Visibilité du focus | Supports | `:focus-visible` global, vérifié à chaque étape du parcours clavier automatisé |
| 2.4.11 Focus non masqué (minimum) | Not Evaluated | En-têtes fixes et panneaux superposés non mesurés |
| 2.5.1 Gestes du pointeur | Partially Supports | Kanban avec alternative simple ; canvas/graphe/Gantt en gestes complexes |
| 2.5.2 Annulation du pointeur | Not Evaluated | Non testé |
| 2.5.3 Étiquette dans le nom | Partially Supports | Boutons icônes nommés ; concordance libellé visible / nom accessible non auditée (contrôle vocal) |
| 2.5.4 Actionnement par le mouvement | Not Applicable | Aucune fonction par mouvement d'appareil connue |
| 2.5.7 Mouvements de glisser | Partially Supports | Kanban : alternative par dialogue prouvée ; Gantt et canvas : pas d'alternative au glisser |
| 2.5.8 Taille de la cible (minimum) | Partially Supports | Boutons icônes 36 × 36 px (≥ 24 px) ; puces, liens denses et poignées non mesurés |
| 3.1.2 Langue d'un passage | Partially Supports | Langue d'interface déclarée ; passages en autre langue dans les contenus non balisés automatiquement |
| 3.2.3 Navigation cohérente | Supports | Sidebar et navigation stables d'un écran à l'autre |
| 3.2.4 Identification cohérente | Supports | Mêmes libellés pour mêmes fonctions sur l'échantillon (i18n centralisée) |
| 3.2.6 Aide cohérente | Partially Supports | Aide raccourcis Cmd+/ partout ; pas de page d'aide/contact au sens RGAA dans l'app |
| 3.3.3 Suggestion après une erreur | Partially Supports | Messages d'erreur présents ; suggestions de correction non systématiques |
| 3.3.4 Prévention des erreurs (juridique, financier, données) | Partially Supports | Confirmations et annulation (undo) sur suppressions ; pas d'engagement juridique/financier dans le produit |
| 3.3.7 Saisie redondante | Partially Supports | Peu de ressaisie dans les parcours ; revue formelle non faite |
| 3.3.8 Authentification accessible (minimum) | Partially Supports | Pas de captcha produit, MFA TOTP optionnelle ; parcours Keycloak et test cognitif non évalués |
| 4.1.3 Messages de statut | Supports | Toasts et déplacements kanban annoncés en live regions, testés ; pas de double annonce |

Critère 4.1.1 (analyse syntaxique) : retiré de WCAG 2.2, non repris.
Aucun critère n'est noté « Does Not Support » à ce stade : les surfaces
canvas/graphe sont des exceptions dans des critères par ailleurs
partiellement satisfaits, et elles sont listées comme contenus non
accessibles dans la déclaration modèle. Si un audit complet juge ces
surfaces centrales pour l'usage visé, plusieurs « Partially » devront
être abaissés : c'est une décision d'audit, pas de ce brouillon.

## EN 301 549 (chapitres hors WCAG web)

| Chapitre | Niveau | Remarques (2026-12-18) |
| --- | --- | --- |
| 5 Exigences génériques | Partially Supports | Fonctions d'accessibilité du produit documentées ici ; activation sans interférence avec les technologies d'assistance non testée au-delà de VoiceOver iPhone |
| 6 Communication vocale bidirectionnelle | Not Applicable | Pas de fonction d'appel |
| 7 Traitement vidéo | Not Applicable | Pas de lecteur vidéo produit |
| 8 Matériel | Not Applicable | Logiciel auto-hébergé, pas de matériel fourni |
| 9 Web | Voir tables WCAG | EN 301 549 v3.2.1 renvoie à WCAG 2.1 AA ; cette grille vise 2.2 AA, plus strict |
| 10 Documents non-web | Not Evaluated | Exports (ZIP, formats ouverts, PDF éventuels) non audités comme documents |
| 11 Logiciel | Not Evaluated | Client desktop Tauri non signé et app web comme logiciel : interaction avec les réglages d'accessibilité de l'OS non testée |
| 12 Documentation et support | Partially Supports | Documentation produit et ce dossier ; formats accessibles de la documentation et canal de support accessibilité à formaliser par le déployeur |
| 13 Services de relais | Not Applicable | Sans objet |

## Mise à jour de cette grille

À chaque audit ou lot d'accessibilité : dater, indiquer le commit ou la
release, ne relever un niveau qu'avec la preuve correspondante
(rapport, session, mesure), et garder les exceptions écrites. Une
grille sans date ni périmètre ne vaut rien en réponse à un marché.
