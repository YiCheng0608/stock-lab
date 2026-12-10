"""Add the TPEx warrant tables of the research database.

Revision ID: 0069_tpex_warrants
Revises: 0068_block_trades

``warrants`` keeps one TPEx warrant from the first to the last session it is
listed (a reused code is two rows: ``exchange``, ``symbol``, ``first_date``),
its name, kind and units issued of the first session, and the underlying
inferred from the name (``instrument_id`` NULL with ``unmatched_reason`` when
none; ``rule_version``, ``match_method``).  ``warrant_underlying_daily`` keeps
one underlying's call and put warrants of one session: count, units traded,
amount, new listings and units issued.  Both are read from the stored TPEx
``dailyQuotes`` captures (Issue #1443, #1428 decision 7572060615).  Only the
research database is written (``worker.tpex_warrants``); the production
database gets the empty tables, so both keep one schema.  Additive: no
existing row is read or changed.  The downgrade drops the tables and their
rows; ``warrants backfill`` rebuilds them from the stored raw (the
``tpex_warrants_day`` ingestion runs have to go too).
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0069_tpex_warrants"
down_revision = "0068_block_trades"
branch_labels = None
depends_on = None

WARRANTS = "warrants"
DAILY = "warrant_underlying_daily"


def upgrade() -> None:
    tables = inspect(op.get_bind())
    if not tables.has_table(WARRANTS):
        op.create_table(
            WARRANTS,
            Column("id", Integer, primary_key=True),
            Column("exchange", String(length=20), nullable=False),
            Column("symbol", String(length=20), nullable=False),
            Column("name", String(length=120), nullable=False),
            Column("first_date", Date, nullable=False),
            Column("last_date", Date, nullable=False),
            Column("listed_before", Boolean, nullable=False),
            Column("kind", String(length=10), nullable=True),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=True
            ),
            Column("underlying_symbol", String(length=20), nullable=True),
            Column("underlying_name", String(length=120), nullable=True),
            Column("match_method", String(length=40), nullable=True),
            Column("unmatched_reason", String(length=40), nullable=True),
            Column("rule_version", String(length=40), nullable=False),
            Column("issued_units", Integer, nullable=True),
            Column("source", String(length=40), nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            UniqueConstraint("exchange", "symbol", "first_date", name="uq_warrants"),
        )
        for column in ("last_date", "instrument_id"):
            op.create_index(f"ix_{WARRANTS}_{column}", WARRANTS, [column])
    if not tables.has_table(DAILY):
        sides = [
            # A volume, amount or units issued not given on a row is NULL.
            Column(f"{side}_{name}", Integer, nullable=name not in ("count", "new"))
            for side in ("call", "put")
            for name in ("count", "volume", "amount", "new", "issued_units")
        ]
        op.create_table(
            DAILY,
            Column("id", Integer, primary_key=True),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=False
            ),
            Column("trade_date", Date, nullable=False),
            *sides,
            Column("source", String(length=40), nullable=False),
            Column("rule_version", String(length=40), nullable=False),
            Column("data_as_of", Date, nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            UniqueConstraint(
                "instrument_id",
                "trade_date",
                "source",
                name="uq_warrant_underlying_daily",
            ),
        )
        # instrument_id is the first column of the unique constraint.
        op.create_index(f"ix_{DAILY}_trade_date", DAILY, ["trade_date"])


def downgrade() -> None:
    tables = inspect(op.get_bind())
    for table in (DAILY, WARRANTS):
        if tables.has_table(table):
            op.drop_table(table)
