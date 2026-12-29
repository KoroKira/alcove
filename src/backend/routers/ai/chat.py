"""Chat conversation persistence + system-prompt preamble.

Since the Ollama refactor, the browser talks to its own local Ollama instance
for the actual chat completion. This file no longer proxies /chat — it only
persists conversation threads and exposes the merged system prompt (BASE +
agent memory) that the client should prepend when calling Ollama directly."""
import json
from datetime import datetime, timezone
from uuid import UUID
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import UserSession, require_auth
from config import OLLAMA_DEFAULT_MODEL
from database.database import get_session
from database.models.conversation_model import AIConversation
from database.models.pad_model import PadStore
from services.chat_filters import ChatFilters
from sqlalchemy import select as sa_select

from ._shared import BASE_SYSTEM_PROMPT


router = APIRouter()


# ── Conversation persistence ────────────────────────────────────────────────

class AiProvenance(BaseModel):
    """Provenance of one AI-generated answer (#255), as known by the
    client that ran the generation: selected model, provider endpoint,
    completion timestamp, client-generated id. All optional — absent
    means not recorded, never backfilled server-side."""

    filters: Optional[ChatFilters] = None
    model: Optional[str] = Field(default=None, max_length=200)
    provider: Optional[str] = Field(default=None, max_length=100)
    generatedAt: Optional[str] = Field(default=None, max_length=64)
    generationId: Optional[str] = Field(default=None, max_length=100)
    # Active persona at generation time (#504): id for programmatic
    # checks, name for display in the conversation and in a saved pad
    # (#492). Absent means the Default persona (no system-prompt
    # addendum) — true for every answer generated before #504 too.
    personaId: Optional[str] = Field(default=None, max_length=100)
    personaName: Optional[str] = Field(default=None, max_length=100)
    # Traceable human review (#255), server-stamped by the review-mark
    # endpoint; carried through persistence so a PUT round-trip of the
    # conversation never strips the trace.
    reviewedBy: Optional[str] = Field(default=None, max_length=200)
    reviewedById: Optional[str] = Field(default=None, max_length=100)
    reviewedAt: Optional[str] = Field(default=None, max_length=64)
    # Answer scope (#508): which periphery actually produced this
    # answer — the library (filters above), explicit web sources
    # (webSources below), or both, never blended silently. Absent
    # means "library" (every answer generated before #508), same
    # convention as the persona/filters fields above.
    answerScope: Optional[str] = Field(default=None, max_length=10)
    webSources: Optional[List["WebSourceRef"]] = Field(default=None, max_length=5)


class WebSourceRef(BaseModel):
    """One explicit web source cited in a #508 web-scoped answer, kept
    with the conversation so a reload (and a saved pad, #492) carries
    full provenance: which URL, fetched when."""

    url: str = Field(max_length=2000)
    title: Optional[str] = Field(default=None, max_length=300)
    accessedAt: Optional[str] = Field(default=None, max_length=64)


AiProvenance.model_rebuild()


class ConvSourceRef(BaseModel):
    """Cited-source reference persisted with an answer (no excerpt: the
    pad itself stays the source of truth)."""

    n: Optional[int] = None
    pad_id: str = Field(max_length=100)
    pad_name: str = Field(max_length=500)
    score: float = 0.0
    timestamp_seconds: Optional[float] = None
    timestamp_label: Optional[str] = Field(default=None, max_length=100)


class ConvMessage(BaseModel):
    # Bounded like every other persisted payload: the global 4 MiB
    # body cap bounds the request, these bound what one conversation
    # row can grow to across PUTs (1000 messages x 200k chars is far
    # past any real thread; sources were already capped).
    role: str = Field(max_length=32)
    content: str = Field(max_length=200_000)
    provenance: Optional[AiProvenance] = None
    sources: Optional[List[ConvSourceRef]] = Field(default=None, max_length=100)


class ConvCreate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=500)
    pad_id: Optional[str] = Field(default=None, max_length=100)
    messages: List[ConvMessage] = Field(default=[], max_length=1000)


class ConvUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=500)
    messages: Optional[List[ConvMessage]] = Field(default=None, max_length=1000)


def _derive_title(messages: List[ConvMessage]) -> str:
    """Use the first user message as the conversation title."""
    for m in messages:
        if m.role == "user" and m.content.strip():
            t = m.content.strip().replace("\n", " ")
            return (t[:60] + "…") if len(t) > 60 else t
    return "Nouvelle conversation"


@router.get("/conversations")
async def list_conversations(
    pad_id: Optional[str] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    pad_uuid = UUID(pad_id) if pad_id else None
    convs = await AIConversation.list_for_owner(session, user.id, pad_uuid)
    return {"conversations": [c.to_summary() for c in convs]}


@router.get("/conversations/{conv_id}")
async def get_conversation(
    conv_id: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    conv = await AIConversation.get_owned(session, UUID(conv_id), user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return conv.to_dict()


@router.post("/conversations")
async def create_conversation(
    body: ConvCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    title = body.title or _derive_title(body.messages)
    pad_uuid = UUID(body.pad_id) if body.pad_id else None
    if pad_uuid is not None:
        owned = (await session.execute(
            sa_select(PadStore.id).where(
                PadStore.id == pad_uuid,
                PadStore.owner_id == user.id,
                PadStore.deleted_at.is_(None),
            )
        )).scalar_one_or_none()
        if owned is None:
            raise HTTPException(status_code=404, detail="Pad introuvable")
    conv = await AIConversation.create(
        session,
        owner_id=user.id,
        title=title,
        messages=[m.model_dump(mode="json", exclude_none=True) for m in body.messages],
        pad_id=pad_uuid,
    )
    return conv.to_dict()


@router.put("/conversations/{conv_id}")
async def update_conversation(
    conv_id: str,
    body: ConvUpdate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    messages = [m.model_dump(mode="json", exclude_none=True) for m in body.messages] if body.messages is not None else None
    conv = await AIConversation.update_owned(
        session, UUID(conv_id), user.id,
        title=body.title, messages=messages,
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return conv.to_dict()


class ReviewMarkIn(BaseModel):
    """Mark one assistant answer as human-reviewed (#255).

    Identified by generation id when known, else by message index
    (answers persisted before provenance existed have no id). The
    server stamps who/when from the session; unmarking clears it.
    """

    generation_id: Optional[str] = Field(default=None, max_length=100)
    message_index: Optional[int] = Field(default=None, ge=0)
    reviewed: bool = True


@router.post("/conversations/{conv_id}/messages/review-mark")
async def mark_message_reviewed(
    conv_id: str,
    body: ReviewMarkIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    conv = await AIConversation.get_owned(session, UUID(conv_id), user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    messages = [dict(m) for m in (conv.messages or [])]
    target = None
    if body.generation_id:
        for i, m in enumerate(messages):
            prov = m.get("provenance") or {}
            if m.get("role") == "assistant" and prov.get("generationId") == body.generation_id:
                target = i
                break
    elif body.message_index is not None and body.message_index < len(messages):
        if messages[body.message_index].get("role") == "assistant":
            target = body.message_index
    if target is None:
        raise HTTPException(status_code=404, detail="Réponse introuvable")
    msg = messages[target]
    prov = dict(msg.get("provenance") or {})
    if body.reviewed:
        prov["reviewedBy"] = (getattr(user, "name", "") or getattr(user, "username", "") or getattr(user, "email", "") or "")[:200]
        prov["reviewedById"] = str(user.id)
        prov["reviewedAt"] = datetime.now(timezone.utc).isoformat()
    else:
        for key in ("reviewedBy", "reviewedById", "reviewedAt"):
            prov.pop(key, None)
    if prov:
        msg["provenance"] = prov
    else:
        msg.pop("provenance", None)
    messages[target] = msg
    updated = await AIConversation.update_owned(
        session, UUID(conv_id), user.id, messages=messages,
    )
    return {"message_index": target, "provenance": prov or None,
            "conversation": updated.to_dict() if updated else None}

@router.delete("/conversations/{conv_id}")
async def delete_conversation(
    conv_id: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    ok = await AIConversation.delete_owned(session, UUID(conv_id), user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return {"deleted": True}


# ── System-prompt preamble (for browser-side chat) ──────────────────────────
#
# The browser fetches this before each chat send, prepends it as a system
# message, then streams from its own local Ollama. The response is cheap and
# small — cache-busting each send keeps memory pad edits reflected immediately
# without having to invalidate any client-side cache.

@router.get("/chat/preamble")
async def chat_preamble(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Return the merged system prompt (BASE + agent-memory pads) the client
    should prepend to its Ollama /api/chat call.

    NOT included: the user's `custom_prompt` (lives in localStorage on the
    client — the client concatenates it) and any per-request system context
    (the client injects the open document itself)."""
    from .memory import load_memory_prompt_block
    system = BASE_SYSTEM_PROMPT
    memory_block = await load_memory_prompt_block(session, user.id)
    if memory_block:
        system += f"\n\n{memory_block}"
    return {"system": system, "default_model": OLLAMA_DEFAULT_MODEL}
