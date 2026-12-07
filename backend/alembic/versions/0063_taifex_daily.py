"""Add the TAIFEX daily futures and options tables of the research database.

Revision ID: 0063_taifex_daily
Revises: 0062_director_shortfall

``stock_futures_daily`` keeps one stock (or ETF) futures contract of one
session: the near month's open, high, low, close and settlement price and the
volume and open interest of all months together.  ``option_daily_summary``
keeps one option product of one session: the call and put volume and open
interest of every strike and month together.  ``taifex_contracts`` maps each
contract code to its underlying, with the basis and the sessions it covers.
All from the TAIFEX website downloads ``futDataDown``/``optDataDown`` (the
regular session only) and the OpenAPI lists ``SSFLists``/``SSOLists`` and the
大額交易人 names (Issue #1333, #1315 decision 7452077903).  Only the research
database is written (``worker.taifex_daily``); the production database gets the
empty tables, so both keep one schema.  Additive: no existing row is read or
changed.  The downgrade drops the tables and their rows; ``taifex-daily
backfill --reapply`` rebuilds them from the stored raw with no request.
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

revision = "0063_taifex_daily"
down_revision = "0062_director_shortfall"
branch_labels = None
depends_on = None

FUTURES = "stock_futures_daily"
OPTIONS = "option_daily_summary"
CONTRACTS = "taifex_contracts"


def _tail() -> list[Column]:
    return [
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
    ]


def upgrade() -> None:
    existing = inspect(op.get_bind())
    if not existing.has_table(FUTURES):
        op.create_table(
            FUTURES,
            Column("id", Integer, primary_key=True),
            Column("trade_date", Date, nullable=False),
            Column("contract", String(length=10), nullable=False),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=True
            ),
            Column("near_month", String(length=10), nullable=False),
            Column("open", Float, nullable=True),
            Column("high", Float, nullable=True),
            Column("low", Float, nullable=True),
            Column("close", Float, nullable=True),
            Column("settlement_price", Float, nullable=True),
            Column("volume", Integer, nullable=True),
            Column("open_interest", Integer, nullable=True),
            *_tail(),
            UniqueConstraint(
                "trade_date", "contract", "source", name="uq_stock_futures_daily"
            ),
        )
        # trade_date is the first column of the unique constraint.
        for column in ("contract", "instrument_id", "raw_payload_id"):
            op.create_index(f"ix_{FUTURES}_{column}", FUTURES, [column])
    if not existing.has_table(OPTIONS):
        op.create_table(
            OPTIONS,
            Column("id", Integer, primary_key=True),
            Column("trade_date", Date, nullable=False),
            Column("product", String(length=10), nullable=False),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=True
            ),
            Column("call_volume", Integer, nullable=True),
            Column("put_volume", Integer, nullable=True),
            Column("call_open_interest", Integer, nullable=True),
            Column("put_open_interest", Integer, nullable=True),
            *_tail(),
            UniqueConstraint(
                "trade_date", "product", "source", name="uq_option_daily_summary"
            ),
        )
        for column in ("product", "instrument_id", "raw_payload_id"):
            op.create_index(f"ix_{OPTIONS}_{column}", OPTIONS, [column])
    if not existing.has_table(CONTRACTS):
        op.create_table(
            CONTRACTS,
            Column("id", Integer, primary_key=True),
            Column("kind", String(length=10), nullable=False),
            Column("contract", String(length=10), nullable=False),
            Column("category", String(length=10), nullable=False),
            Column("underlying_code", String(length=10), nullable=True),
            Column("symbol", String(length=20), nullable=True),
            Column("name", String(length=120), nullable=True),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=True
            ),
            Column("basis", String(length=30), nullable=False),
            Column("first_date", Date, nullable=False),
            Column("last_date", Date, nullable=False),
            Column("source", String(length=40), nullable=False),
            Column("data_as_of", Date, nullable=False),
            Column(
                "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=True
            ),
            Column("collected_at", DateTime, nullable=False),
            UniqueConstraint("kind", "contract", name="uq_taifex_contracts"),
        )
        for column in ("instrument_id", "raw_payload_id"):
            op.create_index(f"ix_{CONTRACTS}_{column}", CONTRACTS, [column])


def downgrade() -> None:
    existing = inspect(op.get_bind())
    for table in (CONTRACTS, OPTIONS, FUTURES):
        if existing.has_table(table):
            op.drop_table(table)
