import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { getNews, getStock, getStockBars } from '../api'
import {
  ActionDetailPanel,
  BarTable,
  BrokerBranchEntry,
  ChipTable,
  CoveragePanel,
  ErrorBox,
  GroupPanel,
  IndicatorMetaRows,
  Loading,
  QualityPanel,
  StockEventList,
  formatTaiwanDateTime,
  instrumentTypeLabel,
  sourceLabel,
} from '../App'
import { Card, EmptyState, Tabs, tabId, tabPanelId } from '../components/ui'
import { useReturnTarget } from '../components/useReturnMemory'
import { returnLinkText } from '../returnMemory'
import { StockNewsTimeline } from '../news/NewsViews'
import { stockNewsParams } from '../news/newsView'
import { StockPlanPanel } from '../tracking/TrackingViews'
import type { StockBarsInterval } from '../types'
import { StockBarsChart, StockIndicatorCard, useBarsView } from './StockBarsChart'
import { StockCutoffControl } from './StockCutoffControl'
import { StockFundamentalsPanel } from './StockFundamentalsPanel'
import { StockHeader, headerSourceLabel } from './StockHeader'
import { StockSummaryCard } from './StockSummaryCard'
import { StrategyBoardPanel } from './StrategyBoardPanel'
import { chartLevels } from './stockBars'
import { closestStrategy } from './stockSummary'
import { STOCK_TABS, parseStockTab, stockTabSearch, type StockTab } from './stockTabs'

// The stock page (/stocks/:exchange/:symbol), its own script (Issue 1666): it and its charts (ECharts) load when the
// route is opened, so the home page and the directory never download them. App.tsx's route table loads it.
// 「← 回到{列表}」(Issue 1667, DESIGN_SYSTEM §4 返回保留): opened from a list, it is the browser's back, so the list comes
// back from the cache at its scroll with the focus on the link used; otherwise the stock directory as before.
export function ReturnLink() {
  const target = useReturnTarget()
  const navigate = useNavigate()
  return <Link to={target.path} className="back-link" onClick={(event) => {
    if (!target.back || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
    event.preventDefault()
    navigate(-1)
  }}>{returnLinkText(target.label)}</Link>
}

export function StockPage() {
  const { exchange = '', symbol = '' } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const asOf = searchParams.get('as_of') ?? ''
  const enabled = Boolean(exchange && symbol)
  const query = useQuery({ queryKey: ['stock', exchange, symbol, asOf], queryFn: ({ signal }) => getStock(exchange, symbol, asOf || undefined, { signal }), enabled })
  const [barsInterval, setBarsInterval] = useState<StockBarsInterval>('day')
  // The header always reads the daily series; the chart reads the selected interval (same cache entry for 'day').
  const dayBars = useQuery({ queryKey: ['stock-bars', exchange, symbol, 'day'], queryFn: ({ signal }) => getStockBars(exchange, symbol, 'day', undefined, { signal }), enabled })
  const chartBars = useQuery({ queryKey: ['stock-bars', exchange, symbol, barsInterval], queryFn: ({ signal }) => getStockBars(exchange, symbol, barsInterval, undefined, { signal }), enabled })
  // #656: one window (range or zoom) for the K-line card and the 走勢 tab's indicator chart; it outlives the tab.
  const barsView = useBarsView(chartBars.data)
  const tab = parseStockTab(searchParams.get('tab'))
  const setTab = (next: StockTab) => setSearchParams(stockTabSearch(searchParams, next), { replace: true })
  const stockNews = useQuery({ queryKey: ['stock-news', exchange, symbol], queryFn: ({ signal }) => getNews(stockNewsParams(symbol), { signal }), enabled: enabled && tab === 'news' })
  if (query.isLoading) return <Loading />
  if (query.error) return <ErrorBox error={query.error} />
  if (!query.data) return null
  const data = query.data
  const candidate = data.bars[data.bars.length - 1]
  const latestBar = candidate && typeof candidate.close === 'number' && Number.isFinite(candidate.close) && candidate.close > 0 && typeof candidate.date === 'string' ? candidate : undefined
  const fallbackMarketComplete = Boolean(latestBar && typeof latestBar.source === 'string' && !latestBar.source.toLowerCase().includes('fixture'))
  const fallbackResearchStatus = data.decision_summary?.data_quality ?? 'missing'
  const fallbackResearchIncomplete = data.decision_summary?.action_state === 'data_insufficient' || fallbackResearchStatus !== 'complete'
  const qualitySummary = data.quality_summary ?? {
    market: {
      status: fallbackMarketComplete ? 'complete' : latestBar ? 'partial' : 'missing',
      label: fallbackMarketComplete ? '當日行情來源完整' : '當日行情來源尚未完整',
      as_of: latestBar?.date ?? null,
      missing_fields: latestBar ? [] : ['market_bar'],
      source: latestBar?.source ?? null,
    },
    research: {
      status: fallbackResearchStatus,
      label: fallbackResearchIncomplete ? '策略判斷資料不足' : '策略判斷資料完整',
      as_of: data.decision_summary?.data_cutoff ?? null,
      missing_fields: data.decision_summary?.blocking_reasons ?? [],
      action_state: data.decision_summary?.action_state ?? null,
    },
    instrument: data.instrument.exchange + ':' + data.instrument.symbol,
  }
  return <div className="page stock-page">
    <ReturnLink />
    <StockHeader symbol={data.instrument.symbol} name={data.instrument.name} exchange={data.instrument.exchange} typeLabel={instrumentTypeLabel(data.instrument.instrument_type)} instrumentType={data.instrument.instrument_type} dailyBars={dayBars.data?.bars} latestChange={dayBars.data?.latest_change} halt={data.trading_halt} loading={dayBars.isLoading}>
      <StockCutoffControl asOf={asOf} effectiveDate={asOf ? null : data.news_cutoff?.as_of ?? data.decision_summary?.data_cutoff ?? null} onApply={(submitted) => { const next = new URLSearchParams(searchParams); if (submitted) next.set('as_of', submitted); else next.delete('as_of'); setSearchParams(next, { replace: true }) }} />
    </StockHeader>
    {/* #648 圖優先: the chart card sits above the summary card and the tabs, on every tab, and is drawn only here.
        #656: price and volume only; the indicator panels and the data table are in the 走勢 tab, same window. */}
    <StockBarsChart split bars={barsView} title="K 線" pageSource={dayBars.isLoading ? null : headerSourceLabel(dayBars.data?.bars, data.instrument.instrument_type, dayBars.data?.latest_change)} interval={barsInterval} onIntervalChange={setBarsInterval} data={chartBars.data} loading={chartBars.isLoading} error={chartBars.error} instrumentType={data.instrument.instrument_type} levels={chartLevels(closestStrategy(data.strategy_board))} />
    <StockSummaryCard board={data.strategy_board} action={data.decision_summary ?? null} researchHref={`?${stockTabSearch(searchParams, 'research').toString()}`} onResearch={() => document.getElementById(tabId('stock', 'research'))?.scrollIntoView({ block: 'start' })} />
    <Tabs items={STOCK_TABS} value={tab} onChange={setTab} label="個股詳情分頁" idPrefix="stock" className="stock-tabs" />
    <div className="stock-tab-content" id={tabPanelId('stock', tab)} role="tabpanel" aria-labelledby={tabId('stock', tab)}>
      {tab === 'chart' && <StockIndicatorCard bars={barsView} interval={barsInterval} loading={chartBars.isLoading} error={chartBars.error} instrumentType={data.instrument.instrument_type} />}
      {tab === 'chips' && <Card eyebrow="籌碼資料" title="法人與融資">{data.chips.length ? <ChipTable rows={data.chips.slice(-30).reverse()} /> : <EmptyState reason="尚無可核實的籌碼資料。" />}<BrokerBranchEntry exchange={data.instrument.exchange} /></Card>}
      {tab === 'financials' && <StockFundamentalsPanel rows={data.fundamentals} monthlyRows={data.monthly_revenues ?? []} instrumentType={data.instrument.instrument_type} asOf={asOf || null} sourceLabel={sourceLabel} />}
      {tab === 'news' && <><StockNewsTimeline exchange={data.instrument.exchange} symbol={data.instrument.symbol} query={{ data: stockNews.data, loading: stockNews.isLoading, error: stockNews.error }} /><StockEventList events={data.events} /></>}
      {tab === 'research' && <><StrategyBoardPanel board={data.strategy_board} candidate={data.candidate} gapReasons={data.decision_summary?.gap_reasons} /><ActionDetailPanel action={data.decision_summary ?? null} board={data.strategy_board} gap={fallbackResearchIncomplete ? { reasons: data.decision_summary?.gap_reasons, missingFields: qualitySummary.research.missing_fields } : null}><StockPlanPanel strategies={data.decision_summary?.strategies} embedded /></ActionDetailPanel><GroupPanel groups={data.groups} /></>}
      {tab === 'data' && <><CoveragePanel coverage={data.coverage} /><QualityPanel summary={qualitySummary} rows={data.data_quality} /><Card className="stock-source-panel" eyebrow="資料來源" title="原始時間、來源與技術指標"><div className="metric-row"><span>行情來源</span><b>{sourceLabel([...new Set(data.bars.map((bar) => bar.source).filter((source): source is string => typeof source === 'string'))])}</b></div><div className="metric-row"><span>回應產生時間</span><b>{formatTaiwanDateTime(data.response_generated_at)}</b></div><IndicatorMetaRows bars={dayBars.data} /><details className="technical-details"><summary>查看原始行情表</summary><BarTable rows={data.bars.slice(-30).reverse()} instrumentType={data.instrument.instrument_type} /></details></Card></>}
    </div>
  </div>
}
