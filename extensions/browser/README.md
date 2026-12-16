# Alcove Capture — extension navigateur (web clipper, #66)

Clippe la page courante dans ton instance Alcove, depuis Chrome, Edge ou
Firefox (Manifest V3, un seul code pour les trois) :

- **Sélection** : le texte sélectionné (modifiable avant envoi), conservé
  tel quel.
- **Page** : le texte nettoyé de la page (titres, paragraphes, listes,
  citations ; navigation et chrome de page retirés), extrait localement
  dans l'onglet. Si l'extraction est trop maigre, l'extension envoie
  l'URL seule et le serveur extrait la page (pipeline protégé SSRF).
- **Écran** : capture de l'onglet visible en JPEG (réduite si besoin),
  avec aperçu avant envoi.
- **Destination** : nouveau pad, ou ajout en section à la fin d'un pad
  document existant choisi dans la liste (titres uniquement).

## Authentification

Token API scopé `capture:write` uniquement (Alcove → Réglages → Tokens
API → permission « Capturer »). Aucun mot de passe n'est demandé ni
stocké. Ce scope peut créer des pads de capture, lister les titres des
pads de destination et y ajouter un clip ; il ne peut ni lire le
contenu des pads, ni le remplacer, le supprimer ou le partager.
Révocation immédiate depuis les réglages.

L'URL d'instance et le token vivent dans `chrome.storage.local` et ne
sont envoyés qu'à l'instance configurée. L'extension ne demande l'accès
hôte que pour cette origine, au moment de l'enregistrement
(`optional_host_permissions`) ; permissions de base : `activeTab`,
`scripting`, `storage`.

## Installation manuelle (non publiée sur les stores)

1. Crée le token `capture:write` (voir ci-dessus).
2. Chrome/Edge : `chrome://extensions` → mode développeur → « Charger
   l'extension non empaquetée » → ce dossier.
   Firefox : `about:debugging#/runtime/this-firefox` → « Charger un
   module complémentaire temporaire » → `manifest.json` de ce dossier
   (temporaire, à recharger à chaque redémarrage).
3. Clique l'icône Alcove, ouvre « Instance et token », colle l'URL de
   ton instance et le token, **Enregistrer**, puis clippe.

## Développement

- `clipper-core.js` : logique pure (normalisation, formatage du texte
  nettoyé, payload, idempotence), testée par `clipper-core.test.mjs`
  (`node --test extensions/browser/clipper-core.test.mjs`, zéro
  dépendance).
- `popup.js` : UI + appels `chrome.*` + API `POST /api/v1/capture`,
  `GET /api/v1/capture/destinations` (voir `docs/API.md`).
- `./package.sh` : produit les zips Chrome et Firefox dans `dist/`
  (même contenu, hors tests et docs).
- Soumission stores : voir `STORE_SUBMISSION.md` (checklist, rien n'est
  soumis automatiquement).
