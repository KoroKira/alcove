"""Highlights share the anchor storage and ACLs of comments, without threads."""
from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from application.comments import CommentService, HIGHLIGHT
from application.errors import PermissionDeniedError, ResourceNotFoundError, ValidationError
from database.models.pad_comment_model import PadCommentStore as Anchor
from database.models.pad_model import PadStore

MAX_PER_PAD = 100
PAGE_SIZE = 20


def item(row, title, user):
    return dict(id=row.id, pad_id=row.pad_id, title=title, mine=row.author_id == user.id,
                quote=row.anchor_quote, prefix=row.anchor_prefix, suffix=row.anchor_suffix,
                start=row.anchor_start, end=row.anchor_end, comment=row.body, color="#534AB7")


class Highlights(CommentService):
    def active(self):
        return select(Anchor).where(Anchor.anchor_id == HIGHLIGHT, Anchor.deleted_at.is_(None))

    async def list_pad(self, user, pad_id):
        pad = await self._get_pad(pad_id)
        await self._require_read(user, pad)
        rows = await self.session.scalars(self.active().where(Anchor.pad_id == pad_id)
                                         .order_by(Anchor.created_at.desc(), Anchor.id)
                                         .limit(MAX_PER_PAD))
        return [item(row, pad.display_name, user) for row in rows]

    async def search(self, user, q, page):
        stmt = (self.active().add_columns(PadStore.display_name)
                .join(PadStore, PadStore.id == Anchor.pad_id)
                .where(PadStore.owner_id == user.id, PadStore.deleted_at.is_(None)))
        for word in q.split():
            stmt = stmt.where(or_(Anchor.anchor_quote.icontains(word, autoescape=True),
                                  Anchor.body.icontains(word, autoescape=True)))
        rows = (await self.session.execute(stmt.order_by(Anchor.created_at.desc(), Anchor.id)
                                           .offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1))).all()
        return dict(items=[item(row, title, user) for row, title in rows[:PAGE_SIZE]],
                    more=len(rows) > PAGE_SIZE)

    async def add(self, user, pad_id, data):
        pad = await self._get_pad(pad_id)
        await self._require_commenter(user, pad)
        # Serialize concurrent inserts without updating the pad or its version.
        await self.session.execute(select(PadStore.id).where(PadStore.id == pad_id).with_for_update())
        count = await self.session.scalar(self.active().where(Anchor.pad_id == pad_id)
                                          .with_only_columns(func.count(Anchor.id)))
        if count >= MAX_PER_PAD:
            raise ValidationError("Highlight limit reached")
        now = datetime.now(timezone.utc)
        row = Anchor(created_at=now, updated_at=now, pad_id=pad_id, author_id=user.id,
                     anchor_id=HIGHLIGHT, anchor_quote=data.quote, anchor_prefix=data.prefix,
                     anchor_suffix=data.suffix, anchor_start=data.start, anchor_end=data.end,
                     body=data.comment)
        self.session.add(row)
        await self.session.flush()
        result = item(row, pad.display_name, user)
        await self.session.commit()
        return result

    async def retract(self, user, pad_id, highlight_id):
        pad = await self._get_pad(pad_id)
        await self._require_read(user, pad)
        row = await self.session.scalar(self.active().where(Anchor.pad_id == pad_id,
                                                            Anchor.id == highlight_id))
        if row is None:
            raise ResourceNotFoundError("Highlight not found")
        if row.author_id != user.id:
            raise PermissionDeniedError("Only the author can retract a highlight")
        row.deleted_at = datetime.now(timezone.utc)
        row.body = ""
        row.anchor_quote = row.anchor_prefix = row.anchor_suffix = None
        await self.session.commit()
        return {"ok": True}
