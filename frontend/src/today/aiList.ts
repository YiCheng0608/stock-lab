import { formatPrice } from '../candidates/candidates'
import { formatDay, formatTaipeiMinute } from '../dates'
import type { ChartLevels } from '../stock/stockBars'
import { LIST_PARAM } from '../candidates/mainstream'
import type { BadgeTone } from '../components/ui'
import type { AiListKind, AiListLevels, AiListPick, AiListReason, AiListResponse } from '../types'

// The today page's AI list (#1146, UI_COPY_SPEC §10 AI 名單): its words and how a pick's levels read. The backend
// (app.ai_list) gives the sentences that say why a pick has no levels; the page writes them as they are.
// Two lists (Issue 1232, Issue 1223 Q11 A): 短線 and 持有, tabs in the card's head like the hot-groups card's, the address
// ?list=short|hold (the short list by default). ?list= is the page's tab too (mainstream.ts todayListKind): short and
// hold are no list of the page's, so the page stays on 今日名單 and this card reads them.
export const AI_LIST_KINDS: ReadonlyArray<{ id: AiListKind; label: string }> = [
  { id: 'short', label: '短線' },
  { id: 'hold', label: '持有' },
]
export const AI_LIST_TITLES: Record<AiListKind, string> = { short: 'AI 短線名單', hold: 'AI 持有名單' }
// The short list's line under its title (app.ai_list.SHORT_NOTE, Issue 1223 Q13 A).
export const AI_SHORT_NOTE = '短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示'
export const AI_LIST_MARK = 'AI 推論，未經驗證'
export const AI_LIST_LOADING = 'AI 名單載入中…'
export const AI_LIST_ERROR = 'AI 名單暫時無法載入'
// 「尚無 AI 短線名單（每個交易日 08:21 開盤前產出）」 (app.ai_list.missing_text).
export const aiListMissing = (kind: AiListKind): string => `尚無 ${AI_LIST_TITLES[kind]}（每個交易日 08:21 開盤前產出）`

// The list the card shows: ?list=hold is the hold list, anything else the short list.
export function aiListKind(search: URLSearchParams): AiListKind {
  return search.get(LIST_PARAM) === 'hold' ? 'hold' : 'short'
}

// The address of a list: ?list=hold, or no list for the short list (the default); the rest stays.
export function aiListSearch(search: URLSearchParams, kind: AiListKind): URLSearchParams {
  const next = new URLSearchParams(search)
  if (kind === 'hold') next.set(LIST_PARAM, 'hold')
  else next.delete(LIST_PARAM)
  return next
}
export const AI_LIST_GAPS = '資料缺口'
export const AI_LIST_INPUT_GAPS = '名單輸入的資料缺口'
export const AI_LIST_LEVEL_REFS = '價位依據'
export const AI_LIST_EXIT = '出場條件'
// The fold under each pick (PR #1153 review 3: the first screen shows two picks at 1280×800).
export const AI_LIST_MORE = '條件與價位依據'
export const AI_LIST_ENTRY_CONDITION = '進場條件'
// The background rule list (#1142 3/4 Q3-5 A): folded under the AI list, closed at first.
export const RULE_LIST_FOLD = '規則名單（背景計算，對答案用的基準）'
export const RULE_LIST_TITLE = '規則名單'

const mmdd = (iso: string | null | undefined): string | null => {
  const day = formatDay(iso)
  return day ? day.slice(5) : null
}

// The line beside the title 「AI 短線名單」: 「2026/11/27 開盤前產出（08:22）」; null without a list.
export function aiListHead(data: AiListResponse): string | null {
  const day = formatDay(data.session_date)
  const at = formatTaipeiMinute(data.finished_at)?.slice(11)
  return day ? `${day} 開盤前產出${at ? `（${at}）` : ''}` : null
}

// 「模型 claude-sonnet-5-5 · 提示 ai_list_v1 · AI 推論，未經驗證」.
export function aiListMeta(data: AiListResponse): string {
  return [`模型 ${data.llm_model ?? '未記錄'}`, `提示 ${data.prompt_version}`, AI_LIST_MARK].join(' · ')
}

// The day's state badge (Issue 1603): 今日新單 success, 今日無推薦 default, 補跑 warning, 今日失敗 error, 今日未產出 default
// (before 08:21 and on a day off it is no fault, so not in a warning tone).
const BRIEFING_TONES: Record<string, BadgeTone> = { new: 'success', empty: 'default', rerun: 'warning', failed: 'error', missing: 'default' }
export type AiListState = { label: string; tone: BadgeTone; detail: string | null; stale: string | null }
export function aiListState(data: AiListResponse): AiListState | null {
  const briefing = data.briefing
  if (!briefing) return null
  const basis = mmdd(briefing.list_date)
  const detail = [briefing.generated_text && `生成 ${briefing.generated_text}`, basis && `基準日 ${basis}`].filter(Boolean).join(' · ')
  return { label: briefing.state_text, tone: BRIEFING_TONES[briefing.state] ?? 'default', detail: detail || null, stale: briefing.stale?.text ?? null }
}

// 「舊單，非今日訊號（11/27）」 when the list shown is not the day's (Issue 1603); from an older API 「11/27 的名單」 when the
// list is not today's (the night before, a weekend, today not made yet or failed).
export function aiListStaleBadge(data: AiListResponse): string | null {
  if (data.status !== 'done') return null
  if (data.briefing) return data.briefing.stale?.text ?? null
  if (data.is_today) return null
  const day = mmdd(data.session_date)
  return day ? `${day} 的名單` : null
}

// 「大盤 中性（把握低）· 依據：台指期夜盤＞加權指數＞隔夜消息＞美股」.
export function aiListMarket(data: AiListResponse): string | null {
  const market = data.market
  if (!market) return null
  const head = `大盤 ${market.stance_text}${market.confidence_text ? `（${market.confidence_text}）` : ''}`
  return market.basis_text ? `${head} · 依據：${market.basis_text}` : head
}

// One labelled price in the §7 entry/stop/target colour.
export type AiLevelPart = { label: string; value: string; className: 'level-entry' | 'level-stop' | 'level-target' | null }

// 進場 站上 233.00（不追價 236.50）／進場區 44.40～46.05、停損、目標一／二、RR、有效至 (UI_COPY_SPEC §10 AI 名單).
export function aiLevelParts(levels: AiListLevels): AiLevelPart[] {
  const { entry } = levels
  const entryPart: AiLevelPart = entry.type === 'breakout'
    ? { label: '進場', value: `站上 ${formatPrice(entry.low)}${entry.high > entry.low ? `（不追價 ${formatPrice(entry.high)}）` : ''}`, className: 'level-entry' }
    : { label: '進場區', value: `${formatPrice(entry.low)}～${formatPrice(entry.high)}`, className: 'level-entry' }
  const target = levels.target_2 != null ? `${formatPrice(levels.target_1)}／二 ${formatPrice(levels.target_2)}` : formatPrice(levels.target_1)
  const parts: AiLevelPart[] = [entryPart, { label: '停損', value: formatPrice(levels.stop), className: 'level-stop' }, { label: '目標一', value: target, className: 'level-target' }]
  if (typeof levels.risk_reward === 'number') parts.push({ label: 'RR', value: `${levels.risk_reward.toFixed(2)} 倍`, className: null })
  const until = mmdd(levels.valid_until)
  if (until) parts.push({ label: '有效至', value: until, className: null })
  return parts
}

// The same as one line (verify T30 mirrors it): 「進場 站上 233.00（不追價 236.50）｜停損 226.00｜…」.
export function aiLevelsText(levels: AiListLevels): string {
  return aiLevelParts(levels).map((part) => `${part.label} ${part.value}`).join('｜')
}

// Why a pick shows no levels: past its validity, or a failed check.
export function aiNoLevelsText(pick: AiListPick): string | null {
  if (pick.levels) return null
  return pick.expired_text ?? pick.levels_text
}

// The K-line card's AI lines (#1142 4/4 row 26): a breakout's entry is its low, a pullback's the middle of its zone.
export function aiChartLevels(pick: AiListPick): ChartLevels | null {
  const levels = pick.levels
  if (!levels) return null
  const entry = levels.entry.type === 'breakout' ? levels.entry.low : (levels.entry.low + levels.entry.high) / 2
  if (!(levels.stop > 0 && levels.stop < entry && entry < levels.target_1)) return null
  return { entry, stop: levels.stop, target: levels.target_1, source: 'ai' }
}

// 「1477 聚陽」.
export function aiPickName(pick: AiListPick): string {
  return [pick.symbol, pick.name].filter(Boolean).join(' ')
}

export function aiPickPath(pick: AiListPick): string {
  return `/stocks/${encodeURIComponent(pick.exchange ?? 'TWSE')}/${encodeURIComponent(pick.symbol)}`
}

// A reason's cited news (each links to its news page) and the labels of the others, once each.
export function aiReasonRefs(reason: AiListReason): { news: { id: number; label: string }[]; others: string[] } {
  const news: { id: number; label: string }[] = []
  const others: string[] = []
  for (const ref of reason.refs) {
    if (ref.kind === 'news' && typeof ref.news_id === 'number') {
      if (!news.some((item) => item.id === ref.news_id)) news.push({ id: ref.news_id, label: ref.label ?? `新聞 ${ref.news_id}` })
    } else if (ref.label && !others.includes(ref.label)) {
      others.push(ref.label)
    }
  }
  return { news, others }
}

// 「今日不適用（開盤在停損以下）」 after the evening's check on the official bar (Issue 1148), else null.
export function aiNotApplicableText(pick: AiListPick): string | null {
  return pick.levels && pick.open_check?.applicable === false ? pick.open_check.text : null
}

// 加入追蹤 is offered for the levels shown: checked and not past their validity (Issue 1148; the API refuses the rest).
export function aiCanTrack(pick: AiListPick): boolean {
  return !!pick.levels && typeof pick.pick_id === 'number'
}

// ---- 每筆風險額度 (Issue 1508, UI_COPY_SPEC §10 AI 名單): the setting row at the end of the block and each pick's lots.
// The backend (app.ai_list) writes the lines; the page writes them as they are. A conversion of the AI's levels, not an order.
export const RISK_INPUT_LABEL = '每筆風險額度（元）'
export const RISK_SAVE = '儲存'
export const RISK_CLEAR = '清除'
export const MAX_PER_TRADE_RISK = 100_000_000
export const RISK_INVALID = '請輸入 1～100,000,000 的整數（元）'
export const RISK_SAVE_FAILED = '儲存失敗，請稍後再試'
export const RISK_CLEAR_FAILED = '清除失敗，請稍後再試'

// A positive whole number of yuan up to MAX_PER_TRADE_RISK (thousands commas allowed), else null.
export function perTradeRiskFromText(value: string): number | null {
  const digits = value.trim().replace(/[,，]/g, '')
  if (!/^\d+$/.test(digits)) return null
  const amount = Number(digits)
  return Number.isSafeInteger(amount) && amount > 0 && amount <= MAX_PER_TRADE_RISK ? amount : null
}

// The sizing line split for the page: the numbers mono and tabular (DESIGN_SYSTEM §5), the words as they are.
export function sizingParts(value: string): { text: string; number: boolean }[] {
  return value.split(/(\d[\d,]*)/).filter((part) => part !== '').map((part) => ({ text: part, number: /^\d/.test(part) }))
}

export type RiskSettingClient = { save: (amount: number) => Promise<unknown>; clear: () => Promise<unknown>; refresh: () => Promise<unknown> }
export type RiskFormState = { draft: string; error: string }

function rejected(failure: unknown): boolean {
  return typeof failure === 'object' && failure !== null && (failure as { status?: unknown }).status === 422
}

// 儲存／清除: a draft that is not a positive whole number is not sent (it stays, with the error); once the API takes it the
// two lists are read again and the draft is cleared. A 422 reads as the input error, any other failure as its own.
export async function submitRiskSetting(action: 'save' | 'clear', draft: string, client: RiskSettingClient): Promise<RiskFormState> {
  if (action === 'save') {
    const amount = perTradeRiskFromText(draft)
    if (amount === null) return { draft, error: RISK_INVALID }
    try {
      await client.save(amount)
    } catch (failure) {
      return { draft, error: rejected(failure) ? RISK_INVALID : RISK_SAVE_FAILED }
    }
  } else {
    try {
      await client.clear()
    } catch {
      return { draft, error: RISK_CLEAR_FAILED }
    }
  }
  await client.refresh()
  return { draft: '', error: '' }
}
