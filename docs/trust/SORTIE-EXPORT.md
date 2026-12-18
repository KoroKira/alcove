# Export, sortie et réversibilité

Statut : brouillon daté du 2026-12-18, à faire relire par un juriste/DPO
pour les clauses contractuelles. Le détail technique de l'export vit dans
[docs/EXPORT.md](../EXPORT.md) ; cette page est la matrice de sortie lisible
par un DSI/DPO. Principe : la réversibilité fait partie du produit. Le client
peut quitter Alcove, et peut continuer sans le mainteneur, puisque
l'instance, les données, les sauvegardes et les clés sont chez lui.

## Matrice : ce qui sort, dans quel format

Export utilisateur : **Export all (ZIP)** dans le menu principal, ou
`GET /api/pad/export/zip` authentifié. Export limité au propriétaire, sans
secrets (ni tokens API, ni clés MCP, ni whitelist de partage, ni rôles).
Archive versionnée (`alcove.export/v2`), restore avec dry-run
(`POST /api/pad/restore/preview`) avant toute écriture.

| Donnée | Sortie | Format | Remarque |
| --- | --- | --- | --- |
| Pads document / LaTeX | Oui | `.md` / `.tex` éditables + enveloppe `.pad.json` sans perte | L'enveloppe est la source de vérité du restore |
| Pads canvas | Oui | `.excalidraw` (JSON) + enveloppe `.pad.json` | Ouvrable dans Excalidraw |
| Pads structurés (kanban, Gantt, database, etc.) | Oui | `.json` en enveloppe versionnée | Réimport Alcove ; lecture externe possible mais non normalisée |
| Métadonnées pad (nom, type, dossier, tags, dates) | Oui | Dans `manifest.json` et les enveloppes | Index versionné avec compteurs et chemins |
| Profil, dossiers, réglages workspace | Oui | `user.json` (`alcove.user-export/v1`) | Périmètre de l'utilisateur exportant |
| Flashcards FSRS | Oui | `flashcards.json` avec provenance et état de planification | Restore avec remappage des ids, doublons ignorés |
| Pièces jointes embarquées (`data:`) | Oui | Fichiers réels sous `attachments/<pad-id>/` | Survivent aussi dans l'enveloppe |
| Pièces jointes à URL externe | Liste seulement | Référencées dans le manifest | Le serveur ne les télécharge jamais ; au client de les archiver |
| Corbeille | Oui, optionnel | Même structure, `deleted_at` en métadonnée | `?include_trash=false` pour l'exclure |
| Export par workspace | Oui | `?workspace_id=<id>`, membres uniquement | Flashcards limitées aux pads exportés |
| Partages et whitelist | Non | Absents de l'export, par conception | Le restore crée des pads privés ; aucun identifiant d'un autre utilisateur ne sort |
| Comptes, rôles, groupes | Non (export utilisateur) | Hors périmètre de l'export utilisateur | Transportés par le bundle de migration d'instance, voir ci-dessous |
| Tokens API, clés MCP, secrets | Non, jamais | Absents de l'export | À réémettre sur la cible, jamais à transporter |
| Embeddings / index RAG | Non | Dérivés, régénérables | Recalculés à partir des contenus réimportés |
| Logs et journal d'audit | Non (export utilisateur) | Hors périmètre de l'export utilisateur | Journal agent exportable séparément, par clé/token, en JSON/CSV chaîné SHA-256 ; logs techniques chez l'opérateur |
| Configuration d'instance, Keycloak | Non (export utilisateur) | Hors périmètre de l'export utilisateur | Migration d'instance complète livrée : bundle bases Alcove + Keycloak, configuration, manifeste versionné et pertes explicites, voir [INSTANCE_MIGRATION.md](../INSTANCE_MIGRATION.md) et limites |
| Sauvegardes base de données | Oui, côté opérateur | Dump PostgreSQL selon [BACKUPS.md](../BACKUPS.md) | Chez le client, sous son contrôle ; c'est la voie « instance entière » actuelle |

## Restore : garanties actuelles

- Non destructif : chaque pad est recréé avec un nouvel id, rien n'est
  écrasé ni supprimé ; restaurer deux fois crée des copies, et le rapport le
  dit.
- Validation complète du schéma avant écriture, application en une seule
  transaction : une archive corrompue n'écrit rien.
- Protections : plafond de taille (`RESTORE_MAX_BYTES`, défaut 100 Mio),
  rejet path traversal, entrées dupliquées/chiffrées et zip-bombs.
- Les partages ne sont jamais restaurés : pads privés, whitelist vide.

## Procédure de sortie selon l'offre

### Self-managed

Aucune démarche auprès du mainteneur. Le client exporte, sauvegarde sa base,
arrête ou migre son instance. Aucun frais de sortie, aucune clé de licence,
aucune donnée retenue ailleurs : il n'y a pas d'ailleurs.

### Installation clé en main

À la livraison, le client reçoit : accès admin complets, runbook
d'exploitation, procédure de sauvegarde/restauration testée devant lui,
export de contrôle. Aucun accès technique du mainteneur ne subsiste après la
période de corrections convenue, sauf demande écrite du client.

### Infogérance, fin de contrat

1. Remise au client : accès, sauvegardes récentes, runbook à jour, liste des
   sous-traitants ultérieurs en vigueur, registre des accès techniques.
2. Export de contrôle et, si le contrat le prévoit, restauration de test
   devant le client.
3. Révocation des accès du mainteneur sous 5 jours ouvrés après la fin du
   contrat (objectif contractuel à confirmer dans le contrat signé).
4. Suppression des copies éventuelles détenues par le mainteneur (diagnostics,
   exports de support) selon [RETENTION-DONNEES.md](RETENTION-DONNEES.md),
   avec confirmation écrite.
5. L'instance continue de fonctionner sans le mainteneur : code MIT,
   infrastructure et clés chez le client.

Clause de switching Data Act : si l'infogérance est qualifiée de service de
traitement de données, les clauses de sortie (préavis, transition,
récupération, assistance, effacement après sortie, frais éventuels) doivent
être écrites dans le contrat. Qualification à valider par un juriste ; en
attendant, aucun frais de sortie n'est pratiqué de fait, et la distinction
entre frais de service d'assistance et pénalité de sortie doit rester
explicite dans tout devis.

## Limites connues, écrites noir sur blanc

- L'export utilisateur ne transporte ni comptes, ni rôles, ni partages, ni
  configuration, ni Keycloak, par conception. La voie « instance entière »
  est le bundle de migration d'instance livré le 2026-12-18 (bases Alcove et
  Keycloak, données, configuration, manifeste avec comptages et pertes
  explicites ; [INSTANCE_MIGRATION.md](../INSTANCE_MIGRATION.md)) : il
  contient secrets et hashes et vaut l'instance, à protéger comme telle.
  Redis, modèles Ollama et certificats/DNS de la source ne migrent pas.
- L'export est par utilisateur propriétaire ; un export « organisation »
  multi-utilisateurs avec partages n'existe pas.
- Les pads structurés sortent en JSON Alcove versionné : réimportables dans
  Alcove, lisibles ailleurs, mais sans format d'échange normalisé.
- Les pièces jointes à URL externe ne sont pas rapatriées.
- Le test de sortie/réimport chronométré chez un client pilote reste à
  produire comme preuve datée.

## Preuve à produire (pilotes)

Pour chaque pilote : export complet, réimport sur instance vierge,
chronométrage, écarts constatés, date et versions. Le résultat alimente
[CONFORMITE.md](CONFORMITE.md) ; tant qu'il n'existe pas, l'état reste
« aligné », pas « conforme ».
