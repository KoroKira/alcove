# Alcove Desktop (Tauri 2) — rapport de faisabilité

Issue #65, mesuré le 2026-12-17 sur `main` (8b97d5f). Décision produit déjà
prise par Guilhem : client léger **non signé, entre amis**, pas de budget
signature. Ce rapport dit ce qui est prouvé, ce qui est estimé et ce qui
manque. Aucun chiffre marketing : « mesuré » = produit par le build décrit
ci-dessous, « estimé » = ordre de grandeur documenté, à revérifier avant
toute dépense.

## Verdict

**Go pour le client léger entre amis, no-go en l'état pour une distribution
publique ou un store.** Le build Linux est prouvé et l'artefact se lance,
mais deux lacunes bloquent un usage réel par un ami non technique :

1. **Le login passe par un popup `window.open`** (`AuthDialog.tsx` ouvre
   `/api/auth/login?popup=1`). Tauri refuse les nouvelles fenêtres par
   défaut (`onNewWindow: deny`) et le shell ne configure aucun handler :
   le bouton « Se connecter » ne peut donc pas aboutir dans l'app telle
   quelle. Non testé en GUI avec une vraie session Keycloak, mais le
   mécanisme par défaut est documenté et aucun code ne le contourne.
   Correctif à faire et à tester sur chaque OS : autoriser les popups
   scopés aux origines Alcove/Auth (`onNewWindow` en config Tauri ≥ 2.13
   ou handler Rust `on_new_window`), ou basculer le login en redirection
   pleine fenêtre quand l'app tourne dans Tauri. Même cause : tous les
   liens `target="_blank"` / `window.open` de l'app web sont morts dans
   le shell actuel.
2. **Aucune signature** : SmartScreen (Windows) et Gatekeeper (macOS)
   avertiront ou bloqueront. Accepté entre amis, rédhibitoire en public
   (voir coûts plus bas).

Le reste (offline, push, plugins) est listé en lacunes assumées, pas en
bloqueurs pour un test entre amis.

## Ce que l'app embarque réellement

- Une seule page locale (`desktop/src/index.html`, ~1,5 Ko) : champ URL du
  serveur (défaut `https://app-alcove.codicam.fr`, mémorisée en
  `localStorage`), bouton qui navigue la webview vers l'instance distante.
- **Le frontend Alcove n'est pas bundlé** : après le clic, tout vient du
  réseau (HTML/JS/CSS, API, WebSocket, Keycloak). Aucune donnée, aucun
  secret, aucune logique métier dans le binaire.
- Rust minimal : `tauri` 2 + `serde`/`serde_json` (inutilisés par le code
  actuel), `main.rs` de 6 lignes, **zéro plugin Tauri**.
- Webview système, pas de Chromium embarqué : WebView2 (Windows),
  WKWebView (macOS), WebKitGTK 4.1 (Linux). Le rendu peut donc différer
  d'un OS à l'autre ; seul Linux a été exercé ici.
- Capabilities : `core:default` accordé à la fenêtre `main` **et aux
  origines distantes** `app-alcove.codicam.fr` / `demo-alcove.codicam.fr`.
  `core:default` couvre notamment menu, tray, window, event, image, path
  (vérifié dans le manifeste ACL généré au build). Le lanceur n'utilise
  aucun IPC : cette surface est inutile et devrait être retirée (au
  minimum le bloc `remote`) avant toute distribution. `csp: null` aussi :
  à resserrer pour la page locale.
- Pas de `Cargo.lock` ni de `package-lock.json` avant ce lot : les
  versions résolues flottaient (`tauri = "2"`, `@tauri-apps/cli: ^2`).
  Les deux lockfiles du build mesuré sont désormais versionnés, et
  `desktop/.gitignore` couvre `target/` et `gen/`.

## Build prototype prouvé : Linux x86_64

Environnement de mesure : conteneur `node:22` (Debian 12) sur node-01,
rien installé sur l'hôte. Dépendances système du build (mêmes paquets que
`.github/workflows/desktop.yml`, plus `libgtk-3-dev`/`libsoup-3.0-dev`/
`libjavascriptcoregtk-4.1-dev` explicites) : `libwebkit2gtk-4.1-dev`
(2.50.6), `libappindicator3-dev`, `librsvg2-dev`, `patchelf`,
`build-essential`, `libssl-dev`. Toolchain : Node 22.24.0, rustc/cargo
1.100.1 stable, tauri-cli 2.13.1, crate `tauri` 2.13.1, `wry` 0.58.2,
`tao` 0.38.0, 378 crates au total dans le `Cargo.lock` généré.

**Bug trouvé par ce premier build réel** : `desktop/src-tauri/icons/icon.png`
était en RGB (copie de `src/frontend/public/icon-512.png`), Tauri exige du
RGBA et la compilation échouait sur `generate_context!()`. Le workflow
GitHub Actions `desktop.yml` n'aurait donc pas pu produire d'artefact en
l'état, sur aucune plateforme. Icône convertie en RGBA (alpha opaque,
aucune perte visuelle) dans ce lot.

Mesuré, build propre (aucun cache cargo/npm) :

| Étape | Durée mesurée |
|---|---|
| apt (deps WebKitGTK/GTK) | 122 s |
| rustup stable (profil minimal) | 7 s |
| `npm install` (CLI Tauri seule) | ~2 s |
| `tauri build --bundles deb,appimage` | 101 s (compilation release 70 s, bundling + téléchargement linuxdeploy ~31 s) |
| **Total conteneur** | **~3 min 52 s** |

Rebuild incrémental (cache chaud, seul le crate `alcove-desktop`
recompilé) : 58 s bundling inclus. Le dossier `target/` pèse 1,6 Go,
`node_modules/` 21 Mo : c'est le coût disque d'un poste de build, pas de
l'artefact.

Artefacts mesurés (version 0.1.0, amd64) :

| Artefact | Taille | Dépendances runtime |
|---|---|---|
| Binaire `alcove-desktop` | 14 830 000 o (14,1 Mio), non strippé (aucun profil release custom) | libs système (voir ci-dessous) |
| `Alcove_0.1.0_amd64.deb` | 3 728 182 o (3,56 Mio), installé 14 728 Kio | `Depends: libwebkit2gtk-4.1-0, libgtk-3-0` (déclarées par le bundler) |
| `Alcove_0.1.0_amd64.AppImage` | 99 387 896 o (94,8 Mio) | embarque WebKitGTK/GTK ; exige FUSE (ou extraction) et une glibc ≥ celle du build (Debian 12 : 2.36) |

Le `.deb` est le format honnête pour Debian/Ubuntu 22.04+ : petit parce
que WebKitGTK est système. L'AppImage paie 95 Mio pour porter son
WebKitGTK ; ce n'est pas « quelques Mo » comme le README le laissait
entendre pour Linux hors `.deb`. Sur Windows/macOS, la webview est
système aussi : l'installeur devrait rester de l'ordre du binaire
(estimé 4–15 Mio, **non mesuré** : aucun build Windows/macOS n'a été
exécuté dans ce lot, le workflow `desktop.yml` est seulement relu —
matrice windows/macos/ubuntu-22.04, `workflow_dispatch` manuel,
artefacts non signés, cohérent avec la décision produit).

Test de l'artefact : le binaire release a été lancé sous Xvfb dans le
conteneur de build ; processus vivant après 12 s et capture d'écran
vérifiée à l'œil : la page lanceur s'affiche (titre Alcove violet
#AFA9EC, champ URL pré-rempli, bouton « Ouvrir Alcove »). **Non testé** :
clic vers l'instance, login Keycloak (voir bloqueur popup), session
persistante entre redémarrages, comportement sur un vrai bureau Linux
(Wayland/X11, tray, HiDPI). Le `.deb` n'a pas été installé sur une
machine propre ; son contenu a été inspecté (`dpkg-deb -I/-c` : binaire,
icône hicolor 512, `Alcove.desktop`, plugin GStreamer asset).

## Plugins Tauri : utilisés vs disponibles

Utilisés : **aucun**. Disponibles (officiels, Tauri 2) et pertinents ici,
par ordre d'utilité probable :

| Plugin | Apport pour Alcove | Coût / risque |
|---|---|---|
| `notification` | notifications OS depuis l'app | permission à accorder ; ne crée pas de push (voir ci-dessous) |
| `updater` | mise à jour in-app signée (clé minisign) | héberger un endpoint de releases ; inutile tant que distribution = lien direct entre amis |
| `single-instance` | éviter les fenêtres en double | faible |
| `window-state` | rouvrir taille/position | faible |
| `deep-link` | `alcove://pad/...` depuis le navigateur/mail | enregistrement schéma par OS, à tester |
| `autostart` | lancement au login | opt-in seulement |
| `store` | préférences persistantes hors `localStorage` webview | faible ; remplace proprement l'URL mémorisée |
| `opener` | ouvrir les liens externes dans le navigateur système | nécessaire si on ne veut pas naviguer la webview hors instance |
| `dialog` + `fs` | import/export de fichiers natifs | surface de permissions réelle ; seulement si le frontend distant doit y accéder, ce qui rouvre la question IPC distant |

Chaque plugin ajouté exige ses permissions dans les capabilities. Tant
que le contenu est distant, la règle devrait rester : **aucune permission
IPC pour l'origine distante** ; les plugins se pilotent depuis le shell
local ou pas du tout.

## Lacunes offline

- Le lanceur local s'affiche hors ligne ; tout le reste exige le réseau :
  pas de frontend bundlé, pas de données locales, pas de file de
  synchronisation. Serveur injoignable = page d'erreur de la webview,
  sans message Alcove ni bouton réessayer dans le shell.
- L'app web a un vrai mode offline PWA (service worker Workbox : shell
  précaché, lecture de pads en cache NetworkFirst borné, voir
  `src/frontend/vite.config.mts`), mais **rien ne prouve qu'il fonctionne
  dans les webviews Tauri** : service workers et Cache Storage dépendent
  du moteur (WebKitGTK/WKWebView/WebView2) et du profil webview de l'app,
  non testés ici. À ne pas promettre avant un test par OS.
- Pour un offline desktop réel, il faudrait bundler le frontend dans
  l'app (build Vite en `frontendDist`, API pointant sur l'instance) et
  décider du stockage local (cache HTTP, SQLite via plugin `sql`) : c'est
  un autre produit que le lanceur actuel, avec sa propre surface de
  mise à jour (le frontend bundlé vieillit entre deux releases desktop,
  là où le lanceur distant est toujours à jour).

## Lacunes push notifications

- État actuel : **aucun push**. Le centre de notifications est in-app
  (cloche, lu/non lu) ; la seule notification OS du code web est le
  Pomodoro (`new Notification(...)` dans la page, onglet ouvert). Aucun
  Web Push (pas de VAPID, pas d'abonnement, pas d'envoi côté backend
  relevé dans le code), aucun plugin `notification` côté desktop.
- App ouverte : un plugin `notification` + l'événement temps réel
  existant (WebSocket) suffiraient pour des notifications OS quand l'app
  tourne, y compris réduite. Travail estimé : petit côté shell, moyen
  côté frontend (détecter Tauri, demander la permission, ne pas doubler
  la cloche in-app).
- App fermée : il faut un vrai canal push par plateforme — APNs (macOS/
  iOS, exige le compte Apple Developer payant et l'entitlement),
  WNS/FCM selon plateforme — plus le backend d'enregistrement des
  appareils et d'envoi. C'est un chantier, pas un plugin : à ne lancer
  que si le desktop devient un canal principal.
- Sur le web/PWA, le Web Push resterait le chemin le moins cher, mais il
  n'existe pas encore côté serveur.

## Règles stores et signature (chiffré, vérifié 2026-12-17)

Décision en vigueur : non signé entre amis. Voici ce que coûterait chaque
sortie de ce régime, pour décider en connaissance de cause :

| Canal | Coût | Conditions qui comptent ici |
|---|---|---|
| Linux `.deb` / AppImage direct | 0 € | aucune signature exigée ; l'utilisateur fait confiance au lien. Un dépôt apt signé serait un plus, pas une obligation |
| Windows direct non signé | 0 € | SmartScreen « éditeur inconnu », contournable par l'utilisateur ; acceptable entre amis seulement |
| Windows, SignPath Foundation | 0 € si accepté | projets open source sous licence OSI, builds CI vérifiables, approbation manuelle de chaque release, éditeur affiché « SignPath Foundation » (pas Guilhem) |
| Windows, certificat OV | ~130–300 $/an (fourchettes vendeurs vérifiées déc. 2026 ; clé en token/cloud HSM, validité max 460 jours depuis mars 2026) | réputation SmartScreen à construire ; l'EV ne donne plus de passe-droit SmartScreen, inutile de payer le premium |
| Windows, Microsoft Store | inscription gratuite (nouveau flux individuel, vérification d'identité) ; Microsoft signe le MSIX | packaging MSIX à produire (le bundler Tauri fait du NSIS/MSI, pas du MSIX clé en main), certification, fiche store ; mises à jour gérées par le Store |
| Windows, Azure Artifact Signing | 9,99 $/mois | individus éligibles USA/Canada seulement à ce jour : pas applicable à un individu en France |
| macOS direct signé + notarisé | Apple Developer Program 99 $/an | certificat Developer ID + hardened runtime + notarisation ; sans ça, Gatekeeper bloque (depuis macOS Sequoia, le Ctrl-clic ne contourne plus ; reste `xattr` en terminal, pas grand public) |
| Mac App Store / iOS App Store | même 99 $/an | review Apple ; risque réel de rejet « fonctionnalité minimale » (guideline 4.2) pour un simple wrapper d'instance distante, surtout sur invitation |
| Google Play (si mobile un jour) | 25 $ une fois | compte personnel récent : test fermé 12 testeurs pendant 14 jours avant production ; AAB signé, target API récent imposé |
| Mobile Tauri (iOS/Android) | — | aucun projet mobile dans le repo (`gen/apple`, `gen/android` absents) ; Xcode/macOS requis pour iOS, SDK Android pour Android ; non évalué au-delà de ce constat |

## Recommandation et suite minimale

1. **Corriger le popup de login** et le prouver en GUI sur au moins un OS
   (login Keycloak complet dans l'app, session après redémarrage, liens
   externes). Sans ça, l'artefact est un lanceur qui ne peut pas se
   connecter.
2. **Retirer l'IPC distant** (`remote` dans les capabilities) et poser
   une CSP sur la page locale ; ajouter `single-instance` et
   `window-state` si on y touche.
3. Lancer une fois le workflow `desktop.yml` (manuel, artefacts non
   signés) pour prouver Windows/macOS et mesurer leurs tailles réelles,
   puis mettre ce rapport à jour avec les chiffres mesurés.
4. Rester non signé entre amis tant qu'il n'y a pas de distribution
   publique ; le jour venu, SignPath (Windows) + Apple Developer
   99 $/an (macOS) sont les deux seuls budgets à arbitrer, le Microsoft
   Store étant l'alternative gratuite côté Windows au prix du packaging
   MSIX et de la certification.
5. Offline et push : ne rien promettre ; les traiter seulement si le
   desktop devient un canal d'usage quotidien, en commençant par tester
   le service worker PWA dans chaque webview.
