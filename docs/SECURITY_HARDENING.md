# Durcissement sécurité — console Keycloak (#108) et réseau ingress (#111)

État initial au 2026-12-15 : la console d'administration Keycloak répondait
en public sur `auth-alcove.codicam.fr/admin/...` sans Cloudflare Access, et
un conteneur étranger (`memoricam-real-test-api`) partageait le réseau
Docker `alcove_ingress` avec le pad et Keycloak de production. Les deux
sont corrigés depuis (voir statut du 2026-12-16 ci-dessous). Ce document
sépare ce qui est corrigé dans le repo de ce qui exige une action
opérateur explicite (Cloudflare, tunnel, autres stacks) : rien de la
partie opérateur n'est appliqué automatiquement.

Modèle de menace et mapping OWASP ASVS : [THREAT_MODEL.md](THREAT_MODEL.md) (#69).

## Statut au 2026-12-16 (prod d865f1a, probes lecture seule)

Opérateur appliqué le 2026-12-16 au matin sur autorisation de Guilhem,
re-vérifié le même jour (run coordination 09h30) :

- **#108 fermée.** `GET /admin/master/console/` répond 302 vers
  Cloudflare Access (`www-authenticate: Cloudflare-Access`), plus vers
  le login Keycloak. Realms durcis par `scripts/harden-keycloak-realm.sh
  --apply` (brute-force master failureFactor 5, password policies,
  événements login/admin, inscription fermée), lockout prouvé live sur
  compte dummy (5 échecs, verrouillage temporaire). Complément
  optionnel restant : règle WAF rate-limit sur les endpoints
  login/token, seulement sur demande explicite.
- **#111 : isolation faite, décision restante.** `alcove_ingress` ne
  contient plus que les 5 membres allowlistés (demo-proxy, landing,
  cloudflared, pad, keycloak) ; memoricam est sur son réseau dédié ;
  `scripts/check-ingress-network.sh` tourne en timer horaire. IP du
  tunnel épinglée côté stack cloudflared, concordante avec
  `DEMO_TRUSTED_PROXY_CIDR`. Reste une décision produit : exposition
  publique de `git.codicam.fr` (200, sert Gitea, sans Access) assumée
  ou restreinte.
- **#105 : reste la landing.** App et démo : headers complets,
  `/docs` `/redoc` `/openapi.json` en 404, endpoints sans session 401,
  écritures démo 403. La landing sert encore l'ancienne conf (HSTS
  Cloudflare seul, conteneur `nginx:stable-alpine` du 2026-12-14) :
  redéployer depuis le repo puis re-prober.
- **#106 : restes connus.** Images à jour en prod (Postgres 16.16,
  pgvector 0.8.7, Redis 8.12.2, Ollama 0.40.22, Keycloak 26.8.3).
  Restent la collation glibc (procédure ci-dessous, fenêtre de
  maintenance) et `ollama-cpu` 0.34.0 hors stack Alcove.
- **#109 : sidecar LaTeX déployé** healthy en prod et démo, démo
  `LATEX_ENABLED=true` ; l'app prod garde `LATEX_ENABLED=false`
  (kill switch) : activation + compilation réelle de contrôle
  restent à faire côté opérateur.
- **#110 : toujours ouvert.** `/srv/backups/alcove` à 33 Go (148
  entrées le 2026-12-16), cron de prune historique toujours cassé,
  timers prune/drill non installés : voir `docs/BACKUPS.md`.
- **#112 : scan de l'image construite ajouté en CI** (job `image-scan`
  de `.github/workflows/ci.yml` : build docker plain sans cache buildx,
  rapport complet HIGH/CRITICAL à chaque run, bloquant sur tout
  CRITICAL, sur HIGH/CRITICAL corrigeable et sur tout secret dans
  l'image ; trivy fs bloquant, lockfile hashé et `pids_limit` déjà
  déployés et vérifiés en prod). Baseline mesurée le 2026-12-16 sur
  l'image prod a36c67e : 0 CRITICAL, 64 HIGH dont 53 sans correctif
  Debian (visibles dans le rapport, non bloquants) et 11 corrigeables
  en 5 CVE de la base `python:3.11.18-slim`. Soldées le 2026-12-16 :
  aucun digest `python:3.11-slim` plus récent n'existait (le tag
  résout toujours au digest épinglé), donc les deux Dockerfiles
  (pad + sidecar LaTeX) font `apt-get upgrade` au build et tirent les
  builds trixie-security (libc6 deb13u6, openssl 3.5.10, libzstd1
  +deb13u1, passwd 4.17.5) ; `.trivyignore-image.yaml` est vide et le
  scan de l'image rebuildée donne 0 HIGH/CRITICAL corrigeable sans
  aucun ignore (53 HIGH sans correctif restantes). Le sidecar LaTeX
  perd aussi pip/setuptools/wheel (2 HIGH corrigeables de plus).
  Sidecar LaTeX scanné en CI depuis le 2026-12-16 (même job
  `image-scan`, mêmes seuils bloquants, ignores expirants dédiés
  `.trivyignore-latex-image.yaml`, vide) : baseline mesurée sur build
  froid, 0 CRITICAL, 84 HIGH toutes sans correctif Debian
  (0 corrigeable, toutes sévérités), 172 MEDIUM, 568 LOW,
  39 UNKNOWN, 0 secret.
  Images tierces des composes scannées en CI depuis le 2026-12-16
  (job `third-party-image-scan`, `scripts/scan_third_party_images.py` :
  liste extraite des `docker-compose*.yml`, jamais codée en dur, image
  tierce non épinglée digest = job rouge). Baseline mesurée le
  2026-12-16 (trivy 0.77.0) sur les 7 images épinglées alors
  référencées, lignes CRITICAL/HIGH corrigeables vs sans correctif :
  coder v2.40.1 0/17 (0 sans correctif), nginx 1.31.0-alpine 1/70 (0),
  ollama 0.40.22 0/9 (0), pgvector 0.8.7-pg16 1/52 (3 CRITICAL et
  83 HIGH sans correctif), postgres 16.16-bookworm 1/52 (idem, plus
  1 secret : la clé snakeoil Debian livrée dans l’image amont),
  keycloak 26.8.2 0/1 (1 HIGH sans correctif), redis 8.12.2-alpine
  0/3 (0) ; soit 204 lignes HIGH corrigeables au total. Lot de bump
  des pins le 2026-12-16 (même trivy, scans avant/après) : nginx
  1.31.0 -> 1.31.11-alpine (CRITICAL corrigeable 1 -> 0, HIGH 70 -> 3),
  postgres 16.16-bookworm digest rafraîchi sur le rebuild amont du
  2026-12-16 (HIGH 52 -> 37, CRITICAL gosu toujours présent, gosu 1.20
  go1.24.6 vérifié dans l’image), keycloak 26.8.2 -> 26.8.3 (HIGH
  corrigeable 1 -> 0), coder v2.40.1 -> v2.40.2 (HIGH 17 -> 12) ;
  total HIGH corrigeables 204 -> 116. Inchangés faute de mieux :
  pgvector 0.8.7-pg16 (aucun rebuild 0.8.x depuis le 2026-11-12 ;
  1.0.0-pg16-bookworm, major d’extension, scanné à chiffres identiques
  1/52 plus le secret snakeoil, donc aucun gain sécu), redis 8.12.2
  (dernier 8.12 publié, digest déjà courant), ollama 0.40.22 (dernier
  stable, 0.40.23 en rc seulement), bases python:3.11.18-slim et
  node:22.24.0-slim (digests déjà courants). On ne rebuild
  pas ces images, on ne peut que bumper le pin quand l’amont republie,
  et certains pins portent des données (redis 8.12.2 a écrit le dump
  actuel, forward-only, jamais épingler en dessous ; postgres/pgvector
  portent la prod) : bloquer sur HIGH corrigeable serait rouge en
  permanence et pousserait à des bumps dangereux. Gate retenu, plus
  étroit et documenté : rapport complet par image à chaque run
  (advisory, jamais silencieux), bloquant sur CRITICAL corrigeable ou
  secret hors baseline datée
  `scripts/third-party-image-scan-baseline.json` (1 entrée par
  digest + finding, jamais d’ignore global ; 3 entrées actuelles
  après le lot de bump (nginx soldé),
  expiration 2027-01-15, expirée = rouge jusqu’au bump ou au
  renouvellement conscient), HIGH et CRITICAL sans correctif en
  advisory. Critère de promotion : quand un lot de bump de pins prouve
  HIGH corrigeable à zéro, HIGH devient bloquant dans la même PR.
  Reste #112 : le CRITICAL gosu pgvector/postgres avant le
  2027-01-15 (rebuild amont avec gosu patché, ou lot pgvector 1.0
  délibéré avec ALTER EXTENSION + drill ; le bump seul ne corrige
  rien, prouvé par scan), puis promotion du gate HIGH quand les
  116 lignes HIGH corrigeables restantes seront soldées par des
  rebuilds amont.

L'audit du 2026-12-15 plus bas est conservé comme historique ; en cas
de contradiction, ce statut du 2026-12-16 fait foi.

## Corrigé dans le repo

### Realm Keycloak versionné (`deploy/keycloak/`)

Le realm de production a été créé avant que `scripts/setup.sh` n'active la
protection brute-force, et `setup.sh` préserve les realms existants sans
les modifier : rien ne garantissait donc les réglages réels en prod.
Les réglages voulus sont maintenant versionnés :

- `deploy/keycloak/alcove-realm.json` (realm applicatif) et
  `deploy/keycloak/master-realm.json` (realm du compte administrateur).
- Inscription publique fermée (`registrationAllowed=false`), cohérent avec
  le modèle invitation uniquement.
- Brute-force : verrouillage temporaire après **5 échecs**
  (`failureFactor=5`, le défaut Keycloak est 30), attente croissante par
  pas de 60 s, plafond 15 min (`maxFailureWaitSeconds=900`), échecs
  rapprochés (< 1 s) pénalisés de 60 s minimum. Pas de verrouillage
  permanent : n'importe qui pourrait sinon verrouiller le compte opérateur
  en échouant volontairement.
- Politique de mot de passe : 12 caractères minimum (14 pour `master`),
  différent du nom d'utilisateur, historique de 3.
- Événements de login et d'administration journalisés
  (`jboss-logging`, rétention 7 jours) pour le monitoring ; détails des
  événements admin désactivés (ils peuvent capturer des secrets).
- `scripts/harden-keycloak-realm.sh` applique ces fichiers de façon
  idempotente (GET, fusion, PUT, relecture de vérification) sur les deux
  realms. **Dry-run par défaut** : il affiche actuel → voulu clé par clé
  sans rien écrire ; `--apply` écrit. Les identifiants viennent du `.env`
  central et ne sont envoyés qu'à l'URL loopback de Keycloak.
- `scripts/setup.sh` crée désormais les nouveaux realms depuis le même
  fichier JSON, et signale aux installations existantes de lancer le
  script de durcissement.

### Console admin : override prêt, non activé

`docker-compose.codicam-admin-private.yml` déplace les URL de la console
vers un hostname privé (`KEYCLOAK_ADMIN_HOSTNAME`, par exemple un nom
tailnet uniquement). Il n'est **pas** branché dans le déploiement de
production. Attention, limite documentée par Keycloak : `KC_HOSTNAME_ADMIN`
ne bloque **pas** l'API d'administration REST via le hostname public ; la
restriction doit se faire au reverse proxy (voir actions opérateur).
L'override est le complément, pas la protection.

### Démo : IP de confiance configurable (#111)

`deploy/demo/default.conf` codait en dur `set_real_ip_from 172.23.0.5/32`.
Si le conteneur tunnel est recréé avec une autre IP, le rate-limit par IP
de la démo casse silencieusement (tout le monde partage le même seau, ou
pire, l'en-tête n'est plus cru). C'est maintenant un template
(`deploy/demo/default.conf.template`) rendu par l'entrypoint nginx depuis
`DEMO_TRUSTED_PROXY_CIDR` (défaut inchangé `172.23.0.5/32`, donc aucun
changement de comportement au déploiement). Ne pas élargir au sous-réseau
ingress entier : tout conteneur du réseau pourrait alors forger
`CF-Connecting-IP`.

### Audit du réseau ingress (#111)

`scripts/check-ingress-network.sh` liste les conteneurs du réseau ingress
et échoue (code 1) si un conteneur hors allowlist y est attaché. Lecture
seule, pensé pour cron/monitoring. Tout membre du réseau peut joindre le
pad et Keycloak en contournant Cloudflare et forger `X-Forwarded-For` :
l'appartenance au réseau vaut périmètre de confiance.

## Actions opérateur requises (validation de Guilhem, rien d'automatique)

### 1. Protéger `/admin/*` à l'edge (priorité #108)

Créer une application Cloudflare Access sur `auth-alcove.codicam.fr` avec
le chemin `/admin/*`, politique limitée à l'identité de l'opérateur.
Vérifier ensuite que :

- `https://auth-alcove.codicam.fr/admin/master/console` exige Access ;
- le login utilisateur (`/realms/alcove/...`) reste public et fonctionnel ;
- les invitations fonctionnent toujours (le backend appelle l'API admin
  Keycloak en interne via `http://keycloak:8080`, donc hors Cloudflare :
  Access ne doit rien casser côté application) ;
- le lien « Gérer les comptes utilisateurs » d'Alcove passe Access puis
  arrive sur la console du realm `alcove`.

Alternative ou complément : règle WAF de rate-limit sur les POST de login
(`/realms/*/login-actions/*` et `/realms/*/protocol/openid-connect/token`),
par exemple 10 requêtes/minute/IP. La protection brute-force du realm
reste nécessaire dans tous les cas (elle compte par compte, pas par IP).

### 2. Appliquer le durcissement des realms

Sur node-01, après sauvegarde vérifiée :

```bash
ALCOVE_ENV_FILE=/srv/alcove/.env scripts/harden-keycloak-realm.sh          # dry-run, lire le diff
ALCOVE_ENV_FILE=/srv/alcove/.env scripts/harden-keycloak-realm.sh --apply  # écrire + vérifier
```

Puis tester un login réel et un échec volontaire répété (le compte de
test doit être temporairement verrouillé après 5 échecs).

### 3. Retirer le conteneur étranger du réseau ingress (#111)

`memoricam-real-test-api` n'appartient pas à ce repo (aucune référence) :
il relève d'une autre stack. Décision opérateur, puis :

```bash
docker network disconnect alcove_ingress memoricam-real-test-api
scripts/check-ingress-network.sh   # doit repasser au vert
```

Si ce conteneur a un besoin légitime, lui donner son propre réseau et un
accès explicite et limité plutôt que le réseau ingress partagé. Brancher
`check-ingress-network.sh` sur le monitoring existant pour détecter toute
réapparition.

### 4. Route `git.codicam.fr` cassée (#111)

Aucune référence dans ce repo : c'est une route du tunnel Cloudflare qui
pointe vers un service absent (~650 erreurs/jour). Décision opérateur :
soit brancher la route sur le vrai Gitea (décision d'exposition publique
de Gitea, à prendre explicitement), soit supprimer la route du tunnel et
le DNS associé. Ne pas laisser la route pendante.

### 5. Figer l'IP du tunnel pour la démo (#111)

Dans la stack qui héberge cloudflared (hors repo), épingler son adresse
sur le réseau ingress (`ipv4_address:`), puis poser la même valeur dans
`DEMO_TRUSTED_PROXY_CIDR` du `.env` de la démo. Vérifier avec
`docker network inspect alcove_ingress` que l'adresse correspond, et que
le rate-limit démo distingue bien deux IP clientes.

## Audit du 2026-12-15 après déploiement de main 9ad6e8d (issues #105 à #112, historique)

Vérifié en production, lecture seule, après le déploiement du
2026-12-15 14:46 (main `9ad6e8d`, PR #128, #129, #130, #136, #139,
#143 incluses) :

- **#105 headers/docs/rate-limit : prouvé** sur app et démo (CSP, HSTS,
  nosniff, frame, referrer, permissions), `/docs`, `/redoc` et
  `/openapi.json` en 404 sur app et démo, rate-limit login actif
  (40 requêtes rapides depuis une IP : 35×307 puis 5×429,
  `ALCOVE_TRUSTED_PROXY_IPS` renseigné, `ALCOVE_ENABLE_API_DOCS=false`).
  **Reste** : la landing en prod sert encore l'ancienne conf (HSTS
  Cloudflare seul, image `nginx:stable-alpine`, conteneur non recréé
  depuis 15 h). La conf corrigée et l'image pinnée sont dans le repo
  (`deploy/landing/default.conf`, `docker-compose.landing.yml` durci) :
  il faut redéployer la landing depuis le repo pour fermer #105.
- **#106 images infra : prouvé** en prod (Postgres 16.16 des deux côtés,
  pgvector 0.8.7 actif en base, Redis 8.2.13, Ollama 0.40.22 avec
  healthcheck, Keycloak 26.8.2 rebuild, mount `/backups` retiré des
  Postgres). **Restes** : (1) mismatch de collation glibc 2.41 → 2.36
  sur les bases `pad` et `keycloak` (voir ci-dessous) ; (2) cloudflared
  `2026.10.3` pinné par digest, hors repo, à suivre dans sa stack ;
  (3) `ollama-cpu` 0.34.0 tourne toujours sur node-01, hors stack
  Alcove : le mettre à jour ou l'arrêter relève de sa propre stack.
- **#107 démo : prouvé et fermé.** Pad uid 10001, rootfs read-only,
  cap_drop ALL, no-new-privileges, limites mémoire/pids ; Redis
  `NOAUTH` sans mot de passe, healthcheck authentifié ; réseau démo
  `internal: true` ; proxy seul sur l'ingress.
- **#108 Keycloak : reste opérateur.** Console admin toujours publique
  (302 vers le login, pas d'Access). En base : realm `alcove`
  brute-force actif (`failureFactor=5`), inscription fermée sur les
  deux realms, mais realm `master` brute-force **inactif**
  (`failureFactor=30`), aucune password policy, événements login/admin
  désactivés : le script `harden-keycloak-realm.sh` n'a pas encore été
  appliqué. Actions 1 et 2 ci-dessus inchangées.
- **#109 SSRF/upload : prouvé déployé** (PR #130 dans main déployé).
  **LaTeX : décision prise et implémentée dans le repo** (voir
  ci-dessous), reste le déploiement du sidecar.
- **#110 backups : reste opérateur**, voir `docs/BACKUPS.md`. Le cron
  de prune vise toujours un conteneur disparu et échoue en silence ;
  26 Go accumulés dans `/srv/backups/alcove`.
- **#111 ingress : reste opérateur.** `memoricam-real-test-api-1` est
  toujours sur `alcove_ingress`. En revanche `git.codicam.fr` répond
  désormais 200 et sert Gitea : la route n'est plus cassée, la décision
  restante est l'exposition publique assumée de Gitea (ou sa
  restriction). `DEMO_TRUSTED_PROXY_CIDR` est bien passé au proxy démo.
- **#112 supply chain : repo quasi complet.** Bases pinnées digest,
  pip/setuptools retirés de l'image runtime (vérifié en prod : uid
  10001, imports pip en échec), `yarn --ignore-scripts`, audit de
  dépendances bloquant. Ajoutés depuis : scan Trivy bloquant en CI
  (HIGH/CRITICAL, binaire pinné + checksum, comme gitleaks) et
  `pids_limit` sur tous les services prod (mesurés : pad 35 pids,
  Keycloak 52, Postgres 9 à 11, limites posées avec marge),
  `requirements.lock` avec hashes de toutes les transitives installé
  en `--require-hashes` (Dockerfile et CI, régénération par
  `scripts/regen-requirements-lock.sh`), et actions GitHub pinnées par
  SHA dans tous les workflows (dependabot suit les mises à jour).
  Reste connu : scan de l'image construite (le scan fs couvre
  dépendances, Dockerfile et secrets ; l'image ajoute les paquets OS de
  la base, déjà pinnée par digest).

### Collation Postgres (#106) : correctif opérateur, fenêtre de maintenance

`scripts/check-collation.sh` rapporte le mismatch en lecture seule
(code 1 si présent). Le correctif reconstruit les index texte sous la
nouvelle collation, base par base, après sauvegarde vérifiée :

```sql
REINDEX DATABASE pad;
ALTER DATABASE pad REFRESH COLLATION VERSION;
-- idem pour la base keycloak, dans son conteneur
```

Ne pas lancer pendant un déploiement ; vérifier ensuite que le warning
a disparu des logs et que `check-collation.sh` repasse au vert.

### LaTeX (#109) : sidecar isolé, pas de texlive dans l'image pad

Décision : compiler du LaTeX utilisateur, c'est exécuter une entrée non
fiable dans une grosse chaîne native. Elle ne va ni dans l'image pad
(secrets, surface CVE, +1 Go sur chaque déploiement) ni en retrait de
fonctionnalité (les pads LaTeX sont un usage réel). Le repo contient
donc `deploy/latex/` : un sidecar stdlib-only qui appelle pdflatex avec
`-no-shell-escape`, `openin_any`/`openout_any=p`, `shell_escape=f`,
environnement minimal (jamais les secrets du pad), rlimits CPU/fichier,
timeout 30 s, concurrence plafonnée (2 prod, 1 démo), caps source/PDF.
Il tourne non-root, rootfs read-only, cap_drop ALL, sur le réseau
interne uniquement (aucun egress, aucun secret). Le pad le joint via
`LATEX_COMPILE_URL` ; `LATEX_ENABLED=false` dans le `.env` central est
le kill switch, et le code honore enfin cette variable (elle existait
dans le compose prod sans être lue : l'endpoint tentait toujours une
compilation et répondait 503 sur le binaire absent, avec des
instructions d'installation affichées à l'utilisateur). En self-host
sans sidecar, un pdflatex local sur le PATH reste utilisé avec les
mêmes garde-fous ; sans rien, 503 propre.

Paquets TeX du sidecar : base + recommended + pictures + science +
lang-french + fonts-recommended + lmodern. Pas de texlive-full ni
latex-extra (multi-Go) : ajouter un paquet délibérément quand un vrai
document le demande. Au déploiement, le sidecar se construit depuis
l'arbre de release (`build: ./deploy/latex`) ; vérifier après coup une
compilation réelle depuis un pad LaTeX, app et démo.
