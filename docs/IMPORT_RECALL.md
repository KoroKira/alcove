# Importer depuis Recall

Alcove importe l'export Markdown de [Recall](https://recall.it)
(ex getrecall.ai) pour pouvoir quitter le service sans perdre sa
bibliothèque.

## Exporter depuis Recall

D'après la [documentation publique de Recall](https://docs.recall.it/getting-started/7-exporting-content) :

1. Dans l'app web Recall, ouvrir le menu principal → **Settings**.
2. Cliquer **Export** : un zip contenant toutes les cartes en Markdown
   est téléchargé. (L'export d'une seule carte passe par le menu de la
   carte → **Export to Markdown** ; le bouton n'existe pas dans l'app
   mobile.)

## Importer dans Alcove

**Ajouter → Importer depuis Recall**, puis déposer le zip (ou des
fichiers `.md` individuels). Chaque carte devient un pad document dans
le dossier `Recall` (sous-dossiers du zip préservés).

Ce qui est conservé :

- **Contenu** Markdown intégral, wikilinks normalisés comme pour
  l'import Obsidian.
- **Tags** d'origine (y compris imbriqués `ia/embeddings`), plus le
  marqueur `recall/import`.
- **Provenance** : URL source (colonne `source_url` du pad + bloc
  « Provenance Recall » en fin de contenu), date, type
  (video/podcast/pdf/article/note, déduit de l'URL si non déclaré),
  fichier d'origine, titre complet si tronqué, et toute propriété de
  frontmatter inconnue.

Fonds importé vs curé : les cartes **sans tag d'origine** reçoivent en
plus `recall/non-trié`. C'est un proxy simple — dans Recall, le tag est
le signal de curation — qui permet de filtrer le bruit d'import massif
sans le mélanger au fonds curé. Le rapport d'import compte ces cartes.

## Déduplication et rapport

Avant toute création, l'importeur écarte :

- même URL source normalisée (paramètres de tracking retirés,
  `youtu.be` ≡ `youtube.com/watch`) dans le zip ou déjà dans Alcove ;
- contenu identique dans le zip ;
- titre déjà importé depuis Recall (cartes sans URL) ;
- cartes vides (ni contenu ni source) et cartes > ~1,9 Mo (plafond
  backend de 2 Mo par pad) — signalées, jamais silencieuses.

Chaque création porte une clé d'idempotence déterministe dérivée de
l'URL (ou titre+contenu) : réimporter le même zip ne duplique rien.
Le rapport final donne créées / doublons / ignorées / erreurs / non
triées.

Échelle : jusqu'à 20 000 cartes et 512 Mo de Markdown par zip, création
en une requête par carte avec concurrence bornée (4). Une bibliothèque
de ~12 000 cartes passe donc en un seul import ; compter quelques
minutes selon le serveur.

## Limites connues

- Recall ne documente pas le schéma interne des fichiers exportés
  (frontmatter ou lignes de métadonnées). Le parseur reconnaît les
  variantes plausibles et préserve le reste dans le bloc de provenance,
  mais un premier import d'essai sur un petit export (multi-select →
  export) reste recommandé avant l'import complet.
- Les pièces jointes (PDF/images) éventuellement présentes dans le zip
  ne sont pas importées, comme pour Obsidian lot 1.
- Les quiz/flashcards et le graphe de connexions Recall ne sont pas
  dans l'export Markdown documenté : ils ne sont donc pas récupérables
  par cette voie. Le contenu, les tags et les sources, si.
- Deux cartes de même URL mais de contenu différent (résumé régénéré)
  sont considérées comme doublons : seule la première est créée, la
  seconde apparaît dans le rapport.
