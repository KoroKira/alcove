# RAG ranking evaluation

Hybrid search (lexical + pgvector semantic) had no quality measure.
This harness ranks a small synthetic corpus with the exact production
ranking code (`src/backend/services/hybrid_search.py`, the same
`score_lexical` / `score_semantic` / `fuse` path MCP `search_pads`
uses) and reports **recall@5** and **MRR** for lexical-only,
semantic-only and hybrid modes, so fusion weights and embedding choices
can be tuned with evidence instead of vibes. Issue #56.

## Run it

From `src/backend` (only dependency beyond the standard library is
numpy, already a backend requirement):

```bash
python -m rag_eval                    # deterministic, no services (CI mode)
python -m rag_eval --json /tmp/out.json   # + per-query detail
python -m rag_eval --check-baseline   # fail if hybrid dropped >0.02 vs baseline
python -m rag_eval --write-baseline   # regenerate the committed baseline
```

With a local Ollama serving the production embedding model, the same
fixture measures the real semantic signal:

```bash
python -m rag_eval --embedder ollama --model nomic-embed-text
# OLLAMA_URL / EMBEDDING_MODEL env vars are honoured
```

CI runs the default mode as the advisory `rag-eval` job
(`continue-on-error`): the numbers are reported on every PR, never
blocking a merge. The harness itself (metrics, fixture validation,
runner, baseline guard) is covered by blocking unit tests in
`src/backend/tests/test_rag_eval.py`.

## Fixture

`src/backend/eval_data/rag_eval_fixture.json` — 47 invented pads
(short titled notes, tags, folders, plus four long generic
"field manual" bulk-import documents that must not drown the user's
own notes) and 50 labelled queries in seven categories:
`exact-title`, `keyword`, `paraphrase`, `accentless`, `tag`,
`bulk-trap`, `broad`. Each query lists every pad that counts as
relevant. **No production or personal data** — the corpus is
synthetic on purpose, so it can live in the repo and run in CI.

To extend it: add pads/queries to the JSON (keep ids unique, list
*all* pads a human would accept for a query, prefer queries that
discriminate between modes), bump `version`, rerun, and commit the
regenerated baseline in the same PR so the change in numbers is
reviewable.

## Baseline (hashing embedder, 2026-12-15)

Committed in `src/backend/eval_data/rag_eval_baseline.json`:

| mode     | recall@5 | MRR   |
|----------|----------|-------|
| lexical  | 0.920    | 0.910 |
| semantic | 0.717    | 0.651 |
| hybrid   | 0.913    | 0.910 |

Per category, lexical and hybrid are perfect on exact-title, keyword,
accentless, tag and bulk-trap queries; all the misses are
`paraphrase` (recall@5 0.67), where four queries share no vocabulary
with their pad at all (e.g. *"copie de secours de la base de
données"* → *Sauvegarde PostgreSQL*). Those are exactly the queries
the semantic half exists for — and exactly what the hashing proxy
cannot judge (below).

## Fusion weight

Lexical-weight sweep (hybrid, hashing embedder):

| w_lex | recall@5 | MRR   |
|-------|----------|-------|
| 0.0   | 0.717    | 0.651 |
| 0.2   | 0.733    | 0.722 |
| 0.4   | 0.883    | 0.823 |
| 0.5   | 0.913    | 0.920 |
| 0.6   | 0.913    | 0.910 |  ← production
| 0.7   | 0.913    | 0.910 |
| 0.8   | 0.913    | 0.910 |
| 1.0   | 0.920    | 0.910 |

The production weight (lexical 0.6 / semantic 0.4) sits in the middle
of a flat plateau (0.5–0.8 identical recall), which is the robust
place to be: exact words in a title/tag decide, semantics break ties
and rescue paraphrases. Pure lexical (1.0) scores marginally higher
*on this proxy* only because the proxy's semantic signal is weak;
with a real embedding model the paraphrase category is where hybrid
must win, so the weight should be re-swept with `--embedder ollama`
before any change. Weights below 0.4 clearly degrade ranking (bulk
documents start winning on vague similarity — the failure hybrid
search was built to fix).

## Limits — read before quoting the numbers

- **The default embedder is a proxy.** `HashingEmbedder` is a
  deterministic bag-of-words + character n-gram hasher so CI needs no
  model service. It rewards shared vocabulary/morphology, not
  synonymy; its semantic-only numbers are a floor, not an estimate of
  production (nomic-embed-text) quality. Use `--embedder ollama` for
  decisions about embeddings or fusion.
- **Cosine scales differ.** The production semantic floor (0.3) was
  tuned for nomic cosines; hashing cosines live on another scale, so
  the CLI defaults the floor to 0.0 in hashing mode
  (`--semantic-floor` overrides). Ollama mode uses the production
  floor unchanged.
- **Synthetic, small, mostly single-label.** 50 queries over 47 pads
  catch regressions and gross ranking pathologies; they do not
  estimate quality on a real workspace (thousands of pads, bulk
  imports, multilingual notes). Treat deltas < ~0.02 as noise.
- **Chunking is fixture-defined.** Production chunks come from the
  browser indexer; here chunks are hand-written per pad. Title/tags
  are not embedded, matching production.

## Next step: read-only production-shaped eval

Seed a dev/test instance with an anonymised or synthetic workspace at
realistic scale (or export titles/tags/chunk texts from a backup into
a fixture file kept *outside* the repo), embed with the production
model, and run the same harness against it. Never commit production
content to the fixture, and never run the eval against the production
database directly — the harness is deliberately file-based so it
cannot touch prod data.
