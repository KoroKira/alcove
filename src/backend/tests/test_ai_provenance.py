"""AI answer provenance persistence (#255): conversation messages keep the
generation marking (model/provider/timestamp/id) and cited-source
references, bounded and optional so pre-provenance threads stay valid."""

import pytest
from pydantic import ValidationError

from routers.ai.chat import ConvMessage


def test_provenance_and_sources_round_trip():
    msg = ConvMessage.model_validate({
        "role": "assistant",
        "content": "Réponse [[1]]",
        "provenance": {
            "model": "llama3.2",
            "provider": "Ollama",
            "generatedAt": "2026-12-18T01:40:00.000Z",
            "generationId": "12345678-aaaa-bbbb-cccc-dddddddddddd",
        },
        "sources": [{"n": 1, "pad_id": "p1", "pad_name": "Note A", "score": 0.9}],
    })
    dumped = msg.model_dump(exclude_none=True)
    assert dumped["provenance"]["model"] == "llama3.2"
    assert dumped["provenance"]["generationId"].startswith("12345678")
    assert dumped["sources"] == [
        {"n": 1, "pad_id": "p1", "pad_name": "Note A", "score": 0.9}
    ]


def test_old_shape_messages_stay_old_shape():
    msg = ConvMessage.model_validate({"role": "user", "content": "q"})
    assert msg.model_dump(exclude_none=True) == {"role": "user", "content": "q"}


def test_provenance_fields_are_bounded():
    with pytest.raises(ValidationError):
        ConvMessage.model_validate({
            "role": "assistant",
            "content": "x",
            "provenance": {"model": "m" * 201},
        })
    with pytest.raises(ValidationError):
        ConvMessage.model_validate({
            "role": "assistant",
            "content": "x",
            "sources": [
                {"pad_id": "p", "pad_name": "n", "score": 0.5}
            ] * 101,
        })


def test_review_trace_round_trip_and_bounded():
    msg = ConvMessage.model_validate({
        "role": "assistant",
        "content": "Réponse relue",
        "provenance": {
            "model": "llama3.2",
            "generationId": "gen-1",
            "reviewedBy": "Guilhem",
            "reviewedById": "00000000-0000-0000-0000-000000000001",
            "reviewedAt": "2026-12-18T04:00:00+00:00",
        },
    })
    dumped = msg.model_dump(exclude_none=True)
    assert dumped["provenance"]["reviewedBy"] == "Guilhem"
    assert dumped["provenance"]["reviewedAt"].startswith("2026-12-18")
    with pytest.raises(ValidationError):
        ConvMessage.model_validate({
            "role": "assistant", "content": "x",
            "provenance": {"reviewedBy": "n" * 201},
        })
