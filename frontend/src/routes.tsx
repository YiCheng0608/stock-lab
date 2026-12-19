import { Skeleton } from './components/ui'
import { WhenVisible, deferredComponent } from './components/Deferred'
import { useMinWidth } from './components/useMinWidth'
import { chartLayout } from './stock/stockBars'
import type { AiListPick, CandidateItem, MainstreamItem } from './types'

// Scripts loaded per route and per chart (Issue 1666; docs/spec/api_cache.md 前端). The home page's script holds neither
// the stock page nor ECharts: /market and /stocks/:exchange/:symbol load their page when opened, and the home lists'
// K-line card loads its code and its bars once its place is on screen.

const pageFallback = <div className="page"><Skeleton lines={4} /></div>

export const MarketRoute = deferredComponent(() => import('./market/MarketPage').then((module) => module.MarketPage), pageFallback, '大盤頁')
export const StockRoute = deferredComponent(() => import('./stock/StockPage').then((module) => module.StockPage), pageFallback, '個股頁')

export const CHART_PLACEHOLDER_LABEL = '走勢圖載入中…'

// Where a chart card will be: the height of the chart it stands for (StockBarsChart's chartLayout), so the list does not
// jump when the chart arrives.
export function ChartPlaceholder() {
  const narrow = !useMinWidth(641)
  return <Skeleton height={chartLayout(narrow ? 220 : 320).height} label={CHART_PLACEHOLDER_LABEL} className="chart-skeleton" />
}

const chartFallback = <ChartPlaceholder />
const CandidateChart = deferredComponent(() => import('./today/CandidateChart').then((module) => module.CandidateChart), chartFallback, '走勢圖')
const AiPickChart = deferredComponent(() => import('./today/CandidateChart').then((module) => module.AiPickChart), chartFallback, '走勢圖')
const MainstreamChart = deferredComponent(() => import('./candidates/MainstreamChart').then((module) => module.MainstreamChart), chartFallback, '走勢圖')

export type DeferredChartProps =
  | { kind: 'candidate'; item: CandidateItem }
  | { kind: 'mainstream'; item: Pick<MainstreamItem, 'instrument'> }
  | { kind: 'ai'; pick: AiListPick }

// The home lists' K-line card (today/CandidateChart, candidates/MainstreamChart), drawn once its place is on screen.
export function DeferredChart(props: DeferredChartProps) {
  const chart = props.kind === 'candidate'
    ? <CandidateChart item={props.item} />
    : props.kind === 'mainstream'
      ? <MainstreamChart item={props.item} />
      : <AiPickChart pick={props.pick} />
  return <WhenVisible placeholder={chartFallback}>{chart}</WhenVisible>
}

// Loads every deferred script now (the tests, before a server render of a route).
export function preloadRoutes() {
  return Promise.all([MarketRoute.preload(), StockRoute.preload(), CandidateChart.preload(), AiPickChart.preload(), MainstreamChart.preload()])
}
