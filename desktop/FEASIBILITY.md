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

1. ~~**Le login passe par un popup `window.open`**~~ **Corrigé le
   2026-12-17** (voir « Correctif login » plus bas) : dans le shell,
   `AuthDialog` bascule en redirection pleine fenêtre
   (`/api/auth/login`, retour `/` après Keycloak, même flux que le
   logout) et le shell configure un handler Rust `on_new_window` pour
   tous les autres `window.open` / `target="_blank"`. Reste non prouvé :
   un login complet avec de vrais identifiants dans l'app, la session
   après redémarrage, et le comportement Windows/macOS.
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
- Rust : `tauri` 2 + `serde`/`serde_json` (inutilisés) + le plugin
  officiel `opener` (depuis le correctif login, piloté uniquement côté
  Rust : aucune permission opener dans les capabilities, donc le JS
  local ou distant ne peut pas l'invoquer).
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

Utilisés : **`opener`** (depuis le correctif login ci-dessous, côté Rust uniquement). Disponibles (officiels, Tauri 2) et pertinents ici,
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

1. ~~**Corriger le popup de login**~~ Fait le 2026-12-17 sur Linux
   (voir ci-dessous). Reste à prouver en GUI : login Keycloak complet
   avec identifiants dans l'app, session après redémarrage, et le même
   parcours sur Windows/macOS.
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

## Correctif login (2026-12-17, issue #65)

Deux mécanismes complémentaires, parce qu'aucun des deux seul ne suffit :

- **Login en redirection pleine fenêtre dans le shell.** `AuthDialog`
  détecte Tauri (`__TAURI_INTERNALS__`, injecté dans toutes les webviews
  y compris distantes, vérifié en GUI sur origine distante) et navigue la
  fenêtre principale vers `/api/auth/login` sans `popup=1` : Keycloak,
  puis callback `return_mode=default`, redirection `/`, session dans le
  cookie jar de l'app. C'est le seul flux garanti sur les trois OS.
  Ouvrir l'auth dans le navigateur système authentifierait le
  navigateur, pas l'app (cookie jars séparés, pas d'événement
  `storage` de retour). Le flux web est inchangé (popup + storage).
- **Handler Rust `on_new_window`** sur la fenêtre principale (créée en
  code depuis la config, `create: false`) et sur chaque fenêtre fille :
  origines Alcove/Auth (`app-`/`demo-`/`auth-alcove.codicam.fr`) et
  origine de l'instance en cours → fenêtre Tauri fille construite avec
  les `NewWindowFeatures` (webview liée Linux, même environnement
  Windows, même configuration macOS : cookies/localStorage partagés) ;
  autres http(s) et `mailto:`/`tel:` → navigateur système via le plugin
  `opener` ; `about:blank` → fenêtre fille (export PDF) ; tout le reste
  (`javascript:`, `data:`, `file:`, `magnet:`…) → refusé. La config
  `onNewWindow` de Tauri 2.13 a été écartée : elle ne sait pas router
  l'externe vers le navigateur système, et `allowTauriWindow` restreint
  la navigation de la fille à la liste d'URL, ce qui casserait une
  redirection Keycloak vers un IdP externe. Les fenêtres filles
  (`popup-*`) n'ont aucune capability IPC. Les décisions sont loguées
  sur stderr sans query string (les nonces OIDC n'y fuient pas).
  Détail mesuré : WebKitGTK ignore le `window.close()` de la page
  popup-close pour une fenêtre créée par Tauri ; le shell ferme donc la
  fille lui-même quand elle charge `/api/auth/callback`.

Preuves (conteneur Debian 12, Xvfb + openbox, build release
`.deb` 4,78 Mio / AppImage 95,9 Mio) : 9 tests unitaires Rust de
classification (dont hôtes sosies `…codicam.fr.evil…` et userinfo),
6 tests frontend AuthDialog (popup web inchangée, redirection Tauri),
harness GUI local mimant le vrai flux (login → 302 → callback
popup-close + cookie) : popup fille créée, événement `storage`
`auth_completed` reçu par la principale, cookie posé dans la fille
visible depuis la principale, fille refermée automatiquement ; lien
externe ouvert via le handler système enregistré ; `magnet:` refusé
sans fenêtre ; `about:blank` ouvert et refermé proprement sous WM ;
popup vers la vraie prod (`app-alcove.codicam.fr/api/auth/login?popup=1`)
ouverte en 520×720 sur l'écran Keycloak « Sign in to alcove ».
**Non prouvé** : saisie d'identifiants et session complète dans l'app,
persistance après redémarrage, Windows/macOS (builds non exécutés),
vrai bureau Linux (Wayland, HiDPI).
