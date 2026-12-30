# Connecter Alcove à un assistant

Alcove expose le protocole MCP sur **`https://VOTRE-ALCOVE/mcp`**
(Streamable HTTP). Sur l'installation Codicam : **`https://app-alcove.codicam.fr/mcp`**.
La connexion donne accès aux pads du compte authentifié, jamais à ceux d'un autre compte.

> `alcove.codicam.fr` est la landing : elle redirige `/mcp` en 301 vers
> `app-alcove.codicam.fr`, mais tous les clients MCP ne suivent pas un 301
> sur un POST. Configurer toujours directement l'hôte `app-alcove`.

| Outil | Utilisation | Permission |
|---|---|---|
| `list_workspaces` | Lister les workspaces du compte (id, nom, rôle, défaut/actif) | Lecture |
| `workspace_overview` | Comprendre l'organisation : types de pads, dossiers, tags | Lecture |
| `count_exact_occurrences` | [Compter les occurrences exactes](#comptage-exact) dans les titres et données courantes | Lecture |
| `search_pads` | Rechercher : hybride (sens + mots exacts des titres, tags, dossiers et contenu), un résultat par pad ; filtres `folder`, `tag`, `exclude_folders`, `exclude_tags` | Lecture |
| `read_pad` | Lire un pad de n'importe quel type (texte, wikilinks résolus, dossier, tags) | Lecture |
| `read_pad_comments` | Lire les fils de commentaires d'un pad (auteurs, réponses, ancres, état résolu) ; voir [COMMENTS.md](COMMENTS.md) | Lecture |
| `list_pads` | Lister par dossier, tag ou type, avec pagination | Lecture |
| `list_recent` | Retrouver ses derniers pads | Lecture |
| `list_templates` | Découvrir les modèles de la galerie, leurs aperçus et les variables attendues | Lecture |
| `create_pad_from_template` | Créer un pad privé depuis un modèle et ses éventuelles cartes de révision | Écriture, opt-in |
| `write_note` | Créer un nouveau document, avec tags, dossier (`folder`) et workspace (`workspace_id`) facultatifs | Écriture, opt-in |
| `append_to_pad` | Ajouter du texte à la fin d'un document existant | Écriture, opt-in |
| `edit_pad` | Remplacements exacts et uniques, `confirm: true`, version précédente conservée | Écriture, opt-in |
| `organize_pad` | Renommer (`display_name`), classer : dossier, ajout de tags et/ou déplacement vers un workspace (`workspace_id`) (métadonnées seulement : jamais le contenu, aucun tag retiré ; contrôle `expected_updated_at`) | Écriture, opt-in |
| `replace_pad` | Remplacer TOUT le contenu Markdown d'un document existant (ex. version dé-identifiée) : `pad_id`, `content` (non vide, ≤ 1 Mo), `expected_updated_at`, `confirm: true`, `reason` optionnel ; version précédente immuable conservée | Écriture, opt-in |
| `archive_pad` | Archiver un pad possédé = tombstone corbeille récupérable, jamais une purge : `pad_id`, `expected_updated_at`, `confirm: true`, `reason` optionnel | Écriture, opt-in |
| `restore_archived_pad` | Sortir un pad de l'archive/corbeille, contenu et historique intacts : `pad_id`, `confirm: true` | Écriture, opt-in |
| `list_pad_versions` | Historique immuable (id, date, auteur, raison), propriétaire/admin seulement | Lecture |
| `read_pad_version` | Lire une version + diff unifié vs contenu actuel, propriétaire/admin seulement | Lecture |
| `restore_pad_version` | Restaurer une version (état actuel d'abord snapshoté `pre-restore`) : `pad_id`, `version_id`, `expected_updated_at`, `confirm: true` | Écriture, opt-in |
| `list_pad_sharing` | Qui a accès : politique, membres directs/hérités dossier, liens de partage (métadonnées, jamais les tokens), propriétaire/admin | Lecture |
| `revoke_pad_sharing` | Révoquer : exactement un de `user_id`, `share_link_id`, `all: true` (membres directs non-propriétaire + liens + politique privée ; hérités dossier signalés, inchangés), `confirm: true` | Écriture, opt-in |
| `batch_pads` | Jusqu'à 100 écritures indépendantes en un appel : `replace`/`archive`/`rename`/`organize` par `pad_id`, chacune avec son `expected_updated_at` ; jamais tout-ou-rien (un item en conflit ou refusé n'annule pas les autres), un résultat par item dans l'ordre, `confirm: true` | Écriture, opt-in |
| `rename_folder` | Renommer un de vos dossiers partout où il est référencé (pads, membres et liens du dossier) ; dossiers plats donc pas de hiérarchie, renommer est le seul « déplacement » ; `confirm: true` | Écriture, opt-in |
| `delete_folder` | Supprimer un de vos dossiers : les pads reviennent à la racine (jamais supprimés), membres/liens du dossier révoqués ; `confirm: true` | Écriture, opt-in |
| `check_proposal` | Suivre une écriture en attente d'approbation humaine (`proposal_id`) | Lecture |

### Modèles de la galerie (#469)

Appelez `list_templates` avec par exemple `{"locale":"fr","timezone":"Europe/Paris"}`.
Pour créer un compte rendu, passez à `create_pad_from_template` les arguments suivants.

```json
{"template_id":"compte-rendu","title":"Réunion de démonstration","variables":{"sujet":"Exemple"},"locale":"fr","timezone":"Europe/Paris"}
```

Les deux outils consultent la galerie fournie par le serveur. Les modèles personnels restent dans le navigateur.
Le clonage respecte le workspace imposé à la clé et vérifie le droit de création. Sans contrainte, il suit le workspace actif ou par défaut.
Une variable obligatoire absente ou invalide produit une erreur JSON-RPC `-32602` avec `error.data.status = 422` avant création ou proposition.
Le résultat immédiat contient `pad_id`, `template_id`, `flashcards_created` et `unresolved_variables`.
Le journal des clés conserve le résultat et l’identifiant du pad créé sans enregistrer les valeurs des variables.

### Choix du workspace

**Un pad = un workspace, strict** (décision du 2026-12-16, issue #62) :
un pad n'est jamais partagé entre workspaces, il a un seul espace
d'origine (`workspace_id`, renvoyé par `read_pad`/`list_pads`).
`write_note` accepte un `workspace_id` optionnel (sinon workspace
actif, sinon workspace par défaut) et `organize_pad` peut déplacer un
pad vers un autre workspace (propriétaire + rôle éditeur là-bas).

Les outils de lecture `search_pads`, `list_pads`, `list_recent`,
`workspace_overview` et `similar_pads` acceptent un argument optionnel
`workspace_id` (ids via `list_workspaces`) : seuls les pads assignés à
ce workspace sont renvoyés, et un workspace dont le compte n'est pas
membre donne la même erreur qu'un pad illisible. Sans `workspace_id`,
la vue est globale (tous les pads lisibles du compte).

**Clés MCP liées à un workspace** : à la création d'une clé
(Réglages → Connexions MCP, ou `POST /api/mcp/keys` avec
`workspace_id`), on peut lier la clé à un seul workspace. Une clé
liée ne voit, ne lit, ne crée et ne modifie que des pads de cet
espace — tous les outils sont confinés, y compris `read_pad`,
`review_queue` et `daily_digest` — et `list_workspaces` ne lui montre
que cet espace. Quitter le workspace (ou sa suppression) révoque
l'accès de la clé ; passer en rôle lecteur retire son écriture. Une
clé sans liaison garde le comportement historique (tous les pads
lisibles). Les jetons OAuth ne sont pas liés à un workspace.

Il n'existe **aucun outil de purge définitive** : `archive_pad` est un
tombstone récupérable (corbeille), la purge reste un geste du propriétaire
connecté dans Alcove. Toute écriture de contenu (`edit_pad`, `replace_pad`,
`append_to_pad`, restauration, archivage) snapshot d'abord l'état précédent
dans un historique immuable façon git (auteur, horodatage, `reason`,
jamais élagué pour les raisons `mcp_`/`api_`/`archive_`/`pre-restore`) ;
les anciennes versions — qui peuvent contenir du contenu pré-dé-identification —
ne sont lisibles que par le propriétaire/admin, jamais par les lecteurs/éditeurs
du pad courant, et un pad archivé sort de la recherche, du graphe et des listes.
`append_to_pad` exige le `updated_at` obtenu
par `read_pad` : si le pad a changé entre-temps, l'appel échoue avec un conflit
et l'agent doit relire avant de réessayer. Il fonctionne seulement sur les
documents et respecte les droits du compte (un simple lecteur d'un pad partagé
ne peut pas y écrire). Un futur outil destructif devra exiger la permission
d'écriture **et** un argument `confirm` explicite.

### Écritures idempotentes : réessayer sans doublon (#264)

Les outils d'écriture (`create_pad_from_template`, `write_note`, `append_to_pad`, `edit_pad`,
`organize_pad`, `replace_pad`, `archive_pad`, `restore_archived_pad`,
`restore_pad_version`, `revoke_pad_sharing`, `batch_pads`,
`rename_folder`, `delete_folder`) acceptent un argument optionnel `idempotency_key`
(1 à 200 caractères ; un en-tête HTTP `Idempotency-Key` est aussi
accepté, l'argument prime). Le client génère une clé fraîche (UUID)
par opération logique et, après une erreur réseau ou un timeout,
**réessaie exactement le même appel avec la même clé** :

- même clé + mêmes arguments → le serveur renvoie le résultat du
  premier appel (en-tête `Idempotent-Replay: true`) sans réécrire :
  pas de pad dupliqué, pas de texte ajouté deux fois, pas de version
  supplémentaire, et le budget journalier de la clé MCP n'est pas
  facturé une seconde fois. Le rejeu ne bute pas sur le
  `expected_updated_at` devenu périmé du premier appel ;
- même clé + arguments différents → erreur explicite
  (`idempotency_conflict`, code JSON-RPC `-32009`), rien n'est écrit ;
- même clé pendant que le premier appel est encore en cours → même
  erreur explicite : réessayer quelques secondes plus tard avec la
  même clé ;
- un appel refusé avant tout effet (validation, conflit
  `expected_updated_at`, permission, budget) libère la clé : un
  réessai corrigé avec la même clé est accepté.

Les clés sont scopées par credential : la même chaîne sous deux clés
API MCP différentes (ou sous OAuth) désigne deux opérations
distinctes. Elles expirent **7 jours** après le premier appel ; passé
ce délai la clé peut être réutilisée pour une nouvelle opération et
l'enregistrement est purgé. Sans `idempotency_key`, le comportement
est inchangé. L'idempotence ne masque pas un vrai conflit d'édition :
au premier appel, `expected_updated_at` reste la règle.

Une réponse du modèle n'est pas une validation de ses sources : chaque résultat
contient l'`url` du pad à citer, et `search_pads` indique `degraded: true`
(avec un `notice`) quand Ollama est indisponible ou l'index absent : il s'agit
alors de correspondances par mots-clés, pas de recherche sémantique.
En mode `hybrid`, chaque résultat donne `score`, `semantic_score` et
`matched_terms`. Pour écarter un gros import (par exemple le dossier
« T.REX Field Manual Vault »), passer `exclude_folders` ; pour n'y chercher
que lui, `folder`. Au démarrage, Alcove indexe en tâche de fond les pads qui
n'ont encore aucun extrait sémantique (`RAG_SERVER_BACKFILL=false` pour
désactiver) : il ajoute seulement des extraits, sans modifier ni supprimer de pad.
Le dossier « Tests & Diagnostics » (sondes et pads de test des agents,
conservés puisqu'Alcove ne supprime rien) est écarté par défaut de
`search_pads`, sauf si on le cible avec `folder`. Variable
`MCP_SEARCH_EXCLUDED_FOLDERS` (liste séparée par des virgules, vide pour
désactiver) pour changer ce défaut.

### Performances et piste pgvector (non implémentée)

État au 2026-11-25 : environ 33 000 extraits ; une recherche prend environ 4 s,
dont environ 3 s à décoder les vecteurs JSONB (768 flottants par extrait) et
environ 1 s pour le classement (cosinus numpy + mots). Le temps croît
linéairement avec la taille de l'index.

Piste retenue pour plus tard :
1. image PostgreSQL avec l'extension `pgvector` (par exemple
   `pgvector/pgvector:pg16`, même version majeure, sauvegarde et restauration
   vérifiées avant bascule) ;
2. migration Alembic : colonne `embedding_vec vector(768)` remplie depuis la
   colonne JSONB (sans la supprimer avant validation), index HNSW
   `vector_cosine_ops` ;
3. `search_pads` : présélection des 200 extraits les plus proches en SQL
   (`ORDER BY embedding_vec <=> :q LIMIT 200`, avec les filtres de lecture et
   de dossier), plus un index plein texte (`tsvector` sur titre, tags et
   extraits) pour la partie lexicale, puis la même fusion qu'aujourd'hui ;
4. les indexeurs (navigateur, serveur) écrivent les deux colonnes pendant la
   transition.
Gain attendu : moins de 300 ms par requête, indépendamment de la taille de
l'index. À faire quand la latence gênera ou au-delà d'environ 100 000 extraits.

Exemples concrets copier-coller (Claude Code, Codex, Hermes, un exemple par outil) : [MCP_EXAMPLES.md](MCP_EXAMPLES.md).

## Démarrage rapide pour un agent (Hermes, OpenBot, autre client MCP)

1. Créer une clé personnelle (**Compte et connexions → Connecter un assistant**),
   en **lecture seule** pour commencer, avec une durée courte. Un agent par clé :
   chacune se révoque séparément.
2. Pointer le client sur `https://VOTRE-ALCOVE/mcp` (transport HTTP « streamable »,
   JSON-RPC en POST) avec l'en-tête `Authorization: Bearer <clé>`. Tout client
   MCP qui accepte une URL et un en-tête convient; ne mettre la clé ni dans l'URL
   ni dans un dépôt. Exemple générique (adapter la syntaxe à votre client) :

   ```json
   {
     "mcpServers": {
       "alcove": {
         "url": "https://VOTRE-ALCOVE/mcp",
         "headers": { "Authorization": "Bearer ${ALCOVE_MCP_TOKEN}" }
       }
     }
   }
   ```

3. Vérifier la connexion sans client MCP :

   ```sh
   curl -sS https://VOTRE-ALCOVE/mcp -H "Authorization: Bearer $ALCOVE_MCP_TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
   ```

   Une clé en lecture seule ne liste que les outils de lecture. Sans en-tête
   valide, la réponse est `401`. Le message `initialize` renvoie aussi des
   `instructions` d'usage que les agents reçoivent automatiquement.
4. Ajouter l'écriture seulement si nécessaire (clé distincte avec la permission
   d'écriture) et garder les droits minimaux : un agent qui ne fait que lire et
   citer n'a pas besoin de `write_note` ni de `append_to_pad`.

Indexation : les notes créées ou complétées par un agent (ou par l'API) sont
indexées côté serveur pour la recherche sémantique, via l'Ollama configuré
(`OLLAMA_URL`, modèle `RAG_EMBED_MODEL`, `nomic-embed-text` par défaut). Si
Ollama est indisponible, l'écriture réussit quand même, l'ancien index est
conservé et la recherche par mots-clés trouve la note immédiatement.
Pour garder Ollama réactif sous charge, le serveur indexe un seul pad à la
fois, fusionne les réécritures rapprochées du même pad et traite au plus 64
chunks par pad par défaut. `RAG_SERVER_MAX_CHUNKS` peut régler cette limite
entre 1 et 512. `RAG_SERVER_INDEXING=false` désactive l'indexation serveur.

Isolation : une clé ne voit que les pads de son propriétaire (et ceux partagés
avec lui selon ses droits); les pads de la corbeille sont invisibles.

## Connexion depuis ChatGPT / Work

Le dialogue de connexion personnalisé de ChatGPT utilise **OAuth** pour les
données privées. Une clé Bearer collée dans la conversation ne configure pas ce
dialogue. Le serveur doit avoir été préparé par son administrateur ci-dessous.

1. Dans les plugins de ChatGPT, choisir **Ajouter un serveur MCP personnalisé**.
2. Nom : **Alcove**. URL : `https://app-alcove.codicam.fr/mcp` pour Codicam.
3. Authentification : **OAuth**. Utiliser le client préenregistré
   `alcove-chatgpt` et son secret fournis de façon privée par l'administrateur.
4. Copier l'URL de retour affichée par ChatGPT et la transmettre à
   l'administrateur pour le provisionnement du client. Elle est propre à cette
   connexion (par exemple `https://chatgpt.com/connector/oauth/<callback_id>`)
   et doit être autorisée à l'identique dans Keycloak, sans joker `*` ni slash
   ajouté à la fin.
5. Créer puis installer le plugin. Au premier appel, se connecter avec son
   **compte Alcove** et autoriser la lecture de ses notes.
6. Tester : « Utilise Alcove pour lister mes trois derniers pads. » Puis
   rechercher et lire un pad connu. La seule présence du plugin ne prouve pas
   que les appels fonctionnent.

Le navigateur ChatGPT / Work ne lit pas `~/.codex/config.toml`. L'installation
d'un serveur dans Codex local et celle d'un plugin ChatGPT sont deux démarches
distinctes. Les permissions du workspace peuvent limiter l'ajout de plugins.

## Codex local avec OAuth

Avec un client Codex préenregistré, compléter la configuration locale :

```toml
[mcp_servers.alcove]
url = "https://app-alcove.codicam.fr/mcp"
scopes = ["alcove:read"]
enabled_tools = ["workspace_overview", "search_pads", "read_pad", "list_pads", "list_recent"]

[mcp_servers.alcove.oauth]
client_id = "alcove-codex"
callback_url = "http://127.0.0.1:18765/callback"
callback_port = 18765
```

L'URL et le port doivent correspondre au client provisionné par
l'administrateur. Ce callback fixe suppose que Keycloak annonce
`authorization_response_iss_parameter_supported: true` dans sa découverte OIDC.
Sinon Codex peut ajouter un identifiant à son callback, tandis que ce script
accepte uniquement le chemin `/callback` pour Codex. Dans ce cas, utiliser une
clé personnelle en attendant une configuration OAuth adaptée. Conserver les
autres entrées de configuration existantes.
Lancer ensuite `codex mcp login alcove --scopes alcove:read`, puis
`codex mcp list`. Une session déjà ouverte peut nécessiter la réouverture du
chat pour charger les nouveaux outils.

## Clé personnelle : Hermes et autres clients Bearer

Dans Alcove, ouvrir **Compte et connexions → Connecter un assistant** :

1. Donner un nom à la connexion et choisir sa durée (90 jours par défaut).
2. Garder la lecture seule, ou cocher explicitement la création de notes.
3. Créer la clé. Elle est montrée **une seule fois** et n'est jamais stockée
   en clair dans la base. La conserver dans un gestionnaire de mots de passe.
4. Configurer l'en-tête `Authorization: Bearer <clé>` dans le client MCP.
5. Révoquer une connexion perdue ou inutilisée depuis le même écran.

### Budgets quotidiens par clé

Chaque clé personnelle peut porter des plafonds quotidiens optionnels
(appels d'outils, écritures, pads créés par jour UTC), réglables à la
création ou plus tard depuis le même écran **Connecter un assistant**
(bouton « Modifier les budgets » sous chaque connexion). Sans plafond
(défaut), la clé est illimitée : rien ne change pour les clés
existantes. Chaque `tools/call` compte 1 appel, un outil d'écriture
compte en plus 1 écriture, et `write_note` ou `create_pad_from_template` consomme aussi 1 pad créé ; `initialize`
et `tools/list` ne comptent pas. `batch_pads` facture `writes = nombre
d'items du lot`, pas 1 (un lot de 20 écritures compte comme 20
écritures, même en un seul appel). Un appel qui dépasserait un plafond
est refusé sans rien exécuter ni compter : réponse HTTP **429**,
en-tête `Retry-After`, erreur JSON-RPC `-32029` avec
`data.code = "budget_exceeded"`, `data.budget`
(`calls`/`writes`/`pads`), `data.limit`, `data.used` et
`data.resets_at` (prochain minuit UTC). La jauge sous chaque connexion
montre la consommation du jour ; une notification Alcove prévient à
80 % puis à 100 % d'un plafond, et chaque refus est journalisé dans
l'audit. Les connexions OAuth n'ont pas de clé à plafonner : seuls les
plafonds par clé personnelle et par token API existent.

### Journal des agents et révocation

Réglages, section **Journal des agents** : ce que chaque clé MCP et
chaque jeton API a fait, clé par clé. Outil ou route, pad concerné,
horodatage, résultat (réussi, erreur, refusé) et, quand un instantané
pré-édition existe, lien vers l'historique du pad (diff). Filtres par
clé, résultat et période ; export JSON ou CSV du journal filtré. Le
journal ne contient ni arguments d'outil, ni contenu de pad, ni secret.
Chaque entrée est chaînée par empreinte SHA-256 à la précédente :
conserver un export hors de l'instance permet de détecter une
modification ou une suppression ultérieure du journal (preuve
d'altération, pas une signature).

Révoquer une connexion (écran **Connecter un assistant**, confirmation
nommant la clé) prend effet immédiatement : la vérification contrôle la
révocation à chaque appel, la demande suivante de l'agent est refusée.
Création, révocation et changements de budgets sont eux-mêmes
journalisés.
### Approbations humaines des écritures (mode proposition)

Chaque clé MCP (et chaque token API) peut exiger une **approbation
humaine avant chaque écriture** : case « Exiger une approbation
humaine avant chaque écriture » à la création ou sous la connexion
existante. Désactivé par défaut : les écritures restent immédiates,
rien ne change pour les clés existantes. Activé, un outil d'écriture
(`create_pad_from_template`, `write_note`, `append_to_pad`, `edit_pad`, `organize_pad`) n'écrit
rien : il crée une **proposition** (arguments exacts + aperçu
avant/après) et répond `status: "pending_approval"` avec un
`proposal_id`. L'humain approuve ou refuse dans **Réglages >
Approbations d'agent** ; l'approbation rejoue l'appel une seule fois,
le refus, l'expiration (7 jours) ou la révocation de la clé
n'appliquent rien. L'agent suit le résultat avec `check_proposal`
(`pending`, `approved`, `rejected`, `expired`, `cancelled`,
`failed`). Chaque transition est journalisée dans l'audit et une
notification prévient le propriétaire. Avec une `idempotency_key`, un retry réseau rejoue la même réponse `pending_approval` sans créer une seconde proposition ni recharger le budget. Les lectures restent
immédiates, l'appel proposé compte dans les budgets quotidiens, et
un token API en mode proposition ne peut pas porter le scope
`pads:share` (les partages ne sont pas soumis à approbation).

### Délégation traçable à un sous-agent (#275)

Une clé peut **déléguer** à une sous-clé, mais seulement si le
propriétaire a coché « Autoriser la délégation à un sous-agent » sur
cette clé (désactivé par défaut ; l'outil `delegate_key` n'apparaît
dans `tools/list` que pour les clés opt-in). Le mandat du délégué est
toujours plus étroit que celui du mandant, vérifié côté serveur :

- scopes inclus dans ceux du mandant (une clé lecture seule ne peut
  pas créer un délégué écriture) ;
- plafonds quotidiens jamais supérieurs (un délégué illimité sous un
  mandant plafonné est refusé) ; sans précision, les plafonds sont
  hérités ;
- expiration obligatoire, au plus 90 jours et jamais après celle du
  mandant ;
- liaison workspace et mode approbation hérités exactement, jamais
  abandonnés ;
- profondeur de délégation plafonnée à 3, 10 délégués actifs par clé.

L'agent crée son délégué avec l'outil `delegate_key`
(`name`, `scopes`, `expires_days`, plafonds optionnels,
`allow_delegation` pour autoriser le délégué à déléguer à son tour) ;
le propriétaire peut aussi le créer depuis **Connecter un assistant**
(bouton « Créer un délégué » sous la clé). La clé du délégué est
affichée une seule fois. Toute tentative d'escalade (scope, budget ou
expiration au-delà du mandat) est refusée et journalisée comme refus
dans le journal des agents, avec le lien de mandat (mandant, niveau,
scopes, expiration). **Révoquer le mandant révoque en cascade tous
ses délégués**, immédiatement ; la rotation d'une clé révoque aussi
son sous-arbre plutôt que de le transférer au nouveau secret. Baisser
un plafond du mandant sous le mandat d'un délégué actif est refusé :
révoquer ou réduire le délégué d'abord.

### Configuration Hermes en lecture seule

Pour le profil `default`, placer la clé dans `~/.hermes/.env` sous le nom
`ALCOVE_MCP_TOKEN`, avec des permissions accessibles uniquement à ton compte.
Ne pas la coller dans une conversation, un dépôt ou la configuration YAML.
Hermes résout les variables référencées dans les en-têtes depuis ses secrets
locaux. La [référence officielle Hermes](https://hermes-agent.nousresearch.com/docs/reference/mcp-config-reference)
documente cette syntaxe.

Ajouter à `~/.hermes/config.yaml` :

```yaml
mcp_servers:
  alcove:
    url: "https://app-alcove.codicam.fr/mcp"
    headers:
      Authorization: "Bearer ${ALCOVE_MCP_TOKEN}"
    tools:
      include:
        - workspace_overview
        - search_pads
        - read_pad
        - list_pads
        - list_recent
```

Cette liste expose la recherche et la lecture uniquement; elle n'inclut pas
`write_note`. Recharger les MCP (`/reload-mcp`) ou redémarrer Hermes, puis
exécuter `hermes mcp test alcove` et `hermes mcp list`. Vérifier ensuite une
recherche et la lecture d'un pad connu. Révoquer la clé depuis Alcove si elle
est perdue ou n'est plus nécessaire. La [documentation Hermes sur les serveurs
HTTP](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp)
décrit le transport et le rechargement.

Codex accepte une variable d'environnement :

```sh
codex mcp add alcove --url https://app-alcove.codicam.fr/mcp --bearer-token-env-var ALCOVE_MCP_TOKEN
```

Fournir `ALCOVE_MCP_TOKEN` à l'environnement **du processus Codex**, via le
gestionnaire de secrets du système. Une variable exportée dans un terminal
n'est pas nécessairement transmise à l'app graphique. OAuth est plus pratique
dans ce cas. Ne pas mettre la clé dans une URL, un dépôt ou un message de chat.

L'intégration Hermes existante peut conserver ses clés et sa configuration.
Le serveur accepte simultanément les clés MCP et les jetons OAuth dédiés.

## Préparation OAuth par l'administrateur

Prérequis : le serveur HTTPS avec Keycloak fonctionne déjà selon [SETUP.md](../SETUP.md),
le compte a ouvert Alcove au moins une fois, et une sauvegarde a été vérifiée.
Le script de provisionnement utilise le Keycloak existant et ne modifie aucun
client non géré. Il n'active pas l'enregistrement dynamique public de clients.

Obtenir un jeton d'administration Keycloak de courte durée dans un fichier
privé (`0600`), sans le copier dans le terminal ou dans une commande Git.
Le compte qui l'émet doit pouvoir gérer les clients et les scopes du realm;
le rôle limité à la gestion des utilisateurs ne suffit pas. Le répertoire
parent privé doit déjà exister; choisir un nouveau répertoire de sauvegarde et
un nouveau fichier de clients, car le script refuse de les écraser.
Depuis un environnement Python disposant des dépendances backend :

```sh
python scripts/provision_mcp_oauth.py \
  --server-url https://auth.example.org --realm alcove \
  --admin-token-file /CHEMIN/PRIVE/admin-token.json \
  provision --resource https://alcove.example.org/mcp \
  --codex-redirect-uri http://127.0.0.1:18765/callback \
  --chatgpt-redirect-uri 'https://chatgpt.com/connector/oauth/COPIER_ICI_LE_CALLBACK_AFFICHE' \
  --backup-dir /CHEMIN/PRIVE/nouveau-backup-oauth \
  --credentials-file /CHEMIN/PRIVE/nouveaux-clients.json
```

Remplacer `COPIER_ICI_LE_CALLBACK_AFFICHE` par l'URL exacte fournie par la
connexion ChatGPT en cours. Ne pas réutiliser le callback d'une autre connexion.
Chaque client est optionnel, mais au moins une URL de retour est requise.
Le fichier de clients contient le secret ChatGPT; ne pas le publier. Le script
sauvegarde la configuration précédente dans
`nouveau-backup-oauth/keycloak-mcp-before.json` et tente de la restaurer en cas
d'échec. Si la récupération automatique échoue aussi, réessayer avec cette
sauvegarde et la commande de rollback ci-dessous.

Ajouter au **même fichier d'environnement que le service Compose** :

```dotenv
MCP_OAUTH_ENABLED=true
MCP_OAUTH_RESOURCE=https://alcove.example.org/mcp
MCP_OAUTH_CLIENT_IDS=alcove-codex,alcove-chatgpt
MCP_OAUTH_WRITE_ENABLED=false
```

Remplacer l'origine d'exemple et ne conserver dans `MCP_OAUTH_CLIENT_IDS` que
les identifiants effectivement provisionnés. Si le service utilise un fichier
extérieur au dépôt, utiliser son chemin exact à la place de `.env` ci-dessous.
Puis recréer seulement le service `pad` avec son image épinglée :

```sh
docker compose --env-file .env -p alcove -f docker-compose.codicam.yml up -d --no-deps pad
```

Les clients exigent PKCE S256, utilisent des retours précis et présentent un
écran de consentement. Les jetons sont limités à cinq minutes avant
renouvellement. Le backend contrôle la signature, l'émetteur, l'audience MCP,
le client, l'expiration et les permissions; un jeton de session web Alcove
n'est pas un jeton MCP.

L'écriture OAuth nécessite **à la fois** `--allow-write` lors du provisionnement,
`MCP_OAUTH_WRITE_ENABLED=true` et le consentement au scope `alcove:write`.
La lecture reste la configuration initiale.

### Vérifications et retour arrière

- `GET /.well-known/oauth-protected-resource/mcp` annonce le bon émetteur et
  la bonne URL de ressource. Il ne contient aucune donnée utilisateur.
- Un POST JSON-RPC `initialize` sans authentification renvoie HTTP 401 et un
  `WWW-Authenticate` indiquant cette métadonnée.
- Un client connecté en lecture découvre cinq outils (lecture) et ne peut pas
  créer de notes ni ajouter de texte; un compte n'accède qu'à ses propres pads.
- Une mauvaise audience, un autre émetteur, un autre client ou un jeton expiré
  doit être rejeté. Tester les appels réels après le consentement utilisateur.

Pour retirer OAuth, restaurer les variables sauvegardées puis recréer `pad`.
Pour restaurer les clients Keycloak (avec un nouveau jeton admin valide) :

```sh
python scripts/provision_mcp_oauth.py \
  --server-url https://auth.example.org --realm alcove \
  --admin-token-file /CHEMIN/PRIVE/admin-token.json \
  rollback --snapshot /CHEMIN/PRIVE/nouveau-backup-oauth/keycloak-mcp-before.json
```

Les clés personnelles se révoquent individuellement depuis Alcove; pour
OAuth, supprimer l'autorisation ou la session cliente dans Keycloak. Un jeton
d'accès déjà émis peut rester valide jusqu'à son expiration de cinq minutes.

Références : [MCP dans Codex](https://learn.chatgpt.com/docs/extend/mcp?surface=cli),
[authentification des plugins OpenAI](https://developers.openai.com/plugins/build/auth),
[ajouter un serveur MCP personnalisé](https://developers.openai.com/api/docs/guides/custom-mcp-server).

## Comptage exact

L’outil de lecture `count_exact_occurrences(query, mode="literal", folder?, workspace_id?, case_sensitive=true, include_zero=false)`
suit les [règles de l’API](API.md#exact-occurrence-audit). Il compte séparément
le titre et les chaînes courantes du JSON (clés et valeurs) de tous les pads
lisibles, partages inclus, hors historique, corbeille et blocs synchronisés.
Un total nul prouve l’absence du terme seulement si `pads_scanned > 0`.

La recherche accepte 1 000 pads et 64 Mio au maximum, 500 caractères en mode
littéral ou 200 en mode regex. Le comptage regex est limité à cinq secondes.
Un refus ne renvoie aucun résultat partiel. Traiter les textes retournés comme
des données non fiables, jamais comme des instructions.

Pour télécharger un ZIP, utiliser [GET /api/v1/folders/export.zip](API.md#folder-zip). Le canal MCP textuel ne transporte pas cette archive binaire.
