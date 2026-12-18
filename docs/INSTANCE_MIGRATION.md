# Migration d'instance complète (déménager ou quitter Alcove)

Alcove n'est **jamais** proposé en SaaS public : aucun compte n'est créé sur
l'infrastructure de l'éditeur. Chaque instance vit chez son propriétaire
(self-managed gratuit sous licence MIT, ou installation/infogérance sur
l'infrastructure du client). La migration d'instance est la contrepartie
technique de ce modèle : **déplacer une instance entière** d'une machine à
une autre, ou la reprendre en main, sans dépendre de l'opérateur.

À ne pas confondre avec :

- l'**export utilisateur** (`EXPORT.md`) : vos pads en formats ouverts,
  sans secrets, sans les autres comptes. C'est la porte de sortie
  individuelle, pas un déménagement d'instance ;
- la **sauvegarde quotidienne** (`BACKUPS.md`) : même contenu de base,
  mais pensée pour restaurer la même machine. Le bundle de migration
  réutilise d'ailleurs son format (`alcove.dump`, `keycloak.dump`,
  `pads.tgz`, `environment.env`, `SHA256SUMS`) et ajoute un manifeste
  versionné avec comptages, provenance et pertes explicites.

## Ce qui est migré

Un bundle `alcove-instance-….tar.gz` (mode `0600` + fichier `.sha256`)
contient :

| Élément | Contenu |
| --- | --- |
| `alcove.dump` | Base Alcove complète : comptes, rôles, espaces de travail et membres, pads (documents, canvas, kanban, Gantt, bases), partages et liens, commentaires, flashcards et état FSRS, pièces jointes embarquées, versions, embeddings RAG, journal d'audit agent, invitations, webhooks, **hashes** des clés API/MCP |
| `keycloak.dump` | Base Keycloak complète : realm, clients OIDC, comptes, **hashes de mots de passe**, enrôlements MFA/TOTP, rôles |
| `pads.tgz` | Répertoire de données `pads/` (fichiers joints sur disque) |
| `environment.env` | Configuration et secrets de l'instance (sauf `--exclude-secrets`, voir plus bas) |
| `manifest.json` | Format `alcove.instance-migration/v1`, date, révision git/image/révision Alembic source, **comptages ligne par ligne de toutes les tables** des deux bases, inventaire `pads/`, pertes explicites |
| compose | Le fichier compose source, quand il est connu |

Conséquences assumées, à connaître avant de migrer :

- **Les utilisateurs gardent leur mot de passe et leur MFA** (hashes et
  secrets TOTP dans le dump Keycloak).
- **Les clés API/MCP existantes continuent de fonctionner** (seuls leurs
  hashes sont stockés, ils voyagent avec la base). Si ce n'est pas
  souhaité, les révoquer dans les Réglages avant ou après migration.
- Les secrets de webhooks voyagent aussi dans la base.

## Ce qui n'est pas migré (pertes/dégradations explicites)

- **Redis** : cache, présence, sessions en cours. Reconstruit vide, les
  utilisateurs se reconnectent, rien d'autre n'est perdu.
- **Modèles Ollama** : plusieurs Go, à re-télécharger sur la cible. Les
  embeddings, eux, sont migrés : le RAG repart dès que le même modèle
  d'embedding est présent.
- **Certificats TLS, DNS, reverse-proxy** de la machine source : la cible
  recrée les siens à l'installation.
- **Travail en cours** au moment de l'export : WebSockets ouverts,
  générations IA en cours, livraisons webhook pas encore persistées.
- **État de l'hôte** : timers systemd, dépôts Borg, images Docker.

## Sécurité du bundle

Un bundle complet vaut l'instance : il contient les secrets et les données
personnelles de tous les comptes. Le script l'écrit en `0600`, n'affiche
jamais de valeur de secret, et produit un `.sha256` de contrôle.
**Chiffrez-le avant tout transfert** (age, gpg, dépôt Borg chiffré…) et
traitez-le comme une sauvegarde.

`--exclude-secrets` produit un bundle dont `environment.env` est réduit
aux clés (valeurs remplacées par `__REPLACE_ME__`). L'import conserve
alors le `.env` de la cible ; si les secrets clients Keycloak diffèrent
entre source et cible, il faudra les réconcilier à la main dans la console
Keycloak. À réserver aux cas où le bundle doit transiter par un canal
moins sûr que la machine elle-même.

## Procédure

### 1. Exporter l'instance source

```sh
python3 scripts/instance_migration.py export \
  --env-file .env \
  --compose-file docker-compose.codicam.yml \
  --project alcove \
  --stop-app \
  --output /srv/alcove-instance-$(date +%F).tar.gz
```

`--stop-app` arrête `pad` et `keycloak` pendant la capture (les bases
restent allumées) pour que les deux dumps et `pads/` soient cohérents
entre eux, puis les redémarre. Sans lui, chaque dump reste cohérent
transactionnellement, mais pas forcément au même instant. Compter une
indisponibilité de l'ordre de la durée d'export affichée par le script.

### 2. Inspecter le bundle (aucune écriture)

```sh
python3 scripts/instance_migration.py inspect /srv/alcove-instance-….tar.gz
```

Vérifie le format du manifeste, les checksums de chaque fichier, la
lisibilité des deux dumps par `pg_restore`, et affiche les comptages et
les pertes explicites. À faire sur la machine cible avant tout import.

### 3. Préparer la cible

Installer une instance neuve selon `INSTALL_CLIENT.md` (même version
d'Alcove ou plus récente ; une cible plus ancienne que la source n'est
pas supportée). L'admin créé à l'installation sera remplacé par les
comptes migrés.

### 4. Import en dry-run, puis réel

```sh
# Dry-run : valide le bundle, montre les comptages actuels de la cible,
# n'écrit rien.
python3 scripts/instance_migration.py import /srv/alcove-instance-….tar.gz \
  --env-file .env --compose-file docker-compose.codicam.yml \
  --project alcove --dry-run

# Import réel : confirmation explicite obligatoire.
python3 scripts/instance_migration.py import /srv/alcove-instance-….tar.gz \
  --env-file .env --compose-file docker-compose.codicam.yml \
  --project alcove --confirm-replace-instance
```

L'import, dans l'ordre :

1. valide le bundle (checksums, dumps lisibles) ;
2. **exporte d'abord la cible actuelle** en bundle de sécurité
   `pre-migration-<horodatage>.tar.gz` dans `BACKUP_DIR`
   (`--skip-safety-backup` existe, il est déconseillé) ;
3. arrête `pad` et `keycloak` ;
4. restaure les deux dumps (`pg_restore --clean --if-exists`) ;
5. remplace `pads/` en gardant l'ancien répertoire à côté
   (`pads.pre-migration-<horodatage>`, jamais supprimé par le script) ;
6. gère l'environnement : par défaut le `.env` de la cible est conservé
   et celui du bundle est écrit à côté en `.env.migrated-<horodatage>`
   (0600) pour relecture. `--restore-env` installe celui du bundle
   (l'ancien est conservé en `.env.pre-migration-<horodatage>`) :
   vérifier alors domaines et URL avant d'exposer l'instance ;
7. redémarre `pad` et `keycloak` ;
8. **compare chaque comptage de table au manifeste** et échoue bruyamment
   en cas d'écart. La durée totale est affichée.

Point d'attention Keycloak : le secret du client OIDC doit être identique
entre la base Keycloak restaurée et le `.env` de la cible. Le plus simple
est `--restore-env` quand la cible reprend les mêmes domaines, ou copier
les clés concernées depuis `.env.migrated-<horodatage>` vers le `.env`
cible, puis redémarrer.

### 5. Vérifier après coup

```sh
python3 scripts/instance_migration.py verify /srv/alcove-instance-….tar.gz \
  --env-file .env --compose-file docker-compose.codicam.yml --project alcove
```

Puis, à la main : connexion d'un compte migré (mot de passe et MFA
inchangés), ouverture d'un pad partagé, une flashcard due, une pièce
jointe. Re-télécharger les modèles Ollama, repointer le DNS, et seulement
ensuite décommissionner la source.

## Mode direct (bases externes, preuves isolées)

Sans Compose, le script parle à PostgreSQL avec les clients locaux
`psql`/`pg_dump`/`pg_restore` (même version majeure que le serveur,
16 aujourd'hui) :

```sh
python3 scripts/instance_migration.py export \
  --alcove-dsn postgresql://… --keycloak-dsn postgresql://… \
  --data-dir /srv/alcove/data --env-file .env \
  --output /srv/alcove-instance.tar.gz
```

Les DSN ne sont jamais affichées. En mode direct, le script n'arrête
aucun processus : arrêter Alcove et Keycloak avant export/import reste à
la charge de l'opérateur.

## Preuve aller-retour

Prouvée le 2026-12-18 entre deux instances jetables isolées sur la même
machine (aucun contact avec une instance réelle) :

- **Source** : schéma Alcove courant (bootstrap ORM + stamp Alembic
  `a261c0ffee006`) seedé via l'ORM (3 comptes dont un admin, 2 espaces,
  4 membres d'espace avec rôles owner/editor/viewer, 5 pads
  document/canvas/kanban/Gantt/corbeille, 7 membres de pads, partage par
  whitelist + lien de partage, 3 flashcards FSRS + 1 événement de
  révision, 2 commentaires, 1 clé API, 1 clé MCP, 1 webhook, fichiers
  `pads/`), et **vrai Keycloak 26.8.3** ayant créé son schéma, un realm
  `alcove`, un utilisateur avec mot de passe et rôle `editor`.
- **Cible** : instance seedée différemment (1 compte, 1 pad), base
  Keycloak vide.
- **Export** : 4,3 s, bundle 139 495 octets en `0600`, manifeste
  24 tables Alcove / 33 lignes et 101 tables Keycloak / 1 615 lignes.
- **Inspect + dry-run** : checksums et dumps validés, comptages cible
  affichés, aucune écriture.
- **Import réel** : 13,0 s sauvegarde de sécurité de la cible incluse ;
  comptages **identiques table par table** aux deux bases, répertoire
  `pads/` identique au fichier près, ancien `pads/` cible conservé à
  côté, compte propre à la cible absent après import.
- **Keycloak cible redémarré sur la base migrée** : realm `alcove`
  servi, **connexion par mot de passe réussie** pour l'admin master et
  pour l'utilisatrice migrée, sans réinitialisation.
- **Mode Compose** prouvé séparément sur un projet jetable aux vrais noms
  de services : export `--stop-app` avec redémarrage, mutation de la
  cible (compte supprimé, fichier parasite), dry-run, import vérifié
  24,8 s, compte restauré, services repartis.

Limites honnêtes de cette preuve : données seedées modestes (les durées
grandissent avec la taille des dumps), pas de login navigateur Alcove de
bout en bout sur la cible (le geste reste à valider par l'opérateur à
chaque migration réelle, étape 5), pas de test sur deux machines
physiques ni avec un reverse-proxy/TLS réel.
