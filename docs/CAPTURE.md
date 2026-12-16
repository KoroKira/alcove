# Capture zéro friction

Quatre façons d'envoyer quelque chose dans Alcove sans ouvrir l'app,
toutes branchées sur le même endpoint `POST /api/v1/capture`
(voir [API.md](API.md)). Le résultat est toujours un pad document privé,
tagué `capture`, avec sa provenance (`source_url`, `source_type`,
`ingested_at`) quand il vient d'une page.

Règle commune : si tu envoies du **texte** (sélection, note, texte de
page nettoyé) ou une **capture d'écran**, c'est conservé tel quel et la
page n'est pas re-téléchargée. Si tu envoies seulement une **URL**, le
serveur récupère la page et en extrait le contenu (même pipeline que
« Ajouter depuis un lien », protégé SSRF).

## 1. Bookmarklet (desktop, zéro installation)

Dans Alcove : menu → **Bookmarklet « Enregistrer »**, glisse le bouton
dans ta barre de favoris. Sur n'importe quelle page, un clic capture la
page ; si tu as sélectionné du texte avant, seule la sélection est
capturée. Utilise ta session Alcove existante, aucun token.

## 2. Partage mobile (PWA)

Installe Alcove sur ton téléphone (menu du navigateur → « Ajouter à
l'écran d'accueil » / « Installer l'application »). Alcove apparaît
ensuite dans le menu **Partager** du navigateur et des autres apps :
partager un lien ou du texte ouvre la page de capture, qui enregistre
immédiatement. Re-partager le même lien ne crée pas de doublon
(clé d'idempotence dérivée du contenu).

## 3. Extension navigateur (Chrome / Edge / Firefox)

L'extension minimale vit dans [`extensions/browser/`](../extensions/browser/)
du dépôt. Elle n'est pas publiée sur les stores : installation manuelle.

1. Dans Alcove : **Réglages → Tokens API → Créer un token**, nom
   « Extension navigateur », permission **Capturer** uniquement
   (scope `capture:write`), expiration au choix. Copie le secret
   (affiché une seule fois).
2. Chrome/Edge : `chrome://extensions` → active le **mode développeur**
   → **Charger l'extension non empaquetée** → choisis le dossier
   `extensions/browser/`.
   Firefox : `about:debugging#/runtime/this-firefox` → **Charger un
   module complémentaire temporaire** → choisis
   `extensions/browser/manifest.json` (temporaire : à recharger à
   chaque redémarrage de Firefox).
3. Clique l'icône Alcove, ouvre **Instance et token**, colle l'URL de
   ton instance (ex. `https://app-alcove.codicam.fr`) et le token,
   **Enregistrer** (le navigateur demande l'accès à cette seule
   origine), puis clippe n'importe quelle page.

Trois modes : **Sélection** (texte sélectionné, modifiable), **Page**
(texte nettoyé extrait localement dans l'onglet ; repli extraction
serveur si la page est trop maigre) et **Écran** (capture de l'onglet
visible en JPEG, avec aperçu). La **destination** se choisit dans le
popup : nouveau pad, ou ajout en section à la fin d'un pad document
existant (liste des titres via `GET /api/v1/capture/destinations`,
contenu jamais exposé). Détails et développement :
[`extensions/browser/README.md`](../extensions/browser/README.md) ;
checklist de soumission stores (rien n'est soumis) :
[`STORE_SUBMISSION.md`](../extensions/browser/STORE_SUBMISSION.md).

Le token `capture:write` peut créer des pads de capture, lister les
titres de destination et ajouter un clip à un pad choisi : il ne peut
ni lire le contenu de tes pads, ni le remplacer, le supprimer ou le
partager. Aucun mot de passe n'est demandé ni stocké. Le token reste
dans le navigateur et n'est envoyé qu'à ton instance. Révocation
immédiate depuis Réglages → Tokens API.

## 4. Script / raccourci (API)

```bash
curl -X POST "$ALCOVE_URL/api/v1/capture" \
  -H "Authorization: Bearer $ALCOVE_CAPTURE_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: mon-raccourci-1" \
  -d '{"url": "https://example.com/article"}'
# ou du texte :  -d '{"text": "Une idée", "title": "Idée"}'
```

## Page de capture directe

`https://<ton-instance>/capture` accepte `?url=…&text=…&title=…`
(c'est la cible du bookmarklet et du partage mobile) et, sans
paramètres, affiche un petit formulaire URL/texte. L'ancien format
bookmarklet `/?add=<url>` continue de fonctionner.
