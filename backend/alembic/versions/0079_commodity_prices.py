"""Add the commodity prices table of the research database.

Revision ID: 0079_commodity_prices
Revises: 0078_patent_grants

``commodity_prices`` keeps one value of one commodity price series' period as
known from one day (``vintage``): EIA's daily spot prices of WTI, Brent and
Henry Hub (``eia_spot``) and 主計總處's monthly 進口物價指數 by HS in 新台幣 and
美元 (``dgbas_import_price``), never merged; a cell with no number NULL with
its status, and the first day a study may use it (Issue #1559, #1555 decision
7646474781, the user's consent in #1 7646562862).  Each row names its source
and raw payload.  Only the research database is written
(``worker.commodity_prices``); the production database gets the empty table,
so both keep one schema.  Additive: no existing row is read or changed.  The
downgrade drops the table and its rows; ``commodity-prices backfill
--reapply`` rebuilds the last stored version of each file from the raw with no
request (the older vintages are lost).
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

revision = "0079_commodity_prices"
down_revision = "0078_patent_grants"
branch_labels = None
depends_on = None

TABLE = "commodity_prices"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("source", String(length=40), nullable=False),
        Column("series_code", String(length=80), nullable=False),
        Column("series_name", String(length=160), nullable=False),
        Column("unit", String(length=40), nullable=False),
        Column("currency", String(length=3), nullable=False),
        Column("frequency", String(length=1), nullable=False),
        Column("period", String(length=10), nullable=False),
        Column("value", Float, nullable=True),
        Column("value_status", String(length=16), nullable=False),
        Column("vintage", Date, nullable=False),
        Column("available_date", Date, nullable=True),
        Column("available_rule", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "source",
            "series_code",
            "period",
            "vintage",
            name="uq_commodity_prices",
        ),
    )
    op.create_index(f"ix_{TABLE}_available_date", TABLE, ["available_date"])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
