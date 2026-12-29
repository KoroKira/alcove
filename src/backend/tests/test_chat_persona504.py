"""#504: persona name/id travel through conversation persistence.

Personas themselves are a client-only concept (lib/personas.ts, localStorage
— no persona CRUD endpoint, same architecture as the existing custom_prompt
and model picker, documented in routers/ai/chat.py). The only backend-visible
trace is the `personaId`/`personaName` pair on AiProvenance, stamped by the
client so a saved pad (#492) and a reloaded conversation both show which
persona produced an answer. These fields are bounded like every other
provenance field and never affect retrieval, scope or citations — those stay
entirely in services/chat_filters.py and services/sourced_answer.py, which
have no persona concept at all.
"""
import pytest
from pydantic import ValidationError

from routers.ai.chat import AiProvenance, ConvMessage


def test_provenance_accepts_and_round_trips_persona_fields():
    prov = AiProvenance(personaId="builtin-socratic", personaName="Tuteur socratique", model="llama3")
    dumped = prov.model_dump(mode="json", exclude_none=True)
    assert dumped["personaId"] == "builtin-socratic"
    assert dumped["personaName"] == "Tuteur socratique"


def test_persona_fields_bounded_like_other_provenance_fields():
    with pytest.raises(ValidationError):
        AiProvenance(personaId="x" * 101)
    with pytest.raises(ValidationError):
        AiProvenance(personaName="x" * 101)


def test_persona_fields_absent_by_default_never_invented():
    prov = AiProvenance(model="llama3")
    dumped = prov.model_dump(mode="json", exclude_none=True)
    assert "personaId" not in dumped and "personaName" not in dumped


def test_conv_message_keeps_persona_fields_through_persistence_dump():
    """The exact transform create_conversation/update_conversation apply
    before storing messages: a message's persona provenance must survive
    it, or the saved pad (#492) and a reloaded conversation would silently
    lose which persona produced the answer."""
    msg = ConvMessage(
        role="assistant", content="4213 [[1]]",
        provenance={"personaId": "builtin-socratic", "personaName": "Tuteur socratique", "model": "llama3"},
        sources=[{"n": 1, "pad_id": "p1", "pad_name": "Lab", "score": 1.0}],
    )
    dumped = msg.model_dump(mode="json", exclude_none=True)
    assert dumped["provenance"]["personaId"] == "builtin-socratic"
    assert dumped["provenance"]["personaName"] == "Tuteur socratique"
