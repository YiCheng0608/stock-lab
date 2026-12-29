"""Ordered Alembic revision ids, the one definition of the migration chain.

Imports nothing and does no I/O, so the worker and the Alembic environment can load it
without app.config, whose import-time mkdir creates the configured data/raw directories.
Append the new head here together with its alembic/versions file.
"""

REVISIONS = (
    "0001_schema_v1",
    "0002_instrument_exchange_key",
    "0003_backtest_run_metadata",
    "0004_product_news_themes",
    "0005_news_temporal_contract",
    "0006_news_json_defaults",
    "0007_turnover_availability",
    "0008_portfolio_share_integer",
    "0009_strategy_formula_version",
    "0010_technical_indicators",
    "0011_schedule_runs",
    "0012_news_llm",
    "0013_candidates",
    "0014_theme_suggestions",
    "0015_candidate_llm_notes",
    "0016_group_score_archive",
    "0017_tracking_plans",
    "0018_market_summaries",
    "0019_strategy_levels",
    "0020_trading_calendar",
    "0021_chip_source_groups",
    "0022_margin_lists",
    "0023_settlement_tracking_rules",
    "0024_ingestion_run_indexes",
    "0025_no_trade_days",
    "0026_projection_snapshots",
    "0027_emerging_issuers",
    "0028_monthly_revenues",
    "0029_market_bar_ohlc_nullable",
    "0030_trading_halts",
    "0031_drop_theme_suggestions",
    "0032_preopen_news_checks",
    "0033_mainstream_lists",
    "0034_h2_lists",
    "0035_strategy_lists",
    "0036_theme_heat",
    "0037_theme_clusters",
    "0038_futures_night_bars",
    "0039_candidate_pool",
    "0040_premarket_ai",
    "0041_valuation_shares",
    "0042_quarterly_statements",
    "0051_ai_list",
    # 0052 is #1149's (#1147 決定 7238340331).
    "0053_ai_list_scores",
    # 0043 to 0050 are the research database's queued migrations (#1145); they
    # come after 0053.
    "0043_sbl_day_trade",
    "0044_trading_notices",
    "0045_market_bar_trade_count",
    "0046_report_filings",
    "0047_foreign_holdings",
    "0048_insider_filings",
    "0049_index_constituents",
    "0050_quarterly_statement_debt",
    # 0052 (#1149) comes after the research database's queued ones.
    "0052_index_constituent_changes",
    # 0054 (#1148): AI list plans and open checks, after the head of the day.
    "0054_ai_list_plans",
    # 0055 (#1230): list_kind on the AI list tables.
    "0055_ai_list_kind",
    # 0056 (#1257): seven quarterly_statements columns.
    "0056_quarterly_statement_expenses",
    # 0057 (#1273): corporate_decisions.
    "0057_corporate_decisions",
    # 0058 (#1312): fund_holdings.
    "0058_fund_holdings",
    # 0059 (#1322): capital_reduction_terms.
    "0059_capital_reduction_terms",
    # 0060 (#1324): management_changes.
    "0060_management_changes",
    # 0061 (#1328): securities_lending_trades, securities_lending_fee_changes.
    "0061_securities_lending_trades",
    # 0062 (#1330): director_shortfall_monthly.
    "0062_director_shortfall",
    # 0063 (#1333): stock_futures_daily, option_daily_summary, taifex_contracts.
    "0063_taifex_daily",
    # 0064 (#1336): large_trader_positions.
    "0064_large_trader_positions",
    # 0065 (#1374): margin_ratio_adjustments.
    "0065_margin_ratio_adjustments",
    # 0066 (#1381): quarterly_statements working capital lines.
    "0066_quarterly_statement_working_capital",
    # 0067 (#1422): fund_flows_monthly, fund_events.
    "0067_fund_flows",
    # 0068 (#1436): block_trades.
    "0068_block_trades",
    # 0069 (#1443): warrants, warrant_underlying_daily.
    "0069_tpex_warrants",
    # 0070 (#1447): governance_evaluations.
    "0070_governance_evaluations",
    # 0071 (#1442): drop the indexes another index of the table covers.
    "0071_drop_redundant_indexes",
    # 0072 (#1453): io_flows, io_sectors.
    "0072_io_tables",
    # 0073 (#1456): quarterly_statements contract liabilities and advance receipts.
    "0073_quarterly_statement_contract_liabilities",
    # 0074 (#1463): quarterly_statements property, plant and equipment, and
    # investment property.
    "0074_quarterly_statement_real_estate",
    # 0075 (#1466): xbrl_investees, xbrl_mainland_investees, xbrl_text_blocks.
    "0075_xbrl_notes",
    # 0076 (#1487): occupation_employment.
    "0076_occupation_employment",
    # 0077 (#1508): user_settings.
    "0077_user_settings",
    # 0078 (#1522): patent_grants.
    "0078_patent_grants",
    # 0079 (#1559): commodity_prices.
    "0079_commodity_prices",
    # 0080 (#1603): notify_sends.
    "0080_notify_sends",
    # 0081 (#1668): perf_rollups.
    "0081_perf_rollups",
    # 0082 (#1717): workbench_flows.
    "0082_workbench_flows",
    # 0083 (#1748): trademark_registrations.
    "0083_trademark_registrations",
    # 0084 (#1747): us_patents, us_patent_assignees, us_patent_classes,
    # us_patent_citations.
    "0084_us_patents",
    # 0085 (#1776): industry_macro_monthly, country_etf_daily.
    "0085_industry_macro",
    # 0086 (#1755): finmind_institutional_daily.
    "0086_finmind_institutional",
    # 0087 (#1792): us_adr_daily.
    "0087_us_adr_daily",
    # 0088 (#1848): group_rank_snapshots.
    "0088_group_rank_snapshots",
    # 0089 (#1869): the partial index of the news without an event that name a theme.
    "0089_news_feed_themes_index",
    # 0090 (#1978): news_list_entries, news_list_totals, news_item_symbols, news_list_state.
    "0090_news_list",
)
# The instrument identity gates match 0002 onward and never 0001.
INSTRUMENT_IDENTITY_REVISIONS = REVISIONS[1:]
