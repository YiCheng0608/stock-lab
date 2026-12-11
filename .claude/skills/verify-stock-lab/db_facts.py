"""Read-only facts from the verify copy for verify-stock-lab (Issue #227).

Usage: python db_facts.py <copy stock.db> [<exchange> <symbol>]

Opens the copy with mode=ro and query_only and prints one JSON object with the
latest dates and counts the feature checks compare against. A missing table,
or a query without a row, gives null; a count of an empty table is 0.
``market_summary_latest`` is each exchange's newest market_summaries
row (the values of dashboard.market_overview). With an instrument, also its
latest market bar date and source.
Candidate facts only count runs of the current score version, as the API does
(backend/app/candidate_view.py, _run_for).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

# Same value as backend/app/domain.py; backend/tests/test_verify_tools.py keeps
# them equal. This script runs on the stdlib-only tool Python, so it cannot
# import the backend (#237).
CANDIDATE_SCORE_VERSION = "candidate_score_v7"
# Same as backend/app/domain.py CANDIDATE_SCORE_READ_VERSIONS: a date without a
# run of a version shows its run of the next one in the list (#392, #413, #404, #490, #580).
CANDIDATE_SCORE_READ_VERSIONS = (
    "candidate_score_v7",
    "candidate_score_v6",
    "candidate_score_v5",
    "candidate_score_v4",
    "candidate_score_v3",
    "candidate_score_v2",
)
_READ = ", ".join(f"'{version}'" for version in CANDIDATE_SCORE_READ_VERSIONS)
_ORDER = " ".join(
    f"WHEN '{version}' THEN {position}"
    for position, version in enumerate(CANDIDATE_SCORE_READ_VERSIONS)
)
# Same as backend/app/domain.py PLAN_OPEN_STATUSES (kept equal by the same test).
PLAN_OPEN_STATUSES = ("pending", "triggered")
_OPEN = ", ".join(f"'{status}'" for status in PLAN_OPEN_STATUSES)

QUERIES = {
    "market_latest_trading_date": (
        "market_bars",
        "SELECT max(trading_date) FROM market_bars",
    ),
    "group_scores_latest_trading_date": (
        "group_daily_scores",
        "SELECT max(trading_date) FROM group_daily_scores WHERE rank IS NOT NULL",
    ),
    "candidate_run_latest_trading_date": (
        "candidate_runs",
        f"SELECT max(trading_date) FROM candidate_runs WHERE score_version IN ({_READ})",
    ),
    "candidate_count_latest": (
        "candidate_runs",
        "SELECT candidate_count FROM candidate_runs"
        f" WHERE score_version IN ({_READ})"
        f" ORDER BY trading_date DESC, CASE score_version {_ORDER} END, id DESC LIMIT 1",
    ),
    "news_items": ("news_items", "SELECT count(*) FROM news_items"),
    "news_latest_published_at": (
        "news_items",
        "SELECT max(published_at) FROM news_items",
    ),
    "news_llm_done": (
        "news_llm_results",
        "SELECT count(*) FROM news_llm_results WHERE llm_status = 'done'",
    ),
    # User tracking plans: the actions page's 追蹤計畫 and 追蹤回看 (A8).
    "tracking_plans_open": (
        "tracking_plans",
        f"SELECT count(*) FROM tracking_plans WHERE status IN ({_OPEN})",
    ),
    "tracking_plans_closed": (
        "tracking_plans",
        f"SELECT count(*) FROM tracking_plans WHERE status NOT IN ({_OPEN})",
    ),
    # Private: when non-zero the today and actions pages show holdings, so the run's
    # screenshots and API JSON stay local (SKILL.md, Doctor step 4).
    "portfolio_positions": (
        "portfolio_positions",
        "SELECT count(*) FROM portfolio_positions",
    ),
    # Private too (#1508): a 每筆風險額度 is in the today page's text and screenshots.
    "per_trade_risk_set": (
        "user_settings",
        "SELECT count(*) FROM user_settings WHERE key = 'per_trade_risk'",
    ),
    "alembic_version": ("alembic_version", "SELECT version_num FROM alembic_version"),
}

MARKET_SUMMARY_FIELDS = (
    "trading_date",
    "index_close",
    "index_change",
    "index_change_pct",
    "change_pct_method",
    "turnover",
    "turnover_scope",
    "advancers",
    "decliners",
    "unchanged",
    "limit_up",
    "limit_down",
    "unmatched",
    "not_comparable",
    "breadth_scope",
    "source",
    "raw_payload_id",
)
MARKET_SUMMARY_LATEST = (
    f"SELECT exchange, {', '.join(MARKET_SUMMARY_FIELDS)} FROM market_summaries m"
    " WHERE trading_date = (SELECT max(trading_date) FROM market_summaries"
    " WHERE exchange = m.exchange) ORDER BY exchange"
)

INSTRUMENT_BAR = """
SELECT b.trading_date, b.source FROM market_bars b
JOIN instruments i ON i.id = b.instrument_id
WHERE i.exchange = ? AND i.symbol = ?
ORDER BY b.trading_date DESC LIMIT 1
"""


def _value(conn: sqlite3.Connection, sql: str) -> object:
    # A latest-row query has no row before its first run of the version (#307).
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


def facts(db: Path, instrument: tuple[str, str] | None = None) -> dict[str, object]:
    uri = db.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        result: dict[str, object] = {
            key: _value(conn, sql) if table in tables else None
            for key, (table, sql) in QUERIES.items()
        }
        result["market_summary_latest"] = (
            {
                row[0]: dict(zip(MARKET_SUMMARY_FIELDS, row[1:]))
                for row in conn.execute(MARKET_SUMMARY_LATEST)
            }
            if "market_summaries" in tables
            else None
        )
        if instrument:
            row = conn.execute(INSTRUMENT_BAR, instrument).fetchone()
            result["instrument"] = {
                "exchange": instrument[0],
                "symbol": instrument[1],
                "latest_trading_date": row[0] if row else None,
                "source": row[1] if row else None,
            }
    return result


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 3):
        print(__doc__, file=sys.stderr)
        return 2
    instrument = (argv[1], argv[2]) if len(argv) == 3 else None
    print(json.dumps(facts(Path(argv[0]), instrument), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
