import type {
  WorkbenchFlowGroup,
  WorkbenchFlowResponse,
  WorkbenchHotStocksResponse,
  WorkbenchListHead,
  WorkbenchMineResponse,
  WorkbenchMineStock,
  WorkbenchStatus,
} from '../types'

// Sample answers of /api/workbench/* (docs/spec/workbench.md 端點) for the workbench tests and verify.

export const T = '2026-12-18'
export const D = '2026-12-21'

export const status = (code: string, label: string, detail: string): WorkbenchStatus => ({ code, label, detail })
export const SELECTED = status('selected', '入選', '第 2 名')
export const RANKED = status('ranked', '排序', '池內第 12 名，AI 未挑')
export const OUTSIDE = status('outside_pool', '候選池外', '候選池沒有收它')
export const CAPPED = status('cap', '限額', 'cap／theme_cap')
export const UNMADE = status('no_data', '無資料', '今天名單未產出（AI 判讀逾時）')

export function group(id: string, name: string, rank: number | null, overrides: Partial<WorkbenchFlowGroup> = {}): WorkbenchFlowGroup {
  return {
    group_id: id,
    name,
    rank,
    prior_rank: rank === null ? null : rank + 1,
    members: 12,
    with_return: 12,
    share: 0.0821,
    share_change_pp_5: 0.42,
    share_change_pp_10: -0.13,
    share_change_pp_20: 1.05,
    rs_1d: 0.0123,
    rs_5d: -0.0045,
    rs_10d: 0.021,
    rs_20d: 0.033,
    breadth: { up: 8, down: 3, flat: 1 },
    trend_5: 'mixed',
    trend_10: 'mixed',
    trend_20: 'warming',
    turnover_missing: 0,
    representatives: [
      { instrument_id: 1, exchange: 'TWSE', symbol: '2330', name: '台積電', turnover: 3.2e10, return_1d: 0.011 },
      { instrument_id: 2, exchange: 'TWSE', symbol: '2454', name: '聯發科', turnover: 1.1e10, return_1d: -0.004 },
    ],
    ...overrides,
  }
}

export function flowResponse(overrides: Partial<WorkbenchFlowResponse> = {}): WorkbenchFlowResponse {
  const industry = [
    group('ind-semi', '半導體業', 1, { trend_5: 'warming' }),
    group('ind-pc', '電腦及週邊設備業', 2, { share_change_pp_5: 1.2 }),
    group('ind-ship', '航運業', 3, { share_change_pp_5: null, rs_5d: null, trend_5: 'no_data', with_return: 2 }),
    group('ind-bio', '生技醫療業', null, { share: null, share_change_pp_5: -0.8, breadth: { up: 0, down: 0, flat: 0 } }),
  ]
  const theme = [group('th-ai', 'AI 伺服器', 1), group('th-cpo', '矽光子', 2)]
  return {
    version: 'workbench_flow_v2',
    spec: 'docs/spec/workbench.md',
    source: 'stored',
    requested_date: T,
    data_date: T,
    // T and the 20 sessions before it (the dates only count here).
    sessions: Array.from({ length: 21 }, (_, index) => (index === 20 ? T : `2026-11-${String(index + 1).padStart(2, '0')}`)),
    windows: [5, 10, 20],
    total_turnover: 4.5e11,
    empty_reason: null,
    boards: {
      industry: {
        board: 'industry', label: '產業（官方產業別）', rank_source: 'hot_group_v1', rank_date: T, prior_rank_date: '2026-12-11', empty_reason: null, groups: industry,
        inflow: [{ group_id: 'ind-pc', name: '電腦及週邊設備業', share_change_pp_5: 1.2 }],
        outflow: [{ group_id: 'ind-bio', name: '生技醫療業', share_change_pp_5: -0.8 }],
      },
      theme: {
        board: 'theme', label: '跨業題材（題材表）', rank_source: 'theme_heat_v1', rank_date: null, prior_rank_date: null, empty_reason: 'no_theme_heat_v1',
        groups: theme.map((item) => ({ ...item, rank: null, prior_rank: null })), inflow: [], outflow: [],
      },
    },
    ...overrides,
  }
}

const head = (kind: 'short' | 'hold', text: string): WorkbenchListHead => ({
  kind, label: kind === 'short' ? '短線' : '波段', status: 'done', reason: null, reason_text: null, list_date: D,
  pool_versions: [], pool_read: true, pool_note: null,
  briefing: { day: D, state: 'new', state_text: '今日新單', text, reason: null, reason_text: null, reading_id: 1, status: 'done', trigger: 'schedule', pick_count: 5, generated_at: null, generated_text: '08:21', list_date: D, stale: null },
})

export function hotResponse(overrides: Partial<WorkbenchHotStocksResponse> = {}): WorkbenchHotStocksResponse {
  return {
    version: 'workbench_hot_stocks_v1',
    spec: 'docs/spec/workbench.md',
    requested_session_date: null,
    session_date: D,
    data_date: T,
    inference: '推論',
    lists: { short: head('short', '今日新單'), hold: { ...head('hold', '今日失敗：AI 判讀逾時'), status: 'failed' } },
    empty_reason: null,
    boards: {
      industry: {
        board: 'industry', label: '產業（官方產業別）', rank_source: 'hot_group_v1', rank_date: T, empty_reason: null,
        groups: [
          { group_id: 'ind-semi', name: '半導體業', rank: 1, representatives: [
            { instrument_id: 1, exchange: 'TWSE', symbol: '2330', name: '台積電', turnover: 3.2e10, status: { short: SELECTED, hold: UNMADE } },
            { instrument_id: 2, exchange: 'TWSE', symbol: '2454', name: '聯發科', turnover: 1.1e10, status: { short: RANKED, hold: CAPPED } },
          ] },
          { group_id: 'ind-pc', name: '電腦及週邊設備業', rank: 2, representatives: [
            { instrument_id: 3, exchange: 'TWSE', symbol: '2382', name: '廣達', turnover: 9e9, status: { short: OUTSIDE, hold: UNMADE } },
          ] },
        ],
      },
      theme: { board: 'theme', label: '跨業題材（題材表）', rank_source: 'theme_heat_v1', rank_date: null, empty_reason: 'no_theme_heat_v1', groups: [] },
    },
    ...overrides,
  }
}

export const mineStock = (overrides: Partial<WorkbenchMineStock> = {}): WorkbenchMineStock => ({
  instrument_id: 3, exchange: 'TWSE', symbol: '2382', name: '廣達', sources: ['holding', 'watchlist'],
  industry_ids: ['ind-pc'], theme_ids: ['th-ai'], status: { short: OUTSIDE, hold: UNMADE }, ...overrides,
})

export function mineResponse(stocks: WorkbenchMineStock[] = [mineStock(), mineStock({ instrument_id: 1, symbol: '2330', name: '台積電', sources: ['plan'], industry_ids: ['ind-semi'], theme_ids: ['th-ai'], status: { short: SELECTED, hold: UNMADE } })]): WorkbenchMineResponse {
  const hot = hotResponse()
  return {
    version: 'workbench_mine_v1', spec: hot.spec, requested_session_date: null, session_date: hot.session_date, data_date: hot.data_date,
    inference: hot.inference, lists: hot.lists, empty_reason: null, stocks,
  }
}
