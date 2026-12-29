"""Deterministic multi-format quiz generation (#496).

Pure unit tests against services/quiz_generator.py: no database, no
network, no Ollama -- exactly the "dummy data, no external service"
proof the issue asks for.
"""
from uuid import uuid4

from services.quiz_generator import (
    FORMATS,
    MAX_QUESTIONS,
    MAX_SOURCE_ITEMS,
    SourceItem,
    _make_cloze,
    _make_matching,
    _make_open,
    _make_qcm,
    generate_questions,
)

PAD_A = uuid4()
PAD_B = uuid4()
PAD_C = uuid4()


def _item(text, pad_id=None, pad_title=None, highlight_id=None):
    return SourceItem(text=text, pad_id=pad_id, pad_title=pad_title, highlight_id=highlight_id)


def test_cloze_blanks_the_longest_content_word():
    item = _item("La thermodynamique étudie les transferts d'énergie.", pad_id=PAD_A, pad_title="Cours thermo")
    draft = _make_cloze(item, "fr")
    assert draft is not None
    assert draft.format == "cloze"
    assert "____" in draft.question
    assert draft.answer not in draft.question
    assert draft.answer.lower() == "thermodynamique"
    assert draft.pad_id == PAD_A


def test_cloze_skips_too_short_sentences():
    assert _make_cloze(_item("Oui."), "fr") is None
    assert _make_cloze(_item(""), "fr") is None


def test_open_question_is_unique_per_excerpt_for_dedupe():
    # The flashcard dedupe key hashes (question, pad scope) only -- a
    # templated question text must still vary with content, or two
    # generated cards from the same pad would collide and only the
    # first would ever be saved.
    a = _make_open(_item("Premier passage distinct.", pad_id=PAD_A), "fr")
    b = _make_open(_item("Deuxième passage, totalement différent.", pad_id=PAD_A), "fr")
    assert a is not None and b is not None
    assert a.question != b.question
    assert a.pad_id == b.pad_id == PAD_A


def test_qcm_needs_three_distinct_distractors():
    target = _item("Les réseaux de neurones apprennent des représentations.", pad_id=PAD_A)
    # Only one other item in the pool: not enough distractor material.
    pool = [target, _item("Phrase courte sans mot long.")]
    assert _make_qcm(target, pool, "fr") is None

    pool = [
        target,
        _item("Les océans régulent le climat planétaire."),
        _item("Les bactéries colonisent rapidement les surfaces humides."),
        _item("Les volcans libèrent du dioxyde de carbone."),
    ]
    draft = _make_qcm(target, pool, "fr")
    assert draft is not None
    assert draft.format == "qcm"
    assert draft.options is not None and len(draft.options) == 4
    assert draft.options[draft.correct_index] == draft.answer
    assert len(set(o.lower() for o in draft.options)) == 4  # no duplicate option


def test_qcm_is_deterministic_across_calls():
    target = _item("Les réseaux de neurones apprennent des représentations.")
    pool = [
        target,
        _item("Les océans régulent le climat planétaire."),
        _item("Les bactéries colonisent rapidement les surfaces humides."),
        _item("Les volcans libèrent du dioxyde de carbone."),
    ]
    first = _make_qcm(target, pool, "fr")
    second = _make_qcm(target, pool, "fr")
    assert first is not None and second is not None
    assert first.options == second.options
    assert first.correct_index == second.correct_index


def test_matching_pairs_each_item_with_its_own_source_and_dedupes_titles():
    group = [
        _item("Premier extrait.", pad_id=PAD_A, pad_title="Cours thermo"),
        _item("Deuxième extrait.", pad_id=PAD_B, pad_title="Cours thermo"),  # same title
        _item("Troisième extrait.", pad_id=PAD_C, pad_title="Biologie"),
    ]
    draft = _make_matching(group, "fr")
    assert draft is not None
    assert draft.format == "matching"
    terms = [pair["term"] for pair in draft.pairs]
    assert len(terms) == len(set(terms))  # duplicate "Cours thermo" title disambiguated
    pad_ids = {pair["pad_id"] for pair in draft.pairs}
    assert str(PAD_A) in pad_ids and str(PAD_B) in pad_ids and str(PAD_C) in pad_ids


def test_matching_needs_at_least_two_items():
    assert _make_matching([_item("Seul extrait.")], "fr") is None
    assert _make_matching([], "fr") is None


def test_generate_questions_caps_total_questions():
    items = [_item(f"Phrase numéro {i} avec un mot suffisamment long ici.") for i in range(40)]
    drafts = generate_questions(items, formats=FORMATS, max_questions=1000)
    assert len(drafts) <= MAX_QUESTIONS


def test_generate_questions_never_reads_past_max_source_items():
    # "matching" groups sources 4 by 4: 40 untruncated sources would
    # make exactly 10 groups, but the MAX_SOURCE_ITEMS=30 cap leaves 30
    # (7 full groups + one group of 2) -- 8 drafts, not 10. max_questions
    # is set above both so it is never the binding constraint here.
    items = [_item(f"Phrase numéro {i} avec un mot suffisamment long ici.") for i in range(40)]
    drafts = generate_questions(items, formats=["matching"], max_questions=MAX_QUESTIONS)
    assert len(drafts) == 8


def test_generate_questions_round_robins_formats_when_capped():
    items = [
        _item("Les réseaux de neurones apprennent des représentations.", pad_id=PAD_A, pad_title="IA"),
        _item("Les océans régulent le climat planétaire.", pad_id=PAD_B, pad_title="Géo"),
        _item("Les bactéries colonisent rapidement les surfaces humides.", pad_id=PAD_C, pad_title="Bio"),
        _item("Les volcans libèrent du dioxyde de carbone en continu.", pad_id=PAD_A, pad_title="IA"),
    ]
    drafts = generate_questions(items, formats=FORMATS, max_questions=4)
    assert len(drafts) == 4
    assert len({d.format for d in drafts}) > 1  # more than one format represented


def test_generate_questions_empty_input():
    assert generate_questions([], formats=FORMATS, max_questions=5) == []


def test_generate_questions_defaults_unknown_lang_to_french():
    items = [_item("Un passage test avec assez de mots.", pad_id=PAD_A)]
    drafts = generate_questions(items, formats=["open"], max_questions=1, lang="de")
    assert drafts[0].question.startswith("Que retenir")


def test_draft_to_dict_shapes_match_format():
    item = _item("Les réseaux de neurones apprennent des représentations.", pad_id=PAD_A, pad_title="IA")
    cloze = _make_cloze(item, "fr")
    payload = cloze.to_dict()
    assert payload["format"] == "cloze"
    assert payload["format_data"] == {"blank": cloze.answer}
    assert payload["pad_id"] == str(PAD_A)
