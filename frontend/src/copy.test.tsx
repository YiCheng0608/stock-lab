import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import * as AppModule from './App'
import { CandidatesSection, ScoreDetails } from './candidates/CandidateViews'
import { completeItem, listResponse } from './candidates/candidates.fixtures'
import { DateBadge } from './components/ui'
import { GLOSSARY } from './glossary'
import { NewsDetailView, NewsCard } from './news/NewsViews'
import { aiResult, newsItem } from './news/news.fixtures'
import { StockBarsChart } from './stock/StockBarsChart'
import { CONDITION_CODES } from './stock/strategyBoard'
import { barsResponse, tradedBar } from './stock/stockBars.fixtures'
import { ThemeBoardPanel, ThemeDetailView } from './themes/ThemeViews'
import { industryBoard, membersPage, themeBoard, themeDetail } from './themes/themeBoards.fixtures'
import type { ActionSummary } from './types'
import { positionQuantityFromText } from './units'
import { WorkbenchPage } from './workbench/WorkbenchPage'
import { WORKBENCH_QUERY_KEYS } from './workbench/workbench'
import { flowResponse, hotResponse, mineResponse } from './workbench/workbench.fixtures'

// The frontend ships no Node typings; scripts/ci-test.cjs runs this module under Node, so declare what it uses.
declare const require: (id: string) => unknown
declare const __dirname: string
type DirEntry = { name: string; isDirectory(): boolean }
const fs = require('node:fs') as { readdirSync(dir: string, options: { withFileTypes: true }): DirEntry[]; readFileSync(file: string, encoding: 'utf8'): string }
const path = require('node:path') as { join(...parts: string[]): string; relative(from: string, to: string): string; sep: string }

// In-place terms, dates and copy (#270; UI_COPY_SPEC §1, §4, §7, §8.3). Every check runs and the failures are
// listed together, so one run shows each place that is off.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const render = (name: string, element: () => ReactElement): string => {
  try {
    const client = new QueryClient()
    return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location="/">{element()}</StaticRouter></QueryClientProvider>)
  } catch (error) {
    failures.push(`${name}: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
    return ''
  }
}
// Looked up by name so a missing export is one listed failure instead of a build error.
const component = (name: string) =>
  ((AppModule as Record<string, unknown>)[name] ?? (() => { throw new Error(`App does not export ${name}`) })) as (props: Record<string, unknown>) => ReactElement
const text = (markup: string) => markup.replace(/<[^>]+>/g, '')
const noop = () => undefined
const loaded = <T,>(data: T) => ({ data, loading: false, error: null })

// A term button: `<button ... class="term-button" ...>label</button>`, label possibly wrapping other markup.
const termLabels = (markup: string): string[] =>
  (markup.match(/<button[^>]*class="term-button"[^>]*>[\s\S]*?<\/button>/g) ?? []).map((button) => text(button))
const hasTerm = (markup: string, label: string) => termLabels(markup).some((found) => found.includes(label))
const hasTermId = (markup: string, id: string) => markup.includes(`data-term="${id}"`)

// ---- glossary: every in-place term exists with all five fields (UI_COPY_SPEC §7 就地說明) ----
const IN_PLACE_TERMS: Record<string, string> = {
  candidate_score: '候選總分',
  entry_zone: '進場區',
  support: '停損',
  target: '目標價',
  rr: '風險報酬比 RR',
  percentile: '百分位',
  heat_rank: '熱度分數與排名',
  group_components: '五分項',
  event_data_pending: '事件資料待補',
  // The entry type badge on a candidate's first line (#491).
  breakout_entry: '突破型',
  pullback_entry: '回踩型',
  // The strategy behind 今日名單 (#577): the 策略說明 title and the 今日名單 head name it.
  trend_chips: '順勢籌碼型',
}
for (const [id, name] of Object.entries(IN_PLACE_TERMS)) {
  const term = GLOSSARY.find((item) => item.term_id === id)
  check(term?.name === name, `glossary ${id}: name is 「${name}」, got ${term ? `「${term.name}」` : 'no term'}`)
  check(Boolean(term && term.plain_definition && term.use && term.how_to_read && term.limitations), `glossary ${id}: definition, use, reading and limits are all written`)
}
check(GLOSSARY.every((term) => !/percentile/i.test(term.name)), 'glossary: no term is named in English 「percentile」')
// #463: the hover hint is the plain definition, one colloquial sentence for RR and the total (UI_COPY_SPEC §7 呈現).
const plainOf = (id: string) => GLOSSARY.find((item) => item.term_id === id)?.plain_definition ?? ''
// Issue 693: the RR sentence states the ratio of the rule's prices, not a gain.
check(plainOf('rr') === '規則目標距離與停損距離的比例。', `glossary rr: one colloquial sentence, got 「${plainOf('rr')}」`)
check(plainOf('candidate_score') === '用來排候選順序的分數，不代表勝率。', `glossary candidate_score: one colloquial sentence, got 「${plainOf('candidate_score')}」`)
check(plainOf('target').includes('目標一') && plainOf('target').includes('目標二'), `glossary target: tells 目標一 from 目標二, got 「${plainOf('target')}」`)

// ---- candidates: score, levels and RR (today list) and the score details header (stock page) are terms; no English 「percentile」 ----
const candidate = render('CandidatesSection', () => <CandidatesSection data={listResponse()} loading={false} error={null} />)
for (const label of ['總分', '進場區', '停損', '目標', 'RR']) check(hasTerm(candidate, label), `今日候選: 「${label}」 opens its glossary term (found ${termLabels(candidate).join('、') || 'none'})`)
const rrButton = /<button[^>]*data-term="rr"[^>]*>/.exec(candidate)?.[0] ?? ''
check(rrButton.includes('title="規則目標距離與停損距離的比例。"'), `今日候選: hovering RR shows the plain sentence, got ${rrButton}`)
const scoreDetails = render('ScoreDetails', () => <ScoreDetails item={completeItem()} open />)
check(hasTerm(scoreDetails, '百分位'), `評分細節: 「百分位」 opens its glossary term (found ${termLabels(scoreDetails).join('、') || 'none'})`)
check(!/percentile/i.test(text(candidate + scoreDetails)), '候選: 「percentile」 is not shown; the details read 「百分位」')
check(text(scoreDetails).includes('分數與百分位 0–100；「—」表示無資料。') && !text(scoreDetails).includes('越高越好'), '評分細節: the details note is the scale and the no-data mark only (Issue 729)')

// ---- themes: rank, score, same-board percentile and 「事件資料待補」 explain themselves; never inside a link ----
const boardMarkup = render('ThemeBoardPanel', () => <ThemeBoardPanel board="industry" data={industryBoard()} search="" />)
// Issue 522: the board is one list; 排名, 分數 and 同榜百分位 are explained in its 說明 fold, the quality badge on the row.
const helpMarkup = /<details class="details board-help">[\s\S]*?<\/details>/.exec(boardMarkup)?.[0] ?? ''
const listMarkup = /<ol class="board-list">[\s\S]*<\/ol>/.exec(boardMarkup)?.[0] ?? ''
check(hasTerm(helpMarkup, '排名') && hasTerm(helpMarkup, '分數'), `族群榜: 「排名」「分數」 in 說明 open 熱度分數與排名 (found ${termLabels(helpMarkup).join('、') || 'none'})`)
check(hasTerm(helpMarkup, '同榜百分位'), '族群榜: 說明 explains 「同榜百分位」')
check(hasTerm(listMarkup, '事件資料待補'), '族群榜: the partial-quality badge on the row explains 「事件資料待補」')
check(/<span>技術與籌碼觀察（<button[^>]*>事件資料待補<\/button>）<\/span>/.test(listMarkup), '族群榜: the badge label stays one inline span, so the flex badge does not split it into three items')
const links = boardMarkup.match(/<a [\s\S]*?<\/a>/g) ?? []
check(links.length >= 4 && links.every((link) => !link.includes('<button')), '族群榜: no term button sits inside a link (the name and 族群詳情 links stay plain)')
const detailMarkup = render('ThemeDetailView', () => <ThemeDetailView detail={themeDetail()} board={loaded(themeBoard())} members={loaded(membersPage())} onMemberPageChange={noop} news={loaded({ items: [] })} />)
for (const label of ['排名', '五分項', '同榜百分位', '事件資料待補']) check(hasTerm(detailMarkup, label), `族群詳情: 「${label}」 opens its glossary term (found ${termLabels(detailMarkup).join('、') || 'none'})`)

// ---- stock research tab: stop／invalidation and target levels are terms ----
const action = {
  instrument: { id: 1, exchange: 'TWSE', symbol: '1742', name: '台蠟', instrument_type: 'stock', etf_category: null },
  action_state: 'conditional_entry', current_price: 21.1, price_as_of: '2026-10-22', data_cutoff: '2026-10-22', data_quality: 'complete',
  trigger_price: 21.5, invalid_price: 20.1, target_1: 23.8, risk_reward: 1.6, reasons: [], conflicts: [], strategies: [],
  level_semantics: { kind: 'rule_reference' },
} as unknown as ActionSummary
const ActionDetailPanel = component('ActionDetailPanel')
const research = render('ActionDetailPanel', () => <ActionDetailPanel {...{ action }} />)
check(hasTermId(research, 'support'), `研究條件: the invalidation／stop level opens 停損 (found ${termLabels(research).join('、') || 'none'})`)
check(hasTermId(research, 'target'), '研究條件: the target level opens 目標價')
check(hasTerm(research, '風險報酬比'), '研究條件: 風險報酬比 stays a term')

// ---- news detail: the facts column never reads like a verdict next to the AI direction (UI_COPY_SPEC §4) ----
const newsDetail = render('NewsDetailView', () => <NewsDetailView item={newsItem({ ai: aiResult() })} />)
const factsStart = newsDetail.indexOf('data-testid="news-facts"')
const facts = newsDetail.slice(factsStart, newsDetail.indexOf('data-testid="ai-inference"'))
check(facts.includes('來源未標示影響') && !facts.includes('影響尚未判定'), `新聞詳情: facts read 「來源未標示影響」, got ${text(/news-detail-label">影響<\/span>[\s\S]*?<\/div>/.exec(facts)?.[0] ?? '')}`)
check(render('NewsCard', () => <NewsCard item={newsItem()} />).includes('影響尚未判定'), '新聞卡: without AI the card keeps 「影響尚未判定」')

// ---- dates: YYYY/MM/DD and 24-hour YYYY/MM/DD HH:mm everywhere (UI_COPY_SPEC §1) ----
const badge = render('DateBadge', () => <DateBadge date="2026-10-22" />)
check(text(badge).includes('資料 2026/10/22'), `DateBadge: an API date reads 資料 2026/10/22, got ${text(badge)}`)
const chart = render('StockBarsChart', () => <StockBarsChart data={barsResponse([tradedBar('2026-10-21', 21.1, 70), tradedBar('2026-10-22', 21.15, 71)])} interval="day" onIntervalChange={noop} loading={false} error={null} />)
check(!/\d{4}-\d{2}-\d{2}/.test(text(chart)), `K 線: no YYYY-MM-DD on the chart card, got ${(text(chart).match(/\d{4}-\d{2}-\d{2}[^\d]{0,8}/g) ?? []).join('、')}`)
check(text(chart).includes('2026/10/22') && text(chart).includes('2026/10/16 18:00'), 'K 線: bar dates and the batch time read 2026/10/22 and 2026/10/16 18:00')
const IndicatorMetaRows = component('IndicatorMetaRows')
const meta = text(render('IndicatorMetaRows', () => <IndicatorMetaRows {...{ bars: barsResponse([tradedBar('2026-10-22', 21.15, 71)]) }} />))
check(meta.includes('2026/10/16 18:00') && !/\d{4}-\d{2}-\d{2}|上午|下午/.test(meta), `資料說明: computed time and K 線資料日期 are 24-hour slashed dates, got ${meta}`)
check(meta.includes('資料日原始價（前期依除權息、減資與面額變更換算）'), `資料說明: the current price basis is explained, got ${meta}`)
const BackfillRunTable = component('BackfillRunTable')
const backfill = text(render('BackfillRunTable', () => <BackfillRunTable {...{ runs: [{ id: 1, updated_at: '2026-10-22T10:00:00+00:00', metadata: {}, status: 'success', records: 9, error: null }] }} />))
check(backfill.includes('2026/10/22 18:00') && !/上午|下午/.test(backfill), `回補紀錄: update time is 2026/10/22 18:00, got ${backfill}`)
// One date module formats every date, so no page reaches for Intl with its locale-dependent 上午／下午.
const srcRoot = path.join(__dirname, '.')
function sources(dir: string, found: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) { if (entry.name !== 'node_modules') sources(full, found) }
    else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) found.push(full)
  }
  return found
}
const intlUsers = sources(srcRoot)
  .filter((file) => fs.readFileSync(file, 'utf8').includes('Intl.DateTimeFormat'))
  .map((file) => path.relative(srcRoot, file).split(path.sep).join('/'))
check(intlUsers.length === 1 && intlUsers[0] === 'dates.ts', `dates: only dates.ts uses Intl.DateTimeFormat, found ${intlUsers.join('、') || 'none'}`)
// The strategy's name is one constant (#577 AC-2): only strategy/strategyName.ts and the glossary term spell it out; the
// 策略說明 page and the 今日名單 head read the constant.
const nameWriters = sources(srcRoot)
  .filter((file) => fs.readFileSync(file, 'utf8').includes('順勢籌碼型'))
  .map((file) => path.relative(srcRoot, file).split(path.sep).join('/'))
  .sort()
check(JSON.stringify(nameWriters) === JSON.stringify(['glossary.ts', 'strategy/strategyName.ts']), `strategy name: only strategy/strategyName.ts and glossary.ts write 「順勢籌碼型」, found ${nameWriters.join('、') || 'none'}`)
const nameDefinitions = (nameWriters.includes('strategy/strategyName.ts') ? fs.readFileSync(path.join(srcRoot, 'strategy', 'strategyName.ts'), 'utf8') : '').match(/=\s*'順勢籌碼型'/g) ?? []
check(nameDefinitions.length === 1, `strategy name: STRATEGY_NAME is defined once, found ${nameDefinitions.length}`)
// One condition table (#277-B AC-B3, UI_COPY_SPEC §10.1): a condition code is quoted or used as a key only in
// stock/strategyBoard.ts, so the action list's 「差：」 lines and every other copy read that table. Codes that also
// name something else are left out of the scan.
const SHARED_CODE_NAMES: Record<string, string> = {
  institutional_flow: 'a hot_group_v1 component and a glossary term id',
  breakout_price: 'a signals column and its level field',
  eligibility: 'a condition kind as well as a code',
}
const ownCodes = CONDITION_CODES.filter((code) => !(code in SHARED_CODE_NAMES))
const codeLiteral = new RegExp(`['"\`](${ownCodes.join('|')})['"\`]|(?:^|[{,\\s])(${ownCodes.join('|')})\\s*:`, 'm')
// Test fixtures carry sample API rows, not copy.
const conditionLists = sources(srcRoot)
  .filter((file) => !/\.fixtures\.tsx?$/.test(file) && codeLiteral.test(fs.readFileSync(file, 'utf8')))
  .map((file) => path.relative(srcRoot, file).split(path.sep).join('/'))
check(ownCodes.length >= 8 && Object.keys(SHARED_CODE_NAMES).every((code) => CONDITION_CODES.includes(code)), `conditions: the table has the registry's codes, got ${CONDITION_CODES.join('、')}`)
check(conditionLists.length === 1 && conditionLists[0] === 'stock/strategyBoard.ts', `conditions: only stock/strategyBoard.ts lists condition codes, found ${conditionLists.join('、') || 'none'}`)

// ---- portfolio form: the int64 share limit stays in code, not on screen (UI_COPY_SPEC §8.3) ----
const PortfolioSubsection = component('PortfolioSubsection')
const portfolio = text(render('PortfolioSubsection', () => <PortfolioSubsection />))
check(portfolio.includes('每張為 1,000 股，可輸入整數張或零股股數。'), '我的庫存: the form hint reads 「每張為 1,000 股，可輸入整數張或零股股數。」')
check(!portfolio.includes('9,223,372,036,854,775,807') && !portfolio.includes('9223372036854775807'), '我的庫存: the int64 limit is not shown')
let overLimit = ''
try { positionQuantityFromText('odd_lot', '9223372036854775808') } catch (error) { overLimit = error instanceof Error ? error.message : String(error) }
check(overLimit === '數量超過可保存的上限，請確認張數或股數。', `我的庫存: over the limit says so without the number, got 「${overLimit}」`)
let atLimit = ''
try { atLimit = positionQuantityFromText('odd_lot', '9223372036854775807') } catch { atLimit = 'rejected' }
check(atLimit === '9223372036854775807', '我的庫存: the limit itself is still accepted')

// ---- 資料品質頁擷取狀態: news feed and LLM run codes show their names, unknown codes stay 待核實 (UI_COPY_SPEC §2, #452) ----
const IngestionRunTable = component('IngestionRunTable')
const runRow = (id: number, source: string) => ({ id, run_type: 'news', updated_at: '2026-11-04T10:00:00+00:00', source, run_date: '2026-11-04', status: 'success', records: 3, data_as_of: '2026-11-04', error: null })
const SOURCE_NAMES: Record<string, string> = { cna: '中央社', yahoo_tw: 'Yahoo奇摩股市', 'codex-cli': 'Codex（AI 推論）', 'claude-cli': 'Claude Code（AI 推論）', 'derived:corporate_actions': '除權息調整（系統計算）', 'derived:trading_halts': '減資與面額變更還原（系統計算）', some_new_feed: '來源待核實' }
const runCells = (source: string) => {
  const markup = render(`IngestionRunTable ${source}`, () => <IngestionRunTable rows={[runRow(1, source)]} />)
  return (markup.match(/<td[^>]*>[\s\S]*?<\/td>/g) ?? []).map(text)
}
for (const [source, name] of Object.entries(SOURCE_NAMES)) {
  const cells = runCells(source)
  check(cells[1] === name, `擷取狀態: source ${source} reads 「${name}」, got 「${cells[1] ?? '(no row)'}」`)
}
// 原始來源: raw payloads carry 「news_<feed id>」 and the LLM jobs' own codes.
const RawTable = component('RawTable')
const RAW_NAMES: Record<string, string> = { news_cna: '中央社', news_yahoo_tw: 'Yahoo奇摩股市', news_llm: '新聞判讀（AI 推論）', candidate_notes: '候選說明（AI 推論）', twse: '臺灣證券交易所', news_unknown_feed: '來源待核實' }
for (const [source, name] of Object.entries(RAW_NAMES)) {
  const markup = render(`RawTable ${source}`, () => <RawTable rows={[{ id: 1, collected_at: '2026-11-04T10:00:00', ingestion_run_id: 2, source, data_as_of: '2026-11-04', endpoint: 'feed', sha256: 'abc' }]} />)
  const cells = (markup.match(/<td[^>]*>[\s\S]*?<\/td>/g) ?? []).map(text)
  check(cells[2] === name, `原始來源: source ${source} reads 「${name}」, got 「${cells[2] ?? '(no row)'}」`)
}

// ---- 選股工作台 (Issue 1711, UI_COPY_SPEC §19): a description, not an instruction; no explanation paragraph ----
const workbenchClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
workbenchClient.setQueryData([...WORKBENCH_QUERY_KEYS.flow], flowResponse())
workbenchClient.setQueryData([...WORKBENCH_QUERY_KEYS.hotStocks], hotResponse())
workbenchClient.setQueryData([...WORKBENCH_QUERY_KEYS.mine], mineResponse())
let workbench = ''
try {
  workbench = renderToStaticMarkup(<QueryClientProvider client={workbenchClient}><StaticRouter location="/workbench"><WorkbenchPage /></StaticRouter></QueryClientProvider>)
} catch (error) {
  failures.push(`WorkbenchPage: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
}
const workbenchText = text(workbench)
check(workbenchText.includes('選股工作台') && workbenchText.includes('熱門股名單狀態'), '選股工作台: the page rendered')
const orderWords = workbenchText.match(/買進|買入|賣出|下單|掛單|建議|加碼|減碼|可買/g) ?? []
check(orderWords.length === 0, `選股工作台: no order wording, found ${orderWords.join('、') || 'none'}`)
// The only fold is the shared header's 資料說明 (PRODUCT_SPEC §1, #729: lists, numbers, sources and dates only).
const workbenchFolds = (workbench.match(/<summary>[\s\S]*?<\/summary>/g) ?? []).map(text)
check(workbenchFolds.join('|') === '資料說明', `選股工作台: no explanation fold of its own, found ${workbenchFolds.join('、')}`)
check(!/hot_group_v1|theme_heat_v1|workbench_|no_taiex_session|no_ai_list_reading|outside_pool|theme_cap|risk_reward_below_min/.test(workbenchText), '選股工作台: no internal codes on screen (UI_COPY_SPEC §2)')

// The runner keeps only the first lines of an error, so the full list goes to stderr first.
if (failures.length) {
  console.error(`copy checks failed:\n- ${failures.join('\n- ')}`)
  throw new Error(`${failures.length} of ${checks} copy checks failed (listed above)`)
}
console.log('copy', checks, 'checks passed')
