"""Deterministic multi-format quiz generation (#496).

Every question is built from the caller's own content (highlight
quotes, or excerpts of a selected/tagged pad's document body) with
plain text heuristics -- no LLM, no network call. This mirrors the
repo's existing pattern for anything that must work without Ollama:
``routers/ai/generation.py::quiz_extract`` already scans pads with
pure regex server-side, while the *AI*-generated quiz
(``lib/aiPrompts.ts::quizGenerate``) runs client-side against local
Ollama. Multi-format generation needs to be testable with dummy data
and no external service, so it follows the deterministic half of
that split rather than adding a new LLM dependency.

Caps, enforced here regardless of what the caller asks for:

- ``MAX_SOURCE_ITEMS`` -- source excerpts fed into one generation call.
- ``MAX_QUESTIONS`` -- questions returned, however many sources there are.
- ``MAX_EXCERPT_CHARS`` -- characters kept per excerpt (also bounds
  every generated question/answer/option).

Every :class:`DraftQuestion` carries its source pad/highlight (or, for
``matching``, one per pair) so the caller can always show "where did
this come from" -- the issue's source-link requirement. Nothing here
touches a database or FSRS: generation only ever returns a draft list:
turning a draft into a reviewable :class:`FlashcardStore` row is the
caller's job, gated on the human validating it.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence
from uuid import UUID

FORMATS = ("open", "qcm", "cloze", "matching")

MAX_SOURCE_ITEMS = 30
MAX_QUESTIONS = 20
MAX_EXCERPT_CHARS = 280
_MIN_WORD_LEN = 5  # a cloze/QCM blank must hide a word worth recalling
_MATCHING_GROUP_SIZE = 4

_DEFAULT_LANG = "fr"
_LANGS = ("fr", "en", "es")

_OPEN_TEMPLATE: Dict[str, str] = {
    "fr": "Que retenir de ce passage : « {lead} » ?",
    "en": 'What is the key point of: "{lead}"?',
    "es": "¿Cuál es la idea clave de: «{lead}»?",
}
_MATCHING_INSTRUCTION: Dict[str, str] = {
    "fr": "Associe chaque passage à sa source :",
    "en": "Match each passage to its source:",
    "es": "Asocia cada pasaje con su fuente:",
}
_NO_TITLE: Dict[str, str] = {
    "fr": "Sans titre",
    "en": "Untitled",
    "es": "Sin título",
}
# Prefixed onto the QCM question, which otherwise reuses the cloze
# sentence verbatim: without this the two formats would produce the
# exact same question text for the same item and collide on the
# flashcard dedupe key (question + pad scope only, see
# database/models/flashcard_model.py::dedupe_key).
_QCM_PREFIX: Dict[str, str] = {
    "fr": "(QCM) ",
    "en": "(multiple choice) ",
    "es": "(opción múltiple) ",
}

_WORD_STRIP_RE = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)


def _lang(value: Optional[str]) -> str:
    return value if value in _LANGS else _DEFAULT_LANG


@dataclass(frozen=True)
class SourceItem:
    """One piece of source material: a highlight quote or a pad excerpt."""

    text: str
    pad_id: Optional[UUID] = None
    pad_title: Optional[str] = None
    highlight_id: Optional[UUID] = None


@dataclass
class DraftQuestion:
    format: str
    question: str
    answer: str
    source_excerpt: str
    pad_id: Optional[UUID] = None
    pad_title: Optional[str] = None
    highlight_id: Optional[UUID] = None
    options: Optional[List[str]] = None
    correct_index: Optional[int] = None
    pairs: Optional[List[dict]] = None

    def format_data(self) -> Optional[dict]:
        if self.format == "qcm":
            return {"options": self.options, "correct_index": self.correct_index}
        if self.format == "cloze":
            return {"blank": self.answer}
        if self.format == "matching":
            return {"pairs": self.pairs}
        return None

    def to_dict(self) -> dict:
        return {
            "format": self.format,
            "question": self.question,
            "answer": self.answer,
            "pad_id": str(self.pad_id) if self.pad_id else None,
            "pad_title": self.pad_title,
            "highlight_id": str(self.highlight_id) if self.highlight_id else None,
            "source_excerpt": self.source_excerpt,
            "format_data": self.format_data(),
        }


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _excerpt(text: str, limit: int = MAX_EXCERPT_CHARS) -> str:
    cleaned = _clean(text)
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _first_sentence(text: str) -> str:
    cleaned = _clean(text)
    match = re.search(r"^.{10,240}?[.!?](?:\s|$)", cleaned)
    return (match.group(0) if match else cleaned[:240]).strip()


def _longest_content_word(sentence: str) -> Optional[str]:
    """Longest word in the sentence, excluding the first token (too
    often a capitalized sentence-starter rather than real content)."""
    words = sentence.split(" ")
    best: Optional[str] = None
    for word in words[1:]:
        stripped = _WORD_STRIP_RE.sub("", word)
        if len(stripped) >= _MIN_WORD_LEN and (best is None or len(stripped) > len(best)):
            best = stripped
    return best


def _stable_index(key: str, modulo: int) -> int:
    """Deterministic pseudo-random index pinned by content: the same
    input always picks the same slot, so generation is reproducible
    and never defaults to "always the first option"."""
    if modulo <= 0:
        return 0
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return int(digest, 16) % modulo


def _make_open(item: SourceItem, lang: str) -> Optional[DraftQuestion]:
    excerpt = _excerpt(item.text)
    if not excerpt:
        return None
    lead = _excerpt(item.text, limit=60)
    question = _OPEN_TEMPLATE[lang].format(lead=lead)
    return DraftQuestion(
        format="open", question=question, answer=excerpt, source_excerpt=excerpt,
        pad_id=item.pad_id, pad_title=item.pad_title, highlight_id=item.highlight_id,
    )


def _make_cloze(item: SourceItem, lang: str) -> Optional[DraftQuestion]:
    sentence = _first_sentence(item.text)
    words = sentence.split(" ")
    if len(words) < 4:
        return None
    word = _longest_content_word(sentence)
    if word is None:
        return None
    idx = next((i for i, w in enumerate(words) if word in w), None)
    if idx is None:
        return None
    blanked = list(words)
    blanked[idx] = blanked[idx].replace(word, "____", 1)
    question = " ".join(blanked)
    return DraftQuestion(
        format="cloze", question=question, answer=word, source_excerpt=_excerpt(item.text),
        pad_id=item.pad_id, pad_title=item.pad_title, highlight_id=item.highlight_id,
    )


def _make_qcm(item: SourceItem, pool: Sequence[SourceItem], lang: str) -> Optional[DraftQuestion]:
    cloze = _make_cloze(item, lang)
    if cloze is None:
        return None
    seen = {cloze.answer.lower()}
    distractors: List[str] = []
    for other in pool:
        if other is item:
            continue
        word = _longest_content_word(_first_sentence(other.text))
        if word and word.lower() not in seen:
            seen.add(word.lower())
            distractors.append(word)
        if len(distractors) == 3:
            break
    if len(distractors) < 3:
        return None  # not enough distinct distractor material in this batch
    pos = _stable_index(cloze.answer, len(distractors) + 1)
    options = distractors[:pos] + [cloze.answer] + distractors[pos:]
    return DraftQuestion(
        format="qcm", question=_QCM_PREFIX[lang] + cloze.question, answer=cloze.answer,
        source_excerpt=cloze.source_excerpt, pad_id=item.pad_id, pad_title=item.pad_title,
        highlight_id=item.highlight_id, options=options, correct_index=pos,
    )


def _make_matching(group: Sequence[SourceItem], lang: str) -> Optional[DraftQuestion]:
    if len(group) < 2:
        return None
    used_terms: set[str] = set()
    pairs: List[dict] = []
    for item in group:
        excerpt = _excerpt(item.text)
        if not excerpt:
            continue
        base_term = _clean(item.pad_title or "") or _NO_TITLE[lang]
        term, suffix = base_term, 2
        while term in used_terms:
            term = f"{base_term} ({suffix})"
            suffix += 1
        used_terms.add(term)
        pairs.append({
            "term": term,
            "definition": excerpt,
            "pad_id": str(item.pad_id) if item.pad_id else None,
            "pad_title": item.pad_title,
            "highlight_id": str(item.highlight_id) if item.highlight_id else None,
            "source_excerpt": excerpt,
        })
    if len(pairs) < 2:
        return None
    question = _MATCHING_INSTRUCTION[lang] + " " + ", ".join(p["term"] for p in pairs)
    answer = " / ".join(f'{p["term"]} → {p["definition"]}' for p in pairs)
    return DraftQuestion(
        format="matching", question=question, answer=answer,
        source_excerpt=", ".join(p["term"] for p in pairs), pairs=pairs,
    )


def generate_questions(
    items: Sequence[SourceItem],
    formats: Sequence[str] = FORMATS,
    max_questions: int = MAX_QUESTIONS,
    lang: Optional[str] = None,
) -> List[DraftQuestion]:
    """Deterministically build up to ``max_questions`` drafts spanning
    the requested formats, round-robin for variety (so a capped result
    still shows more than one format when the sources allow it)."""
    capped_items = list(items)[:MAX_SOURCE_ITEMS]
    if not capped_items:
        return []
    lang = _lang(lang)
    max_questions = max(1, min(int(max_questions), MAX_QUESTIONS))
    requested = [f for f in formats if f in FORMATS] or list(FORMATS)

    by_format: Dict[str, List[DraftQuestion]] = {f: [] for f in requested}
    if "open" in requested:
        by_format["open"] = [
            q for item in capped_items if (q := _make_open(item, lang)) is not None
        ]
    if "cloze" in requested:
        by_format["cloze"] = [
            q for item in capped_items if (q := _make_cloze(item, lang)) is not None
        ]
    if "qcm" in requested:
        by_format["qcm"] = [
            q for item in capped_items if (q := _make_qcm(item, capped_items, lang)) is not None
        ]
    if "matching" in requested:
        groups = [
            capped_items[i:i + _MATCHING_GROUP_SIZE]
            for i in range(0, len(capped_items), _MATCHING_GROUP_SIZE)
        ]
        by_format["matching"] = [
            q for group in groups if (q := _make_matching(group, lang)) is not None
        ]

    ordered: List[DraftQuestion] = []
    cursors = {f: 0 for f in requested}
    progressed = True
    while len(ordered) < max_questions and progressed:
        progressed = False
        for f in requested:
            pool = by_format[f]
            i = cursors[f]
            if i < len(pool):
                ordered.append(pool[i])
                cursors[f] = i + 1
                progressed = True
                if len(ordered) >= max_questions:
                    break
    return ordered
