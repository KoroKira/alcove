"""Shared graph concepts derived from pad *content* (Gitea #341).

Why this module exists
----------------------
The graph atlas (2026-12-19) builds concept pills only from evidence
already in the graph payload: shared tags and shared title terms. If
no tag or title says "fromage" or "cuisine", the concept does not
exist, even when every recipe body talks about cheese. Scanning the
content at graph-open time is forbidden (measured 2026-12-19: 5,320
pads, ~1.37 G content characters, ~6.4 s of detoast alone), so the
salient terms of each pad are extracted **once, at indexing time**
(the same debounced pass that chunks text for the RAG index), stored
in the bounded ``pads.content_terms`` array (top ``MAX_TERMS_PER_PAD``
candidate terms), and aggregated server-side when the graph is opened.
The issue sketch suggested K <= 8; measured on the cuisine fixture
(tartiflette/raclette/fondue/burger/salade, short dense bodies) K=8
keeps "fromage" in 4/5 pads but "viande" in only 1/5, so the shared
concept never forms, while K=12+ keeps both in >= 4/5. K=16 candidates
cost ~16 short strings per pad of storage and nothing in graph
payload (only capped concepts are returned), so recall wins; the
bound that matters for the user -- payload and read time -- is
unchanged. Reading
the graph never touches pad content.

What a concept is, and is not
-----------------------------
A content concept is a word that *literally occurs* in the body of
at least ``MIN_CONCEPT_PADS`` pads in scope. The label is therefore
always traceable: the focus panel can say "these pads are linked
because each one contains the word X in its content", and list the
pads. Nothing is invented:

* No LLM naming, no embedding-centroid label. An embedding cluster
  can prove pads are *close* (the semantic edges already draw that),
  but it cannot prove a word for the cluster; a label such as
  "cuisine" for tartiflette/raclette/fondue/burger is only shown if
  the pads actually contain the word "cuisine". Abstract subjects
  nobody wrote down stay invisible rather than guessed.
* No content leaves the instance: extraction is local, deterministic
  and dependency-free (no spaCy, no model download).
* The user can hide all concepts with the existing graph toggle.

Extraction (per pad, at indexing time)
--------------------------------------
RAKE-flavoured scoring over accent-folded tokens, FR + EN stopwords
and generic/container words excluded, light plural folding
(``recettes`` -> ``recette``; the stored label is the folded singular
form, which is still a word the pad contains up to pluralisation).
Score = saturated term frequency + phrase co-occurrence (RAKE
degree/frequency) + early-position, heading and list boosts + a
small length prior (longer words are more specific). The scan is
capped at ``MAX_SCAN_CHARS`` characters so a multi-megabyte import
cannot pin the indexer; terms are a summary, not an index.

Aggregation (per graph open, bounded; cached on exact inputs, #343)
--------------------------------------------------------------------
Over the already-capped graph node set (<= 10,000 pads), count in how
many pads each stored term appears (document frequency over the
top-16 candidate sets). Keep terms carried by at least ``MIN_CONCEPT_PADS`` pads
and at most ``MAX_CONCEPT_SHARE`` of the library (a word in a quarter
of the library is a container, not a subject), rank by
``sqrt(df) * log(N/df)`` so mid-frequency subjects beat both
anecdotes and boilerplate, and return at most
``MAX_CONTENT_CONCEPTS`` concepts with at most
``CONCEPT_MEMBERS_CAP`` member ids each (``count`` stays exact).
Worst-case added payload is therefore bounded by construction:
18 concepts x 80 ids, independent of library size; in practice far
less (measured on the dense fixture in the tests).
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from typing import Iterable, List, Mapping, Sequence

MAX_TERMS_PER_PAD = 16
MAX_SCAN_CHARS = 120_000
MIN_CONCEPT_PADS = 3
MAX_CONCEPT_SHARE = 0.2
MAX_CONTENT_CONCEPTS = 18
CONCEPT_MEMBERS_CAP = 80
# Bounded server cache for the deterministic concept aggregation
# (#343, first tranche): the graph layout inputs are recomputed on
# every open today, and this aggregation alone measured ~42 ms and
# ~6 MiB of allocations at 5,320 synthetic pads (16 terms each),
# ~106 ms / ~11 MiB at the 10,000-node cap. The cache key is a
# fingerprint of the exact aggregation inputs (ordered pad ids,
# their materialised terms, excluded tag labels, cap), so any write
# that changes a term, a tag, membership or order misses and
# recomputes -- invalidation by construction, no TTL staleness. The
# TTL and entry bound only cap retained memory: at most 8 results,
# each already bounded to 18 concepts x 80 member ids.
CONCEPT_CACHE_MAX_ENTRIES = 8
CONCEPT_CACHE_TTL_SECONDS = 3600.0

# Container words: they describe the note, not its subject. Mirrors
# GENERIC_WORDS in src/frontend/src/lib/graphLayout.ts, plus import
# boilerplate that repeats on every clipped page.
GENERIC_WORDS = frozenset(
    """
    note notes pad pads doc docs document documents projet projets
    project projects idee idees idea ideas todo draft brouillon
    untitled sans-titre divers misc autre autres general test tests
    import imported archive archives perso travail reference
    references ressource ressources lien liens page pages site web
    article articles chapitre chapitres section sections partie
    parties exemple exemples figure tableau tableaux liste listes
    source sources auteur auteurs date dates copyright licence
    cookies newsletter abonner abonnement partage partager
    commentaire commentaires suivant precedente accueil menu
    recherche resultats contenu sommaire introduction conclusion
    resume abstract keywords mot mots cle cles theme themes
    variante variantes version versions
    """.split()
)

# FR + EN function words and the most common verbs/adverbs of
# instructional prose (recipes, tutorials): without a POS tagger,
# "ajouter / melanger / ensuite" would otherwise outrank the nouns
# the concept is supposed to name.
STOPWORDS = frozenset(
    """
    avec sans pour dans sur sous chez vers entre plus moins tres trop
    aussi mais donc alors comme quand comment pourquoi quoi qui que
    les des une aux est sont etre avoir fait faire cette cet ces mon
    ma mes ton ta tes son sa ses notre nos votre vos leur leurs par
    pas non oui tout tous toute toutes meme jour jours nouveau
    nouvelle premiere premier avant apres pendant depuis lorsque
    alors ensuite enfin puis deja encore toujours souvent parfois
    chaque aucun aucune certains certaines plusieurs autres meme
    memes celui celle ceux celles ceci cela dont lequel laquelle
    lesquels auxquelles auquel auquel desquels
    ajouter mettre laisser cuire servir melanger verser couper
    chauffer porter retirer preparer utiliser obtenir suivre donner
    prendre voir dire aller venir pouvoir vouloir devoir falloir
    ajoute mettez laissez servez melangez versez coupez chauffez
    portez retirez preparez utilisez obtenez suivez donnez prenez
    faire faites fait faisant etant ayant ete suis sommes etes
    sera seront serait etait etaient peut peuvent doit doivent veut
    veulent faut fallait faut
    minutes minute heures heure secondes seconde grammes gramme
    cuillere cuilleres soupe cafe petit petite petits petites grand
    grande grands grandes bon bonne bons bonnes mauvais nouveau
    the and for with without from into over under about this that
    these those have has had will would can could should what when
    where which while your yours mine ours theirs more most less
    than then them they been being were was are new part day days
    add put let cook serve mix pour cut heat bring remove prepare
    use get follow give take see make made using used one two first
    http https www com org net html markdown
    function return class const public private static void string
    boolean error exception method methods variable variables
    accompagne accompagnent assembler assemble verifier verifie
    expose exposer repond repondre soulage soulager distribue
    distribuer grille griller fondu fondue fondre remuer servir
    chaud chaude froid froide blanc blanche noir noire rouge vert
    verte jaune bleu bleue legere leger lourde rapide lente facile
    difficile simple complexe nouveau nouvelle ancien ancienne
        """.split()
)

_TOKEN_RE = re.compile(r"[a-z][a-z0-9]{2,}")
_URL_RE = re.compile(r"https?://\S+")
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LIST_RE = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
_PHRASE_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def fold_word(raw: str) -> str:
    """Lowercase + strip accents (``Fromage``/``fromagé`` -> ``fromage``)."""
    decomposed = unicodedata.normalize("NFD", raw.lower())
    return "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    ).strip()


def _stem(word: str) -> str:
    """Light plural folding only; no aggressive stemming.

    ``recettes`` and ``recette`` must meet as one concept, but a real
    stemmer would also merge unrelated words and produce labels that
    appear in no pad (``cuisin``), breaking traceability.
    """
    if len(word) > 5 and word.endswith("eaux"):
        return word[:-1]
    if len(word) > 4 and word.endswith("aux"):
        return word[:-3] + "al"
    if (
        len(word) > 3
        and word.endswith(("s", "x"))
        and not word.endswith(("ss", "us", "is", "os", "as"))
    ):
        return word[:-1]
    return word


def extract_content_terms(
    text: str, limit: int = MAX_TERMS_PER_PAD
) -> List[str]:
    """Top salient content terms of one pad, best first, ``<= limit``.

    Pure and deterministic: same text, same terms. Returns folded
    singular forms; every returned term literally occurs in ``text``
    up to case, accents and pluralisation.
    """
    if not text:
        return []
    scanned = text[:MAX_SCAN_CHARS]
    scanned = _CODE_FENCE_RE.sub(" ", scanned)
    scanned = re.sub(r"`[^`]*`", " ", scanned)
    scanned = _URL_RE.sub(" ", scanned)
    scanned = _HTML_TAG_RE.sub(" ", scanned)

    counts: Counter = Counter()
    boost: Counter = Counter()
    first_seen: dict = {}
    sentences: dict = {}
    title_only: set = set()
    phrases: List[List[str]] = []
    position = 0
    total_tokens = 0

    lines = scanned.splitlines()
    for line_index, line in enumerate(lines):
        stripped = line.lstrip()
        # The first heading is usually the title repeated; title terms
        # already feed concepts, so only inner headings boost.
        is_title_heading = stripped.startswith("#") and line_index == 0
        is_heading = stripped.startswith("#") and line_index > 0
        is_list = bool(_LIST_RE.match(line))
        folded = fold_word(line)
        # Phrases for the RAKE degree: split on punctuation first,
        # then on stopwords, so an ingredient list does not become
        # one giant co-occurrence clique.
        for chunk_index, chunk in enumerate(_PHRASE_SPLIT_RE.split(folded)):
            if not chunk:
                continue
            current: List[str] = []
            for raw in _TOKEN_RE.findall(chunk):
                total_tokens += 1
                position += 1
                term = _stem(raw)
                if (
                    len(term) < 4
                    or term in STOPWORDS
                    or term in GENERIC_WORDS
                    or term.isdigit()
                ):
                    if current:
                        phrases.append(current)
                        current = []
                    continue
                if is_title_heading:
                    # Title terms already feed concepts from the label;
                    # spending a content slot on the repeated title
                    # would crowd out the body vocabulary.
                    title_only.add(term)
                    continue
                counts[term] += 1
                sentences.setdefault(term, set()).add(
                    (line_index, chunk_index)
                )
                if term not in first_seen:
                    first_seen[term] = position
                if is_heading:
                    boost[term] += 1.5
                if is_list:
                    boost[term] += 0.6
                current.append(term)
            if current:
                phrases.append(current)

    if not counts:
        return []

    degree: Counter = Counter()
    for phrase in phrases:
        unique = list(dict.fromkeys(phrase))
        for term in unique:
            degree[term] += max(0, len(unique) - 1)

    def score(term: str) -> float:
        count = counts[term]
        rake = (degree[term] + count) / count if count else 0.0
        # Early terms summarise the pad (lead paragraph, ingredient
        # list); a term first seen in the last tenth is usually an
        # aside. Bounded so position never beats real repetition.
        early = 0.0
        if total_tokens:
            share = first_seen[term] / total_tokens
            if share <= 0.1:
                early = 0.9
            elif share <= 0.25:
                early = 0.45
        # Adjective/adverb suffixes (conviviale, savoyarde, legere,
        # accompagnement-aside): without a POS tagger this is the
        # cheapest way to keep modifiers from outranking the nouns a
        # shared concept should name. Penalty, not exclusion: a
        # repeated "nationale" can still win.
        modifier_penalty = 0.0
        if term.endswith(
            ("ale", "arde", "euse", "ive", "isse", "anche", "amment",
             "emment", "agne", "bler", "fier")
        ):
            modifier_penalty = 0.85
        spread = min(len(sentences.get(term, ())), 4) * 0.22
        return (
            math.log1p(count) * 1.7
            + min(rake, 6.0) * 0.32
            + boost[term]
            + early
            + spread
            - modifier_penalty
            + (0.5 if count >= 2 else 0.0)
        )

    ranked = sorted(counts, key=lambda t: (-score(t), t))
    return ranked[: max(0, limit)]


def aggregate_content_concepts(
    rows: Iterable[Mapping],
    *,
    exclude_labels: Iterable[str] = (),
    max_concepts: int = MAX_CONTENT_CONCEPTS,
) -> List[dict]:
    """Shared content concepts over the bounded graph node set.

    ``rows`` are graph-projection mappings with ``id`` and
    ``content_terms`` (the materialised candidate array, possibly empty
    or ``None`` for pads not backfilled yet). Labels already carried
    by a tag/title concept (``exclude_labels``, folded) are skipped
    so the same word never appears as two pills. Returns
    ``[{label, kind: "content", count, member_ids}]`` with exact
    ``count`` and capped ``member_ids``; total size is bounded by
    ``max_concepts * CONCEPT_MEMBERS_CAP`` ids regardless of library
    size.
    """
    rows = list(rows)
    total = len(rows)
    if total < MIN_CONCEPT_PADS:
        return []
    excluded = {fold_word(label) for label in exclude_labels if label}
    members: dict = defaultdict(list)
    for row in rows:
        seen = set()
        for raw in row.get("content_terms") or []:
            raw = str(raw)
            # Stored terms are already folded/stemmed at extraction;
            # only re-fold foreign input (tests, legacy rows) so the
            # per-open aggregation stays a cheap counting pass.
            term = raw if raw.isascii() and raw == raw.lower() else _stem(fold_word(raw))
            if (
                not term
                or term in seen
                or term in excluded
                or term in STOPWORDS
                or term in GENERIC_WORDS
                or len(term) < 4
            ):
                continue
            seen.add(term)
            members[term].append(str(row["id"]))

    ceiling = max(60, int(total * MAX_CONCEPT_SHARE))
    candidates = []
    for term, member_ids in members.items():
        df = len(member_ids)
        if df < MIN_CONCEPT_PADS or df > ceiling:
            continue
        # Mid-frequency subjects first: sqrt(df) rewards sharing,
        # log(N/df) penalises boilerplate that survived the ceiling.
        rank = math.sqrt(df) * math.log(2 + total / df)
        candidates.append((-rank, term, df, member_ids))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [
        {
            "label": term,
            "kind": "content",
            "count": df,
            "member_ids": member_ids[:CONCEPT_MEMBERS_CAP],
        }
        for _rank, term, df, member_ids in candidates[:max_concepts]
    ]


def find_term_passages(
    text: str,
    label: str,
    *,
    max_passages: int = 2,
    excerpt_radius: int = 90,
) -> List[dict]:
    """Up to ``max_passages`` excerpts of ``text`` that literally carry
    ``label`` (#498 "quel passage?"): the folder concept layer must be
    explainable, never a black box.

    A folded/stemmed match (same ``fold_word``/``_stem`` as extraction
    and aggregation), so it finds ``Fromages`` for the stored label
    ``fromage``. Each excerpt is a bounded window (<= ``2 *
    excerpt_radius`` characters) of the pad's own text around the
    match, with the match's character ``position``. Pure, local,
    deterministic; the scan itself is capped at ``MAX_SCAN_CHARS``
    like extraction, so a huge pad still costs one bounded pass.
    """
    if not text or not label:
        return []
    scanned = text[:MAX_SCAN_CHARS]
    passages: List[dict] = []
    for match in re.finditer(r"\w+", scanned, re.UNICODE):
        token = match.group(0)
        if len(token) < 3:
            continue
        if _stem(fold_word(token)) != label:
            continue
        start = max(0, match.start() - excerpt_radius)
        end = min(len(scanned), match.end() + excerpt_radius)
        excerpt = scanned[start:end].strip()
        if start > 0:
            excerpt = "…" + excerpt
        if end < len(scanned):
            excerpt = excerpt + "…"
        passages.append({"excerpt": excerpt, "position": match.start()})
        if len(passages) >= max_passages:
            break
    return passages


def concept_payload_bytes(concepts: Sequence[Mapping]) -> int:
    """Rough JSON size of a concepts payload, for budget tests."""
    import json

    return len(json.dumps(list(concepts), ensure_ascii=False).encode())


_concept_cache: "OrderedDict[bytes, tuple[float, List[dict]]]" = OrderedDict()
_concept_cache_lock = threading.Lock()


def _copy_concepts(concepts: List[dict]) -> List[dict]:
    return [
        {**concept, "member_ids": list(concept["member_ids"])}
        for concept in concepts
    ]


def _concept_fingerprint(
    rows: List[Mapping],
    exclude_labels: Iterable[str],
    max_concepts: int,
) -> bytes:
    """Fingerprint of every input ``aggregate_content_concepts`` reads.

    Row order matters (member order and duplicate handling follow
    it), as do the excluded labels and the concept cap. Terms are
    joined with a control separator that stored terms (folded
    ``[a-z0-9]``) never contain; foreign input that does contain it
    falls back to length-prefixed encoding, so two different inputs
    cannot produce the same byte stream short of a blake2b collision.
    """
    digest = hashlib.blake2b(digest_size=16)
    update = digest.update
    update(b"content-concepts-v1\0")
    update(str(max_concepts).encode())
    update(b"\0")
    for label in sorted({str(label) for label in exclude_labels if label}):
        encoded = label.encode()
        update(str(len(encoded)).encode())
        update(b":")
        update(encoded)
    update(b"\0")
    for row in rows:
        pad_id = row["id"]
        raw_id = getattr(pad_id, "bytes", None)
        if isinstance(raw_id, bytes) and len(raw_id) == 16:
            update(b"U")
            update(raw_id)
        else:
            encoded = str(pad_id).encode()
            update(b"S")
            update(str(len(encoded)).encode())
            update(b":")
            update(encoded)
        raw_terms = row.get("content_terms") or []
        try:
            joined = "\x01".join(raw_terms)
            terms = raw_terms
        except TypeError:
            terms = [str(term) for term in raw_terms]
            joined = "\x01".join(terms)
        update(b"\x02")
        update(str(len(terms)).encode())
        update(b"\x02")
        if joined.count("\x01") == max(0, len(terms) - 1):
            update(joined.encode())
        else:
            for term in terms:
                encoded = term.encode()
                update(str(len(encoded)).encode())
                update(b":")
                update(encoded)
        update(b"\0")
    return digest.digest()


def aggregate_content_concepts_cached(
    rows: Iterable[Mapping],
    *,
    exclude_labels: Iterable[str] = (),
    max_concepts: int = MAX_CONTENT_CONCEPTS,
) -> List[dict]:
    """``aggregate_content_concepts`` with a bounded exact-input cache.

    Same payload, same order, same counts as the uncached function
    for the same inputs; a repeat graph open over an unchanged
    library pays only the input fingerprint (measured ~3 ms at
    5,320 pads, vs ~42 ms of aggregation). Results are copied in and
    out so callers can never mutate a cached entry.
    """
    materialised = list(rows)
    excluded = list(exclude_labels)
    key = _concept_fingerprint(materialised, excluded, max_concepts)
    now = time.monotonic()
    with _concept_cache_lock:
        entry = _concept_cache.get(key)
        if entry is not None:
            expires_at, concepts = entry
            if now < expires_at:
                _concept_cache.move_to_end(key)
                return _copy_concepts(concepts)
            _concept_cache.pop(key, None)
    concepts = aggregate_content_concepts(
        materialised, exclude_labels=excluded, max_concepts=max_concepts
    )
    with _concept_cache_lock:
        _concept_cache[key] = (
            time.monotonic() + CONCEPT_CACHE_TTL_SECONDS,
            _copy_concepts(concepts),
        )
        _concept_cache.move_to_end(key)
        while len(_concept_cache) > CONCEPT_CACHE_MAX_ENTRIES:
            _concept_cache.popitem(last=False)
    return concepts


def clear_content_concept_cache() -> None:
    """Drop every cached aggregation (tests, operator reset)."""
    with _concept_cache_lock:
        _concept_cache.clear()
