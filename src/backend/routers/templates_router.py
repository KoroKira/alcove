"""Starter-pad template gallery API (issue #57, variables #469).

- ``GET  /api/templates?locale=fr``        gallery listing (metadata +
  real-content preview lines; the full template data stays server-side)
- ``POST /api/templates/{id}/clone``       one-click clone into a new pad
  owned by the caller (private, owner membership via Pad.create, #63).
  Template flashcards land in the caller's FSRS queue, provenance = the
  cloned pad. Demo/read-only mode blocks the POST at the middleware
  boundary like every other write (services/demo_mode.py).

Clone body (#469, all optional): ``title`` names the created pad
(falls back to the template's own localized title), ``variables`` fills
in the template's named placeholders, ``timezone`` is the browser's
IANA timezone name so the built-ins ``date``/``heure`` read in the
user's local time instead of the container's UTC clock (absent or
unknown names fall back to Europe/Paris, see
``services/template_gallery.py``); ``titre`` is the created pad's
title. A missing *required* declared
variable is rejected with 422 before any pad is created; any
placeholder left unresolved (no value, no default) is reported back in
``unresolved_variables`` rather than failing the clone.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import any_, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from database.models.pad_model import PadStore
from database.models.flashcard_model import FlashcardStore, dedupe_key
from dependencies import UserSession, require_auth
from domain.pad import Pad, PadDict
from domain.pad_schema import stamp_schema_version, validate_pad_data
from routers.pad_save import save_active_pad
from services import fsrs
from services.i18n import resolve_locale
from services.template_gallery import (
    VARIABLE_NAME_RE,
    public_variables,
    get_template,
    load_templates,
    localized_flashcards,
    localized_title,
    materialize,
    public_template,
    resolve_substitution_values,
    resolve_timezone,
    substitute_template_variables,
)
from services.webhooks import schedule_pad_event

logger = logging.getLogger(__name__)

templates_router = APIRouter(prefix="/api/templates", tags=["templates"])

MAX_VARIABLES = 50
MAX_VARIABLE_VALUE_LENGTH = 1000


class CloneTemplateRequest(BaseModel):
    locale: str = Field(default="fr", max_length=12)
    title: Optional[str] = Field(default=None, max_length=200)
    variables: dict[str, str] = Field(default_factory=dict)
    # Browser IANA timezone (e.g. "Europe/Paris", "America/Mexico_City")
    # for the {{date}}/{{heure}} built-ins. Optional: API callers that
    # send none get the Europe/Paris fallback, never container UTC.
    timezone: Optional[str] = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _strip_timezone(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("variables")
    @classmethod
    def _check_variables(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_VARIABLES:
            raise ValueError(f"too many variables (max {MAX_VARIABLES})")
        for name, text in value.items():
            if not VARIABLE_NAME_RE.match(name):
                raise ValueError(f"invalid variable name: {name!r}")
            if len(text) > MAX_VARIABLE_VALUE_LENGTH:
                raise ValueError(
                    f"variable {name!r} value too long "
                    f"(max {MAX_VARIABLE_VALUE_LENGTH} characters)"
                )
        return value


class CloneTemplateResponse(BaseModel):
    template_id: str
    flashcards_created: int
    unresolved_variables: list[str]
    pad: PadDict


@templates_router.get("")
async def list_templates(
    locale: str = Query(default="fr", max_length=12),
    timezone: Optional[str] = Query(default=None, max_length=64),
    user: UserSession = Depends(require_auth),
) -> dict:
    # Preview built-ins ({{date}}/{{heure}}) read in the same user-local
    # timezone the clone will use, so the gallery never shows a time
    # the created pad would not get.
    return {
        "templates": [
            public_template(tpl, locale, timezone_name=timezone)
            for tpl in load_templates()
        ]
    }


@templates_router.post("/{template_id}/clone")
async def clone_template(
    template_id: str,
    body: Optional[CloneTemplateRequest] = None,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> CloneTemplateResponse:
    return await create_from_template(template_id, body or CloneTemplateRequest(), user.id, session)


def checked_template(template_id: str, body: CloneTemplateRequest) -> dict:
    tpl = get_template(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")

    missing = [
        decl["name"] for decl in tpl.get("variables", []) or []
        if decl.get("required") and not body.variables.get(decl["name"], "").strip()
    ]
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"Missing required variable(s): {', '.join(missing)}",
        )

    return tpl


async def create_from_template(
    template_id: str, body: CloneTemplateRequest, owner_id: UUID,
    session: AsyncSession, *, workspace_id: UUID | None = None, agent: bool = False,
) -> CloneTemplateResponse:
    tpl = checked_template(template_id, body)
    locale = resolve_locale(body.locale)
    resolved_title = (body.title or localized_title(tpl, locale))[:200] or template_id

    # One user-local instant for the pad and its flashcards: two reads
    # of the clock could straddle midnight/a minute boundary and stamp
    # different dates/times into the same clone.
    clone_now = datetime.now(resolve_timezone(body.timezone))
    data = stamp_schema_version(
        materialize(
            tpl, locale, variables=body.variables, title=resolved_title,
            now=clone_now, timezone_name=body.timezone,
        )
    )
    warnings = validate_pad_data(tpl["pad_type"], data)
    if warnings:
        # Shipped templates are test-validated; a warning here means a
        # community file drifted. The clone is still the user's copy.
        logger.warning(
            "template %s clone schema warnings: %s", template_id, warnings
        )

    pad = await Pad.create(
        session=session,
        owner_id=owner_id,
        display_name=resolved_title,
        created_via="agent" if agent else "session",
        workspace_id=workspace_id,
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

    values = resolve_substitution_values(
        tpl, locale, variables=body.variables, title=resolved_title,
        now=clone_now, timezone_name=body.timezone,
    )
    # Unresolved = placeholders the template uses with no supplied value
    # and no default. Computed from the template, not by rescanning the
    # materialized content: a supplied value that literally contains
    # e.g. "{{foo}}" is user text, not an unresolved placeholder.
    unresolved = sorted(
        var["name"] for var in public_variables(tpl, locale)
        if var["name"] not in values
    )
    flashcards_created = 0
    for card in localized_flashcards(tpl, locale):
        question = substitute_template_variables(card["question"], values).strip()
        answer = substitute_template_variables(card["answer"], values).strip()
        session.add(FlashcardStore(
            owner_id=owner_id,
            pad_id=pad.id,
            pad_title=pad.display_name[:200],
            question=question,
            answer=answer,
            origin="import",
            dedupe_key=dedupe_key(question, pad.id),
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
        unresolved_variables=unresolved,
        pad=pad.to_dict(),
    )


@templates_router.get("/pages")
async def template_pages(
    pad_id: UUID, response: Response, tag: Optional[str] = Query(None, min_length=1, max_length=50),
    page: int = Query(0, ge=0, le=19),
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    # The owner index supplies a fixed window BEFORE filtering by tag.
    # A rare or absent tag must never trigger a full library scan.
    live = (PadStore.owner_id == user.id, PadStore.deleted_at.is_(None))
    source = select(PadStore.workspace_id).where(*live, PadStore.id == pad_id).scalar_subquery()
    recent = (
        select(PadStore.id, PadStore.display_name, PadStore.updated_at,
               PadStore.tags, PadStore.workspace_id, PadStore.is_scratch)
        .where(*live).order_by(PadStore.updated_at.desc(), PadStore.id.desc())
        .limit(200).subquery()
    )
    c = recent.c
    query = select(c.id, c.display_name).where(
        c.workspace_id == source, c.id != pad_id, c.is_scratch.is_(False)
    )
    if tag is not None:
        query = query.where(tag == any_(c.tags))
    rows = (await session.execute(
        query.order_by(c.updated_at.desc(), c.id.desc()).offset(page * 10).limit(11)
    )).all()
    return {"pages": [{"id": str(row.id), "title": row.display_name} for row in rows[:10]],
            "has_more": len(rows) > 10}
