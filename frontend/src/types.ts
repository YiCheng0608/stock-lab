export type Pagination = {
  page: number
  page_size: number
  total: number
  total_pages: number
  has_previous: boolean
  has_next: boolean
}

export type Paginated<T> = {
  items: T[]
  pagination: Pagination
}

export type Instrument = {
  id: number
  market: string
  exchange: string
  symbol: string
  name: string
  industry?: string | null
  instrument_type: string
  etf_category?: string | null
  listing_date?: string | null
  is_watchlisted: boolean
  status: string
}

export type GroupMetrics = Record<string, number | null>

export type PublicCandidateInstrument = {
  // Decimal string: SQLite IDs may exceed JavaScript's safe integer range.
  instrument_id: string
  exchange: string
  symbol: string
}

export type PublicCandidateIdentity = {
  public_candidate_identity_version?: 'instrument-id-string-v1'
  candidate_instruments?: PublicCandidateInstrument[]
}

export type GroupRow = PublicCandidateIdentity & {
  group_id: string
  name: string
  group_type: string
  score: number | null
  rank: number | null
  trading_date: string | null
  data_quality: string
  eligible_members: number
  metrics: GroupMetrics
  candidates: string[]
  benchmark: string | null
  benchmark_returns: Record<string, number | null>
  leaderboard: string | null
  methodology: Record<string, unknown>
}

export type SignalConfidenceSemantics = {
  version: string
  kind: string
  is_calibrated: boolean
  is_probability: boolean
  display_label_zh: string
}

export type LevelFieldSemantics = {
  role: string
  label_zh: string
  source_field: string
  reason?: string
}

export type LevelSemantics = {
  version: string
  kind: 'rule_reference' | 'unknown' | string
  reason: string
  strategy: { name: string | null; version: string | null }
  formula: {
    version: string | null
    source: string | null
    reason: string | null
    expression?: string
    rounding?: string
  }
  fields: Record<string, LevelFieldSemantics>
  price_basis: { value: string | null; reason: string }
  cost_included: { value: boolean | null; reason: string }
  decision_at: { value: string | null; reason: string }
  generated_at: { value: string | null; reason: string }
  response_generated_at?: string
}

export type ProductTimeRole = {
  role: string
  status: 'known' | 'unknown' | string
  precision: 'date' | 'instant' | 'none' | string
  value: string | null
  utc?: string | null
  date?: string | null
  source?: string | null
  evidence?: unknown
  ref?: string | null
  reason?: string | null
  timezone_policy?: string
}

export type ProductTime = {
  version: string
  scope: string
  availability_truth: 'not_asserted' | string
  timezone_policy: {
    display_timezone: string
    known_instant: string
    date_only: string
    naive_or_missing: string
  }
  roles: Record<string, ProductTimeRole>
  response_generated_at: string
  legacy: Record<string, unknown>
  limitations: string[]
}

export type StopPriceSemantics = {
  kind: 'user_position_risk_input' | 'rule_reference' | 'unknown' | string
  label: string
  origin: string | null
  source_field: string | null
  is_rule_reference: boolean
  reason: string | null
}

export type Signal = {
  id: number
  signal_key: string
  signal_date: string
  instrument: Instrument | null
  status: string
  entry_type: string
  reference_entry: number | null
  pullback_low: number | null
  pullback_high: number | null
  breakout_price: number | null
  invalid_price: number | null
  target_1: number | null
  target_2: number | null
  confidence: number | null
  confidence_semantics?: SignalConfidenceSemantics
  level_semantics?: LevelSemantics
  product_time?: ProductTime
  response_generated_at?: string
  rationale: string | null
  data_cutoff: string | null
  source_report: string | null
  earliest_execution_date: string | null
  execution_date: string | null
  execution_price: number | null
  data_quality: string
  rule_evidence: Record<string, unknown>
  strategy: {
    name: string
    version: string
    kind: string
    canonical_config_snapshot: Record<string, unknown>
  } | null
}

// dashboard.market_overview (#275): each exchange for dashboard.as_of only, never another day's row.
export type MarketOverviewExchange = {
  exchange: 'TWSE' | 'TPEx' | string
  status: 'available' | 'unavailable' | string
  reason?: string
  latest_trading_date?: string | null
  index?: { name: string; close: number | null; change: number | null; change_pct: number | null; change_pct_method: 'official' | 'derived' | string | null }
  turnover?: { value: number | null; scope: 'twse_all_securities' | 'tpex_stocks' | string | null; scope_label: string | null }
  breadth?: {
    advancers: number | null
    decliners: number | null
    unchanged: number | null
    limit_up: number | null
    limit_down: number | null
    unmatched: number | null
    not_comparable?: number | null
    scope: string | null
  }
  source?: { label: string | null; collected_at: string | null; data_as_of?: string | null; raw_payload_id?: number | null }
}

// The latest bars of the US indexes (FinMind; #547, Issue 568), each on its own: /api/candidates' overnight_us.indexes
// since Issue 681 (the dashboard's market_overview.foreign_indices before).
export type ForeignIndex = {
  exchange: 'US' | string
  symbol: string
  name: string
  series_id: string
  status: 'available' | 'unavailable' | string
  // unavailable: not_collected | fetch_failed
  reason?: string
  last_attempt_date?: string | null
  expected_date: string
  trading_date?: string
  // latest | us_market_closed | stale
  freshness?: 'latest' | 'us_market_closed' | 'stale' | string
  close?: number | null
  change?: number | null
  change_pct?: number | null
  change_pct_method?: 'derived' | string | null
  previous_trading_date?: string | null
  // Only when the source's row of a day was wrong and left out (Issue 1888): base_rejected (the session before
  // trading_date: no change) and the days, that one and any after trading_date through expected_date.
  change_reason?: 'base_rejected' | string
  rejected_dates?: string[]
  source?: { label: string | null; copyright: string | null; collected_at: string | null; data_as_of?: string | null; raw_payload_id?: number | null }
}

// market_overview.taiex_ma60 (#561): TAIEX's close against its stored MA60 (indicators/v1) on dashboard.as_of, as
// the research filter R3 defines it (close strictly above MA60, 60 closes needed). Display only.
export type TaiexMa60Segment = { start: string; end: string; sessions: number; ongoing: boolean; starts_before_window: boolean }
export type TaiexMa60 = {
  trading_date: string | null
  required_closes: number
  status: 'available' | 'insufficient' | 'unavailable' | string
  // insufficient: insufficient_closes; unavailable: no_verified_session | not_collected | row_date_mismatch |
  // indicator_not_computed | ma60_unavailable
  reason?: string
  latest_trading_date?: string | null
  null_reason?: string | null
  close_count?: number | null
  close?: number | null
  ma60?: number | null
  above?: boolean
  position?: 'above' | 'below' | 'equal' | string
  // Newest first, at most segment_window.max_segments.
  segments?: TaiexMa60Segment[]
  segment_window?: { start: string; end: string; sessions: number; max_segments: number }
  source?: { label: string | null; bar_source: string | null; formula_version: string; computed_at: string | null; data_as_of: string | null }
}

// One row's close against its stored MA60 (indicators/v1) on the row's own data date (#564), judged as taiex_ma60.
export type IndexMa60 = {
  trading_date: string
  required_closes: number
  // insufficient: insufficient_closes; unavailable: not_collected | row_date_mismatch | indicator_not_computed |
  // ma60_unavailable
  status: 'available' | 'insufficient' | 'unavailable' | string
  reason?: string
  latest_trading_date?: string | null
  null_reason?: string | null
  close?: number | null
  ma60?: number | null
  above?: boolean
  position?: 'above' | 'below' | 'equal' | string
  close_count?: number | null
}

// market_overview.indexes (#564): the market page's index table, in table order (TAIEX, TPEX, TX; the four US rows
// left the page in Issue 633 and the API in Issue 681).
export type IndexRow = {
  key: string
  group: 'tw' | 'us' | string
  exchange: string
  symbol: string
  name: string
  instrument_type: 'index' | 'futures' | string
  status: 'available' | 'unavailable' | string
  // unavailable: no_verified_session | not_collected | fetch_failed (US)
  reason?: string
  last_attempt_date?: string | null
  trading_date?: string
  expected_date?: string
  // latest | stale | us_market_closed (US only)
  freshness?: 'latest' | 'stale' | 'us_market_closed' | string
  close?: number | null
  change?: number | null
  change_pct?: number | null
  change_pct_method?: 'official' | 'derived' | string | null
  // TX only: known | contract_roll | unverified | no_previous_close | missing
  change_status?: string
  contract_month?: string | null
  previous_contract_month?: string | null
  open_interest?: number | null
  ma60: IndexMa60 | null
  source: { label: string; detail?: string | null; copyright?: string | null }
}

export type MarketOverview = {
  trading_date: string | null
  exchanges: MarketOverviewExchange[]
  taiex_ma60?: TaiexMa60
  indexes?: IndexRow[]
}

// GET /api/data-date: the navbar's data date, the same as_of as the dashboard (Issue 601).
export type DataDate = { as_of: string | null }

// Where the header's bar count came from (Issue 1665): the daily's stored count plus the bars since, or a live count.
export type StoreSource = { source: 'precomputed' | 'live'; reason: string | null; computed_at: string | null }

// GET /api/home/summary (Issue 1665): the home header and market line, the same values as these dashboard fields.
export type HomeSummary = Pick<Dashboard, 'as_of' | 'mode' | 'scan_scope' | 'scan_scope_label' | 'market' | 'data_quality' | 'market_overview'> & {
  market_bars_source?: StoreSource
}

// GET /api/home/holdings (Issue 1665): every holding's summary ordered by risk, as dashboard.holding_actions.
export type HomeHoldings = { as_of: string | null; holding_actions: ActionSummary[] }

export type Dashboard = {
  as_of: string | null
  mode: string
  scan_scope: string
  market: {
    instruments: number
    bars: number
    groups: number
    source: string
    source_label?: string
  }
  scan_scope_label?: string
  data_quality: {
    latest_run: string
    latest_run_source: string | null
    latest_run_date: string | null
    latest_run_records: number
    data_as_of: string | null
    error: string | null
    updated_at: string | null
  }
  // Only with include=groups / include=signals (Issue 601); the home page reads neither.
  groups?: GroupRow[]
  signals?: Signal[]
  signal_status_counts: Record<string, number>
  candidates?: ActionSummary[]
  actions?: ActionSummary[]
  // Every holding's summary, ordered by risk (#297 review L1); actions has the first 8 rows only.
  holding_actions?: ActionSummary[]
  action_counts?: { total: number; actionable: number; data_insufficient: number; held: number; held_unknown?: number; scope?: string }
  empty_states?: Record<string, string | null>
  market_overview?: MarketOverview
}

export type Bar = {
  date: string
  open: number
  high: number
  low: number
  close: number
  adj_close: number
  volume: number
  /** Canonical nonnegative int64 shares; absent only on older API responses. */
  volume_exact?: string | null
  turnover: number
  turnover_status: 'available' | 'unavailable' | 'unknown'
  turnover_reason: string | null
  source: string
  data_as_of: string | null
  collected_at: string | null
  is_suspended: boolean
}

/** Stored bar columns are nullable; a null core value never becomes a chart point. */
export type StockDetailBar = Omit<Bar, 'date' | 'open' | 'high' | 'low' | 'close' | 'adj_close' | 'volume' | 'turnover' | 'turnover_status' | 'source' | 'is_suspended'> & {
  id?: number
  date: string | null
  open: number | null
  high: number | null
  low: number | null
  close: number | null
  adj_close: number | null
  volume: number | null
  turnover: number | null
  turnover_status: Bar['turnover_status'] | null
  source: string | null
  is_suspended: boolean | null
}

/** Where one value group of a chip row came from (Issue #395). */
export type ChipGroupSource = {
  source: string
  data_as_of: string | null
  collected_at: string | null
}

export type ChipSnapshot = {
  date: string
  foreign_buy: number | null
  trust_buy: number | null
  dealer_buy: number | null
  margin_balance: number | null
  margin_change: number | null
  short_balance: number | null
  borrowed_sell: number | null
  day_trade_ratio: number | null
  source: string
  data_as_of: string | null
  collected_at: string | null
  /** Foreign, trust and dealer values; null when the row has no institutional file. */
  institutional: ChipGroupSource | null
  /** Margin values; null when the row has no margin file. */
  margin: ChipGroupSource | null
}

export type StockDetailChip = Omit<ChipSnapshot, 'date' | 'source'> & {
  date: string | null
  source: string | null
  id?: number | null
}

export type StockFeatureSnapshot = {
  trading_date: string | null
  source: string | null
  created_at: string | null
}

export type CorporateAction = {
  date: string
  type: string
  cash_dividend: number | null
  stock_dividend_ratio: number | null
  split_ratio: number | null
  reference_price: number | null
  source: string
  data_as_of: string | null
}

export type FundamentalSnapshot = {
  period_end: string
  fiscal_period: string
  announcement_date: string | null
  revenue: number | null
  eps: number | null
  roe: number | null
  source: string
  data_as_of: string | null
}

// One month of the stock page's 月營收 table (#530): amounts in NT$ thousands, yoy in percent as the source reported it.
export type MonthlyRevenue = {
  revenue_month: string
  revenue: number | null
  prior_year_revenue: number | null
  yoy: number | null
  cumulative_revenue: number | null
  announcement_date: string | null
  announcement_basis: string | null
  source: string
  data_as_of: string | null
  // 已更正 (#543): the MOPS page replaced the snapshot's values; superseded_snapshot is what the snapshot reported.
  corrected?: boolean
  superseded_snapshot?: SupersededRevenue | null
}

export type SupersededRevenue = {
  revenue: number | null
  prior_year_revenue: number | null
  yoy: number | null
  cumulative_revenue: number | null
  source: string
  release_date: string | null
}

export type EventRow = {
  date: string
  type: string
  title: string
  description: string | null
  source: string
  data_as_of: string | null
}

export type EventListRow = EventRow & {
  id: number
  instrument: Instrument | null
  endpoint: string | null
  raw_payload_id: number | null
  collected_at: string | null
}

export type DataQualityRow = {
  entity_type: string
  entity_key: string
  as_of_date: string
  status: string
  missing_fields: string[]
  checks: Record<string, unknown>
  source: string | null
  checked_at: string | null
}

export type RawPayload = {
  id: number
  ingestion_run_id: number | null
  source: string
  endpoint: string
  sha256: string | null
  data_as_of: string | null
  collected_at: string | null
}

export type InstrumentDetail = {
  instrument: Instrument
  // The stock page gets the newest 30 bars and chips; /instruments/{symbol} keeps 120 (Issue 601).
  bars: StockDetailBar[]
  // features, feature_snapshot, corporate_actions, strategy_conditions, signals and news: on the
  // stock page only with include=<name> (Issue 601); /instruments/{symbol} still returns all but news.
  features?: Record<string, unknown>
  feature_snapshot?: StockFeatureSnapshot | null
  groups: Array<{ id: string; name: string | null; display_name: string | null; verified: boolean; valid_from: string; valid_to: string | null }>
  chips: StockDetailChip[]
  corporate_actions?: CorporateAction[]
  fundamentals: FundamentalSnapshot[]
  monthly_revenues?: MonthlyRevenue[]
  events: EventRow[]
  data_quality: DataQualityRow[]
  coverage?: InstrumentCoverage | null
  // The official stop of trading on the page's day (Issue 582): the requested cutoff, else the latest market session.
  trading_halt?: TradingHalt | null
  quality_summary?: {
    market: { status: string; label: string; as_of: string | null; missing_fields: string[]; source: string | null }
    research: { status: string; label: string; as_of: string | null; missing_fields: string[]; action_state: string | null }
    instrument: string
  }
  product_time?: ProductTime
  response_generated_at?: string
  news_cutoff?: { as_of: string | null; filter: string; limit: number }
  strategy_conditions?: Record<string, { label?: string; requires: string[]; source: string; technical?: Record<string, string> }>
  signals?: Signal[]
  // The stock's row in the latest candidate run on or before the cutoff; null when it is not a candidate.
  candidate?: CandidateItem | null
  // One row per registered strategy on the latest signal date (#274).
  strategy_board?: StrategyBoard | null
}

export type StrategyBoardStatus = 'conditional' | 'observation' | 'data_incomplete' | 'not_applicable'

export type StrategyCondition = {
  code: string
  kind: string
  satisfied: boolean | null
  actual: number | null
  threshold: number | null
  threshold_high: number | null
  operator: string | null
  reasons: string[]
  next_session: Record<string, number | string | null> | null
}

// What the RR's entry is (#580; UI_COPY_SPEC §10): pullback_v4 the entry zone's midpoint, an earlier pullback T's close,
// a breakout its entry price. Missing or null on responses that do not know the strategy.
export type RiskRewardBasis = 'entry_zone_midpoint' | 'signal_close' | 'entry_price'

// Levels never mix: actionable reads the signal, observation reads strategy_levels.
export type StrategyActionableLevels = {
  kind: 'actionable'
  entry_type: string
  trigger_price: number | null
  reference_entry: number | null
  entry_low: number | null
  entry_high: number | null
  invalid_price: number | null
  target_1: number | null
  target_2: number | null
  risk_reward: number | null
  risk_reward_basis?: RiskRewardBasis | null
}

export type StrategyObservationLevels = {
  kind: 'observation'
  display_label: string
  availability: 'levels' | 'trend_unreachable' | 'data_incomplete' | 'not_applicable' | 'suspended' | string
  next_session_date: string | null
  trigger_price: number | null
  zone_low: number | null
  zone_high: number | null
  min_volume: number | null
  max_volume: number | null
  reference_entry: number | null
  entry_low: number | null
  entry_high: number | null
  invalid_price: number | null
  target_1: number | null
  target_2: number | null
  risk_reward: number | null
  reachable_next_session: boolean | null
  price_basis: string
  missing_inputs: string[]
  missing_labels: string[]
}

export type StrategyBoardRow = {
  strategy: string
  label: string
  version: string
  entry_type: string
  status: StrategyBoardStatus
  signal_id: number | null
  signal_date: string | null
  earliest_execution_date: string | null
  levels: StrategyActionableLevels | StrategyObservationLevels | null
  levels_missing: boolean
  // Every condition passed but the RR is under the minimum (#580): the row reads as an observation. risk_reward is null
  // when the entry is not between the stop and the first target. Missing on responses from before #580.
  risk_reward_shortfall?: {
    risk_reward: number | null
    minimum: number
    risk_reward_basis: RiskRewardBasis | null
    entry: number | null
    errors: string[]
  } | null
  unmet: string[]
  missing: string[]
  missing_labels: string[]
  conditions: StrategyCondition[]
}

export type StrategyBoard = {
  as_of: string | null
  levels_version: string
  candidate: { rank: number; total_score: number; score_version: string; strategy: string; llm_note?: CandidateLlmNote | null } | null
  // Missing on responses from before #490; null without a board day.
  liquidity?: StrategyBoardLiquidity | null
  strategies: StrategyBoardRow[]
}

// An official stop of trading (Issue 582): the sessions from halt_start up to, not including, resume_date.
export type TradingHalt = {
  reason: string
  reason_label: string
  reason_detail: string | null
  halt_start: string
  resume_date: string
  last_trade_date: string | null
  exchange: string
  source: string
  endpoint: string
  data_as_of: string
  as_of?: string
}

export type TradingHaltPeriod = TradingHalt & { first_session: string; last_session: string }

export type InstrumentCoverage = {
  coverage_status?: 'unknown' | 'verified' | string
  exchange: string
  symbol: string
  instrument_type: string
  etf_category: string | null
  listing_date: string | null
  verified_taiex_sessions: number | null
  bars_total: number
  chips_total: number
  effective_bar_sessions: number | null
  effective_chip_sessions: number | null
  eligible_sessions: number | null
  latest_bar: string | null
  latest_chip: string | null
  missing_bars_to_20: number | null
  missing_bars_to_60: number | null
  missing_chips_to_20: number | null
  missing_chips_to_60: number | null
  missing_bar_dates_to_20: string[]
  missing_bar_dates_to_60: string[]
  missing_chip_dates_to_20: string[]
  missing_chip_dates_to_60: string[]
  no_trade_dates_to_60?: string[]
  suspended_dates_to_60?: string[]
  quote_not_listed_dates_to_60?: string[]
  invalid_bar_dates_to_60?: string[]
  // Sessions of an official stop of trading (Issue 582) and the stops behind them; absent from an older API.
  halted_dates_to_60?: string[]
  halt_periods_to_60?: TradingHaltPeriod[]
  coverage_reasons: string[]
  ipo_stage: string | null
  windows: Record<string, Record<string, unknown>>
}

export type GroupMember = Instrument & {
  role: string
  confidence: number
  valid_from: string
  valid_to: string | null
  latest_bar: Bar | null
  features: Record<string, number | string | null>
}

export type GroupDetail = {
  group: GroupRow
  members: GroupMember[]
  methodology: Record<string, unknown>
}

export type SignalEvaluation = {
  id: number
  session_date: string
  session_no: number | null
  ohlc: Record<string, number> | null
  adjusted_ohlc: Record<string, number> | null
  volume: number | null
  volume_ratio_20d: number | null
  pullback_price_trigger: boolean | null
  breakout_price_trigger: boolean | null
  target_price_trigger: boolean | null
  invalid_price_trigger: boolean | null
  institutional_confirmation: string | null
  leverage_confirmation: string | null
  subgroup_confirmation: string | null
  full_confirmation: boolean | null
  status: string
  reason: string | null
  source: string | null
  data_time: string | null
  execution_date: string | null
  execution_price: number | null
  corporate_action_applied: boolean | null
  suspended: boolean | null
  comparable: boolean | null
  trigger_order: string | null
  data_quality: string
}

export type SignalSettlement = {
  id: number
  horizon: number
  settlement_date: string
  final_status: string | null
  first_trigger: string | null
  return_or_risk: number | null
  incomparable_reason: string | null
  source: string | null
  data_time: string | null
  execution_date: string | null
  execution_price: number | null
  comparable: boolean | null
  data_quality: string
  tracking_rules: string
  signal_key?: string | null
}

// System signal tracking of one signal (GET /tracking/{signal_key}); not shown on the five pages.
export type SignalTrackingRow = {
  signal: Signal
  instrument: Instrument | null
  evaluation: SignalEvaluation
}

export type SignalTrackingResponse = {
  signal: Signal
  evaluations: SignalTrackingRow[]
  settlements: SignalSettlement[]
}

// User tracking plans (GET /tracking, docs/spec/tracking.md 使用者追蹤計畫): every fill and result is simulated.
export type PlanStatus = 'pending' | 'triggered' | 'target_hit' | 'invalidated' | 'expired' | 'closed' | 'incomparable' | 'not_entered' | 'cancelled'

export type TrackingPlan = {
  id: number
  instrument: { id: number; exchange: string; symbol: string; name: string }
  source_kind: 'candidate' | 'stock' | 'ai_list' | string
  // null for a plan from the AI list (Issue 1148), which has ai_list instead.
  signal_id: number | null
  daily_candidate_id: number | null
  ai_list_pick_id?: number | null
  // kind: the list of the pick (Issue 1234).
  ai_list?: { pick_id: number; kind?: 'short' | 'hold' | null; rank: number | null; session_date: string | null; list_date: string | null; valid_until: string | null; mark: string } | null
  strategy: string
  versions: { strategy_version_id: number | null; formula_version: string | null; score_version: string | null; tracking_version: string }
  plan_date: string
  levels: CandidateLevels
  window_sessions: number
  status: PlanStatus | string
  status_reason: string | null
  open: boolean
  sessions_observed: number
  last_session_date: string | null
  execution_date: string | null
  execution_price: number | null
  outcome_date: string | null
  outcome_price: number | null
  result_return: number | null
  result_comparable: boolean | null
  incomparable_reason: string | null
  data_quality: 'complete' | 'incomplete' | 'transition_conflict' | string
  simulated: true
  created_at: string | null
  updated_at: string | null
  cancelled_at: string | null
}

export type TrackingMeta = {
  tracking_version: string
  window_sessions: number
  slippage_bps: number
  round_trip_cost_bps: number
  simulated: true
}

export type TrackingPlansResponse = Paginated<TrackingPlan> & {
  summary: { open: number; closed: number }
  meta: TrackingMeta
}

export type TrackingPlanSession = {
  session_date: string
  session_no: number
  status: string
  reason: string | null
  ohlc: { open: number | null; high: number | null; low: number | null; close: number | null; adj_close: number | null }
  adjusted_ohlc: Record<string, unknown>
  entry_trigger: boolean
  target_trigger: boolean
  invalid_trigger: boolean
  suspended: boolean
  comparable: boolean
  execution_price: number | null
  source: string | null
  data_time: string | null
}

export type TrackingPlanDetail = { plan: TrackingPlan; sessions: TrackingPlanSession[]; meta: TrackingMeta }

export type AddPlanResponse = { created: boolean; plan: TrackingPlan; meta: TrackingMeta }
// POST /tracking: a rule signal (and its candidate), or an AI list pick (Issue 1148).
export type AddPlanPayload = { signal_id: number; daily_candidate_id?: number } | { ai_list_pick_id: number }

/** Local stored inputs for portfolio inspection, not a certified full Bar. */
export type ProjectedPortfolioBar = {
  date: string | null
  close: number | null
  source: string | null
  data_as_of: string | null
  collected_at: string | null
}
export type PortfolioQuote = {
  close: number | null
  close_status: 'known' | 'missing' | 'invalid'
  recorded: Omit<ProjectedPortfolioBar, 'close'>
  record_status: Record<'date' | 'source' | 'data_as_of' | 'collected_at', 'known' | 'missing' | 'invalid'>
  source_verification: 'unverified'
  date_verification: 'unverified'
}

export type Position = {
  id: number
  instrument: Instrument | null
  shares: number | null
  shares_exact?: string | null
  position_quantity_status?: 'known' | 'unknown' | 'absent'
  quantity?: {
    total_shares: number
    total_shares_exact?: string
    quantity_lots: number
    quantity_lots_exact?: string
    odd_lot_shares: number
    unit: 'lot' | 'odd_lot' | 'mixed'
    display: string
  } | null
  average_cost: number | null
  stop_price: number | null
  risk_budget: number | null
  portfolio_value_status?: {
    average_cost: 'known' | 'missing' | 'invalid'
    stop_price: 'known' | 'missing' | 'invalid'
    risk_budget: 'known' | 'missing' | 'invalid'
  }
  note: string | null
  updated_at: string | null
  latest_bar: ProjectedPortfolioBar | null
  portfolio_quote?: PortfolioQuote
  market_value: number | null
  unrealized_pnl: number | null
  valuation_status?: {
    market_value: 'known' | 'local_estimate' | 'missing' | 'invalid' | 'quantity_unknown' | 'precision_unsupported'
    unrealized_pnl: 'known' | 'local_estimate' | 'missing' | 'invalid' | 'quantity_unknown' | 'precision_unsupported'
  }
}

export type PositionInput = {
  symbol: string
  exchange?: string
  shares?: number | string
  unit?: 'lot' | 'odd_lot'
  quantity?: number | string
  quantity_lots?: number | string
  odd_lot_shares?: number | string
  average_cost?: number | null
  stop_price?: number | null
  risk_budget?: number | null
  note?: string
}

export type IngestionRun = {
  id: number
  run_type: string
  source: string
  run_date: string
  status: string
  records: number
  error: string | null
  request_key: string | null
  data_as_of: string | null
  metadata?: Record<string, unknown>
  started_at: string | null
  finished_at: string | null
  updated_at: string | null
}

export type BackfillRun = IngestionRun & {
  metadata: Record<string, unknown>
}

export type CoverageReport = {
  scope?: string
  start_date: string
  end_date: string
  session_basis: string
  baseline?: {
    status: 'unknown' | 'snapshot' | 'manifest' | string
    kind: string
    source: string
    message: string
    has_backfill_manifest: boolean
  }
  session_count: number
  sessions: string[]
  requested_calendar_dates: string[]
  expected_dates: string[]
  date_coverage: Array<Record<string, unknown>>
  // Only with include=instrument_coverage (Issue 601); the coverage page reads summary and baseline.
  instrument_coverage?: InstrumentCoverage[]
  event_coverage: {
    status: string
    denominator: string
    target_sessions: number
    verified_sessions: number
    verified_empty_sessions: number
    partial_sessions: number
    unsupported_sessions: number
    unqueried_sessions: number
    observed_event_dates: number
    observed_event_rows: number
    reason?: string
  }
  summary: {
    session_basis: string
    coverage_status?: 'unknown' | 'snapshot' | 'manifest' | string
    baseline_kind?: string
    baseline_source?: string
    baseline_message?: string
    has_backfill_manifest?: boolean
    session_count: number
    date_count: number
    instrument_count: number
    bar_rows: number
    chip_rows: number
    incomplete_to_20: number
    incomplete_to_60: number
    // Instruments with an official no-trade day in the window (#454); absent from an older API.
    no_trade_to_20?: number
    no_trade_to_60?: number
    // Instruments with a session of an official stop of trading in the window (Issue 582).
    halted_to_20?: number
    halted_to_60?: number
    incomplete_chips_to_20: number
    incomplete_chips_to_60: number
    coverage_reason_counts: Record<string, number>
    requested_calendar_sessions: number
    verified_trading_sessions: number
    verified_ohlcv_sessions: number
    verified_taiex_sessions: number
    verified_chip_sessions: number
    verified_event_sessions: number
    target_ohlcv_taiex_sessions: number
    // #479: the cap before confirmed closures, and the closures taken out.
    target_ohlcv_taiex_cap?: number
    confirmed_non_trading_dates?: string[]
    target_chip_event_sessions: number
    target_met: boolean | null
    latest_observed: string | null
    data_cutoff: string | null
  }
}

export type BacktestGroup = {
  strategy: string
  version: string
  instrument_type: string
  horizon: number
  sample: number
  comparable: number
  incomparable: number
  assessment: string
  interpretation: string
}

export type BacktestSummary = {
  run: {
    id: number
    status: string
    run_type: string
    request_key: string | null
    tracking_version?: string | null
    run_date: string | null
    data_as_of: string | null
    started_at?: string | null
    finished_at?: string | null
    metadata: Record<string, unknown>
    assessment: string
    zero_actionable_count: number
  } | null
  groups: BacktestGroup[]
  assessment: string
  zero_actionable_count: number
  idempotent_reuse?: boolean
}

export type StrategyRow = {
  id: number
  name: string
  version: string
  formula_version: string
  kind: string
  active: boolean
  config: Record<string, unknown>
  canonical_config_snapshot: Record<string, unknown>
  created_at: string | null
}

export type CursorMeta = {
  limit: number
  next_cursor: string | null
  has_more: boolean
  sort: string
  data_as_of: string | null
  total?: number
}

export type CursorPage<T> = {
  items: T[]
  meta: CursorMeta
}

export type NewsItem = {
  id: string
  canonical_key: string
  dedupe_cluster_id: string | null
  category: string
  source_kind: string
  source_name: string
  source: { name: string; url: string | null; url_kind: string }
  source_item_id: string | null
  title: string
  summary: string | null
  description?: string | null
  summary_preview?: string | null
  language: string
  published_at: string | null
  event_at: string | null
  event_date?: string | null
  display_time?: string | null
  time_basis?: 'published' | 'event' | 'event_date' | 'collected' | 'unverified' | string
  time_precision?: 'datetime' | 'date' | 'none' | string
  time_consistency?: 'verified' | 'conflict' | 'unverified' | string
  product_time?: ProductTime
  response_generated_at?: string
  collected_at: string | null
  symbols: string[]
  instruments?: Array<{ exchange: string; symbol: string; name: string }>
  themes: Array<{ theme_id: string; display_name: string }>
  theme_ids: string[]
  impact: {
    scope: string
    direction: string
    rationale: string | null
    method: string
    confidence: string
  }
  impact_scope: string
  impact_direction: string
  confidence: string
  status: string
  content_hash: string | null
  provenance: {
    event_id: number | null
    raw_payload_id: number | null
    endpoint: string | null
    data_as_of: string | null
  }
  detail_url?: string
  // Latest done LLM result (worker.news_llm, NEWS_SPEC §5); null until one exists. Absent on older servers.
  ai?: NewsAi | null
}

// LLM inference kept apart from source facts: candidates are never verified relations.
export type NewsAi = {
  inference: true
  status: 'done' | string
  summary: string | null
  symbol_candidates: Array<{
    exchange: string
    symbol: string
    name: string | null
    // #512: listed (link to the stock page), emerging (TPEx 興櫃 roster) or delisted; both of the latter are plain text.
    // Absent on older servers.
    listing?: 'listed' | 'emerging' | 'delisted' | string | null
    reason: string | null
    confidence: 'high' | 'medium' | 'low' | string | null
    verified: false
    // #465 rule check: the name or code is in the title／summary the model was sent.
    source_check?: 'mentioned' | 'not_mentioned' | string | null
  }>
  // #512: codes neither the master nor the newest emerging roster names; kept for audit, never shown.
  hidden_symbol_candidates?: Array<{ exchange: string; symbol: string; reason: string }>
  candidate_check_version?: string | null
  // #676: [] since news_v4; news_v3 rows still carry theirs.  No page shows it.
  theme_candidates: Array<{ theme: string; reason: string | null }>
  impact_direction: 'positive' | 'negative' | 'mixed' | 'unknown' | string | null
  impact_scope: 'instrument' | 'theme' | 'market' | string | null
  impact_rationale: string | null
  unsupported: boolean | null
  model: string | null
  prompt_version: string | null
  input_hash: string | null
  generated_at: string | null
}

// Group boards (docs/spec/hot_group.md): GET /api/themes?board=industry|theme&limit=N.
export type ThemeBoard = 'industry' | 'theme'
export type ThemeBoardComponent = 'relative_return' | 'breadth' | 'volume_strength' | 'institutional_flow' | 'catalyst'

export type ThemeBoardItem = {
  theme_id: string
  display_name: string
  description: string
  board: string | null
  rank: number
  score: number
  quality: 'complete' | 'partial' | string
  // Same-board percentile 0–1; null when the component has no data.
  components: Record<ThemeBoardComponent, number | null>
  relative_returns: { '1d': number | null; '5d': number | null; '20d': number | null }
  eligible_members: number | null
  member_count: number | null
  trading_date: string | null
}

export type ThemeBoardEmptyReason = 'no_official_run' | 'no_board_scores' | 'no_scores_for_date' | 'no_ranked_groups'

export type ThemeBoardMeta = {
  board: ThemeBoard
  requested_date: string | null
  trading_date: string | null
  data_as_of: string | null
  limit: number
  total: number
  sort: string
  empty_reason: ThemeBoardEmptyReason | null
  empty_message: string | null
}

export type ThemeBoardResponse = { items: ThemeBoardItem[]; meta: ThemeBoardMeta }

// GET /api/theme-heat (docs/spec/theme_heat.md, #1017): theme_heat_v1 of one day; not a buy or sell signal.
export type ThemeHeatComponent = 'excess_5d' | 'excess_20d' | 'turnover_ratio' | 'institutional_ratio' | 'breadth' | 'news'
export type ThemeHeatNewsStatus = 'available' | 'no_news_run' | 'history_short'

export type ThemeHeatItem = {
  theme_id: string
  display_name: string
  rank: number | null
  heat: number | null
  quality: 'complete' | 'partial' | 'insufficient_data' | string
  member_count: number
  eligible_members: number
  available_weight: number | null
  // Same-board percentiles 0–1; null is no data, never 0.
  components: Record<ThemeHeatComponent, number | null>
  raw: Record<ThemeHeatComponent, number | null>
  news_items: { recent: number | null; prior: number | null }
}

export type ThemeHeatMeta = {
  version: string
  requested_date: string | null
  trading_date: string | null
  computed_at: string | null
  news_status: ThemeHeatNewsStatus | string | null
  weights: Record<ThemeHeatComponent, number>
  theme_count: number
  ranked_count: number
  not_a_signal: string
  empty_reason: 'not_computed' | 'no_theme' | string | null
}

export type ThemeHeatResponse = { items: ThemeHeatItem[]; meta: ThemeHeatMeta }

// Membership source of a theme-table member (docs/INDUSTRY_CLASSIFICATION.md §7); null for other groups.
export type ThemeEvidence = {
  kind?: string | null
  url: string | null
  relation: 'core_business' | 'product_line' | 'supply_chain' | string | null
  relevance: 'high' | 'medium' | 'low' | string | null
  theme_version: string | null
}

// GET /api/themes/{id} `theme`: the group with its latest score (rank is null unless the group is fully qualified).
export type ThemeSummary = {
  theme_id: string
  display_name: string
  description: string
  category: string
  name_status: string
  qualified: boolean
  score: number | null
  rank: number | null
  trading_date: string | null
  data_quality: string
  eligible_members: number
  metrics: Record<string, number | null>
  definition_version?: string | null
}

export type ThemeTrendPoint = {
  trading_date: string
  score: number | null
  rank: number | null
  quality: string | null
  eligible_members: number | null
}

export type ThemeInlineMember = {
  exchange: string
  symbol: string
  name: string
  instrument_type: string
  role: string
  valid_from: string | null
  valid_to: string | null
  theme_evidence: ThemeEvidence | null
}

export type ThemeDetail = {
  theme: ThemeSummary
  board: string | null
  methodology?: Record<string, unknown>
  data_as_of: string | null
  trend: ThemeTrendPoint[]
  members_total: number
  members_truncated: boolean
  members_endpoint: string
  members_as_of: string | null
  // At most one page; the full list is members_endpoint.
  members: ThemeInlineMember[]
}

// GET /themes/{id}/members sorts (#280); the API also keeps price and name.
export type ThemeMemberSort = 'turnover' | 'change_pct' | 'return_5d' | 'return_20d' | 'symbol'

export type ThemeMemberRow = StockDirectoryRow & {
  theme_evidence?: ThemeEvidence | null
  // Change against the previous session, same rule as the candidate market (#280, UI_COPY_SPEC §8.5).
  change?: number | null
  change_pct?: number | null
  change_status?: 'known' | 'unverified' | 'no_previous_close' | 'first_trading_day' | 'missing' | string
  // Only on members_as_of; missing when the member has no bar that day.
  turnover?: number | null
  turnover_status?: 'available' | 'unavailable' | 'unknown' | 'missing' | string
  excess_return_5d?: number | null
  excess_return_20d?: number | null
  candidate_rank?: number | null
  conditional?: boolean
  // The action list's tier 3 (接近成立, #277-B).
  near?: boolean
}

export type ThemeMembersResponse = {
  theme: ThemeSummary
  members_as_of?: string | null
  items: ThemeMemberRow[]
  meta: Record<string, unknown>
}

export type StockDirectoryRow = {
  instrument?: Instrument
  id?: number
  market?: string
  exchange: string
  symbol: string
  name: string
  industry?: string | null
  instrument_type: string
  etf_category?: string | null
  listing_date?: string | null
  is_watchlisted: boolean
  status: string
  role?: string
  confidence?: number
  valid_from?: string
  valid_to?: string | null
  latest_bar?: Bar | null
  latest_price?: number | null
  price_as_of?: string | null
  action_state?: string
  action_label_zh?: string
  data_quality?: string
  // /api/stocks sends the first missing item only (Issue 602).
  missing_data_priority?: MissingDataPriority[]
}

export type GapReason = {
  code: string
  label: string
}

export type MissingDataPriority = {
  field: string
  priority: string
  priority_label: string
  reason: string
}

export type StrategyDecision = {
  strategy: string
  signal_id: number
  signal_key: string | null
  signal_date: string | null
  status: string | null
  data_quality: string | null
  rationale: string | null
  levels: {
    trigger_price: number | null
    entry_low: number | null
    entry_high: number | null
    invalid_price: number | null
    target_1: number | null
    target_2: number | null
  }
  risk_reward: number | null
  confidence_semantics?: SignalConfidenceSemantics
  level_semantics?: LevelSemantics
  product_time?: ProductTime
  response_generated_at?: string
  earliest_execution_date: string | null
  missing: string[]
  wait_missing?: string[]
  evidence: Record<string, unknown> | null
  // Stock detail only (#253): the signal's open tracking plan.
  open_plan_id?: number | null
}

export type ActionSummary = {
  instrument: {
    id: number
    exchange: string
    symbol: string
    name: string
    instrument_type: string
    etf_category: string | null
  }
  as_of: string | null
  generated_at: string
  product_time?: ProductTime
  response_generated_at?: string
  level_semantics?: LevelSemantics
  stop_price_semantics?: StopPriceSemantics
  action_state: string
  action_label_zh: string
  display_action?: string
  action_instruction?: string
  display_instruction?: string
  display_reasons?: string[]
  primary_reason?: { label: string; scope: string }
  primary_levels?: Record<string, unknown>
  data_status?: { source: string; market: string; strategy: string }
  context_badges?: string[]
  detail_url?: string
  data_gap?: string | null
  priority: number
  held: boolean | null
  position_quantity_status?: 'known' | 'unknown' | 'absent'
  watchlisted: boolean
  current_price: number | null
  market_read?: { status: 'known' | 'missing' | 'invalid'; invalid_fields: string[] }
  price_as_of: string | null
  previous_close?: number | null
  price_change?: number | null
  price_change_pct?: number | null
  // The candidate market's change_status for the same bar (#475); no_previous_close / first_trading_day say why there is no change.
  price_change_status?: CandidateMarket['change_status']
  trigger_kind: string | null
  trigger_price: number | null
  entry_low: number | null
  entry_high: number | null
  invalid_price: number | null
  stop_price: number | null
  target_1: number | null
  target_2: number | null
  risk_reward: number | null
  earliest_execution_date: string | null
  primary_strategy: string | null
  alternative_strategies: string[]
  strategies: StrategyDecision[]
  reasons: string[]
  conflicts: string[]
  evidence_refs: string[]
  data_quality: string
  blocking_reasons: string[]
  // Why the judgement is short of data, one plain sentence each (Issue 511, UI_COPY_SPEC §6.1).
  gap_reasons?: GapReason[]
  missing_data_priority: MissingDataPriority[]
  theme_ids: string[]
  event_ids: number[]
  data_cutoff: string | null
  // GET /api/actions rows only (action_tier_v1, UI_COPY_SPEC §5).
  tier?: ActionTierNumber
  candidate?: { rank: number; total_score: number } | null
  // Tiers 3 and 4 (#277-B): the nearest strategy's conditions, no level; null without a strategy_levels row.
  nearness?: ActionNearness | null
  // A conditional stock the day's candidate run left out for the liquidity floor (#490); null otherwise.
  liquidity?: LiquidityExclusion | null
}

// The 20-session average volume in lots (張) of candidate_score_v6's floor (#490).
export type CandidateLiquidity = {
  average_volume_lots_20d: number | null
  minimum_lots: number | null
  state: 'ok' | 'missing_bars' | 'insufficient_sessions' | 'session_baseline_missing' | string | null
  below_minimum: boolean
  data_as_of: string | null
  window_start: string | null
  window_end: string | null
  unit: 'lots'
}

// Why a conditional stock is not a candidate: below the floor, or no 20-session average.
export type LiquidityExclusion = {
  average_volume_lots_20d: number | null
  minimum_lots: number | null
  state: string | null
  below_minimum: boolean
  exclusion: 'low_volume' | 'liquidity_data_missing' | string
  data_as_of: string | null
  score_version: string
  unit: 'lots'
}

// The strategy board day's 20-session average volume (#490); minimum_lots is null on a day scored without the floor.
export type StrategyBoardLiquidity = {
  average_volume_lots_20d: number | null
  state: string | null
  unit: 'lots'
  data_as_of: string
  minimum_lots: number | null
  below_minimum: boolean | null
  candidate_exclusion: 'low_volume' | 'liquidity_data_missing' | string | null
  score_version: string | null
}

// One unmet condition of a near card: a price condition carries its gap, a volume condition its ratio; never a price.
export type ActionNearnessItem = {
  code: string
  kind: string
  short_label: string | null
  gap: number | null
  position: 'below' | 'above' | 'inside' | string | null
  actual: number | null
  threshold: number | null
  threshold_high: number | null
  operator: string | null
}

export type ActionNearness = {
  strategy: string
  label: string
  near: boolean
  unmet_count: number
  price_gap: number | null
  unmet: ActionNearnessItem[]
  met_short_labels: string[]
}

export type ActionTierNumber = 0 | 1 | 2 | 3 | 4 | 5
export type ActionView = 'focus' | 'with_observation' | 'all'

// GET /api/actions summary: counts of the action_tier_v1 projection, not of one page.
export type ActionTierSummary = {
  total: number
  held: number
  held_unknown?: number
  scope?: string
  tier_version: string
  // Tier 2's 「未進今日候選前 N」.
  candidate_list_size?: number
  view: ActionView
  include_etf: boolean
  tiers: Array<{ tier: ActionTierNumber; key: string; label: string; stock: number; etf: number; shown: number }>
  hidden: { etf: number; observation: number; data_insufficient: number }
  views: Record<ActionView, number>
  etf: number
}

export type ActionsResponse = CursorPage<ActionSummary> & { taxonomy?: Record<string, string>; summary: ActionTierSummary }

export type GlossaryTerm = {
  term_id: string
  name: string
  aliases: string[]
  category: string
  plain_definition: string
  use: string
  how_to_read: string
  limitations: string
  related: string[]
  version: string
}

// GET /api/stocks/{exchange}/{symbol}/bars (docs/spec/indicators.md, indicators/v1).
export type StockBarsInterval = 'day' | 'week'

export type IndicatorField =
  | 'ma5' | 'ma10' | 'ma20' | 'ma60' | 'ma120'
  | 'macd_dif' | 'macd_signal' | 'macd_hist'
  | 'rsi6' | 'rsi12'
  | 'kd_k' | 'kd_d'
  | 'boll_mid' | 'boll_upper' | 'boll_lower'
  | 'vol_ma5' | 'vol_ma20'

export type StockBarRow = {
  date: string
  open: number | null
  high: number | null
  low: number | null
  close: number | null
  volume: number | null
  // Daily rows carry `source` and `is_suspended`; weekly rows carry `sources`, `week_start`, `week_end`, `trading_days`.
  source?: string | null
  sources?: string[]
  is_suspended?: boolean
  week_start?: string
  week_end?: string
  trading_days?: number
  // Daily rows (Issue 552): why open/high/low are empty (source_missing_ohlc, source_invalid_ohlc); futures rows carry
  // their contract month (YYYYMM), open interest (contracts) and settlement price, null elsewhere.
  price_reason?: string | null
  contract_month?: string | null
  open_interest?: number | null
  settlement_price?: number | null
  bar_count: number | null
  // Only null fields are listed: insufficient_bars, suspended, invalid_bar, no_price_change, synthetic_index, missing_ohlc,
  // missing_volume or not_computed.
  reasons: Partial<Record<IndicatorField, string>>
} & Partial<Record<IndicatorField, number | null>>

export type StockBarsResponse = {
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  interval: StockBarsInterval
  limit: number
  count: number
  data_as_of: string | null
  sources: string[]
  indicators: {
    formula_version: string
    price_basis: string
    parameters: Record<string, unknown>
    required_bars: Partial<Record<IndicatorField, number>>
    fields: string[]
    source: string
    computed_at: string | null
  }
  // Daily only (null on weekly): the candidate market of the latest traded bar, so the header can say why it has no change (#475).
  latest_change?: CandidateMarket | null
  bars: StockBarRow[]
}

// ---- candidate_score_v1 (GET /api/candidates; InstrumentDetail.candidate) ----
// Shapes follow backend/app/candidate_view.py; scores are 0–1 and null means 無資料 (never 0).

export type CandidateComponentKey = 'technical' | 'chips' | 'news_sentiment' | 'group'

export type CandidateSubItem = {
  value: number | null
  percentile: number | null
  weight: number
  better: 'higher' | 'lower' | string
  null_reason: string | null
  null_explanation: string | null
}

export type CandidateComponent = {
  label: string
  score: number | null
  weight: number
  inference: boolean
  item_coverage: number
  null_reason: string | null
  null_explanation: string | null
  items: Record<string, CandidateSubItem>
  // group only: the qualified group the score came from.
  source?: { group_id: string; name: string; board: string; rank: number; board_size: number } | null
}

export type CandidateReason = {
  code: string
  component: CandidateComponentKey | string
  text: string
  params?: Record<string, string>
  inference: boolean
}

export type CandidateGroup = {
  group_id: string
  name: string
  board: 'industry' | 'theme' | string
  qualified: boolean
  rank: number | null
  board_size: number | null
  board_percentile: number | null
  score: number | null
  data_quality: string | null
  score_date: string | null
}

export type CandidateLevels = {
  entry_type: 'breakout' | 'pullback' | string
  entry: number | null
  entry_zone: { low: number | null; high: number | null }
  invalid_price: number | null
  target_1: number | null
  target_2: number | null
  risk_reward: number | null
  // Missing on responses from before #580; null on a tracking plan's levels.
  risk_reward_basis?: RiskRewardBasis | null
  earliest_execution_date: string | null
}

// LLM explanation of a candidate (inference, #220); text only when status is done.
export type CandidateLlmNote = {
  status: 'done' | 'pending' | string
  inference: boolean
  selection: string | null
  levels: string | null
  risks: string | null
  model: string | null
  prompt_version: string
  generated_at: string | null
  input_hash: string
}

export type CandidateItem = {
  rank: number
  trading_date: string
  score_version: string
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  strategy: string
  signal_id: number
  signal_status: string
  // daily_candidates.id and the signal's open tracking plan (#253); missing on responses from before #253.
  candidate_id?: number
  open_plan_id?: number | null
  levels: CandidateLevels
  total_score: number
  weight_coverage: number
  partial_components: boolean
  components: Record<CandidateComponentKey, CandidateComponent>
  alternatives: Array<{ strategy: string; signal_id: number; total_score: number }>
  reasons: CandidateReason[]
  groups: CandidateGroup[]
  data_as_of: string
  // Missing on responses from before #220; null when no note was attempted.
  llm_note?: CandidateLlmNote | null
  sources: { signal: string; market_bar: string | null; chips: string | null; groups: string; news: string }
  // Close of trading_date and its change (#276); missing on responses from before #276.
  market?: CandidateMarket
  // The liquidity floor's 20-session lots (#490); null on runs of versions before candidate_score_v6.
  liquidity?: CandidateLiquidity | null
  // The signal's strategy_levels row: next-session close and volume to pass again (#491). null without a row of the
  // current levels version; missing on responses from before #491.
  entry_plan?: CandidateEntryPlan | null
  // The US indexes whose overnight change the row shows (Issue 681: SOX for the semiconductor groups); only on
  // /api/candidates items, missing on responses from before Issue 681.
  overnight_us_links?: string[]
  // The closes the row's sparkline draws (#653): only on /api/candidates items, missing on responses from before #653.
  recent_closes?: CandidateRecentCloses
  // The 08:20 pre-open check's overnight news of the row (Issue 755): null until the list is checked; only on
  // /api/candidates items, missing on responses from before Issue 755.
  preopen_news?: PreopenNews | null
}

// One candidate's overnight news (Issue 755): the news collected after the list was computed, published from the list
// date's 00:00 to the check, linked by the stock page's rule relation. direction is the AI's at the check (inference),
// null when not judged yet; unknown when judged without a direction.
export type PreopenNewsItem = {
  id: string
  title: string
  display_time: string | null
  event_date: string | null
  time_precision: string
  source_name: string
  source_url: string | null
  direction: 'positive' | 'negative' | 'mixed' | 'unknown' | null | string
}

export type PreopenNews = {
  count: number
  positive: number
  negative: number
  mixed: number
  unknown: number
  unscored: number
  items: PreopenNewsItem[]
}

// /api/candidates' preopen_check (Issue 755): checked only for this very run of the list; not_checked before 08:20
// and when the list was recomputed after the check.
export type PreopenCheck = {
  status: 'checked' | 'not_checked' | string
  definition: string
  checked_at: string | null
  window_start: string | null
  instruments_with_news: number
}

// The last 30 verified sessions to the list's date, old to new, and the stock's close on each: the stored daily bar's
// close the K-line draws; null where it has no traded bar (no earlier close stands in).
export type CandidateRecentCloses = { dates: string[]; closes: Array<number | null> }

export type CandidateEntryPlan =Omit<StrategyObservationLevels, 'kind' | 'display_label'> & {
  levels_version: string
  entry_type: string
  conditions: StrategyCondition[]
}

// known: against the previous verified session from the same source; unverified: change not shown; missing: no traded bar.
export type CandidateMarket = {
  trading_date: string
  close: number | null
  change: number | null
  change_pct: number | null
  change_status: 'known' | 'unverified' | 'no_previous_close' | 'first_trading_day' | 'missing' | string
  source: string | null
}

export type CandidateZeroReason = 'no_actionable_signals' | 'all_excluded'

export type CandidatesResponse = {
  status: 'not_computed' | 'success' | string
  trading_date: string | null
  score_version: string
  computed_at?: string | null
  evaluated_signals?: number
  pool_count?: number
  candidate_count: number
  zero_reason: CandidateZeroReason | string | null
  zero_reason_text: string | null
  exclusions?: Record<string, number>
  data_as_of?: string
  news_coverage?: Record<string, unknown> | null
  methodology: {
    score_version: string
    purpose: string
    weights: Record<CandidateComponentKey, number> | null
    minimum_weight_coverage: number | null
    components: Record<CandidateComponentKey, { label: string; weight: number | null; inference: boolean }>
    null_explanations: Record<string, string>
  }
  // The 隔夜美股 line (Issue 681); missing on responses from before it.
  overnight_us?: OvernightUs
  // The pre-open check (Issue 755); missing on responses from before it.
  preopen_check?: PreopenCheck
  items: CandidateItem[]
}

// /api/candidates' overnight_us (Issue 681): the four US indexes for the today page's 隔夜美股 line. reference_date is
// the Taipei day the list is read before the open, expected_date the US session it waits for (the weekday before);
// group_links maps an index to the group ids whose candidate rows show its change (SOX: the semiconductor groups).
export type OvernightUs = {
  reference_date: string
  expected_date: string
  indexes: ForeignIndex[]
  group_links: Record<string, string[]>
}

// /api/mainstream (主流族群前 20, mainstream_v1, #768): a second daily list beside the today list, with no price levels.
// status computed: groups and items; zero: no group ranked (no items); missing: no stored list of the day (or none at
// all). universe_count and ranked_group_count are only on computed and zero (a missing response has no run).
export type MainstreamGroup = {
  id: string
  name: string
  group_type: string | null
  strength: number
  rank: number
  member_count: number | null
  top_count: number | null
}

// The day's today list entry of the stock (read at request time); null when it is not on that day's today list.
export type MainstreamTodayList = { rank: number; entry_type: string | null; score_version: string }

export type MainstreamItem = {
  rank: number
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  // The chosen groups the stock belongs to, in their rank order.
  groups: Array<Pick<MainstreamGroup, 'id' | 'name' | 'group_type' | 'rank'>>
  // Close of the date over the close `window` sessions before, minus one; excess_w is that minus TAIEX's.
  return_w: number
  excess_w: number
  market: CandidateMarket
  recent_closes: CandidateRecentCloses
  today_list: MainstreamTodayList | null
}

export type MainstreamResponse = {
  status: 'computed' | 'zero' | 'missing' | string
  trading_date: string | null
  version: string
  window: number
  group_count: number
  computed_at: string | null
  index_return: number | null
  universe_count?: number
  ranked_group_count?: number
  groups: MainstreamGroup[]
  items: MainstreamItem[]
}

// 「近 60 日入選過」 (/api/strategy-lists/{strategy}, #1021): the stocks of the stored lists of the last `sessions`
// sessions to the list's date, how many of those lists each is in and the first and last of them; `days` is how many
// of the sessions have a stored list (fewer before the backfill), `since` the first of them. Days listed, no position.
export type StrategyRecentPick = { count: number; first_date: string; last_date: string }

export type StrategyRecentRow = StrategyRecentPick & {
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  // The stock's rank in the list of the date; null when it is not in it.
  today_rank: number | null
}

export type StrategyRecentPicks = {
  sessions: number
  days: number
  since: string | null
  items: StrategyRecentRow[]
}

// 接近年高前 20 (/api/strategy-lists/h2, #881/#882; /api/h2 without the recent_picks of #1021): the stored H2 list of
// a session, no price levels.
export type H2Item = {
  rank: number
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  // Adjusted close of the date over the highest adjusted high of the last `window` bars, minus one (≤ 0); null when
  // missing (fewer bars, a missing high): such stocks fill the list after the valued ones.
  high_gap_240: number | null
  close: number | null
  market: CandidateMarket
  recent_closes: CandidateRecentCloses
  today_list: MainstreamTodayList | null
  recent_picks?: StrategyRecentPick | null
}

export type H2Response = {
  status: 'computed' | 'zero' | 'missing' | string
  trading_date: string | null
  version: string
  definitions_sha256: string
  window: number
  computed_at: string | null
  // null on missing.
  universe_count: number | null
  items: H2Item[]
  // null on missing; not on /api/h2.
  recent_picks?: StrategyRecentPicks | null
}

// 盈餘殖利率前 20 (/api/strategy-lists/x4, #1016/#1019): the stored X4 list of a session, no price levels.
export type X4QuarterEps = {
  // 「2026Q3」, the latest quarter's own (not cumulative) EPS and the same quarter's a year earlier.
  quarter: string
  period_end: string
  eps: number | null
  year_before_eps: number | null
}

export type X4Item = {
  rank: number
  instrument: { id: number; exchange: string; symbol: string; name: string; instrument_type: string }
  // The quarter's own EPS × 4 over the date's close.
  eps_yield_raw: number | null
  revenue_yoy: number | null
  // 「2026-10」: the month revenue_yoy is of.
  revenue_month: string | null
  quarter_eps: X4QuarterEps | null
  close: number | null
  market: CandidateMarket
  recent_closes: CandidateRecentCloses
  today_list: MainstreamTodayList | null
  recent_picks?: StrategyRecentPick | null
}

export type X4Response = {
  status: 'computed' | 'zero' | 'missing' | string
  // On zero: universe_empty (no member) or none_passed (members, none passing both filters); null otherwise.
  zero_reason: 'universe_empty' | 'none_passed' | string | null
  trading_date: string | null
  version: string
  definitions_sha256: string
  list_size: number
  computed_at: string | null
  // null on missing.
  universe_count: number | null
  item_count: number | null
  items: X4Item[]
  // null on missing.
  recent_picks?: StrategyRecentPicks | null
}

// GET /api/ai-list (#1146, docs/spec/ai_list.md#顯示): the AI list (inference, not verified) of a session, or the latest.
export type AiListRef = { ref: string; kind: 'news' | 'us' | 'tx' | 'taiex' | 'stock' | 'other' | string; label: string | null; news_id?: number }
export type AiListReason = { text: string; refs: AiListRef[] }
// The rounded levels that passed every check (display_levels_json).
export type AiListLevels = {
  entry: { type: 'breakout' | 'pullback' | string; low: number; high: number }
  stop: number
  target_1: number
  target_2: number | null
  risk_reward: number | null
  valid_sessions: number
  valid_until: string | null
}
// The evening's 今日不適用 check of a pick (Issue 1148; the official bar, ai_list_open_checks); null before it runs.
export type AiListOpenCheck = {
  check_date: string
  status: 'checked' | 'no_data' | string
  applicable: boolean | null
  reason: string | null
  conditions: string[]
  source: string | null
  // 「今日不適用（開盤在停損以下）」 when not applicable, else null.
  text: string | null
}
export type AiListPick = {
  pick_id: number
  rank: number
  symbol: string
  exchange: string | null
  name: string | null
  instrument_type: string | null
  on_rule_list: boolean
  setup: string
  setup_text: string
  basis: string[]
  basis_text: string
  confidence: string
  confidence_text: string
  method_text: string
  levels_status: 'pass' | 'fail' | string
  // null when the levels failed a check (levels_text says so) or are past their validity (expired_text).
  levels: AiListLevels | null
  levels_text: string | null
  risk_reward: number | null
  valid_sessions: number
  valid_until: string | null
  expired: boolean
  expired_text: string | null
  corporate_action_on_session: boolean
  corporate_action_text: string | null
  entry_condition: string | null
  exit_conditions: AiListReason[]
  reasons: AiListReason[]
  level_refs: string[]
  open_check: AiListOpenCheck | null
  // The pick's plan that is not cancelled (Issue 1148), or null.
  open_plan_id: number | null
  also_in: AiListAlsoIn | null
  // The input snapshot's groups of the pick (Issue 1504); null when the snapshot has none recorded (族群無資料).
  groups: AiListGroup[] | null
  // The lots of the user's 每筆風險額度 (Issue 1508); null without an amount or without levels shown.
  sizing: AiListPickSizing | null
}
// 每筆風險額度 (Issue 1508): floor(amount ÷ ((entry high − stop) × 1,000)); below_one_lot is 0 lots. text is the whole line.
export type AiListPickSizing = { status: 'lots' | 'below_one_lot' | string; entry_price: number; stop: number; risk_per_lot: number; lots: number; text: string }
// The list's line: the amount (null when unset), 「每筆風險額度 20,000 元，依 AI 價位換算張數」 or 未設定, and how the lots are made.
export type AiListSizing = { per_trade_risk: number | null; text: string; basis_text: string }
export type AiListGroup = { group_id: number | string; name: string; type: 'official_industry' | 'theme' | string }
// 同族群 (Issue 1504): the picks of this list in the same official industry or theme as of its list date (list_date);
// groups with the same picks are one item. text is the whole line, folded under summary; both null when there is none.
export type AiListGroupOverlapItem = { group_ids: (number | string)[]; names: string[]; types: string[]; ranks: number[]; symbols: string[]; count: number; text: string }
export type AiListGroupOverlap = {
  list_date: string | null
  source: string | null
  items: AiListGroupOverlapItem[]
  no_data_ranks: number[]
  no_data_symbols: string[]
  text: string | null
  // The fold's one line: 「同族群 2 組，曝險重疊」 (or 「族群無資料 N 檔」); null with no text.
  summary: string | null
}
// The two AI lists (#1232): short (ai_short_v1) and hold.
export type AiListKind = 'short' | 'hold'
// The pick is in the other list too, as that list is shown: 「也在持有 #2」 (#1223 Q11 A);
// session_date is that list's day when it is not this one's, 「也在持有 #2（11/26）」.
export type AiListAlsoIn = { kind: AiListKind; rank: number; session_date: string | null; text: string }
export type AiListFailure = { session_date: string; status: string; reason: string | null; reason_text: string; text: string }
// The day's state of a list (Issue 1603, app.ai_list.briefing): today's own list new or empty, a rerun (by hand, or done
// after 08:45), today's failure (failed: failed or rejected; missing: no row); stale when the list shown is not the day's.
export type AiListBriefingState = 'new' | 'empty' | 'rerun' | 'failed' | 'missing'
export type AiListBriefing = {
  day: string
  state: AiListBriefingState | string
  state_text: string
  text: string
  reason: string | null
  reason_text: string | null
  reading_id: number | null
  status: string // the day's row's status (done, failed, rejected); 'missing' without a row
  trigger: string | null
  pick_count: number | null
  generated_at: string | null
  generated_text: string | null
  list_date: string | null
  stale: { session_date: string; text: string } | null
}
export type AiListResponse = {
  status: 'done' | 'missing' | string
  // Issue 1603: absent from an older API.
  briefing?: AiListBriefing | null
  kind: AiListKind
  title: string
  mark: string
  // The short list's line under its title (#1223 Q13 A); null for the hold list.
  note: string | null
  today: string
  session_date: string | null
  list_date: string | null
  is_today: boolean
  prompt_version: string
  llm_model: string | null
  finished_at: string | null
  // The latest day had no list of its own: the list shown is the one before it.
  failure: AiListFailure | null
  missing_text: string | null
  // The short list's last session (checks_json.horizon_end) and 「短線到期 MM/DD」; null for the hold list.
  horizon_end: string | null
  horizon_text: string | null
  market: { stance: string; stance_text: string; confidence: string; confidence_text: string; basis: string[]; basis_text: string; reasons: AiListReason[] } | null
  sectors: { group_id: string; name: string; direction: string; direction_text: string; reasons: AiListReason[] }[]
  group_overlap: AiListGroupOverlap
  sizing: AiListSizing
  picks: AiListPick[]
  empty_reason: string | null
  empty_text: string | null
  data_gaps: string[]
  input_gaps: string[]
}

// 效能趨勢 (Issue 1668, GET /api/system/perf; docs/ops/PERF_TIMING.md 效能趨勢).
export type PerfOverlap = 'normal' | 'daily' | 'news'
export type PerfVerdict = 'ok' | 'regressed' | 'insufficient'
export type PerfRollupRow = {
  day: string
  version: string
  method: string
  route: string
  overlap: PerfOverlap
  samples: number
  ok: number
  errors: number
  cancelled: number
  cache_known: number
  cache_hits: number
  total_median_ms: number | null
  total_p95_ms: number | null
  ttfb_median_ms: number | null
  sql_count_median: number | null
  insufficient: boolean
}
export type PerfSide = { day?: string; n?: number; ok: number; p95: number | null; errors: number; samples?: number; median?: number | null }
export type PerfVersionRoute = { method: string; route: string; previous: PerfSide | null; current: PerfSide | null; verdict: PerfVerdict; reasons: string[] }
export type PerfRegressRow = {
  overlap: string
  visit: 'first' | 'revisit' | 'parallel'
  page?: string
  name?: string
  baseline: PerfSide | null
  candidate: PerfSide | null
  verdict: PerfVerdict
  reasons: string[]
}
export type PerfRegressResult = {
  baseline: string | null
  candidate: string | null
  finished_at: string | null
  verdict: PerfVerdict | null
  data_date: string | null
  // #1699: 'interleaved' (ABBA) or 'sequential' (new migration) and the seconds the check waited for other
  // containers; null for files before it.
  order_mode?: 'interleaved' | 'sequential' | null
  order_reason?: 'migration' | 'head_unknown' | null
  load_waited_s?: number | null
  pages: PerfRegressRow[]
  requests: PerfRegressRow[]
}
export type SystemPerf = {
  days: number
  min_samples: number
  rule: { ratio: number; min_delta_ms: number; min_extra_errors: number; statistics?: string[] }
  rows: PerfRollupRow[]
  versions: { current: string | null; previous: string | null; routes: PerfVersionRoute[] }
  regress: PerfRegressResult[]
}

// GET /api/compare (Issue 1670, docs/spec/compare.md): 2～5 stocks on one base date.
export type CompareSectionId = 'relative_strength' | 'price_volume' | 'chips' | 'revenue' | 'valuation' | 'risk'
export type CompareMetricId =
  | 'rs_market_20d' | 'rs_group_20d'
  | 'change_1d' | 'return_20d' | 'volume_ratio_20d'
  | 'institutional_net_1d' | 'institutional_net_5d'
  | 'revenue_yoy'
  | 'pe_ratio' | 'pb_ratio' | 'dividend_yield'
  | 'volatility_20d' | 'max_drawdown_60d'
export type CompareReason =
  | 'not_found' | 'no_base_date' | 'not_listed' | 'halted' | 'no_bar' | 'new_listing' | 'short_history' | 'window_gap'
  | 'taiex_missing' | 'not_applicable' | 'no_group' | 'group_not_scored' | 'not_published' | 'source_blank'
// value null always has a reason; fractions for returns, yields and rates, shares for the institutional nets.
export type CompareMetric = {
  value: number | null
  as_of: string | null
  source: string | null
  reason: CompareReason | null
  detail: Record<string, string | number | null> | null
}
export type CompareItem = {
  key: string
  instrument: { exchange: string; symbol: string; name: string; instrument_type: string; industry: string | null } | null
  metrics: Partial<Record<CompareMetricId, CompareMetric>>
}
export type CompareResponse = {
  as_of: string | null
  requested_as_of: string | null
  latest_as_of: string | null
  data_as_of: string | null
  // The base date picker's sessions, newest first.
  sessions: string[]
  sections: Array<{ id: CompareSectionId; metrics: CompareMetricId[] }>
  items: CompareItem[]
}

// AI 推薦逐筆 (Issue 1671, GET /api/ai-list/trace): each champion list with its push and each pick with its result.
export type AiTracePushState = 'pushed' | 'rerun' | 'not_pushed' | 'no_record'
export type AiTracePush = { state: AiTracePushState | string; text: string; detail: string; sent_at: string | null; send_ids: number[]; failed_ids: number[] }
// One scored horizon (ai_list_scores, the kind's own score version): its result and the D-open hold beside it.
export type AiTraceResult = {
  score_id: number
  horizon: string
  horizon_text: string
  score_version: string
  state: string
  return: number | null
  text: string
  end_date: string | null
  execution_date: string | null
  execution_price: number | null
  first_trigger?: string | null
  reason: string | null
  open_hold_return: number | null
  open_hold_excess: number | null
}
// Where a pick stands now (its levels walked over the stored bars), until its horizon is scored.
export type AiTraceCurrent = {
  state: string
  text: string
  return: number | null
  price_date: string | null
  price_source: string | null
  sessions: number
  execution_date: string | null
  execution_price: number | null
}
export type AiTracePick = {
  pick_id: number
  rank: number
  symbol: string
  exchange: string | null
  name: string | null
  setup: string
  setup_text: string
  basis_text: string
  confidence_text: string
  method_text: string
  reasons: AiListReason[]
  exit_conditions: AiListReason[]
  levels_status: string
  levels: AiListLevels | null
  levels_text: string | null
  entry_condition: string | null
  risk_reward: number | null
  valid_sessions: number
  valid_until: string | null
  results: AiTraceResult[]
  result: AiTraceResult | null
  primary_horizon: string
  primary_horizon_text: string
  current: AiTraceCurrent | null
  plan: { id: number; status: string } | null
}
export type AiTraceReading = {
  reading_id: number
  kind: AiListKind
  kind_text: string
  title: string
  session_date: string
  list_date: string
  sequence: number
  trigger: string
  prompt_version: string
  prompt_sha256: string
  model_alias: string | null
  llm_model: string | null
  finished_at: string | null
  finished_text: string | null
  push: AiTracePush
  pick_count: number
  empty_reason: string | null
  picks: AiTracePick[]
}
export type AiTraceResponse = {
  kind: AiListKind | null
  today: string
  mark: string
  inference: string
  note: string
  records_since: string | null
  days: string[]
  next_before: string | null
  readings: AiTraceReading[]
}

// ---- 選股工作台 (Issue 1711; docs/spec/workbench.md 端點): /api/workbench/flow, /hot-stocks and /mine ----
export type WorkbenchBoard = 'industry' | 'theme'
export type WorkbenchTrend = 'warming' | 'cooling' | 'mixed' | 'no_data'
export type WorkbenchFlowStock = {
  instrument_id: number
  exchange: string
  symbol: string
  name: string
  turnover: number | null
  return_1d: number | null
}
export type WorkbenchFlowGroup = {
  group_id: string
  name: string
  rank: number | null
  prior_rank: number | null
  members: number
  with_return: number
  share: number | null
  share_change_pp_5: number | null
  share_change_pp_10: number | null
  share_change_pp_20: number | null
  rs_1d: number | null
  rs_5d: number | null
  rs_10d: number | null
  rs_20d: number | null
  breadth: { up: number; down: number; flat: number }
  trend_5: WorkbenchTrend
  trend_10: WorkbenchTrend
  trend_20: WorkbenchTrend
  turnover_missing: number
  representatives: WorkbenchFlowStock[]
}
export type WorkbenchMover = { group_id: string; name: string; share_change_pp_5: number }
export type WorkbenchFlowBoard = {
  board: WorkbenchBoard
  label: string
  rank_source: string
  rank_date: string | null
  prior_rank_date: string | null
  // no_hot_group_v1 / no_theme_heat_v1: the rank source has no row on T (the other figures are still computed).
  empty_reason: string | null
  groups: WorkbenchFlowGroup[]
  inflow: WorkbenchMover[]
  outflow: WorkbenchMover[]
}
export type WorkbenchFlowResponse = {
  version: string
  spec: string
  source?: 'stored' | 'computed' | string
  requested_date: string | null
  data_date: string | null
  sessions: string[]
  windows: number[]
  total_turnover: number | null
  // no_taiex_session: no TAIEX session at all (boards is empty).
  empty_reason: string | null
  boards: Partial<Record<WorkbenchBoard, WorkbenchFlowBoard>>
}
export type WorkbenchListKind = 'short' | 'hold'
export type WorkbenchStatusCode = 'selected' | 'ranked' | 'cap' | 'outside_pool' | 'risk' | 'levels' | 'no_data'
export type WorkbenchStatus = { code: WorkbenchStatusCode | string; label: string; detail: string }
export type WorkbenchListHead = {
  kind: WorkbenchListKind
  label: string
  status: string
  reason: string | null
  reason_text: string | null
  list_date: string | null
  pool_versions: string[]
  pool_read: boolean
  pool_note: string | null
  briefing: AiListBriefing | null
}
type WorkbenchListsHead = {
  version: string
  spec: string
  requested_session_date: string | null
  session_date: string | null
  data_date: string | null
  inference: string
  lists: Partial<Record<WorkbenchListKind, WorkbenchListHead>>
  // no_ai_list_reading / no_taiex_session
  empty_reason: string | null
}
export type WorkbenchHotStock = {
  instrument_id: number
  exchange: string
  symbol: string
  name: string
  turnover: number | null
  status: Record<WorkbenchListKind, WorkbenchStatus>
}
export type WorkbenchHotGroup = { group_id: string; name: string; rank: number; representatives: WorkbenchHotStock[] }
export type WorkbenchHotBoard = {
  board: WorkbenchBoard
  label: string
  rank_source: string
  rank_date: string | null
  empty_reason: string | null
  groups: WorkbenchHotGroup[]
}
export type WorkbenchHotStocksResponse = WorkbenchListsHead & { boards: Partial<Record<WorkbenchBoard, WorkbenchHotBoard>> }
export type WorkbenchMineSource = 'holding' | 'plan' | 'watchlist'
export type WorkbenchMineStock = {
  instrument_id: number
  exchange: string
  symbol: string
  name: string
  sources: WorkbenchMineSource[]
  industry_ids: string[] | null
  theme_ids: string[] | null
  status: Record<WorkbenchListKind, WorkbenchStatus>
}
export type WorkbenchMineResponse = WorkbenchListsHead & { stocks: WorkbenchMineStock[] }
