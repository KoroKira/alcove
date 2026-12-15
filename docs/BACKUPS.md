# Backups Alcove : rétention, restore drill, Borg (issue #110)

État constaté le 2026-12-15 en production (lecture seule) :

- Le backup quotidien fonctionne : timer systemd `alcove-backup.timer`
  (03:20), `scripts/backup-codicam.sh` produit un dossier horodaté
  (`alcove.dump`, `keycloak.dump`, `pads.tgz`, compose, `environment.env`,
  `SHA256SUMS`) dans `/srv/backups/alcove`, vérifié par `pg_restore --list`.
- **La rétention est cassée.** Le cron de prune
  (`~/bin/alcove-backup-prune.sh`, 04:10) fait
  `docker exec alcove-backup-1 ...` sur un conteneur qui n'existe plus,
  échoue en silence (`>/dev/null 2>&1`), et la rétention intégrée à
  `backup-codicam.sh` est opt-in (`BACKUP_PRUNE=true`, non posé dans le
  `.env` central). Résultat : **26 Go** accumulés, 22 dossiers horodatés,
  32 dumps plats legacy, le plus vieux dossier date du 2026-11-30.
- **Aucune preuve de restore isolé** du dump Alcove de production :
  `scripts/verify-restore.sh` existe et la CI prouve le mécanisme sur un
  dump de test, mais le drill sur un vrai backup n'est pas planifié.
- **Borg exclut `/srv/backups/**`** : les backups Alcove n'existent donc
  que sur node-01. Perte du disque = perte des backups et des données
  qu'ils protègent.

## Corrigé dans le repo

- `scripts/prune-backups.sh` : rétention **hôte**, dry-run par défaut,
  `--apply` pour supprimer, code de sortie non nul en cas d'erreur.
  Supprime les dossiers horodatés et les fichiers plats legacy
  (`pad-*.dump`, `keycloak-*.dump`, `pads-*.tar.gz`) plus vieux que
  `BACKUP_KEEP_DAYS` (14), mais protège toujours les
  `BACKUP_KEEP_MIN` (7) dossiers les plus récents, même vieux : si le
  timer de backup casse un mois, la rétention ne doit pas effacer les
  derniers points de restauration. Ne touche jamais `predeploy-*`, les
  snapshots `.env` ni quoi que ce soit d'autre.
- `scripts/restore-drill.sh` : restaure le backup horodaté le plus
  récent dans un PostgreSQL jetable via `verify-restore.sh` (checksums,
  restore complet, comptages, révision Alembic, orphelins), échoue
  bruyamment sinon. Ne touche jamais la base de production.

## Actions opérateur (node-01, validation de Guilhem)

### 1. Remplacer le cron cassé par un timer qui alerte

Supprimer la ligne cron `alcove-backup-prune.sh` et installer, depuis
l'arbre de release courant :

```ini
# /etc/systemd/system/alcove-backup-prune.service
[Unit]
Description=Prune old Alcove backups (issue #110)
OnFailure=alcove-alert@%n.service
[Service]
Type=oneshot
Environment=BACKUP_DIR=/srv/backups/alcove
ExecStart=/srv/alcove/current/scripts/prune-backups.sh --apply
```

```ini
# /etc/systemd/system/alcove-backup-prune.timer
[Unit]
Description=Daily Alcove backup retention
[Timer]
OnCalendar=*-*-* 04:10:00
Persistent=true
[Install]
WantedBy=timers.target
```

D'abord un dry-run lu par un humain
(`BACKUP_DIR=/srv/backups/alcove scripts/prune-backups.sh`), puis
`--apply` une fois, vérifier l'espace récupéré, puis activer le timer.
Brancher `OnFailure=` sur le canal d'alerte existant (le monitoring
`alcove-monitor` couvre déjà HTTP/conteneurs/backups : lui faire aussi
vérifier l'âge du dernier backup et l'espace de `/srv/backups`).

Alternative assumée : poser `BACKUP_PRUNE=true` dans le `.env` central
active la rétention intégrée au backup quotidien. Elle ne couvre ni les
fichiers plats legacy ni la protection des N plus récents ; le script
dédié reste préférable, et les deux ne doivent pas tourner ensemble.

### 2. Restore drill mensuel

```ini
# /etc/systemd/system/alcove-restore-drill.service
[Unit]
Description=Monthly Alcove restore drill (issue #110)
OnFailure=alcove-alert@%n.service
[Service]
Type=oneshot
Environment=BACKUP_DIR=/srv/backups/alcove
ExecStart=/srv/alcove/current/scripts/restore-drill.sh
```

Timer mensuel (`OnCalendar=monthly`). Premier drill à lancer à la main
et à consigner (date, backup, comptages) : c'est la preuve qui manque
aujourd'hui. Le drill couvre `alcove.dump` ; `keycloak.dump` reste
vérifié par `pg_restore --list` à la création.

### 3. Borg : inclure les backups Alcove, après le premier prune

Décision recommandée : **oui, inclure**, mais seulement une fois la
rétention réparée (sinon Borg archive 26 Go de doublons). Chaque backup
contient `environment.env` : le dépôt Borg chiffré vers node-03 est
exactement la protection qu'il faut, et c'est le seul moyen d'avoir une
copie hors node-01. Dans `/usr/local/sbin/backup-node01-to-node03`,
remplacer l'exclusion large par une exclusion qui garde les autres
backups hors Borg mais laisse passer Alcove :

```bash
--exclude 'sh:/srv/backups/bookstack/**'   # etc., au cas par cas
# retirer : --exclude 'sh:/srv/backups/**'
```

Vérifier ensuite dans la première archive que
`/srv/backups/alcove/<dernier>/alcove.dump` est présent et restaurable
(`borg extract` d'un seul fichier + `verify-restore.sh`), et que la
rétention Borg (`borg prune`) borne le dépôt. Ne jamais copier ces
backups hors de l'hôte sans chiffrement : ils contiennent les secrets.
