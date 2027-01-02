from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from contextlib import nullcontext
from datetime import date, datetime, timezone

from . import job as scheduled_job, notify as daily_notify, serve as scheduler
from . import intraday as intraday_alerts, preopen as preopen_check
from . import ai_list as ai_list_job
from . import ai_short as ai_short_job
from . import premarket_ai as premarket_job
from . import perf_rollup as perf_rollup_job

# Before app.config is imported: it reads STOCK_DATA_DIR and creates that
# directory, and a scheduled `job` (or `serve`) has only --data-dir.
os.environ.update(scheduled_job.cli_environment(sys.argv[1:]))

from app.config import DATA_DIR, DB_PATH
from app.db import ensure_schema, init_db
from app.news_list import news_list_updated_once

from .action_tiers import run_action_tiers
from .backfill import BACKFILL_SCOPES, chunked_backfill
from .candidate_notes import notes_after_candidates, run_candidate_notes_batch
from .candidates import run_candidates
from .rank_snapshot import run_rank_snapshot, run_rank_snapshot_backfill
from .theme_heat import run_theme_heat, run_theme_heat_range
from .workbench_flow import run_workbench_flow, run_workbench_flow_range
from .h2_list import backfill_h2
from .x4_list import backfill_x4
from .chip_provenance import run_fill_provenance
from .chip_revisions import run_fill_short_balance, run_revise_institutional
from .corporate_action_sync import (
    run_corporate_action_check,
    run_corporate_action_rebuild,
    run_corporate_action_reprice,
    run_corporate_action_sync,
)
from .index_bars import DEFAULT_FIRST_MONTH as INDEX_BARS_FIRST_MONTH
from .index_bars import run_index_bar_backfill
from .futures_history import DEFAULT_FIRST_MONTH as FUTURES_HISTORY_FIRST_MONTH
from .futures_history import (
    run_futures_collect,
    run_futures_history,
    run_futures_night,
)
from .us_index_bars import run_us_collect
from .indicator_batch import run_indicator_batch
from .industry_macro import FILE_KEYS as MACRO_FILE_KEYS
from .industry_macro import run_macro_apply, run_macro_fetch
from .industry_repair import run_industry_repair
from .instrument_repair import run_instrument_repair, run_unmatched_backfill
from .market_summary import backfill_market_summaries
from .monthly_revenue import DEFAULT_MONTHS as REVENUE_DEFAULT_MONTHS
from .monthly_revenue import run_revenue_backfill
from .monthly_revenue_company import refusal as monthly_revenue_refusal
from .monthly_revenue_company import (
    run_revenue_company_backfill,
    run_revenue_company_classify,
    run_revenue_transfers,
)
from .mops_events import run_event_backfill
from .news_batch import run_news_batch
from .news_llm import DEFAULT_LIMIT as NEWS_LLM_DEFAULT_LIMIT, run_news_llm_batch
from .news_projection import run_news_project
from .pipeline import analyze, backtest, collect, evaluate, run_daily
from .plan_tracking import run_plan_tracking
from .premarket_score import run_premarket_score
from . import premarket_score_report
from .ai_list_open_check import run_ai_list_open_check
from .ai_list_score import run_ai_list_score
from .ai_short_score import run_ai_short_score
from . import ai_list_score_report
from .quarterly_fundamentals import DEFAULT_QUARTERS as FUNDAMENTAL_DEFAULT_QUARTERS
from .quarterly_fundamentals import (
    run_foreign_deadline_recompute,
    run_fundamental_backfill,
)
from .quarterly_xbrl import research_refusal as xbrl_research_refusal
from .quarterly_xbrl import run_xbrl_apply, run_xbrl_fetch, run_xbrl_revenue
from .board_decisions import run_decisions_backfill
from .capital_reduction_terms import run_reduction_terms_backfill
from .management_changes import run_management_changes_backfill
from .block_trades import run_block_trades_backfill
from .governance_evaluations import run_governance_backfill
from .commodity_prices import FILE_KEYS as COMMODITY_FILE_KEYS
from .commodity_prices import run_commodity_backfill
from .io_tables import run_io_backfill
from .occupation_survey import run_occupation_backfill
from .patent_gazette import run_apply as run_patent_apply
from .patent_gazette import run_fetch as run_patent_fetch
from .patent_gazette import run_name_map as run_patent_name_map
from .trademark_gazette import run_apply as run_trademark_apply
from .trademark_gazette import run_fetch as run_trademark_fetch
from .finmind_insti import run_apply as run_finmind_insti_apply
from .finmind_insti import run_fetch as run_finmind_insti_fetch
from .finmind_insti import run_plan as run_finmind_insti_plan
from .us_patents import run_apply as run_us_patents_apply
from .us_patents import run_drop_zips as run_us_patents_drop_zips
from .us_patents import run_fetch as run_us_patents_fetch
from .us_patents import run_name_map as run_us_patents_name_map
from .research_slim import DEFAULT_BATCH as RESEARCH_SLIM_BATCH
from .research_slim import run_research_slim
from .margin_ratio import FEEDS as MARGIN_RATIO_FEEDS
from .margin_ratio import run_margin_ratio_backfill
from .securities_lending_trades import (
    run_trades_backfill as run_lending_trades_backfill,
)
from .taifex_daily import FEEDS as TAIFEX_DAILY_FEEDS
from .taifex_daily import run_backfill as run_taifex_daily_backfill
from .large_traders import FEEDS as LARGE_TRADER_FEEDS
from .large_traders import run_backfill as run_large_traders_backfill
from .events_reread import run_events_reread
from .fund_flows import FEEDS as FUND_FLOW_FEEDS
from .fund_flows import run_backfill as run_fund_flows_backfill
from .fund_flows import run_coverage as run_fund_flows_coverage
from .fund_flows import run_reread as run_fund_flows_reread
from .fund_holdings import run_backfill as run_fund_holdings_backfill
from .fund_holdings import run_collect as run_fund_holdings_collect
from .fund_holdings import run_reread as run_fund_holdings_reread
from .insider_backfill import FEEDS as INSIDER_FEEDS
from .insider_backfill import MARKETS as INSIDER_MARKETS
from .insider_backfill import run_insider_backfill
from .quarterly_statements import run_check_fetch, run_statements_apply
from .xbrl_notes import run_notes_apply
from .sbl_daytrade_backfill import FEEDS as SBL_DAYTRADE_FEEDS
from .sbl_daytrade_backfill import run_sbl_daytrade_backfill
from .valuation_backfill import FEED_CHOICES as VALUATION_FEEDS
from .valuation_backfill import run_valuation_backfill
from .trading_notices import FEEDS as TRADING_NOTICE_FEEDS
from .trading_notices import run_trading_notices_backfill
from .tpex_warrants import run_warrants_backfill
from .trade_count_reread import run_trade_count_reread
from . import report_filings
from .schedule_runs import (
    LOCK_SKIP_REASON,
    PREFLIGHT_SKIP_REASONS,
    list_schedule_runs,
    record_preflight_skip,
)
from .strategy_levels import run_strategy_levels
from .candidate_pool import (
    run_candidate_pool,
    run_morning_pool,
    run_short_morning_pool,
    run_short_pool,
)
from .theme_discovery import run_theme_discovery
from .theme_evidence import verify_themes
from .themes import sync_themes
from .margin_lists import run_margin_lists
from .no_trade_days import run_no_trade_days
from .trading_halts import run_trading_halts
from .sources import TWSE_QUOTES_FIRST_DATE, set_minimum_host_interval
from .trading_calendar import run_trading_calendar

# Every backfill command keeps at least this between two requests to one
# official host (#692 decision D3: a bulk history backfill must not get the
# sources to block the daily).  The daily's intervals are unchanged.
BACKFILL_HOST_INTERVAL_SECONDS = 3.0


# daily exit codes, so Task Scheduler's "Last Run Result" shows an incomplete day.
DAILY_EXIT_CODES = {
    "success": 0,
    "skipped": 0,
    "non_trading_day": 0,
    "non_trading_unconfirmed": 0,
    "partial": 2,
}
# index-bars us-collect (#568) and adr-collect (#1792): a skip and a run that found D − 1 stored are no failure.
US_COLLECT_EXIT_CODES = {
    "success": 0,
    "already_complete": 0,
    "skipped": 0,
    "partial": 2,
}
# quarterly-statements season／pages (#1643): nothing to ask is no failure.
QUARTERLY_STATEMENTS_EXIT_CODES = {
    "success": 0,
    "already_complete": 0,
    "deferred": 0,
    "skipped": 0,
    "plan": 0,
    "partial": 2,
}
# index-bars futures-night (#1040): a closed day, a night already stored and a
# job's skip are no failure; a night not listed yet is partial.
FUTURES_NIGHT_EXIT_CODES = {
    "success": 0,
    "already_complete": 0,
    "non_trading_day": 0,
    "skipped": 0,
    "partial": 2,
}
# news-llm (and candidate-notes): the schedule wrapper logs this next to news's own
# exit code; any status other than these (failed, or one it does not know) is 1.
NEWS_LLM_EXIT_CODES = {
    "success": 0,
    "skipped": 0,
    "dry_run": 0,
    "no_data": 0,
    "partial": 2,
}


def parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


# Printed as a held command starts (#468 AC-6 decision 6646001167).
MAINTENANCE_HINT = (
    "{command}: 已開維護模式（作業持有，每分鐘心跳，結束時自動關閉）：排程的 daily 與 news"
    " 期間只記 skipped，看門狗與 monitor 照常。預估會跨過 21:30 時，請改在 23:30 後開始："
    "21:30 的 daily 會被跳過，要等維護模式解除才補跑。"
)


def maintenance_guarded(args: argparse.Namespace) -> str | None:
    """The name of a command that writes the database for long, as a daily does (#468).

    Backfills and backtests run holding maintenance mode (worker.job.MaintenanceHold;
    docs/ops/SCHEDULING.md 維護模式): the scheduled daily and news skip meanwhile.
    """

    if args.command in {"backfill", "backtest"}:
        return args.command
    if (
        args.command == "events"
        and args.events_command == "backfill"
        and not args.dry_run
    ):
        return "events backfill"
    if args.command == "events" and args.events_command == "reread":
        # Writes the research DB (#1277); refused elsewhere before the hold.
        return "events reread"
    if args.command == "fundamentals" and args.fundamentals_command == "backfill":
        return "fundamentals backfill"
    if (
        args.command == "fundamentals"
        and args.fundamentals_command == "xbrl-apply"
        and not args.dry_run
    ):
        # Writes the research DB; a research batch holding maintenance mode refuses it.
        return "fundamentals xbrl-apply"
    if (
        args.command == "fundamentals"
        and args.fundamentals_command == "xbrl-revenue"
        and not args.dry_run
    ):
        return "fundamentals xbrl-revenue"
    if (
        args.command == "fundamentals"
        and args.fundamentals_command == "statements-apply"
        and not args.dry_run
    ):
        return "fundamentals statements-apply"
    if (
        args.command == "fundamentals"
        and args.fundamentals_command == "xbrl-notes-apply"
        and not args.dry_run
    ):
        return "fundamentals xbrl-notes-apply"
    if (
        args.command == "fundamentals"
        and args.fundamentals_command == "foreign-deadlines"
        and args.apply
    ):
        return "fundamentals foreign-deadlines --apply"
    if (
        args.command == "filings"
        and args.filings_command == "write"
        and not args.dry_run
    ):
        return "filings write"
    if args.command == "revenue" and args.revenue_command == "backfill":
        return "revenue backfill"
    if args.command == "valuation" and args.valuation_command == "backfill":
        return "valuation backfill"
    if args.command == "sbl-daytrade" and args.sbl_daytrade_command == "backfill":
        return "sbl-daytrade backfill"
    if args.command == "trading-notices" and args.trading_notices_command == "backfill":
        return "trading-notices backfill"
    if args.command == "trade-count" and args.trade_count_command == "reread":
        # Writes the research DB (#1094); refused elsewhere before the hold.
        return "trade-count reread"
    if args.command == "insider" and args.insider_command == "backfill":
        return "insider backfill"
    if args.command == "decisions" and args.decisions_command == "backfill":
        # Writes the research DB (#1273); refused elsewhere before the hold.
        return "decisions backfill"
    if args.command == "reduction-terms" and args.reduction_terms_command == "backfill":
        # Writes the research DB (#1322); refused elsewhere before the hold.
        return "reduction-terms backfill"
    if (
        args.command == "management-changes"
        and args.management_changes_command == "backfill"
    ):
        # Writes the research DB (#1324); refused elsewhere before the hold.
        return "management-changes backfill"
    if (
        args.command == "securities-lending"
        and args.securities_lending_command == "trades-backfill"
    ):
        # Writes the research DB (#1328); refused elsewhere before the hold.
        return "securities-lending trades-backfill"
    if args.command == "taifex-daily" and args.taifex_daily_command in {
        "backfill",
        "large-traders",
    }:
        # Writes the research DB (#1333, #1336); refused elsewhere before the hold.
        return f"taifex-daily {args.taifex_daily_command}"
    if (
        args.command == "margin-ratio"
        and args.margin_ratio_command == "backfill"
        and not args.dry_run
    ):
        # Writes the research DB (#1374); refused elsewhere before the hold.
        return "margin-ratio backfill"
    if args.command == "fund-holdings" and args.fund_holdings_command in {
        "backfill",
        "reread",
    }:
        # Long writes (#1312): backfill on the research DB, reread on either.
        return f"fund-holdings {args.fund_holdings_command}"
    if args.command == "fund-flows" and args.fund_flows_command in {
        "backfill",
        "reread",
    }:
        # Writes the research DB (#1422); refused elsewhere before the hold.
        return f"fund-flows {args.fund_flows_command}"
    if args.command == "block-trades" and args.block_trades_command == "backfill":
        # Writes the research DB (#1436); refused elsewhere before the hold.
        return "block-trades backfill"
    if args.command == "warrants" and args.warrants_command == "backfill":
        # Writes the research DB (#1443); refused elsewhere before the hold.
        return "warrants backfill"
    if (
        args.command == "governance-evaluations"
        and args.governance_command == "backfill"
    ):
        # Writes the research DB (#1447); refused elsewhere before the hold.
        return "governance-evaluations backfill"
    if args.command == "research-slim" and not args.dry_run:
        # Deletes research DB rows (#1442); refused elsewhere before the hold.
        return "research-slim"
    if args.command == "io-tables" and args.io_tables_command == "backfill":
        # Writes the research DB (#1453); refused elsewhere before the hold.
        return "io-tables backfill"
    if (
        args.command == "occupation-survey"
        and args.occupation_survey_command == "backfill"
    ):
        # Writes the research DB (#1487); refused elsewhere before the hold.
        return "occupation-survey backfill"
    if args.command == "patent-gazette" and args.patent_gazette_command == "apply":
        # Writes the research DB (#1522); fetch and name-map write files only.
        return "patent-gazette apply"
    if (
        args.command == "finmind-insti"
        and args.finmind_insti_command == "apply"
        and not args.dry_run
    ):
        # Writes the research DB (#1755); plan reads it, fetch writes files only.
        return "finmind-insti apply"
    if args.command == "us-patents" and args.us_patents_command == "apply":
        # Writes the research DB (#1747); the others write or delete files only.
        return "us-patents apply"
    if (
        args.command == "trademark-gazette"
        and args.trademark_gazette_command == "apply"
    ):
        # Writes the research DB (#1748); fetch writes files only.
        return "trademark-gazette apply"
    if (
        args.command == "commodity-prices"
        and args.commodity_prices_command == "backfill"
    ):
        # Writes the research DB (#1559); refused elsewhere before the hold.
        return "commodity-prices backfill"
    if args.command == "industry-macro" and args.industry_macro_command == "apply":
        # Writes the research DB (#1776); fetch writes files only.
        return "industry-macro apply"
    if args.command == "revenue" and args.revenue_command == "transfers" and args.apply:
        return "revenue transfers --apply"
    if (
        args.command == "revenue"
        and args.revenue_command in {"company-classify", "company-backfill"}
        and not args.plan
    ):
        return f"revenue {args.revenue_command}"
    if args.command == "index-bars" and args.index_bars_command in {
        "backfill",
        "futures-history",
    }:
        return f"index-bars {args.index_bars_command}"
    if (
        args.command == "instruments"
        and args.instruments_command == "repair"
        and args.apply
    ):
        return "instruments repair --apply"
    if args.command == "chips" and args.chips_command == "short-balance" and args.apply:
        return "chips short-balance --apply"
    if args.command == "strategy-lists" and args.strategy_lists_command == "backfill":
        return "strategy-lists backfill"
    return None


# A command in DAILY_WINDOW_REFUSED does not start around the scheduled daily, so the
# maintenance mode it holds never makes a daily skip: from 21:15 to 23:30 Taipei, unless
# the evening's daily has opened it (tools/ops/daily_gate.py, #1838) and the command's
# estimate (STOCK_RUN_MINUTES) ends before 22:50.  Never opened for ``chips
# short-balance``: it stops between captures from 21:25 to 23:30 (chip_revisions).
# DAILY_WINDOW (minutes) is for that and for a daily_gate.py that cannot be loaded.
DAILY_WINDOW = (21 * 60 + 15, 23 * 60 + 30)
DAILY_WINDOW_FIXED = {"chips short-balance --apply"}
DAILY_WINDOW_REFUSED = {
    "chips short-balance --apply",
    "strategy-lists backfill",
    "fundamentals foreign-deadlines --apply",
    "research-slim",
}


def _daily_gate():
    """tools/ops/daily_gate.py, loaded once under its own name."""

    if "daily_gate" not in sys.modules:
        path = scheduled_job.ROOT / "tools" / "ops" / "daily_gate.py"
        spec = importlib.util.spec_from_file_location("daily_gate", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["daily_gate"] = module  # its dataclasses look their module up
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules["daily_gate"]
            raise
    return sys.modules["daily_gate"]


def daily_window_problem(command: str, moment: datetime | None = None) -> str | None:
    """Why COMMAND may not start at MOMENT (now) because of the daily, or None."""

    moment = moment or datetime.now(timezone.utc)
    if command not in DAILY_WINDOW_FIXED:
        try:
            return _daily_gate().start_problem(moment)
        except Exception:
            pass  # the fixed hours
    now = moment.astimezone(scheduled_job.TAIPEI)
    if DAILY_WINDOW[0] <= now.hour * 60 + now.minute < DAILY_WINDOW[1]:
        return f"Taipei time {now:%H:%M} is inside 21:15-23:30 (daily job)"
    return None


def _utc_naive_moment(value: str | None) -> datetime:
    """``--now`` (Taipei when it has no zone; now when absent) as UTC-naive."""

    taipei = scheduled_job.TAIPEI
    moment = datetime.now(taipei) if not value else datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=taipei)
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def main() -> None:
    parser = argparse.ArgumentParser(description="台股研究工具 Python worker")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="建立 SQLite 資料表")
    subparsers.add_parser("analyze", help="計算技術特徵與族群排名")
    evaluate_parser = subparsers.add_parser("evaluate", help="更新訊號追蹤狀態")
    evaluate_parser.add_argument(
        "--force",
        action="store_true",
        help="全量重算：不跳過已結算的訊號（修正追蹤程式或回補後用，#841）",
    )
    daily_parser = subparsers.add_parser("daily", help="執行 collect/analyze/evaluate")
    daily_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD；未指定使用最近工作日"
    )
    daily_parser.add_argument("--months-back", type=int, choices=range(4), default=0)
    daily_parser.add_argument(
        "--trigger",
        default="manual",
        choices=("manual", "scheduler", "simulation"),
        help="記錄在 schedule_runs 的觸發來源",
    )
    daily_parser.add_argument(
        "--force", action="store_true", help="目標日已完成仍重跑各步驟（資料仍不改寫）"
    )
    daily_parser.add_argument(
        "--catchup-sessions",
        type=int,
        default=None,
        help="先補抓目標日前最近 N 個缺 collect 的官方交易日（預設 5；0 不補）",
    )
    daily_parser.add_argument(
        "--skip-reason",
        choices=sorted(PREFLIGHT_SKIP_REASONS | {LOCK_SKIP_REASON}),
        help="job 起跑前檢查未通過或另一個 daily job 持有鎖：只記一列 skipped，不執行任何步驟",
    )
    job_parser = subparsers.add_parser(
        "job",
        help="排程工作：鎖、起跑前檢查、逾時與日誌後執行 daily 或 news（＋news-llm）",
    )
    scheduled_job.add_arguments(job_parser)
    serve_parser = subparsers.add_parser(
        "serve",
        help="scheduler 容器的常駐排程：定時執行 job daily、job news 與看門狗（取代工作排程器）",
    )
    scheduler.add_arguments(serve_parser)
    notify_parser = subparsers.add_parser(
        "notify",
        help="每日 Telegram 通知（#728）：今日名單與隔夜美股；--dry-run 只印出、--send 送出",
    )
    daily_notify.add_arguments(notify_parser)
    perf_rollup_parser = subparsers.add_parser(
        "perf-rollup",
        help="效能趨勢（#1668）：把 API 計時檔彙總進 perf_rollups，刪 14 天前的計時檔",
    )
    perf_rollup_job.add_arguments(perf_rollup_parser)
    preopen_parser = subparsers.add_parser(
        "preopen",
        help="開盤前檢查（#755）：今日名單每檔在名單產生之後才收到的新聞與 AI 判讀，存進 preopen_news_checks",
    )
    preopen_check.add_arguments(preopen_parser)
    premarket_parser = subparsers.add_parser(
        "premarket-ai",
        help="早盤 AI 判讀（#1041）：截止 08:15 的輸入快照、LLM CLI（sonnet）、核對，存進 premarket_ai_readings",
    )
    premarket_job.add_arguments(premarket_parser)
    ai_list_parser = subparsers.add_parser(
        "ai-list",
        help="AI 名單（#1145）：截止 08:15 的輸入快照加價位事實、LLM CLI（sonnet）從候選池挑名單、核對價位，存進 ai_list_readings／ai_list_picks",
    )
    ai_list_job.add_arguments(ai_list_parser)
    ai_short_parser = subparsers.add_parser(
        "ai-short",
        help="AI 短線名單（#1231）：截止 08:15 的快照、短線池每檔的價量籌碼與價位事實、LLM CLI（sonnet）挑最多 5 檔、核對價位，存進 ai_list_readings／ai_list_picks（list_kind=short）",
    )
    ai_short_job.add_arguments(ai_short_parser)
    intraday_parser = subparsers.add_parser(
        "intraday",
        help="盤中即時通知（#801）：今日名單與我的追蹤觸及規則價位時傳 Telegram（富果行情）；--dry-run 不送、--send 送出",
    )
    intraday_alerts.add_arguments(intraday_parser)
    maintenance_parser = subparsers.add_parser(
        "maintenance",
        help="維護模式（#468）：開啟時排程的 daily 與 news 只記 skipped，看門狗與 monitor 照常",
    )
    maintenance_parser.add_argument("action", choices=("on", "off", "status"))
    maintenance_parser.add_argument(
        "--reason", help="開啟或關閉的原因（on、off 必填），記在 logs/maintenance.log"
    )
    maintenance_parser.add_argument(
        "--data-dir", help="資料目錄；預設 STOCK_DATA_DIR（scheduler 容器是 /data）"
    )
    maintenance_parser.add_argument(
        "--only-manual",
        action="store_true",
        help="只給 off：只關手動開的（沒有心跳）；作業持有的不動（deploy.sh 用）",
    )
    runs_parser = subparsers.add_parser(
        "schedule-runs", help="列出 daily 排程 run 記錄與各步驟"
    )
    runs_parser.add_argument("--date", dest="run_date", help="只列此目標日 YYYY-MM-DD")
    runs_parser.add_argument("--limit", type=int, default=20)
    collect_parser = subparsers.add_parser(
        "collect", help="official TWSE/TPEx collection only"
    )
    collect_parser.add_argument("--date", dest="run_date")
    collect_parser.add_argument("--months-back", type=int, choices=range(4), default=0)
    backfill_parser = subparsers.add_parser(
        "backfill",
        help="official date-level backfill with resumable scope; long ranges run in 93-day windows",
    )
    backfill_parser.add_argument("--start-date", required=True)
    backfill_parser.add_argument("--end-date", required=True)
    backfill_parser.add_argument(
        "--scope", choices=sorted(BACKFILL_SCOPES), default="market"
    )
    backfill_parser.add_argument(
        "--force", action="store_true", help="重新擷取已完成日期"
    )
    backfill_parser.add_argument(
        "--skip-news-list",
        action="store_true",
        help="結束時不更新新聞頁的清單（維持過期，頁面內容仍正確）；給一段接一段的歷史回補用",
    )
    summary_parser = subparsers.add_parser(
        "market-summary",
        help="以已存的 TWSE MI_INDEX raw 回補大盤概況（不發網路請求；TPEx 無歷史不回補）",
    )
    summary_parser.add_argument("--from", dest="start_date", required=True)
    summary_parser.add_argument("--to", dest="end_date", required=True)
    summary_parser.add_argument(
        "--force", action="store_true", help="與已存值不同時改寫並改指向這份 raw"
    )
    backtest_parser = subparsers.add_parser(
        "backtest", help="replay canonical rules on an as-of date range"
    )
    backtest_parser.add_argument("--start-date", required=True)
    backtest_parser.add_argument("--end-date", required=True)
    indicators_parser = subparsers.add_parser(
        "indicators", help="以保存日線計算技術指標（預設只寫最新未算日）"
    )
    indicators_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD；未指定使用 DB 最新日線日"
    )
    indicators_parser.add_argument(
        "--rebuild", action="store_true", help="重算並改寫全部歷史"
    )
    candidates_parser = subparsers.add_parser(
        "candidates",
        help="以目前評分版本產生每日候選清單（同日同版本重跑冪等），接著補同一天還沒完成的 AI 說明",
    )
    candidates_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD；未指定使用最新訊號日"
    )
    candidates_parser.add_argument(
        "--skip-notes",
        action="store_true",
        help="只產生候選，不接著跑 candidate-notes（之後可手動補）",
    )
    plans_parser = subparsers.add_parser(
        "track-plans",
        help="更新使用者追蹤計畫的模擬觸發與結果（daily 的 plan_tracking 步驟；同日重跑冪等）",
    )
    plans_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD 目標交易日；未指定使用 DB 最新日線日",
    )
    score_parser = subparsers.add_parser(
        "premarket-score",
        help="早盤 AI 判讀對答案（#1043，daily 的 premarket_score 步驟）：到 --date 為止已到期、還沒寫的 horizon 寫進 premarket_ai_scores；同日重跑不重複寫",
    )
    score_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD 目標交易日（不讀之後的日 K）；未指定使用 DB 最新日線日",
    )
    score_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只算、印出各列的 outcome，不寫 DB",
    )
    report_parser = subparsers.add_parser(
        "premarket-score-report",
        help="早盤 AI 判讀對答案的月報（#1043）：累積到該月底的數字，markdown，不寫 DB",
    )
    report_parser.add_argument("--month", required=True, help="YYYY-MM")
    report_parser.add_argument("--out", help="寫到這個檔；未指定印到 stdout")
    ai_score_parser = subparsers.add_parser(
        "ai-list-score",
        help="AI 名單對答案 ai_list_score_v1（#1147，daily 的 ai_list_score 步驟）：到 --date 為止已到期、還沒寫的 horizon 寫進 ai_list_scores；同日重跑不重複寫",
    )
    ai_score_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD 目標交易日（不讀之後的日 K）；未指定使用 DB 最新日線日",
    )
    ai_score_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只算、印出各列的 outcome，不寫 DB",
    )
    short_score_parser = subparsers.add_parser(
        "ai-short-score",
        help="AI 短線名單對答案 ai_short_score_v1（#1233，daily 的 ai_short_score 步驟）：到 --date 為止已到期、還沒寫的 horizon 寫進 ai_list_scores；同日重跑不重複寫",
    )
    short_score_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD 目標交易日（不讀之後的日 K）；未指定使用 DB 最新日線日",
    )
    short_score_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只算、印出各列的 outcome，不寫 DB",
    )
    open_check_parser = subparsers.add_parser(
        "ai-list-open-check",
        help="AI 名單開盤後檢查（#1148，daily 的 ai_list_open_check 步驟）：用 --date 那天的官方日 K 判頁面顯示的短線、持有兩份名單的「今日不適用」（#1234），寫進 ai_list_open_checks；已存的不重寫",
    )
    open_check_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD 檢查的交易日；未指定使用 DB 最新日線日",
    )
    open_check_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只算、印出各檔的結果，不寫 DB",
    )
    ai_report_parser = subparsers.add_parser(
        "ai-list-score-report",
        help="AI 名單對答案的月報（#1147）：依判讀方式分組，累積到該月底與當月，markdown，不寫 DB",
    )
    ai_report_parser.add_argument("--month", required=True, help="YYYY-MM")
    ai_report_parser.add_argument("--out", help="寫到這個檔；未指定印到 stdout")
    levels_parser = subparsers.add_parser(
        "strategy-levels",
        help="計算訊號的條件價位 STRATEGY_LEVELS_VERSION（daily 的 strategy_levels 步驟；同日重跑冪等）",
    )
    levels_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD 訊號日；未指定使用最新訊號日"
    )
    heat_parser = subparsers.add_parser(
        "theme-heat",
        help="計算題材熱度 theme_heat_v1（daily 的 theme_heat 步驟；逐日重算，同日重跑改寫，#1017）",
    )
    heat_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD 交易日；只算這一天"
    )
    heat_parser.add_argument(
        "--since", help="YYYY-MM-DD 起日；與 --until 一起逐個交易日重算"
    )
    heat_parser.add_argument("--until", help="YYYY-MM-DD 迄日；未指定為 --since 當天")
    heat_parser.add_argument(
        "--weekly",
        action="store_true",
        help="輸出每週最後一個交易日的排名（題材 id 與熱度）",
    )
    workbench_parser = subparsers.add_parser(
        "workbench-flow",
        help="存選股工作台族群資金流（版本見 app.group_flow.WORKBENCH_VERSION；daily 的 workbench_flow 步驟；同日重跑改寫，#1717）",
    )
    workbench_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD；存這天當天或之前最後一個交易日",
    )
    workbench_parser.add_argument(
        "--since", help="YYYY-MM-DD 起日；逐個交易日存到 --until"
    )
    workbench_parser.add_argument("--until", help="YYYY-MM-DD 迄日；未指定為最新交易日")
    snapshot_parser = subparsers.add_parser(
        "rank-snapshot",
        help="存族群榜與題材榜當晚的名次，下一個交易日 09:00 起不再改（daily 的 rank_snapshot 步驟，#1848）",
    )
    snapshot_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD 交易日；過了截止不寫"
    )
    snapshot_parser.add_argument(
        "--backfill",
        action="store_true",
        help="列出這張表之前的日子、依據與前 5 名；不寫",
    )
    snapshot_parser.add_argument(
        "--apply",
        action="store_true",
        help="搭配 --backfill：寫入有依據的日子（寫入後不能改也不能刪）",
    )
    lists_parser = subparsers.add_parser(
        "strategy-lists", help="策略名單（接近年高前 20、盈餘殖利率前 20；#1014）"
    )
    lists_subparsers = lists_parser.add_subparsers(
        dest="strategy_lists_command", required=True
    )
    lists_backfill_parser = lists_subparsers.add_parser(
        "backfill",
        help="逐日回補最近 N 個交易日的名單（「近 60 日入選過」，#1021）；已存的日子不重寫",
    )
    lists_backfill_parser.add_argument(
        "--strategy",
        choices=("h2", "x4", "all"),
        default="all",
        help="h2、x4 或 all（預設，依序 h2、x4）",
    )
    lists_backfill_parser.add_argument(
        "--sessions", type=int, default=60, help="交易日數（預設 60）"
    )
    lists_backfill_parser.add_argument(
        "--until", help="YYYY-MM-DD 最後一個交易日；未指定使用 DB 最新的 stock 日線日"
    )
    lists_backfill_parser.add_argument(
        "--force", action="store_true", help="已存的日子也重算改寫"
    )
    discovery_parser = subparsers.add_parser(
        "theme-discovery",
        help="量價共振分群與候選題材（daily 的 theme_discovery 步驟；同日重跑改寫分群，#1018）",
    )
    discovery_parser.add_argument(
        "--date", dest="run_date", required=True, help="YYYY-MM-DD 交易日"
    )
    discovery_parser.add_argument(
        "--no-ai",
        action="store_true",
        help="只重算並存分群，不呼叫 LLM CLI、不寫候選題材（重放用）",
    )
    for pool_command, pool_help in (
        (
            "candidate-pool",
            "候選池（版本見 docs/spec/candidate_pool.md；daily 的 candidate_pool 步驟與 preopen 的早上那輪；寫了不改，#1020、#1222）",
        ),
        (
            "short-pool",
            "短線池（版本見 docs/spec/short_pool.md；daily 的 short_pool 步驟與 preopen 的早上那輪；寫了不改，#1229）",
        ),
    ):
        pool_parser = subparsers.add_parser(pool_command, help=pool_help)
        pool_parser.add_argument(
            "--date",
            dest="run_date",
            required=True,
            help="YYYY-MM-DD 交易日（晚上那輪的資料日）",
        )
        pool_parser.add_argument(
            "--phase",
            choices=("evening", "morning"),
            default="evening",
            help="evening（預設）或 morning（只補晚上之後收進來的新聞點到的股票）",
        )
        pool_parser.add_argument(
            "--now",
            help=(
                "morning 的檢查時刻：ISO 8601，沒有時區時為台北時間；預設現在。"
                "窗口收到這個時刻為止的新聞，晚於下一個交易日開盤就含開盤後的新聞，"
                "寫了不改：不要拿它補過去的日期"
            ),
        )
        pool_parser.add_argument(
            "--dry-run", action="store_true", help="只計算並印出結果，不寫 DB"
        )
    tiers_parser = subparsers.add_parser(
        "action-tiers",
        help="預算首頁與行動頁的 action tier 日資料（daily 的 action_tiers 步驟；同日重跑改寫，#476）",
    )
    tiers_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD 交易日；未指定使用頁面的最新官方日"
    )
    subparsers.add_parser(
        "news-project",
        help="把全部官方事件投影成新聞並記下指紋（部署改投影規則的版本後跑一次，#476）",
    )
    margin_lists_parser = subparsers.add_parser(
        "margin-lists",
        help="從已存的官方融資融券餘額 raw 回補融資標的清單 margin_lists（collect 會寫當日；不發網路，內容沒變不改寫）",
    )
    margin_lists_parser.add_argument("--start", help="YYYY-MM-DD；未指定為最早的 raw")
    margin_lists_parser.add_argument("--end", help="YYYY-MM-DD；未指定為最新的 raw")
    no_trade_parser = subparsers.add_parser(
        "no-trade-days",
        help="從已存的官方每日行情 raw 回補官方無成交日 no_trade_days（collect 會寫當日；不發網路，內容沒變不改寫）",
    )
    no_trade_parser.add_argument("--start", help="YYYY-MM-DD；未指定為最早的 raw")
    no_trade_parser.add_argument("--end", help="YYYY-MM-DD；未指定為最新的 raw")
    halts_parser = subparsers.add_parser(
        "trading-halts",
        help="抓 TWSE TWTAUU、TPEx revivt 的減資停止買賣與 TWSE TWTB8U、TPEx pvChgRslt 的面額變更停止買賣存入 trading_halts（collect 會抓當日前 10 天到後 60 天恢復的；每個交易所、每張表 1 個請求，內容沒變不改寫）",
    )
    halts_parser.add_argument(
        "--start", required=True, help="YYYY-MM-DD，恢復買賣日的起日"
    )
    halts_parser.add_argument("--end", help="YYYY-MM-DD；未指定為今天後 60 天")
    halts_parser.add_argument(
        "--reason",
        dest="reasons",
        action="append",
        choices=["capital_reduction", "par_value_change"],
        help="只抓這種停止買賣的表，可重複；未指定為兩種都抓（#1349）",
    )
    calendar_parser = subparsers.add_parser(
        "trading-calendar",
        help="抓 TWSE 官方休市表存入 trading_calendar_days（daily 的 trading_calendar 步驟；預設今年與明年，內容沒變不改寫）",
    )
    calendar_parser.add_argument(
        "--year",
        dest="years",
        type=int,
        action="append",
        help="西元年度，可重複；未指定為今年與明年",
    )
    notes_parser = subparsers.add_parser(
        "candidate-notes",
        help="以 LLM CLI 為每日候選產生 AI 進出點說明（同日同提示版本已完成者不重算）",
    )
    notes_parser.add_argument(
        "--date", dest="run_date", help="YYYY-MM-DD 候選交易日；未指定使用最新一次候選"
    )
    notes_parser.add_argument(
        "--limit",
        type=int,
        help="本次最多說明幾檔（名次在前、尚未完成者優先）；未指定為全部",
    )
    notes_parser.add_argument(
        "--dry-run", action="store_true", help="只列出會送出的批次，不呼叫、不寫 DB"
    )
    themes_parser = subparsers.add_parser("themes", help="題材表")
    themes_subparsers = themes_parser.add_subparsers(
        dest="themes_command", required=True
    )
    themes_sync_parser = themes_subparsers.add_parser(
        "sync", help="驗證題材表並寫入族群與成員期間（重跑冪等）"
    )
    themes_sync_parser.add_argument(
        "--file", help="題材表 JSON；未指定使用 backend/data/themes/themes_v1.json"
    )
    themes_verify_parser = themes_subparsers.add_parser(
        "verify",
        help="抓證據頁核對成員：quote 逐字在頁面上、quote 含題材詞、代號是股票（不寫 DB）",
    )
    themes_verify_parser.add_argument(
        "--file", help="題材表 JSON；未指定使用 backend/data/themes/themes_v1.json"
    )
    themes_verify_parser.add_argument(
        "--theme",
        action="append",
        dest="theme_ids",
        help="只核對這個題材 id（可重複）；未指定為全部",
    )
    themes_verify_parser.add_argument(
        "--since", help="只核對生效日在這天（YYYY-MM-DD）以後的成員"
    )
    themes_verify_parser.add_argument(
        "--pages-dir", help="讀已存的證據頁目錄（含 index.json），不連網"
    )
    themes_verify_parser.add_argument(
        "--save-dir", help="把抓到的證據頁與 index.json 存到這個目錄"
    )
    industry_parser = subparsers.add_parser("industry", help="官方產業群組")
    industry_subparsers = industry_parser.add_subparsers(
        dest="industry_command", required=True
    )
    industry_repair_parser = industry_subparsers.add_parser(
        "repair",
        help="依已保存的公司基本資料 raw 把產業成員搬到正確群組（預設 dry-run，重跑冪等）",
    )
    industry_repair_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    industry_repair_parser.add_argument(
        "--rescore-days",
        type=int,
        default=0,
        help="--apply 後重算最近 N 個交易日的族群分數",
    )
    actions_parser = subparsers.add_parser(
        "corporate-actions", help="除權息：官方計算結果表回補與因子核對（#386）"
    )
    actions_subparsers = actions_parser.add_subparsers(
        dest="actions_command", required=True
    )
    actions_sync_parser = actions_subparsers.add_parser(
        "sync",
        help="以 TWSE TWT49U／TPEx exDailyQ 回補區間內的除權息事件（預設 dry-run，重跑冪等）",
    )
    actions_sync_parser.add_argument("--start-date", required=True)
    actions_sync_parser.add_argument("--end-date", required=True)
    actions_sync_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    actions_check_parser = actions_subparsers.add_parser(
        "check", help="列出欄位算出的因子與官方減除股利參考價比不符的列（不寫 DB）"
    )
    actions_check_parser.add_argument("--start-date")
    actions_check_parser.add_argument("--end-date")
    actions_reprice_parser = actions_subparsers.add_parser(
        "reprice",
        help="列出因子改由官方除權息參考價決定的列（#394；預設 dry-run，--apply 只記一筆 run 給 rebuild 用）",
    )
    actions_reprice_parser.add_argument(
        "--apply", action="store_true", help="記錄 reprice run；不改 corporate_actions"
    )
    actions_reductions_parser = actions_subparsers.add_parser(
        "reductions",
        help="把 trading_halts 的減資與面額變更官方參考價寫成 capital_reduction／par_value_change 因子（#1347、#1357；collect 每天跑；預設 dry-run，研究 DB 拒絕，重跑冪等）",
    )
    actions_reductions_parser.add_argument(
        "--as-of", help="YYYY-MM-DD，判斷「已恢復買賣仍無參考價」的日子；未指定為今天"
    )
    actions_reductions_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；有變動時記一筆 run 給 rebuild 用"
    )
    actions_rebuild_parser = actions_subparsers.add_parser(
        "rebuild",
        help="依 sync／reprice／reductions run 改到的標的重算指標、特徵與最早改動日起的族群分數（不重算訊號；重跑冪等）",
    )
    actions_rebuild_parser.add_argument("--run-id", type=int, required=True)
    actions_rebuild_parser.add_argument(
        "--group-scores-from",
        help="接續在族群分數中途停下的 rebuild：跳過指標與特徵，只重算此日起的族群分數",
    )
    events_parser = subparsers.add_parser(
        "events", help="官方重大訊息：MOPS t05st02 依日期查詢（#464）"
    )
    events_subparsers = events_parser.add_subparsers(
        dest="events_command", required=True
    )
    events_backfill_parser = events_subparsers.add_parser(
        "backfill",
        help="逐日查詢區間內每個日曆日的重大訊息清單，寫入事件與已核實查詢日（每請求間隔 3 秒，重跑冪等）",
    )
    events_backfill_parser.add_argument("--start-date", required=True)
    events_backfill_parser.add_argument("--end-date", required=True)
    events_backfill_parser.add_argument(
        "--only-missing",
        action="store_true",
        help="只查還沒核實的日子：已是 verified／empty 的日子不送請求，partial 與沒有紀錄的"
        "日子才查；120 天上限改算要查的日數（#1365）",
    )
    events_backfill_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="不送請求、不寫 DB、不持有維護模式：列出要查的日子依年、星期幾的計數與每批"
        "（最多 120 天）的起迄；不受 120 天上限（#1365）",
    )
    events_reread_parser = events_subparsers.add_parser(
        "reread",
        help="研究 DB：逐查詢日重讀已存的 t05st02 raw，把下市股（pub）、轉板股舊段與 collect "
        "沒寫的重大訊息依代號＋日線範圍寫進 events（0 個請求；已有的不動，重跑列數不變，#1277）",
    )
    events_reread_parser.add_argument(
        "--start-date", required=True, help="查詢日 YYYY-MM-DD"
    )
    events_reread_parser.add_argument(
        "--end-date", required=True, help="查詢日 YYYY-MM-DD"
    )
    events_reread_parser.add_argument(
        "--reapply",
        action="store_true",
        help="已成功的查詢日也重讀（標的或日線變動後；已有的列不動）",
    )
    events_reread_parser.add_argument(
        "--fallback-raw-dir",
        help="本 volume 沒有的 raw 檔改從這裡讀（唯讀掛的正式 volume，例如 /prod/raw）",
    )
    fundamentals_parser = subparsers.add_parser(
        "fundamentals", help="季度 EPS 與營收：MOPS t163sb04 彙總報表（#529）"
    )
    fundamentals_subparsers = fundamentals_parser.add_subparsers(
        dest="fundamentals_command", required=True
    )
    fundamentals_backfill_parser = fundamentals_subparsers.add_parser(
        "backfill",
        help="上市、上櫃各季 1 個請求（間隔 3 秒），回補近 N 季的累計營收與基本 EPS，重跑冪等",
    )
    fundamentals_backfill_parser.add_argument(
        "--quarters", type=int, default=FUNDAMENTAL_DEFAULT_QUARTERS
    )
    fundamentals_backfill_parser.add_argument(
        "--end-quarter", help="YYYYQn；預設是最近一個已結束的季度"
    )
    xbrl_fetch_parser = fundamentals_subparsers.add_parser(
        "xbrl-fetch",
        help="下載 MOPS 季度 XBRL 整包到目錄（一季 1 個請求（截斷時整包重抓，最多 3 個）、間隔 5 秒、不碰 DB；已有的不重抓，#781）",
    )
    xbrl_apply_parser = fundamentals_subparsers.add_parser(
        "xbrl-apply",
        help="把目錄裡的季度 XBRL 整包寫進下市、轉板標的缺的季報 EPS（先和 t163sb04 核對，不同就停；重跑冪等，#781）",
    )
    xbrl_revenue_parser = fundamentals_subparsers.add_parser(
        "xbrl-revenue",
        help="從目錄裡的季度 XBRL 整包補下市、轉板標的整包季報列（mops_tifrs_zip）空著的營收（先和 t163sb04 營收核對，不同就停；只填空欄、不新增列；0 個請求、只在研究 DB；重跑冪等，#1647）",
    )
    statements_check_parser = fundamentals_subparsers.add_parser(
        "statements-check-fetch",
        help="下載核對用的 MOPS t163sb05 資產負債表彙總頁（一季一個市場 1 個請求、間隔 5 秒，存進 DIR/t163sb05，不碰 DB；已有的不重抓，#1083）",
    )
    statements_apply_parser = fundamentals_subparsers.add_parser(
        "statements-apply",
        help="把目錄裡的季度 XBRL 整包寫進 quarterly_statements（先和 t163sb04、t163sb05 核對，不同就停；只在研究 DB；重跑冪等，#1083）",
    )
    notes_apply_parser = fundamentals_subparsers.add_parser(
        "xbrl-notes-apply",
        help="把目錄裡的季度 XBRL 整包寫進 xbrl_investees、xbrl_mainland_investees、xbrl_text_blocks（轉投資、赴大陸投資、13 個文字段的 sha256 與字數；0 個請求、只在研究 DB；重跑冪等，#1466）",
    )
    notes_apply_parser.add_argument(
        "--only-q4", action="store_true", help="只讀第四季（年報）"
    )
    notes_apply_parser.add_argument(
        "--dry-run", action="store_true", help="不寫入，只印每季的計數"
    )
    for xbrl_parser in (
        xbrl_fetch_parser,
        xbrl_apply_parser,
        xbrl_revenue_parser,
        statements_check_parser,
        statements_apply_parser,
        notes_apply_parser,
    ):
        xbrl_parser.add_argument("--start", required=True, help="YYYYQn，最早 2013Q1")
        xbrl_parser.add_argument("--end", required=True, help="YYYYQn")
        xbrl_parser.add_argument(
            "--dir", required=True, help="整包與 manifest.json 的目錄"
        )
    for apply_parser in (xbrl_apply_parser, statements_apply_parser):
        apply_parser.add_argument(
            "--dry-run", action="store_true", help="不寫入，只印每季的計數"
        )
        apply_parser.add_argument(
            "--exclude-file",
            help="JSON 陣列：不寫入的 instrument id（代號重用的舊公司）",
        )
    xbrl_revenue_parser.add_argument(
        "--dry-run", action="store_true", help="不寫入，只印每季的核對與計數"
    )
    foreign_deadlines_parser = fundamentals_subparsers.add_parser(
        "foreign-deadlines",
        help="把已存的外國發行人 2021 年起 Q2 列的可得日改成它們的法定期限 8/31（只動 statutory_deadline 的列，0 個請求，重跑冪等，#1101）",
    )
    foreign_deadlines_parser.add_argument(
        "--apply", action="store_true", help="寫入；不加只印要改的列"
    )
    valuation_parser = subparsers.add_parser(
        "valuation",
        help="研究 DB 的股價淨值比、發行股數、外資持股、富櫃50 成分股與臺灣50／中型100 成分股調整（#1075、#1121、#1134、#1149）：TWSE BWIBBU_d／MI_QFIIS、TPEx peQryDate／insti/qfii／indexInfo/r50、已存的上櫃行情表、TIP 技術通知",
    )
    valuation_subparsers = valuation_parser.add_subparsers(
        dest="valuation_command", required=True
    )
    valuation_backfill_parser = valuation_subparsers.add_parser(
        "backfill",
        help="逐交易日回補（每 host 間隔 3.5 秒、台北 21:15～23:30 等待；已成功的日子不再請求，重跑冪等）；只在研究 DB 跑",
    )
    valuation_backfill_parser.add_argument("--start", required=True, help="YYYY-MM-DD")
    valuation_backfill_parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    valuation_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=sorted(VALUATION_FEEDS),
        help="只跑這個 feed（可重複）；預設七個逐交易日的 feed 都跑（twse-foreign 讀 twse-shares 存的 raw，不送請求），tip-notices（TIP 技術通知）只在指名時跑",
    )
    valuation_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：有已存 raw 的日子（成功的，或回應讀不懂而失敗的）改讀 raw 重寫（沒有差異時 changed 0）",
    )
    valuation_backfill_parser.add_argument(
        "--fallback-raw-dir",
        help="raw 檔不在本 volume 時，到這個目錄找同一個相對路徑（正式 volume 的 raw，唯讀掛載）",
    )
    sbl_daytrade_parser = subparsers.add_parser(
        "sbl-daytrade",
        help="研究 DB 的借券賣出與當沖（#1089）：TWSE TWT93U／TWTB4U、TPEx margin/sbl／intraday/stat",
    )
    sbl_daytrade_subparsers = sbl_daytrade_parser.add_subparsers(
        dest="sbl_daytrade_command", required=True
    )
    sbl_daytrade_backfill_parser = sbl_daytrade_subparsers.add_parser(
        "backfill",
        help="逐交易日回補（每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待；已成功的日子不再請求，重跑冪等）；只在研究 DB 跑",
    )
    sbl_daytrade_backfill_parser.add_argument(
        "--start", required=True, help="YYYY-MM-DD"
    )
    sbl_daytrade_backfill_parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    sbl_daytrade_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=sorted(SBL_DAYTRADE_FEEDS),
        help="只跑這個 feed（可重複）；預設四個都跑",
    )
    sbl_daytrade_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="已成功的日子不請求，改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    notices_parser = subparsers.add_parser(
        "trading-notices",
        help="研究 DB 的注意股票與處置股票（#1090）：TWSE announcement/notice、punish，TPEx bulletin/attention、disposal",
    )
    notices_subparsers = notices_parser.add_subparsers(
        dest="trading_notices_command", required=True
    )
    notices_backfill_parser = notices_subparsers.add_parser(
        "backfill",
        help="逐月回補（每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待；已成功的月份不再請求，重跑冪等）；只在研究 DB 跑",
    )
    notices_backfill_parser.add_argument(
        "--start-month", help="YYYY-MM；預設各 feed 的最早可得月份"
    )
    notices_backfill_parser.add_argument(
        "--end-month", help="YYYY-MM；預設最新的完整月份（台北），不能更晚"
    )
    notices_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=sorted(TRADING_NOTICE_FEEDS),
        help="只跑這個 feed（可重複）；預設四個都跑",
    )
    notices_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次照已完成的月份接續）",
    )
    notices_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="已成功的月份不請求，改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    filings_parser = subparsers.add_parser(
        "filings",
        help="研究 DB：季報的實際上傳時間（TWSE 電子書 t57sb01，#1100）",
    )
    filings_subparsers = filings_parser.add_subparsers(
        dest="filings_command", required=True
    )
    filings_plan_parser = filings_subparsers.add_parser(
        "plan",
        help="從研究 DB 列出 2013 年起有季報的代號 × 年，寫進目錄的 targets.json（只讀 DB）",
    )
    filings_fetch_parser = filings_subparsers.add_parser(
        "fetch",
        help="照 targets.json 抓 t57sb01（間隔 6 秒、避開時段、連續 3 次失敗就停；不碰 DB；已存的不重抓）",
    )
    filings_fetch_parser.add_argument(
        "--max-requests", type=int, help="這次最多發幾個請求，之後重跑續抓"
    )
    filings_write_parser = filings_subparsers.add_parser(
        "write",
        help="把目錄裡已存的頁寫進 financial_report_filings（研究 DB、維護模式；不發請求；重跑冪等）",
    )
    filings_write_parser.add_argument(
        "--dry-run", action="store_true", help="不寫入，只印計數與清單"
    )
    filings_write_parser.add_argument(
        "--accept-names",
        help="JSON 陣列：人工核過的名稱不符（symbol、page_name、db_name、reason）",
    )
    for filings_dir_parser in (
        filings_plan_parser,
        filings_fetch_parser,
        filings_write_parser,
    ):
        filings_dir_parser.add_argument(
            "--dir", required=True, help="targets.json、manifest.json 與 raw/ 的目錄"
        )
    filings_subparsers.add_parser(
        "coverage",
        help="依年份 × 標的狀態列有季報的季與有實際申報日的季（只讀 DB）",
    )
    insider_parser = subparsers.add_parser(
        "insider",
        help="研究 DB 的內部人持股、設質月報與轉讓事前申報（#1133）、董監持股不足月報（#1330）：siis IRB110／IRB130／IRB100／IRB210、MOPS t56sb21",
    )
    insider_subparsers = insider_parser.add_subparsers(
        dest="insider_command", required=True
    )
    insider_backfill_parser = insider_subparsers.add_parser(
        "backfill",
        help="月報與轉讓申報都逐市場逐月回補（每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待；已成功的不再請求，重跑冪等）；只在研究 DB 跑",
    )
    insider_backfill_parser.add_argument("--start", required=True, help="YYYY-MM")
    insider_backfill_parser.add_argument("--end", required=True, help="YYYY-MM")
    insider_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=sorted(INSIDER_FEEDS),
        help="只跑這個 feed（可重複）；預設五個都跑",
    )
    insider_backfill_parser.add_argument(
        "--market",
        action="append",
        choices=sorted(INSIDER_MARKETS),
        help="只跑這個市場（可重複）；預設 sii、otc 都跑",
    )
    insider_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：有已存 raw 的單位改讀 raw 重寫（沒有差異時 changed 0）",
    )
    terms_parser = subparsers.add_parser(
        "reduction-terms",
        help="研究 DB 的減資條件（#1322）：每仟股換發新股、每股退還、現金股利與現增欄",
    )
    terms_subparsers = terms_parser.add_subparsers(
        dest="reduction_terms_command", required=True
    )
    terms_backfill_parser = terms_subparsers.add_parser(
        "backfill",
        help="trading_halts 每一列減資停止買賣（twse_twtauu、tpex_revivt；面額變更的列不讀，#1349）寫一列 capital_reduction_terms：上市逐列問 TWSE TWTAVUDetail"
        "（每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待），"
        "上櫃讀已存的 revivt 詳細資料（0 個請求）；已存的明細不重抓，重跑冪等；只在研究 DB 跑",
    )
    terms_backfill_parser.add_argument(
        "--start", help="恢復買賣日 YYYY-MM-DD；未指定為最早一列"
    )
    terms_backfill_parser.add_argument(
        "--end", help="恢復買賣日 YYYY-MM-DD；未指定為最後一列"
    )
    terms_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="已抓過的上市列也改讀已存的 raw 重寫（0 個請求；沒有差異時 changed 0）",
    )
    terms_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做）",
    )
    management_parser = subparsers.add_parser(
        "management-changes",
        help="研究 DB 的經理人異動（#1324）：重大訊息主旨分類（management_change_v2，#1355）",
    )
    management_subparsers = management_parser.add_subparsers(
        dest="management_changes_command", required=True
    )
    management_backfill_parser = management_subparsers.add_parser(
        "backfill",
        help="讀研究 DB events 的 MOPS 重大訊息主旨，一則公告一個職稱寫一列 "
        "management_changes（0 個請求、events 不改；重跑冪等）；只在研究 DB 跑",
    )
    management_backfill_parser.add_argument(
        "--start", help="發言日期 YYYY-MM-DD；未指定為 2004-02-01（不可更早）"
    )
    management_backfill_parser.add_argument(
        "--end", help="發言日期 YYYY-MM-DD；未指定為 events 重大訊息的最後一天"
    )
    management_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="範圍內有別的 rule_version 的列時改寫成現行版本（沒有這個旗標就失敗、不寫）",
    )
    lending_parser = subparsers.add_parser(
        "securities-lending",
        help="研究 DB 的借券成交明細與議借費率異動（#1328）：TWSE t13sa710、TWTBCU",
    )
    lending_subparsers = lending_parser.add_subparsers(
        dest="securities_lending_command", required=True
    )
    lending_backfill_parser = lending_subparsers.add_parser(
        "trades-backfill",
        help="一個月一個請求：t13sa710 寫 securities_lending_trades、TWTBCU 寫 "
        "securities_lending_fee_changes（每 host 間隔 3.5 秒、台北 21:15～23:30 與"
        "偶數整點前後 10 分鐘等待；列數像被截斷時依交易方式分送）；"
        "已存到月底的月份不重抓，重跑冪等；只在研究 DB 跑",
    )
    lending_backfill_parser.add_argument(
        "--from",
        dest="first_month",
        help="YYYY-MM；未指定為 2004-11（t13sa710 最早，TWTBCU 從 2014-06）",
    )
    lending_backfill_parser.add_argument(
        "--to",
        dest="last_month",
        help="YYYY-MM；未指定為研究 DB 最後一根日 K 的月份",
    )
    lending_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=["trades", "fee-changes"],
        help="只跑這個來源（可重複）；預設兩個都跑",
    )
    lending_backfill_parser.add_argument(
        "--force",
        action="store_true",
        help="已存到月底的月份也重抓（TWTBCU 之後會多出新的異動）",
    )
    lending_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已成功的月份改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    lending_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）；每個月開始前才檢查，"
        "分送的月份最多多送 3 個",
    )
    block_parser = subparsers.add_parser(
        "block-trades",
        help="研究 DB 的上市鉅額交易（#1436）：TWSE BFIAUU 單一證券",
    )
    block_subparsers = block_parser.add_subparsers(
        dest="block_trades_command", required=True
    )
    block_backfill_parser = block_subparsers.add_parser(
        "backfill",
        help="一個上市交易日一個請求（研究 DB 有上市日 K 的日子，2005-04-04 起），寫 "
        "block_trades（每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘"
        "等待）；0 列的日子記成功、已成功的日子不重抓，重跑冪等；只在研究 DB 跑",
    )
    block_backfill_parser.add_argument(
        "--start", help="YYYY-MM-DD；未指定為 2005-04-04（更早的日子不問）"
    )
    block_backfill_parser.add_argument(
        "--end", help="YYYY-MM-DD；未指定為研究 DB 最後一根上市日 K（不晚於台北昨天）"
    )
    block_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已成功的日子改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    block_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    warrants_parser = subparsers.add_parser(
        "warrants",
        help="研究 DB 的上櫃權證：標的對應與每個標的每天的認購、認售成交彙總（#1443）",
    )
    warrants_subparsers = warrants_parser.add_subparsers(
        dest="warrants_command", required=True
    )
    warrants_backfill_parser = warrants_subparsers.add_parser(
        "backfill",
        help="依日期順序重讀已存的上櫃 dailyQuotes raw（2016-07-01 起，0 個行情請求），寫 "
        "warrants 與 warrant_underlying_daily；名稱對不到標的時用 tpex_warrant_issue 補"
        "（第一次跑送 1 個請求並存 raw，之後讀已存的）；一天讀不到就記失敗並停在那天，"
        "重跑從那天接續，已成功的日子不重讀；只在研究 DB 跑",
    )
    warrants_backfill_parser.add_argument(
        "--end", help="YYYY-MM-DD；未指定為研究 DB 最後一份上櫃 dailyQuotes"
    )
    warrants_backfill_parser.add_argument(
        "--fallback-raw-dir",
        help="本 volume 沒有的 raw 檔改從這裡讀（唯讀掛的正式 volume，例如 /prod/raw）",
    )
    warrants_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="DB 有舊推法（rule_version 不是目前的）的列時，先刪掉它們、把每天標成重讀，"
        "再從第一天用目前的推法重跑（0 個請求）；沒有舊列時與不加相同。有舊列卻沒加就拒絕",
    )
    governance_parser = subparsers.add_parser(
        "governance-evaluations",
        help="研究 DB 的公司治理評鑑結果（#1447）：證交所公司治理中心歷屆結果 PDF",
    )
    governance_subparsers = governance_parser.add_subparsers(
        dest="governance_command", required=True
    )
    governance_backfill_parser = governance_subparsers.add_parser(
        "backfill",
        help="最新頁每次問、各屆年份頁只在該屆未寫入時問，一屆一份 PDF，寫 "
        "governance_evaluations（請求間隔 3.5 秒、不重試，台北 21:15～23:30 與偶數整點"
        "前後 10 分鐘等待）；已寫入且連結相同的屆不重抓，重跑冪等；只在研究 DB 跑",
    )
    governance_backfill_parser.add_argument(
        "--first-edition", type=int, help="第幾屆起（1 以上）；未指定為第 1 屆"
    )
    governance_backfill_parser.add_argument(
        "--last-edition", type=int, help="到第幾屆；未指定為最新頁列出的最新一屆"
    )
    governance_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已寫入的屆改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    governance_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    slim_parser = subparsers.add_parser(
        "research-slim",
        help="研究 DB 一次性刪列（#1442）：data_quality 重複狀態的 instrument 列、"
        "signal_evaluations／technical_features／technical_indicators 全部、非回測的 "
        "signals（連同 settlement 與條件價位）；分批 commit，可中斷重跑；只在研究 DB 跑",
    )
    slim_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只數會刪幾列，不寫 DB、不持有維護模式",
    )
    slim_parser.add_argument(
        "--batch-size",
        type=int,
        default=RESEARCH_SLIM_BATCH,
        help=f"每批刪幾列（預設 {RESEARCH_SLIM_BATCH}），每批後 commit 並清空 WAL",
    )
    io_parser = subparsers.add_parser(
        "io-tables",
        help="研究 DB 的主計總處產業關聯表（#1453）：年表的供給表、使用表、交易表與 "
        "100、105、110 年基本表",
    )
    io_subparsers = io_parser.add_subparsers(dest="io_tables_command", required=True)
    io_backfill_parser = io_subparsers.add_parser(
        "backfill",
        help="年表頁每次問，一表一個 ods，加上固定的 14 個基本表 XML（不經 robots.txt "
        "擋的 Create=1 頁），一格一列寫 io_flows、代碼與名稱寫 "
        "io_sectors（請求間隔 3.5 秒、不重試，台北 21:15～23:30 與偶數整點前後 "
        "10 分鐘等待）；已寫入且連結相同的表不重抓，重跑冪等；只在研究 DB 跑",
    )
    io_backfill_parser.add_argument(
        "--first-year", type=int, help="西元年起（2006 以後）；未指定為 2006"
    )
    io_backfill_parser.add_argument(
        "--last-year", type=int, help="到西元年；未指定為年表頁的最新一年"
    )
    io_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已寫入的表改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    io_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    occupation_parser = subparsers.add_parser(
        "occupation-survey",
        help="研究 DB 的勞動部職類別薪資調查（#1487）：99 年起每年中行業 × 職類的"
        "受僱人數與薪資",
    )
    occupation_subparsers = occupation_parser.add_subparsers(
        dest="occupation_survey_command", required=True
    )
    occupation_backfill_parser = occupation_subparsers.add_parser(
        "backfill",
        help="statdb.mol.gov.tw 每年的表1、表4～20（xls／xlsx 一表一檔，PDF 年份是"
        "整本報告）寫 occupation_employment，逐格與表1核對（請求間隔 3.7 秒、不重試，"
        "台北 21:15～23:30 與偶數整點前後 10 分鐘等待）；已存且網址相同的檔不重抓，"
        "重跑冪等；只在研究 DB 跑",
    )
    occupation_backfill_parser.add_argument(
        "--first-year", type=int, help="民國年起（99 以後）；未指定為 99"
    )
    occupation_backfill_parser.add_argument(
        "--last-year", type=int, help="到民國年（114 以前）；未指定為 114"
    )
    occupation_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已寫入的年改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    occupation_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    patent_parser = subparsers.add_parser(
        "patent-gazette",
        help="研究 DB 的智慧局專利公告公報（#1522）：2013-01 起每期 patent.xml 的"
        "台灣申請人核准案",
    )
    patent_subparsers = patent_parser.add_subparsers(
        dest="patent_gazette_command", required=True
    )
    patent_fetch_parser = patent_subparsers.add_parser(
        "fetch",
        help="ftps://ftp.tipo.gov.tw 逐期抓 patent.xml，存成 raw（.gz）並寫 DIR 的 "
        "manifest.json 與 requests.jsonl，不寫 DB（請求間隔 3.5 秒、不重試，台北 "
        "21:15～23:30 與偶數整點前後 10 分鐘等待，下載要之後 10 分鐘也在時段外；"
        "請求失敗、收到的大小不等於 SIZE、檔案驗證不過都算失敗，存下一期才歸零，"
        "連續 5 次失敗或可用空間不到 5 GiB 就停）；"
        "已存的期不重抓；只在研究 DB 跑",
    )
    patent_fetch_parser.add_argument(
        "--dir", help="manifest 與請求紀錄的目錄；未指定為 <資料目錄>/patent_gazette"
    )
    patent_fetch_parser.add_argument(
        "--first-year", type=int, help="西元年起（2013 以後）；未指定為 2013"
    )
    patent_fetch_parser.add_argument(
        "--last-year", type=int, help="到西元年；未指定為今年"
    )
    patent_fetch_parser.add_argument(
        "--issue",
        action="append",
        help="只抓這一期（卷期六碼，例 043016；可重複），不列目錄",
    )
    patent_fetch_parser.add_argument(
        "--recheck",
        action="store_true",
        help="已存的期也問 SIZE、MDTM，不同就抓新版另存（apply 只比對、不覆蓋）",
    )
    patent_fetch_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    patent_map_parser = patent_subparsers.add_parser(
        "name-map",
        help="由已存的上市櫃名單、XBRL 整包的會計師報告抬頭與轉投資表（加上手動檔）"
        "產生名稱對照表 JSON（0 個請求，不寫 DB）；只在研究 DB 跑",
    )
    patent_map_parser.add_argument("--dir", help="同 fetch；對照表預設寫在這裡")
    patent_map_parser.add_argument("--manual", help="手動對照的 JSON 檔")
    patent_map_parser.add_argument(
        "--out", help="對照表的路徑（預設 DIR/name_map.json）"
    )
    patent_map_parser.add_argument(
        "--heads-out",
        help="只讀整包，把每份申報的抬頭與附註候選存成這個檔（.jsonl.gz），不產生對照表",
    )
    patent_map_parser.add_argument(
        "--part", help="配 --heads-out：k/n，只讀第 k 份（例 1/2，可和 2/2 同時跑）"
    )
    patent_map_parser.add_argument(
        "--heads",
        action="append",
        help="由 --heads-out 的檔產生對照表，不讀整包（分幾份就給幾次）",
    )
    patent_apply_parser = patent_subparsers.add_parser(
        "apply",
        help="讀已存的 raw 寫 patent_grants（0 個請求）：已寫的期 unchanged，可得日"
        "未知的列重讀補上，重產的新版只比對、不覆蓋；只在研究 DB 跑、持有維護模式",
    )
    patent_apply_parser.add_argument("--dir", help="同 fetch")
    patent_apply_parser.add_argument(
        "--name-map", help="名稱對照表（預設 DIR/name_map.json）"
    )
    patent_apply_parser.add_argument("--first-year", type=int, help="公告年起（西元）")
    patent_apply_parser.add_argument("--last-year", type=int, help="到公告年（西元）")
    patent_apply_parser.add_argument(
        "--rematch",
        action="store_true",
        help="已寫的列依對照表重對公司（不讀 raw、0 個請求）",
    )
    trademark_parser = subparsers.add_parser(
        "trademark-gazette",
        help="研究 DB 的智慧局商標註冊案公報（#1748）：2011-09 起每期 RegContent.xml "
        "的台灣權利人註冊案",
    )
    trademark_subparsers = trademark_parser.add_subparsers(
        dest="trademark_gazette_command", required=True
    )
    trademark_fetch_parser = trademark_subparsers.add_parser(
        "fetch",
        help="讀期別清單（1 個 HTTP 請求），ftps://ftp.tipo.gov.tw 逐期抓 "
        "RegContent.xml，存成 raw（.gz）並寫 DIR 的 manifest.json 與 requests.jsonl，"
        "不寫 DB（間隔、時段、失敗計數與磁碟下限同 patent-gazette fetch）；"
        "已存的期不重抓；只在研究 DB 跑",
    )
    trademark_fetch_parser.add_argument(
        "--dir", help="manifest 與請求紀錄的目錄；未指定為 <資料目錄>/trademark_gazette"
    )
    trademark_fetch_parser.add_argument(
        "--first-year", type=int, help="公告年起（西元）；未指定為 2011"
    )
    trademark_fetch_parser.add_argument(
        "--last-year", type=int, help="到公告年（西元）；未指定為清單最新一期"
    )
    trademark_fetch_parser.add_argument(
        "--issue",
        action="append",
        help="只抓這一期（卷期六碼，例 041011；可重複）",
    )
    trademark_fetch_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    trademark_apply_parser = trademark_subparsers.add_parser(
        "apply",
        help="讀已存的 raw 寫 trademark_registrations（0 個請求）：已寫的期不重寫，"
        "可得日未知的期重讀補上；個人權利人只計數、不寫列；只在研究 DB 跑、"
        "持有維護模式",
    )
    trademark_apply_parser.add_argument("--dir", help="同 fetch")
    trademark_apply_parser.add_argument(
        "--name-map",
        help="名稱對照表（預設專利公報那份 <資料目錄>/patent_gazette/name_map.json）",
    )
    trademark_apply_parser.add_argument(
        "--first-year", type=int, help="公告年起（西元）"
    )
    trademark_apply_parser.add_argument(
        "--last-year", type=int, help="到公告年（西元）"
    )
    trademark_apply_parser.add_argument(
        "--rematch",
        action="store_true",
        help="已寫的列依對照表重對公司（不讀 raw、0 個請求）",
    )
    finmind_insti_parser = subparsers.add_parser(
        "finmind-insti",
        help="研究 DB 的上櫃三大法人 2007-04-23～2014-11-28（#1755）：FinMind，官方從 "
        "2014-12-01 起；投信與自營商未經官方核對",
    )
    finmind_insti_subparsers = finmind_insti_parser.add_subparsers(
        dest="finmind_insti_command", required=True
    )
    finmind_plan_parser = finmind_insti_subparsers.add_parser(
        "plan",
        help="從研究 DB 列出這段有日線的上櫃普通股，寫 DIR/targets.json；0 個請求、不寫 DB",
    )
    finmind_fetch_parser = finmind_insti_subparsers.add_parser(
        "fetch",
        help="一檔一個請求（匿名）存到 DIR/raw，不開 DB：間隔 14.5 秒、不重試，401／402／"
        "403／429 或連續 3 個失敗就停，已有的檔不再問；台北 07:00～08:50、21:15～23:30 與"
        "偶數整點前後 10 分鐘會等",
    )
    finmind_fetch_parser.add_argument(
        "--max-requests", type=int, help="這次最多送幾個請求"
    )
    finmind_apply_parser = finmind_insti_subparsers.add_parser(
        "apply",
        help="把 DIR/raw 寫進 finmind_institutional_daily（0 個請求）：不讀也不寫 "
        "chip_snapshots、不寫 2014-12-01 以後，FinMind 沒有列的日子沒有列；重跑寫 0 列；"
        "只在研究 DB 跑、持有維護模式",
    )
    finmind_apply_parser.add_argument(
        "--dry-run", action="store_true", help="只算每年檔數、列數與缺口，不寫"
    )
    for item in (finmind_plan_parser, finmind_fetch_parser, finmind_apply_parser):
        item.add_argument("--dir", required=True, help="名單、回應與請求紀錄的目錄")
    us_patents_parser = subparsers.add_parser(
        "us-patents",
        help="研究 DB 的美國核准專利（#1747）：PatentsView 最終版（1976～2024，Zenodo）裡"
        "台灣權利人與對到上市櫃公司的專利、CPC 小類與引證",
    )
    us_patents_subparsers = us_patents_parser.add_subparsers(
        dest="us_patents_command", required=True
    )
    us_fetch_parser = us_patents_subparsers.add_parser(
        "fetch",
        help="從 Zenodo record 15783125 下載 6 個 zip（約 3.4 GB，連檔案清單共 7 個請求），"
        "不寫 DB：大小與 MD5 等於 record 才算完整，記在 DIR 的 manifest.json；間隔 10 秒、"
        "失敗就停不重試，截斷的檔下次從斷點續抓；台北 21:15～23:30 與偶數整點前後 "
        "10 分鐘不送；已有的檔不重抓；只在研究 DB 跑",
    )
    us_fetch_parser.add_argument(
        "--again", action="store_true", help="drop-zips 刪掉的檔也重抓"
    )
    us_map_parser = us_patents_subparsers.add_parser(
        "name-map",
        help="以 patent_grants 已對到公司的英文申請人名產生 DIR/us_name_map.json；zip 在的話"
        "另寫 us_name_review.json（對到與對不到的名稱，寫入前核對用）；0 個請求、不寫 DB；"
        "只在研究 DB 跑",
    )
    us_map_parser.add_argument(
        "--manual", help="手動檔（同 patent-gazette name-map 那一份，讀 us_patents 段）"
    )
    us_map_parser.add_argument(
        "--chinese-map",
        help="中文名稱對照表（預設 <資料目錄>/patent_gazette/name_map.json）",
    )
    us_apply_parser = us_patents_subparsers.add_parser(
        "apply",
        help="串流讀 zip 寫 us_patents 等四張表（0 個請求）：同一批檔與對照表已寫過就寫 0 列，"
        "中斷的重跑從頭寫；只在研究 DB 跑、持有維護模式",
    )
    us_apply_parser.add_argument(
        "--replace", action="store_true", help="清掉四張表重寫（要有 zip）"
    )
    us_apply_parser.add_argument(
        "--rematch",
        action="store_true",
        help="已寫的權利人列依 us_name_map.json 重對公司（換了對照表時；不讀 zip、"
        "0 個請求，列數不變）",
    )
    us_apply_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="配 --rematch：只印會變動的列數，不寫",
    )
    us_drop_parser = us_patents_subparsers.add_parser(
        "drop-zips",
        help="寫入成功、四張表的列數和寫入紀錄相同時刪掉 zip（manifest 留著）；只在研究 DB 跑",
    )
    for us_parser in (us_fetch_parser, us_map_parser, us_apply_parser, us_drop_parser):
        us_parser.add_argument(
            "--dir", help="zip、manifest 與對照表的目錄；未指定為 <資料目錄>/us_patents"
        )
    commodity_parser = subparsers.add_parser(
        "commodity-prices",
        help="研究 DB 的原物料與能源價格（#1559）：EIA 油氣現貨日價（WTI、Brent、"
        "Henry Hub）與主計總處進口物價指數（按 HS，月，新台幣與美元計價）",
    )
    commodity_subparsers = commodity_parser.add_subparsers(
        dest="commodity_prices_command", required=True
    )
    commodity_backfill_parser = commodity_subparsers.add_parser(
        "backfill",
        help="只抓 EIA 3 個 hist_xls 與主計總處 2 個 XML，存成 raw（sha256 和上次相同"
        "不另存），寫 commodity_prices：值沒變不加列、值改了以抓取日為 vintage 加一列"
        "（請求間隔 3.6 秒、不重試，台北 21:15～23:30 與偶數整點前後 10 分鐘等待；"
        "每個請求記進請求紀錄）；同一天已存的檔不重抓，重跑冪等；只在研究 DB 跑",
    )
    commodity_backfill_parser.add_argument(
        "--file",
        action="append",
        choices=COMMODITY_FILE_KEYS,
        help="只做這個檔（可重複）；未指定為全部 5 個",
    )
    commodity_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：各檔改讀最後一份已存的 raw 重寫（沒有差異時 changed 0）",
    )
    commodity_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    commodity_backfill_parser.add_argument(
        "--request-log",
        help="請求紀錄（附加寫入）；未指定為 <資料目錄>/commodity_prices/requests.log",
    )
    macro_parser = subparsers.add_parser(
        "industry-macro",
        help="研究 DB 的產業月數列與國家 ETF（#1776）：經濟部外銷訂單、海外生產比、"
        "工業生產指數，財政部進出口，FinMind 國家 ETF 日線",
    )
    macro_subparsers = macro_parser.add_subparsers(
        dest="industry_macro_command", required=True
    )
    macro_fetch_parser = macro_subparsers.add_parser(
        "fetch",
        help="只抓檔案，不開 DB：每個網址一次，存進目錄並記 manifest.json（同 host 間隔"
        " 3.6 秒、不重試、連續 3 個失敗就停，台北 08:15～08:50、21:15～23:30 與"
        "偶數整點前後 10 分鐘等待）；已在目錄裡的檔不重抓",
    )
    macro_fetch_parser.add_argument(
        "--again", action="store_true", help="目錄裡已有的檔也重抓（新的 vintage）"
    )
    macro_fetch_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    macro_apply_parser = macro_subparsers.add_parser(
        "apply",
        help="讀目錄裡的檔，存成 raw，寫 industry_macro_monthly 與 country_etf_daily"
        "（不送請求；值沒變不加列，重跑寫入 0 列）；只在研究 DB 跑",
    )
    for macro_step_parser in (macro_fetch_parser, macro_apply_parser):
        macro_step_parser.add_argument(
            "--dir", help="檔案的目錄；未指定為 <資料目錄>/industry_macro"
        )
        macro_step_parser.add_argument(
            "--file",
            action="append",
            choices=MACRO_FILE_KEYS,
            help="只做這個檔（可重複）；未指定為全部",
        )
    taifex_parser = subparsers.add_parser(
        "taifex-daily",
        help="研究 DB 的期交所期貨、選擇權每日行情與契約對標的（#1333）",
    )
    taifex_subparsers = taifex_parser.add_subparsers(
        dest="taifex_daily_command", required=True
    )
    taifex_backfill_parser = taifex_subparsers.add_parser(
        "backfill",
        help="futDataDown／optDataDown 年度檔（今年逐月）寫 stock_futures_daily、"
        "option_daily_summary；大額交易人每季一個請求、只讀商品名稱；SSFLists／SSOLists "
        "一次；最後由已存的 raw 重建 taifex_contracts 與 instrument_id（每 host 間隔 "
        "3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待）；成功的單位不重抓，"
        "重跑冪等；只在研究 DB 跑",
    )
    taifex_backfill_parser.add_argument(
        "--from",
        dest="first_month",
        help="YYYY-MM；未指定為各來源最早（期貨 1998、選擇權 2001、大額交易人 2004-07）",
    )
    taifex_backfill_parser.add_argument(
        "--to",
        dest="last_month",
        help="YYYY-MM；未指定為台北昨天的月份",
    )
    taifex_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=list(TAIFEX_DAILY_FEEDS),
        help="只跑這個來源（可重複）；預設全部",
    )
    taifex_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：已成功的單位改讀已存的 raw 重寫（沒有差異時 changed 0）",
    )
    taifex_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    taifex_large_parser = taifex_subparsers.add_parser(
        "large-traders",
        help="讀 taifex-daily backfill 已存的大額交易人 raw（0 個請求），寫 "
        "large_trader_positions：只存 999999 與週契約列、交易人類別 0 與 1，股票類"
        "商品以 taifex_contracts 對標的；沒有成功 raw 的季列出、不寫；重跑冪等；"
        "只在研究 DB 跑",
    )
    taifex_large_parser.add_argument(
        "--from",
        dest="first_month",
        help="YYYY-MM；未指定為 2004-07",
    )
    taifex_large_parser.add_argument(
        "--to",
        dest="last_month",
        help="YYYY-MM；未指定為台北昨天的月份",
    )
    taifex_large_parser.add_argument(
        "--feed",
        action="append",
        choices=list(LARGE_TRADER_FEEDS),
        help="只讀這個來源（可重複）；預設兩個都讀",
    )
    margin_ratio_parser = subparsers.add_parser(
        "margin-ratio",
        help="研究 DB 的各股融資成數調整（#1374）：TWSE BFIB9U、上櫃融資表備註",
    )
    margin_ratio_subparsers = margin_ratio_parser.add_subparsers(
        dest="margin_ratio_command", required=True
    )
    margin_ratio_backfill_parser = margin_ratio_subparsers.add_parser(
        "backfill",
        help="寫 margin_ratio_adjustments：上市問 TWSE BFIB9U 一季一個請求（2011Q1 起，"
        "每 host 間隔 3.5 秒、台北 21:15～23:30 與偶數整點前後 10 分鐘等待；"
        "問過且已過季底的季不再問），上櫃讀 margin_lists 已存的備註（0 個請求、每次重建）；"
        "重跑冪等；只在研究 DB 跑",
    )
    margin_ratio_backfill_parser.add_argument(
        "--from",
        dest="first_quarter",
        help="YYYYQn；未指定為 2011Q1（不可更早）",
    )
    margin_ratio_backfill_parser.add_argument(
        "--to",
        dest="last_quarter",
        help="YYYYQn；未指定為台北今天的季",
    )
    margin_ratio_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=list(MARGIN_RATIO_FEEDS),
        help="只跑這個來源（可重複）；預設兩個都跑",
    )
    margin_ratio_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="不送請求：有已存 raw 的季改讀 raw 重寫（沒有差異時寫入 0 列）",
    )
    margin_ratio_backfill_parser.add_argument(
        "--max-requests",
        type=int,
        help="送出這麼多個請求後停（下次跑接著做；1 以上）",
    )
    margin_ratio_backfill_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只印要問的季（請求數）與期間、上櫃清單的期間；不送請求、不寫 DB、不開維護模式",
    )
    decisions_parser = subparsers.add_parser(
        "decisions",
        help="研究 DB 的股利與減資董事會決議公告（#1273）：重讀已存的 MOPS t05st02 清單",
    )
    decisions_subparsers = decisions_parser.add_subparsers(
        dest="decisions_command", required=True
    )
    decisions_backfill_parser = decisions_subparsers.add_parser(
        "backfill",
        help="逐查詢日重讀已存的 t05st02 raw，主旨分類後寫 corporate_decisions"
        "（0 個請求；已成功的查詢日不再讀，重跑列數不變）；只在研究 DB 跑",
    )
    decisions_backfill_parser.add_argument(
        "--start", required=True, help="查詢日 YYYY-MM-DD"
    )
    decisions_backfill_parser.add_argument(
        "--end", required=True, help="查詢日 YYYY-MM-DD"
    )
    decisions_backfill_parser.add_argument(
        "--reapply",
        action="store_true",
        help="已成功的查詢日也重讀重寫（規則改版或標的變動後；沒有差異時 changed 0）",
    )
    decisions_backfill_parser.add_argument(
        "--fallback-raw-dir",
        help="本 volume 沒有的 raw 檔改從這裡讀（唯讀掛的正式 volume，例如 /prod/raw）",
    )
    fund_holdings_parser = subparsers.add_parser(
        "fund-holdings",
        help="投信基金持股（#1312）：SITCA 基金投資明細的月前十大（IN2629）與季占淨值 1% 以上（IN2630）",
    )
    fund_holdings_subparsers = fund_holdings_parser.add_subparsers(
        dest="fund_holdings_command", required=True
    )
    fund_holdings_backfill_parser = fund_holdings_subparsers.add_parser(
        "backfill",
        help="從網路抓 --from～--to 之間網站下拉有的期（舊的先抓；已完成的期不再抓）；只在研究 DB 跑",
    )
    fund_holdings_backfill_parser.add_argument(
        "--from", dest="start", required=True, help="資料年月 YYYY-MM"
    )
    fund_holdings_backfill_parser.add_argument(
        "--to", dest="end", required=True, help="資料年月 YYYY-MM"
    )
    fund_holdings_backfill_parser.add_argument(
        "--disclosure",
        choices=("quarterly", "monthly"),
        action="append",
        help="只抓季表或月表（可重複）；預設兩張都抓，季表先",
    )
    fund_holdings_subparsers.add_parser(
        "collect",
        help="看一次網站下拉，只抓本 DB 還沒抓完的期（從本 DB 最早的期起；空 DB 只抓最新一期），新期記 first_seen_at；daily 的 fund_holdings 步驟同一個函式",
    )
    fund_holdings_reread_parser = fund_holdings_subparsers.add_parser(
        "reread",
        help="0 個請求：重讀已存的 raw 寫入；--fallback-raw-dir 的 raw 先複製進本 volume",
    )
    fund_holdings_reread_parser.add_argument(
        "--fallback-raw-dir",
        help="另一個 volume 的 raw（唯讀掛，例如 /research/raw）：本 volume 沒有的檔複製進來再寫",
    )
    fund_holdings_reread_parser.add_argument(
        "--from", dest="start", help="只重讀這期以後 YYYY-MM"
    )
    fund_holdings_reread_parser.add_argument(
        "--to", dest="end", help="只重讀這期以前 YYYY-MM"
    )
    fund_flows_parser = subparsers.add_parser(
        "fund-flows",
        help="研究 DB 的基金規模與申購買回（#1422）：SITCA 基金資料彙總表 IN2201 的 AA1 月資料與 IN2104 基金事件",
    )
    fund_flows_subparsers = fund_flows_parser.add_subparsers(
        dest="fund_flows_command", required=True
    )
    fund_flows_backfill_parser = fund_flows_subparsers.add_parser(
        "backfill",
        help="從網路抓：IN2201 --from～--to 之間網站下拉有的期（換年月一個、AA1 一個請求，舊的先抓），"
        "IN2104 這段期間涵蓋的年（一年一個請求）；已成功的期不再抓，年在隔年 2 月 1 日（台北）以後抓過才不再抓；"
        "每 host 間隔 3.5 秒、台北 daily 時段與偶數整點前後 10 分鐘等待、連續 3 個請求失敗就停；只在研究 DB 跑",
    )
    fund_flows_backfill_parser.add_argument(
        "--from",
        dest="start",
        required=True,
        help="資料年月 YYYY-MM（IN2104 從這年 1 月 1 日）",
    )
    fund_flows_backfill_parser.add_argument(
        "--to",
        dest="end",
        required=True,
        help="資料年月 YYYY-MM（IN2104 到這年 12 月 31 日）",
    )
    fund_flows_backfill_parser.add_argument(
        "--feed",
        action="append",
        choices=list(FUND_FLOW_FEEDS),
        help="只抓這個來源（可重複；flows 是 IN2201、events 是 IN2104）；預設兩個都抓",
    )
    fund_flows_reread_parser = fund_flows_subparsers.add_parser(
        "reread",
        help="0 個請求：重讀已存的 raw 寫入（每期、每年最新一份核對過的）；--fallback-raw-dir 的 raw 先複製進本 volume；只在研究 DB 跑",
    )
    fund_flows_reread_parser.add_argument(
        "--fallback-raw-dir",
        help="另一個 volume 的 raw（唯讀掛）：本 volume 沒有的檔複製進來再寫",
    )
    fund_flows_reread_parser.add_argument(
        "--from", dest="start", help="只重讀這期以後 YYYY-MM（IN2104 這年以後）"
    )
    fund_flows_reread_parser.add_argument(
        "--to", dest="end", help="只重讀這期以前 YYYY-MM（IN2104 這年以前）"
    )
    fund_flows_subparsers.add_parser(
        "coverage",
        help="只讀：每期的級別數、基金數、規模合計與事件類別計數；只在研究 DB 跑",
    )
    revenue_parser = subparsers.add_parser(
        "revenue", help="月營收：MOPS t21sc03 營業收入統計表（#530）"
    )
    revenue_subparsers = revenue_parser.add_subparsers(
        dest="revenue_command", required=True
    )
    revenue_backfill_parser = revenue_subparsers.add_parser(
        "backfill",
        help="上市、上櫃各月國內與國外公司各 1 頁（間隔 3 秒），回補近 N 個月的月營收，重跑冪等",
    )
    revenue_backfill_parser.add_argument(
        "--months", type=int, default=REVENUE_DEFAULT_MONTHS
    )
    revenue_backfill_parser.add_argument(
        "--end-month", help="YYYY-MM；預設是上個月（最近一個已結束的月份）"
    )
    revenue_transfers_parser = revenue_subparsers.add_parser(
        "transfers",
        help="研究 DB：轉板公司舊標的的月營收，從另一交易所的同一家公司複製（0 個請求，#782）",
    )
    revenue_transfers_parser.add_argument(
        "--apply", action="store_true", help="寫入；不加只印對應與月數"
    )
    for name, text in (
        (
            "company-classify",
            "研究 DB：每檔下市股問 1 次 MOPS 單一公司月營收（最後一個有日線的月），"
            "分成查得到與不繼續公開發行（間隔 5 秒，#782）",
        ),
        (
            "company-backfill",
            "研究 DB：查得到的下市股，每家每月 1 個請求補月營收（間隔 5 秒，#782）",
        ),
    ):
        company_parser = revenue_subparsers.add_parser(name, help=text)
        company_parser.add_argument(
            "--plan", action="store_true", help="只印對象與請求數，不發請求、不寫入"
        )
        company_parser.add_argument(
            "--max-requests", type=int, help="這次最多發幾個請求（已存的回應不算）"
        )
    trade_count_parser = subparsers.add_parser(
        "trade-count",
        help="研究 DB：日線的官方成交筆數（#1094）",
    )
    trade_count_subparsers = trade_count_parser.add_subparsers(
        dest="trade_count_command", required=True
    )
    trade_count_reread_parser = trade_count_subparsers.add_parser(
        "reread",
        help="研究 DB：上市、上櫃日線的 trade_count 從日線自己的 raw 重讀，只補 NULL，"
        "一個月一個 transaction（0 個請求，#1094）",
    )
    trade_count_reread_parser.add_argument(
        "--from", dest="start_date", help="YYYY-MM-DD；預設是最早的日線"
    )
    trade_count_reread_parser.add_argument(
        "--to", dest="end_date", help="YYYY-MM-DD；預設是最新的日線"
    )
    trade_count_reread_parser.add_argument(
        "--fallback-raw-dir",
        help="本 volume 沒有的 raw 檔改從這裡讀（唯讀掛的正式 volume，例如 /prod/raw）",
    )
    quarterly_statements_parser = subparsers.add_parser(
        "quarterly-statements",
        help="季報大項與現金流量：MOPS 新站單一公司頁 t164sb03／04／05（#1643）",
    )
    quarterly_statements_subparsers = quarterly_statements_parser.add_subparsers(
        dest="quarterly_statements_command", required=True
    )
    season_parser = quarterly_statements_subparsers.add_parser(
        "season",
        help=(
            "最後期限隔天起 30 天內的那一季：已有列的問現金流量（t164sb05），"
            "該季有列的公司 ≥ 90% 後，沒有列的晚申報公司問三頁；間隔 3.6 秒，"
            "避開 20:30～23:30、08:00～09:00 與偶數整點的 :58～:10，上限 150 分鐘"
        ),
    )
    season_parser.add_argument("--date", help="台北日期 YYYY-MM-DD；預設今天")
    season_parser.add_argument("--max-requests", type=int, help="這次最多發幾個請求")
    season_parser.add_argument(
        "--trigger", choices=("scheduler", "manual"), default="manual"
    )
    pages_parser = quarterly_statements_subparsers.add_parser(
        "pages",
        help=(
            "指定一季、還沒有列的上市櫃普通股：問資產負債與綜合損益（加 cash_flow 時再問現金流量），"
            "寫新列；間隔 3.6 秒，避開同上的時段；--plan 只印家數與請求數"
        ),
    )
    pages_parser.add_argument("--quarter", required=True, help="YYYYQn，例如 2026Q2")
    pages_parser.add_argument(
        "--pages",
        default="balance,income",
        help="逗號分隔：balance,income 必填，可加 cash_flow（預設 balance,income）",
    )
    pages_parser.add_argument("--max-requests", type=int, help="這次最多發幾個請求")
    pages_parser.add_argument(
        "--plan", action="store_true", help="只印對象家數、請求數與預估時數，不發請求"
    )
    index_bars_parser = subparsers.add_parser(
        "index-bars",
        help="加權、櫃買指數的日 K（#552）與指數、台指期、美股的歷史回補（#563）",
    )
    index_bars_subparsers = index_bars_parser.add_subparsers(
        dest="index_bars_command", required=True
    )
    index_bars_backfill_parser = index_bars_subparsers.add_parser(
        "backfill",
        help="每月每個指數 2 個請求（間隔 3 秒），寫入真實日 K、把加權的收盤列原地升級，重跑冪等",
    )
    index_bars_backfill_parser.add_argument(
        "--from-month",
        default=INDEX_BARS_FIRST_MONTH,
        help=f"YYYY-MM；預設 {INDEX_BARS_FIRST_MONTH}",
    )
    index_bars_backfill_parser.add_argument(
        "--to-month", help="YYYY-MM；預設是本月（台北）"
    )
    index_bars_backfill_parser.add_argument(
        "--force", action="store_true", help="同來源已存的列也以報表值改寫"
    )
    index_bars_us_parser = index_bars_subparsers.add_parser(
        "us-collect",
        help=(
            "美股四檔抓到台北前一天：每檔 1 個 FinMind 請求；沒有列時從 2023-09-01 起，"
            "有列時從最後一列往前 10 天（#568）"
        ),
    )
    index_bars_us_parser.add_argument(
        "--date", help="台北日期 YYYY-MM-DD，抓到它的前一天；預設今天（台北）"
    )
    index_bars_us_parser.add_argument(
        "--force",
        action="store_true",
        help="四檔都已存到前一個平日也照樣請求（FinMind 列的更正不需要它；FRED 列一律不改）",
    )
    index_bars_us_parser.add_argument(
        "--trigger", choices=("scheduler", "manual"), default="manual"
    )
    index_bars_us_parser.add_argument("--skip-reason", help=argparse.SUPPRESS)
    index_bars_adr_parser = index_bars_subparsers.add_parser(
        "adr-collect",
        help=(
            "5 檔台股 ADR（TSM、UMC、ASX、CHT、IMOS）抓到台北前一天，存進 us_adr_daily："
            "還沒有那天的每檔 1 個 FinMind 請求，往前 30 天（#1792）"
        ),
    )
    index_bars_adr_parser.add_argument(
        "--date", help="台北日期 YYYY-MM-DD，抓到它的前一天；預設今天（台北）"
    )
    index_bars_adr_parser.add_argument(
        "--force", action="store_true", help="已存到前一個平日的也照樣請求"
    )
    index_bars_adr_parser.add_argument(
        "--trigger",
        choices=("scheduler", "manual"),
        default="manual",
        help="scheduler 在當天台北 08:14 起不再送請求（預設 manual）",
    )
    index_bars_adr_parser.add_argument("--skip-reason", help=argparse.SUPPRESS)
    index_bars_futures_parser = index_bars_subparsers.add_parser(
        "futures-history",
        help="台指期近月從期交所網站 futDataDown 回補 DB 沒有的日子（不含今天）：每月 1 個請求、間隔 3 秒（#563、#586）",
    )
    index_bars_futures_parser.add_argument(
        "--from-month",
        default=FUTURES_HISTORY_FIRST_MONTH,
        help=f"YYYY-MM；預設 {FUTURES_HISTORY_FIRST_MONTH}",
    )
    index_bars_futures_parser.add_argument(
        "--to-month", help="YYYY-MM；預設是本月（台北）"
    )
    index_bars_futures_parser.add_argument(
        "--force", action="store_true", help="同來源已存的列也以報表值改寫"
    )
    index_bars_subparsers.add_parser(
        "futures-collect",
        help=(
            "只跑 collect 的台指期這段：OpenAPI 1 個請求、存檔內那天，"
            "再補今天之前 10 個交易日的缺日（futDataDown 最多 2 個請求，#586）"
        ),
    )
    index_bars_night_parser = index_bars_subparsers.add_parser(
        "futures-night",
        help=(
            "台指期近月夜盤（期交所 futDataDown 的盤後列，日期是期交所的下一個交易日）"
            "存進 futures_night_bars：1 個請求（#1040）"
        ),
    )
    night_range = index_bars_night_parser.add_mutually_exclusive_group()
    night_range.add_argument(
        "--date",
        help="YYYY-MM-DD：期交所歸屬的交易日（前一晚的夜盤）；預設今天（台北）",
    )
    night_range.add_argument(
        "--month", help="YYYY-MM：一次讀整月（到今天為止），回補用"
    )
    index_bars_night_parser.add_argument(
        "--force",
        action="store_true",
        help="已存的夜盤也重抓，值不同時改寫；休市日也照樣請求",
    )
    index_bars_night_parser.add_argument(
        "--trigger", choices=("scheduler", "manual"), default="manual"
    )
    index_bars_night_parser.add_argument("--skip-reason", help=argparse.SUPPRESS)
    instruments_parser = subparsers.add_parser("instruments", help="標的狀態與歷史")
    instruments_subparsers = instruments_parser.add_subparsers(
        dest="instruments_command", required=True
    )
    instruments_repair_parser = instruments_subparsers.add_parser(
        "repair",
        help="依已保存的官方清單與行情 raw 同步標的狀態、補回被丟掉的日線與籌碼（預設 dry-run，重跑冪等）",
    )
    instruments_repair_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    instruments_repair_parser.add_argument(
        "--include-delisted",
        action="store_true",
        help="為已不在官方清單、DB 也沒有的普通股與 ETF 代號建 delisted／transferred 標的並補歷史",
    )
    instruments_repair_parser.add_argument(
        "--max-status-share",
        type=float,
        default=0.05,
        help="單一交易所一次最多改狀態的現行標的比例（預設 0.05；防呆觸發且已核對官方公告時才放寬）",
    )
    instruments_repair_parser.add_argument(
        "--rescore-days",
        type=int,
        default=0,
        help="--apply 後重算最近 N 個交易日的族群分數",
    )
    instruments_backfill_parser = instruments_subparsers.add_parser(
        "backfill-unmatched",
        help="代號已有標的時，以已保存的行情 raw 補寫先前記為 unmatched_bar 的日線（collect 也會做；預設 dry-run，重跑冪等）",
    )
    instruments_backfill_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    chips_parser = subparsers.add_parser("chips", help="籌碼")
    chips_subparsers = chips_parser.add_subparsers(dest="chips_command", required=True)
    chips_revise_parser = chips_subparsers.add_parser(
        "revise",
        help="依已保存的 T86／insti raw，以較晚 capture 的三大法人值更正既有籌碼列（預設 dry-run，不發網路）",
    )
    chips_revise_parser.add_argument("--start-date", required=True)
    chips_revise_parser.add_argument(
        "--end-date", help="預設與 --start-date 同日；YYYY-MM-DD"
    )
    chips_revise_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    chips_short_parser = chips_subparsers.add_parser(
        "short-balance",
        help="依各列融資組引用的已保存融資 raw，補寫空的融券餘額 short_balance（預設 dry-run，不發網路，只補空值，重跑冪等）",
    )
    chips_short_parser.add_argument("--start-date", help="YYYY-MM-DD；預設不限")
    chips_short_parser.add_argument("--end-date", help="YYYY-MM-DD；預設不限")
    chips_short_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    chips_provenance_parser = chips_subparsers.add_parser(
        "provenance",
        help="依已保存的 raw 與 value_fill_groups，補寫既有籌碼列法人／融資各自的來源（預設 dry-run，不發網路，重跑冪等）",
    )
    chips_provenance_parser.add_argument(
        "--apply", action="store_true", help="寫入 DB；未指定只列出預計變更"
    )
    news_parser = subparsers.add_parser(
        "news", help="抓取國內／國際財經新聞 feed 並寫入 news_items"
    )
    news_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD；只標記 run 日期，未指定使用台北今日",
    )
    news_llm_parser = subparsers.add_parser(
        "news-llm", help="以 LLM CLI 批次產生新聞摘要、關聯候選與方向判讀"
    )
    news_llm_parser.add_argument(
        "--date",
        dest="run_date",
        help="YYYY-MM-DD；只判讀該台北日收錄的新聞，未指定不限日期",
    )
    news_llm_parser.add_argument(
        "--limit", type=int, default=NEWS_LLM_DEFAULT_LIMIT, help="本次最多判讀則數"
    )
    news_llm_parser.add_argument(
        "--dry-run", action="store_true", help="只列出會送出的批次，不呼叫、不寫 DB"
    )
    args = parser.parse_args()
    if args.command == "backfill":
        try:
            backfill_start = date.fromisoformat(args.start_date)
        except ValueError:
            parser.error(f"--start-date must be YYYY-MM-DD, got {args.start_date!r}")
    if args.command == "backfill" and backfill_start < TWSE_QUOTES_FIRST_DATE:
        # MI_INDEX answers nothing before 2004-02-11 (Issue #692).
        parser.error(
            f"--start-date must not be before {TWSE_QUOTES_FIRST_DATE.isoformat()}"
            "（TWSE MI_INDEX 最早的交易日）"
        )
    if (
        args.command == "daily"
        and args.catchup_sessions is not None
        and args.catchup_sessions < 0
    ):
        parser.error("--catchup-sessions must not be negative")
    if args.command == "job":
        problem = scheduled_job.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(scheduled_job.run(args))
    if args.command == "serve":
        problem = scheduler.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(scheduler.run(args))
    if args.command == "notify":
        problem = daily_notify.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(daily_notify.run(args))
    if args.command == "perf-rollup":
        sys.exit(perf_rollup_job.run(args))
    if args.command == "preopen":
        problem = preopen_check.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(preopen_check.run(args))
    if args.command == "premarket-score-report":
        problem = premarket_score_report.month_problem(args.month)
        if problem:
            parser.error(problem)
        text = premarket_score_report.run(args.month, args.out)
        if not args.out:
            print(text)
        return
    if args.command == "ai-list-score-report":
        problem = ai_list_score_report.month_problem(args.month)
        if problem:
            parser.error(problem)
        text = ai_list_score_report.run(args.month, args.out)
        if not args.out:
            print(text)
        return
    if args.command == "premarket-ai":
        problem = premarket_job.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(premarket_job.run(args))
    if args.command == "ai-list":
        problem = ai_list_job.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(ai_list_job.run(args))
    if args.command == "ai-short":
        problem = ai_short_job.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(ai_short_job.run(args))
    if args.command == "intraday":
        problem = intraday_alerts.argument_problem(args)
        if problem:
            parser.error(problem)
        sys.exit(intraday_alerts.run(args))
    if args.command == "maintenance":
        data_dir = scheduled_job.resolve_data_dir(args.data_dir or str(DATA_DIR))
        reason = (args.reason or "").strip()
        if args.action != "status" and not reason:
            parser.error(f"maintenance {args.action} needs --reason")
        if args.only_manual and args.action != "off":
            parser.error("--only-manual applies only to maintenance off")
        if args.action == "on":
            result = scheduled_job.maintenance_on(data_dir, reason)
        elif args.action == "off":
            off = (
                scheduled_job.maintenance_off_if_manual
                if args.only_manual
                else scheduled_job.maintenance_off
            )
            result = off(data_dir, reason)
        else:
            result = scheduled_job.maintenance_status(data_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    refused = research_command_refusal(args)
    if refused is not None:
        # Before maintenance mode and before any session: on the production
        # volume a hold would write the production marker and log (#781;
        # #782 review 6895006123 3).
        print(
            json.dumps(
                {"status": "refused", "error": refused}, ensure_ascii=False, indent=2
            )
        )
        sys.exit(2)
    guarded = maintenance_guarded(args)
    if guarded in DAILY_WINDOW_REFUSED and (problem := daily_window_problem(guarded)):
        print(
            f"{guarded}: 台北 21:15～23:30 接近或在 daily 時段，不起跑；請在 23:30 後再跑"
            f"（{problem}）。",
            file=sys.stderr,
        )
        sys.exit(scheduled_job.MAINTENANCE_REFUSED_EXIT)
    if not guarded:
        run_command(args, parser)
        return
    try:
        with scheduled_job.MaintenanceHold(
            scheduled_job.resolve_data_dir(str(DATA_DIR)),
            guarded,
            reason=" ".join(sys.argv[1:]),
        ):
            print(MAINTENANCE_HINT.format(command=guarded), file=sys.stderr, flush=True)
            run_command(args, parser)
    except scheduled_job.MaintenanceRefused as exc:
        print(exc, file=sys.stderr)
        sys.exit(scheduled_job.MAINTENANCE_REFUSED_EXIT)
    except scheduled_job.MaintenanceLost as exc:
        print(f"{guarded}: stopped, maintenance mode was lost: {exc}", file=sys.stderr)
        sys.exit(scheduled_job.MAINTENANCE_LOST_EXIT)


RESEARCH_REVENUE_COMMANDS = {"transfers", "company-classify", "company-backfill"}


def research_command_refusal(args: argparse.Namespace) -> str | None:
    """Why a research-database-only command may not run here; None otherwise.

    ``fundamentals xbrl-apply`` (#781), ``xbrl-revenue`` (#1647),
    ``statements-apply`` (#1083), ``xbrl-notes-apply`` (#1466), the revenue
    commands of #782, ``valuation backfill`` (#1075), ``sbl-daytrade backfill``
    (#1089), ``trading-notices backfill`` (#1090), ``trade-count reread``
    (#1094), ``insider backfill`` (#1133), ``decisions backfill`` (#1273),
    ``events reread`` (#1277), ``reduction-terms backfill`` (#1322),
    ``management-changes backfill`` (#1324), ``securities-lending
    trades-backfill`` (#1328), ``taifex-daily backfill`` (#1333),
    ``taifex-daily large-traders`` (#1336), ``margin-ratio backfill`` (#1374),
    ``fund-flows`` (#1422), ``block-trades backfill`` (#1436), ``warrants
    backfill`` (#1443), ``governance-evaluations backfill`` (#1447),
    ``research-slim`` (#1442), ``io-tables backfill`` (#1453),
    ``occupation-survey backfill`` (#1487), ``patent-gazette`` (#1522),
    ``commodity-prices backfill`` (#1559), ``trademark-gazette`` (#1748),
    ``us-patents`` (#1747), ``industry-macro apply`` (#1776) and
    ``finmind-insti plan``／``apply`` (#1755).
    """

    if args.command == "fundamentals" and args.fundamentals_command in {
        "xbrl-apply",
        "xbrl-revenue",
        "statements-apply",
        "xbrl-notes-apply",
    }:
        return xbrl_research_refusal(DB_PATH)
    if args.command == "filings" and args.filings_command != "fetch":
        # plan and coverage only read, but only the research DB has the history.
        return xbrl_research_refusal(DB_PATH)
    if args.command == "industry-macro" and args.industry_macro_command == "apply":
        # fetch opens no database and may run anywhere.
        return xbrl_research_refusal(DB_PATH)
    if args.command == "revenue" and args.revenue_command in RESEARCH_REVENUE_COMMANDS:
        return monthly_revenue_refusal(DB_PATH)
    if args.command == "events" and args.events_command == "reread":
        return xbrl_research_refusal(DB_PATH)
    if args.command == "finmind-insti" and args.finmind_insti_command != "fetch":
        # fetch opens no DB, so it can run while the research volume is in use.
        return xbrl_research_refusal(DB_PATH)
    if args.command == "fund-holdings" and args.fund_holdings_command == "backfill":
        return xbrl_research_refusal(DB_PATH)
    if args.command in {
        "valuation",
        "sbl-daytrade",
        "trading-notices",
        "trade-count",
        "insider",
        "decisions",
        "reduction-terms",
        "management-changes",
        "securities-lending",
        "taifex-daily",
        "margin-ratio",
        "fund-flows",
        "block-trades",
        "warrants",
        "governance-evaluations",
        "research-slim",
        "io-tables",
        "occupation-survey",
        "patent-gazette",
        "us-patents",
        "commodity-prices",
        "trademark-gazette",
    }:
        return xbrl_research_refusal(DB_PATH)
    return None


def backfill_command(args: argparse.Namespace) -> str | None:
    """The name of a command that asks the official hosts for history (Issue #692).

    These keep at least ``BACKFILL_HOST_INTERVAL_SECONDS`` between two requests
    to any one host; the daily (and its catch-up) keeps the per-host intervals.
    """

    if args.command in {"backfill", "trading-halts"}:
        return args.command
    if args.command == "corporate-actions" and args.actions_command == "sync":
        return "corporate-actions sync"
    if args.command == "fundamentals" and args.fundamentals_command in {
        "xbrl-fetch",
        "statements-check-fetch",
    }:
        return f"fundamentals {args.fundamentals_command}"
    for command, sub in (
        ("events", "events_command"),
        ("fundamentals", "fundamentals_command"),
        ("revenue", "revenue_command"),
        ("valuation", "valuation_command"),
        ("sbl-daytrade", "sbl_daytrade_command"),
        ("trading-notices", "trading_notices_command"),
        ("insider", "insider_command"),
        ("reduction-terms", "reduction_terms_command"),
        ("taifex-daily", "taifex_daily_command"),
        ("margin-ratio", "margin_ratio_command"),
        ("block-trades", "block_trades_command"),
        ("warrants", "warrants_command"),
    ):
        if args.command == command and getattr(args, sub, None) == "backfill":
            return f"{command} backfill"
    if (
        args.command == "securities-lending"
        and args.securities_lending_command == "trades-backfill"
    ):
        return "securities-lending trades-backfill"
    if args.command == "index-bars" and args.index_bars_command in {
        "backfill",
        "futures-history",
    }:
        return f"index-bars {args.index_bars_command}"
    return None


def run_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Run one command; a backfill holds the 3-second floor only while it runs.

    The floor is a process-wide value (sources.set_minimum_host_interval), so
    it is restored when the command returns or raises (#701 review): nothing
    after it in the same process (another command, the next test) keeps it.
    """

    if not backfill_command(args):
        _run_command(args, parser)
        return
    previous = set_minimum_host_interval(BACKFILL_HOST_INTERVAL_SECONDS)
    try:
        _run_command(args, parser)
    finally:
        set_minimum_host_interval(previous)


def run_quarterly_statements(
    args: argparse.Namespace, parser: argparse.ArgumentParser
) -> dict:
    """``quarterly-statements season|pages`` (Issue #1643, B).

    Both ask the new MOPS site one request at a time, so both hold the statements
    job's lock (``<data>/locks/statements.lock`` beside the database): a 2026Q2
    ``pages`` run by hand and the 09:10 job never ask it side by side.  Under the
    job (``STOCK_JOB_LOCK`` set) the job holds it already.
    """

    from pathlib import Path

    from app.db import SessionLocal

    from . import quarterly_statements_season as season
    from .quarterly_fundamentals import Quarter

    command = args.quarterly_statements_command
    if command == "pages":
        wanted = tuple(name.strip() for name in args.pages.split(",") if name.strip())
        if not {"balance", "income"} <= set(wanted) or not set(wanted) <= {
            "balance",
            "income",
            "cash_flow",
        }:
            parser.error("--pages must hold balance and income, and may add cash_flow")
        try:
            quarter = Quarter.parse(args.quarter)
        except ValueError as exc:
            parser.error(str(exc))
    lock = None
    if not os.environ.get(scheduled_job.JOB_LOCK_ENV) and not getattr(
        args, "plan", False
    ):
        lock = scheduled_job.FileLock(
            Path(DB_PATH).parent / "locks" / "statements.lock"
        )
        if not lock.acquire():
            return {"status": "already_running", "lock": str(lock.path)}
    try:
        # A database at the code head skips init_db's whole-database integrity
        # check (minutes a day on the production database, #1643 decision 7858305177).
        ensure_schema(session_factory=SessionLocal, migrate=init_db)
        with SessionLocal() as db:
            if command == "season":
                today = (
                    date.fromisoformat(args.date)
                    if args.date
                    else datetime.now(season.TAIPEI).date()
                )
                return season.run_season(db, today, max_requests=args.max_requests)
            result = season.run_pages(
                db,
                quarter,
                wanted,
                datetime.now(season.TAIPEI).date(),
                max_requests=args.max_requests,
                plan_only=args.plan,
            )
            return {**result, "rows": season.row_counts(db, quarter)}
    finally:
        if lock is not None:
            lock.release()


def _run_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.command == "init-db":
        init_db()
        result = {"status": "success"}
    elif args.command == "analyze":
        result = analyze()
    elif args.command == "evaluate":
        result = evaluate(force=args.force)
    elif args.command == "collect":
        result = collect(parse_date(args.run_date), months_back=args.months_back)
    elif args.command == "backfill":
        # Else chunked_backfill's own update, once at its end (#1978).
        with news_list_updated_once(None) if args.skip_news_list else nullcontext():
            result = chunked_backfill(
                date.fromisoformat(args.start_date),
                date.fromisoformat(args.end_date),
                scope=args.scope,
                force=args.force,
            )
    elif args.command == "market-summary":
        start, end = (
            date.fromisoformat(args.start_date),
            date.fromisoformat(args.end_date),
        )
        if end < start:
            parser.error("--to must not be before --from")
        result = backfill_market_summaries(start, end, force=args.force)
    elif args.command == "schedule-runs":
        result = list_schedule_runs(args.limit, parse_date(args.run_date))
    elif args.command == "backtest":
        result = backtest(
            date.fromisoformat(args.start_date), date.fromisoformat(args.end_date)
        )
    elif args.command == "indicators":
        result = run_indicator_batch(parse_date(args.run_date), rebuild=args.rebuild)
    elif args.command == "candidates":
        # The notes' outcome is only notes_status: the exit code follows the list.
        result = notes_after_candidates(
            run_candidates(parse_date(args.run_date)), skip=args.skip_notes
        )
    elif args.command == "track-plans":
        result = run_plan_tracking(parse_date(args.run_date))
    elif args.command == "premarket-score":
        result = run_premarket_score(parse_date(args.run_date), dry_run=args.dry_run)
    elif args.command == "ai-list-score":
        result = run_ai_list_score(parse_date(args.run_date), dry_run=args.dry_run)
    elif args.command == "ai-short-score":
        result = run_ai_short_score(parse_date(args.run_date), dry_run=args.dry_run)
    elif args.command == "ai-list-open-check":
        result = run_ai_list_open_check(parse_date(args.run_date), dry_run=args.dry_run)
    elif args.command == "strategy-levels":
        result = run_strategy_levels(parse_date(args.run_date))
    elif args.command == "action-tiers":
        result = run_action_tiers(parse_date(args.run_date))
    elif args.command == "theme-heat":
        since, until = parse_date(args.since), parse_date(args.until)
        if until is not None and since is None:
            parser.error("theme-heat 的 --until 要搭配 --since")
        if since is not None:
            result = run_theme_heat_range(since, until or since, weekly=args.weekly)
        elif args.run_date:
            result = run_theme_heat(parse_date(args.run_date))
        else:
            parser.error("theme-heat 要 --date 或 --since")
    elif args.command == "workbench-flow":
        since, until = parse_date(args.since), parse_date(args.until)
        if until is not None and since is None:
            parser.error("workbench-flow 的 --until 要搭配 --since")
        if since is not None and args.run_date:
            parser.error("workbench-flow 的 --date 與 --since 擇一")
        if since is not None:
            result = run_workbench_flow_range(since, until)
        elif args.run_date:
            result = run_workbench_flow(parse_date(args.run_date))
        else:
            parser.error("workbench-flow 要 --date 或 --since")
    elif args.command == "rank-snapshot":
        if args.backfill == bool(args.run_date):
            parser.error("rank-snapshot 要 --date 或 --backfill，擇一")
        if args.apply and not args.backfill:
            parser.error("rank-snapshot 的 --apply 要搭配 --backfill")
        if args.backfill:
            result = run_rank_snapshot_backfill(apply=args.apply)
        else:
            result = run_rank_snapshot(parse_date(args.run_date))
    elif args.command == "strategy-lists" and args.strategy_lists_command == "backfill":
        if args.sessions < 1:
            parser.error("strategy-lists backfill 的 --sessions 要 ≥ 1")
        runners = {"h2": backfill_h2, "x4": backfill_x4}
        keys = ("h2", "x4") if args.strategy == "all" else (args.strategy,)
        until = parse_date(args.until)
        runs = [runners[key](until, args.sessions, force=args.force) for key in keys]
        result = {
            "status": "success"
            if all(run["status"] == "success" for run in runs)
            else "failed",
            "strategies": runs,
        }
    elif args.command == "theme-discovery":
        result = run_theme_discovery(
            date.fromisoformat(args.run_date), ai=not args.no_ai
        )
    elif args.command in {"candidate-pool", "short-pool"}:
        pool_date = date.fromisoformat(args.run_date)
        short = args.command == "short-pool"
        if args.phase == "evening":
            if args.now:
                parser.error(f"{args.command} 的 --now 只給 --phase morning")
            evening_runner = run_short_pool if short else run_candidate_pool
            result = evening_runner(pool_date, dry_run=args.dry_run)
        else:
            try:
                moment = _utc_naive_moment(args.now)
            except ValueError:
                parser.error(
                    f"{args.command} 的 --now 要是 ISO 8601，收到 {args.now!r}"
                )
            morning_runner = run_short_morning_pool if short else run_morning_pool
            result = morning_runner(pool_date, moment, dry_run=args.dry_run)
    elif args.command == "news-project":
        result = run_news_project()
    elif args.command == "trading-calendar":
        result = run_trading_calendar(years=args.years)
    elif args.command == "no-trade-days":
        result = run_no_trade_days(parse_date(args.start), parse_date(args.end))
    elif args.command == "trading-halts":
        result = run_trading_halts(
            date.fromisoformat(args.start),
            date.fromisoformat(args.end) if args.end else None,
            reasons=args.reasons,
        )
    elif args.command == "margin-lists":
        result = run_margin_lists(parse_date(args.start), parse_date(args.end))
    elif args.command == "candidate-notes":
        if args.limit is not None and args.limit < 1:
            parser.error("--limit must be at least 1")
        result = run_candidate_notes_batch(
            parse_date(args.run_date), dry_run=args.dry_run, limit=args.limit
        )
    elif args.command == "themes" and args.themes_command == "verify":
        try:
            since = parse_date(args.since)
        except ValueError:
            parser.error("--since must be YYYY-MM-DD")
        result = verify_themes(
            args.file,
            theme_ids=args.theme_ids,
            since=since,
            pages_dir=args.pages_dir,
            save_dir=args.save_dir,
        )
    elif args.command == "themes":
        result = sync_themes(args.file)
    elif args.command == "industry":
        if args.rescore_days < 0 or (args.rescore_days and not args.apply):
            parser.error("--rescore-days needs --apply and must not be negative")
        result = run_industry_repair(apply=args.apply, rescore_days=args.rescore_days)
    elif (
        args.command == "instruments"
        and args.instruments_command == "backfill-unmatched"
    ):
        result = run_unmatched_backfill(apply=args.apply)
    elif args.command == "events" and args.events_command == "backfill":
        result = run_event_backfill(
            date.fromisoformat(args.start_date),
            date.fromisoformat(args.end_date),
            only_missing=args.only_missing,
            dry_run=args.dry_run,
        )
    elif args.command == "events" and args.events_command == "reread":
        result = run_events_reread(
            args.start_date,
            args.end_date,
            reapply=args.reapply,
            fallback_raw_dir=args.fallback_raw_dir,
            db_path=DB_PATH,
        )
    elif args.command == "fundamentals" and args.fundamentals_command == "backfill":
        result = run_fundamental_backfill(args.quarters, args.end_quarter)
    elif args.command == "fundamentals" and args.fundamentals_command == "xbrl-fetch":
        result = run_xbrl_fetch(args.dir, args.start, args.end)
    elif (
        args.command == "fundamentals"
        and args.fundamentals_command == "foreign-deadlines"
    ):
        result = run_foreign_deadline_recompute(args.apply)
    elif args.command == "fundamentals" and args.fundamentals_command == "xbrl-apply":
        result = run_xbrl_apply(
            args.dir,
            args.start,
            args.end,
            dry_run=args.dry_run,
            exclude_file=args.exclude_file,
        )
    elif args.command == "fundamentals" and args.fundamentals_command == "xbrl-revenue":
        result = run_xbrl_revenue(args.dir, args.start, args.end, dry_run=args.dry_run)
    elif (
        args.command == "fundamentals"
        and args.fundamentals_command == "statements-check-fetch"
    ):
        result = run_check_fetch(args.dir, args.start, args.end)
    elif (
        args.command == "fundamentals"
        and args.fundamentals_command == "statements-apply"
    ):
        result = run_statements_apply(
            args.dir,
            args.start,
            args.end,
            dry_run=args.dry_run,
            exclude_file=args.exclude_file,
        )
    elif (
        args.command == "fundamentals"
        and args.fundamentals_command == "xbrl-notes-apply"
    ):
        result = run_notes_apply(
            args.dir,
            args.start,
            args.end,
            only_q4=args.only_q4,
            dry_run=args.dry_run,
        )
    elif args.command == "valuation" and args.valuation_command == "backfill":
        result = run_valuation_backfill(
            args.start,
            args.end,
            feeds=args.feed,
            reapply=args.reapply,
            fallback_raw_dir=args.fallback_raw_dir,
        )
    elif args.command == "sbl-daytrade" and args.sbl_daytrade_command == "backfill":
        result = run_sbl_daytrade_backfill(
            args.start, args.end, feeds=args.feed, reapply=args.reapply
        )
    elif (
        args.command == "trading-notices" and args.trading_notices_command == "backfill"
    ):
        result = run_trading_notices_backfill(
            args.start_month,
            args.end_month,
            feeds=args.feed,
            reapply=args.reapply,
            max_requests=args.max_requests,
        )
    elif args.command == "filings" and args.filings_command == "plan":
        result = report_filings.run_plan(args.dir)
    elif args.command == "filings" and args.filings_command == "fetch":
        result = report_filings.run_fetch(args.dir, args.max_requests)
    elif args.command == "filings" and args.filings_command == "write":
        result = report_filings.run_write(
            args.dir, dry_run=args.dry_run, accept_names=args.accept_names
        )
    elif args.command == "filings" and args.filings_command == "coverage":
        result = report_filings.run_coverage()
    elif args.command == "insider" and args.insider_command == "backfill":
        result = run_insider_backfill(
            args.start,
            args.end,
            feeds=args.feed,
            markets=args.market,
            reapply=args.reapply,
        )
    elif args.command == "decisions" and args.decisions_command == "backfill":
        result = run_decisions_backfill(
            args.start,
            args.end,
            reapply=args.reapply,
            fallback_raw_dir=args.fallback_raw_dir,
            db_path=DB_PATH,
        )
    elif (
        args.command == "reduction-terms" and args.reduction_terms_command == "backfill"
    ):
        result = run_reduction_terms_backfill(
            args.start,
            args.end,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif (
        args.command == "securities-lending"
        and args.securities_lending_command == "trades-backfill"
    ):
        result = run_lending_trades_backfill(
            args.first_month,
            args.last_month,
            feeds=args.feed,
            force=args.force,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif args.command == "warrants" and args.warrants_command == "backfill":
        result = run_warrants_backfill(
            args.end,
            fallback_raw_dir=args.fallback_raw_dir,
            reapply=args.reapply,
            db_path=DB_PATH,
        )
    elif (
        args.command == "governance-evaluations"
        and args.governance_command == "backfill"
    ):
        result = run_governance_backfill(
            args.first_edition,
            args.last_edition,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif args.command == "research-slim":
        result = run_research_slim(
            dry_run=args.dry_run, batch=args.batch_size, db_path=DB_PATH
        )
    elif args.command == "io-tables" and args.io_tables_command == "backfill":
        result = run_io_backfill(
            args.first_year,
            args.last_year,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif (
        args.command == "occupation-survey"
        and args.occupation_survey_command == "backfill"
    ):
        result = run_occupation_backfill(
            args.first_year,
            args.last_year,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif args.command == "finmind-insti" and args.finmind_insti_command == "plan":
        result = run_finmind_insti_plan(args.dir, db_path=DB_PATH)
    elif args.command == "finmind-insti" and args.finmind_insti_command == "fetch":
        result = run_finmind_insti_fetch(args.dir, max_requests=args.max_requests)
    elif args.command == "finmind-insti" and args.finmind_insti_command == "apply":
        result = run_finmind_insti_apply(
            args.dir, dry_run=args.dry_run, db_path=DB_PATH
        )
    elif args.command == "us-patents" and args.us_patents_command == "fetch":
        result = run_us_patents_fetch(args.dir, again=args.again, db_path=DB_PATH)
    elif args.command == "us-patents" and args.us_patents_command == "name-map":
        result = run_us_patents_name_map(
            args.dir, manual=args.manual, chinese=args.chinese_map, db_path=DB_PATH
        )
    elif args.command == "us-patents" and args.us_patents_command == "apply":
        result = run_us_patents_apply(
            args.dir,
            replace=args.replace,
            rematch_only=args.rematch,
            dry_run=args.dry_run,
            db_path=DB_PATH,
        )
    elif args.command == "us-patents" and args.us_patents_command == "drop-zips":
        result = run_us_patents_drop_zips(args.dir, db_path=DB_PATH)
    elif args.command == "patent-gazette" and args.patent_gazette_command == "fetch":
        result = run_patent_fetch(
            args.dir,
            first_year=args.first_year,
            last_year=args.last_year,
            issues=args.issue,
            recheck=args.recheck,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif args.command == "patent-gazette" and args.patent_gazette_command == "name-map":
        result = run_patent_name_map(
            args.dir,
            manual=args.manual,
            out=args.out,
            heads=args.heads,
            heads_out=args.heads_out,
            part=args.part,
            db_path=DB_PATH,
        )
    elif (
        args.command == "commodity-prices"
        and args.commodity_prices_command == "backfill"
    ):
        result = run_commodity_backfill(
            files=args.file,
            reapply=args.reapply,
            max_requests=args.max_requests,
            log_path=args.request_log,
            db_path=DB_PATH,
        )
    elif args.command == "industry-macro" and args.industry_macro_command == "fetch":
        result = run_macro_fetch(
            args.dir,
            files=args.file,
            again=args.again,
            max_requests=args.max_requests,
        )
    elif args.command == "industry-macro" and args.industry_macro_command == "apply":
        result = run_macro_apply(args.dir, files=args.file, db_path=DB_PATH)
    elif args.command == "patent-gazette" and args.patent_gazette_command == "apply":
        result = run_patent_apply(
            args.dir,
            name_map=args.name_map,
            first_year=args.first_year,
            last_year=args.last_year,
            rematch=args.rematch,
            db_path=DB_PATH,
        )
    elif (
        args.command == "trademark-gazette"
        and args.trademark_gazette_command == "fetch"
    ):
        result = run_trademark_fetch(
            args.dir,
            first_year=args.first_year,
            last_year=args.last_year,
            issues=args.issue,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif (
        args.command == "trademark-gazette"
        and args.trademark_gazette_command == "apply"
    ):
        result = run_trademark_apply(
            args.dir,
            name_map=args.name_map,
            first_year=args.first_year,
            last_year=args.last_year,
            rematch=args.rematch,
            db_path=DB_PATH,
        )
    elif args.command == "block-trades" and args.block_trades_command == "backfill":
        result = run_block_trades_backfill(
            args.start,
            args.end,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif (
        args.command == "taifex-daily" and args.taifex_daily_command == "large-traders"
    ):
        result = run_large_traders_backfill(
            args.first_month,
            args.last_month,
            feeds=args.feed,
            db_path=DB_PATH,
        )
    elif args.command == "margin-ratio" and args.margin_ratio_command == "backfill":
        result = run_margin_ratio_backfill(
            args.first_quarter,
            args.last_quarter,
            feeds=args.feed,
            reapply=args.reapply,
            dry_run=args.dry_run,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif args.command == "taifex-daily" and args.taifex_daily_command == "backfill":
        result = run_taifex_daily_backfill(
            args.first_month,
            args.last_month,
            feeds=args.feed,
            reapply=args.reapply,
            max_requests=args.max_requests,
            db_path=DB_PATH,
        )
    elif (
        args.command == "management-changes"
        and args.management_changes_command == "backfill"
    ):
        result = run_management_changes_backfill(
            args.start,
            args.end,
            reapply=args.reapply,
            db_path=DB_PATH,
        )
    elif args.command == "fund-flows" and args.fund_flows_command == "backfill":
        result = run_fund_flows_backfill(
            args.start, args.end, args.feed, db_path=DB_PATH
        )
    elif args.command == "fund-flows" and args.fund_flows_command == "reread":
        result = run_fund_flows_reread(
            args.fallback_raw_dir, args.start, args.end, db_path=DB_PATH
        )
    elif args.command == "fund-flows" and args.fund_flows_command == "coverage":
        result = run_fund_flows_coverage(db_path=DB_PATH)
    elif args.command == "fund-holdings" and args.fund_holdings_command == "backfill":
        result = run_fund_holdings_backfill(args.start, args.end, args.disclosure)
    elif args.command == "fund-holdings" and args.fund_holdings_command == "collect":
        result = run_fund_holdings_collect()
    elif args.command == "fund-holdings" and args.fund_holdings_command == "reread":
        result = run_fund_holdings_reread(args.fallback_raw_dir, args.start, args.end)
    elif args.command == "revenue" and args.revenue_command == "backfill":
        result = run_revenue_backfill(args.months, args.end_month)
    elif args.command == "revenue" and args.revenue_command == "transfers":
        result = run_revenue_transfers(args.apply, DB_PATH)
    elif args.command == "revenue" and args.revenue_command == "company-classify":
        result = run_revenue_company_classify(args.plan, args.max_requests, DB_PATH)
    elif args.command == "revenue" and args.revenue_command == "company-backfill":
        result = run_revenue_company_backfill(args.plan, args.max_requests, DB_PATH)
    elif args.command == "trade-count" and args.trade_count_command == "reread":
        result = run_trade_count_reread(
            args.start_date,
            args.end_date,
            fallback_raw_dir=args.fallback_raw_dir,
            db_path=DB_PATH,
        )
    elif args.command == "quarterly-statements":
        result = run_quarterly_statements(args, parser)
    elif args.command == "index-bars" and args.index_bars_command == "backfill":
        result = run_index_bar_backfill(
            args.from_month, args.to_month, force=args.force
        )
    elif args.command == "index-bars" and args.index_bars_command == "us-collect":
        result = run_us_collect(
            session=date.fromisoformat(args.date) if args.date else None,
            force=args.force,
            trigger=args.trigger,
            skip_reason=args.skip_reason,
        )
    elif args.command == "index-bars" and args.index_bars_command == "adr-collect":
        from .us_adr_bars import run_adr_collect

        result = run_adr_collect(
            session=date.fromisoformat(args.date) if args.date else None,
            force=args.force,
            trigger=args.trigger,
            skip_reason=args.skip_reason,
        )
    elif args.command == "index-bars" and args.index_bars_command == "futures-history":
        result = run_futures_history(args.from_month, args.to_month, force=args.force)
    elif args.command == "index-bars" and args.index_bars_command == "futures-collect":
        result = run_futures_collect()
    elif args.command == "index-bars" and args.index_bars_command == "futures-night":
        result = run_futures_night(
            args.date,
            args.month,
            force=args.force,
            trigger=args.trigger,
            skip_reason=args.skip_reason,
        )
    elif args.command == "corporate-actions":
        if args.actions_command == "sync":
            result = run_corporate_action_sync(
                date.fromisoformat(args.start_date),
                date.fromisoformat(args.end_date),
                apply=args.apply,
            )
        elif args.actions_command == "reprice":
            result = run_corporate_action_reprice(apply=args.apply)
        elif args.actions_command == "reductions":
            from .reduction_factors import run_reduction_factors

            result = run_reduction_factors(
                as_of=parse_date(args.as_of), apply=args.apply
            )
        elif args.actions_command == "rebuild":
            result = run_corporate_action_rebuild(
                args.run_id, group_scores_from=parse_date(args.group_scores_from)
            )
        else:
            result = run_corporate_action_check(
                parse_date(args.start_date), parse_date(args.end_date)
            )
    elif args.command == "instruments":
        if args.rescore_days < 0 or (args.rescore_days and not args.apply):
            parser.error("--rescore-days needs --apply and must not be negative")
        if not 0 < args.max_status_share <= 1:
            parser.error("--max-status-share must be in (0, 1]")
        result = run_instrument_repair(
            apply=args.apply,
            include_delisted=args.include_delisted,
            rescore_days=args.rescore_days,
            max_status_share=args.max_status_share,
        )
    elif args.command == "chips" and args.chips_command == "provenance":
        result = run_fill_provenance(apply=args.apply)
    elif args.command == "chips" and args.chips_command == "short-balance":
        start = parse_date(args.start_date)
        end = parse_date(args.end_date)
        if start and end and end < start:
            parser.error("--end-date must not be before --start-date")
        result = run_fill_short_balance(start, end, apply=args.apply)
    elif args.command == "chips":
        start = date.fromisoformat(args.start_date)
        end = date.fromisoformat(args.end_date) if args.end_date else start
        if end < start:
            parser.error("--end-date must not be before --start-date")
        result = run_revise_institutional(start, end, apply=args.apply)
    elif args.command == "news":
        result = run_news_batch(parse_date(args.run_date))
    elif args.command == "news-llm":
        if args.limit < 1:
            parser.error("--limit must be at least 1")
        result = run_news_llm_batch(
            parse_date(args.run_date), limit=args.limit, dry_run=args.dry_run
        )
    else:
        if args.skip_reason:
            result = record_preflight_skip(
                parse_date(args.run_date),
                reason=args.skip_reason,
                trigger=args.trigger,
            )
        else:
            result = run_daily(
                parse_date(args.run_date),
                months_back=args.months_back,
                trigger=args.trigger,
                force=args.force,
                catchup_sessions=args.catchup_sessions,
            )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "daily":
        sys.exit(DAILY_EXIT_CODES.get(str(result.get("status")), 1))
    if args.command in {"news-llm", "candidate-notes"}:
        sys.exit(NEWS_LLM_EXIT_CODES.get(str(result.get("status")), 1))
    if args.command in {
        "candidates",
        "track-plans",
        "premarket-score",
        "ai-list-score",
        "ai-short-score",
        "market-summary",
        "strategy-levels",
        "trading-calendar",
        "action-tiers",
        "news-project",
        "theme-heat",
        "workbench-flow",
        "rank-snapshot",
        "theme-discovery",
        "strategy-lists",
        "candidate-pool",
        "short-pool",
    } and result.get("status") not in {
        "success",
        "no_data",
    }:
        raise SystemExit(1)
    if (
        args.command in {"margin-lists", "no-trade-days", "trading-halts"}
        and result.get("status") != "success"
    ):
        raise SystemExit(2 if result.get("status") == "partial" else 1)
    if args.command == "index-bars" and args.index_bars_command in (
        "us-collect",
        "adr-collect",
    ):
        sys.exit(US_COLLECT_EXIT_CODES.get(str(result.get("status")), 1))
    if args.command == "quarterly-statements":
        sys.exit(QUARTERLY_STATEMENTS_EXIT_CODES.get(str(result.get("status")), 1))
    if args.command == "index-bars" and args.index_bars_command == "futures-night":
        sys.exit(FUTURES_NIGHT_EXIT_CODES.get(str(result.get("status")), 1))
    if (
        args.command in {"revenue", "trading-notices"}
        and result.get("status") == "refused"
    ):
        raise SystemExit(2)
    if (
        args.command
        in {
            "fundamentals",
            "revenue",
            "index-bars",
            "valuation",
            "sbl-daytrade",
            "trading-notices",
            "insider",
        }
        and result.get("status") != "success"
    ):
        raise SystemExit(2 if result.get("status") == "partial" else 1)
    if (
        args.command == "events"
        and args.events_command == "reread"
        and result.get("status") != "success"
    ):
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "reduction-terms" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "management-changes" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "securities-lending" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "margin-ratio" and result.get("status") not in {
        "success",
        "dry_run",
    }:
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "block-trades" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "warrants" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "governance-evaluations" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "research-slim" and result.get("status") not in {
        "success",
        "dry_run",
    }:
        raise SystemExit(2 if result.get("status") == "refused" else 1)
    if args.command == "io-tables" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "occupation-survey" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "patent-gazette" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "trademark-gazette" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "finmind-insti" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "us-patents" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "industry-macro" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "commodity-prices" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "taifex-daily" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "decisions" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "fund-holdings" and result.get("status") not in {
        "success",
        "no_data",
    }:
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "fund-flows" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "trade-count" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") in {"partial", "refused"} else 1)
    if args.command == "filings" and result.get("status") != "success":
        # 2 is "refused" (not the research DB); 3 a fetch to run again.
        raise SystemExit(3 if result.get("status") == "partial" else 1)
    if args.command == "chips" and result.get("status") != "success":
        raise SystemExit(2 if result.get("status") == "partial" else 1)
    if (
        args.command in {"themes", "industry", "instruments"}
        and isinstance(result, dict)
        and result.get("status") == "failed"
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
