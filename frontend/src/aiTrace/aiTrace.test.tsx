import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { APP_ROUTES } from '../App'
import { AiListView } from '../today/AiListSection'
import { aiShortDone } from '../today/today.fixtures'
import { PlanCard } from '../tracking/TrackingViews'
import { aiListPlan } from '../tracking/tracking.fixtures'
import { AiTracePage, AiTraceView, ReadingCard } from './AiTracePage'
import { AiTraceLink, PlanTraceLink } from './AiTraceLink'
import { NO_RECORD, NOT_PUSHED, PUSHED, RERUN, TRACE } from './aiTrace.fixtures'
import { dayAfter, otherResults, pickTracePath, readingMeta, readingTitle, traceBefore, traceKind, tracePath } from './aiTrace'

// AI 推薦逐筆 (Issue 1671; UI_COPY_SPEC §10 AI 推薦逐筆, DESIGN_SYSTEM §7): the push of each list apart (實際推送、補跑、未推送),
// the model and prompt version, the AI's part marked (推論, 「AI 推論，未經驗證」 with the list date) apart from the facts,
// where a pick stands now with its price date, its result, and the entries.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const text = (markup: string) => markup.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const card = (reading = PUSHED) => renderToStaticMarkup(<StaticRouter location="/ai-picks"><ReadingCard reading={reading} mark={TRACE.mark} /></StaticRouter>)
const page = (location: string, cache: Array<[unknown[], unknown]> = []) => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  for (const [key, data] of cache) client.setQueryData(key, data)
  return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}><AiTracePage /></StaticRouter></QueryClientProvider>)
}

// ---- the address ----
check(traceKind(new URLSearchParams('kind=short')) === 'short' && traceKind(new URLSearchParams('kind=x')) === undefined, 'kind is short, hold or both')
check(traceBefore(new URLSearchParams('before=2026-12-02')) === '2026-12-02' && traceBefore(new URLSearchParams('before=12/02')) === undefined, 'before is a date')
check(tracePath() === '/ai-picks' && tracePath('hold', '2026-12-03', 11) === '/ai-picks?kind=hold&before=2026-12-03#ai-pick-11', tracePath('hold', '2026-12-03', 11))
check(dayAfter('2026-12-31') === '2027-01-01', 'the day after')
check(pickTracePath({ pick_id: 11, kind: 'short', session_date: '2026-12-02' }) === '/ai-picks?kind=short&before=2026-12-03#ai-pick-11', 'a plan opens the page at its pick')
check(pickTracePath({ pick_id: 11, kind: null, session_date: null }) === '/ai-picks#ai-pick-11', 'without its kind and day: the latest page')

// ---- AC-2: the push of each list, apart ----
const pushed = card(PUSHED)
const rerun = card(RERUN)
const notPushed = card(NOT_PUSHED)
check(pushed.includes('data-push="pushed"') && text(pushed).includes('實際推送 08:45 送出'), 'pushed: 實際推送 and when')
check(rerun.includes('data-push="rerun"') && text(rerun).includes('補跑 手動執行，08:50 完成，不在 08:45 的通知裡'), 'rerun: 補跑 and why')
check(notPushed.includes('data-push="not_pushed"') && text(notPushed).includes('未推送 沒有發送紀錄'), 'not pushed: 未推送 and why')
const noRecord = card(NO_RECORD)
check(noRecord.includes('data-push="no_record"') && text(noRecord).includes('無發送紀錄 發送紀錄自 11/30 起才有') && !text(noRecord).includes('未推送'), 'before the records began: 無發送紀錄, not 未推送')
check(!noRecord.includes('badge-warning') && !noRecord.includes('badge-error') && !noRecord.includes('badge-success'), '無發送紀錄 default tone')
check(pushed.includes('badge-success') && rerun.includes('badge-warning') && !notPushed.includes('badge-success') && !notPushed.includes('badge-warning'), 'push tones: success, warning, default')

// ---- AC-2: model, prompt version, the list date and the marks ----
check(readingTitle(PUSHED) === 'AI 持有名單 · 12/02（三）', readingTitle(PUSHED))
check(readingMeta(PUSHED) === '名單日 12/01 · 生成 08:22 · 模型 claude-sonnet-5-5 · 提示 ai_hold_v1', readingMeta(PUSHED))
check(text(rerun).includes('模型 claude-sonnet-5-5 · 提示 ai_short_v1'), 'each list its own prompt version')
for (const [name, markup] of [['pushed', pushed], ['rerun', rerun], ['not pushed', notPushed]]) {
  check((markup.match(/AI 推論，未經驗證/g) ?? []).length === 1, `${name}: one 「AI 推論，未經驗證」 a list (§7: once a block)`)
  check(markup.includes('名單日 '), `${name}: the list date with the prices`)
  check(markup.includes('理由（推論）'), `${name}: the AI's reasons say 推論`)
  check(markup.includes('ai-trace-inference') && markup.includes('ai-trace-facts'), `${name}: the AI's part apart from the facts`)
}
check(text(pushed).replace(/\s*｜\s*/g, '｜').includes('進場 站上 233.00（不追價 236.50）｜停損 226.00｜目標一 243.50／二 254.50'), 'the levels as checked')
check(pushed.includes('level-entry') && pushed.includes('level-stop') && pushed.includes('level-target'), '§7 entry, stop and target colours')
check(text(pushed).includes('價位未通過核對，未顯示'), 'a pick whose levels failed says so')
check(text(rerun).includes('進場區 44.40～46.05'), 'a pullback zone')

// ---- AC-2: now (with the price date) and the result ----
check(text(rerun).includes('目前 模擬浮盈虧 +2.15%（12/18 收盤） T+5 結算前'), 'a float with its price date before its horizon')
check(text(notPushed).includes('目前 未成交（12/18 收盤）'), 'not filled yet, with the price date')
check(text(pushed).includes('模擬結果 T+20 達標 +4.12%'), 'the result of its horizon, said simulated')
check(pushed.includes('data-trace-result="target_hit"') && pushed.includes('badge-success'), '達標 success')
check(text(pushed).includes('同期開盤買進持有 +2.33%'), 'the D-open hold beside it')
check(otherResults(PUSHED.picks[0]) === 'T+5 途中 +0.36%', 'the other horizon on its own line (T+5 of a hold list is on the way)')
check(text(rerun).includes('T+1 開盤買進持有 +0.51%'), 'a short list: its T+1 open hold')
check(text(pushed).includes('已在追蹤 達標') && pushed.includes('href="/watch#plan-5"'), 'the user plan of the pick')
check(pushed.includes('id="ai-pick-11"'), 'each pick has its anchor')
check(pushed.includes('<span class="ai-trace-value">達標 +4.12%</span>'), 'the return in mono text, not in a badge (simulated, not a price move)')

// ---- the page ----
const empty = { ...TRACE, readings: [], next_before: null }
check(text(renderToStaticMarkup(<StaticRouter location="/ai-picks"><AiTraceView data={empty} /></StaticRouter>)) === '尚無 AI 名單紀錄。', 'no list yet')
const full = page('/ai-picks', [[['ai-trace', 'all', 'latest'], TRACE]])
check(text(full).includes('AI 推薦逐筆') && (full.match(/data-reading-id=/g) ?? []).length === 3, 'the page: three lists')
check(full.includes('href="/ai-picks?before=2026-11-30"') && text(full).includes('更早的名單') && !text(full).includes('回到最新'), 'older lists; no way back on the latest page')
const older = page('/ai-picks?kind=hold&before=2026-12-03', [[['ai-trace', 'hold', '2026-12-03'], { ...TRACE, kind: 'hold', readings: [PUSHED], next_before: null }]])
check(older.includes('href="/ai-picks?kind=hold"') && text(older).includes('回到最新'), 'an older page links back')
check(older.includes('aria-selected="true"') && /aria-selected="true"[^>]*>持有|持有<\/button>/.test(older), 'the kind tab')
check(text(page('/ai-picks')).includes('AI 推薦逐筆載入中…'), 'loading')
check(APP_ROUTES.some((route) => route.path === '/ai-picks'), 'the route')
check(text(full).includes('以日 K 模擬') && full.includes('ai-trace-note'), 'the page says the returns are simulated')

// ---- the entries: one line each in the AI list and the AI tracking plan ----
const link = renderToStaticMarkup(<StaticRouter location="/"><AiTraceLink kind="hold" /></StaticRouter>)
check(link.includes('href="/ai-picks?kind=hold"') && text(link) === 'AI 推薦逐筆追蹤', 'the AI list entry')
check(renderToStaticMarkup(<StaticRouter location="/"><PlanTraceLink pick={null} /></StaticRouter>) === '', 'a plan not from an AI pick: no entry')
const list = renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}><StaticRouter location="/"><AiListView data={aiShortDone()} kind="short" /></StaticRouter></QueryClientProvider>)
check(list.includes('href="/ai-picks?kind=short"'), 'the today page AI list links to its trace')
const plan = renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}><StaticRouter location="/watch"><PlanCard plan={aiListPlan()} /></StaticRouter></QueryClientProvider>)
check(plan.includes('href="/ai-picks?kind=hold&amp;before=2026-11-28#ai-pick-101"'), 'an AI plan card links to its pick')
check(/class="small-note ai-trace-entry plan-wide-only"/.test(plan), 'the plan card entry is wide-only (§7: 640px and below keeps the main lines)')
const more = plan.slice(plan.indexOf('plan-card-more'))
check(more.includes('href="/ai-picks?kind=hold&amp;before=2026-11-28#ai-pick-101"'), 'its phone copy is in the card\'s 更多 fold')
const missing = renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}><StaticRouter location="/"><AiListView data={aiShortDone({ status: 'missing', picks: [], missing_text: '今日 AI 短線名單未產出' })} kind="short" /></StaticRouter></QueryClientProvider>)
check(missing.includes('href="/ai-picks?kind=short"'), 'a day without its list still links to the trace')

if (failures.length) throw new Error(`aiTrace: ${failures.length}/${checks} checks failed\n${failures.join('\n')}`)
console.log(`aiTrace ${checks} checks passed`)
