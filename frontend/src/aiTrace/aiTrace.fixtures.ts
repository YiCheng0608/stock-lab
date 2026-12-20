import type { AiTracePick, AiTraceReading, AiTraceResponse, AiTraceResult } from '../types'

// AI 推薦逐筆 (Issue 1671): one list of each push (實際推送, 補跑, 未推送) and picks with a result, a float and failed levels,
// as GET /api/ai-list/trace gives them. Used by the tests and the PR's screenshots.

const LEVELS = {
  entry: { type: 'breakout', low: 233, high: 236.5 },
  stop: 226,
  target_1: 243.5,
  target_2: 254.5,
  risk_reward: 1.5,
  valid_sessions: 3,
  valid_until: '2026-12-04',
}

const PULLBACK = {
  entry: { type: 'pullback', low: 44.4, high: 46.05 },
  stop: 42,
  target_1: 48.95,
  target_2: null,
  risk_reward: 1.2,
  valid_sessions: 4,
  valid_until: '2026-12-15',
}

export function result(overrides: Partial<AiTraceResult> = {}): AiTraceResult {
  return {
    score_id: 1,
    horizon: 't20',
    horizon_text: 'T+20',
    score_version: 'ai_list_score_v1',
    state: 'target_hit',
    return: 0.0412,
    text: 'T+20 達標 +4.12%',
    end_date: '2026-12-29',
    execution_date: '2026-12-02',
    execution_price: 233.12,
    first_trigger: 'target_1_hit',
    reason: null,
    open_hold_return: 0.0233,
    open_hold_excess: 0.011,
    ...overrides,
  }
}

export function pick(overrides: Partial<AiTracePick> = {}): AiTracePick {
  return {
    pick_id: 11,
    rank: 1,
    symbol: '1477',
    exchange: 'TWSE',
    name: '聚陽',
    setup: 'breakout',
    setup_text: '突破',
    basis_text: '技術面＞籌碼',
    confidence_text: '把握中',
    method_text: '突破 · 技術面＞籌碼 · 把握中',
    reasons: [{ text: '根據收盤 233 創 20 日新高、量比 1.39，推論突破格局成形', refs: [] }],
    exit_conditions: [{ text: '若外資轉為連續賣超', refs: [] }],
    levels_status: 'pass',
    levels: LEVELS,
    levels_text: null,
    entry_condition: '若站上 20 日高點',
    risk_reward: 1.5,
    valid_sessions: 3,
    valid_until: '2026-12-04',
    results: [],
    result: null,
    primary_horizon: 't20',
    primary_horizon_text: 'T+20',
    current: null,
    plan: null,
    ...overrides,
  }
}

function reading(overrides: Partial<AiTraceReading> = {}): AiTraceReading {
  return {
    reading_id: 101,
    kind: 'hold',
    kind_text: '持有',
    title: 'AI 持有名單',
    session_date: '2026-12-02',
    list_date: '2026-12-01',
    sequence: 1,
    trigger: 'scheduler',
    prompt_version: 'ai_hold_v1',
    prompt_sha256: '0'.repeat(64),
    model_alias: 'sonnet',
    llm_model: 'claude-sonnet-5-5',
    finished_at: '2026-12-02T00:22:00+00:00',
    finished_text: '08:22',
    push: { state: 'pushed', text: '實際推送', detail: '08:45 送出', sent_at: '2026-12-02T00:45:00+00:00', send_ids: [7], failed_ids: [] },
    pick_count: 0,
    empty_reason: null,
    picks: [],
    ...overrides,
  }
}

const t5 = result({ score_id: 2, horizon: 't5', horizon_text: 'T+5', state: 'midway', return: 0.0036, text: 'T+5 途中 +0.36%', first_trigger: null })
const t20 = result()

export const PUSHED = reading({
  pick_count: 2,
  picks: [
    pick({ results: [t5, t20], result: t20, plan: { id: 5, status: 'target_hit' } }),
    pick({
      pick_id: 12,
      rank: 2,
      symbol: '9999',
      name: '範例',
      levels_status: 'fail',
      levels: null,
      levels_text: '價位未通過核對，未顯示',
      entry_condition: null,
      results: [result({ score_id: 3, horizon: 't20', state: 'levels_failed', return: null, text: 'T+20 價位未通過核對' })],
      result: result({ score_id: 3, horizon: 't20', state: 'levels_failed', return: null, text: 'T+20 價位未通過核對' }),
    }),
  ],
})

export const RERUN = reading({
  reading_id: 102,
  kind: 'short',
  kind_text: '短線',
  title: 'AI 短線名單',
  session_date: '2026-12-16',
  list_date: '2026-12-15',
  sequence: 2,
  trigger: 'manual',
  prompt_version: 'ai_short_v1',
  finished_at: '2026-12-16T00:50:00+00:00',
  finished_text: '08:50',
  push: { state: 'rerun', text: '補跑', detail: '手動執行，08:50 完成，不在 08:45 的通知裡', sent_at: null, send_ids: [], failed_ids: [] },
  pick_count: 1,
  picks: [
    pick({
      pick_id: 21,
      symbol: '2618',
      name: '長榮航',
      setup: 'pullback_support',
      method_text: '回檔到支撐 · 技術面 · 把握中',
      levels: PULLBACK,
      primary_horizon: 't5',
      primary_horizon_text: 'T+5',
      results: [result({ score_id: 4, horizon: 't1', horizon_text: 'T+1', state: 'open_hold', return: 0.0051, text: 'T+1 開盤買進持有 +0.51%', score_version: 'ai_short_score_v1' })],
      current: { state: 'holding', text: '模擬浮盈虧 +2.15%（12/18 收盤）', return: 0.0215, price_date: '2026-12-18', price_source: 'twse_mi_index', sessions: 3, execution_date: '2026-12-16', execution_price: 45.02 },
    }),
  ],
})

export const NOT_PUSHED = reading({
  reading_id: 103,
  session_date: '2026-11-30',
  list_date: '2026-11-27',
  prompt_version: 'ai_list_v1',
  push: { state: 'not_pushed', text: '未推送', detail: '沒有發送紀錄', sent_at: null, send_ids: [], failed_ids: [] },
  pick_count: 1,
  picks: [
    pick({
      pick_id: 31,
      symbol: '3035',
      name: '智原',
      current: { state: 'waiting', text: '未成交（12/18 收盤）', return: null, price_date: '2026-12-18', price_source: 'twse_mi_index', sessions: 14, execution_date: null, execution_price: null },
    }),
  ],
})

// Before the send records began (#1671 review 2): 無發送紀錄, not 未推送.
export const NO_RECORD = reading({
  ...NOT_PUSHED,
  reading_id: 104,
  session_date: '2026-11-27',
  list_date: '2026-11-26',
  push: { state: 'no_record', text: '無發送紀錄', detail: '發送紀錄自 11/30 起才有', sent_at: null, send_ids: [], failed_ids: [] },
})

export const TRACE: AiTraceResponse = {
  kind: null,
  today: '2026-12-18',
  mark: 'AI 推論，未經驗證',
  inference: '推論',
  note: '浮盈虧與結果照 tracking_v2 以日 K 模擬：買賣各 5 bps 滑價、扣 58.5 bps 來回成本；不是實際成交',
  records_since: '2026-11-30',
  days: ['2026-12-16', '2026-12-02', '2026-11-30'],
  next_before: '2026-11-30',
  readings: [RERUN, PUSHED, NOT_PUSHED],
}
