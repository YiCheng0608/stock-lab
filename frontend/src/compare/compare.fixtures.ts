import type { CompareItem, CompareMetric, CompareMetricId, CompareResponse } from '../types'

// GET /api/compare answers for the compare page checks (Issue 1670): every value present, and the missing kinds.
export const BASE = '2026-12-18'
const SECTIONS: CompareResponse['sections'] = [
  { id: 'relative_strength', metrics: ['rs_market_20d', 'rs_group_20d'] },
  { id: 'price_volume', metrics: ['change_1d', 'return_20d', 'volume_ratio_20d'] },
  { id: 'chips', metrics: ['institutional_net_1d', 'institutional_net_5d'] },
  { id: 'revenue', metrics: ['revenue_yoy'] },
  { id: 'valuation', metrics: ['pe_ratio', 'pb_ratio', 'dividend_yield'] },
  { id: 'risk', metrics: ['volatility_20d', 'max_drawdown_60d'] },
]

export const value = (number: number, source: string, extra: Partial<CompareMetric> = {}): CompareMetric => ({ value: number, as_of: BASE, source, reason: null, detail: null, ...extra })
export const missing = (reason: CompareMetric['reason'], detail: CompareMetric['detail'] = null): CompareMetric => ({ value: null, as_of: null, source: null, reason, detail })

export function fullMetrics(seed = 1): Record<CompareMetricId, CompareMetric> {
  return {
    rs_market_20d: value(0.0321 * seed, 'twse + twse_index_ohlcv'),
    rs_group_20d: value(-0.0105 * seed, 'group_daily_scores', { detail: { group_id: 'IND24', group_name: '半導體業' } }),
    change_1d: value(0.0142 * seed, 'twse'),
    return_20d: value(0.0815 * seed, 'twse'),
    volume_ratio_20d: value(1.37, 'twse'),
    institutional_net_1d: value(1_234_000 * seed, 'twse_t86'),
    institutional_net_5d: value(-5_678_000, 'twse_t86', { detail: { from: '2026-12-12' } }),
    revenue_yoy: value(0.253, 'mops_t187ap05', { as_of: '2026-11-01', detail: { revenue_month: '2026-11-01', announcement_date: '2026-12-10' } }),
    pe_ratio: value(22.45, 'twse_bwibbu_d', { detail: { report_period: '2026Q3' } }),
    pb_ratio: value(6.12, 'twse_bwibbu_d'),
    dividend_yield: value(0.0153, 'twse_bwibbu_d'),
    volatility_20d: value(0.284, 'twse'),
    max_drawdown_60d: value(-0.0921, 'twse'),
  }
}

export const stock = (exchange: string, symbol: string, name: string, metrics: CompareItem['metrics'], instrumentType = 'stock'): CompareItem => ({
  key: `${exchange}:${symbol}`,
  instrument: { exchange, symbol, name, instrument_type: instrumentType, industry: null },
  metrics,
})

const sessions = ['2026-12-18', '2026-12-17', '2026-12-16', '2026-12-15', '2026-12-12']

export function response(items: CompareItem[], extra: Partial<CompareResponse> = {}): CompareResponse {
  return { as_of: BASE, requested_as_of: null, latest_as_of: BASE, data_as_of: BASE, sessions, sections: SECTIONS, items, ...extra }
}

// An ETF (no industry, revenue or valuation) and a stock halted on the base date.
export const etfMetrics: CompareItem['metrics'] = {
  ...fullMetrics(0.5),
  rs_group_20d: missing('not_applicable'),
  revenue_yoy: missing('not_applicable'),
  pe_ratio: missing('not_applicable'),
  pb_ratio: missing('not_applicable'),
  dividend_yield: missing('not_applicable'),
}
export const haltedMetrics: CompareItem['metrics'] = Object.fromEntries(
  (Object.keys(fullMetrics()) as CompareMetricId[]).map((id) => [id, missing('halted')]),
) as CompareItem['metrics']
haltedMetrics.rs_group_20d = missing('halted', { group_id: 'IND24', group_name: '半導體業' })
haltedMetrics.revenue_yoy = fullMetrics().revenue_yoy

export const TWO = response([stock('TWSE', '2330', '台積電', fullMetrics(1)), stock('TWSE', '0050', '元大台灣50', etfMetrics, 'etf')])
export const FIVE = response([
  stock('TWSE', '2330', '台積電', fullMetrics(1)),
  stock('TWSE', '2317', '鴻海', fullMetrics(-1)),
  stock('TWSE', '0050', '元大台灣50', etfMetrics, 'etf'),
  stock('TPEx', '6999', '新上市', {
    ...fullMetrics(0.2),
    return_20d: missing('new_listing', { need: 21, have: 4 }),
    rs_market_20d: missing('new_listing', { need: 21, have: 4 }),
    rs_group_20d: missing('group_not_scored', { group_id: 'IND99', group_name: '其他業' }),
    institutional_net_5d: missing('new_listing', { missing: 2, sessions: 5 }),
    revenue_yoy: missing('new_listing'),
    pe_ratio: missing('source_blank'),
  }),
  stock('TWSE', '2400', '停牌股', haltedMetrics),
])
