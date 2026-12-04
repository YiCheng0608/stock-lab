import type { BadgeTone } from '../components/ui'
import type { TrackingPlan, TrackingPlanSession } from '../types'
import { formatDate, formatPrice } from '../candidates/candidates'
import { formatTaipeiDay } from '../dates'

// User tracking plans (plan_tracking_v1/v2, #253, #444): labels, formatting and copy for the actions page and the
// "加入追蹤" buttons. Copy follows UI_COPY_SPEC §11; status badges follow DESIGN_SYSTEM §7.

export const TRACKING_TITLE = '追蹤計畫'
export const HISTORY_TITLE = '追蹤回看'
export const EMPTY_OPEN_TEXT = '尚未建立追蹤計畫。可從今日候選或個股研究條件加入。'
export const EMPTY_CLOSED_TEXT = '尚無已結束的計畫。'
export const CONFLICT_TEXT = '行情有更正，狀態待核對'
export const NO_CONDITION_TEXT = '目前沒有成立的研究條件，無法建立追蹤計畫'
export const ADD_LABEL = '加入追蹤'
export const TRACKED_LABEL = '已在追蹤'
export const PLAN_PAGE_SIZE = 20

export const PLAN_STATUS: Record<string, { label: string; tone: BadgeTone }> = {
  pending: { label: '待觸發', tone: 'primary' },
  triggered: { label: '已觸發', tone: 'warning' },
  target_hit: { label: '達標', tone: 'success' },
  invalidated: { label: '失效', tone: 'error' },
  incomparable: { label: '無法比較', tone: 'warning' },
  expired: { label: '到期', tone: 'default' },
  closed: { label: '期滿結算', tone: 'default' },
  not_entered: { label: '未進場', tone: 'default' },
  cancelled: { label: '已取消', tone: 'default' },
}

export function planStatus(status: string): { label: string; tone: BadgeTone } {
  return PLAN_STATUS[status] ?? { label: '狀態待核實', tone: 'warning' }
}

// The stored status stays shown; a recomputation the plan may not move to only adds this note (docs/spec/tracking.md).
export function hasTransitionConflict(plan: Pick<TrackingPlan, 'data_quality'>): boolean {
  return plan.data_quality === 'transition_conflict'
}

const SESSION_STATUS: Record<string, string> = {
  not_triggered: '未觸發',
  active: '已模擬成交',
  target_1_hit: '達標',
  invalidated: '失效',
  ambiguous: '順序不明',
  suspended: '停牌',
  not_entered: '未進場',
}

export function sessionStatusLabel(status: string): string {
  return SESSION_STATUS[status] ?? '狀態待核實'
}

export function sessionTriggers(session: Pick<TrackingPlanSession, 'entry_trigger' | 'target_trigger' | 'invalid_trigger'>): string {
  const hits = [session.entry_trigger && '進場', session.target_trigger && '目標', session.invalid_trigger && '失效'].filter(Boolean)
  return hits.length ? hits.join('、') : '—'
}

export function planSourceLabel(kind: string): string {
  return kind === 'candidate' ? '今日候選' : kind === 'stock' ? '個股研究條件' : kind === 'ai_list' ? 'AI 名單' : '來源待核實'
}

// The list of an AI plan's pick (Issue 1234): 「AI 短線名單」 or 「AI 持有名單」; 「AI 名單」 when unknown.
const AI_LIST_NAMES: Record<string, string> = { short: 'AI 短線名單', hold: 'AI 持有名單' }

// 「AI 短線名單 11/30」: a plan from the AI list (Issue 1148) names its list (Issue 1234) and the list's day.
function aiListName(plan: Pick<TrackingPlan, 'ai_list'>): string {
  const name = AI_LIST_NAMES[plan.ai_list?.kind ?? ''] ?? 'AI 名單'
  const day = formatDate(plan.ai_list?.session_date)
  return day ? `${name} ${day.slice(5)}` : name
}

// The card's eyebrow after the market: the rule strategy, or the AI list of the plan.
export function planStrategyText(plan: Pick<TrackingPlan, 'source_kind' | 'strategy' | 'ai_list'>, ruleLabel: (strategy: string) => string): string {
  return plan.source_kind === 'ai_list' ? aiListName(plan) : ruleLabel(plan.strategy)
}

// 「價位是 AI 推論，未經驗證（名單日 11/27 收盤基準）」 on an AI list plan's card.
export function planAiMarkText(plan: Pick<TrackingPlan, 'ai_list'>): string {
  const listDay = formatDate(plan.ai_list?.list_date)
  return `價位是 AI 推論，未經驗證${listDay ? `（名單日 ${listDay.slice(5)} 收盤基準）` : ''}`
}

const isFiniteNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

// Signed percent with two decimals: 0.0123 -> "+1.23%".
export function formatSignedReturn(value: number | null | undefined): string {
  if (!isFiniteNumber(value)) return '—'
  const percent = (value * 100).toFixed(2)
  return (value > 0 ? '+' : '') + (percent === '-0.00' ? '0.00' : percent) + '%'
}

// The created date is the Taipei day of the UTC instant (UI_COPY_SPEC §1).
export function planDateLine(plan: Pick<TrackingPlan, 'plan_date' | 'created_at'>): string {
  return `計畫資料日 ${formatDate(plan.plan_date) ?? '待核實'} · 建立 ${formatTaipeiDay(plan.created_at) ?? '待核實'}`
}

export function planProgressLine(plan: Pick<TrackingPlan, 'sessions_observed' | 'window_sessions'>): string {
  return `第 ${plan.sessions_observed}／${plan.window_sessions} 個交易日`
}

export function planExecutionLine(plan: Pick<TrackingPlan, 'execution_date' | 'execution_price'>): string {
  return plan.execution_date ? `模擬成交 ${formatDate(plan.execution_date)} ${formatPrice(plan.execution_price)}` : '尚未模擬成交'
}

export function planExitLine(plan: Pick<TrackingPlan, 'outcome_date' | 'outcome_price'>): string | null {
  return plan.outcome_date && isFiniteNumber(plan.outcome_price) ? `模擬出場 ${formatDate(plan.outcome_date)} ${formatPrice(plan.outcome_price)}` : null
}

// plan_tracking_v2: the fill session opened beyond a level, so the plan was never entered (docs/spec/tracking.md).
const NOT_ENTERED_TEXT: Record<string, string> = {
  gap_above_target: '成交當日開盤已在目標以上，不模擬進場',
  gap_below_invalid: '成交當日開盤已在停損以下，不模擬進場',
}

function incomparableText(plan: Pick<TrackingPlan, 'status' | 'status_reason' | 'incomparable_reason' | 'execution_date'>): string {
  if (plan.status === 'cancelled') return '已取消'
  if (plan.status === 'not_entered') return NOT_ENTERED_TEXT[plan.status_reason ?? ''] ?? '未模擬進場'
  if (plan.status === 'expired' || !plan.execution_date) return '視窗內未模擬成交'
  if (plan.status_reason === 'same_session_stop_and_target') return '同一交易日停損與目標一都觸及，先後順序不明'
  if (plan.status_reason === 'insufficient_sessions') return '40 個交易日內該股不足 20 根日線'
  if (plan.incomparable_reason?.includes('suspended')) return '期間有停牌或不可比較的日線'
  return '原因待核實'
}

// Ended plans only: the simulated return, or why it cannot be compared. Never a win rate.
export function planResultLine(plan: TrackingPlan): string | null {
  if (plan.open) return null
  if (plan.result_comparable === true && isFiniteNumber(plan.result_return)) return `模擬報酬 ${formatSignedReturn(plan.result_return)}`
  return `模擬報酬：無法比較（${incomparableText(plan)}）`
}

// The plan's source only; the strategy, formula, score and tracking versions stay in the API (Issue 732, 3-7).
export function planSourceText(plan: Pick<TrackingPlan, 'source_kind' | 'ai_list'>): string {
  return `來源 ${plan.source_kind === 'ai_list' ? aiListName(plan) : planSourceLabel(plan.source_kind)}`
}

export function planAnchor(planId: number): string {
  return `plan-${planId}`
}

export function planLink(planId: number): string {
  return `/watch#${planAnchor(planId)}`
}

// "加入追蹤" refusals (API detail codes, docs/spec/tracking.md 使用者追蹤計畫) in everyday words.
const ADD_ERRORS: Record<string, string> = {
  stale_signal: '這個研究條件的資料日已過，請用最新資料日的條件建立',
  signal_not_conditional: '這個研究條件目前不成立，無法建立追蹤計畫',
  invalid_levels: '研究條件的價位不完整或不合理，無法建立追蹤計畫',
  candidate_signal_mismatch: '候選與研究條件不一致，請重新整理頁面',
  candidate_not_found: '找不到這筆候選，請重新整理頁面',
  signal_not_found: '找不到這個研究條件，請重新整理頁面',
  // From the AI list (Issue 1148 Q4 A).
  levels_not_checked: '這檔的價位未通過核對，無法建立追蹤計畫',
  list_expired: '這檔的價位已過有效期，無法建立追蹤計畫',
  corporate_action_since_list: '名單日後有除權息，價位基準已不同，無法建立追蹤計畫',
  pick_not_found: '找不到這檔名單，請重新整理頁面',
}

const CANCEL_ERRORS: Record<string, string> = {
  plan_already_closed: '計畫已結束，無法取消',
  plan_not_found: '找不到這個計畫，請重新整理頁面',
  plan_changed: '計畫狀態剛更新，請重新整理後再試',
}

function errorCode(error: unknown): string | null {
  return error && typeof error === 'object' && 'code' in error && typeof error.code === 'string' ? error.code : null
}

export function addPlanErrorText(error: unknown): string {
  return ADD_ERRORS[errorCode(error) ?? ''] ?? '加入失敗，請稍後再試'
}

export function cancelPlanErrorText(error: unknown): string {
  return CANCEL_ERRORS[errorCode(error) ?? ''] ?? '取消失敗，請稍後再試'
}
