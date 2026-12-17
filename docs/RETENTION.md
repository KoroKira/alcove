# Rétention disque Alcove : images, releases, dumps predeploy

Outil : `scripts/retention-disk.py`, **dry-run par défaut**. Il ne
supprime rien sans `--apply --confirm`, et `--apply` refuse de tourner
sans archive Borg récente listable et sans backup quotidien frais.
Tests : `scripts/test-retention-disk.py` (fixtures, aucun artefact
réel touché), lancés en CI.

## Pourquoi

Mesuré sur node-01 le 2026-12-17 (disque 78 %, 201 Gio libres sur
936 Gio, après un `builder prune` qui l'avait ramené de 86 % à ~74 %) :

| Poste | Volume | Croissance |
| --- | --- | --- |
| Images `ghcr.io/korokira/alcove:sha-*` | 39 images, 1,28-1,35 Go **virtuels** chacune, mais ~54 Mio **uniques** chacune (couches partagées) | ~1 par déploiement |
| Releases `/srv/alcove/releases` | 41 dossiers, ~800 Mio | ~20 Mio par déploiement |
| Dumps `predeploy-*` dans `/srv/backups/alcove` | 67 dossiers, 21,6 Go | ~665 Mio par déploiement |
| Backups quotidiens + dumps plats legacy | ~22 Go (voir `docs/BACKUPS.md`, `scripts/prune-backups.sh`) | ~0,65 Go/jour |
| Cache BuildKit | 8,8 Go récupérables | à chaque build |

(Une purge parallèle le même jour a ensuite ramené le disque à 68 %,
les predeploy à 27 dossiers et les images `sha-*` à 23 : les chiffres
ci-dessus sont l'état qui a motivé l'outil, pas un état figé.)

Deux conséquences à garder en tête :

- Supprimer 30 vieilles images `sha-*` ne libère **pas** 40 Go mais
  ~1,6 Go (taille unique). Le script affiche donc la taille unique,
  jamais la taille virtuelle. Le vrai poids, ce sont les dumps
  predeploy et le cache de build.
- Au rythme actuel (~7 déploiements/jour), la politique ci-dessous
  borne les images à ~14 jours d'historique, soit ~5 Go uniques, et
  les predeploy à 7 jours + 4 hebdomadaires, soit ~35 dossiers
  (~12 Go). Si le disque redevient tendu, le levier est de raccourcir
  `RETENTION_IMAGE_KEEP_DAYS` / `RETENTION_PREDEPLOY_KEEP_DAYS`,
  pas de purger en aveugle.

## Politique par défaut

- **Images** : garder prod (cible de `/srv/alcove/current`) + rollback
  (release précédente, ou `RETENTION_ROLLBACK_SHA`) + les 5 plus
  récentes + toutes celles de moins de 14 jours (union : la règle la
  plus protectrice gagne). Une image utilisée par un conteneur ou
  épinglée par un tag non géré (`alcove:demo`, `alcove-latex:*`, tags
  de test…) n'est jamais candidate. Les tags gérés sont
  `ghcr.io/korokira/alcove:sha-<40hex>`, `alcove:demo-*`,
  `alcove:sha-<court>`.
- **Dumps predeploy** : garder ceux de moins de 7 jours, le plus
  récent de chaque semaine ISO sur 4 semaines, et ceux de la prod et
  du rollback. Les `predeploy-*` sans `alcove.dump` ou avec `env`
  dans le nom ne sont jamais touchés (même règle que
  `prune-backups.sh`).
- **Releases** : alignées sur les images gardées ; prod, rollback,
  les 5 plus récentes et celles de moins de 14 jours toujours gardées
  (une release orpheline du jour, image déjà partie, n'est pas balayée
  le jour même).
- **Jamais touchés**, quels que soient les flags : volumes Docker,
  fichiers `.env`, `landing-pre105`, `transition/`, backups
  quotidiens et dumps plats legacy (périmètre de
  `scripts/prune-backups.sh`, issue #110).

⚠️ **Chevauchement avec `prune-backups.sh`** : celui-ci supprime déjà
les predeploy de plus de 7 jours au-delà des 5 plus récents, ce qui
effacerait les hebdomadaires que cette politique veut garder. Ne pas
faire tourner les deux politiques predeploy en même temps : soit
`prune-backups.sh` garde les quotidiens/plats et cet outil les
predeploy (recommandé, il faut alors relever
`BACKUP_PREDEPLOY_KEEP_DAYS`/`BACKUP_PREDEPLOY_KEEP_MIN` côté
prune-backups pour le neutraliser sur les predeploy), soit l'inverse.
Décision opérateur, pas tranchée par cet outil.

## Lancer

```sh
# Dry-run (lecture seule, sudo pour les tailles des dossiers root)
sudo /srv/alcove/current/scripts/retention-disk.py
sudo /srv/alcove/current/scripts/retention-disk.py --json

# Apply : uniquement après validation de la politique par un humain.
# BORG_REPO (et le passphrase Borg) doivent être dans l'environnement,
# comme pour le script de backup node-01 -> node-03.
sudo -E /srv/alcove/current/scripts/retention-disk.py --apply --confirm
```

Portes de sécurité de `--apply`, vérifiées avant toute suppression :

1. `--confirm` en plus de `--apply` ;
2. Borg : `borg list --last 1` sur `BORG_REPO` réussit et l'archive
   la plus récente a moins de 36 h (`RETENTION_BORG_MAX_AGE_HOURS`).
   Attention : Borg exclut aujourd'hui `/srv/backups/**`
   (voir `docs/BACKUPS.md`), donc cette porte prouve un point de
   restauration système frais, pas une copie hors hôte des dumps ;
3. le backup quotidien le plus récent (`alcove.dump` non vide) a
   moins de 36 h ;
4. prod et rollback absents des candidats, sinon tout est annulé.

Réglages par variables d'environnement : `ALCOVE_RELEASES_DIR`,
`ALCOVE_CURRENT_LINK`, `BACKUP_DIR`, `RETENTION_IMAGE_KEEP_RECENT`,
`RETENTION_IMAGE_KEEP_DAYS`, `RETENTION_PREDEPLOY_KEEP_DAYS`,
`RETENTION_PREDEPLOY_WEEKLY_WEEKS`, `RETENTION_ROLLBACK_SHA`.

## Cache BuildKit (recommandation, non appliquée)

Le script rapporte la taille du cache mais ne le purge jamais.
Recommandation opérateur :

- Plafond permanent dans `/etc/docker/daemon.json` (redémarrage Docker
  requis, à planifier) :

  ```json
  {
    "builder": {
      "gc": {
        "enabled": true,
        "defaultKeepStorage": "10GB"
      }
    }
  }
  ```

- En attendant, purge manuelle bornée, jamais pendant un déploiement :

  ```sh
  docker builder prune --keep-storage 10GB   # garde 10 Go de cache chaud
  ```

  Rythme suggéré : hebdomadaire, ou quand `docker system df` montre
  plus de ~15 Go de cache récupérable. Ne pas utiliser
  `docker system prune` / `docker volume prune` : les volumes
  (69 Go, 26 Go « récupérables » au 2026-12-17) contiennent les
  données, ce n'est pas de la rétention, c'est de la perte de données.

## Décision restante

Valider la politique (fenêtres 14 j / 7 j + hebdomadaires, ou plus
courtes), trancher le chevauchement predeploy avec
`prune-backups.sh`, puis lancer le premier `--apply --confirm` en
lisant la sortie du dry-run du jour même.
