"""Content concepts for the graph (#341): extraction + aggregation.

Guilhem's example (2026-12-19): tartiflette / raclette / fondue /
burger must be visibly linked by the subjects they share -- viande,
fromage, cuisine, recette -- even when no tag or title says so.
These tests pin that the words are found in the *bodies*, that no
concept is invented (every label literally occurs in its members),
that false positives are measured on a dense synthetic library
(precision reported, not cherry-picked examples), and that payload
and aggregation time stay bounded at 5,320 pads and at the 10,000
node graph cap.
"""

import random
import time

from services.content_terms import (
    CONCEPT_MEMBERS_CAP,
    MAX_CONTENT_CONCEPTS,
    MAX_TERMS_PER_PAD,
    aggregate_content_concepts,
    concept_payload_bytes,
    extract_content_terms,
)

# Titles/tags deliberately carry none of the expected concepts: only
# the bodies do.
CUISINE_PADS = {
    "tartiflette": (
        "# Tartiflette\nRecette de cuisine savoyarde. Pommes de terre, "
        "lardons, oignons, reblochon. Le fromage fond sur les pommes "
        "de terre. Viande de porc avec les lardons. Cuire au four. "
        "Servir chaud."
    ),
    "raclette": (
        "# Raclette\nRecette conviviale de cuisine. Fromage a raclette "
        "fondu, pommes de terre, charcuterie. La viande froide "
        "accompagne le fromage. Preparer les coupelles, faire fondre."
    ),
    "fondue": (
        "# Fondue\nRecette suisse de cuisine. Beaufort, comte, "
        "emmental: le fromage fond dans le vin blanc. Pain rassis en "
        "cubes. Remuer en huit, servir avec une salade. Viande sechee "
        "en accompagnement."
    ),
    "burger": (
        "# Burger maison\nRecette de cuisine rapide. Pain brioche, "
        "viande de boeuf hachee, fromage cheddar fondu, oignons, "
        "sauce. Griller la viande, assembler le burger."
    ),
    "salade": (
        "# Salade Cesar\nRecette legere de cuisine. Laitue, poulet "
        "grille, parmesan, croutons. La viande blanche et le fromage "
        "rape sur la salade."
    ),
    "code": (
        "# Refonte API\nLe serveur expose les endpoints. Tests "
        "unitaires, migration base de donnees, cache Redis. Le "
        "serveur repond en JSON."
    ),
    "code2": (
        "# Revue serveur\nVerifier les endpoints API, la base de "
        "donnees et le cache. Ajouter des tests de charge serveur."
    ),
    "code3": (
        "# Cache distribue\nLe cache Redis soulage le serveur et la "
        "base de donnees. Endpoints de purge du cache."
    ),
}


def _rows(pads):
    return [
        {"id": name, "content_terms": extract_content_terms(text)}
        for name, text in pads.items()
    ]


def test_cuisine_concepts_come_from_content_not_tags_or_titles():
    concepts = aggregate_content_concepts(_rows(CUISINE_PADS))
    by_label = {c["label"]: c for c in concepts}
    for expected in ("cuisine", "fromage", "recette", "viande"):
        assert expected in by_label, f"missing content concept {expected}"
        assert by_label[expected]["kind"] == "content"
    assert set(by_label["fromage"]["member_ids"]) >= {
        "tartiflette", "raclette", "burger",
    }
    assert by_label["cuisine"]["count"] == 5
    # Traceability: every concept label literally occurs (folded) in
    # every member pad body. Nothing is invented.
    for concept in concepts:
        for member_id in concept["member_ids"]:
            assert concept["label"] in CUISINE_PADS[member_id].lower()


def test_extraction_is_bounded_and_deterministic():
    long_text = "fromage viande recette cuisine " * 20_000  # 620k chars
    started = time.perf_counter()
    terms = extract_content_terms(long_text)
    elapsed = time.perf_counter() - started
    assert len(terms) <= MAX_TERMS_PER_PAD
    assert set(terms) == {"cuisine", "fromage", "recette", "viande"}
    # Scan is capped (MAX_SCAN_CHARS): a huge import cannot pin the
    # indexer. Generous ceiling for CI noise.
    assert elapsed < 1.0
    assert extract_content_terms(long_text) == terms
    assert extract_content_terms("") == []
    assert extract_content_terms("le la les des une") == []


def test_plural_and_accent_folding_meets_as_one_concept():
    rows = [
        {"id": "a", "content_terms": extract_content_terms(
            "Les recettes de fromages affinés, recettes familiales.")},
        {"id": "b", "content_terms": extract_content_terms(
            "Une recette simple, fromage râpé, recette du dimanche.")},
        {"id": "c", "content_terms": extract_content_terms(
            "Recettes anciennes et fromages de montagne.")},
    ]
    labels = {c["label"] for c in aggregate_content_concepts(rows)}
    assert "recette" in labels
    assert "fromage" in labels


def test_aggregation_excludes_tags_generics_and_boilerplate():
    rows = []
    for i in range(100):
        rows.append({
            "id": f"p{i}",
            "content_terms": ["newsletter", "cuisine", "fromage"]
            if i < 90 else ["cuisine", "fromage"],
        })
    concepts = aggregate_content_concepts(
        rows, exclude_labels={"cuisine"}
    )
    labels = {c["label"] for c in concepts}
    # Tag-carried label excluded, generic boilerplate excluded,
    # over-frequent term (90% of library) above the ceiling.
    assert labels == set()
    concepts = aggregate_content_concepts(rows[:40])
    labels = {c["label"] for c in concepts}
    assert "newsletter" not in labels
    assert "fromage" in labels


def test_aggregation_caps_members_and_payload():
    rows = [
        {"id": f"pad-{i:05d}-{'x' * 24}", "content_terms": ["fromage"]}
        for i in range(5_000)
    ]
    # One giant theme split across terms so several concepts form.
    for i, row in enumerate(rows):
        row["content_terms"] = [f"theme{i % 30}", "fromage"]
    concepts = aggregate_content_concepts(rows)
    assert len(concepts) <= MAX_CONTENT_CONCEPTS
    for concept in concepts:
        assert len(concept["member_ids"]) <= CONCEPT_MEMBERS_CAP
        assert concept["count"] >= len(concept["member_ids"])
    # Bounded added payload, independent of library size.
    assert concept_payload_bytes(concepts) < 64_000


THEMES = {
    "cuisine": ["fromage", "viande", "recette", "four", "sauce",
                "oignon", "cuisine"],
    "velo": ["chaine", "frein", "denivele", "ravitaillement", "cadre",
             "pneu", "montagne"],
    "code": ["serveur", "cache", "endpoint", "migration", "requete",
             "index", "donnee"],
    "jardin": ["tomate", "arrosage", "compost", "semis", "paillage",
               "recolte", "potager"],
    "photo": ["objectif", "ouverture", "capteur", "trepied", "lumiere",
              "cadrage", "portrait"],
    "musique": ["guitare", "accord", "rythme", "melodie", "partition",
                "concert", "refrain"],
}


def _dense_rows(n=5_320):
    syllables = ["ba", "cor", "del", "fa", "gor", "hel", "in", "ja",
                 "kel", "lo", "mar", "nor", "pel", "qua", "rin", "sol",
                 "tur", "val", "wen", "zor"]
    filler = [a + b + c for a in syllables for b in syllables
              for c in ("a", "e", "i", "o")][:3000]
    rng = random.Random(42)
    names = list(THEMES)
    rows = []
    for i in range(n):
        theme = names[i % len(names)]
        vocab = THEMES[theme]
        sentences = []
        for _ in range(14):
            words = [rng.choice(vocab) for _ in range(4)]
            words += [rng.choice(filler) for _ in range(6)]
            rng.shuffle(words)
            sentences.append(" ".join(words))
        text = (
            f"# Pad {theme} {i}\n" + ". ".join(sentences)
            + ". Newsletter cookies partager sommaire."
        )
        rows.append({"id": f"p{i:05d}",
                     "content_terms": extract_content_terms(text)})
    return rows


def test_dense_5320_precision_and_bounded_aggregation():
    rows = _dense_rows(5_320)
    started = time.perf_counter()
    concepts = aggregate_content_concepts(rows)
    elapsed = time.perf_counter() - started
    planted = {word for vocab in THEMES.values() for word in vocab}
    labels = [c["label"] for c in concepts]
    true_positives = [label for label in labels if label in planted]
    precision = len(true_positives) / max(1, len(labels))
    # Measured 17/18 = 0.94 locally (2026-12-20); the floor leaves
    # room for platform noise while still catching a regression
    # where boilerplate/filler concepts crowd out real subjects.
    assert precision >= 0.8, f"precision {precision:.2f}: {labels}"
    assert "fromage" in labels and "cuisine" in labels
    assert concept_payload_bytes(concepts) < 64_000
    # Aggregation is a counting pass over <= 16 terms/pad; measured
    # ~40 ms locally at 5,320. Generous CI ceiling.
    assert elapsed < 1.0

    # At the 10,000-node graph cap the same bound holds (the graph
    # endpoint never aggregates a whole 100k library).
    rows_cap = [
        {"id": f"p{i}", "content_terms": rows[i % len(rows)]["content_terms"]}
        for i in range(10_000)
    ]
    started = time.perf_counter()
    concepts_cap = aggregate_content_concepts(rows_cap)
    assert time.perf_counter() - started < 1.0
    assert len(concepts_cap) <= MAX_CONTENT_CONCEPTS
    assert concept_payload_bytes(concepts_cap) < 64_000
