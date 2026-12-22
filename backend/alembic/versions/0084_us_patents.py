"""Add the US patent tables of the research database.

Revision ID: 0084_us_patents
Revises: 0083_trademark_registrations

The granted US patents of PatentsView's final release (1976 to 2024-12-31, on
Zenodo) with an assignee in Taiwan or one the name map gives a listed company
(Issue #1747, #1641 decision 7839132690):

- ``us_patents``: the patent, its grant date, type and the first day a study
  may use it;
- ``us_patent_assignees``: every assignee of those patents, its country and
  the listed company (or the parent of a subsidiary, no foreign key);
- ``us_patent_classes``: the CPC subclasses of those patents and of the
  patents they cite;
- ``us_patent_citations``: what those patents cite, and what cites them, with
  the citing patent's grant date.

Each row names its raw payload, which names the file and its checksums.  Only
the research database is written (``worker.us_patents``); the production
database gets the empty tables, so both keep one schema.  Additive: no
existing row is read or changed.  The downgrade drops the four tables and
their rows; the files are not kept, so ``us-patents fetch --again`` and
``us-patents apply`` rebuild them (about 3.4 GB of download).
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, Date, ForeignKey, Integer, String, inspect

revision = "0084_us_patents"
down_revision = "0083_trademark_registrations"
branch_labels = None
depends_on = None

TABLES = (
    "us_patents",
    "us_patent_assignees",
    "us_patent_classes",
    "us_patent_citations",
)


def _raw_payload() -> Column:
    return Column(
        "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
    )


def upgrade() -> None:
    present = inspect(op.get_bind())
    if not present.has_table("us_patents"):
        op.create_table(
            "us_patents",
            Column("patent_id", String(length=20), primary_key=True),
            Column("patent_date", Date, nullable=False),
            Column("patent_type", String(length=40), nullable=True),
            Column("available_date", Date, nullable=True),
            Column("available_rule", String(length=40), nullable=False),
            Column("source", String(length=40), nullable=False),
            _raw_payload(),
            Column("data_as_of", Date, nullable=False),
        )
        for column in ("patent_date", "available_date"):
            op.create_index(f"ix_us_patents_{column}", "us_patents", [column])
    if not present.has_table("us_patent_assignees"):
        op.create_table(
            "us_patent_assignees",
            Column("patent_id", String(length=20), primary_key=True),
            Column("assignee_sequence", Integer, primary_key=True, autoincrement=False),
            Column("assignee_id", String(length=64), nullable=True),
            Column("organization", String(length=400), nullable=True),
            Column("country", String(length=10), nullable=True),
            Column("assignee_type", String(length=10), nullable=True),
            Column(
                "instrument_id", Integer, ForeignKey("instruments.id"), nullable=True
            ),
            Column("parent_instrument_id", Integer, nullable=True),
            Column("match_method", String(length=10), nullable=True),
            Column("match_basis", String(length=40), nullable=True),
            _raw_payload(),
        )
        for column in ("instrument_id", "parent_instrument_id"):
            op.create_index(
                f"ix_us_patent_assignees_{column}", "us_patent_assignees", [column]
            )
    if not present.has_table("us_patent_classes"):
        op.create_table(
            "us_patent_classes",
            Column("patent_id", String(length=20), primary_key=True),
            Column("scheme", String(length=20), primary_key=True),
            Column("class_code", String(length=20), primary_key=True),
            Column("sequence", Integer, nullable=True),
            _raw_payload(),
            sqlite_with_rowid=False,
        )
    if not present.has_table("us_patent_citations"):
        op.create_table(
            "us_patent_citations",
            Column("patent_id", String(length=20), primary_key=True),
            Column("cited_patent_id", String(length=20), primary_key=True),
            Column("citation_category", String(length=60), nullable=True),
            Column("citing_date", Date, nullable=False),
            _raw_payload(),
            sqlite_with_rowid=False,
        )
        op.create_index(
            "ix_us_patent_citations_cited",
            "us_patent_citations",
            ["cited_patent_id", "citing_date"],
        )


def downgrade() -> None:
    present = inspect(op.get_bind())
    for table in reversed(TABLES):
        if present.has_table(table):
            op.drop_table(table)
