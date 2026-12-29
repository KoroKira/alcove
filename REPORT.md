# #489 — Résumé cité (ingest/capture)

Sur un pad document, un bouton "Résumé cité" dans le panneau IA génère un
résumé court et un résumé détaillé où **chaque puce affiche l'extrait
exact de la source qui la prouve** ; cliquer dessus révèle ce passage
dans l'éditeur. Une puce sans extrait vérifiable n'apparaît jamais —
elle est silencieusement écartée et comptée, jamais inventée. Si rien
n'est vérifiable, aucun résumé n'est affiché, avec le message explicite
plutôt qu'un résultat vide.

## Où

- Bouton : panneau IA (icône citation, à côté de "Résumer"/"Tags") sur
  tout pad document ouvert — y compris un pad qui vient d'être capturé.
  Jamais dans le flux de capture lui-même : la capture n'est ni
  ralentie ni bloquée.
- Panneau dédié (violet mat `--ap-accent` / `#534AB7`, pleine largeur
  ≤768px) : résumé court, résumé détaillé repliable, couverture
  "`N`/`M` puces citées", historique des versions.

## Comment (architecture)

Ollama tourne **uniquement côté navigateur**, via le proxy local
existant (`/api/ai/ollama`, jamais de provider externe) — c'est déjà
l'architecture de tout le reste de l'IA depuis la Phase 3B
(`src/frontend/src/lib/aiPrompts.ts`). Le navigateur construit le
prompt, appelle `oneShotLocalOllama` (timeout, cap de contexte, erreur
explicite si Ollama est injoignable — tout ça déjà en place côté proxy)
et produit un **brouillon non fiable** : puces + extraits que le modèle
prétend avoir copiés mot pour mot.

Le serveur ne fait confiance à rien de ce brouillon. `POST
/api/ai/cited-summary/{pad_id}` relit le contenu **stocké** du pad et
revérifie chaque extrait par recherche de sous-chaîne exacte
(`services/cited_summary.py::locate_quote`). Un extrait introuvable
verbatim fait tomber sa puce (comptée dans `rejected`), jamais
l'inverse. Le résultat est stocké en historique append-only
(`pad_cited_summaries`, jamais de update/delete), séparé du contenu du
pad et scopé par les mêmes rôles que tout le reste du pad
(`require_pad_access` / `require_pad_write` → 404 inconnu/non-membre,
403 lecteur).

La citation cliquable réutilise le système d'ancres des commentaires
(`commentAnchors.ts::resolveAnchor`, #73) : même tolérance au texte qui
a bougé depuis, même statut "introuvable" explicite si le document a
changé — pas de nouveau mécanisme ad hoc.

## Fichiers

Backend :
- `services/cited_summary.py` — la seule logique qui décide : `locate_quote`,
  `build_citation`, `validate_bullets`, `compose_cited_summary`.
- `database/models/pad_cited_summary_model.py`,
  `migrations/versions/f468c0ffee024_pad_cited_summaries.py` — table
  additive, append-only, `ON DELETE CASCADE`.
- `routers/ai/cited_summary.py` — `GET /source`, `GET /{pad_id}`,
  `GET /{pad_id}/versions/{version}`, `POST /{pad_id}` ; enregistré dans
  `routers/ai/__init__.py`.
- `services/i18n.py` — 3 nouveaux messages d'erreur catalogués (fr/es).

Frontend :
- `lib/citedSummary.ts` — prompt, pré-filtre client (cosmétique ; le
  serveur est la seule autorité), appels HTTP.
- `ui/CitedSummaryPanel.tsx` + `.scss` — le panneau.
- `ui/AIPanel.tsx` — un bouton de plus (`onOpenCitedSummary`).
- `App.tsx` — état du panneau + requête de localisation de citation.
- `pad/DocumentPad.tsx` — `locateCitationRequest` : révèle la citation
  dans Monaco (effet de ~20 lignes, calqué sur celui déjà là pour les
  fils de commentaires).
- `i18n/locales/{fr,en,de,es,zh-CN}.json` — namespace `citedSummary`
  (19 clés) + `ai.citedSummary`, parité et qualité mécanique vérifiées.

## Vérifications

| Commande | Résultat |
|---|---|
| `pytest tests/test_cited_summary489.py` | 18/18 verts (verbatim accepté, inventé rejeté, puce mixte survit si ≥1 citation valide, caps, insufficient) |
| `pytest tests` (suite entière, fichiers centraux touchés) | 1384 passés, 155 skip (intégration DB, normal hors CI) |
| `vitest run src/lib/citedSummary.test.ts` | 12/12 verts (Ollama mocké déterministe, échec explicite, caps, inventé rejeté) |
| `vitest related` (App/DocumentPad/AIPanel/CitedSummaryPanel) | 223/223 verts |
| `tsc --noEmit`, `check-mobile-guardrail.mjs`, `check-i18n-quality.mjs` | OK |

## Limites assumées (documentées, pas contournées)

- **Scope** : pads `document` uniquement (markdown) — pas kanban/gantt/
  canvas. 400 explicite sinon.
- **Horodatages vidéo/podcast** : aucun traitement spécial. Un
  transcript déjà horodaté dans le contenu (`[MM:SS] ...`) garde son
  horodatage dans l'extrait cité, gratuitement, puisque la citation est
  un passage verbatim du contenu. Sans transcript horodaté, aucun
  horodatage n'est inventé.
- **Contenu non sauvegardé** : la génération lit le contenu côté
  serveur (autosave), pas les frappes en cours dans l'onglet. Une
  citation sur du texte tout juste tapé peut être rejetée — jamais
  fabriquée pour compenser.
- **Pas d'intégration test réelle (Postgres)** dans ce lot : la suite
  d'intégration owner/éditeur/lecteur/inconnu pour ce nouvel endpoint
  suit exactement le gabarit déjà couvert par `test_pad_banner.py`
  (skip sans `TEST_DATABASE_URL`) ; non écrite ici faute de DB locale
  pour la valider avant de la committer — la CI a le même gabarit pour
  les autres ressources par-pad, l'ajouter est un suivi mécanique.

Pas touché : #304, #307, offres, bannières.
