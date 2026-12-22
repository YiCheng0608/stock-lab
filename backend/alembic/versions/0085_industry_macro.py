"""Add the monthly industry series and the country ETF bars of the research database.

Revision ID: 0085_industry_macro
Revises: 0084_us_patents

- ``industry_macro_monthly``: one value of one monthly series (經濟部統計處's
  外銷訂單, 海外生產比 and 工業生產指數; 財政部統計處's 進出口 by goods and by HS
  section) as known from one day (``vintage``), with the first TWSE session a
  study may use it; a cell with no number NULL with its status;
- ``country_etf_daily``: the daily bars of the few US-listed country ETFs
  (FinMind ``USStockPrice``) with the adjusted close, apart from
  ``instruments`` and ``market_bars`` so that no page, briefing, list or
  scheduled job reads or asks them.

(Issue #1776, the user's consent in #1 7941424857.)  Each row names its source
and raw payload.  Only the research database is written
(``worker.industry_macro``); the production database gets the empty tables, so
both keep one schema.  Additive: no existing row is read or changed.  The
downgrade drops both tables and their rows; ``industry-macro apply`` rebuilds
them from the fetched files.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0085_industry_macro"
down_revision = "0084_us_patents"
branch_labels = None
depends_on = None

MACRO = "industry_macro_monthly"
ETF = "country_etf_daily"


def _raw_payload() -> Column:
    return Column(
        "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
    )


def upgrade() -> None:
    present = inspect(op.get_bind())
    if not present.has_table(MACRO):
        op.create_table(
            MACRO,
            Column("id", Integer, primary_key=True),
            Column("source", String(length=40), nullable=False),
            Column("series_code", String(length=80), nullable=False),
            Column("series_name", String(length=160), nullable=False),
            Column("unit", String(length=40), nullable=False),
            Column("period", String(length=7), nullable=False),
            Column("value", Float, nullable=True),
            Column("value_status", String(length=16), nullable=False),
            Column("vintage", Date, nullable=False),
            Column("available_date", Date, nullable=True),
            Column("available_rule", String(length=40), nullable=False),
            Column("endpoint", String(length=80), nullable=False),
            _raw_payload(),
            Column("collected_at", DateTime, nullable=False),
            UniqueConstraint(
                "source",
                "series_code",
                "period",
                "vintage",
                name="uq_industry_macro_monthly",
            ),
        )
        op.create_index(f"ix_{MACRO}_available_date", MACRO, ["available_date"])
    if not present.has_table(ETF):
        op.create_table(
            ETF,
            Column("id", Integer, primary_key=True),
            Column("symbol", String(length=10), nullable=False),
            Column("trading_date", Date, nullable=False),
            Column("open", Float, nullable=False),
            Column("high", Float, nullable=False),
            Column("low", Float, nullable=False),
            Column("close", Float, nullable=False),
            Column("adj_close", Float, nullable=False),
            Column("volume", Integer, nullable=True),
            Column("currency", String(length=3), nullable=False),
            Column("available_date", Date, nullable=True),
            Column("available_rule", String(length=40), nullable=False),
            Column("source", String(length=40), nullable=False),
            _raw_payload(),
            Column("collected_at", DateTime, nullable=False),
            UniqueConstraint("symbol", "trading_date", name="uq_country_etf_daily"),
        )
        op.create_index(f"ix_{ETF}_available_date", ETF, ["available_date"])


def downgrade() -> None:
    present = inspect(op.get_bind())
    for table in (ETF, MACRO):
        if present.has_table(table):
            op.drop_table(table)
