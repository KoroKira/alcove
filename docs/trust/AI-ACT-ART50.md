# AI Act art. 50 : transparence, provenance, fiche système

Statut : brouillon daté du 2026-12-18, à faire relire par un juriste/DPO.
Ce document prépare la transparence exigée par l'article 50 du règlement
européen sur l'IA ; il ne revendique aucune conformité AI Act. Calendrier de
travail vérifié le 2026-12-17 sur les sources officielles citées dans
[CONFORMITE.md](CONFORMITE.md) : pratiques interdites et maîtrise de l'IA
depuis le 2025-02-02, obligations GPAI depuis le 2025-08-02, application
générale et transparence art. 50 depuis le 2026-08-02, marquage des systèmes
déjà sur le marché au 2026-12-02, haut risque annexe III au 2027-12-02,
annexe I au 2028-08-02. À revérifier à chaque révision.

## Qualifications probables, à valider juridiquement

- Le mainteneur peut être **fournisseur** du système Alcove s'il le met sur
  le marché sous son nom, y compris en open source : l'open source n'exempte
  pas de l'article 50.
- Le client qui exploite une instance est **déployeur** ; il informe ses
  utilisateurs, encadre les usages et supervise.
- Intégrer un modèle tiers ne fait pas automatiquement du mainteneur un
  fournisseur de modèle GPAI. Entraîner ou fine-tuner un modèle et le mettre
  sur le marché changerait la qualification.
- Rebranding ou modification substantielle par un tiers peut déplacer la
  qualification de fournisseur ; à traiter dans la politique de marque.

## Transparence envers les utilisateurs (art. 50)

Ce qui doit être vrai et visible dans chaque instance, à vérifier écran par
écran avant de le revendiquer :

1. **Interaction IA signalée** : quand l'utilisateur discute avec
   l'assistant, génère un résumé, des flashcards ou un quiz, ou reçoit une
   suggestion de tags/liens, l'interface indique qu'il interagit avec un
   système d'IA, sauf si c'est évident du contexte.
2. **Contenu généré marqué** : les contenus produits ou modifiés par l'IA
   (résumés, cartes, digests, notes écrites par un agent MCP) sont
   identifiables comme tels par l'utilisateur, avec leur provenance.
3. **Marquage lisible par machine** : quand l'art. 50 l'exige pour des
   sorties synthétiques, un marquage technique doit accompagner le contenu.
   État actuel : à formaliser dans le produit ; ne pas le revendiquer avant
   preuve datée.
4. **Information du déployeur** : le client informe ses utilisateurs des
   usages IA de son instance, des modèles et connecteurs actifs, et des
   limites connues ; modèle de mention ci-dessous.

Mention type pour le client, à adapter et faire valider :

> Cette instance Alcove utilise des fonctions d'IA : `[assistant, résumés,
> flashcards, recherche RAG, agents MCP : lister les usages réels]`.
> Modèle(s) : `[local sur notre infrastructure / fournisseur, pays]`.
> Les contenus générés par l'IA sont signalés et doivent être relus par un
> humain avant diffusion. Aucune décision produisant des effets juridiques
> ou significatifs sur une personne n'est prise de façon uniquement
> automatisée dans Alcove `[à confirmer par le client selon ses usages]`.
> Contact : `[référent]`.

## Provenance des contenus et des générations

État aligné : captures avec source et URL canonique, citations RAG, détection
de doublons à l'ingest, tags suggérés en attente de validation humaine,
flashcards avec provenance du pad source, versions conservées sur édition,
journal par clé des actions agent, exportable et chaîné.

État produit au 2026-12-18 (#255, tranche chat/assistant) : mention
d'interaction IA toujours visible dans le panneau assistant (chat et
recherche) et la page Chat, avec le modèle sélectionné ; chaque réponse
de l'assistant porte une ligne de provenance (modèle, fournisseur
Ollama, horodatage de fin de génération, nombre de sources citées,
identifiant de génération), persistée avec la conversation avec les
références des sources citées (sans extraits) ; l'ajout d'une réponse
au notebook emporte un bloc Provenance dans le pad créé. Les réponses
antérieures à ce marquage affichent « détails de génération non
enregistrés » plutôt que des métadonnées inventées.

État produit au 2026-12-18 (#255, tranche autres sorties + relecture) :
les sorties générées hors chat portent la même marque discrète et leur
provenance quand elle est connue (modèle, fournisseur Ollama,
horodatage, identifiant de génération) : flashcards et quiz générés
(provenance persistée avec la carte), tags/liens/entités suggérés par
le modèle, résumé de note quotidienne et digests d'ingest (bloc
Provenance écrit dans le pad), rapport de recherche (provenance émise
par le serveur, bloc dans la note créée), flashcards/diagramme insérés
dans un pad. Les pads créés via une clé MCP/token API sont marqués
« Créé par un agent » (canal de création persisté ; inconnu pour les
pads antérieurs, jamais supposé humain). Le digest matinal et la
suggestion de dossier à l'ingest sont algorithmiques, sans IA
générative : l'interface le dit au lieu de les marquer comme générés.
Relecture humaine traçable : une réponse d'assistant ou une carte
générée peut être marquée « relue » ; qui et quand sont tamponnés par
le serveur depuis la session et persistés avec l'objet, décochable.

Reste à formaliser : le marquage lisible par machine au sens strict
(métadonnées structurées exportables), l'identité de l'agent demandeur
au-delà du canal de création (append/edit MCP restent couverts par
l'audit et les notifications d'écriture agent, pas par une marque dans
le contenu), la relecture « corrigée » distinguée de « relue », les
sorties internes (extraction mémoire agent, titre suggéré confirmé par
l'utilisateur) et le rétro-marquage des contenus antérieurs. Tant que
cette chaîne n'est pas complète dans le produit, l'état reste
« aligné, partiel » dans [CONFORMITE.md](CONFORMITE.md).

## Fiche système Alcove (modèle, par version)

À remplir et dater à chaque release concernée. Version de référence de ce
brouillon : `main` à `dc494ad`, 2026-12-18.

| Champ | Contenu |
| --- | --- |
| Système et version | Alcove `[version ou commit]`, licence MIT, auto-hébergé chez le déployeur |
| Finalité prévue | Workspace visuel collaboratif : pads typés, projet, LaTeX, révision espacée, capture avec provenance, agents MCP gouvernés |
| Finalités exclues | Voir usages interdits ci-dessous |
| Fonctions IA | Chat contextualisé avec citations, résumés, flashcards et quiz générés, tags/liens suggérés, RAG hybride, digest, écritures d'agents MCP |
| Modèles | Aucun modèle fourni par Alcove ; modèle local Ollama ou fournisseur tiers choisi et contracté par le déployeur, clés du déployeur ; registre ci-dessous |
| Données d'entrée | Contenus des workspaces auxquels l'utilisateur ou la clé agent a accès ; cloisonnement strict par workspace |
| Supervision humaine | Écriture agent opt-in, aucun outil de suppression, clés scopées et révocables, verrous optimistes ; approbations humaines opt-in par clé MCP/token API (mode proposition), budgets quotidiens par clé avec alertes 80 %/100 %, délégation sous mandat borné ; approbations désactivées par défaut et budgets illimités sans plafond configuré |
| Limites connues | Journal par clé exportable et chaîné livré (chaînage, pas signature) ; red team prompt injection en CI sur corpus synthétique, sans modèle réel ; marquage lisible par machine au sens strict à formaliser ; PKCE S256 + nonce du login web livrés ; MFA TOTP livrée mais activation à prouver instance par instance |
| Risques résiduels | Prompt injection via contenus non fiables, fuite via connecteur trop permissif, contenu généré trompeur diffusé sans relecture |
| Mesures | Moindre privilège, lecture seule par défaut recommandée, une clé par agent, expiration, révocation, versions, export complet, procédure incident IA dans [INCIDENTS.md](INCIDENTS.md) |
| Maîtrise de l'IA | Formation référents prévue dans l'offre installation ; documentation MCP et exemples ; le déployeur forme ses utilisateurs selon ses usages |

## Registre des modèles et connecteurs MCP (modèle par instance)

Une ligne par modèle ou connecteur réellement actif. « Aucun modèle tiers,
local uniquement » est une réponse valable et préférable quand elle est vraie.

| Nom | Type (modèle local / modèle tiers / embeddings / connecteur MCP) | Fournisseur et pays | Données reçues | Rétention fournisseur | DPA fournisseur | Option locale ou UE | Workspaces accessibles | Lecture / écriture | Activé le, par qui | Revue le |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` | `[À COMPLÉTER]` |

Règles : aucun modèle ni connecteur activé sans ligne au registre ; clés du
client uniquement ; relecture du registre à chaque changement et au minimum
trimestrielle en infogérance ; révocation immédiate en cas d'incident.

## Usages interdits et exclus

Interdits dans Alcove, contractuellement et par les réglages par défaut,
sauf dossier complet et validation juridique écrite préalable :

- Pratiques interdites par l'AI Act, notamment notation sociale,
  manipulation exploitant des vulnérabilités, reconnaissance des émotions
  au travail ou dans l'éducation, identification biométrique à distance en
  temps réel hors exceptions légales.
- Usages haut risque sans dossier complet : recrutement et évaluation de
  travailleurs, accès à l'éducation et notation, crédit et assurance,
  biométrie, décisions affectant l'accès à des services essentiels.
- Décisions uniquement automatisées produisant des effets juridiques ou
  significatifs sur une personne, sans supervision humaine effective.
- Entraînement de modèle sur les données d'un client, par le mainteneur ou
  par un connecteur, sans base légale et accord écrit spécifiques.
- Agents en écriture sans clé nominative, sans scope workspace, ou partagés
  entre plusieurs personnes ou systèmes.

Alcove générique n'est pas un système haut risque en soi ; c'est l'usage du
déployeur qui peut le devenir. Le client déclare ses usages au cadrage ;
tout usage nouveau touchant la liste ci-dessus suspend l'activation jusqu'à
revue écrite.

## Incident IA

Voir [INCIDENTS.md](INCIDENTS.md) : contenir (révoquer la clé, couper le
connecteur), qualifier (agent, modèle, écritures, relecture manquée),
notifier le client sans délai indu, corriger, post-mortem. Les obligations
de signalement propres à l'AI Act selon la qualification retenue sont à
intégrer après validation juridique ; ne pas les promettre avant.
