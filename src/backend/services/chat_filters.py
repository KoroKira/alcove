"""Owner-only scope for filtered chat. Dates are inclusive UTC creation days."""
from datetime import date, datetime, time, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_

from database.models.pad_model import PadStore


class ChatFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    since: date | None = None
    until: date | None = None
    kind: Literal["document", "canvas", "kanban", "gantt", "latex", "database", "attachment"] | None = None
    tag: str | None = Field(None, min_length=1, max_length=50)
    folder: str | None = Field(None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def valid_range(self):
        if self.since and self.until and self.since > self.until:
            raise ValueError("Invalid date range")
        return self

    def predicate(self, owner):
        clauses = [PadStore.owner_id == owner, PadStore.deleted_at.is_(None)]
        if self.since:
            clauses.append(PadStore.created_at >= datetime.combine(self.since, time.min, timezone.utc))
        if self.until:
            clauses.append(PadStore.created_at <= datetime.combine(self.until, time.max, timezone.utc))
        if self.kind and self.kind != "attachment":
            clauses.append(PadStore.pad_type == self.kind)
        if self.tag:
            contains = PadStore.tags.bool_op(
                "@>", python_impl=lambda tags, wanted: set(wanted).issubset(tags or [])
            )
            clauses.append(contains([self.tag]))
        if self.folder:
            clauses.append(PadStore.folder == self.folder)
        return and_(*clauses)


class FilteredQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    filters: ChatFilters
