"""Small offline vocabulary from materialized previews, never pad.data."""
import re
from datetime import datetime, timezone

from sqlalchemy import case, or_, select

from database.models import PadMemberStore as Member, PadStore as Pad

MAX_OWNED = 48
MAX_GRANTS = 32
MAX_TERMS = 256
MAX_PER_PAD = 8
MIN_LENGTH = 5
MAX_LENGTH = 40
EXCERPT = 160
WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


async def export_terms(session, user_id, workspace_id):
    # Limit each indexed stream BEFORE filtering workspace, expiry and
    # scratch pads. Sparse results are preferable to an unbounded refill.
    owned = (select(Pad.id.label("id"))
             .where(Pad.owner_id == user_id, Pad.deleted_at.is_(None))
             .order_by(Pad.updated_at.desc(), Pad.id.desc()).limit(MAX_OWNED)
             .subquery())
    grants = (select(Member.pad_id, Member.role, Member.expires_at)
              .where(Member.user_id == user_id).limit(MAX_GRANTS).subquery())
    direct = select(grants.c.pad_id).where(
        grants.c.role.in_(("owner", "admin", "editor", "commenter", "viewer")),
        or_(grants.c.expires_at.is_(None),
            grants.c.expires_at > datetime.now(timezone.utc)),
    )
    candidates = select(owned.c.id).union(direct).subquery()
    preview = case((Pad.preview_computed.is_(True), Pad.preview_prefix))
    query = (select(Pad.id, Pad.display_name, preview)
             .join(candidates, candidates.c.id == Pad.id)
             .where(Pad.deleted_at.is_(None), Pad.is_scratch.is_(False))
             .order_by(Pad.updated_at.desc(), Pad.id.desc()))
    if workspace_id is not None:
        query = query.where(Pad.workspace_id == workspace_id)
    terms = {}
    for pad_id, title, preview in await session.execute(query):
        excerpt = (preview or "")[:EXCERPT]
        count = 0
        sample = title + " " + excerpt
        for match in WORD.finditer(sample):
            word = match.group()
            if match.end() == len(sample) and (preview or "")[EXCERPT:EXCERPT + 1].isalpha():
                continue  # Never index a word cut by the excerpt boundary.
            if not word.isalpha() or not MIN_LENGTH <= len(word) <= MAX_LENGTH or word.lower() in terms:
                continue
            terms[word.lower()] = dict(term=word, id=str(pad_id), title=title, excerpt=excerpt)
            count += 1
            if len(terms) == MAX_TERMS:
                return list(terms.values())
            if count == MAX_PER_PAD:
                break
    return list(terms.values())
