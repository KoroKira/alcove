# Installer Alcove chez un client (ou chez soi)

Alcove n'est **jamais** proposé en SaaS public : aucun compte n'est créé sur
l'infrastructure de l'éditeur. Deux modèles seulement :

- **Self-managed** : le client installe et exploite son instance, gratuitement
  (licence MIT), sur sa VM ou son hébergeur.
- **Installation / infogérance** : l'opérateur installe et, si le contrat le
  prévoit, exploite l'instance **sur l'infrastructure du client**, avec un
  accès révocable. Le client reste propriétaire de la machine, du domaine,
  des comptes, des sauvegardes et des clés.

Ce guide couvre l'installation reproductible d'une instance neuve, de la VM
vierge à Alcove en HTTPS avec un compte admin. Objectif : **moins de
30 minutes** hors téléchargement des images et des modèles IA.

## Prérequis

- Une VM Linux (Debian/Ubuntu récents testés), **4 Go de RAM minimum,
  8 Go recommandés**, 2 vCPU, **20 Go de disque** minimum (images, données,
  sauvegardes ; les modèles IA ajoutent plusieurs Go).
- Docker Engine + **Compose v2**, `git`, `curl`, `jq`, `openssl`.
  L'accès au démon Docker équivaut à un accès administrateur sur l'hôte :
  ne le donner qu'à l'opérateur.
- Deux noms DNS pointant sur la VM, par exemple `alcove.example.org` et
  `auth.example.org`, et les ports **80/443 joignables** depuis Internet
  (certificats Let's Encrypt automatiques via Caddy intégré).
  Sans DNS public : `--tls internal` (CA locale, avertissements navigateur)
  ou `--tls external` (votre proxy HTTPS existant, voir plus bas).
- Un accès sortant vers les registres d'images (GHCR, Docker Hub, Quay).
  Sans accès sortant : `--build` construit l'image depuis les sources, et
  les images tierces doivent être pré-chargées ou mirrorées.

## Installation en une commande

```sh
git clone https://github.com/KoroKira/alcove.git
cd alcove
bash scripts/install.sh \
  --domain alcove.example.org \
  --auth-domain auth.example.org \
  --admin-email admin@example.org
```

Le script, de façon **idempotente** (relançable sans danger) :

1. vérifie les prérequis et les ports ;
2. crée le réseau Docker d'ingress dédié ;
3. génère `.env` (0600) avec des secrets distincts créés localement par
   `openssl`, **jamais affichés** ;
4. démarre PostgreSQL, Keycloak, Redis, Ollama, le sidecar LaTeX et Alcove
   (via `scripts/setup.sh`, qui crée le realm et le client OIDC) ;
5. démarre Caddy : HTTPS automatique pour les deux domaines, WebSocket inclus ;
6. crée le compte admin Alcove (rôle realm `admin`) avec un mot de passe
   temporaire écrit dans `initial-admin-credentials.txt` (0600, jamais
   affiché) — à supprimer après la première connexion ;
7. attend l'état sain, vérifie l'HTTPS public des deux domaines ;
8. produit et vérifie (`SHA256SUMS`) une première sauvegarde complète ;
9. installe le timer systemd de sauvegarde quotidienne si possible
   (sinon il explique quoi programmer ; `--no-backup-timer` pour refuser).

Options utiles : `--image ghcr.io/korokira/alcove:sha-<commit complet>`
(épingler une révision publiée en production plutôt que le tag mobile
`:main`), `--build`, `--data-dir /srv/alcove/data`,
`--backup-dir /srv/alcove/backups`, `--pull-models`,
`--smtp-host ...` (voir limites), `--dry-run` (plan + `.env` seulement,
aucune commande Docker). `bash scripts/install.sh --help` liste tout.

Premier login : ouvrir `https://alcove.example.org`, se connecter avec
l'identifiant admin et le mot de passe temporaire du fichier, choisir un
nouveau mot de passe, **supprimer `initial-admin-credentials.txt`**.
L'inscription publique est désactivée : les comptes suivants sont créés par
l'admin ou par invitation (voir `ACCOUNT_ADMINISTRATION.md`).

Fédération à l'annuaire du client (OIDC Entra/Okta/Keycloak, LDAP lecture
seule, rôles par groupe, mode invitation stricte) : voir
[SSO_ENTREPRISE.md](SSO_ENTREPRISE.md), testé de bout en bout le 2026-12-18.

## Limites explicites

- **SMTP non inclus par défaut.** Sans SMTP, « mot de passe oublié » et la
  vérification d'e-mail restent désactivés (c'est voulu). Pour l'activer :
  relancer l'installation avec `--smtp-host`, `--smtp-port`, `--smtp-user`,
  `--smtp-from` et le mot de passe dans la variable d'environnement
  `ALCOVE_SMTP_PASSWORD` (jamais en argument), ou configurer
  *Realm settings → Email* dans la console Keycloak. Tester un reset réel
  avant de compter dessus. SPF/DKIM/DMARC relèvent du domaine du client.
- **Modèles IA non téléchargés par défaut** (plusieurs Go, durée variable).
  Chat et RAG restent indisponibles jusqu'à :
  `docker compose --env-file .env -p alcove -f docker-compose.codicam.yml exec ollama ollama pull llama3.2`
  et `... ollama pull nomic-embed-text`, ou relancer avec `--pull-models`.
  Aucune donnée ne part vers un fournisseur IA tiers tant que le client n'en
  configure pas un ; Ollama tourne sur la VM.
- **DNS et pare-feu amont** restent à la charge du client : si l'HTTPS
  public ne répond pas, le script le dit, laisse la stack tourner, et il
  suffit de corriger puis relancer la même commande.
- **Sauvegarde initiale sur la même VM.** Elle contient secrets et données
  personnelles : la copier chiffrée hors machine, et tester une restauration
  (procédure dans `SETUP.md` / `BACKUPS.md`) avant la mise en service réelle.
- **Pas de haute disponibilité** : une VM, un Compose. RPO visé 24 h
  (sauvegarde quotidienne), RTO selon le contrat d'infogérance éventuel.

## Exploitation courante

```sh
bash scripts/install.sh status     # état, santé locale, dernière sauvegarde
python3 scripts/diagnostic-bundle.py --check --env-file .env --backup-dir backups  # supervision (docs/SUPERVISION.md)
python3 scripts/diagnostic-bundle.py --env-file .env --backup-dir backups          # bundle diagnostic expurgé
bash scripts/install.sh backup     # sauvegarde vérifiée immédiate
bash scripts/install.sh install --domain alcove.example.org --admin-email admin@example.org
                                   # relance idempotente = réparation/convergence
```

Version en cours : Réglages → À propos dans l'app (version + build), ou
`bash scripts/install.sh status` (image épinglée + version rapportée par
l'app). Canal stable, fenêtre de support datée par version et avis de
sécurité : [`VERSIONS_SUPPORT.md`](VERSIONS_SUPPORT.md) et `support.json`
à la racine du dépôt (correctifs annoncés dans le journal de sécurité du
dépôt, pas d'astreinte 24/7).

Mise à jour (procédure supportée, testée sur stack isolée) :

```sh
bash scripts/install.sh upgrade --image ghcr.io/korokira/alcove:sha-<nouveau>
```

`upgrade` prend d'abord une sauvegarde vérifiée (sauf `--skip-backup`
explicite), note l'image précédente, redémarre uniquement le conteneur
app, attend l'état sain et **revient automatiquement à l'image
précédente** si la nouvelle ne devient pas saine. Retour arrière manuel :

```sh
bash scripts/install.sh rollback --image ghcr.io/korokira/alcove:sha-<précédent>
```

Ni l'upgrade ni le rollback ne touchent aux bases ni aux données ; si la
version récente a changé le schéma de façon incompatible, ses notes de
version et son entrée au journal de sécurité le disent avant la mise à
jour (voir aussi `SETUP.md`).

## Désinstallation et sortie

```sh
bash scripts/install.sh uninstall            # arrête la stack, garde tout
bash scripts/install.sh uninstall --purge --confirm-purge
                                             # supprime aussi DATA_DIR
```

Par défaut **rien n'est supprimé** : données, sauvegardes et `.env` restent
en place, la réinstallation reprend l'instance telle quelle. `--purge`
exige la double confirmation et le marqueur d'installation, et conserve
encore les sauvegardes et `.env` (à effacer manuellement pour une sortie
complète). L'export complet des données (formats ouverts, sans secrets) est
décrit dans `EXPORT.md`, et le déménagement complet d'instance (comptes, rôles, partages, Keycloak) dans `INSTANCE_MIGRATION.md` : le client peut quitter Alcove sans l'opérateur.

## Proxy HTTPS externe

Avec `--tls external`, aucun Caddy n'est démarré. Pointer le proxy existant
vers `127.0.0.1:8000` (Alcove) et `127.0.0.1:8080` (Keycloak), en conservant
`Host`, `X-Forwarded-Proto` et `X-Forwarded-For`, WebSocket activé, et
restreindre la console Keycloak `/admin/` au réseau d'administration.
Renseigner alors `ALCOVE_TRUSTED_PROXY_IPS` dans `.env` avec l'IP/CIDR du
proxy pour que la limitation de débit voie la vraie IP client.
