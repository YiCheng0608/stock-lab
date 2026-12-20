import type { BadgeTone } from '../components/ui'
import { formatDay } from '../dates'
import type { AiListKind, AiTracePick, AiTraceReading, AiTraceResponse, AiTraceResult } from '../types'

// AI 推薦逐筆 (Issue 1671; UI_COPY_SPEC §10 AI 推薦逐筆, DESIGN_SYSTEM §7): each champion list with its push, model and
// prompt version, each pick's AI levels and reasons (推論) apart from the facts: where it stands now with the price date
// and the scored result. The backend (app.ai_list_trace) writes the sentences; the page shows them as they are.

export const AI_TRACE_PATH = '/ai-picks'
export const AI_TRACE_TITLE = 'AI 推薦逐筆'
export const AI_TRACE_ENTRY = 'AI 推薦逐筆追蹤'
export const AI_TRACE_LOADING = 'AI 推薦逐筆載入中…'
export const AI_TRACE_ERROR = '資料暫時無法載入。'
export const AI_TRACE_EMPTY = '尚無 AI 名單紀錄。'
export const AI_TRACE_OLDER = '更早的名單'
export const AI_TRACE_LATEST = '回到最新'
export const AI_TRACE_REASONS = '理由（推論）'
export const AI_TRACE_NOW = '目前'
// The returns are tracking_v2's simulation (slippage and costs), as the plan card's 模擬報酬 (DESIGN_SYSTEM §7).
export const AI_TRACE_RESULT = '模擬結果'
export const AI_TRACE_PLAN = '已在追蹤'
export const AI_TRACE_KINDS: ReadonlyArray<{ id: AiListKind | 'all'; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'short', label: '短線' },
  { id: 'hold', label: '持有' },
]

// ?kind=short|hold (else both) and ?before=YYYY-MM-DD (the page of older lists).
export function traceKind(search: URLSearchParams): AiListKind | undefined {
  const kind = search.get('kind')
  return kind === 'short' || kind === 'hold' ? kind : undefined
}

export function traceBefore(search: URLSearchParams): string | undefined {
  const before = search.get('before') ?? ''
  return /^\d{4}-\d{2}-\d{2}$/.test(before) ? before : undefined
}

export function tracePath(kind?: AiListKind, before?: string | null, pickId?: number): string {
  const query = new URLSearchParams()
  if (kind) query.set('kind', kind)
  if (before) query.set('before', before)
  const encoded = query.toString()
  return `${AI_TRACE_PATH}${encoded ? `?${encoded}` : ''}${pickId ? `#${pickAnchor(pickId)}` : ''}`
}

export const stockPath = (pick: Pick<AiTracePick, 'exchange' | 'symbol'>): string =>
  `/stocks/${encodeURIComponent(pick.exchange ?? 'TWSE')}/${encodeURIComponent(pick.symbol)}`

export const pickAnchor = (pickId: number): string => `ai-pick-${pickId}`

// The day after DAY (ISO): a page ?before= it starts with DAY's lists.
export function dayAfter(day: string): string {
  const next = new Date(`${day}T00:00:00Z`)
  next.setUTCDate(next.getUTCDate() + 1)
  return next.toISOString().slice(0, 10)
}

// The trace page at one pick of an AI list (a tracking plan's 「AI 推薦逐筆追蹤」).
export function pickTracePath(pick: { pick_id: number; kind?: AiListKind | null; session_date: string | null }): string {
  return tracePath(pick.kind ?? undefined, pick.session_date ? dayAfter(pick.session_date) : undefined, pick.pick_id)
}

const WEEKDAYS = '日一二三四五六'
// 「12/02（三）」.
export function traceDay(day: string): string {
  const date = new Date(`${day}T00:00:00Z`)
  const text = formatDay(day)
  return `${text ? text.slice(5) : day}（${WEEKDAYS[date.getUTCDay()]}）`
}

// 「AI 持有名單 · 12/02（三）」.
export function readingTitle(reading: AiTraceReading): string {
  return `${reading.title} · ${traceDay(reading.session_date)}`
}

// 「名單日 12/01 · 生成 08:22 · 模型 claude-sonnet-5-5 · 提示 ai_hold_v1」.
export function readingMeta(reading: AiTraceReading): string {
  const listDay = formatDay(reading.list_date)?.slice(5)
  return [
    listDay && `名單日 ${listDay}`,
    reading.finished_text && `生成 ${reading.finished_text}`,
    `模型 ${reading.llm_model ?? '未記錄'}`,
    `提示 ${reading.prompt_version}`,
  ].filter(Boolean).join(' · ')
}

// 實際推送 success, 補跑 warning, 未推送 and 無發送紀錄 (before the send records began) default.
const PUSH_TONES: Record<string, BadgeTone> = { pushed: 'success', rerun: 'warning', not_pushed: 'default', no_record: 'default' }
export const pushTone = (state: string): BadgeTone => PUSH_TONES[state] ?? 'default'

// As the tracking plan's badges (DESIGN_SYSTEM §7 追蹤計畫卡): 達標 success, 停損 error, 無法比較 warning, the rest default.
const RESULT_TONES: Record<string, BadgeTone> = { target_hit: 'success', stopped: 'error', incomparable: 'warning' }
export const resultTone = (state: string): BadgeTone => RESULT_TONES[state] ?? 'default'

// The other scored horizons, one muted line: 「T+5 途中 +0.36%」.
export function otherResults(pick: AiTracePick): string | null {
  const others = pick.results.filter((result) => result !== pick.result && result.horizon !== pick.result?.horizon)
  return others.length ? others.map((result) => result.text).join(' · ') : null
}

// 「開盤買進持有 +0.51%」 of the result's horizon (the D-open hold beside the levels' walk); null without it.
export function openHoldText(result: AiTraceResult): string | null {
  if (result.state === 'open_hold' || typeof result.open_hold_return !== 'number') return null
  return `同期開盤買進持有 ${(result.open_hold_return * 100).toFixed(2).replace(/^(?!-)/, '+')}%`
}

export const traceEmpty = (data: AiTraceResponse): boolean => data.readings.length === 0
