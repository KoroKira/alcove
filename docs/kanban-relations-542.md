# Relations entre cartes et pads dans Alcove

Une carte affiche le nombre de tâches qui la bloquent. Sa fiche permet de créer
ou retirer un lien avec une carte du même tableau. Le changement est immédiat,
même si l’édition du titre est ensuite annulée.

## Activation sur une base existante

La migration reste à préparer conformément à la consigne « migrations, rapport
seulement ». Sans la table, l’API renvoie 503 et le kanban masque les commandes.
Le bootstrap d’une base vide dispose du modèle ORM.

Prévoir une révision Alembic additive et idempotente pour la table
`pad_ws.pad_relations` décrite par `PadRelation`. Clé primaire UUID `id`,
deux références UUID `source` et `target` vers `pad_ws.pads.id` avec cascade
à la purge, deux identifiants de carte varchar(128), type varchar(10).
Reprendre les deux contraintes de contrôle, l’unicité des cinq champs et
l’index inverse sur la cible du modèle. Aucune reprise de contenu nécessaire.
Vérifier sur PostgreSQL le bootstrap, la mise à niveau et deux créations
concurrentes fermant ensemble un cycle avant déploiement.

## Contrat

Sur `/api/pad/{pad_id}/relations`, GET liste les liens visibles et POST prend
`source_card`, `target` (UUID du pad), `target_card` et `kind` (`blocked_by` ou
`related`). Un identifiant de carte vide désigne le pad entier. GET calcule
`blocks` en sens inverse. DELETE sur `/{relation_id}` retire le lien depuis
l’une ou l’autre extrémité. Pour changer le type, retirer puis recréer le lien.

Les deux pads doivent appartenir au même espace. La lecture exige la lecture
des deux, les mutations exigent l’écriture des deux. Un lien dont une carte
a disparu est masqué et reste compté dans les limites. Aucun nettoyage
automatique à la suppression d’une carte. Plafonds de 12 liens par extrémité
et 512 par pad. Refus si la vérification dépasse 64 niveaux ou 512 sommets.
