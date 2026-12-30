# Supervision livrable et bundle diagnostic (issue #270)

Alcove est **self-managed** (le client installe et exploite seul,
gratuitement, licence MIT) ou **installé / infogéré sur
l'infrastructure du client**. Jamais de SaaS public, jamais de comptes
sur l'infrastructure de l'éditeur. La supervision ci-dessous tourne
donc **chez le client**, avec ses outils, et ne remonte rien vers
l'éditeur. Elle ne crée pas d'astreinte 24/7 : les alertes vont à
l'outil et aux personnes que le client choisit.

## Endpoints (dans l'application)

| Endpoint | Accès | Usage |
|---|---|---|
| `GET /api/ops/health` | public | liveness : processus vivant, `version`, `sha` du commit réellement servi et `build_date` si connue. Aucun secret. |
| `GET /api/ops/ready` | public | readiness : base + Redis en booléens, `503` si un service est tombé. Pour Uptime Kuma, un reverse proxy, un load balancer. |
| `GET /api/ops/metrics` | jeton `ALCOVE_METRICS_TOKEN` (Bearer) **ou** session admin Alcove | métriques Prometheus (voir ci-dessous). Sans jeton configuré et sans session admin : `401`, aucune donnée. |
| `GET /api/ops/diagnostic` | session admin Alcove | bundle diagnostic JSON téléchargeable, expurgé, fail-closed. |

Activer les métriques pour un Prometheus client : générer un jeton
long aléatoire, le mettre dans le `.env` central
(`ALCOVE_METRICS_TOKEN=...`, jamais commité), relancer la stack, puis
scraper avec `Authorization: Bearer <jeton>`. Ne pas exposer
`/api/ops/metrics` sans jeton sur Internet : l'endpoint refuse, mais le
jeton reste la barrière prévue.

Métriques exposées : `alcove_up{version}`, `alcove_service_up{service}`
(base, Redis), `alcove_disk_used_ratio`, `alcove_disk_free_bytes`,
`alcove_backup_present`, `alcove_backup_age_seconds`,
`alcove_certificate_expiry_days`, `alcove_database_size_bytes`,
`alcove_migration_info{revision}`, `alcove_alerts_active{severity}`.

Précisions honnêtes :

- L'âge de sauvegarde n'apparaît dans `/api/ops/metrics` que si
  l'opérateur monte le répertoire de sauvegardes **en lecture seule**
  dans le conteneur `pad` et pose `ALCOVE_BACKUP_DIR` dessus. L'app n'a
  besoin que de l'âge du dossier horodaté le plus récent, jamais du
  contenu des dumps ; sans ce montage, la sauvegarde est supervisée par
  le script hôte ci-dessous (recommandé : moins d'accès pour l'app).
- L'expiration du certificat n'apparaît dans l'app que si
  `ALCOVE_TLS_CERT_FILE` pointe sur le PEM servi. Sinon, le script hôte
  la mesure par une poignée de main TLS sur le domaine du client.

## Vérifier le SHA réellement servi après un déploiement

Le log de déploiement ne prouve rien : c'est l'instance qui doit annoncer
le commit qu'elle sert. Après chaque déploiement, comparer le `sha` de
`GET /api/ops/health` au SHA déployé :

```bash
python3 scripts/check-served-sha.py --expected <sha-déployé> \
    --url https://<votre-instance>/api/ops/health
```

Code de sortie 0 seulement si le SHA servi égale le SHA attendu (préfixe
d'au moins 7 caractères accepté). Mismatch, SHA `unknown`/`local` ou
endpoint illisible : échec bruyant, code 1, déploiement **non confirmé** —
on n'enchaîne ni QA ni annonce sur cette version tant que ce n'est pas
résolu. Le `sha` vient de `ALCOVE_BUILD_ID`, posé au build de l'image
(`--build-arg ALCOVE_BUILD_ID=<sha>`) ; il reste visible même si
`ALCOVE_VERSION` porte une SemVer.

## Alertes : seuils par défaut

| Signal | Warning | Critical |
|---|---|---|
| Service (base, Redis, conteneurs) | — | tombé |
| Âge de la dernière sauvegarde horodatée | > 26 h | > 50 h, ou aucune sauvegarde |
| Disque (filesystem des données) | ≥ 85 % | ≥ 92 % |
| Certificat TLS | < 21 jours | < 7 jours |
| Version / build id | non épinglé (`local`/`unknown`) | — |

Règles Prometheus prêtes à adapter :
[`deploy/monitoring/prometheus-alerts.yml`](../deploy/monitoring/prometheus-alerts.yml).
Sans Prometheus, le contrôle hôte ci-dessous suffit (cron, systemd,
Uptime Kuma en mode « push »/commande, webhook).

## Contrôle hôte et bundle diagnostic (un geste)

Sur la VM du client, depuis le répertoire d'installation :

```sh
# Bundle partageable : alcove-diagnostic-<date>.tar.gz (0600)
python3 scripts/diagnostic-bundle.py --env-file .env --backup-dir backups

# Contrôle supervision : exit 0 ok, 1 warning, 2 critical
python3 scripts/diagnostic-bundle.py --check --env-file .env \
  --backup-dir backups --domain alcove.example.org
```

Le bundle contient : versions (build id / révision git, images des
conteneurs), état des services (docker compose), révision de migration
base de données, tailles (base, données, sauvegardes), âge de la
dernière sauvegarde, expiration du certificat, disque, configuration
non secrète en liste blanche (flags, modèle IA, hôte), présence des
secrets (booléens seulement) et derniers logs **expurgés**.

Il ne contient **ni secrets, ni contenu de pads, ni noms/e-mails
d'utilisateurs, ni jetons, ni cookies**. L'expurgation est prouvée par
test (`src/backend/tests/test_diagnostic270.py`, secrets plantés) et le
script est **fail-closed** : il garde les valeurs secrètes du `.env` en
mémoire uniquement et refuse d'écrire le bundle si l'une d'elles
survit à l'expurgation. Relire `diagnostic.json` avant de l'envoyer,
et ne l'envoyer qu'à qui supporte l'instance.

Webhook d'alerte optionnel (`--check`) : poser
`ALCOVE_ALERT_WEBHOOK_URL` dans l'environnement du contrôle ; seules
les alertes (sévérité, code, message) sont postées en JSON, jamais
l'URL ni aucun secret. Units systemd prêtes à installer :
`deploy/systemd/alcove-supervision-check.{service,timer}` (horaire ;
adapter les chemins, brancher `OnFailure=` ou le webhook sur l'outil
d'alerte du client).

## Limites

- Supervision d'une instance mono-VM : pas de haute disponibilité, pas
  d'astreinte 24/7, pas de pénalités de disponibilité.
- Les seuils sont des défauts raisonnables, pas une garantie : le
  client les ajuste à son RPO/RTO (sauvegarde quotidienne par défaut,
  voir `BACKUPS.md` et `INSTALL_CLIENT.md`).
- Vocabulaire : cet outillage aide à **prouver** l'exploitation ; il ne
  rend l'instance « conforme » à rien à lui seul.
