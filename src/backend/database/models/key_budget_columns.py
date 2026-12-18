"""Daily per-key budget columns shared by MCP keys and API tokens (#262).

NULL ceiling = unlimited (the default, so existing keys are untouched).
Counters belong to ``usage_day`` (UTC); a stale day reads as zero and
the next charge resets them. Charging logic lives in
services.key_budgets, the only writer of the counter columns.
"""

from sqlalchemy import Column, Date, Integer, text


class KeyBudgetColumns:
    daily_call_limit = Column(Integer, nullable=True, default=None)
    daily_write_limit = Column(Integer, nullable=True, default=None)
    daily_pad_limit = Column(Integer, nullable=True, default=None)
    usage_day = Column(Date, nullable=True, default=None)
    calls_today = Column(Integer, nullable=False, default=0, server_default=text("0"))
    writes_today = Column(Integer, nullable=False, default=0, server_default=text("0"))
    pads_today = Column(Integer, nullable=False, default=0, server_default=text("0"))
