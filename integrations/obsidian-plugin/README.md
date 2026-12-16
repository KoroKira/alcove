# Alcove Sync (plugin Obsidian)

Client Obsidian de l'API de synchronisation Alcove (issue #64, lots
2-3 ; le lot 1 est l'API serveur, spécifiée dans
[`docs/OBSIDIAN_SYNC.md`](../../docs/OBSIDIAN_SYNC.md)).

Synchronise **tes pads document Markdown** d'Alcove avec un vault
Obsidian, dans les deux sens, à la demande (commandes, pas de synchro
automatique en arrière-plan dans ce lot).

## Ce que ça fait, ce que ça ne fait pas

- Pull / Push / Sync manuels, mapping `pad_id` ↔ fichier du vault
  (dossier préfixe configurable, `Alcove/` par défaut).
- Décision par `content_hash` (SHA-256 du Markdown canonique), jamais
  par date. Wikilinks et frontmatter passent tels quels.
- **Pièces jointes synchronisées** (lot 3) : côté Alcove elles vivent
  en ligne dans le Markdown (data URI base64, pas de stockage fichier
  serveur), côté vault ce sont de vrais fichiers. Le Pull les extrait
  dans le dossier de pièces jointes (réglage, `attachments/` à côté de
  chaque note par défaut, noms suffixés par le hash du contenu), le
  Push ré-intègre les fichiers référencés (`![[photo.png]]`,
  `![](attachments/photo.png)`, `[[doc.pdf]]`…). Bornes : 1,4 Mo par
  fichier, types image/PDF/audio/vidéo usuels (pas de SVG). Un fichier
  introuvable, ambigu, trop volumineux ou non pris en charge **bloque
  le push de la note** et est signalé dans le rapport, plutôt que de
  perdre les octets côté Alcove ; rien n'est jamais tronqué ni écrasé
  en silence. Les suppressions de fichiers pièces jointes ne se
  propagent pas.
- **Un conflit n'écrase jamais rien** : si le pad et le fichier ont
  tous les deux changé depuis la dernière synchro, le fichier local
  reste intact et la version Alcove arrive à côté dans
  `Nom (Alcove conflict AAAA-MM-JJ).md`. Tu fusionnes à la main dans
  le fichier local, puis tu lances la commande « Conflit résolu »
  avec ce fichier actif (confirmation demandée ; si le serveur a
  encore bougé entre-temps, le push est refusé en 409, pas écrasé).
- Un fichier local non suivi qui occupe déjà le chemin d'un pad n'est
  jamais écrasé : il est signalé dans `Alcove sync - à voir.md`.
- Suppressions et renommages ne se propagent pas (lot ultérieur) :
  ils sont signalés, rien n'est supprimé ni côté vault ni côté Alcove.
  Un Pull recrée explicitement un fichier local supprimé.
- Pas de pads canvas/kanban/gantt/latex/database, pas les pads
  partagés avec toi : uniquement tes pads document Markdown, comme
  l'API lot 1. Pas de synchro des pièces jointes de plus de 1,4 Mo
  (stockage fichier serveur à concevoir).
- Créer un pad depuis une nouvelle note du vault n'est pas branché
  dans ce lot (possible via `POST /api/v1/pads`, lot ultérieur).

## Installation manuelle (pas de store)

Ce plugin n'est **pas publié** dans le store communautaire Obsidian.
Installation à la main, depuis ce dépôt :

```bash
cd integrations/obsidian-plugin
npm ci
npm run build        # typecheck + bundle esbuild -> main.js
```

Puis copie `manifest.json`, `main.js` et `styles.css` dans
`<ton vault>/.obsidian/plugins/alcove-sync/`, redémarre Obsidian (ou
recharge les plugins), et active « Alcove Sync » dans
Réglages → Plugins communautaires.

## Configuration

1. Dans Alcove : Settings → API tokens, crée un token scopé
   **`pads:read` + `pads:write`**.
2. Dans Obsidian : Réglages → Alcove Sync, renseigne l'URL
   (par exemple `https://app-alcove.codicam.fr`), le token, et
   éventuellement le dossier préfixe.
3. « Tester la connexion », puis palette de commandes :
   « Alcove Sync : Synchroniser (pull + push) ».

⚠️ Le token est stocké dans
`.obsidian/plugins/alcove-sync/data.json`, en clair dans le vault,
comme la plupart des plugins Obsidian. Ne partage pas ce fichier
(attention aux vaults synchronisés/partagés) ; le token est scopé,
expirant et révocable côté Alcove. Il n'est jamais journalisé par le
plugin.

## Développement

```bash
npm ci
npm test             # logique pure (src/sync-core.ts) via node --test
npm run typecheck    # tsc --noEmit
npm run build        # + bundle main.js
npm run dev          # esbuild watch
```

La logique de décision (mapping, diff manifest, conflits, SHA-256,
extraction/intégration des pièces jointes) vit dans
`src/sync-core.ts`, sans import Obsidian, et est couverte
par `tests/sync-core.test.mjs`. `src/main.ts` ne fait que l'API
Obsidian, les appels HTTP (`requestUrl`) et l'exécution du plan.
La CI (job `obsidian-plugin`) lance tests, typecheck et build.
