# Durcissement sécurité — console Keycloak (#108) et réseau ingress (#111)

État au 2026-12-15 : la console d'administration Keycloak répond en public
sur `auth-alcove.codicam.fr/admin/...` sans Cloudflare Access ni rate-limit
de login, et un conteneur étranger (`memoricam-real-test-api`) partage le
réseau Docker `alcove_ingress` avec le pad et Keycloak de production.
Ce document sépare ce qui est corrigé dans le repo de ce qui exige une
action opérateur explicite (Cloudflare, tunnel, autres stacks) — rien de
la partie opérateur n'est appliqué automatiquement.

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
