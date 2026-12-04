import type { ReactElement } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'

import {
  CONFLICT_TEXT,
  EMPTY_CLOSED_TEXT,
  EMPTY_OPEN_TEXT,
  NO_CONDITION_TEXT,
  PLAN_STATUS,
  addPlanErrorText,
  cancelPlanErrorText,
  formatSignedReturn,
  planDateLine,
  planResultLine,
} from './tracking'
import { aiListPlan, ambiguous, cancelled, conflict, detailResponse, expired, invalidated, listResponse, notEntered, plan, suspendedClose, targetHit, triggered } from './tracking.fixtures'
import { PageDateContext } from '../components/pageDate'
import { removedCopyIn } from '../removedCopy.fixtures'
import { AddPlanButton, PlanCard, PlanHistory, StockPlanPanel, TrackingSection } from './TrackingViews'
import type { StrategyDecision } from '../types'

// Standalone regression module (no browser, no server, no network) for the user tracking plans (#253):
// plan cards per status, the actions page sections, the history table and the "加入追蹤" buttons.
const check = (condition: boolean, message: string) => { if (!condition) throw new Error(message) }
const count = (markup: string, needle: string) => markup.split(needle).length - 1
const slice = (markup: string, start: string, end: string) => {
  const from = markup.indexOf(start)
  return from < 0 ? '' : markup.slice(from, markup.indexOf(end, from + start.length))
}
function render(element: ReactElement, cache: Array<[readonly unknown[], unknown]> = [], location = '/actions') {
  const client = new QueryClient()
  for (const [key, data] of cache) client.setQueryData(key, data)
  return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element}</StaticRouter></QueryClientProvider>)
}

// ---- formatting ----
check(formatSignedReturn(0.0939) === '+9.39%' && formatSignedReturn(-0.0268) === '-2.68%' && formatSignedReturn(0) === '0.00%', 'signed returns, two decimals')
check(formatSignedReturn(-0.00001) === '0.00%' && formatSignedReturn(null) === '—', 'no negative zero, null is 「—」')
check(planDateLine(plan()) === '計畫資料日 2026/10/16 · 建立 2026/10/16', 'plan date and creation date line')
check(planDateLine({ ...plan(), created_at: '2026-10-16T16:30:00+00:00' }).endsWith('建立 2026/10/17'), 'created date is the Taipei date')
check(planDateLine({ ...plan(), created_at: 'nope' }).endsWith('建立 待核實'), 'a bad instant is 待核實')

// ---- status badges (DESIGN_SYSTEM §7) ----
const tones: Record<string, [string, string]> = {
  pending: ['待觸發', 'primary'], triggered: ['已觸發', 'warning'], target_hit: ['達標', 'success'], invalidated: ['失效', 'error'],
  incomparable: ['無法比較', 'warning'], expired: ['到期', 'default'], closed: ['期滿結算', 'default'], not_entered: ['未進場', 'default'], cancelled: ['已取消', 'default'],
}
for (const [status, [label, tone]] of Object.entries(tones)) {
  check(PLAN_STATUS[status].label === label && PLAN_STATUS[status].tone === tone, `${status} is ${label} (${tone})`)
}
for (const item of [plan(), triggered(), targetHit(), invalidated(), expired(), suspendedClose(), ambiguous(), notEntered(), cancelled()]) {
  const markup = render(<PlanCard plan={item} />)
  const [label, tone] = tones[item.status]
  const badge = tone === 'default' ? `class="badge badge-compact">${label}</span>` : `class="badge badge-${tone} badge-compact">${label}</span>`
  check(markup.includes(badge), `${item.status} card has the ${label} badge`)
  check(markup.includes(`id="plan-${item.id}"`) && markup.includes(`id="plan-${item.id}-history"`), `${item.status} card has its anchors`)
  check(!markup.includes('勝率'), `${item.status} card never says 勝率`)
}
// #661 AC-3 (D-a): a plan card of the page date drops its date badge; one whose latest simulated session is earlier
// keeps 「資料 YYYY/MM/DD」; the status badge stays either way (decision 6835320079 conditions 2 and 5).
const cardOn = (day: string, item = plan()) => render(<PageDateContext.Provider value={day}><PlanCard plan={item} /></PageDateContext.Provider>)
const sameDayCard = cardOn('2026-10-16', plan({ last_session_date: '2026-10-16' }))
check(!sameDayCard.includes('date-badge') && sameDayCard.includes('>待觸發</span>'), `plan card of the page date: no date badge, the status stays: ${sameDayCard.slice(0, 400)}`)
check(cardOn('2026-10-16', plan({ last_session_date: '2026-10-13' })).includes('資料 2026/10/13'), 'plan card whose last session is earlier than the page: 「資料 2026/10/13」')
check(render(<PlanCard plan={plan({ last_session_date: '2026-10-16' })} />).includes('資料 2026/10/16'), 'plan card with no known page date keeps its date')

// ---- simulated result lines ----
check(planResultLine(plan()) === null && planResultLine(triggered()) === null, 'open plans have no result')
check(planResultLine(targetHit()) === '模擬報酬 +9.39%' && planResultLine(invalidated()) === '模擬報酬 -2.68%', 'comparable results')
check(planResultLine(expired()) === '模擬報酬：無法比較（視窗內未模擬成交）', 'expired: no fill')
check(planResultLine(suspendedClose()) === '模擬報酬：無法比較（期間有停牌或不可比較的日線）', 'suspension makes it incomparable')
check(planResultLine(ambiguous()) === '模擬報酬：無法比較（同一交易日停損與目標一都觸及，先後順序不明）', 'same-session stop and target')
check(planResultLine(cancelled()) === '模擬報酬：無法比較（已取消）', 'cancelled')
check(planResultLine(notEntered()) === '模擬報酬：無法比較（成交當日開盤已在目標以上，不模擬進場）', 'gap over the target: not entered')
check(planResultLine(notEntered({ status_reason: 'gap_below_invalid' })) === '模擬報酬：無法比較（成交當日開盤已在停損以下，不模擬進場）', 'gap under the invalid price: not entered')
check(render(<PlanCard plan={notEntered()} />).includes('尚未模擬成交') && !render(<PlanCard plan={notEntered()} />).includes('模擬出場'), 'a plan not entered has no fill and no exit')
check(planResultLine(plan({ status: 'incomparable', status_reason: 'insufficient_sessions', open: false, result_comparable: false, execution_date: '2026-10-19' })) === '模擬報酬：無法比較（40 個交易日內該股不足 20 根日線）', 'too few bars')

// ---- one card ----
const pending = render(<PlanCard plan={plan()} />)
for (const text of ['2377', '微星', '上市 · 突破條件', '資料 2026/10/16', '計畫資料日 2026/10/16 · 建立 2026/10/16', '第 0／20 個交易日', '尚未模擬成交', '>取消追蹤</button>', 'href="/stocks/TWSE/2377"']) {
  check(pending.includes(text), `pending card shows ${text}`)
}
check(pending.includes('class="level-entry">161.50') && pending.includes('class="level-stop">157.82') && pending.includes('class="level-target">167.39'), 'level colours as the candidate card')
check(pending.includes('<dt>目標一（元）</dt>') && pending.includes('<dt>進場區（元）</dt>') && pending.includes('<dt>停損（元）</dt>') && !pending.includes('<dt>目標</dt>'), 'Issue 463: the plan tracks 目標一 and the levels name 元')
check(!pending.includes('失效價'), 'Issue 581: the plan card names the stop 停損, as the candidate card')
check(!pending.includes('模擬報酬') && !pending.includes(CONFLICT_TEXT), 'pending card has no result and no conflict note')
const filled = render(<PlanCard plan={triggered()} />)
check(filled.includes('模擬成交 2026/10/20 161.58') && filled.includes('第 3／20 個交易日') && filled.includes('資料 2026/10/21'), 'triggered card: fill, progress and last tracked date')
const hit = render(<PlanCard plan={targetHit()} />)
check(hit.includes('上櫃 · 回踩條件') && hit.includes('13.05～13.35') && hit.includes('模擬出場 2026/10/07 14.49') && hit.includes('模擬報酬 +9.39%'), 'ended card: zone, exit and return')
check(!hit.includes('取消追蹤'), 'an ended plan cannot be cancelled')
// Issue 732 (3-7, N-3): the details name the source only; the strategy, formula, score and tracking versions left.
check(hit.includes('<summary>來源與逐日明細</summary><p class="small-note">來源 個股研究條件</p>') && !removedCopyIn(hit).length, `the source only in the details: ${removedCopyIn(hit).join('、')}`)
check(pending.includes('<p class="small-note">來源 今日候選</p>') && !pending.includes('candidate_score_v1') && !pending.includes('策略版本'), 'candidate plans name the source, no versions')
// Issue 1148: a plan from the AI list names its list and marks its levels as inference.
const aiPlan = render(<PlanCard plan={aiListPlan()} />)
check(aiPlan.includes('上市 · AI 持有名單 11/27') && aiPlan.includes('價位是 AI 推論，未經驗證（名單日 11/26 收盤基準）') && aiPlan.includes('<p class="small-note">來源 AI 持有名單 11/27</p>'), `AI list plan: eyebrow, mark and source, got ${aiPlan.slice(0, 600)}`)
// Issue 1234: a plan from the short list names it; a pick of an unknown list is 「AI 名單」.
const shortPlan = render(<PlanCard plan={aiListPlan({ ai_list: { ...aiListPlan().ai_list!, kind: 'short' } })} />)
check(shortPlan.includes('上市 · AI 短線名單 11/27') && shortPlan.includes('<p class="small-note">來源 AI 短線名單 11/27</p>') && shortPlan.includes('價位是 AI 推論，未經驗證'), `AI short list plan: eyebrow and source, got ${shortPlan.slice(0, 600)}`)
const unknownPlan = render(<PlanCard plan={aiListPlan({ ai_list: { ...aiListPlan().ai_list!, kind: null } })} />)
check(unknownPlan.includes('上市 · AI 名單 11/27'), 'an AI plan of an unknown list is 「AI 名單」')
check(!pending.includes('AI 推論'), 'a rule plan has no AI mark')
const corrected = render(<PlanCard plan={conflict()} />)
check(corrected.includes(CONFLICT_TEXT) && corrected.includes('>已觸發</span>'), 'transition conflict keeps the stored status and adds the note')
check(!render(<PlanCard plan={cancelled()} />).includes('取消追蹤'), 'a cancelled plan has no cancel button')

// ---- phone card (Issue 649): strategy, status, the three levels, progress and result; the rest in 更多 ----
const moreOf = (markup: string) => markup.slice(markup.indexOf('<details class="details plan-card-more">'), markup.lastIndexOf('</details>'))
const wideOf = (markup: string) => markup.slice(0, markup.indexOf('<details class="details plan-card-more">'))
const wideOnly = (markup: string) => [...markup.matchAll(/class="(?:small-note )?plan-wide-only">([^]*?)<\/div>/g)].map((match) => match[1])
for (const [name, markup] of [['pending', pending], ['triggered', filled], ['ended', hit]] as const) {
  const more = moreOf(markup)
  const wide = wideOf(markup)
  check(count(markup, '<details class="details plan-card-more"><summary>更多</summary>') === 1, `${name} card: one 更多 fold`)
  // The progress line, the result and the three levels are not wide-only, so the phone shows them.
  check(!wideOnly(wide).some((part) => /個交易日|模擬報酬|進場區|停損|目標一/.test(part)), `${name} card: progress, result and levels stay on the phone`)
  check(/<div class="plan-wide-only"><dt>RR<\/dt>/.test(wide) && more.includes('RR <span class="badge badge-primary badge-compact">'), `${name} card: RR is wide-only, its phone copy is in 更多`)
  check(wide.includes('class="small-note plan-wide-only">計畫資料日') && more.includes('計畫資料日'), `${name} card: the plan and creation dates are in 更多 on a phone`)
  check(more.includes('<details class="details plan-history">') && !more.includes('id="plan-'), `${name} card: the phone copy of the history has no id (the anchor stays on the wide one)`)
  check(count(markup, 'id="plan-') === 2, `${name} card: one card anchor and one history anchor`)
}
check(wideOf(filled).includes('class="small-note plan-wide-only">模擬成交 2026/10/20 161.58') && moreOf(filled).includes('模擬成交 2026/10/20 161.58'), 'triggered card: the fill line is wide-only, in 更多 on a phone')
check(wideOf(hit).includes('class="small-note plan-wide-only">模擬出場') && moreOf(hit).includes('模擬出場') && !moreOf(hit).includes('模擬報酬') && count(hit, '模擬報酬 +9.39%') === 1, 'ended card: the exit is in 更多; the result shows once, at every width')
check(count(pending, '>取消追蹤</button>') === 2 && moreOf(pending).includes('>取消追蹤</button>') && /<div class="plan-wide-only"><div class="plan-cancel">/.test(pending), 'open card: cancel is wide-only, its phone copy is in 更多')

// ---- history table ----
const detail = detailResponse()
const history = render(<PlanHistory plan={detail.plan} initiallyOpen />, [[['tracking-plan', detail.plan.id, detail.plan.updated_at], detail]])
check(history.includes('<details class="details plan-history" id="plan-3-history" open="">'), 'history opens')
check(count(history, 'data-session-no=') === 4, 'one row per session')
check(!removedCopyIn(history).length, `the history table has no price-basis note (Issue 732, 4-9): ${removedCopyIn(history).join('、')}`)
const row1 = slice(history, 'data-session-no="1"', '</tr>')
for (const text of ['2026/10/02', '第 1 日', '已模擬成交', '>13.20<', '>13.40<', '>13.10<', '>13.30<', '進場']) check(row1.includes(text), `first row shows ${text}`)
check(slice(history, 'data-session-no="4"', '</tr>').includes('達標') && slice(history, 'data-session-no="4"', '</tr>').includes('目標'), 'target row')
check(slice(history, 'data-session-no="2"', '</tr>').includes('>—<'), 'no trigger is 「—」')
check(history.includes('class="num">13.30') && history.includes('<th class="num">收（元）</th>'), 'numbers are right-aligned mono cells')
// DESIGN_SYSTEM §5.1: a table in a card keeps at most 4 columns on a phone.
const heads = slice(history, '<thead>', '</thead>').match(/<th(?: [^>]*)?>/g) ?? []
check(heads.length === 8 && heads.filter((th) => !th.includes('wide-only')).length === 4, 'the phone keeps date, status, close and triggers')
check(!render(<PlanHistory plan={detail.plan} />).includes('data-session-no'), 'closed history fetches nothing')

// ---- actions page sections ----
const opened = listResponse([triggered(), plan()])
const closed = listResponse([targetHit(), invalidated(), expired(), cancelled()])
const section = render(<TrackingSection />, [[['tracking-plans', 'open', 1], opened], [['tracking-plans', 'closed', 1], closed]])
check(section.indexOf('>追蹤計畫</h2>') >= 0 && section.indexOf('>追蹤計畫</h2>') < section.indexOf('>追蹤回看</h2>'), '追蹤計畫 before 追蹤回看')
// Issue 732 (4-9): no simulation note under the titles.
check(!removedCopyIn(section).length, `the sections show none of the removed copy: ${removedCopyIn(section).join('、')}`)
const openPart = slice(section, 'data-plan-scope="open"', 'data-plan-scope="closed"')
const closedPart = section.slice(section.indexOf('data-plan-scope="closed"'))
check(count(openPart, 'class="card plan-card"') === 2 && count(closedPart, 'class="card plan-card"') === 4, 'cards split by scope')
check(openPart.includes('>2 筆<') && closedPart.includes('>4 筆<'), 'counts per section')
check(!openPart.includes('模擬報酬') && count(closedPart, '模擬報酬') === 4, 'results only in the look-back')
check(openPart.indexOf('id="plan-2"') < openPart.indexOf('id="plan-1"'), 'API order is kept')
check(!section.includes('pagination-controls'), 'one page needs no pager')
const paged = render(<TrackingSection />, [[['tracking-plans', 'open', 1], listResponse([plan()], 25)], [['tracking-plans', 'closed', 1], listResponse([])]])
check(paged.includes('第 1／2 頁 · 共 25 筆'), 'more than one page shows the pager')
const empty = render(<TrackingSection />, [[['tracking-plans', 'open', 1], listResponse([])], [['tracking-plans', 'closed', 1], listResponse([])]])
check(empty.includes(EMPTY_OPEN_TEXT) && empty.includes(EMPTY_CLOSED_TEXT), 'two empty states')
// Issue 649: no plan in progress is one line, not an empty panel, so the action list starts on the first screen.
check(empty.includes(`<p class="small-note tracking-empty">${EMPTY_OPEN_TEXT}</p>`) && empty.includes(`<div class="empty panel">${EMPTY_CLOSED_TEXT}</div>`), 'empty 追蹤計畫 is one line; empty 追蹤回看 keeps its panel inside the fold')
check(render(<TrackingSection />).includes('追蹤計畫載入中…'), 'loading skeleton')
// #637: the page renders the two parts apart (the action list sits between them).
const openOnly = render(<TrackingSection part="open" />, [[['tracking-plans', 'open', 1], opened], [['tracking-plans', 'closed', 1], closed]])
const closedOnly = render(<TrackingSection part="closed" />, [[['tracking-plans', 'open', 1], opened], [['tracking-plans', 'closed', 1], closed]])
check(openOnly.includes('>追蹤計畫</h2>') && !openOnly.includes('>追蹤回看</h2>') && count(openOnly, 'class="card plan-card"') === 2, 'part=open: only the plans in progress')
check(closedOnly.includes('>追蹤回看</h2>') && !closedOnly.includes('>追蹤計畫</h2>') && count(closedOnly, 'class="card plan-card"') === 4, 'part=closed: only the ended plans')
// Issue 649: 追蹤回看 starts folded, its head (title and count) is the summary; the plans in progress are not folded.
check(/data-plan-scope="closed"><details class="tracking-look-back"><summary><div class="section-head">[^]*?>追蹤回看<\/h2><\/div><span class="small-note">4 筆<\/span><\/div><\/summary>/.test(closedOnly), `追蹤回看: a closed fold whose summary is the title and 4 筆: ${closedOnly.slice(0, 400)}`)
check(!openOnly.includes('tracking-look-back') && !openOnly.includes('<summary><div class="section-head">'), '追蹤計畫: not folded')
const closedAt = (location: string) => render(<TrackingSection part="closed" />, [[['tracking-plans', 'closed', 1], closed]], location)
const endedId = closed.items[1].id
check(/<details class="tracking-look-back" open="">/.test(closedAt(`/watch#plan-${endedId}`)), `追蹤回看: a link to an ended plan (#plan-${endedId}) opens the fold`)
check(!closedAt(`/watch#plan-${opened.items[0].id}`).includes('open=""') && !closedAt('/watch').includes('open=""'), '追蹤回看: no link, or a link to a plan in progress, keeps it folded')
const emptyClosed = render(<TrackingSection part="closed" />, [[['tracking-plans', 'closed', 1], listResponse([])]])
check(emptyClosed.includes('<details class="tracking-look-back">') && emptyClosed.includes('>0 筆<') && emptyClosed.includes(EMPTY_CLOSED_TEXT), '追蹤回看: empty, the fold says 0 筆 and holds the empty state')

// ---- 加入追蹤 ----
check(render(<AddPlanButton signalId={1} />).includes('>加入追蹤</button>'), 'untracked signal: secondary button')
check(render(<AddPlanButton signalId={1} />).includes('class="btn btn-secondary btn-sm"'), 'the add button is secondary, not primary')
check(render(<AddPlanButton signalId={1} openPlanId={5} />).includes('href="/watch#plan-5">已在追蹤</a>'), 'tracked signal: link to its plan')
const strategy = (status: string, signalId: number, openPlanId: number | null = null) => ({ strategy: 'breakout_v1', signal_id: signalId, signal_date: '2026-10-16', status, open_plan_id: openPlanId }) as unknown as StrategyDecision
const stockPanel = render(<StockPlanPanel strategies={[strategy('conditional', 1), strategy('observation', 2), strategy('conditional', 3, 9)]} />)
check(count(stockPanel, '突破條件成立') === 2 && stockPanel.includes('條件資料日 2026/10/16'), 'one row per conditional strategy')
check(stockPanel.includes('>加入追蹤</button>') && stockPanel.includes('href="/watch#plan-9">已在追蹤</a>'), 'add or tracked per row')
check(!stockPanel.includes(NO_CONDITION_TEXT), 'conditional rows hide the no-condition line')
check(render(<StockPlanPanel strategies={[strategy('observation', 2)]} />).includes(NO_CONDITION_TEXT) && render(<StockPlanPanel strategies={undefined} />).includes(NO_CONDITION_TEXT), 'no conditional strategy: no button, one line')

// ---- refusal copy ----
const apiError = (code: string) => Object.assign(new Error(`API 409: {"detail":"${code}"}`), { status: 409, code })
check(addPlanErrorText(apiError('stale_signal')) === '這個研究條件的資料日已過，請用最新資料日的條件建立', 'stale signal copy')
check(addPlanErrorText(apiError('signal_not_conditional')).includes('目前不成立') && addPlanErrorText(new Error('network')) === '加入失敗，請稍後再試', 'other refusals')
check(addPlanErrorText(apiError('levels_not_checked')) === '這檔的價位未通過核對，無法建立追蹤計畫' && addPlanErrorText(apiError('list_expired')) === '這檔的價位已過有效期，無法建立追蹤計畫' && addPlanErrorText(apiError('corporate_action_since_list')) === '名單日後有除權息，價位基準已不同，無法建立追蹤計畫', 'AI list refusals (Issue 1148)')
check(cancelPlanErrorText(apiError('plan_already_closed')) === '計畫已結束，無法取消' && cancelPlanErrorText(null) === '取消失敗，請稍後再試', 'cancel refusals')
