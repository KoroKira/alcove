# Relations entre cartes et pads dans Alcove

Une carte affiche le nombre de tâches qui la bloquent. Sa fiche permet de créer
ou retirer un lien avec une carte du même tableau. Le changement est immédiat,
même si l’édition du titre est ensuite annulée.

## Activation sur une base existante

La révision Alembic `f542c0ffee542` crée `pad_ws.pad_relations` et son
index inverse sans modifier les pads. Le démarrage applique la migration si
les migrations automatiques sont activées. Sur une base vide, le bootstrap
ORM crée la même table. Tant que la table manque, l’API renvoie 503 et le
kanban masque les commandes.

Un retour à la révision précédente supprime la table et toutes les relations.
Les pads et les cartes restent intacts. Sauvegarder les liens avant ce retour.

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
