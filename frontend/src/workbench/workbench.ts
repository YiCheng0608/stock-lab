import { formatDay } from '../dates'
import type {
  WorkbenchBoard,
  WorkbenchFlowBoard,
  WorkbenchFlowGroup,
  WorkbenchFlowResponse,
  WorkbenchHotStocksResponse,
  WorkbenchListKind,
  WorkbenchMineResponse,
  WorkbenchMineSource,
  WorkbenchStatus,
  WorkbenchTrend,
} from '../types'
import { WORKBENCH_PATH } from './workbenchPath'

// 選股工作台 (Issue 1711; docs/spec/workbench.md, UI_COPY_SPEC §19): the page's words, its URL and how the three answers
// read. Kept free of React so the tests drive it directly.

export { WORKBENCH_PATH }
export const WORKBENCH_TITLE = '選股工作台'

// ---- the URL: ?board=&window=&sort= (Issue 1667 返回保留: the same query keys on the way back) ----

export type WorkbenchWindow = 5 | 10 | 20
export type WorkbenchSort = 'rank' | 'change' | 'mine'
export type WorkbenchView = { board: WorkbenchBoard; window: WorkbenchWindow; sort: WorkbenchSort }

export const WORKBENCH_BOARDS: ReadonlyArray<{ id: WorkbenchBoard; label: string }> = [
  { id: 'industry', label: '產業' },
  { id: 'theme', label: '題材' },
]
export const WORKBENCH_WINDOWS: ReadonlyArray<{ id: `${WorkbenchWindow}`; label: string }> = [
  { id: '5', label: '5 日' },
  { id: '10', label: '10 日' },
  { id: '20', label: '20 日' },
]
export const WORKBENCH_SORTS: ReadonlyArray<{ id: WorkbenchSort; label: string }> = [
  { id: 'rank', label: '依名次' },
  { id: 'change', label: '依占比變化' },
  { id: 'mine', label: '我的先' },
]
export const DEFAULT_VIEW: WorkbenchView = { board: 'industry', window: 5, sort: 'rank' }

export function parseView(search: URLSearchParams): WorkbenchView {
  const board = search.get('board') === 'theme' ? 'theme' : 'industry'
  const windowValue = Number(search.get('window'))
  const window: WorkbenchWindow = windowValue === 10 || windowValue === 20 ? windowValue : 5
  const sortValue = search.get('sort')
  const sort: WorkbenchSort = sortValue === 'change' || sortValue === 'mine' ? sortValue : 'rank'
  return { board, window, sort }
}

// The search of a view: a default value writes nothing, other parameters are kept.
export function viewSearch(search: URLSearchParams, view: WorkbenchView): URLSearchParams {
  const next = new URLSearchParams(search)
  const put = (key: string, value: string, fallback: string) => {
    if (value === fallback) next.delete(key)
    else next.set(key, value)
  }
  put('board', view.board, DEFAULT_VIEW.board)
  put('window', String(view.window), String(DEFAULT_VIEW.window))
  put('sort', view.sort, DEFAULT_VIEW.sort)
  return next
}

// ---- the queries: the shared ones carry no personal parameter (docs/spec/api_cache.md, #1666) ----

export const WORKBENCH_QUERY_KEYS = {
  flow: ['workbench-flow'],
  hotStocks: ['workbench-hot-stocks'],
  mine: ['workbench-mine'],
} as const

// ---- numbers ----

const isNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

// share (a fraction) as a percent with two decimals.
export function shareText(value: number | null | undefined): string | null {
  return isNumber(value) ? (value * 100).toFixed(2) : null
}

// Δ_N is already in percentage points: two decimals with its sign.
export function changeText(value: number | null | undefined): string | null {
  if (!isNumber(value)) return null
  const magnitude = Math.abs(value).toFixed(2)
  if (magnitude === '0.00') return '0.00'
  return `${value > 0 ? '+' : '-'}${magnitude}`
}

export const changeOf = (group: WorkbenchFlowGroup, window: WorkbenchWindow): number | null => group[`share_change_pp_${window}`]
export const strengthOfWindow = (group: WorkbenchFlowGroup, window: WorkbenchWindow): number | null => group[`rs_${window}d`]
export const trendOf = (group: WorkbenchFlowGroup, window: WorkbenchWindow): WorkbenchTrend => group[`trend_${window}`]

export const TREND_LABELS: Record<WorkbenchTrend, string> = { warming: '升溫', cooling: '退潮', mixed: '分歧', no_data: '無資料' }
export const trendLabel = (trend: WorkbenchTrend | string | null | undefined): string => TREND_LABELS[trend as WorkbenchTrend] ?? TREND_LABELS.no_data

// ---- why a value is 「—」 (docs/spec/workbench.md 空資料) ----

export const SHARE_MISSING = '當天沒有成交總額'
export const changeMissing = (window: number) => `前 ${window} 日占比不全`
export const STRENGTH_MISSING = '有報酬的成員不足 3 檔'
// The answer's sessions are T and up to 20 before it: a window of N needs N + 1 of them.
export const historyMissing = (window: number) => `加權指數歷史不足 ${window + 1} 天`
export function strengthMissing(window: number, sessions: number): string {
  return sessions < window + 1 ? historyMissing(window) : STRENGTH_MISSING
}
export const PRIOR_RANK_MISSING = '5 日前沒有名次'
export const NO_REPRESENTATIVES = '無可用成交金額的成員'
// No member with a usable turnover on T while the day has a total: the API's share and Δ are null
// (workbench_flow_v2, #1734), and the reason is this one, not the day's missing total (docs/spec/workbench.md 空資料).
// Read from share, not turnover_missing: that counts only members with T's close, so a member halted on T is in
// neither and a group of one halted and one without a turnover has turnover_missing 1 of 2 members.
export const TURNOVER_ALL_MISSING = '成員都沒有成交金額'
export const turnoverMissingText = (count: number) => `${count} 檔無成交金額`
export const noMemberTurnover = (group: Pick<WorkbenchFlowGroup, 'share'>, dayTotal: number | null | undefined) =>
  !isNumber(group.share) && isNumber(dayTotal) && dayTotal > 0
export function shareCell(group: WorkbenchFlowGroup, dayTotal: number | null | undefined): { text: string | null; reason: string } {
  if (noMemberTurnover(group, dayTotal)) return { text: null, reason: TURNOVER_ALL_MISSING }
  return { text: shareText(group.share), reason: SHARE_MISSING }
}
export function changeCell(group: WorkbenchFlowGroup, window: WorkbenchWindow, dayTotal: number | null | undefined): { text: string | null; reason: string } {
  if (noMemberTurnover(group, dayTotal)) return { text: null, reason: TURNOVER_ALL_MISSING }
  return { text: changeText(changeOf(group, window)), reason: changeMissing(window) }
}
// Some members without a turnover: said on the row (the share counts the others only); none with one is the cells' reason.
export const partialTurnoverText = (group: Pick<WorkbenchFlowGroup, 'share' | 'turnover_missing'>, dayTotal: number | null | undefined) =>
  group.turnover_missing > 0 && !noMemberTurnover(group, dayTotal) ? turnoverMissingText(group.turnover_missing) : null
export const PP = '百分點'
export const NOT_RANKED = '未排名'
export const BREADTH_MISSING = '沒有 1 日報酬'

const RANK_SOURCE_NAMES: Record<string, string> = { hot_group_v1: '熱門族群分數', theme_heat_v1: '題材熱度' }
export const rankSourceName = (source: string): string => RANK_SOURCE_NAMES[source] ?? '族群名次'

// A board without ranks on T: the whole board reads 無資料 with why.
export function boardEmptyText(board: Pick<WorkbenchFlowBoard, 'empty_reason' | 'rank_source'>, dataDate: string | null): string | null {
  if (!board.empty_reason) return null
  const day = dataDate ? `${formatDay(dataDate)} ` : ''
  return `無資料（${day}沒有${rankSourceName(board.rank_source)}名次）`
}

const ANSWER_EMPTY: Record<string, string> = {
  no_taiex_session: '沒有加權指數的交易日',
  no_ai_list_reading: '還沒有任何一天的名單判讀',
}
// The reason alone (an EmptyState already says 無資料) and the sentence of a line.
export function answerEmptyReason(reason: string | null | undefined): string | null {
  if (!reason) return null
  return ANSWER_EMPTY[reason] ?? '原因未提供'
}
export function answerEmptyText(reason: string | null | undefined): string | null {
  const why = answerEmptyReason(reason)
  return why === null ? null : `無資料（${why}）`
}

// ---- sources and dates (DESIGN_SYSTEM §7: a source line per block, Chinese names, no version codes) ----

export const FLOW_SOURCE = '證交所、櫃買中心日成交與加權指數（規則計算）'
export const flowRankSource = (board: Pick<WorkbenchFlowBoard, 'rank_source'>) => `名次：${rankSourceName(board.rank_source)}`
export const HOT_SOURCE = 'AI 短線名單、AI 波段名單'
export const MINE_SOURCE = '我的持股、追蹤計畫與自選；短線、波段：AI 短線名單、AI 波段名單'
export const LIST_DATE_LABEL = '名單日'
export const AI_MARK = 'AI 推論'

// ---- the sections' words ----

export const SECTIONS = {
  mine: { id: 'workbench-mine', title: '我的關注', loading: '我的關注載入中…', retry: '重試載入我的關注' },
  flow: { id: 'workbench-flow', title: '族群資金流', loading: '族群資金流載入中…', retry: '重試載入族群資金流' },
  rotation: { id: 'workbench-rotation', title: '5／10／20 日輪動', loading: '輪動載入中…', retry: '重試載入輪動' },
  hot: { id: 'workbench-hot', title: '熱門股名單狀態', loading: '熱門股名單狀態載入中…', retry: '重試載入熱門股名單狀態' },
} as const
export const LOAD_ERROR = '資料暫時無法載入。'
export const MINE_EMPTY = '沒有持股、進行中的追蹤計畫或自選股票。'
export const INFLOW = '流入'
export const OUTFLOW = '流出'
export const NO_MOVERS = '無'

export const SOURCE_LABELS: Record<WorkbenchMineSource, string> = { holding: '持股', plan: '追蹤', watchlist: '自選' }
export const LIST_LABELS: Record<WorkbenchListKind, string> = { short: '短線', hold: '波段' }
export const LIST_KINDS: readonly WorkbenchListKind[] = ['short', 'hold']

// ---- personalisation: merged on the page from /mine only (the shared answers have no personal field) ----

export type MineIndex = { stocks: ReadonlySet<number>; groups: ReadonlyMap<string, number> }
export const EMPTY_MINE: MineIndex = { stocks: new Set(), groups: new Map() }

export function mineIndex(mine: WorkbenchMineResponse | undefined): MineIndex {
  if (!mine) return EMPTY_MINE
  const stocks = new Set<number>()
  const groups = new Map<string, number>()
  for (const stock of mine.stocks) {
    stocks.add(stock.instrument_id)
    for (const id of new Set([...(stock.industry_ids ?? []), ...(stock.theme_ids ?? [])])) groups.set(id, (groups.get(id) ?? 0) + 1)
  }
  return { stocks, groups }
}

export const mineCountText = (count: number) => `我的 ${count} 檔`
export const MINE_STOCK = '我的'

// 「我的先」 puts the groups with my stocks first (most first), each part in the answer's order.
function mineFirst<T extends { group_id: string }>(items: readonly T[], mine: MineIndex): T[] {
  return items
    .map((item, index) => ({ item, index, count: mine.groups.get(item.group_id) ?? 0 }))
    .sort((a, b) => Number(b.count > 0) - Number(a.count > 0) || (b.count > 0 ? b.count - a.count : 0) || a.index - b.index)
    .map((entry) => entry.item)
}

// The rotation's order: the answer's (by rank), by Δ of the window (largest first, no data last), or mine first.
export function sortGroups(groups: readonly WorkbenchFlowGroup[], view: Pick<WorkbenchView, 'sort' | 'window'>, mine: MineIndex): WorkbenchFlowGroup[] {
  if (view.sort === 'mine') return mineFirst(groups, mine)
  if (view.sort === 'change') {
    return groups
      .map((group, index) => ({ group, index, value: changeOf(group, view.window) }))
      .sort((a, b) => (a.value === null ? 1 : 0) - (b.value === null ? 1 : 0) || (b.value ?? 0) - (a.value ?? 0) || a.index - b.index)
      .map((entry) => entry.group)
  }
  return [...groups]
}

export const HOT_TOP = 5

// 族群資金流's 熱門前 5: the ranked groups in rank order; 「我的先」 reorders those five only.
export function topGroups(board: WorkbenchFlowBoard, sort: WorkbenchSort, mine: MineIndex): WorkbenchFlowGroup[] {
  const top = board.groups.filter((group) => group.rank !== null).slice(0, HOT_TOP)
  return sort === 'mine' ? mineFirst(top, mine) : top
}

export function hotGroups(data: WorkbenchHotStocksResponse, board: WorkbenchBoard, sort: WorkbenchSort, mine: MineIndex) {
  const groups = data.boards[board]?.groups ?? []
  return sort === 'mine' ? mineFirst(groups, mine) : [...groups]
}

// A stock's industry or theme cell (#1711 review 1): why it has none, apart from the flow answer still loading or failed.
export const GROUPS_LOADING = '族群資料載入中…'
export const GROUPS_FAILED = '族群資料暫時無法載入（重試在族群資金流）'
export const GROUPS_NO_DATE = '名單日之前沒有資料日'
export const GROUPS_NONE = '當天不屬於任何有效族群'
export const GROUPS_UNKNOWN = '族群資料沒有這幾個族群'
export type GroupsCell = { groups: WorkbenchFlowGroup[]; reason: string | null; loading: boolean }
export function groupsCell(ids: readonly string[] | null, board: WorkbenchFlowBoard | undefined, flow: { loading: boolean; failed: boolean }): GroupsCell {
  if (ids === null) return { groups: [], reason: GROUPS_NO_DATE, loading: false }
  if (ids.length === 0) return { groups: [], reason: GROUPS_NONE, loading: false }
  if (flow.loading) return { groups: [], reason: GROUPS_LOADING, loading: true }
  if (flow.failed || !board) return { groups: [], reason: GROUPS_FAILED, loading: false }
  const groups = groupsOf(ids, board)
  return { groups, reason: groups.length ? null : GROUPS_UNKNOWN, loading: false }
}

// A stock's groups by board, by name from the flow answer (in its rank order); ids it does not know are left out.
export function groupsOf(ids: readonly string[] | null, board: WorkbenchFlowBoard | undefined): WorkbenchFlowGroup[] {
  if (!ids || !board) return []
  const wanted = new Set(ids)
  return board.groups.filter((group) => wanted.has(group.group_id))
}

// ---- the lists' statuses (docs/spec/briefing_flow.md 名單狀態; the text is the API's) ----

// The API's detail keeps a few pool and check codes as they are stored (限額 「cap／theme_cap」, 風險 「…（risk_reward_below_min）」);
// the page writes them in words (UI_COPY_SPEC §2: no internal code on screen). Other text is the API's.
export const STATUS_CODE_WORDS: Record<string, string> = {
  cap: '候選池名額已滿',
  theme_cap: '同題材名額已滿',
  risk_reward_below_min: '風險報酬比未達門檻',
}
export function statusDetailText(status: WorkbenchStatus): string {
  return status.detail.replace(/\b(theme_cap|cap|risk_reward_below_min)\b/g, (code) => STATUS_CODE_WORDS[code] ?? code)
}

export const isSelected = (status: WorkbenchStatus | undefined) => status?.code === 'selected'
export const isNoData = (status: WorkbenchStatus | undefined) => !status || status.code === 'no_data'

// The reading row's status when neither the day's state nor a reason was read (never the code on screen).
const LIST_STATUS_WORDS: Record<string, string> = { done: '已完成', failed: '失敗', rejected: '未通過核對', missing: '未產出', error: '讀取錯誤' }

// 「短線：今日新單」, from #1603's briefing; without one, the list head's reason.
export function listStateText(data: Pick<WorkbenchHotStocksResponse, 'lists'>, kind: WorkbenchListKind): string {
  const head = data.lists[kind]
  const text = head?.briefing?.text ?? head?.reason_text ?? (head ? LIST_STATUS_WORDS[head.status] ?? null : null)
  return `${LIST_LABELS[kind]}：${text ?? '—'}`
}

// The flow answer's T; the hot-stocks answer's D.
export const dataDateOf = (data: Pick<WorkbenchFlowResponse, 'data_date'> | undefined) => data?.data_date ?? null
export const listDateText = (session: string | null) => `${LIST_DATE_LABEL} ${session ? formatDay(session) : '未提供'}`
