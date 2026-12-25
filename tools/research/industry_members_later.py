"""The official industry members after 2024-09 (#1874), a file of its own.

``industry_members.py`` (#779) stops at 2024-09, and its ``CODE_PERIODS`` are
in the ``definitions_sha256`` of the rounds registered on its table, so the
later months are asked for here with periods of their own (``PERIODS``):
nothing of that module, its table, its manifest or its raw changes
(#1874 decision 8038192768).  Everything else is that module's: the requests,
their pace, the blackouts, the stop at the first refusal, the parsers, the
checks of ``build_rows`` and the completeness against the research DB.

* ``fetch``: the period's codes on each month's last trading day.  The codes
  are checked first with ``industry_members.py sweep --months <last month>``
  and, when one appeared or ended, ``bisect``; both write the same ``raw/``.
* ``build``: ``industry_members_later_v1.json`` and its manifest, from the raw
  only.  The table has the fields and the ``definitions_sha256`` of #779's, so
  ``mainstream_research.read_members`` reads it as it is.

TWSE answers today's category on past days (docs/ops/RESEARCH_DB.md): its rows
here are retroactive like #779's, TPEx's are the day's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import industry_members as im  # noqa: E402
import read_db  # noqa: E402

VERSION = 1
FIRST, LAST = "2024-10", "2026-10"
TABLE_NAME = "industry_members_later_v1.json"
MANIFEST_NAME = "industry_members_later_v1.manifest.json"
# The codes of #779's last period (2024-09), until a sweep says otherwise.
PERIODS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = tuple(
    (FIRST, LAST, exchange, im.codes_for("2024-09", exchange))
    for exchange in im.EXCHANGES
)


def codes_of(month: str, exchange: str) -> tuple[str, ...]:
    return im.codes_for(month, exchange, PERIODS)


def definitions_sha256() -> str:
    """This file's periods on top of #779's definitions."""

    text = json.dumps(
        [VERSION, im.definitions_sha256(), [list(p) for p in PERIODS]],
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fetch(out: Path, first: str = FIRST, last: str = LAST, **options) -> dict:
    return im.run_plan(
        im.months(first, last), codes_of, out, **{"require_rows": True, **options}
    )


@contextmanager
def _periods() -> Iterator[None]:
    """``build_rows`` reads the module's own periods: these, while it runs."""

    before = im.CODE_PERIODS
    im.CODE_PERIODS = PERIODS
    try:
        yield
    finally:
        im.CODE_PERIODS = before


@contextmanager
def _reads(research_db: Path | None) -> Iterator[None]:
    """``completeness`` opens the research DB by a URI of its own, which fails on
    the :ro volume without a -shm: ``read_db.connect`` instead, while it runs."""

    before = im.sqlite3
    im.sqlite3 = SimpleNamespace(connect=lambda *_, **__: read_db.connect(research_db))
    try:
        yield
    finally:
        im.sqlite3 = before


def build(
    out: Path,
    research_db: Path | None = None,
    allow_raw_missing: bool = False,
    first: str = FIRST,
    last: str = LAST,
) -> dict:
    """The table and its manifest, written only after every check passed."""

    with _periods():
        rows, provenance = im.build_rows(out, first, last)
    content = im.table_bytes(rows, first, last)
    with _reads(research_db):
        check = im.completeness(rows, research_db)
    if check["raw_missing"] and not allow_raw_missing:
        raise im.BuildError(
            f"{check['raw_missing']} days have a stored answer whose file is not "
            "found: check the mounts, or pass --allow-raw-missing"
        )
    manifest = {
        "table": TABLE_NAME,
        "sha256": hashlib.sha256(content).hexdigest(),
        "bytes": len(content),
        "commit": os.environ.get("STOCK_RESEARCH_COMMIT", ""),
        "definitions_sha256": definitions_sha256(),
        "table_definitions_sha256": im.definitions_sha256(),
        "code_periods": [list(period) for period in PERIODS],
        "months": [first, last],
        "yearly": im.yearly(rows),
        "completeness": check,
        **provenance,
    }
    (out / TABLE_NAME).write_bytes(content)
    (out / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        **{key: manifest[key] for key in ("sha256", "bytes", "yearly")},
        **{
            key: check[key]
            for key in (
                "checked", "no_stored_answer", "raw_missing", "days_with_missing",
            )
        },
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="step", required=True)
    step = sub.add_parser("fetch", help=f"{FIRST} to {LAST}; a rerun continues")
    step.add_argument("--out", required=True, type=Path)
    step.add_argument("--max-requests", type=int, default=None)
    step = sub.add_parser("build", help="the table and its manifest from the raw")
    step.add_argument("--out", required=True, type=Path)
    step.add_argument("--research-db", type=Path, default=None)
    step.add_argument("--allow-raw-missing", action="store_true")
    args = parser.parse_args(argv)
    if args.step == "fetch":
        summary = fetch(args.out, max_requests=args.max_requests)
        if summary["stopped"]:
            return im.STOP_EXIT
        return im.FAILED_EXIT if summary["failed"] or summary["errors"] else 0
    try:
        result = build(args.out, args.research_db, args.allow_raw_missing)
    except (ValueError, sqlite3.Error, read_db.ReadError) as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        return im.FAILED_EXIT
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
