# Funnel local opt-in des gestes de création (#344)

Alcove peut compter, **sur l'appareil de l'utilisateur seulement**, par
quel point d'entrée les pages et documents sont créés, pour vérifier
que les gestes de création sont découvrables. C'est désactivé par
défaut et s'active dans **Paramètres → Gestes de création (mesure
locale)**.

## Ce qui est stocké, et où

Uniquement dans le `localStorage` du navigateur courant, sous deux
clés :

- `alcove_creation_funnel_optin` : présente (`1`) seulement si
  l'utilisateur a activé l'interrupteur.
- `alcove_creation_funnel_v1` : un agrégat borné contenant le jour du
  premier enregistrement (AAAA-MM-JJ, rien de plus précis) et, par
  point d'entrée d'une liste fermée (tableau de bord, fenêtre Ajouter,
  palette de commandes, choix de modèle, barre latérale/Dessiner,
  barre mobile, raccourci clavier) :
  - le nombre de créations par type (page de dessin, document,
    kanban, Gantt, LaTeX, base de données, note du jour, modèle) ;
  - le nombre d'abandons (dialogue/modale fermé explicitement sans
    création ; choisir une autre action ou ouvrir un pad existant ne
    compte pas comme abandon) ;
  - la somme et le nombre de durées entre l'ouverture du
    dialogue/modale et la création, chaque durée plafonnée à
    10 minutes, pour afficher une durée moyenne.

Il n'y a aucun journal d'événements bruts : seuls ces compteurs
existent, et ils saturent au lieu de croître sans borne.

## Ce qui n'est jamais stocké ni envoyé

- Aucun envoi réseau, serveur ou tiers, jamais : le code
  (`src/frontend/src/lib/creationFunnel.ts`) n'effectue aucune requête.
- Aucune donnée personnelle, aucun identifiant utilisateur ou de pad,
  aucun titre, aucun contenu, aucune date précise d'événement.
- Opt-in désactivé (défaut) : les fonctions d'enregistrement
  n'écrivent rien du tout (prouvé par test unitaire).

## Effacer, désactiver

- **Effacer les compteurs locaux** (Paramètres) supprime l'agrégat.
- Désactiver l'interrupteur arrête immédiatement tout enregistrement
  et retire la clé d'opt-in ; l'agrégat déjà présent reste visible
  jusqu'à effacement explicite.
- Vider les données du site dans le navigateur supprime aussi les
  deux clés.

## Couverture et limites honnêtes

Couverts : tableau de bord (dessin, modèles), fenêtre Ajouter,
palette de commandes (Cmd+K), choix de modèle (dialogue Nouveau
document : bouton Nouvelle note, page vide, ou Cmd+N si le direct
par défaut est désactivé dans Paramètres), barre latérale (bouton
Dessiner, création dans un
dossier, menu contextuel), barre mobile (Dessiner, Ajouter),
raccourcis dessin/note du jour. Non couverts notamment : créations
depuis l'onboarding, le menu du canvas, les imports/captures, l'API
et les agents. Le rapport est donc l'agrégat affiché dans Paramètres
sur la période depuis le premier enregistrement, à lire comme un
signal local, pas comme une statistique exhaustive.

Ce document décrit un comportement technique ; il ne constitue aucune
revendication de conformité.
