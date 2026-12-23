import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import * as AppModule from '../App'
import { PerfPage, PerfView, regressNotes, regressRows, rollupRows } from './PerfPage'
import type { PerfRegressRow, PerfRollupRow, SystemPerf } from '../types'

// 效能 (/system/perf, Issue 1668; docs/ops/PERF_TIMING.md 效能趨勢, UI_COPY_SPEC 系統頁「效能」): the numbers only, the
// healthcheck left out, the schedule's times in their own table, 樣本不足 instead of a P95, the version and check verdicts.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/\s+/g, ' ')

function render(element: ReactElement, client = new QueryClient()): string {
  return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location="/system/perf">{element}</StaticRouter></QueryClientProvider>)
}

const row = (over: Partial<PerfRollupRow>): PerfRollupRow => ({
  day: '2026-12-19',
  version: 'v1.2.126',
  method: 'GET',
  route: '/api/stocks',
  overlap: 'normal',
  samples: 40,
  ok: 40,
  errors: 0,
  cancelled: 0,
  cache_known: 40,
  cache_hits: 31,
  total_median_ms: 812.4,
  total_p95_ms: 1430.5,
  ttfb_median_ms: 800,
  sql_count_median: 4,
  insufficient: false,
  ...over,
})

const perf: SystemPerf = {
  days: 14,
  min_samples: 30,
  rule: { ratio: 1.2, min_delta_ms: 50, min_extra_errors: 1, statistics: ['p95', 'median'] },
  rows: [
    row({}),
    row({ route: '/api/health', samples: 8640, ok: 8640 }),
    row({ route: '/api/home/summary', samples: 12, ok: 12, total_p95_ms: null, insufficient: true, cache_known: 0, cache_hits: 0 }),
    row({ overlap: 'daily', samples: 3, ok: 3, total_p95_ms: null, insufficient: true }),
    row({ overlap: 'news', route: '/api/ai-list', samples: 2, ok: 2, total_p95_ms: null, insufficient: true }),
  ],
  versions: {
    current: 'v1.2.126',
    previous: 'v1.2.125',
    routes: [
      { method: 'GET', route: '/api/stocks', previous: { ok: 35, p95: 1100, median: 980.2, errors: 0, samples: 36 }, current: { ok: 40, p95: 1430.5, median: 1102.7, errors: 2, samples: 42 }, verdict: 'regressed', reasons: ['p95'] },
      { method: 'GET', route: '/api/home/summary', previous: null, current: { ok: 12, p95: null, errors: 0 }, verdict: 'insufficient', reasons: [] },
      { method: 'GET', route: '/api/health', previous: { ok: 99, p95: 3, errors: 0 }, current: { ok: 99, p95: 3, errors: 0 }, verdict: 'ok', reasons: [] },
    ],
  },
  regress: [{
    baseline: 'v1.2.125@c1084a504082',
    candidate: 'v1.2.126@0123456789ab',
    finished_at: '2026-12-20T02:00:00+00:00',
    verdict: 'ok',
    data_date: '2026-12-19',
    pages: [
      { overlap: 'no', visit: 'first', page: 'home', baseline: { ok: 30, p95: 603, median: 350.7, errors: 0 }, candidate: { ok: 30, p95: 610.2, median: 349.6, errors: 0 }, verdict: 'ok', reasons: [] },
      { overlap: 'no', visit: 'revisit', page: 'stocks', baseline: { ok: 30, p95: 13.6, errors: 0 }, candidate: { ok: 30, p95: 14, errors: 0 }, verdict: 'ok', reasons: [] },
    ],
    requests: [],
  }],
}

// ---- which rows go where ----
check(rollupRows(perf, false).map((r) => r.route).join() === '/api/stocks,/api/home/summary', `一般時段不含 /api/health 與排程時段: ${rollupRows(perf, false).map((r) => r.route).join()}`)
check(rollupRows(perf, true).map((r) => r.overlap).join() === 'daily,news', '排程時段的表只有 daily 與新聞')
check(regressRows(perf.regress[0]).length === 2, '退化檢查的列：頁面在前，只有退化的請求')

// ---- the page ----
const html = render(<PerfView perf={perf} />)
const shown = text(html)
for (const title of ['版本比較', '頁面可讀時間', 'API 端點', '排程時段']) check(shown.includes(title), `有「${title}」一區`)
check(!shown.includes('/api/health'), '健康檢查不列')
check(shown.includes('v1.2.126 對 v1.2.125'), '版本比較寫出新版對前一版')
check(shown.includes('GET /api/stocks') && shown.includes('1,100.0') && shown.includes('1,430.5'), `版本比較列出兩邊的 P95: ${shown}`)
check(shown.includes('36／0') && shown.includes('42／2'), '版本比較列出兩邊的樣本與錯誤數')
// #1726: a regression needs the median and the P95 to cross, so both tables show both sides' medians
check(shown.includes('980.2') && shown.includes('1,102.7'), `版本比較列出兩邊的中位數: ${shown}`)
check(shown.includes('350.7') && shown.includes('349.6'), `退化檢查列出兩邊的中位數: ${shown}`)
check(['前一版中位數 ms', '新版中位數 ms', '前一版 P95 ms', '新版 P95 ms'].every((header) => shown.includes(header)), '兩張表都有中位數與 P95 欄')
// the cells in header order: previous then new median, previous then new P95 (a swap would still pass the checks above)
check(shown.includes('GET /api/stocks 980.2 1,102.7 1,100.0 1,430.5'), `版本比較的儲存格依序是前一版、新版中位數，再前一版、新版 P95: ${shown}`)
check(shown.includes('首頁 首次 350.7 349.6 603.0 610.2'), `退化檢查的儲存格依序是前一版、新版中位數，再前一版、新版 P95: ${shown}`)
check(shown.includes('退化') && shown.includes('樣本不足') && shown.includes('通過'), '結論用退化、樣本不足、通過')
check(html.includes('badge badge-error'), '退化是 error 色的 badge')
check(shown.includes('首頁') && shown.includes('個股目錄') && shown.includes('首次') && shown.includes('回訪'), '頁面可讀時間寫頁面名與造訪')
check(shown.includes('資料 2026/12/19') && shown.includes('2026/12/19 v1.2.126'), '日期寫 YYYY/MM/DD（UI_COPY_SPEC §1）')
check(shown.includes('daily 排程') && shown.includes('新聞排程'), '排程時段寫時段名')
check(shown.includes('31/40'), '快取命中寫命中數／有快取欄的樣本數')
// #1813: the three visits in Chinese; a file without parallel rows is unchanged; an unknown visit shows as it is
const parallelRow = { overlap: 'no', visit: 'parallel' as const, page: 'home', baseline: { ok: 30, p95: 668.1, median: 540.3, errors: 0 }, candidate: { ok: 30, p95: 671.4, median: 538.9, errors: 0 }, verdict: 'ok' as const, reasons: [] }
const withParallel = text(render(<PerfView perf={{ ...perf, regress: [{ ...perf.regress[0], pages: [...perf.regress[0].pages, parallelRow] }] }} />))
check(withParallel.includes('首頁 首次 350.7') && withParallel.includes('個股目錄 回訪') && withParallel.includes('首頁 同時載入 540.3 538.9 668.1 671.4'), `造訪寫首次、回訪、同時載入: ${withParallel}`)
check(!withParallel.includes('parallel'), `不顯示英文 parallel: ${withParallel}`)
check(!/。/.test(withParallel), `有同時載入的列時頁面也不放說明文字: ${withParallel}`)
check(!shown.includes('同時載入') && shown.includes('首頁 首次') && shown.includes('個股目錄 回訪'), `沒有 parallel 列的舊檔照常顯示: ${shown}`)
const unknownVisit = { ...parallelRow, visit: 'prefetch' } as unknown as PerfRegressRow
const withUnknown = text(render(<PerfView perf={{ ...perf, regress: [{ ...perf.regress[0], pages: [unknownVisit] }] }} />))
check(withUnknown.includes('首頁 prefetch 540.3'), `沒見過的造訪顯示原文: ${withUnknown}`)
// #1813: the market page has its navigation name; an unknown page shows as it is
const withMarket = text(render(<PerfView perf={{ ...perf, regress: [{ ...perf.regress[0], pages: [{ ...parallelRow, visit: 'first', page: 'market' }, { ...parallelRow, page: 'themes' }] }] }} />))
check(withMarket.includes('大盤 首次 540.3') && !withMarket.includes('market'), `market 頁寫大盤: ${withMarket}`)
check(withMarket.includes('themes 同時載入 540.3'), `沒見過的頁面顯示原文: ${withMarket}`)
// no explanation sentences on the page (PRODUCT_SPEC 頁面原則): every text is a title, a header, a value or a badge
check(!/。/.test(shown), `頁面不放說明文字（沒有句號）: ${shown}`)

// ---- how the check measured (#1699): only the exceptions, nothing for files before it ----
const old = perf.regress[0]
check(regressNotes(old).length === 0 && !shown.includes('先後量') && !shown.includes('等負載'), '舊檔（沒有量法與負載欄位）不顯示註記')
check(regressNotes({ ...old, order_mode: 'interleaved', load_waited_s: 0 }).length === 0, '交錯量且沒等過時不顯示註記')
const sequential = { ...old, order_mode: 'sequential' as const, order_reason: 'migration' as const, load_waited_s: 90 }
check(regressNotes(sequential).join() === '先後量（有 migration）,等負載 2 分', `先後量與等過負載時寫註記: ${regressNotes(sequential).join()}`)
check(regressNotes({ ...old, order_mode: 'sequential', order_reason: 'head_unknown' }).join() === '先後量', '讀不到 migration 版本的先後量只寫「先後量」')
check(regressNotes({ ...old, load_waited_s: 10 }).join() === '等負載 1 分', '等不到一分鐘也寫 1 分')
const noted = text(render(<PerfView perf={{ ...perf, regress: [{ ...old, order_mode: 'sequential', order_reason: 'migration', load_waited_s: 600 }] }} />))
check(noted.includes('先後量（有 migration）') && noted.includes('等負載 10 分'), `卡頭寫出註記: ${noted}`)

const empty: SystemPerf = { ...perf, rows: [], versions: { current: null, previous: null, routes: [] }, regress: [] }
const emptyText = text(render(<PerfView perf={empty} />))
for (const title of ['尚無前一版可比', '尚無退化檢查紀錄', '尚無計時紀錄', '尚無排程時段的紀錄']) check(emptyText.includes(title), `沒有資料時寫「${title}」`)

// ---- route and loading ----
const routes = (AppModule as Record<string, unknown>).APP_ROUTES as ReadonlyArray<{ path: string; element: ReactElement }>
const route = routes.find((item) => item.path === '/system/perf')
check(Boolean(route && route.element.type === PerfPage), '/system/perf 的 Route 是 PerfPage')
const loading = text(render(<PerfPage />))
check(loading.includes('效能') && loading.includes('資料載入中'), `載入中先畫標題與骨架: ${loading}`)
const cached = new QueryClient()
cached.setQueryData(['system-perf'], perf)
check(text(render(<PerfPage />, cached)).includes('版本比較'), '有資料時畫四區')

if (failures.length) throw new Error(`${failures.length} of ${checks} perf page checks failed:\n- ${failures.join('\n- ')}`)
