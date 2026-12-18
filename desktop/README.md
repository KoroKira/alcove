# Alcove Desktop — prototype

Client desktop léger (Tauri 2) qui ouvre une instance Alcove hébergée
(par défaut https://app-alcove.codicam.fr, URL modifiable au premier lancement,
mémorisée localement). Aucune donnée, aucun secret dans l'app : l'auth reste
Keycloak côté serveur, comme dans le navigateur.

## Pourquoi pas tout-en-un local ?
Le backend complet (Postgres, Redis, Keycloak, Ollama) pèse plusieurs Go et
demande Docker : c'est `docker-compose.friends.yml` à la racine, pas un
installeur grand public. Le client léger fait quelques Mo et suffit pour des
amis non techniques tant qu'une instance hébergée existe. La PWA reste
l'étape zéro : app-alcove.codicam.fr → « Installer l'application ».

## Faisabilité (issue #65)
Rapport mesuré le 2026-12-17 : [FEASIBILITY.md](FEASIBILITY.md) — build
Linux prouvé (.deb 4,78 Mio, AppImage 95,9 Mio), login débloqué le
2026-12-17 (redirection pleine fenêtre dans le shell + handler
`on_new_window` : interne en fenêtre fille, externe au navigateur
système), lacunes offline/push, coûts de signature par canal. À lire
avant de distribuer un artefact.

## Build de test (non signé)
GitHub → Actions → « Desktop (unsigned test builds) » → Run workflow.
Artefacts : installeur Windows (.exe NSIS), macOS (.dmg), Linux (AppImage/.deb).
Non signés : SmartScreen/Gatekeeper avertiront, c'est attendu pour un test.
Signature publique = Apple Developer (99 $/an, notarisation) et, côté
Windows, SignPath Foundation (gratuit pour l'open source, éditeur affiché
« SignPath Foundation ») ou certificat OV (~130-300 $/an + token/cloud HSM).

## Local
```sh
cd desktop && npm install && npx tauri dev
```

## Mode invitation (décision produit)
L'app desktop se connecte à app-alcove.codicam.fr sur invitation uniquement :
inscription Keycloak fermée, comptes créés/invités par Guilhem. L'app ne
contient aucun secret, n'accorde aucune permission IPC Tauri aux pages locales ou distantes et ne crée aucun compte ; un ami sans invitation voit
l'écran de login Keycloak et ne peut pas s'inscrire seul. À vérifier côté
Keycloak avant distribution : registration désactivée dans le realm alcove.
