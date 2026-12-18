# Décision A2A : pas de code sans pilote demandeur (#274)

Note de décision datée du 2026-12-18, établie sur `main` à `ec8a62b`.
Elle tranche une question de produit et d'architecture pour les offres
Alcove. Ce n'est pas un avis juridique. Elle ne revendique aucune
conformité et aucune certification, pour A2A comme pour le reste :
les formulations du [trust pack](README.md) restent la règle.

## Décision

**Pas de code A2A maintenant. MCP reste le socle agent d'Alcove.**

Aucun serveur A2A, aucun client A2A, aucune Agent Card et aucune
dépendance SDK A2A ne sont ajoutés tant qu'un client ou un pilote
nommé ne demande pas explicitement cette interopérabilité pour un cas
d'usage précis. La décision se rouvre sur les critères de la
section 7, pas sur une intuition de marché ni sur la seule existence
du protocole.

Raison courte : Alcove est un workspace que des agents utilisent via
des outils bornés, pas un agent autonome qui vend des compétences à
d'autres agents. Le besoin déjà prouvé par les offres est « l'agent
du client lit et propose des écritures dans le workspace du client,
sous mandat révocable ». MCP couvre ce besoin aujourd'hui, avec les
garde-fous déjà livrés. A2A couvrirait un besoin différent, encore
sans demandeur : déléguer une tâche longue à un agent pair opaque.

## 1. Ce que chaque protocole fait

- **MCP** connecte un agent à des outils et à des données. Côté
  Alcove : recherche, lecture, écritures opt-in sur les pads du compte
  authentifié, voir [MCP.md](../MCP.md). L'appelant voit le schéma de
  chaque outil ; le serveur applique scopes, confinement workspace,
  budgets, approbations et journal.
- **A2A (Agent2Agent)** connecte un agent à un autre agent. Le pair
  publie une Agent Card (identité, compétences, endpoint, schémas
  d'authentification déclarés), reçoit des messages, exécute des
  tâches à cycle de vie propre (en cours, en attente d'entrée,
  terminée, annulée) et rend des artefacts. L'appelant ne voit ni les
  outils, ni les prompts, ni le raisonnement du pair : c'est un agent
  opaque, pas une fonction. Référence : la
  [spécification A2A](https://a2a-protocol.org/dev/specification/)
  et l'annonce de la
  [version 1.0](https://a2a-protocol.org/v1.0.0/announcing-1.0/),
  qui présente A2A comme complémentaire de MCP, pas comme son
  remplaçant.

Les deux protocoles ne sont donc pas interchangeables. Remplacer MCP
par A2A ferait perdre la granularité outil par outil qui porte
aujourd'hui les garde-fous d'Alcove. Ajouter A2A à côté créerait une
seconde surface d'entrée, avec son propre modèle de tâche, d'identité
et de traçabilité, à maintenir en parallèle.

## 2. État réel vérifié dans le dépôt

Vérifié dans le code et la documentation de `main` à `ec8a62b`, pas
supposé. Le détail d'usage est dans [MCP.md](../MCP.md) et
[API.md](../API.md) ; certaines pages anciennes du trust pack décrivent
encore ces fonctions comme manquantes et doivent être resynchronisées
séparément, le code et MCP.md font foi pour cette note.

| Garde-fou | État réel | Limite honnête |
| --- | --- | --- |
| Approbations humaines (#260) | Mode proposition par clé MCP et par token API : l'écriture crée une proposition avec aperçu avant/après, l'humain approuve ou refuse, expiration 7 jours, suivi par `check_proposal`, transitions journalisées. | Désactivé par défaut ; les lectures restent immédiates ; `pads:share` est incompatible avec le mode proposition. |
| Journal par agent (#261) | Journal par clé/token : outil ou route, pad concerné, horodatage, résultat, lien diff quand il existe, filtres et export JSON/CSV, entrées chaînées par empreinte SHA-256. | Le chaînage détecte une altération si un export est conservé hors instance ; ce n'est pas une signature. Ni arguments d'outil, ni contenu, ni secret dans le journal. |
| Budgets (#262) | Plafonds quotidiens optionnels par clé/token (appels, écritures, pads créés), refus 429 `budget_exceeded` avant exécution, alertes à 80 % et 100 %, refus journalisés. | Sans plafond configuré, la clé est illimitée : le défaut historique ne protège pas. Les connexions OAuth n'ont pas de clé à plafonner. |
| Délégation mandat (#275) | Sous-clés opt-in, mandat toujours plus étroit que celui du mandant et vérifié côté serveur : scopes inclus, plafonds jamais supérieurs, expiration obligatoire (90 jours max), workspace et mode approbation hérités, profondeur max 3, 10 délégués actifs par clé, révocation en cascade, escalades refusées et journalisées. | La délégation reste intra-instance et intra-compte : elle ne fédère pas des agents d'organisations différentes. |
| Red team prompt injection (#263) | Corpus synthétique rejoué en CI (job bloquant `prompt-injection-redteam` + rejeu PostgreSQL), résultats d'outils marqués `content_trust: untrusted`, voir [PROMPT_INJECTION_REDTEAM.md](../PROMPT_INJECTION_REDTEAM.md). | Aucun modèle réel dans la boucle : la suite prouve le rayon d'impact côté serveur, pas qu'un modèle refusera une instruction piégée. |
| Socle MCP | Écriture opt-in, aucun outil de suppression ni de réécriture, clés scopées et révocables avec effet immédiat, liaison workspace optionnelle, verrous optimistes, versions conservées, écritures idempotentes (#264). | Un agent en écriture, dans son budget et son workspace, qui obéit à un contenu piégé peut encore écrire de façon versionnée et réversible. |

Conclusion de l'inventaire : la délégation traçable et bornée existe
déjà dans le périmètre qui compte pour les offres, celui d'une
instance client et de ses agents. Ce qui manque à A2A pour être utile
n'est pas un garde-fou de plus, c'est un demandeur et un agent pair à
exposer.

## 3. Utilité pour les offres

Rappel du modèle, sans exception : jamais de SaaS public, jamais de
comptes clients sur l'infrastructure du mainteneur. Self-managed
gratuit sous licence MIT, installation clé en main sur
l'infrastructure du client, infogérance d'une instance qui reste chez
le client.

| Offre | Ce que A2A apporterait | Verdict |
| --- | --- | --- |
| Self-managed | Découverte d'un agent Alcove par les autres agents du client, délégation de tâches longues entre outils du client. | Faible aujourd'hui : le client branche déjà son agent en MCP avec sa propre clé ; sans agent pair Alcove à découvrir, l'Agent Card ne décrirait que des outils déguisés en compétences. |
| Installation clé en main | Un argument d'interopérabilité si le client a déjà un orchestrateur multi-agent qui parle A2A. | Conditionnel : utile seulement si le client le nomme dans son cahier des charges. À vendre alors comme intégration cadrée du pilote, pas comme fonction générique promise à tous. |
| Infogérance | Supervision de tâches déléguées entre agents du client, traçabilité inter-agents. | Risque net sans demande : chaque tâche longue et chaque webhook de notification deviennent une surface à exploiter, surveiller et expliquer en incident, pour un mainteneur solo sans astreinte. |

Le scénario où A2A deviendrait réellement utile est précis : un
client exploite déjà plusieurs agents d'équipes ou de fournisseurs
différents, veut déléguer à un agent adossé à Alcove une tâche longue
et opaque (par exemple « préparer la synthèse de ce workspace et
rendre un artefact »), et ne veut pas piloter les outils un par un.
Ce scénario suppose d'abord de concevoir cet agent Alcove (compétences,
modèle, prompts, limites), ce qui est un produit, pas un adaptateur de
protocole. Aucun pilote ne l'a demandé à la date de cette note.

## 4. Coût solo

Le coût n'est pas l'écriture d'un endpoint. C'est la surface complète,
portée par une seule personne, en plus de MCP :

- Agent Card et découverte, y compris ce qu'elle révèle de
  l'instance et comment on la tient à jour ;
- cycle de vie des tâches : persistance, états d'attente, annulation,
  reprise, artefacts, rétention et purge ;
- streaming et notifications push, donc webhooks sortants à sécuriser ;
- authentification : les schémas déclarés par chaque pair sont
  hétérogènes, il faut les mapper sur les clés scopées, la liaison
  workspace, les approbations, les budgets et le journal existants,
  sans créer un second système d'autorisation ;
- versionnement du protocole et de ses bindings, dépendance SDK à
  suivre, tests d'interopérabilité contre des pairs réels ;
- documentation, support et explication d'incident pour un protocole
  que les pilotes ne demandent pas encore.

Chaque heure passée là est une heure non passée sur ce que les offres
doivent prouver : installation reproductible chez un tiers, SSO
entreprise, sauvegardes et restauration, effacement, accessibilité.
Pour un mainteneur solo, un protocole sans demandeur est une dette,
pas un actif.

## 5. Sécurité

A2A n'est pas « moins sûr » par nature ; il déplace le risque vers des
endroits qu'Alcove ne contrôle pas encore :

- **Surface d'entrée nouvelle** : endpoint de tâches, découverte
  publique éventuelle qui facilite la reconnaissance de l'instance,
  tâches longues qui consomment des ressources (déni de service par
  délégation en chaîne).
- **Pair opaque** : l'appelant ne voit pas les outils du pair, donc ne
  peut pas appliquer la granularité qui protège Alcove aujourd'hui.
  Dans l'autre sens, un agent Alcove exposé en A2A devrait refuser de
  devenir un relais d'écriture contourant approbations et budgets.
- **Injection par messages et artefacts** : un artefact rendu par un
  pair est du contenu non fiable, au même titre qu'un pad piégé. Le
  corpus #263 couvre les outils MCP, pas les messages A2A ; il
  faudrait l'étendre avant tout code exposé.
- **Délégation confuse** : chaînes de délégation entre organisations,
  identité du demandeur initial perdue en route, risque de « confused
  deputy » si le mandat #275 n'est pas transporté et revérifié à
  chaque saut.
- **Notifications push** : webhooks sortants vers des URL fournies par
  le pair, donc risque SSRF à traiter comme les webhooks existants.
- **Confiance dans l'Agent Card** : une carte déclarative ne prouve
  pas qui est le pair ; même signée, elle suppose une racine de
  confiance que le client doit choisir et gérer.

Aucun de ces points n'est rédhibitoire. Tous demandent du travail de
conception et de test proportionné à un usage réel. Sans pilote, ce
travail serait fait à l'aveugle.

## 6. Délégation et traçabilité comparées

| Question | MCP + existant Alcove | A2A hypothétique |
| --- | --- | --- |
| Qui agit ? | Une clé scopée, liée ou non à un workspace, révocable immédiatement. | Un agent pair identifié par sa carte et son schéma d'authentification, à mapper sur une identité Alcove. |
| Qui délègue à qui ? | Mandat #275 vérifié côté serveur, plus étroit à chaque niveau, profondeur max 3, révocation en cascade. | Délégation de tâche entre pairs ; le mandat Alcove devrait être transporté explicitement, sinon il se perd au premier saut. |
| Qui approuve une écriture ? | L'humain propriétaire, en mode proposition #260, avec aperçu avant/après. | Rien dans le protocole ne remplace cette approbation ; il faudrait la réinjecter dans le cycle de vie de tâche. |
| Qu'est-ce qui est tracé ? | Journal #261 par clé, chaîné, exportable, sans contenu ni secret. | Historique de tâche et artefacts chez chaque pair ; la traçabilité de bout en bout dépend de tous les participants. |
| Qu'est-ce qui borne le coût ? | Budgets quotidiens #262 par clé, refus avant exécution. | À reconstruire côté tâche : une tâche longue peut coûter bien plus qu'un appel d'outil. |
| Que se passe-t-il en incident ? | Révocation de la clé, effet à l'appel suivant, journal consultable. | Annulation de tâche chez un pair, artefacts déjà rendus, responsabilités partagées entre organisations. |

## 7. Critères de réouverture

La décision se rouvre quand **toutes** ces conditions sont réunies :

1. un client ou un pilote nommé demande A2A par écrit, pour un cas
   d'usage décrit en une page : qui délègue, quelle tâche, quel
   artefact attendu, pourquoi MCP outil par outil ne suffit pas ;
2. l'instance concernée est chez le client (self-managed, installation
   ou infogérance), jamais un service public sur l'infrastructure du
   mainteneur ;
3. le périmètre initial est minimal et écrit : une seule compétence,
   lecture seule ou écriture uniquement en mode proposition #260,
   découverte non publique par défaut, liste de pairs autorisés ;
4. le mapping sécurité est conçu avant le code : identité du pair,
   mandat #275 transporté et revérifié, budgets #262 appliqués à la
   tâche, journal #261 alimenté, corpus #263 étendu aux messages et
   artefacts, webhooks push traités anti-SSRF ;
5. le temps d'implémentation, de test d'interopérabilité et de support
   est chiffré et assumé dans le cadre du pilote, avec un critère
   d'arrêt si le pair réel ne se comporte pas comme sa carte le dit.

À la réouverture, le premier livrable est un prototype borné chez ce
pilote, pas une fonction générique annoncée à tous. Si le prototype ne
sert pas le cas d'usage écrit, on s'arrête et cette note est mise à
jour avec ce qui a été appris.

En attendant, l'alternative bon marché pour un client multi-agent est
déjà là : chaque agent reçoit sa propre clé MCP scopée, éventuellement
déléguée sous mandat #275, et l'orchestration reste chez le client.
C'est moins élégant qu'un protocole de pairs, mais c'est livré, borné
et traçable.

## 8. Wording

- Dire : « décision A2A datée du 2026-12-18 : pas de code sans pilote
  demandeur, MCP reste le socle », « délégation traçable sous mandat
  dans l'instance », « prêt à étudier un pilote A2A cadré ».
- Ne jamais écrire « A2A-ready », « compatible A2A garanti »,
  « interopérabilité A2A garantie » ou « agent A2A certifié » à propos
  d'Alcove : rien de tout cela n'existe ni n'a été évalué.
- Ne pas présenter A2A comme un argument de conformité européenne :
  un protocole d'interopérabilité ne prouve ni une obligation précise,
  ni des mesures appliquées, ni une évaluation par un organisme
  compétent. Le vocabulaire du [trust pack](README.md) s'applique.

## Sources

- [MCP.md](../MCP.md) : outils, budgets, journal, approbations,
  délégation (#260, #261, #262, #275).
- [API.md](../API.md) : tokens, budgets, approbations, délégation.
- [PROMPT_INJECTION_REDTEAM.md](../PROMPT_INJECTION_REDTEAM.md) :
  corpus et limites (#263).
- [Spécification A2A](https://a2a-protocol.org/dev/specification/) et
  [annonce A2A 1.0](https://a2a-protocol.org/v1.0.0/announcing-1.0/) :
  Agent Card, tâches, artefacts, complémentarité avec MCP.
- Issue interne #274 : acceptation « note utile ou non pour offres,
  coût, sécurité ; code seulement si pilote demande ».
