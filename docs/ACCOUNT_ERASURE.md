# Effacement de compte et de données (procédure client)

Issue #259. Alcove est self-managed ou installé chez le client : cette
procédure s'applique à l'instance du client, sous sa responsabilité
d'opérateur. Elle ne crée aucun compte sur l'infrastructure du
mainteneur.

## Pour l'utilisateur

Réglages → **Supprimer mon compte et mes données** (en bas du dialogue) :

1. **Exporter d'abord** : le bouton ZIP télécharge tout ce que vous
   possédez en formats ouverts (voir [EXPORT.md](EXPORT.md)). Après
   l'effacement, il n'y a pas de retour arrière.
2. **Lire l'aperçu** : il compte ce qui sera supprimé et ce qui sera
   transféré. Un pad ou un espace **partagé** n'est jamais supprimé en
   silence : sa propriété passe au membre restant le plus habilité
   (admin, puis éditeur, commentateur, lecteur pour un pad ; admin,
   puis éditeur, lecteur pour un espace). Les réponses des autres à
   vos commentaires survivent, re-racinées ; vos commentaires, eux,
   disparaissent.
3. **Confirmer fort** : saisir l'adresse e-mail du compte en entier.
   Toute autre saisie est refusée par le serveur, rien n'est touché.

## Ce qui disparaît immédiatement (une transaction)

Compte Alcove, pads personnels avec versions et embeddings (index
RAG/recherche), commentaires personnels, tokens API, clés MCP,
webhooks et leurs livraisons, notifications (reçues et émises comme
acteur), préférences, conversations IA, flashcards et événements de
révision, enregistrements d'idempotence, partages de dossiers, liens
de partage, appartenances, invitations créées par ou adressées à la
personne, événements d'audit où elle était l'acteur (y compris les
actions agent sous ses clés). Mentions et whitelists des pads restants
sont nettoyées. Il ne reste qu'un événement d'audit anonymisé
`account.erased` avec des compteurs, sans identifiant : la preuve que
l'effacement a eu lieu, pas la personne.

L'identité Keycloak est supprimée juste après, via le client admin
dédié (`KEYCLOAK_ADMIN_CLIENT_ID/SECRET`, rôle `manage-users`). Si ce
client n'est pas configuré ou si l'appel échoue, la réponse le dit
explicitement (`keycloak_deleted: false`) et l'écran l'affiche :
l'opérateur supprime alors l'utilisateur dans la console Keycloak
(Users → Delete), puis vérifie qu'une reconnexion est impossible.
Ne jamais annoncer un effacement complet tant que cette étape n'est
pas faite.

Preuve automatisée : `src/backend/tests/test_account_erasure259.py`
(pads, versions, embeddings, logs agent, tokens, notifications,
commentaires, transfert partagé, non-résurrection recherche/export).

## Bornes explicites : ce qui expire, et quand

Un effacement ne réécrit pas les sauvegardes déjà prises. La borne est
la rétention de l'opérateur, à écrire dans le contrat et
l'information des personnes :

| Copie | Borne |
| --- | --- |
| Base de production | Immédiat (transaction ci-dessus) |
| Sauvegardes quotidiennes Alcove + Keycloak | Rotation `scripts/prune-backups.sh` : dossiers quotidiens supprimés après `BACKUP_KEEP_DAYS` (14 jours par défaut), plancher 7 jours, 7 plus récents toujours gardés. Borne d'effacement différé : **14 jours** si la rotation tourne ; si le timer de backup casse, les derniers points sont conservés et la borne glisse d'autant, c'est le compromis assumé anti-perte de données |
| Dumps predeploy | `BACKUP_PREDEPLOY_KEEP_DAYS` (7 jours), 5 plus récents gardés |
| Copie chiffrée hors hôte (Borg) | `borg prune` 7 jours / 4 semaines / 6 mois sur l'instance du mainteneur : une donnée effacée peut y subsister jusqu'à l'expiration de la dernière archive qui la contient, au plus **6 mois** avec cette politique ; le client fixe la sienne et l'écrit |
| Logs applicatifs/techniques de l'hôte | Rotation de l'opérateur, à fixer (recommandé 30 jours) ; les logs ne contiennent pas de contenu de pad par défaut, l'opérateur le vérifie sur son instance |
| Session Redis | Supprimée à l'effacement ; les autres sessions expirent par TTL et le compte Keycloak supprimé empêche toute reconnexion |
| Export ZIP téléchargé | Hors Alcove dès le téléchargement, à la charge du détenteur |

Restaurer une sauvegarde antérieure à un effacement **ressuscite**
les données effacées : toute restauration doit être suivie de la
ré-application des effacements postérieurs au point restauré
(l'événement `account.erased` et le journal opérateur servent de
liste), avant réouverture aux utilisateurs.

## Pour l'opérateur client

1. Vérifier que le client admin Keycloak est configuré, sinon
   l'identité restera à supprimer à la main (voir plus haut).
2. Vérifier que la rotation des sauvegardes tourne réellement
   (timer prune actif, voir [BACKUPS.md](BACKUPS.md)) : sans elle, la
   borne de 14 jours est une promesse vide.
3. Écrire les bornes ci-dessus, adaptées à vos réglages, dans votre
   registre et l'information des personnes
   ([trust/RETENTION-DONNEES.md](trust/RETENTION-DONNEES.md)).
4. Après un effacement, contrôler : connexion impossible, recherche
   et export d'un membre restant sans trace du contenu personnel,
   événement `account.erased` présent.
