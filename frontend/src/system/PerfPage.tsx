import { useQuery } from '@tanstack/react-query'

import { getSystemPerf } from '../api'
import { Badge, type BadgeTone, Card, DataTable, EmptyState, RetryButton, Skeleton, type Column } from '../components/ui'
import type { PerfRegressResult, PerfRegressRow, PerfRollupRow, PerfSide, PerfVerdict, PerfVersionRoute, SystemPerf } from '../types'
import { formatDay } from '../dates'
import { formatTableNumber } from '../units'
import './perf.css'

// 效能 (/system/perf, Issue 1668): the numbers only (PRODUCT_SPEC 頁面原則), no explanation text. Rules, fields and the
// pre-deploy check: docs/ops/PERF_TIMING.md 效能趨勢; copy: docs/UI_COPY_SPEC.md 系統頁「效能」.

// The healthcheck hits /api/health every 10 seconds: the most samples, no page behind it.
export const HIDDEN_ROUTES: ReadonlySet<string> = new Set(['/api/health'])

export const VERDICT_TEXT: Record<PerfVerdict, string> = { ok: '通過', regressed: '退化', insufficient: '樣本不足' }
const VERDICT_TONE: Record<PerfVerdict, BadgeTone> = { ok: 'success', regressed: 'error', insufficient: 'default' }
export const OVERLAP_TEXT: Record<string, string> = { normal: '一般', daily: 'daily 排程', news: '新聞排程' }
const VISIT_TEXT: Record<string, string> = { first: '首次', revisit: '回訪', parallel: '同時載入' }
export const PAGE_TEXT: Record<string, string> = { home: '首頁', market: '大盤', stocks: '個股目錄' }

export function VerdictBadge({ verdict }: { verdict: PerfVerdict | null | undefined }) {
  if (!verdict) return null
  return <Badge tone={VERDICT_TONE[verdict]} className="badge-compact">{VERDICT_TEXT[verdict]}</Badge>
}

export const ms = (value: number | null | undefined) => formatTableNumber(value, 1)

function p95Cell(row: { total_p95_ms: number | null; insufficient: boolean }) {
  return row.insufficient ? <VerdictBadge verdict="insufficient" /> : ms(row.total_p95_ms)
}

// The rows of one table: the overlap's (normal, or the two schedule ones), the healthcheck left out.
export function rollupRows(perf: SystemPerf, scheduled: boolean): PerfRollupRow[] {
  return perf.rows.filter((row) => !HIDDEN_ROUTES.has(row.route) && (row.overlap !== 'normal') === scheduled)
}

const endpoint = (row: { method: string; route: string }) => `${row.method} ${row.route}`
const sideCounts = (side: PerfSide | null) => (side ? `${formatTableNumber(side.samples ?? side.ok, 0)}／${formatTableNumber(side.errors, 0)}` : '')

const ROLLUP_COLUMNS: ReadonlyArray<Column<PerfRollupRow>> = [
  { key: 'day', header: '日期', cell: (row) => formatDay(row.day) },
  { key: 'version', header: '版本', wideOnly: true, cell: (row) => row.version },
  { key: 'route', header: '端點', wrap: true, cell: endpoint },
  { key: 'samples', header: '樣本', num: true, cell: (row) => formatTableNumber(row.samples, 0) },
  { key: 'median', header: '中位數 ms', num: true, cell: (row) => ms(row.total_median_ms) },
  { key: 'p95', header: 'P95 ms', num: true, cell: p95Cell },
  { key: 'errors', header: '錯誤', num: true, wideOnly: true, cell: (row) => formatTableNumber(row.errors, 0) },
  { key: 'cache', header: '快取命中', num: true, wideOnly: true, cell: (row) => (row.cache_known ? `${row.cache_hits}/${row.cache_known}` : '') },
]

const SCHEDULED_COLUMNS: ReadonlyArray<Column<PerfRollupRow>> = [
  ROLLUP_COLUMNS[0],
  { key: 'overlap', header: '時段', cell: (row) => OVERLAP_TEXT[row.overlap] ?? row.overlap },
  ...ROLLUP_COLUMNS.slice(1),
]

const VERSION_COLUMNS: ReadonlyArray<Column<PerfVersionRoute>> = [
  { key: 'route', header: '端點', wrap: true, cell: endpoint },
  // #1726: a regression needs the median and the P95 to cross, so both are shown.
  { key: 'previousMedian', header: '前一版中位數 ms', num: true, cell: (row) => ms(row.previous?.median) },
  { key: 'currentMedian', header: '新版中位數 ms', num: true, cell: (row) => ms(row.current?.median) },
  { key: 'previous', header: '前一版 P95 ms', num: true, cell: (row) => ms(row.previous?.p95) },
  { key: 'current', header: '新版 P95 ms', num: true, cell: (row) => ms(row.current?.p95) },
  // Errors are judged as counts, so both sides' samples and errors are shown (#1668 review 7879326291).
  { key: 'previousSamples', header: '前一版樣本／錯誤', num: true, wideOnly: true, cell: (row) => sideCounts(row.previous) },
  { key: 'currentSamples', header: '新版樣本／錯誤', num: true, wideOnly: true, cell: (row) => sideCounts(row.current) },
  { key: 'verdict', header: '結論', cell: (row) => <VerdictBadge verdict={row.verdict} /> },
]

const regressName = (row: PerfRegressRow) => (row.page ? PAGE_TEXT[row.page] ?? row.page : row.name ?? '')

const REGRESS_COLUMNS: ReadonlyArray<Column<PerfRegressRow>> = [
  { key: 'name', header: '頁面', cell: regressName },
  { key: 'visit', header: '造訪', cell: (row) => VISIT_TEXT[row.visit] ?? row.visit },
  { key: 'baselineMedian', header: '前一版中位數 ms', num: true, cell: (row) => ms(row.baseline?.median) },
  { key: 'candidateMedian', header: '新版中位數 ms', num: true, cell: (row) => ms(row.candidate?.median) },
  { key: 'baseline', header: '前一版 P95 ms', num: true, cell: (row) => ms(row.baseline?.p95) },
  { key: 'candidate', header: '新版 P95 ms', num: true, cell: (row) => ms(row.candidate?.p95) },
  { key: 'verdict', header: '結論', cell: (row) => <VerdictBadge verdict={row.verdict} /> },
]

// Pages first (the readable time), then the requests the check found regressed.
export function regressRows(result: PerfRegressResult): PerfRegressRow[] {
  return [...result.pages, ...result.requests]
}

// How the check measured (#1699): only the exceptions are shown; files before it have neither field.
export function regressNotes(result: PerfRegressResult): string[] {
  const notes: string[] = []
  if (result.order_mode === 'sequential') notes.push(result.order_reason === 'migration' ? '先後量（有 migration）' : '先後量')
  if (result.load_waited_s && result.load_waited_s > 0) notes.push(`等負載 ${Math.max(1, Math.round(result.load_waited_s / 60))} 分`)
  return notes
}

function RegressCard({ result }: { result: PerfRegressResult }) {
  const title = `${result.candidate ?? '—'} 對 ${result.baseline ?? '—'}`
  return (
    <div>
      <div className="card-head perf-regress-head"><strong>{title}</strong><span>{result.data_date && <span className="muted">資料 {formatDay(result.data_date)}</span>}{regressNotes(result).map((note) => <span key={note} className="muted">{note}</span>)}<VerdictBadge verdict={result.verdict} /></span></div>
      <DataTable columns={REGRESS_COLUMNS} rows={regressRows(result)} rowKey={(row, index) => `${row.page ?? row.name}-${row.visit}-${index}`} />
    </div>
  )
}

export function PerfView({ perf }: { perf: SystemPerf }) {
  const normal = rollupRows(perf, false)
  const scheduled = rollupRows(perf, true)
  const versions = perf.versions.routes.filter((row) => !HIDDEN_ROUTES.has(row.route))
  return (
    <>
      <Card className="perf-versions" title="版本比較" aside={perf.versions.previous ? <span className="muted">{perf.versions.current} 對 {perf.versions.previous}</span> : undefined}>
        {versions.length ? <DataTable columns={VERSION_COLUMNS} rows={versions} rowKey={(row) => endpoint(row)} /> : <EmptyState title="尚無前一版可比" />}
      </Card>
      <Card title="頁面可讀時間">
        {perf.regress.length ? <div className="perf-regress-list">{perf.regress.map((result, index) => <RegressCard key={`${result.candidate}-${index}`} result={result} />)}</div> : <EmptyState title="尚無退化檢查紀錄" />}
      </Card>
      <Card title="API 端點">
        {normal.length ? <DataTable columns={ROLLUP_COLUMNS} rows={normal} rowKey={(row) => `${row.day}-${row.version}-${endpoint(row)}`} /> : <EmptyState title="尚無計時紀錄" />}
      </Card>
      <Card title="排程時段">
        {scheduled.length ? <DataTable columns={SCHEDULED_COLUMNS} rows={scheduled} rowKey={(row) => `${row.day}-${row.overlap}-${row.version}-${endpoint(row)}`} /> : <EmptyState title="尚無排程時段的紀錄" />}
      </Card>
    </>
  )
}

export function PerfPage() {
  const perf = useQuery({ queryKey: ['system-perf'], queryFn: ({ signal }) => getSystemPerf({ signal }) })
  return (
    <div className="page system-perf-page">
      <section className="page-title">
        <div className="eyebrow">系統</div>
        <h1>效能</h1>
      </section>
      {perf.isLoading ? <Skeleton lines={6} /> : perf.error || !perf.data ? (
        <div className="error-box"><div>資料暫時無法載入。 <RetryButton onRetry={() => void perf.refetch()} label="重試載入這頁的資料" /></div></div>
      ) : <PerfView perf={perf.data} />}
    </div>
  )
}
