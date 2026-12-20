import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import * as AppModule from '../App'
import * as ActionModule from '../actions/ActionViews'
import * as CandidateModule from '../candidates/CandidateViews'
import { NOTE_DISCLAIMER, NOTE_MISSING_TEXT, NOTE_PENDING_TEXT, NOT_COMPUTED_TEXT, candidateChange, candidateSourceText } from '../candidates/candidates'
import { completeItem, listResponse, longList, notComputedResponse, partialItem, zeroResponse } from '../candidates/candidates.fixtures'
import type { ActionSummary, AiListPick, AiListResponse, HomeSummary } from '../types'
import { industryBoard } from '../themes/themeBoards.fixtures'
import * as TodayModule from './TodayViews'
import { AI_OVERLAP_TEXT, AI_SIZING_BASIS, AI_SIZING_UNSET, aiListDone, aiNoOverlap, aiOverlap, aiPick, aiShortDone, aiSized, overviewBoth, overviewNone, overviewTwseOnly, riskActions } from './today.fixtures'
import * as AiListModule from './AiListSection'
import { AI_LIST_ERROR, AI_LIST_LOADING, AI_LIST_MARK, AI_SHORT_NOTE, RISK_CLEAR, RISK_CLEAR_FAILED, RISK_INPUT_LABEL, RISK_INVALID, RISK_SAVE, RISK_SAVE_FAILED, aiChartLevels, aiListKind, aiListMissing, aiListSearch, perTradeRiskFromText, submitRiskSetting } from './aiList'
import type { RiskSettingClient } from './aiList'
import { levelsNote } from '../stock/stockBars'
import { StrategyBoardPanel } from '../stock/StrategyBoardPanel'
import { board, conditionalBreakout, observationPullback } from '../stock/strategyBoard.fixtures'
import { removedCopyIn } from '../removedCopy.fixtures'

// The frontend ships no Node typings; scripts/ci-test.cjs runs this module under Node, so declare what it uses.
declare const require: (id: string) => unknown
declare const __dirname: string
const fs = require('node:fs') as { readFileSync(file: string, encoding: 'utf8'): string }
const path = require('node:path') as { join(...parts: string[]): string }

// Today page redesign and level colours (#276; PRODUCT_SPEC §2, DESIGN_SYSTEM §4/§5/§7, UI_COPY_SPEC §10/§11).
// Every check runs and the failures are listed together, so one run shows each place that is off.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
type Props = Record<string, unknown>
const component = (module: Record<string, unknown>, name: string) =>
  (module[name] ?? (() => { throw new Error(`does not export ${name}`) })) as (props: Props) => ReactElement | null
const render = (name: string, element: () => ReactElement): string => {
  try {
    const client = new QueryClient()
    return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location="/">{element()}</StaticRouter></QueryClientProvider>)
  } catch (error) {
    checks++
    failures.push(`${name}: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
    return ''
  }
}
const text = (markup: string) => markup.replace(/<[^>]+>/g, '')
const count = (markup: string, needle: string) => markup.split(needle).length - 1
const slice = (markup: string, start: string, end: string) => {
  const from = markup.indexOf(start)
  return from < 0 ? '' : markup.slice(from, markup.indexOf(end, from + start.length))
}
const termIds = (markup: string) => [...markup.matchAll(/data-term="([^"]+)"/g)].map((match) => match[1])

const MarketSummaryLine = component(TodayModule, 'MarketSummaryLine')
const TodayHeader = component(TodayModule, 'TodayHeader')
const HoldingAlert = component(TodayModule, 'HoldingAlert')
const CandidatesSection = component(CandidateModule, 'CandidatesSection')

// ---- market summary (Issue 549, UI_COPY_SPEC §11): one line of 加權 and 櫃買, the date and 看大盤 →; the overview is on /market ----
const summary = render('MarketSummaryLine both', () => <MarketSummaryLine overview={overviewBoth()} />)
const summaryText = text(summary)
const order = ['大盤', '加權 46,041.43 -1.81%', '櫃買 381.69 -3.47%', '資料 2026/10/22', '看大盤 →'].map((part) => summaryText.indexOf(part))
check(order.every((at, i) => at >= 0 && (i === 0 || at > order[i - 1])), `摘要列: 大盤 → 加權 → 櫃買 → date → 看大盤 →, got 「${summaryText}」`)
check(summary.includes('href="/market"'), '摘要列: 看大盤 → links to /market')
check(count(summary, 'tone-down') === 2, '摘要列: falling changes are green')
check(!summary.includes('market-widget') && !text(summary).includes('成交金額') && !text(summary).includes('上漲'), '摘要列: no widgets, turnover or breadth (they are on /market)')
check(/<section class="market-summary" aria-label="大盤摘要">/.test(summary), '摘要列: one framed section')
const summaryTwse = text(render('MarketSummaryLine TWSE only', () => <MarketSummaryLine overview={overviewTwseOnly()} />))
check(summaryTwse.includes('46,041.43') && summaryTwse.includes('櫃買 未取得') && !summaryTwse.includes('381.69'), `摘要列（只有上市）: 櫃買 未取得, got ${summaryTwse}`)
for (const [name, overview] of [['都沒有', overviewNone()], ['欄位不存在', undefined]] as const) {
  const none = text(render(`MarketSummaryLine ${name}`, () => <MarketSummaryLine overview={overview} />))
  check(none.includes('加權 未取得') && none.includes('櫃買 未取得') && !/\d,\d{3}\.\d{2}/.test(none) && none.includes('看大盤 →'), `摘要列（${name}）: both 未取得, still links to /market`)
}
check(text(render('MarketSummaryLine no field', () => <MarketSummaryLine overview={undefined} />)).includes('資料日期未提供'), '摘要列: no overview → 資料日期未提供')

// ---- header line and 資料說明: red/green meaning; no method note (the turnover scope moved to /market) ----
const headerProps = { asOf: '2026-10-22T10:30:00+00:00', sourceLabel: 'TWSE／TPEx 官方資料', modeLabel: '官方單日快照', badge: <span className="pill complete">行情來源完整</span>, scopeText: '官方標的範圍 · 1,950 檔標的' }
const header = render('TodayHeader', () => <TodayHeader {...headerProps} />)
check(text(slice(header, 'class="home-dataline-text"', '</span>')).includes('資料截至 2026/10/22 · TWSE／TPEx 官方資料 · 官方單日快照'), 'header: one line 「資料截至 2026/10/22 · 來源 · 模式」')
const explanation = text(slice(header, '<details', '</details>'))
check(!explanation.includes('成交金額範圍'), `資料說明: the turnover scope is on /market now, got ${explanation}`)
// No method note for a derived TPEx change (Issue 747, #732 N-5); the header no longer reads the overview, and verify
// T23 checks the fixture page, whose TPEx change is derived.
check(!removedCopyIn(header).length && !explanation.includes('櫃買指數漲跌幅'), `資料說明: no method note for the derived TPEx change (Issue 747), got ${explanation}`)
check(explanation.includes('紅色為上漲、綠色為下跌（台股慣例）'), '資料說明: red is up and green is down')
check(!/hero|glow/.test(header), 'header: no hero or glow (DESIGN_SYSTEM §1)')
check(/<h1 class="sr-only">今日<\/h1>/.test(header), 'header: the page still has an h1 for assistive tech')
// Without a dashboard (load failed) the line has no empty source or mode parts.
const failed = text(slice(render('TodayHeader failed', () => <TodayHeader asOf={null} sourceLabel="" modeLabel="" />), 'class="home-dataline-text"', '</span>'))
check(failed.endsWith('資料截至 未提供') && !failed.includes('·'), `header: a failed load reads 「資料截至 未提供」, got 「${failed}」`)

// ---- holding-risk alert row: only verified holding risks, linked to the action centre ----
const alert = render('HoldingAlert', () => <HoldingAlert actions={riskActions()} />)
check(text(alert).includes('持倉風險 4 檔：2330 台積電：減碼／退場條件；1101 台泥：持倉風險資料不足；2882 國泰金：庫存數量待核實 等 4 檔'), `持倉提示列: count, first three holdings and reasons, got ${text(alert)}`)
check(alert.includes('href="/watch"') && text(alert).includes('查看我的追蹤 →'), '持倉提示列: links to /watch (Issue 493)')
check(!text(alert).includes('長榮') && !text(alert).includes('鴻海'), '持倉提示列: not-held rows are no holding risk')
const noRisk = render('HoldingAlert none', () => <HoldingAlert actions={riskActions().filter((item: ActionSummary) => !item.held)} />)
check(noRisk === '', `持倉提示列: nothing when no holding is at risk, got ${text(noRisk)}`)

// ---- candidates (Issue 510; DESIGN_SYSTEM §5 候選列表): one list at every width, two lines a candidate, top 10 plus the rest ----
const long = render('CandidatesSection long', () => <CandidatesSection data={longList()} loading={false} error={null} />)
const list = slice(long, '<ol class="candidate-list"', '</ol>')
// One row: from its data-candidate-rank to the next row (a row holds nested <li> of reasons and conditions).
const rowOf = (markup: string, rank: number) => {
  const from = markup.indexOf(`data-candidate-rank="${rank}"`)
  if (from < 0) return ''
  const next = markup.indexOf('data-candidate-rank=', from + 1)
  return markup.slice(from, next < 0 ? markup.indexOf('</ol>', from) : next)
}
const mainOf = (row: string) => slice(row, 'class="candidate-row-main"', '<details class="candidate-detail"')
const detailOf = (row: string) => row.slice(row.indexOf('<details class="candidate-detail"'))
check(list.length > 0 && !long.includes('<table') && !long.includes('candidate-mini') && !long.includes('candidate-cards'), 'Issue 510: one list, no table and no phone cards')
check(count(list, '<li class="candidate-row') === 12, `list: one row per candidate, got ${count(list, '<li class="candidate-row')}`)
check(count(list, 'hidden=""') === 2 && rowOf(list, 11).includes('hidden=""') && !rowOf(list, 10).includes('hidden=""'), 'list: the first 10 rows show, the last 2 are folded')
check(text(slice(long, 'class="candidate-more"', '</details>')).includes('顯示其餘 2 檔'), 'list: 「顯示其餘 2 檔」 folds the rest')
check(text(long).includes('2026/10/16 收盤後條件成立') && !text(long).includes('才可研究進場') && !text(long).includes('評分只用於排序'), 'list: the day the conditions held, without the T+1 clause or the disclaimer (Issue 729)')
check(!removedCopyIn(long).length, `list: removed copy is back: ${removedCopyIn(long).join('、')}`)
// The head is one line (Issue 510): no eyebrow; title, date badge, count, the notes and 策略說明 in one flex row.
const head = slice(long, 'class="candidates-head"', '<ol')
check(!head.includes('eyebrow') && head.includes('id="candidates-title">今日名單</h2>') && head.includes('href="/strategy"'), 'Issue 510: the head has no eyebrow, the title and 策略說明 are in it')
check(head.indexOf('今日名單</h2>') < head.indexOf('資料 2026/10/16') && head.indexOf('資料 2026/10/16') < head.indexOf('12 檔') && head.indexOf('12 檔') < head.indexOf('收盤後條件成立'), 'Issue 510: title → date → count → notes in the head')
// AC-2: each row shows the name, the entry sentence (with its stop and target) and the levels' classes; the reason and
// the average volume moved into the detail.
const main1 = mainOf(rowOf(list, 1))
check(/^#1 2377 微星 上市 · AI 伺服器（題材 #2）$/.test(text(slice(main1, '<p class="candidate-row-title"', '</p>') + '</p>').trim()), `row #1: one title line 「#1 2377 微星 上市 · 族群」, got 「${text(slice(main1, '<p class="candidate-row-title"', '</p>'))}」`)
for (const value of ['突破型', '161.50 元', '157.82 元', '167.39 元', '162.00', '+2.21%', '1.60 倍', '83', 'AI 推論 ▸']) check(text(main1).includes(value), `row #1: shows 「${value}」`)
check(main1.includes('href="/stocks/TWSE/2377"'), 'row #1: the name links to the stock page')
check(/class="level-stop">157\.82 元/.test(main1) && /class="level-target">167\.39 元/.test(main1), 'row #1: stop and target carry the level classes')
check(!text(main1).includes('三大法人 5 日淨買超') && !main1.includes('candidate-reasons'), 'Issue 510: no reason on the row (it is in the detail)')
check(!main1.includes('entry-plan-conditions'), 'row #1: the folded conditions are in the detail, not the row')
check(!/candidate-row-levels/.test(main1), 'row #1: the sentence has the levels, so no level cells repeat it (decision 6647903049)')
// #463: the row's numbers name 元 and the total its 0–100 scale; RR and 總分 open their terms.
const nums1 = slice(main1, '<dl class="candidate-row-nums"', '</dl>')
for (const label of ['收盤（元）', 'RR', '總分（0–100）']) check(text(nums1).includes(label), `row nums: 「${label}」, got ${text(nums1)}`)
for (const id of ['rr', 'candidate_score']) check(termIds(nums1).includes(id), `row nums: ${id} opens its glossary term`)
for (const id of ['support', 'target']) check(termIds(main1).includes(id), `row #1: the sentence's ${id} opens its glossary term`)
const main2 = mainOf(rowOf(list, 2))
check(text(main2).includes('13.20') && text(main2).includes('漲跌待核實') && text(main2).includes('13.05～13.35') && text(main2).includes('上櫃') && text(main2).includes('回踩型'), 'row #2: pullback zone, TPEx, and an unverified change reads 漲跌待核實')
check(text(mainOf(rowOf(list, 4))).includes('-1.50%'), 'row #4: a falling close shows a signed change')
// #465: no close on the previous session the source published (no trade, suspended or newly listed) says so, not 待核實.
const noPreviousClose = candidateChange({ trading_date: '2026-10-16', close: 13.2, change: null, change_pct: null, change_status: 'no_previous_close', source: 'tpex' })
check(noPreviousClose.text === '前一交易日無收盤' && noPreviousClose.tone === null, `no previous close: ${noPreviousClose.text}`)
// #475: a new listing's first day says so instead.
const firstTradingDay = candidateChange({ trading_date: '2026-10-16', close: 13.2, change: null, change_pct: null, change_status: 'first_trading_day', source: 'tpex' })
check(firstTradingDay.text === '掛牌首日' && firstTradingDay.tone === null, `first trading day: ${firstTradingDay.text}`)
check(text(mainOf(rowOf(list, 5))).includes('待核實'), 'row #5: no bar on the day reads 待核實')
// AI entry: a note (done or pending) is 「AI 推論 ▸」, none is 「AI 說明 ▸」; one entry per row (page_checks T8).
check(text(mainOf(rowOf(list, 2))).includes('AI 說明 ▸') && !text(mainOf(rowOf(list, 2))).includes('AI 推論 ▸'), 'AI entry: no note → 「AI 說明 ▸」')
check(text(mainOf(rowOf(list, 3))).includes('AI 推論 ▸'), 'AI entry: pending note → 「AI 推論 ▸」')
check(count(text(list), 'AI 推論 ▸') + count(text(list), 'AI 說明 ▸') === 12, 'one AI entry per candidate')
check(/<button[^>]*aria-expanded="false"[^>]*aria-controls="candidate-detail-1"/.test(main1), 'the AI entry is a button that controls the row\'s detail')
// AC-2: the detail opens with the AI note, its 為何入選 first; the levels and 加入追蹤 beside it; the facts folded under.
const detail1 = detailOf(rowOf(list, 1))
const body1 = slice(detail1, 'class="candidate-detail-body"', 'class="candidate-detail-side"')
check(/^class="candidate-detail-body"><section class="ai-inference candidate-note"/.test(body1), `Issue 510: the detail's first block is the AI note, got ${body1.slice(0, 120)}`)
check(body1.indexOf('data-note-part="selection"') > 0 && body1.indexOf('data-note-part="selection"') < body1.indexOf('data-note-part="levels"') && body1.indexOf('data-note-part="levels"') < body1.indexOf('data-note-part="risks"'), 'Issue 510: the note reads 為何入選 → 進場區、停損與目標 → 需留意的風險')
check(detail1.includes('data-note-state="done"') && detail1.includes(NOTE_DISCLAIMER), 'detail #1: the done AI note with its disclaimer')
const side1 = slice(detail1, 'class="candidate-detail-side"', 'class="candidate-detail-folds"')
check(!side1.includes('ai-inference') && /class="level-entry">161\.50</.test(side1) && /class="level-stop">157\.82</.test(side1) && /class="level-target">167\.39</.test(side1) && text(side1).includes('1.60 倍'), 'Issue 510: the rule levels and RR sit beside the note, outside the AI block')
for (const label of ['進場區（元）', '停損（元）', '目標一／二（元）', 'RR']) check(text(side1).includes(label), `detail levels: 「${label}」, got ${text(side1)}`)
check(text(side1).includes('加入追蹤') && side1.includes('href="/stocks/TWSE/2377"') && text(side1).includes('評分細節 → 個股頁'), 'detail #1: 加入追蹤 and the stock-page link beside the note')
const folds1 = detail1.slice(detail1.indexOf('class="candidate-detail-folds"'))
for (const summary of ['完整條件（2026/10/16 判定）', '分項分數與理由', '資料日期與來源']) check(folds1.includes(`<summary>${summary}</summary>`), `Issue 510: 「${summary}」 is folded under the note`)
check(!/<details[^>]*open/.test(folds1), 'the three folds are closed by default')
check(count(folds1, 'data-reason=') === 4 && folds1.includes('data-component="technical"'), 'detail #1: every reason and the four components in 分項分數與理由')
check(text(folds1).includes('資料日期 2026/10/16') && text(folds1).includes('來源：' + candidateSourceText(completeItem())), 'detail #1: data date and 來源 line in 資料日期與來源')
check(!detail1.includes('data-sub-item='), 'detail #1: the score-detail table stays on the stock page')
check(text(detailOf(rowOf(list, 2))).includes(NOTE_MISSING_TEXT), 'detail #2: no note → fixed copy')
check(text(detailOf(rowOf(list, 3))).includes(NOTE_PENDING_TEXT), 'detail #3: pending note → fixed copy')
check(count(list, '來源：') === 12 && count(list, NOTE_DISCLAIMER) === 12 && count(list, '>加入追蹤</button>') === 12, 'list: one 來源 line, one AI disclaimer and one 加入追蹤 per candidate (page_checks T7, T8, T13)')
const short = render('CandidatesSection two', () => <CandidatesSection data={listResponse()} loading={false} error={null} />)
check(!short.includes('candidate-more') && count(short, '<li class="candidate-row') === 2, 'list of 2: no fold')
check(text(short).includes('資料 2026/10/16') && text(short).includes('2 檔'), 'list: run date badge and count')
// Zero candidates and not computed keep their copy.
for (const reason of ['no_actionable_signals', 'all_excluded'] as const) {
  const data = zeroResponse(reason)
  const markup = render(`CandidatesSection zero ${reason}`, () => <CandidatesSection data={data} loading={false} error={null} />)
  check(text(markup).includes(data.zero_reason_text ?? '?') && text(markup).includes('當日零候選') && !markup.includes('candidate-list'), `zero ${reason}: copy, no list`)
}
const notComputed = render('CandidatesSection not computed', () => <CandidatesSection data={notComputedResponse()} loading={false} error={null} />)
check(text(notComputed).includes(NOT_COMPUTED_TEXT) && text(notComputed).includes('尚無候選清單') && !notComputed.includes('date-badge') && !text(notComputed).includes('T+1'), 'not_computed: copy without a date badge or T+1 sentence')

// ---- Issue 510 layout rules the static markup cannot show (DESIGN_SYSTEM §5 候選列表, 熱門族群) ----
const styles = fs.readFileSync(path.join(__dirname, '..', 'styles.css'), 'utf8')
const ruleOf = (selector: string) => { const at = styles.indexOf('\n' + selector + ' {'); return at < 0 ? '' : styles.slice(at, styles.indexOf('}', at)) }
check(/white-space:\s*nowrap/.test(ruleOf('.candidate-row-title')) && /text-overflow:\s*ellipsis/.test(ruleOf('.candidate-row-title')), 'Issue 510: the title line never wraps; market · group is cut with an ellipsis')
check(/white-space:\s*nowrap/.test(ruleOf('.hot-group-returns')), 'Issue 510: line two of a group never wraps')
// Issue 675 (DESIGN_SYSTEM §5 漲跌文字): the 1／5／20 日 returns are plain text, red up and green down; no rule draws a
// background or a ::before block on them (Issue 654 drew one per step).
const strengthRules = styles.split('\n').filter((line) => /^\.strength-/.test(line))
check(strengthRules.length > 0 && strengthRules.every((line) => !/::before|background|opacity|strength-l\d/.test(line)), `Issue 675: no background on the group returns: ${strengthRules.join(' ')}`)
check(/color:\s*var\(--color-up\)/.test(ruleOf('.strength-chip.strength-up')) && /color:\s*var\(--color-down\)/.test(ruleOf('.strength-chip.strength-down')), 'Issue 675: up returns are --color-up text, down returns --color-down')
check(/color:\s*var\(--color-text\)/.test(ruleOf('.strength-chip')) && /color:\s*var\(--color-text-muted\)/.test(ruleOf('.strength-chip.strength-none')) && ruleOf('.strength-chip.strength-flat') === '', 'Issue 675: 0.00% stays the body text colour, no data muted')
check(/white-space:\s*nowrap/.test(ruleOf('.hot-group-line h3')), 'Issue 510: a group name is one line')
check(!/var\(--text-|--space-row|--space-block/.test(styles.replace(/var\(--text-(xs|sm|md|base|lg|xl|2xl)\)|var\(--space-(row|block)\)/g, '')), 'Issue 510: only the defined type and spacing tokens are used')
// Issue 608: on phones the AI entry left the numbers' line (it covered the total at 390) for the title line's right,
// the numbers take the whole width, and the RR's basis may wrap inside its column. page_checks T17 measures it.
const phoneAt = styles.indexOf('@media (max-width: 640px)')
const phoneRuleOf = (selector: string) => { const at = styles.indexOf('\n  ' + selector + ' {', phoneAt); return phoneAt < 0 || at < 0 ? '' : styles.slice(at, styles.indexOf('}', at)) }
check(/display:\s*contents/.test(phoneRuleOf('.candidate-row-body')) && /grid-row:\s*1/.test(phoneRuleOf('.candidate-row-title')), 'Issue 608: the row body\'s children sit in the row grid, the title on line one')
check(/grid-column:\s*2/.test(phoneRuleOf('.candidate-ai-toggle')) && /grid-row:\s*1/.test(phoneRuleOf('.candidate-ai-toggle')), 'Issue 608: the AI entry is at the right of the title line on phones')
check(/grid-column:\s*1 \/ -1/.test(phoneRuleOf('.candidate-row-body > :not(.candidate-row-title), .candidate-row-nums')), 'Issue 608: the sentence and the numbers take the whole row')
check(/min-width:\s*0/.test(phoneRuleOf('.candidate-row-nums > .candidate-row-rr')) && /white-space:\s*normal/.test(phoneRuleOf('.candidate-row-nums .candidate-rr-basis')), 'Issue 608: the RR column may narrow and its basis wrap')
check(nums1.includes('<div class="candidate-row-rr"><dt>'), 'Issue 608: the RR cell carries the class the phone rule narrows')
// Issue 668: beside the chart (from 1280px) the list column is too narrow for the note beside the levels, so the detail
// stacks there as below 860px; from 861 to 1279px it stays side by side. page_checks T21 measures the note's width.
const wideAt = styles.indexOf('@media (min-width: 1280px)')
const wideRuleOf = (selector: string) => { const at = styles.indexOf('\n  ' + selector + ' {', wideAt); const end = styles.indexOf('\n}', wideAt); return wideAt < 0 || at < 0 || at > end ? '' : styles.slice(at, styles.indexOf('}', at)) }
const stacked = wideRuleOf('.candidates-terminal .candidate-detail-body')
check(/grid-template-areas:\s*"note" "side" "folds"/.test(stacked) && /grid-template-columns:\s*minmax\(0, 1fr\);/.test(stacked), `Issue 668: from 1280px the detail in the list column stacks, got 「${stacked.trim()}」`)
check(/grid-template-areas:\s*"note side"/.test(ruleOf('.candidate-detail-body')), 'Issue 668: below 1280px (above 860px) the note and the levels stay side by side')
const tokenCss = fs.readFileSync(path.join(__dirname, '..', 'styles', 'tokens.css'), 'utf8')
for (const token of ['--text-xs', '--text-sm', '--text-md', '--text-base', '--text-lg', '--text-xl', '--text-2xl', '--space-row', '--space-block']) check(tokenCss.includes(token + ':'), `tokens.css defines ${token} (DESIGN_SYSTEM §2)`)

// ---- level colours site-wide: stop warning, target primary; red and green only for up and down ----
const css = fs.readFileSync(path.join(__dirname, '..', 'styles.css'), 'utf8')
const rule = (selector: string) => new RegExp(`(^|\\n)\\${selector}\\s*\\{([^}]*)\\}`).exec(css)?.[2] ?? ''
check(/color:\s*var\(--color-warning\)/.test(rule('.level-stop')), `.level-stop uses --color-warning, got 「${rule('.level-stop').trim()}」`)
check(/color:\s*var\(--color-primary\)/.test(rule('.level-target')), `.level-target uses --color-primary, got 「${rule('.level-target').trim()}」`)
check(!/--color-(error|success)/.test(rule('.level-stop') + rule('.level-target')), 'levels: no --color-error／--color-success')
// The sparkline (Issue 653): red for a span that rose, green for one that fell (台股紅漲綠跌), muted when unchanged.
check(/stroke:\s*var\(--color-up\)/.test(rule('.sparkline-up path')) && /stroke:\s*var\(--color-down\)/.test(rule('.sparkline-down path')), `sparkline: up uses --color-up and down --color-down, got 「${rule('.sparkline-up path').trim()}」「${rule('.sparkline-down path').trim()}」`)
check(/stroke:\s*var\(--color-text-muted\)/.test(rule('.sparkline path')) && /fill:\s*none/.test(rule('.sparkline path')), 'sparkline: an unchanged span is muted and the line has no fill')
const boardPanel = render('StrategyBoardPanel', () => <StrategyBoardPanel board={board([conditionalBreakout(), observationPullback()])} candidate={null} />)
check(boardPanel.includes('class="level-stop">2,364.00') && boardPanel.includes('class="level-target">2,458.00／2,508.00'), '個股頁策略總表: stop and target carry the level classes')
check(boardPanel.includes('class="level-stop">2,399.64') && boardPanel.includes('class="level-target">2,478.57／2,521.07'), '個股頁觀察價位: reference stop and target carry the level classes')
const conditional = {
  instrument: { id: 1, exchange: 'TWSE', symbol: '1742', name: '台蠟', instrument_type: 'stock', etf_category: null },
  action_state: 'conditional_entry', primary_strategy: 'breakout_v1', current_price: 21.1, price_as_of: '2026-10-22', data_cutoff: '2026-10-22', data_quality: 'complete',
  trigger_price: 21.5, invalid_price: 20.1, target_1: 23.8, risk_reward: 1.6, reasons: [], conflicts: [], strategies: [], missing_data_priority: [], alternative_strategies: [],
  level_semantics: { version: 'signal-level-semantics/v1', kind: 'rule_reference' },
} as unknown as ActionSummary
// The action list shows the levels now (#278; #297 review L5 removed the unused ProductActionCard).
const tierSection = (tier: number, item: ActionSummary) => ({ tier: tier as 0 | 1 | 2, key: 'k', label: 'L', shown: 1, items: [{ ...item, tier }] as ActionSummary[] })
const actionCard = render('ActionTierSectionView', () => { const View = component(ActionModule as Record<string, unknown>, 'ActionTierSectionView'); return <View section={tierSection(2, conditional)} canLoadMore onMore={() => {}} /> })
check(/<td class="num level-stop">20\.10<\/td>/.test(actionCard) && /<td class="num level-target">23\.80<\/td>/.test(actionCard), `行動頁列表: stop and target carry the level classes`)
check(/<td class="num level-entry">21\.50<\/td>/.test(actionCard), '行動頁列表: the trigger is the entry level')
check(/<dd class="level-stop">20\.10<\/dd>/.test(actionCard) && /<dd class="level-target">23\.80<\/dd>/.test(actionCard), '行動頁手機卡: stop and target carry the level classes')
const actionDetail = render('ActionDetailPanel', () => { const Panel = component(AppModule as Record<string, unknown>, 'ActionDetailPanel'); return <Panel action={conditional} /> })
check(/<b class="level-stop">20\.10<\/b>/.test(actionDetail) && /<b class="level-target">23\.80<\/b>/.test(actionDetail), '行動詳情: stop and target carry the level classes')
const held = { ...conditional, action_state: 'reduce_exit', held: true, stop_price: 19.5, stop_price_semantics: { kind: 'user_position_risk_input' } } as unknown as ActionSummary
const heldCard = render('ActionTierSectionView held', () => { const View = component(ActionModule as Record<string, unknown>, 'ActionTierSectionView'); return <View section={tierSection(0, held)} canLoadMore onMore={() => {}} /> })
check(/<td class="num level-stop">19\.50<\/td>/.test(heldCard), '行動頁列表: a holding stop is a stop level too')

// ---- AI 名單 (#1146, UI_COPY_SPEC §10 AI 名單, DESIGN_SYSTEM §7): the list's date and 「AI 推論，未經驗證」, the badge on a list of
// another day, the failure line, no level of a pick that failed its check, the warning of a corporate action ----
const AiListView = component(AiListModule as Record<string, unknown>, 'AiListView')
const ai = render('AiListView done', () => <AiListView data={aiListDone()} />)
const aiText = text(ai)
check(ai.startsWith('<section class="ai-inference ai-list"') && count(ai, AI_LIST_MARK) === 2 && count(ai, 'badge-accent') === 1, `AI 名單: one §7 block, one badge 「AI 推論，未經驗證」 and the meta line, got ${ai.slice(0, 300)}`)
check(ai.includes('<h2 id="ai-list-title">AI 持有名單</h2><span class="ai-list-date">2026/11/27 開盤前產出（08:22）</span>') && aiText.includes('模型 claude-sonnet-5-5 · 提示 ai_list_v1 · AI 推論，未經驗證'), `AI 名單 (AC-1): the list's date, the model and the prompt version, got ${aiText}`)
check(!ai.includes('ai-list-stale') && !ai.includes('ai-list-failure'), 'AI 名單: today\'s list has no date badge and no failure line')
check(aiText.includes('大盤 中性（把握低） · 依據：台指期夜盤＞加權指數＞隔夜消息＞美股') && aiText.includes('族群：PCB 可能正向'), `AI 名單: market with its basis, the sectors, got ${aiText}`)
const firstPick = slice(ai, 'data-ai-rank="1"', '</li><li')
check(text(firstPick).includes('1477 聚陽 突破 · 技術面＞籌碼 · 把握中') && firstPick.includes('href="/stocks/TWSE/1477"'), `AI 名單: rank, name (to the stock page) and method in words, got ${text(firstPick)}`)
check(text(firstPick).includes('進場 站上 233.00（不追價 236.50）｜停損 226.00｜目標一 243.50／二 254.50｜RR 1.50 倍｜有效至 12/02'), `AI 名單: the AI levels in one line, got ${text(firstPick)}`)
check(firstPick.includes('class="ai-list-price level-entry"') && firstPick.includes('class="ai-list-price level-stop"') && firstPick.includes('class="ai-list-price level-target"'), 'AI 名單: entry/stop/target carry the §7 level classes')
check(firstPick.includes('<p class="ai-list-corporate">名單日後有除權息，價位以 11/26 收盤為基準，今天的漲跌停與參考價可能不同</p>'), `AI 名單 (decision 7238366814): the corporate-action warning beside the levels, got ${firstPick}`)
check(firstPick.includes('href="/news/501"') && text(firstPick).includes('依據 1477 籌碼') && text(firstPick).includes('進場條件：若站上 20 日高點') && text(firstPick).includes('出場條件：若外資與投信轉為連續賣超') && text(firstPick).includes('價位依據進場下緣 233.00＝20 日高點（11/26）'), `AI 名單: reasons, cited news, conditions and the levels' basis, got ${text(firstPick)}`)
check(text(slice(ai, 'data-ai-rank="2"', '</li><li')).includes('進場區 44.40～46.05｜停損 42.00'), 'AI 名單: a pullback writes 進場區')
const failedPick = slice(ai, 'data-ai-rank="3"', '</ol>')
check(failedPick.includes('data-levels="hidden"') && text(failedPick).includes('價位未通過核對，未顯示') && !failedPick.includes('ai-list-price') && !text(failedPick).includes('停損') && !text(failedPick).includes('進場條件'), `AI 名單 (AC-2): a failed check shows no price, got ${text(failedPick)}`)
const aiCss = fs.readFileSync(path.join(__dirname, 'aiList.css'), 'utf8')
// PR #1153 review 4: the first focus's title is DESIGN_SYSTEM §3's 今日名單 title (--text-2xl／700), no fixed size.
check(/\.ai-list-head h2\s*\{[^}]*font-size:\s*var\(--text-2xl\);\s*font-weight:\s*700/.test(aiCss) && !/font-size:\s*\d+px/.test(aiCss), 'AI 名單: the title uses --text-2xl／700 and the block no fixed px size')
// PR #1153 review 3: the market's reasons and each pick's conditions are folded, so two picks fit 1280×800's first screen.
check(/<details class="ai-list-block ai-list-market"[^>]*><summary>大盤 /.test(ai) && !/<details class="ai-list-block ai-list-market"[^>]*open/.test(ai) && count(ai, '<details class="ai-list-more">') === 3, `AI 名單: the market reasons and the conditions are folded, got ${slice(ai, 'ai-list-market', '</summary>')}`)
check(/\.ai-list-level\s*\{[^}]*white-space:\s*nowrap/.test(aiCss) && /\.ai-list-price\s*\{[^}]*font-family:\s*var\(--font-mono\)[^}]*tabular-nums/.test(aiCss), 'AI 名單: a price is mono, tabular and stays with its label')
check(/\.ai-list-expired, \.ai-list-corporate\s*\{\s*color:\s*var\(--color-warning\)/.test(aiCss), 'AI 名單: the expired and corporate-action lines use the warning token')
// A list of another day (AC-1), and the list before a failed day (AC-2, 1/4 Q1-5 A).
// 加入追蹤 and 今日不適用 (Issue 1148): a button on each pick with levels, 「已在追蹤」 once tracked, none without levels;
// the evening's check on the official bar marks a pick 今日不適用 in the warning colour.
check(count(ai, '>加入追蹤</button>') === 2 && !text(failedPick).includes('加入追蹤'), `AI 名單 (Issue 1148): 加入追蹤 on the two picks with levels only, got ${count(ai, '>加入追蹤</button>')}`)
const trackedAi = render('AiListView tracked', () => <AiListView data={aiListDone({ picks: [aiPick(1, { open_plan_id: 7 })] })} />)
check(trackedAi.includes('href="/watch#plan-7"') && text(trackedAi).includes('已在追蹤') && !trackedAi.includes('>加入追蹤</button>'), `AI 名單 (Issue 1148): a tracked pick links 已在追蹤 to its plan, got ${slice(trackedAi, 'plan-add', '</div>')}`)
const notApplicable = render('AiListView not applicable', () => <AiListView data={aiListDone({ picks: [aiPick(1, { open_check: { check_date: '2026-11-27', status: 'checked', applicable: false, reason: 'gap_above_entry_high', conditions: ['gap_above_entry_high'], source: 'twse_mi_index', text: '今日不適用（開盤高於不追價上限）' } }), aiPick(2, { open_check: { check_date: '2026-11-27', status: 'checked', applicable: true, reason: null, conditions: [], source: 'twse_mi_index', text: null } })] })} />)
check(notApplicable.includes('<p class="ai-list-not-applicable" data-open-check="not_applicable">今日不適用（開盤高於不追價上限）</p>') && count(notApplicable, 'ai-list-not-applicable') === 1, `AI 名單 (Issue 1148): 今日不適用 on the pick the check found so, got ${text(notApplicable)}`)
check(/\.ai-list-not-applicable\s*\{[^}]*color:\s*var\(--color-warning\)/.test(aiCss), 'AI 名單 (Issue 1148): 今日不適用 uses the warning token')
const expiredTrack = render('AiListView expired track', () => <AiListView data={aiListDone({ picks: [aiPick(1, { levels: null, expired: true, expired_text: '價位已過有效期（3 個交易日，至 12/02）' })] })} />)
check(!expiredTrack.includes('加入追蹤'), 'AI 名單 (Issue 1148): no 加入追蹤 past the validity')
const stale = render('AiListView stale', () => <AiListView data={aiListDone({ is_today: false, today: '2026-11-28' })} />)
check(stale.includes('badge-warning') && text(slice(stale, 'ai-list-stale', '</span>')).includes('11/27 的名單'), `AI 名單 (AC-1): a warning badge 「11/27 的名單」 on a list of another day, got ${stale.slice(0, 400)}`)
const fallback = render('AiListView failed day', () => <AiListView data={aiListDone({ is_today: false, today: '2026-11-30', failure: { session_date: '2026-11-30', status: 'failed', reason: 'timeout', reason_text: '呼叫逾時', text: '今天的 AI 持有名單沒有產出：呼叫逾時' } })} />)
check(text(fallback).includes('今天的 AI 持有名單沒有產出：呼叫逾時') && text(fallback).includes('11/27 的名單') && text(fallback).includes('1477 聚陽'), `AI 名單 (AC-2): the failure line over the list before, with its date badge, got ${text(fallback).slice(0, 300)}`)
// Issue 1603: the day's state (今日新單, 今日無推薦, 補跑, 今日失敗, 今日未產出) beside the title, and a list of another day
// 「舊單，非今日訊號」 beside it, never as today's.
const briefing = (state: string, stateText: string, extra: Partial<NonNullable<AiListResponse['briefing']>> = {}): AiListResponse['briefing'] => ({ day: '2026-11-27', state, state_text: stateText, text: stateText, reason: null, reason_text: null, reading_id: 1, status: 'done', trigger: 'scheduler', pick_count: 3, generated_at: '2026-11-27T00:22:00+00:00', generated_text: '08:22', list_date: '2026-11-26', stale: null, ...extra })
const newDay = render('AiListView new', () => <AiListView data={aiListDone({ briefing: briefing('new', '今日新單') })} />)
check(newDay.includes('data-ai-list-briefing="new"') && newDay.includes('badge-success') && text(newDay).includes('今日新單') && text(newDay).includes('生成 08:22 · 基準日 11/26') && !newDay.includes('ai-list-stale'), `AI 名單 (Issue 1603): today's own list is 今日新單 with its time and basis, got ${text(newDay).slice(0, 200)}`)
const emptyDay = render('AiListView empty day', () => <AiListView data={aiListDone({ picks: [], empty_text: '今天 AI 沒有列股票：大盤偏空', briefing: briefing('empty', '今日無推薦', { pick_count: 0 }) })} />)
check(emptyDay.includes('data-ai-list-briefing="empty"') && text(emptyDay).includes('今日無推薦') && text(emptyDay).includes('今天 AI 沒有列股票：大盤偏空'), `AI 名單 (Issue 1603): done with 0 picks is 今日無推薦, got ${text(emptyDay).slice(0, 200)}`)
const rerunDay = render('AiListView rerun', () => <AiListView data={aiListDone({ briefing: briefing('rerun', '補跑', { trigger: 'manual', generated_text: '08:50' }) })} />)
check(rerunDay.includes('data-ai-list-briefing="rerun"') && rerunDay.includes('badge-warning') && text(rerunDay).includes('補跑') && text(rerunDay).includes('生成 08:50'), `AI 名單 (Issue 1603): a list by hand or after 08:45 is 補跑, got ${text(rerunDay).slice(0, 200)}`)
const failedDay = render('AiListView failed with stale', () => <AiListView data={aiListDone({ is_today: false, today: '2026-11-30', session_date: '2026-11-27', failure: { session_date: '2026-11-30', status: 'failed', reason: 'cli_error', reason_text: '呼叫出錯', text: '今天的 AI 持有名單沒有產出：呼叫出錯' }, briefing: briefing('failed', '今日失敗', { day: '2026-11-30', status: 'failed', text: '今日失敗：呼叫出錯', reason: 'cli_error', reason_text: '呼叫出錯', pick_count: null, generated_at: null, generated_text: null, list_date: null, stale: { session_date: '2026-11-27', text: '舊單，非今日訊號（11/27）' } }) })} />)
check(failedDay.includes('data-ai-list-briefing="failed"') && failedDay.includes('badge-error') && text(slice(failedDay, 'ai-list-stale', '</span>')).includes('舊單，非今日訊號（11/27）') && !text(failedDay).includes('11/27 的名單') && failedDay.indexOf('ai-list-stale') < failedDay.indexOf('聚陽'), `AI 名單 (Issue 1603): a failed day marks the list before 舊單 with its date beside the title, got ${text(failedDay).slice(0, 300)}`)
check(!newDay.includes('ai-list-stale') && !rerunDay.includes('ai-list-stale'), 'AI 名單 (Issue 1603): no old-list mark on today\'s own list')
const missingDay = render('AiListView missing day', () => <AiListView data={aiListDone({ is_today: false, today: '2026-11-28', briefing: briefing('missing', '今日未產出', { day: '2026-11-28', status: 'missing', text: '今日未產出：沒有產出紀錄', reading_id: null, trigger: null, pick_count: null, generated_at: null, generated_text: null, list_date: null, stale: { session_date: '2026-11-27', text: '舊單，非今日訊號（11/27）' } }) })} />)
const missingBadge = slice(missingDay, 'data-ai-list-briefing="missing"', '</span>')
check(missingBadge.includes('今日未產出') && !/badge-(warning|error)[^"]*" data-ai-list-briefing="missing"/.test(missingDay) && /class="badge badge-compact ai-list-state"/.test(missingDay), `AI 名單 (Issue 1603): 今日未產出 (before 08:21, a day off) in the neutral tone, not warning, got ${missingDay.slice(0, 600)}`)
const expired = render('AiListView expired', () => <AiListView data={aiListDone({ picks: [aiPick(1, { levels: null, expired: true, expired_text: '價位已過有效期（3 個交易日，至 12/02）' })] })} />)
check(expired.includes('<p class="ai-list-no-levels ai-list-expired">價位已過有效期（3 個交易日，至 12/02）</p>') && !/站上 \d/.test(text(expired)), 'AI 名單: a pick past its validity says so without levels')
const empty = text(render('AiListView empty', () => <AiListView data={aiListDone({ picks: [], empty_reason: '大盤偏空', empty_text: '今天 AI 沒有列股票：大盤偏空' })} />))
check(empty.includes('今天 AI 沒有列股票：大盤偏空'), `AI 名單: an empty list says why, got ${empty}`)
const none = text(render('AiListView none', () => <AiListView data={{ ...aiListDone(), status: 'missing', session_date: null, picks: [], market: null, sectors: [], missing_text: aiListMissing('hold') }} />))
check(none === `AI 持有名單${AI_LIST_MARK}短線持有${aiListMissing('hold')}`, `AI 名單: no list at all is one line, got ${none}`)
check(text(render('AiListView loading', () => <AiListView data={undefined} loading />)).includes(AI_LIST_LOADING), 'AI 名單: loading')
check(text(render('AiListView error', () => <AiListView data={undefined} error={new Error('x')} />)).includes(AI_LIST_ERROR), 'AI 名單: a failed load')
// The chart (#1142 4/4 row 26): beside the list from 1280px with the AI lines; none for a pick without levels.
const wideAi = render('AiListView wide', () => <AiListView data={aiListDone()} wide renderChart={(pick: AiListPick) => <div data-test-chart={pick.symbol} />} />)
check(wideAi.includes('class="ai-list-terminal"') && wideAi.includes('data-ai-chart-rank="1"') && wideAi.includes('data-test-chart="1477"'), 'AI 名單: the first pick\'s chart beside the list from 1280px')
const narrowAi = render('AiListView narrow', () => <AiListView data={aiListDone()} initialChartRank={2} renderChart={(pick: AiListPick) => <div data-test-chart={pick.symbol} />} />)
check(!narrowAi.includes('ai-list-terminal') && count(narrowAi, 'data-test-chart=') === 1 && narrowAi.includes('data-test-chart="2618"'), 'AI 名單: below 1280px only the opened row\'s card')
const lines = aiChartLevels(aiListDone().picks[0])
check(lines?.entry === 233 && lines.stop === 226 && lines.target === 243.5 && lines.source === 'ai', `AI 名單: a breakout's line is its low, marked AI, got ${JSON.stringify(lines)}`)
check(Math.abs((aiChartLevels(aiListDone().picks[1])?.entry ?? 0) - 45.225) < 1e-9 && aiChartLevels(aiListDone().picks[2]) === null, 'AI 名單: a pullback\'s line is its middle; no lines without levels')
check(levelsNote(lines!) === 'AI 價位線（AI 推論，未經驗證）：AI 進場 233.00 元（虛線）、AI 停損 226.00 元、AI 目標 243.50 元', `AI 名單: the chart note marks the lines AI, got ${levelsNote(lines!)}`)
check(levelsNote({ entry: 101, stop: 98, target: 103.2 }).startsWith('規則價位線：進場 101.00 元'), 'the stock page keeps the rule lines')
// AC-3 (#1042): no order wording in the block (the job's check, backend premarket_reading.directive_words, in short).
const ORDER = /下單|掛單|(?:建議|可以|宜|應該|應|請|今日|今天|明日|明天|立即|馬上|逢低|逢高|開盤|分批|考慮|不宜|暫不)\s*(?:買進|買入|賣出|進場|出場)/
check(!ORDER.test(aiText) && !ORDER.test(text(fallback)), `AI 名單: no order wording, got ${aiText}`)
// ---- Two lists (Issue 1232, Issue 1223 Q11/Q13 A): the tabs 短線／持有 (the hot-groups card's Tabs) in the head, ?list=short|hold with
// the short list by default, the short list's line under its title, 「短線到期 MM/DD」 on each row, the 「也在…」 badge ----
check(aiListKind(new URLSearchParams('')) === 'short' && aiListKind(new URLSearchParams('list=hold')) === 'hold' && aiListKind(new URLSearchParams('list=short')) === 'short' && aiListKind(new URLSearchParams('list=x4')) === 'short', 'AI 名單 (Issue 1232): ?list=hold is the hold list, anything else the short list')
check(aiListSearch(new URLSearchParams('pick=2330'), 'hold').toString() === 'pick=2330&list=hold' && aiListSearch(new URLSearchParams('list=hold&pick=2330'), 'short').toString() === 'pick=2330', 'AI 名單 (Issue 1232): a tab sets ?list=hold or drops it for the short list, the rest stays')
const aiShort = render('AiListView short', () => <AiListView kind="short" data={aiShortDone()} />)
const shortText = text(aiShort)
check(aiShort.includes('<h2 id="ai-list-title">AI 短線名單</h2>') && aiShort.includes('role="tablist" aria-label="AI 名單份別"') && /id="ai-list-tab-short"[^>]*aria-selected="true"/.test(aiShort) && /id="ai-list-tab-hold"[^>]*aria-selected="false"/.test(aiShort) && aiShort.includes('class="tabs tabs-compact ai-list-tabs"'), `AI 名單 (Issue 1232): the title and the tabs 短線／持有 with 短線 selected, got ${aiShort.slice(0, 900)}`)
check(aiShort.includes(`<p class="ai-list-note">${AI_SHORT_NOTE}</p>`) && slice(aiShort, 'ai-list-head', 'ai-list-note').length > 0 && aiShort.indexOf('ai-list-note') < aiShort.indexOf('ai-list-meta'), `AI 名單 (Issue 1232): the short list's line under its title, got ${shortText.slice(0, 300)}`)
check(count(aiShort, '<span class="ai-list-horizon">短線到期 12/03</span>') === 2, `AI 名單 (Issue 1232): 短線到期 on each short pick, got ${count(aiShort, 'ai-list-horizon')}`)
const shortFirst = slice(aiShort, 'data-ai-rank="1"', '</li><li')
check(/<span class="badge badge-compact ai-list-also">也在持有 #1<\/span>/.test(shortFirst) && count(aiShort, 'ai-list-also') === 1, `AI 名單 (Issue 1232): a neutral badge 「也在持有 #1」 on the pick in both lists, got ${text(shortFirst)}`)
// Issue 1670: 加入比較 on every pick of both lists, its own line so the title line ends with the method (page_checks T30).
check(count(ai, '<p class="ai-list-compare">') === 3 && count(aiShort, '<p class="ai-list-compare">') === 2 && /<p class="ai-list-compare"><a[^>]*href="\/compare\?stocks=[^"]+"[^>]*>加入比較<\/a><\/p>/.test(aiShort), `AI 名單 (Issue 1670): one 加入比較 line per pick, got ${count(ai, 'ai-list-compare')}／${count(aiShort, 'ai-list-compare')}`)
// Issue 1234: both lists have 加入追蹤, on the picks with levels only, and 「已在追蹤」 once tracked.
check(count(aiShort, '>加入追蹤</button>') === 1 && !text(slice(aiShort, 'data-ai-rank="2"', '</li>')).includes('加入追蹤'), `AI 名單 (Issue 1234): 加入追蹤 on the short pick with levels only, got ${count(aiShort, '>加入追蹤</button>')}`)
const shortTracked = render('AiListView short tracked', () => <AiListView kind="short" data={aiShortDone({ picks: [aiPick(1, { open_plan_id: 9 })] })} />)
check(shortTracked.includes('href="/watch#plan-9"') && text(shortTracked).includes('已在追蹤') && !shortTracked.includes('>加入追蹤</button>'), `AI 名單 (Issue 1234): a tracked short pick links 已在追蹤 to its plan, got ${text(shortTracked).slice(0, 400)}`)
check(!aiShort.includes('badge-warning ai-list-also') && !aiShort.includes('badge-accent ai-list-also'), 'AI 名單 (Issue 1232): the 也在 badge is neutral')
check(!ai.includes('ai-list-note') && !ai.includes('ai-list-horizon') && /id="ai-list-tab-hold"[^>]*aria-selected="true"/.test(ai), 'AI 名單 (Issue 1232): the hold list has neither the short line nor the horizon, its tab selected')
check(!ORDER.test(shortText.replace(AI_SHORT_NOTE, '')) && AI_SHORT_NOTE.endsWith('不是下單指示'), `AI 名單 (Issue 1232): no order wording beside the disclaimer, got ${shortText}`)
const shortMissing = text(render('AiListView short missing', () => <AiListView kind="short" data={{ ...aiShortDone(), status: 'missing', session_date: null, picks: [], market: null, sectors: [], missing_text: aiListMissing('short') }} />))
check(shortMissing.includes('尚無 AI 短線名單（每個交易日 08:21 開盤前產出）') && shortMissing.startsWith('AI 短線名單'), `AI 名單 (Issue 1232): no short list is its own line, got ${shortMissing}`)
check(text(render('AiListView short loading', () => <AiListView kind="short" data={undefined} loading />)).startsWith('AI 短線名單'), 'AI 名單 (Issue 1232): the short list is the default tab while loading')
const aiSection = render('AiListSection default', () => { const Section = component(AiListModule as Record<string, unknown>, 'AiListSection'); return <Section /> })
check(aiSection.includes('<h2 id="ai-list-title">AI 短線名單</h2>'), `AI 名單 (Issue 1232): the page opens on the short list, got ${aiSection.slice(0, 300)}`)
const Section = component(AiListModule as Record<string, unknown>, 'AiListSection')
const holdSection = renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}><StaticRouter location="/?list=hold"><Section /></StaticRouter></QueryClientProvider>)
check(holdSection.includes('<h2 id="ai-list-title">AI 持有名單</h2>') && /id="ai-list-tab-hold"[^>]*aria-selected="true"/.test(holdSection), `AI 名單 (Issue 1232): ?list=hold opens the hold list, got ${holdSection.slice(0, 300)}`)
check(/\.ai-list-note\s*\{[^}]*color:\s*var\(--color-text-muted\)/.test(aiCss), 'AI 名單 (Issue 1232): the new lines use tokens, no colour code')
// ---- 同族群 (Issue 1504): the program's line after the AI's sectors and before the picks, the whole line as the API writes it;
// none without an overlap; each tab reads its own list (the hold list has one, the short list none) ----
const overlapHold = render('AiListView overlap hold', () => <AiListView kind="hold" data={aiListDone({ group_overlap: aiOverlap() })} />)
const overlapLine = slice(overlapHold, '<p class="ai-list-overlap-text"', '</p>')
check(text(overlapLine) === AI_OVERLAP_TEXT && /<details class="ai-list-overlap" data-part="group-overlap"><summary>同族群 2 組，曝險重疊<\/summary><p class="ai-list-overlap-text">/.test(overlapHold) && count(overlapHold, '<details class="ai-list-overlap"') === 1, `同族群 (Issue 1504): the whole line folded under its one-line summary (first screen), got ${text(slice(overlapHold, 'ai-list-overlap', '</details>'))}`)
check(text(overlapLine).includes('紡織纖維（產業）、航運（題材）#1、#2；AI 伺服器（題材）#1、#3'), `同族群 (Issue 1504): the groups, industry or theme and ranks, got ${text(overlapLine)}`)
check(overlapHold.indexOf('data-part="sectors"') < overlapHold.indexOf('data-part="group-overlap"') && overlapHold.indexOf('data-part="group-overlap"') < overlapHold.indexOf('<ol class="ai-list-picks"'), '同族群 (Issue 1504): after the sectors line, before the picks')
check(!ORDER.test(text(slice(overlapHold, 'ai-list-overlap', '</details>'))) && !/推論/.test(text(slice(overlapHold, 'ai-list-overlap', '</details>'))), `同族群 (Issue 1504): no order wording and no inference mark (a fact of the program), got ${text(overlapLine)}`)
check(!ai.includes('ai-list-overlap') && !aiShort.includes('ai-list-overlap'), '同族群 (Issue 1504): no line without an overlap')
const overlapShort = render('AiListView overlap short', () => <AiListView kind="short" data={aiShortDone({ group_overlap: aiNoOverlap() })} />)
const overlapShortOwn = render('AiListView overlap short own', () => <AiListView kind="short" data={aiShortDone({ group_overlap: { ...aiOverlap(), items: [aiOverlap().items[1]], text: '同族群：AI 伺服器（題材）#1、#2。同族群的股票常一起漲跌，曝險重疊，不是各自獨立的機會', summary: '同族群 1 組，曝險重疊' } })} />)
check(!overlapShort.includes('ai-list-overlap') && text(slice(overlapShortOwn, '<p class="ai-list-overlap-text"', '</p>')).startsWith('同族群：AI 伺服器（題材）#1、#2。') && !overlapShortOwn.includes('紡織纖維'), `同族群 (Issue 1504): each tab its own list's line, got ${text(slice(overlapShortOwn, '<p class="ai-list-overlap-text"', '</p>'))}`)
check(/\.ai-list-overlap\s*\{[^}]*font-size:\s*var\(--text-md\)/.test(aiCss) && /\.ai-list-overlap-text\s*\{[^}]*font-size:\s*var\(--text-md\)/.test(aiCss) && !/\.ai-list-overlap[^}]*#[0-9a-f]{3}/i.test(aiCss), '同族群 (Issue 1504): the summary and the folded line are --text-md (the global p is 16px, PR 1507 review), tokens only')
// ---- 每筆風險額度 (Issue 1508): the setting row at the end of the block (folded, its summary the API's line) and each pick's lots
// beside 加入追蹤／已在追蹤, the whole line as the API writes it; none unset, none without levels; each tab reads its own list ----
const SIZING_LINE = /^(依每筆風險額度換算|每筆風險額度不足)/
const sizingLines = (markup: string) => [...markup.matchAll(/<span class="ai-list-sizing" data-part="sizing">(.*?)<\/span><\/div>/g)].map((match) => text(match[1]))
const unsetHold = render('AiListView sizing unset', () => <AiListView kind="hold" data={aiListDone()} />)
check(text(slice(unsetHold, '<details class="ai-list-risk"', '</summary>')) === AI_SIZING_UNSET && count(unsetHold, 'data-part="risk-setting"') === 1, `每筆風險額度 (Issue 1508): unset is the whole summary line, got ${text(slice(unsetHold, '<details class="ai-list-risk"', '</summary>'))}`)
check(!unsetHold.includes('data-part="sizing"') && !/張（每張風險|不足 1 張/.test(text(unsetHold)), '每筆風險額度 (Issue 1508): unset has no lots at all')
check(unsetHold.indexOf('data-part="risk-setting"') > unsetHold.indexOf('</ol>') && unsetHold.indexOf('data-part="risk-setting"') > unsetHold.indexOf('ai-list-gaps'), '每筆風險額度 (Issue 1508): the setting row is after the list, at the end of the block')
check(!slice(unsetHold, 'class="ai-list-head"', 'role="tabpanel"').includes('risk'), '每筆風險額度 (Issue 1508): not in the block head (the first screen)')
const sizedHold = render('AiListView sizing hold', () => <AiListView kind="hold" data={aiSized(aiListDone())} />)
check(text(slice(sizedHold, '<details class="ai-list-risk"', '</summary>')) === '每筆風險額度 20,000 元，依 AI 價位換算張數', `每筆風險額度 (Issue 1508): the amount in the summary, got ${text(slice(sizedHold, '<details class="ai-list-risk"', '</summary>'))}`)
check(JSON.stringify(sizingLines(sizedHold)) === JSON.stringify(['依每筆風險額度換算 1 張（每張風險 10,500 元）', '依每筆風險額度換算 4 張（每張風險 4,050 元）']), `每筆風險額度 (Issue 1508): each pick with levels has its whole line, got ${JSON.stringify(sizingLines(sizedHold))}`)
const thirdRow = slice(sizedHold, 'data-ai-rank="3"', '</ol>')
check(thirdRow.includes('價位未通過核對') && !thirdRow.includes('ai-list-sizing') && !SIZING_LINE.test(text(thirdRow)), '每筆風險額度 (Issue 1508): a pick without levels has no lots line')
const firstTrack = slice(sizedHold, 'data-ai-rank="1"', 'data-ai-rank="2"')
check(/<div class="ai-list-track"><div class="plan-add"><button[^>]*>加入追蹤<\/button><\/div><span class="ai-list-sizing" data-part="sizing">/.test(firstTrack), `每筆風險額度 (Issue 1508): the button and the line are two flex items (加入追蹤 a whole line), got ${slice(firstTrack, 'ai-list-track', '</div></div>')}`)
check(firstTrack.includes('<span class="ai-list-sizing-number">10,500</span>') && firstTrack.includes('<span class="ai-list-sizing-number">1</span>'), '每筆風險額度 (Issue 1508): the numbers mono')
const sizedTracked = render('AiListView sizing tracked', () => <AiListView kind="hold" data={aiSized(aiListDone({ picks: [aiPick(1, { open_plan_id: 9 })] }))} />)
check(/<div class="ai-list-track"><div class="plan-add"><a[^>]*>已在追蹤<\/a><\/div><span class="ai-list-sizing"/.test(sizedTracked), `每筆風險額度 (Issue 1508): 已在追蹤 stays its own item beside the line, got ${slice(sizedTracked, 'ai-list-track', '</ol>')}`)
check(count(sizedHold, AI_LIST_MARK) === 2 && count(sizedHold, 'badge-accent') === 1, '每筆風險額度 (Issue 1508): no second 「AI 推論，未經驗證」 mark (UI_COPY_SPEC §1)')
const below = render('AiListView sizing below', () => <AiListView kind="hold" data={aiSized(aiListDone(), 5000)} />)
check(sizingLines(below)[0] === '每筆風險額度不足 1 張（每張風險 10,500 元）' && !text(below).includes('0 張'), `每筆風險額度 (Issue 1508): below one lot says so, never 0 張, got ${sizingLines(below)[0]}`)
const sizedShort = render('AiListView sizing short', () => <AiListView kind="short" data={aiSized(aiShortDone())} />)
check(JSON.stringify(sizingLines(sizedShort)) === JSON.stringify(['依每筆風險額度換算 1 張（每張風險 10,500 元）']) && !slice(sizedShort, 'data-ai-rank="2"', '</ol>').includes('ai-list-sizing') && slice(sizedShort, 'data-ai-rank="2"', '</ol>').includes('3017'), `每筆風險額度 (Issue 1508): the short tab reads its own list, got ${JSON.stringify(sizingLines(sizedShort))}`)
const openRow = slice(sizedHold, '<details class="ai-list-risk"', '</details>')
check(openRow.includes(`<span>${RISK_INPUT_LABEL}</span><input class="input" type="text" inputMode="numeric"`) || /<span>每筆風險額度（元）<\/span><input[^>]*inputmode="numeric"/i.test(openRow), `每筆風險額度 (Issue 1508): the amount field (numeric), got ${openRow}`)
check(count(openRow, 'class="secondary-button"') === 2 && openRow.includes(`>${RISK_SAVE}</button>`) && openRow.includes(`>${RISK_CLEAR}</button>`) && !openRow.includes('btn-primary'), '每筆風險額度 (Issue 1508): 儲存 and 清除, neither primary')
check(text(slice(openRow, 'ai-list-risk-basis', '</p>')).endsWith(AI_SIZING_BASIS) && !openRow.includes('badge'), '每筆風險額度 (Issue 1508): how the lots are made, no other badge')
const sizingWords = [AI_SIZING_UNSET, AI_SIZING_BASIS, ...sizingLines(sizedHold), ...sizingLines(below), text(slice(sizedHold, '<details class="ai-list-risk"', '</summary>')), RISK_INPUT_LABEL, RISK_SAVE, RISK_CLEAR, RISK_INVALID, RISK_SAVE_FAILED, RISK_CLEAR_FAILED]
check(sizingWords.every((word) => !ORDER.test(word) && !/建議|下單|掛單|買進|賣出/.test(word)), `每筆風險額度 (Issue 1508): no order wording, no 建議, got ${sizingWords.filter((word) => ORDER.test(word) || /建議|下單|掛單|買進|賣出/.test(word)).join(' / ')}`)
check(/\.ai-list-sizing\s*\{[^}]*font-size:\s*var\(--text-sm\)[^}]*color:\s*var\(--color-text-muted\)/.test(aiCss) && /\.ai-list-sizing-number\s*\{[^}]*var\(--font-mono\)[^}]*tabular-nums/.test(aiCss) && !/\.ai-list-(risk|sizing|track)[^}]*#[0-9a-f]{3}/i.test(aiCss), '每筆風險額度 (Issue 1508): muted --text-sm, mono numbers, tokens only')
check(/\.ai-list-risk-error\s*\{[^}]*color:\s*var\(--color-warning\)/.test(aiCss) && fs.readFileSync(path.join(__dirname, 'AiListSection.tsx'), 'utf8').includes('<p className="ai-list-risk-error" role="status">'), '每筆風險額度 (PR 1510 review): the error is warning, its own class only (.small-note loads later and is muted)')
check(perTradeRiskFromText('20000') === 20000 && perTradeRiskFromText(' 20,000 ') === 20000 && perTradeRiskFromText('100000000') === 100000000, '每筆風險額度 (Issue 1508): a positive whole number is taken')
check(['', '0', '-1', '1.5', '20000.0', 'abc', '1e4', 'NaN', 'Infinity', '100000001', '２００００'].every((value) => perTradeRiskFromText(value) === null), '每筆風險額度 (Issue 1508): anything else is not')
// The form's 儲存／清除 (no DOM here: the flow the row runs, with a client that records the calls).
void (async () => {
  const errors: string[] = []
  const expect = (condition: boolean, message: string) => { if (!condition) errors.push(message) }
  const recorder = (fail?: unknown) => {
    const calls: string[] = []
    const client: RiskSettingClient = {
      save: async (amount) => { calls.push(`POST ${amount}`); if (fail) throw fail },
      clear: async () => { calls.push('DELETE'); if (fail) throw fail },
      refresh: async () => { calls.push('refresh') },
    }
    return { calls, client }
  }
  const saved = recorder()
  const savedState = await submitRiskSetting('save', '20000', saved.client)
  expect(saved.calls.join(',') === 'POST 20000,refresh' && savedState.draft === '' && savedState.error === '', `儲存 sends POST then reads the lists again, got ${saved.calls.join(',')}`)
  const cleared = recorder()
  const clearedState = await submitRiskSetting('clear', '', cleared.client)
  expect(cleared.calls.join(',') === 'DELETE,refresh' && clearedState.error === '', `清除 sends DELETE then reads the lists again, got ${cleared.calls.join(',')}`)
  for (const draft of ['0', '-5', '1.5', 'abc', '']) {
    const invalid = recorder()
    const state = await submitRiskSetting('save', draft, invalid.client)
    expect(invalid.calls.length === 0 && state.draft === draft && state.error === RISK_INVALID, `a draft ${JSON.stringify(draft)} is not sent, stays, with the error; got ${invalid.calls.join(',')} ${JSON.stringify(state)}`)
  }
  const refused = recorder(Object.assign(new Error('API 422'), { status: 422 }))
  const refusedState = await submitRiskSetting('save', '99999', refused.client)
  expect(refused.calls.join(',') === 'POST 99999' && refusedState.draft === '99999' && refusedState.error === RISK_INVALID, `a 422 keeps the draft with the error, no refresh; got ${refused.calls.join(',')} ${JSON.stringify(refusedState)}`)
  const down = recorder(new Error('API 500'))
  const downState = await submitRiskSetting('save', '30000', down.client)
  expect(downState.draft === '30000' && downState.error === RISK_SAVE_FAILED && !down.calls.includes('refresh'), `another failure keeps the draft, got ${JSON.stringify(downState)}`)
  if (errors.length) throw new Error(`每筆風險額度 (Issue 1508) form:\n- ${errors.join('\n- ')}`)
})()
check(ORDER.test('建議買進') && ORDER.test('下單'), 'the order pattern catches an order')

// ---- Issue 1663: the lists, hot groups and holding alert load and retry on their own ----
// Issue 1665: the header and market lines read /home/summary, the alert /home/holdings; the page never asks for /dashboard.
// A fake API answers every request at once except the two home endpoints, each of which can wait 40 s or answer 500. The
// page is rendered on the server (no DOM here): a first render registers its queries, each runs against the fake API, and
// the page is rendered again from the cache after the others settled (2 s at most). The lists must read by then; the alert
// says 待確認 with a retry.
const HOME_BUDGET_MS = 2000
const homeSummary: HomeSummary = {
  as_of: '2026-11-27', mode: 'official', scan_scope: 'official', scan_scope_label: '官方標的範圍',
  market: { instruments: 1900, bars: 1900, groups: 40, source: 'twse', source_label: 'TWSE／TPEx 官方資料' },
  data_quality: { latest_run: 'success', latest_run_source: 'twse', latest_run_date: '2026-11-27', latest_run_records: 1900, data_as_of: '2026-11-27', error: null, updated_at: null },
  market_overview: overviewBoth(),
}
type Answer = 'delay' | 'error' | 'ok'
type HomeScenario = { summary: Answer; holdings: Answer; holdingActions?: ActionSummary[]; failing?: readonly string[] }
const HOME_QUERIES: Record<string, 'summary' | 'holdings'> = { 'home-summary': 'summary', 'home-holdings': 'holdings' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
async function homeUnder(scenario: HomeScenario, locations: readonly string[]): Promise<{ pages: string[]; elapsed: number; requested: string[] }> {
  // main.tsx's staleTime and one retry. Each server render is a fresh mount, and a mount refetches a failed query (it would
  // read 載入中 again); retryOnMount: false shows what the mounted page shows once the request failed.
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1, retryDelay: 300, retryOnMount: false } } })
  const markup = (location: string) => renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}><TodayPageView /></StaticRouter></QueryClientProvider>)
  for (const location of locations) markup(location)
  const requested: string[] = []
  const timers: Array<ReturnType<typeof setTimeout>> = []
  const realFetch = globalThis.fetch
  globalThis.fetch = ((input: RequestInfo | URL) => {
    const url = String(input)
    requested.push(url)
    for (const [part, key, body] of [['/home/summary', 'summary', homeSummary], ['/home/holdings', 'holdings', { as_of: '2026-11-27', holding_actions: scenario.holdingActions ?? [] }]] as const) {
      if (!url.includes(part)) continue
      if (scenario[key] === 'error') return Promise.resolve(json({ detail: 'boom' }, 500))
      if (scenario[key] === 'delay') return new Promise<Response>((resolve) => {
        const timer = setTimeout(() => resolve(json(body)), 40_000)
        ;(timer as unknown as { unref?: () => void }).unref?.()
        timers.push(timer)
      })
      return Promise.resolve(json(body))
    }
    if (scenario.failing?.some((part) => url.includes(part))) return Promise.resolve(json({ detail: 'boom' }, 500))
    if (url.includes('/ai-list')) return Promise.resolve(json(url.includes('kind=hold') ? aiListDone() : aiShortDone()))
    if (url.includes('/candidates')) return Promise.resolve(json(listResponse()))
    if (url.includes('/theme')) return Promise.resolve(json(industryBoard()))
    return Promise.resolve(json({ detail: 'not in the fake API' }, 404))
  }) as typeof fetch
  const started = Date.now()
  try {
    const others = client.getQueryCache().getAll().filter((query) => (query.options as { enabled?: unknown }).enabled !== false).map((query) => {
      const run = client.prefetchQuery({ queryKey: query.queryKey, queryFn: query.options.queryFn })
      const home = HOME_QUERIES[String(query.queryKey[0])]
      return home && scenario[home] === 'delay' ? null : run
    })
    let budget: ReturnType<typeof setTimeout> | undefined
    await Promise.race([Promise.all(others), new Promise((resolve) => { budget = setTimeout(resolve, HOME_BUDGET_MS) })])
    clearTimeout(budget)
    const elapsed = Date.now() - started
    return { pages: locations.map(markup), elapsed, requested }
  } finally {
    globalThis.fetch = realFetch
    timers.forEach(clearTimeout)
    client.clear()
  }
}
const TodayPageView = AppModule.TodayPage as () => ReactElement
// Driven (and awaited) by scripts/ci-test.cjs: its fake fetch runs for seconds, so no later suite may swap fetch meanwhile.
export async function runHomeLoadingChecks(): Promise<number> {
  let count = 0
  const errors: string[] = []
  const expect = (condition: boolean, message: string) => { count++; if (!condition) errors.push(message) }
  for (const dashboard of ['delay', 'error'] as const) {
    const label = dashboard === 'delay' ? '首頁兩個端點延遲 40 秒' : '首頁兩個端點回 500'
    const { pages: [short, hold], elapsed, requested } = await homeUnder({ summary: dashboard, holdings: dashboard }, ['/', '/?list=hold'])
    expect(requested.some((url) => url.includes('/home/summary')) && requested.some((url) => url.includes('/home/holdings')), `${label}: the page asks for /home/summary and /home/holdings: ${JSON.stringify(requested)}`)
    expect(!requested.some((url) => url.includes('/dashboard')), `${label}: 首頁不再請求 /dashboard (Issue 1665): ${JSON.stringify(requested)}`)
    expect(elapsed < HOME_BUDGET_MS, `${label}: the lists settled in ${elapsed} ms, over ${HOME_BUDGET_MS} ms`)
    // The short list reads: title, its date, its picks; the 短線／持有 tabs switch to the hold list with its own date.
    expect(short.includes('<h2 id="ai-list-title">AI 短線名單</h2>') && short.includes('data-ai-rank="1"'), `${label}: 名單在 2 秒內可讀（短線）: ${text(short).slice(0, 300)}`)
    expect(text(short).includes('2026/11/27 開盤前產出'), `${label}: 名單的資料日期照常顯示: ${text(slice(short, 'class="ai-list-head"', '</div>'))}`)
    expect(short.includes('aria-label="AI 名單份別"') && text(slice(short, 'aria-label="AI 名單份別"', '</div>')).includes('持有'), `${label}: 名單可切換短線／持有`)
    expect(hold.includes('<h2 id="ai-list-title">AI 持有名單</h2>') && hold.includes('data-ai-rank="1"') && text(hold).includes('2026/11/27 開盤前產出'), `${label}: 切到持有，名單與日期可讀: ${text(hold).slice(0, 300)}`)
    // The rule list (folded) and the hot groups read too.
    expect(short.includes('data-candidate-rank="1"') && short.includes('class="hot-group-list"'), `${label}: 規則名單與熱門族群不等首頁的兩個端點`)
    // The alert says 待確認 (not nothing, which reads as 「沒有警示」) with its own retry.
    const alert = slice(short, 'data-holding-alert=', '</div>')
    // Failed: 待確認 with a retry. Still loading: 待確認 without one (a refetch joins the request in flight, so it would do nothing).
    const retry = alert.includes('class="btn btn-secondary btn-sm retry-button"') && text(alert).includes('重試')
    expect(text(alert).includes('持倉風險待確認') && (dashboard === 'error' ? retry : !retry), `${label}: 警示區標「待確認」${dashboard === 'error' ? '並可重試' : '，載入中不放重試'}: ${text(alert)}`)
    expect(text(alert).includes(dashboard === 'delay' ? '資料載入中' : '資料暫時無法載入'), `${label}: 待確認的原因: ${text(alert)}`)
    expect(short.indexOf('data-holding-alert=') < short.indexOf('id="ai-list-title"'), `${label}: 警示列仍在名單之前`)
    expect(!text(short).includes('持倉風險 0 檔'), `${label}: 沒有拿到警示時不寫成沒有警示`)
  }
  // Each block failing alone: its own message and retry, the other two and the alert as usual.
  {
    const { pages: [page], requested } = await homeUnder({ summary: 'ok', holdings: 'ok', failing: ['/ai-list', '/candidates', '/theme'] }, ['/'])
    expect(!requested.some((url) => url.includes('/dashboard')), `兩個端點成功：首頁不請求 /dashboard: ${JSON.stringify(requested)}`)
    const aiBlock = slice(page, 'data-ai-list-state=', '</section>')
    expect(text(aiBlock).includes(AI_LIST_ERROR) && aiBlock.includes('aria-label="重試載入 AI 名單"'), `AI 名單失敗：自己的重試: ${text(aiBlock).slice(0, 200)}`)
    const ruleBlock = slice(page, 'id="candidates-title"', '</section>')
    expect(ruleBlock.includes('aria-label="重試載入規則名單"'), `規則名單失敗：自己的重試: ${text(ruleBlock).slice(0, 200)}`)
    const hotBlock = slice(page, 'id="hot-groups-title"', '</section>')
    expect(hotBlock.includes('aria-label="重試載入熱門族群"'), `熱門族群失敗：自己的重試: ${text(hotBlock).slice(0, 200)}`)
    expect(!page.includes('data-holding-alert=') && page.includes('class="market-summary"'), '兩個端點成功、沒有持倉風險：不畫待確認列，大盤摘要照常')
    expect(text(page).includes('1,900 檔標的 · 1,900 筆日行情') && !text(page).includes('筆行動摘要'), `資料說明讀 /home/summary 的標的與日行情，不再寫行動摘要筆數: ${text(slice(page, 'class="data-explanation"', '</details>'))}`)
  }
  {
    const { pages: [page] } = await homeUnder({ summary: 'error', holdings: 'ok', failing: [] }, ['/'])
    expect(page.includes('class="hot-group-list"') && page.includes('data-ai-rank="1"'), '摘要失敗時名單與熱門族群照常')
    expect(text(page).includes('資料截至 未提供'), `摘要失敗：頁首資料列寫未提供: ${text(slice(page, 'class="home-dataline-text"', '</span>'))}`)
    expect(!page.includes('data-holding-alert='), '摘要失敗、持倉端點成功且沒有風險：持倉風險不畫待確認列')
  }
  // Each endpoint alone slow: the other's blocks read; the alert waits on /home/holdings alone.
  {
    const { pages: [page] } = await homeUnder({ summary: 'ok', holdings: 'delay', failing: [] }, ['/'])
    expect(text(slice(page, 'data-holding-alert=', '</div>')).includes('持倉風險待確認') && page.includes('class="market-summary"') && text(page).includes('TWSE／TPEx 官方資料'), `持倉端點延遲：警示待確認，頁首與大盤摘要照常: ${text(page).slice(0, 300)}`)
  }
  {
    const { pages: [page] } = await homeUnder({ summary: 'delay', holdings: 'ok', holdingActions: riskActions(), failing: [] }, ['/'])
    expect(!page.includes('data-holding-alert=') && text(page).includes('持倉風險 ') && text(page).includes('2330 台積電') && text(page).includes('資料截至 載入中'), `摘要端點延遲：持倉風險照常顯示，頁首載入中: ${text(page).slice(0, 300)}`)
  }
  if (errors.length) throw new Error(`Issue 1663 home loading, ${errors.length} failed (the runner prints the first lines):\n- ${errors.join('\n- ')}`)
  return count
}

// The alert's own state (Issue 1663): pending reads 待確認 with a retry that calls back; data shows the usual alert or nothing.
{
  const HoldingAlertState = component(TodayModule, 'HoldingAlertState')
  let retried = 0
  const onRetry = () => { retried++ }
  const pending = render('HoldingAlertState loading', () => <HoldingAlertState actions={undefined} loading error={null} onRetry={onRetry} />)
  check(text(pending).includes('持倉風險待確認：資料載入中…') && pending.includes('data-holding-alert="loading"') && pending.includes('href="/watch"') && !text(pending).includes('重試'), `持倉風險載入中：待確認，不放重試: ${text(pending)}`)
  const failed = render('HoldingAlertState error', () => <HoldingAlertState actions={undefined} loading={false} error={new Error('API 500')} onRetry={onRetry} />)
  check(text(failed).includes('持倉風險待確認：資料暫時無法載入') && failed.includes('data-holding-alert="error"') && text(failed).includes('重試'), `持倉風險失敗：待確認並可重試: ${text(failed)}`)
  check(render('HoldingAlertState none', () => <HoldingAlertState actions={[]} loading={false} error={null} onRetry={onRetry} />) === '', '拿到資料、沒有風險：不畫提示列')
  check(text(render('HoldingAlertState risk', () => <HoldingAlertState actions={riskActions()} loading={false} error={null} onRetry={onRetry} />)).startsWith('持倉風險 '), '拿到資料、有風險：照舊的提示列')
  // The retry button calls the page's refetch.
  const findRetry = (node: unknown): (() => void) | null => {
    if (!node || typeof node !== 'object') return null
    if (Array.isArray(node)) { for (const child of node) { const found = findRetry(child); if (found) return found } return null }
    const props = (node as { props?: Record<string, unknown> }).props
    if (!props) return null
    if (typeof props.onRetry === 'function') return props.onRetry as () => void
    return findRetry(props.children)
  }
  findRetry(HoldingAlertState({ actions: undefined, loading: false, error: new Error('x'), onRetry }))?.()
  check(retried === 1, `重試按鈕呼叫重新取得: ${retried}`)
}

if (failures.length) throw new Error(`${failures.length} of ${checks} today checks failed:\n- ${failures.join('\n- ')}`)
