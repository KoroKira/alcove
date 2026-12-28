# Réponses sourcées Cmd+K (#467)

Dans la palette ⌘K, une question (au moins deux mots, ou terminée
par « ? ») affiche un panneau « Réponse sourcée » au-dessus des
résultats habituels.

## Contrat

- **Extractive, jamais générative** : la réponse est composée
  uniquement de passages retrouvés, affichés tels quels avec une
  citation cliquable `[n]` vers le pad source. Aucun LLM ne tourne
  côté serveur, aucune écriture n'est déclenchée par la recherche.
- **Sources lisibles seulement** : pads accessibles à l'utilisateur
  (moitié lexicale du RAG, `readable_filter`, corbeille et blocs
  synchronisés exclus) et pièces jointes PDF/DOCX de ces pads
  (#466, citation page/section, le pad parent décide des droits).
- **Refus explicite** : si aucun passage ne couvre au moins la
  moitié des termes de la question (mots interrogatifs exclus, et
  tout terme long distinctif doit figurer dans la citation), le
  panneau dit que les sources
  sont insuffisantes au lieu de deviner.
- **Borné** : 5 citations maximum, extraits ≤ 320 caractères,
  candidats bornés en amont (500 chunks / 50 pads côté lexical,
  6 termes × 8 hits côté pièces jointes), composition en
  `nlargest` borné. Bench : `scripts/benchmark/bench_sourced_answer.py`
  (50 candidats p50 ≈ 0,5 ms ; 100 000 pads synthétiques tous
  candidats p50 ≈ 8 ms, payload ≈ 2,5 Ko).

## API

`GET /api/pad/search/answer?q=…&workspace_id=…` (session requise)
renvoie `{status: "ok"|"insufficient", query, terms, citations[]}`,
chaque citation portant `n`, `kind` (`pad`/`attachment`), `pad_id`,
`pad_name`, `attachment_name`, `page`, `section`, `excerpt`,
`coverage`.

## Limites assumées

- Pas de synthèse rédigée : les passages cités sont la réponse.
  Une reformulation par le modèle local du navigateur pourra
  s'ajouter par-dessus sans changer le contrat de citations.
- Récupération lexicale : une question dont aucun terme ne figure
  dans les pads (synonymes seuls) reçoit un refus, même si le RAG
  sémantique du chat trouverait un voisin.
