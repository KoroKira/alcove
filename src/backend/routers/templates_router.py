"""Starter-pad template gallery API (issue #57).

- ``GET  /api/templates?locale=fr``        gallery listing (metadata +
  real-content preview lines; the full template data stays server-side)
- ``POST /api/templates/{id}/clone``       one-click clone into a new pad
  owned by the caller (private, owner membership via Pad.create, #63).
  Template flashcards land in the caller's FSRS queue, provenance = the
  cloned pad. Demo/read-only mode blocks the POST at the middleware
  boundary like every other write (services/demo_mode.py).
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from database.models.flashcard_model import FlashcardStore, dedupe_key
from dependencies import UserSession, require_auth
from domain.pad import Pad, PadDict
from domain.pad_schema import stamp_schema_version, validate_pad_data
from routers.pad_save import save_active_pad
from services import fsrs
from services.i18n import resolve_locale
from services.template_gallery import (
    get_template,
    load_templates,
    localized_flashcards,
    materialize,
    public_template,
)
from services.webhooks import schedule_pad_event

logger = logging.getLogger(__name__)

templates_router = APIRouter(prefix="/api/templates", tags=["templates"])


class CloneTemplateRequest(BaseModel):
    locale: str = Field(default="fr", max_length=12)


class CloneTemplateResponse(BaseModel):
    template_id: str
    flashcards_created: int
    pad: PadDict


@templates_router.get("")
async def list_templates(
    locale: str = Query(default="fr", max_length=12),
    user: UserSession = Depends(require_auth),
) -> dict:
    return {
        "templates": [public_template(tpl, locale) for tpl in load_templates()]
    }


@templates_router.post("/{template_id}/clone")
async def clone_template(
    template_id: str,
    body: Optional[CloneTemplateRequest] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> CloneTemplateResponse:
    tpl = get_template(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")
    locale = resolve_locale(body.locale if body else None)
    meta = public_template(tpl, locale)

    data = stamp_schema_version(materialize(tpl, locale))
    warnings = validate_pad_data(tpl["pad_type"], data)
    if warnings:
        # Shipped templates are test-validated; a warning here means a
        # community file drifted. The clone is still the user's copy.
        logger.warning(
            "template %s clone schema warnings: %s", template_id, warnings
        )

    pad = await Pad.create(
        session=session,
        owner_id=user.id,
        display_name=meta["title"][:200] or template_id,
        created_via="session",
    )
    pad.pad_type = tpl["pad_type"]
    pad.data = data
    pad.tags = [
        str(t).strip().lstrip("#")[:50]
        for t in tpl.get("tags", [])
        if str(t).strip()
    ][:20]
    pad.sharing_policy = "private"
    pad.whitelist = []
    await save_active_pad(pad, session)

    flashcards_created = 0
    for card in localized_flashcards(tpl, locale):
        session.add(FlashcardStore(
            owner_id=user.id,
            pad_id=pad.id,
            pad_title=pad.display_name[:200],
            question=card["question"].strip(),
            answer=card["answer"].strip(),
            origin="import",
            dedupe_key=dedupe_key(card["question"], pad.id),
            due_day=fsrs.today(),
            stability=0.0,
            difficulty=0.0,
            reps=0,
            lapses=0,
            state="new",
            last_review_day=0,
        ))
        flashcards_created += 1
    if flashcards_created:
        await session.commit()

    schedule_pad_event(pad.owner_id, "pad.created", pad)
    return CloneTemplateResponse(
        template_id=template_id,
        flashcards_created=flashcards_created,
        pad=pad.to_dict(),
    )
