"""Add the fund flows and fund events tables of the research database.

Revision ID: 0067_fund_flows
Revises: 0066_quarterly_statement_working_capital

``fund_flows_monthly`` keeps one share class of a domestic fund of SITCA's
基金資料彙總表 (IN2201 明細（月）, AA1): the month-end size, NAV, units and
holders and the month's subscriptions and redemptions, as written (a 0 kept, a
blank NULL), with ``available_date`` by ``available_rule``, ``first_seen_at``
and the raw it came from.  ``fund_events`` keeps one event of IN2104 (成立、
更名、合併、被併、清算…).  Issue #1422, #1 decision 7547569984.  Only the
research database is written (``worker.fund_flows``); the production database
gets the empty tables, so both keep one schema.  Additive: no existing row is
read or changed.  The downgrade drops the tables and their rows; ``fund-flows
reread`` rebuilds them from the stored raw with no request.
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
    Text,
    UniqueConstraint,
    inspect,
)

revision = "0067_fund_flows"
down_revision = "0066_quarterly_statement_working_capital"
branch_labels = None
depends_on = None

FLOWS = "fund_flows_monthly"
EVENTS = "fund_events"


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    if not inspector.has_table(FLOWS):
        op.create_table(
            FLOWS,
            Column("id", Integer, primary_key=True),
            Column("period", String(length=7), nullable=False),
            Column("fund_type", String(length=10), nullable=False),
            Column("fund_id", String(length=20), nullable=False),
            Column("fund_base_id", String(length=20), nullable=False),
            Column("fund_name", String(length=400), nullable=False),
            Column("share_class_note", String(length=60), nullable=True),
            Column("currency", String(length=10), nullable=False),
            *(
                Column(name, Float, nullable=True)
                for name in (
                    "aum_twd",
                    "aum_orig",
                    "nav_twd",
                    "nav_orig",
                    "units",
                )
            ),
            *(
                Column(name, Integer, nullable=True)
                for name in ("holders_natural", "holders_legal", "holders_total")
            ),
            *(
                Column(name, Float, nullable=True)
                for name in (
                    "subscription_twd",
                    "subscription_orig",
                    "redemption_twd",
                    "redemption_orig",
                )
            ),
            Column("available_date", Date, nullable=True),
            Column("available_rule", String(length=40), nullable=False),
            Column("first_seen_at", DateTime, nullable=False),
            Column("collected_at", DateTime, nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            Column("source", String(length=40), nullable=False),
            UniqueConstraint("period", "fund_id", name="uq_fund_flows_monthly"),
        )
        for column in ("period", "fund_base_id", "raw_payload_id"):
            op.create_index(f"ix_{FLOWS}_{column}", FLOWS, [column])
    if not inspector.has_table(EVENTS):
        op.create_table(
            EVENTS,
            Column("id", Integer, primary_key=True),
            Column("fund_id", String(length=20), nullable=False),
            Column("fund_base_id", String(length=20), nullable=False),
            Column("company_name", String(length=120), nullable=False),
            Column("fund_name", String(length=400), nullable=False),
            Column("event_date", Date, nullable=False),
            Column("event", String(length=40), nullable=False),
            Column("description", Text, nullable=False),
            Column("entry_key", String(length=64), nullable=False),
            Column("source", String(length=40), nullable=False),
            Column("collected_at", DateTime, nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            UniqueConstraint("source", "entry_key", name="uq_fund_events"),
        )
        for column in ("fund_base_id", "event_date", "raw_payload_id"):
            op.create_index(f"ix_{EVENTS}_{column}", EVENTS, [column])


def downgrade() -> None:
    inspector = inspect(op.get_bind())
    for table in (EVENTS, FLOWS):
        if inspector.has_table(table):
            op.drop_table(table)
