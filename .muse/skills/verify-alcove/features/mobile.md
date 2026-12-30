# Mobile

## Quoi existe
PWA offline des pads ouverts, dashboard et kanban téléphone, share
target, cibles tactiles 44 px, garde-fou mobile CI, iPhone validé par
Guilhem le 2026-12-27.

## Comment l'utilisateur y arrive
Navigateur téléphone ou PWA installée, partage système vers Alcove.

## Comment l'agent conduit
Viewport 390×844 et 360, tactile émulé, capturer dashboard, pad, kanban,
menu du lot. Vérifier zéro débordement horizontal, cibles 44 px, clavier
qui ne cache pas le champ actif. Garde-fou : node scripts/check-mobile-guardrail.mjs
si CSS touché. Émulation ne vaut pas iPhone réel : le dire dans le rapport.

## Ce qui ment d'habitude
Desktop rétréci pris pour du mobile. Capture 390 propre, 360 cassé.
Offline prouvé en coupant le réseau du navigateur, pas sur vrai téléphone.
