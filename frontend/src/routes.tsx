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

// The height of the chart a placeholder stands for (StockBarsChart's chartLayout), so the list does not jump when the
// chart arrives.
function useChartHeight(): number {
  const narrow = !useMinWidth(641)
  return chartLayout(narrow ? 220 : 320).height
}

// While its code loads (the chart is on screen): the chart skeleton, marked busy.
export function ChartPlaceholder() {
  return <Skeleton height={useChartHeight()} label={CHART_PLACEHOLDER_LABEL} className="chart-skeleton" />
}

// Before its place comes on screen: an empty card of the same height, not marked busy — nothing is loading yet, and a
// page whose chart sits below the fold is ready (verify's screenshot waits for no skeleton and no aria-busy).
export function ChartSlot() {
  return <div className="card chart-slot" style={{ height: useChartHeight() }} aria-hidden="true" />
}

const chartFallback = <ChartPlaceholder />
const chartSlot = <ChartSlot />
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
  return <WhenVisible placeholder={chartSlot}>{chart}</WhenVisible>
}

// Loads every deferred script now (the tests, before a server render of a route).
export function preloadRoutes() {
  return Promise.all([MarketRoute.preload(), StockRoute.preload(), CandidateChart.preload(), AiPickChart.preload(), MainstreamChart.preload()])
}
