# Backups Alcove : rétention, restore drill, Borg (issue #110)

## État mesuré le 2026-12-16 (lecture seule, node-01)

- Le backup quotidien fonctionne : timer systemd `alcove-backup.timer`
  (03:17, succès 2026-12-16 03:18-03:19), `scripts/backup-codicam.sh`
  produit un dossier horodaté (`alcove.dump` 665 Mio, `keycloak.dump`,
  `pads.tgz`, compose, `environment.env`, `SHA256SUMS`) dans
  `/srv/backups/alcove`, vérifié par `pg_restore --list` à la création.
  La base démo n'est **pas** dans le backup quotidien : `demo.dump`
  n'existe que dans les snapshots `predeploy-*`.
- **La rétention est toujours cassée en prod.** Le cron de prune
  (`~/bin/alcove-backup-prune.sh`, 04:10, `>/dev/null 2>&1`) fait
  `docker exec alcove-backup-1 ...` sur un conteneur qui n'existe plus,
  et la rétention intégrée à `backup-codicam.sh` est opt-in
  (`BACKUP_PRUNE=true`, non posé). Aucun timer prune/restore-drill
  n'est installé. Résultat mesuré : **35 Go, 151 entrées** dans
  `/srv/backups/alcove` :
  - 23 dossiers quotidiens horodatés, 14 Go, plus vieux 2026-11-30 ;
  - 55 dossiers `predeploy-*`, 12 Go, plus vieux 2026-10-22 (chaque
    déploiement en ajoute un de ~665 Mio, sans aucune borne) ;
  - 33 dumps plats legacy, 9,4 Go, plus vieux 2026-11-30 ;
  - le reste : snapshots env/notes, à ne jamais purger en aveugle.
  Croissance non bornée ≈ 0,65 Go/jour (quotidien) + ~0,65 Go par
  déploiement (predeploy). Disque node-01 : 80 %, 181 Gio libres :
  pas de risque immédiat, mais aucune borne tant que la rétention
  n'est pas installée. (`/srv/alcove/releases` : 28 releases, 296 Mio,
  hors périmètre #110.)
- **Preuve de restore isolé obtenue le 2026-12-17** (voir ci-dessous) :
  le premier drill sur un vrai backup a d'abord échoué parce que
  l'image jetable de `verify-restore.sh` était un `postgres` nu, sans
  l'extension `vector` ; corrigé vers l'image pgvector épinglée de la
  prod, avec garde CI `scripts/test-verify-restore-image.sh`.
- **Borg exclut toujours `/srv/backups/**`** (vérifié dans
  `/usr/local/sbin/backup-node01-to-node03` ; timer 04:30, archive du
  2026-12-16 04:38 SUCCESS, `borg prune` 7j/4sem/6mois) : les backups
  Alcove n'existent donc que sur node-01. Perte du disque = perte des
  backups et des données qu'ils protègent.

## Corrigé dans le repo

- `scripts/prune-backups.sh` : rétention **hôte**, dry-run par défaut,
  `--apply` pour supprimer, code de sortie non nul en cas d'erreur,
  journal horodaté (`BACKUP_PRUNE_LOG`). Garde-fous :
  - le backup quotidien le plus récent doit exister et **vérifier**
    (`alcove.dump` + `keycloak.dump` non vides, `SHA256SUMS`,
    `pg_restore --list` sur les deux) avant toute éligibilité, sinon
    rien n'est supprimé et le script échoue bruyamment : le dernier
    backup vérifié n'est jamais effacé ;
  - plancher d'âge minimum `BACKUP_MIN_AGE_DAYS` (7, toute valeur
    inférieure est refusée) : rien de plus jeune n'est jamais éligible ;
  - dossiers quotidiens plus vieux que `BACKUP_KEEP_DAYS` (14)
    supprimés, mais les `BACKUP_KEEP_MIN` (7) plus récents toujours
    gardés, même vieux : si le timer de backup casse un mois, la
    rétention n'efface pas les derniers points de restauration ;
  - dossiers `predeploy-*` contenant `alcove.dump` plus vieux que
    `BACKUP_PREDEPLOY_KEEP_DAYS` (7) supprimés, `BACKUP_PREDEPLOY_KEEP_MIN`
    (5) plus récents gardés ; les `predeploy-*` sans dump et les noms
    contenant `env` ne sont jamais touchés ;
  - fichiers plats legacy (`pad-*.dump`, `keycloak-*.dump`,
    `alcove-*.dump`, `pads-*.tar.gz`) plus vieux que
    `BACKUP_KEEP_DAYS` supprimés, le plus récent de chaque préfixe
    toujours gardé ;
  - tout le reste est laissé intact. `BACKUP_SKIP_VERIFY=1` n'est
    accepté qu'en dry-run.
  Tests fixtures : `scripts/test-prune-backups.sh` (répertoire
  jetable, vérifieur stub, dry-run + apply + porte de vérification).
- `scripts/restore-drill.sh` : restaure le backup horodaté le plus
  récent dans un PostgreSQL jetable isolé via `verify-restore.sh`
  (checksums, restore complet, comptages, révision Alembic, orphelins)
  plus `pg_restore --list` sur `keycloak.dump`, échoue bruyamment
  sinon, consigne le succès dans `RESTORE_DRILL_LOG`. Ne touche jamais
  la base de production. Ne couvre pas la démo (absente du backup
  quotidien).
- Units prêtes à installer : `deploy/systemd/alcove-backup-prune.{service,timer}`
  (quotidien 05:30, après backup 03:17 et Borg 04:30) et
  `deploy/systemd/alcove-restore-drill.{service,timer}` (mensuel).

## Actions opérateur (node-01, validation de Guilhem)

Suppression de backups = validation explicite, dans cet ordre :

1. Dry-run lu par un humain :
   `BACKUP_DIR=/srv/backups/alcove /srv/alcove/current/scripts/prune-backups.sh`
   (estimé au 2026-12-16 par audit lecture seule : ~2,3 Go éligibles
   immédiatement, 2 dossiers quotidiens + dumps plats de fin novembre ;
   les 18 `predeploy-*` avec dump, 12,5 Go, datent des 15-16/12 et
   deviennent éligibles à 7 jours hors les 5 plus récents. À confirmer
   par la sortie exacte avant tout `--apply`).
2. Premier `--apply`, vérifier l'espace récupéré et que le backup du
   jour est intact.
3. Supprimer la ligne cron cassée `alcove-backup-prune.sh` (04:10),
   installer les units `deploy/systemd/alcove-backup-prune.*` et
   `alcove-restore-drill.*`, `systemctl daemon-reload`,
   `systemctl enable --now` les deux timers. Brancher `OnFailure=` sur
   le canal d'alerte existant quand il existe ; à défaut, le monitoring
   `alcove-monitor` doit vérifier l'âge du dernier backup, l'âge du
   dernier drill (`/var/log/alcove-restore-drill.log`) et la taille de
   `/srv/backups/alcove`.
4. Premier restore drill à la main
   (`BACKUP_DIR=/srv/backups/alcove scripts/restore-drill.sh`),
   consigné dans le log : c'est la preuve qui manque aujourd'hui.
5. Borg : inclure les backups Alcove **après** le premier prune (sinon
   Borg archive ~35 Go de doublons). Chaque backup contient
   `environment.env` : le dépôt Borg chiffré vers node-03 est
   exactement la protection qu'il faut, et le seul moyen d'avoir une
   copie hors node-01. Dans `/usr/local/sbin/backup-node01-to-node03`,
   remplacer l'exclusion large par des exclusions ciblées qui laissent
   passer Alcove :

   ```bash
   --exclude 'sh:/srv/backups/bookstack/**'   # etc., au cas par cas
   # retirer : --exclude 'sh:/srv/backups/**'
   ```

   Vérifier ensuite dans la première archive que
   `/srv/backups/alcove/<dernier>/alcove.dump` est présent et
   restaurable (`borg extract` d'un seul fichier + `verify-restore.sh`),
   et que `borg prune` borne le dépôt. Ne jamais copier ces backups
   hors de l'hôte sans chiffrement : ils contiennent les secrets.

Alternative assumée à l'étape 3 : poser `BACKUP_PRUNE=true` dans le
`.env` central active la rétention intégrée au backup quotidien. Elle
ne couvre ni les fichiers plats, ni les `predeploy-*`, ni la protection
des N plus récents, ni la porte de vérification ; le script dédié reste
préférable, et les deux ne doivent pas tourner ensemble.

## Critères de fermeture de #110

- [ ] Dry-run lu et premier prune `--apply` exécuté, espace récupéré chiffré.
- [ ] Cron cassé supprimé, timers prune (quotidien) et restore-drill
      (mensuel) installés et actifs (`systemctl list-timers`).
- [ ] Échec de prune/drill visible (OnFailure ou check monitoring).
- [x] Premier restore drill sur un vrai backup consigné (2026-12-17,
      voir ci-dessous), cadence mensuelle restant à installer (timer).
- [ ] Borg inclut `/srv/backups/alcove` après prune, présence vérifiée
      dans une archive, extraction d'un dump prouvée.

## Preuve restore du 2026-12-17 (audit lancement, issue #110)

Drill isolé sur le backup quotidien `2026-12-17T023353Z` (03:35 CET,
665 Mio), conteneur jetable `--network none`, aucun contact avec la
prod, nettoyé après coup, durée 72 s :

- premier essai avec l'ancien script : échec `extension "vector" is
  not available` (image scratch `postgres:16.16-bookworm` sans
  pgvector) — le backup n'était pas en cause, la procédure l'était ;
- après correction de l'image scratch vers le pin pgvector de prod :
  checksums OK, restore complet OK, `users` 2, `pads` 5 324,
  `pad_members` 5 324, `pad_versions` 187, `pad_embeddings` 33 958,
  révision Alembic `d62c0ffee003`, 0 orphelin, `keycloak.dump`
  `pg_restore --list` OK.

Reste pour fermer #110 : premier prune `--apply` validé, cron cassé
supprimé, timers prune/drill installés avec échec visible, et Borg
incluant `/srv/backups/alcove` après prune (au 2026-12-17 l'archive
Borg du jour contient 0 entrée `srv/backups` : aucun dump Alcove
n'existe hors node-01, seul le répertoire de données Postgres vivant
est archivé, copie crash-consistent non prouvée restaurable).
