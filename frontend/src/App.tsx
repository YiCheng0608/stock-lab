import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, ReactElement, ReactNode } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import {
  deletePortfolio,
  getActions,
  getCandidates,
  getBackfillRuns,
  getBacktestSummary,
  getCoverage,
  getHomeHoldings,
  getHomeSummary,
  getDataQuality,
  getGlossary,
  getGroup,
  getGroups,
  getIngestionRuns,
  getNews,
  getNewsDetail,
  getRawPayloads,
  getStocks,
  SEARCH_MAX_LENGTH,
  getStrategies,
  getTheme,
  getThemeMembers,
  getThemeBoard,
  getThemeHeat,
  addTrackingPlan,
  cancelTrackingPlan,
  getTrackingPlan,
  getTrackingPlans,
  getPortfolio,
  upsertPortfolio,
} from './api'
import type { StockSort } from './api'
import type {
  ChipGroupSource,
  ActionSummary,
  ActionView,
  ActionsResponse,
  BackfillRun,
  BacktestSummary,
  HomeHoldings,
  HomeSummary,
  DataQualityRow,
  GapReason,
  GlossaryTerm,
  GroupDetail,
  GroupMember,
  IngestionRun,
  InstrumentDetail,
  Pagination,
  Position,
  PositionInput,
  RawPayload,
  SignalEvaluation,
  SignalSettlement,
  StockDirectoryRow,
  StockBarsInterval,
  StockBarsResponse,
  StrategyBoard,
  ThemeBoard,
  ThemeMemberSort,
  ProductTime,
} from './types'
import type { AiListPick, CandidateItem, MainstreamItem } from './types'
import { commitSearchOnEnter } from './search'
import { GLOSSARY } from './glossary'
import { formatDay, formatTaipeiDay, formatTaipeiMinute } from './dates'
import { noPreviousCloseText } from './marketChange'
import { formatPortfolioValue, formatPositionValuation, formatLocalPositionValuation, formatPortfolioClose, formatQuoteRecord, portfolioValueFromText } from './portfolioValues'
import { formatFixed, formatTableNumber, formatTableVolume, formatTableVolumeShares, formatTableChip,formatShareQuantity, positionQuantityFromText, isVerifiedShareSource, type ShareUnit } from './units'
import { backtestStartedText, backtestTrackingLabel, officialEventDisplayTitle, formatProductTimeRole, levelFieldLabel, levelSemanticsLabel, isVerifiedLevelSemantics, productActionReasonLabel, productQualityLabel, productResearchDescription, productTimeRoleDateTime, gapNotApplicable, incompleteActionLabel, staleCloseDateLabel, stockDirectoryActionLabel, stockGroupLabel, type ProductQualityKind } from './presentation'
import { Shell } from './components/Shell'
import { Term } from './components/Term'
import { UnlessPageDate } from './components/pageDate'
import { useMinWidth } from './components/useMinWidth'
import { TERMINAL_MIN_WIDTH } from './candidates/candidates'
import { Card, CardList, DataTable, EmptyState, RetryButton, Skeleton, Tabs, cx, tabId, tabPanelId, type Column } from './components/ui'
import { PRICE_BASIS, chartLayout, priceDigits } from './stock/stockBars'
import { LEVELS_IN_BOARD_TEXT, boardLevelsRow } from './stock/strategyBoard'
import { StrategyVersionList, backtestGroupKey } from './components/StrategyVersionCard'
import { CoverageSummaryMetrics, backfillSessionsLabel, coverageReasonLabels } from './coverage/CoverageSummary'
import { HotGroupsSection, ThemeDetailView, ThemesBoardView } from './themes/ThemeViews'
import { TodayListsSection } from './candidates/MainstreamViews'
import { StockPlanPanel, TrackingClientProvider, TrackingSection, type TrackingClient } from './tracking/TrackingViews'
import { DEFAULT_MEMBER_SORT, THEME_BOARD_LIMIT, THEME_NEWS_LIMIT, TODAY_BOARD_LIMIT, memberQuery, parseBoard, parseThemeTab, type ThemeTab } from './themes/themeBoards'
import { NewsDetailView, NewsListView } from './news/NewsViews'
import { HoldingAlertState, MarketSummaryLine, TodayHeader } from './today/TodayViews'
import { AiListSection } from './today/AiListSection'
import { WhenVisible, deferredComponent } from './components/Deferred'
import { newsFiltersFromSearch, newsListParams, newsPageSearch, type NewsFilters } from './news/newsView'
import { ACTIONS_PAGE_LIMIT, ACTION_STATE_LABELS, ACTION_TIER_PREVIEW, actionFiltersFromSearch, actionFiltersSearch, previewTiers, stockResearchPath, tierSections } from './actions/actionTiers'
import type { ActionFilterParams } from './actions/actionTiers'
import { ActionFilters, ActionTierList } from './actions/ActionViews'
import { StrategyPage } from './strategy/StrategyPage'
import { SystemPage } from './system/SystemPage'
import { PerfPage } from './system/PerfPage'
import { WorkbenchLink } from './workbench/WorkbenchLink'
import { AddToCompareLink, COMPARE_CARRY_AS_OF_PARAM, COMPARE_CARRY_PARAM, ComparePickBanner, withCompareColumn } from './compare/AddToCompare'

// Fixed decimals (DESIGN_SYSTEM §3): rule levels and ratios 2, counts 0, a stock's own price by its tick.
function formatNumber(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) ? formatFixed(value, digits) : '未提供'
}

function formatSignedNumber(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) ? formatFixed(value, digits, true) : '未提供'
}

function formatSignedPercent(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) && Number.isFinite(value * 100) ? `${formatFixed(value * 100, digits, true)}%` : '未提供'
}

function compactText(value: string | null | undefined, maxLength = 120): string | null {
  if (!value) return null
  const cleaned = String(value).replace(/\s+/g, ' ').trim()
  if (!cleaned) return null
  return cleaned.length <= maxLength ? cleaned : cleaned.slice(0, maxLength - 1).trimEnd() + '…'
}

export function formatTaiwanDateTime(value: string | null | undefined, dateOnly = false): string {
  if (!value) return '未提供'
  // A plain trading date is a calendar day, not an instant.
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return formatDay(value) ?? value
  return (dateOnly ? formatTaipeiDay(value) : formatTaipeiMinute(value)) ?? formatDay(value) ?? value
}

const statusNames: Record<string, string> = {
  complete: '完整',
  partial: '部分完整',
  missing: '缺資料',
  data_incomplete: '資料不足',
  insufficient_members: '成員不足',
  insufficient_data: '資料不足',
  insufficient_sample: '樣本不足',
  technical_only: '僅技術驗證',
  conditional: '條件成立',
  observation: '觀察',
  invalid_levels: '價位無效',
  active: '追蹤中',
  success: '成功',
  failed: '失敗',
  running: '執行中',
  incomparable: '不可比',
  invalidated: '已失效',
  target_1_hit: '達到第一目標',
  target_2_hit: '達到第二目標',
  manual_review: '需人工判讀',
  no_data: '尚無資料',
  official: '官方資料',
  official_snapshot: '官方快照',
  unknown: '未知',
}

function statusLabel(status: string | null | undefined): string {
  return statusNames[status ?? 'unknown'] ?? '待確認'
}

function uiStatusLabel(status: string | null | undefined): string {
  return statusNames[status ?? 'unknown'] ?? '待確認'
}

function actionLabel(state: string): string {
  return ACTION_STATE_LABELS[state] ?? '待判定'
}

// backend/worker/news_sources.py source_id → source_name (UI_COPY_SPEC §2).
const NEWS_FEED_NAMES: Record<string, string> = {
  cna: '中央社',
  cnyes: '鉅亨網',
  ctee: '工商時報',
  yahoo_tw: 'Yahoo奇摩股市',
  cnbc: 'CNBC',
  marketwatch: 'MarketWatch',
  fed: 'Federal Reserve',
}

export function sourceLabel(source: string | null | undefined | readonly string[]): string {
  if (Array.isArray(source)) {
    const sources = [...new Set((source as readonly unknown[]).map((value) => typeof value === 'string' ? value.trim() : '').filter(Boolean))]
    if (sources.length === 0) return '來源未提供'
    if (sources.some((value) => value.toLowerCase() === 'unknown')) return '來源未完整提供'
    return sources.map((value) => sourceLabel(value)).join('／')
  }
  if (typeof source !== 'string' || !source) return '來源未提供'
  const normalized = source.trim().toLowerCase()
  if (!normalized || normalized === 'unknown') return '來源未提供'
  const names: Record<string, string> = {
    official: '官方資料',
    twse: '臺灣證券交易所',
    tpex: '證券櫃檯買賣中心',
    mops: '公開資訊觀測站',
    'twse/tpex official feeds': 'TWSE／TPEx 官方資料',
    'no configured official collection': '尚無已驗證的官方資料',
    'official-fixture': '官方資料',
    twse_t86: '臺灣證券交易所 三大法人',
    twse_margin: '臺灣證券交易所 融資融券',
    tpex_3insti: '證券櫃檯買賣中心 三大法人',
    tpex_margin: '證券櫃檯買賣中心 融資融券',
    // The quarterly report feeds t187ap14_L / mopsfin_t187ap14_O (#528).
    mops_fundamental: '公開資訊觀測站 季報',
    // The t163sb04 summary report the quarterly backfill reads (#529).
    mops_t163sb04: '公開資訊觀測站 彙總報表',
    // The monthly revenue snapshots t187ap05_L / mopsfin_t187ap05_O and the t21sc03 pages the backfill reads (#530).
    mops_t187ap05: '公開資訊觀測站 月營收',
    mops_t21sc03: '公開資訊觀測站 營業收入統計表',
    // UI_COPY_SPEC §2 擷取來源代碼 (#452): ingestion runs and raw payloads of the news, LLM and derived jobs.
    'codex-cli': 'Codex（AI 推論）',
    'claude-cli': 'Claude Code（AI 推論）',
    news_llm: '新聞判讀（AI 推論）',
    candidate_notes: '候選說明（AI 推論）',
    technical_backtest: '技術回測（系統計算）',
    'derived:corporate_actions': '除權息調整（系統計算）',
    // The capital reduction and par value change factors from trading_halts (#1347, #1357).
    'derived:trading_halts': '減資與面額變更還原（系統計算）',
  }
  // News feeds: the run's source is the feed id, its raw payloads carry 「news_<feed id>」.
  const feed = NEWS_FEED_NAMES[normalized] ?? NEWS_FEED_NAMES[normalized.replace(/^news_/, '')]
  return names[normalized] ?? feed ?? (/^[\x00-\x7F]*$/.test(source) ? '來源待核實' : source)
}

export function instrumentTypeLabel(type: string): string {
  return ({ stock: '股票', equity: '股票', etf: 'ETF', ipo: '新上市', index: '指數' }[type.toLowerCase()] ?? '其他標的')
}

function marketDisplayLabel(value: string | null | undefined): string {
  if (value === 'TWSE') return '上市'
  if (value === 'TPEx') return '上櫃'
  return '市場待核實'
}

function strategyLabel(strategy: string | null | undefined): string {
  return ({
    breakout_v1: '突破條件',
    pullback_v1: '回踩條件',
    breakout_v2: '突破條件',
    pullback_v2: '回踩條件',
    breakout_v3: '突破條件',
    pullback_v3: '回踩條件',
    pullback_v4: '回踩條件',
    breakout: '突破條件',
    pullback: '回踩條件',
  }[strategy ?? ''] ?? '策略條件')
}

function priceChangeTone(value: number | null | undefined): 'positive' | 'negative' | '' {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return ''
  return value > 0 ? 'positive' : 'negative'
}

const fieldNames: Record<string, string> = {
  data_as_of: '資料截至日',
  market_bar: '日行情',
  bars_20d: '20 日行情',
  bars_60d: '60 日行情',
  benchmark: '加權指數 基準',
  theme_membership: '族群成員',
  qualified_theme: '完整熱門族群',
  institutional_flow_5d: '5 日法人籌碼',
  foreign_buy: '外資淨買賣超',
  trust_buy: '投信淨買賣超',
  dealer_buy: '自營商淨買賣超',
  margin_balance: '融資餘額',
  margin_change: '融資變化',
  risk_reward: '風險報酬比',
  trigger_price: '觸發價',
  entry_low: '回踩區下緣',
  entry_high: '回踩區上緣',
  invalid_price: '失效價／停損',
  target_1: '第一目標價',
  prior_20_highs: '20 日前期高點',
  prior_20_volumes: '20 日前期成交量',
  bar_count_60d: '60 日有效行情日數',
  ma20: 'MA20',
  ma60: 'MA60',
  group_excess_return_20d: '族群相對 加權指數 的 20 日超額報酬',
  institutional_flow_to_turnover_ratio_5d: '5 日法人流向／20 日日均成交量',
  margin_balance_change_ratio_5d: '5 日融資餘額變化率',
  signal_data_quality: '訊號資料品質',
  signal: '策略訊號',
  // Every other code a summary's blocking_reasons can carry (Issue 511): none falls back to 「其他研究資料」.
  data_incomplete: '策略訊號資料不完整',
  invalid_levels: '研究價位',
  market_bar_read_invalid: '日行情數值',
  taiex_session_baseline: '加權指數交易日基準',
  data_cutoff: '訊號資料截止日',
  target_2: '第二目標價',
  ohlcv: '當日開高低收與成交量',
}

const fieldAliases: Record<string, string> = {
  'taiex excess return 20d': '族群相對 加權指數 的 20 日超額報酬',
  'institutional flow 5d': '5 日法人籌碼',
  'margin change 5d': '5 日融資餘額變化率',
  'prior 20 highs': '20 日前期高點',
  'prior 20 volumes': '20 日前期成交量',
  'bar count 60d': '60 日有效行情日數',
  'average daily turnover 20d': '20 日日均成交額',
  'average daily volume 20d': '20 日日均成交量',
}

function fieldLabel(field: string): string {
  const value = field.trim()
  const normalized = value.toLowerCase()
  return fieldNames[value] ?? fieldNames[normalized] ?? fieldAliases[normalized] ?? (/[\u3400-\u9fff]/.test(value) ? value : '其他研究資料')
}

// The research tab's data-gap line (UI_COPY_SPEC §6.1): the summary's causes, one sentence each; the exact
// fields stay one click away.  A response from before Issue 511 has no causes and keeps the field list.
// #519: inside the research-action panel the action's own data-gap sentence (`note`) shares the box.
export function ResearchGapLine({ reasons, missingFields, note }: { reasons: GapReason[] | undefined; missingFields: string[]; note?: string | null }) {
  const labels = (reasons ?? []).map((reason) => reason.label).filter(Boolean)
  const fields = missingFields.map(fieldLabel).join('、')
  const noteLine = note ? <div className="stock-data-gap-note">{note}</div> : null
  if (!labels.length) return <div className="data-gap stock-data-gap"><div>研究資料不足：{fields || '尚不能形成完整策略判斷'}。</div>{noteLine}</div>
  return <div className="data-gap stock-data-gap">
    <div>目前不能判斷的原因：{labels.join('；')}。</div>
    {noteLine}
    {fields && <details className="technical-details"><summary>查看缺少的欄位</summary><div>{fields}</div></details>}
  </div>
}

function researchSourceLabel(source: string | null | undefined): string {
  if (!source) return '系統固定研究規則'
  const value = source.trim()
  const normalized = value.toLowerCase()
  if (value.includes('固定研究規則') || normalized === 'canonical' || normalized.includes('strategy rule')) return '系統固定研究規則'
  return sourceLabel(value)
}

function QualityBadge({ status, kind = 'technical', notApplicable = false }: { status: string | null | undefined; kind?: 'technical' | ProductQualityKind; notApplicable?: boolean }) {
  const value = status ?? 'unknown'
  const label = kind === 'technical' ? uiStatusLabel(value) : productQualityLabel(value, kind, notApplicable)
  return <span className={'pill ' + value.replace(/[^a-zA-Z0-9]+/g, '_')}>{label}</span>
}

export function Loading() {
  return <div className="page"><Skeleton lines={4} /></div>
}

// With onRetry (Issue 1666) the failed block asks for its data again in place, not with a reload of the whole page.
export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const detail = error instanceof Error ? error.message : '未知錯誤'
  return <div className="error-box"><div>{onRetry ? '資料暫時無法載入。' : '資料暫時無法載入，請稍後重新整理。'}{onRetry && <>{' '}<RetryButton onRetry={onRetry} label="重試載入這頁的資料" /></>}</div><details className="technical-details"><summary>錯誤詳細資訊</summary><div>{detail}</div></details></div>
}

function QueryState({ loading, error, onRetry, children }: { loading: boolean; error: unknown; onRetry?: () => void; children: ReactNode }) {
  if (loading) return <Loading />
  if (error) return <ErrorBox error={error} onRetry={onRetry} />
  return <>{children}</>
}

function PageTitle({ eyebrow, title, description, children }: { eyebrow: string; title: string; description?: string; children?: ReactNode }) {
  return (
    <section className="page-title">
      <div className="eyebrow">{eyebrow}</div>
      <h1>{title}</h1>
      {description && <p>{description}</p>}
      {children}
    </section>
  )
}

function SearchBox({
  draft,
  query,
  placeholder,
  onDraftChange,
  onSubmit,
  onClear,
}: {
  draft: string
  query: string
  placeholder: string
  onDraftChange: (value: string) => void
  onSubmit: (value?: string) => void
  onClear: () => void
}) {
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const committed = commitSearchOnEnter(event.currentTarget.value, event.key)
    if (committed !== null) {
      event.preventDefault()
      onSubmit(committed)
    }
  }
  return (
    <div className="search-controls">
      <input
        className="search-input"
        value={draft}
        onChange={(event) => onDraftChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        aria-label="搜尋"
        maxLength={SEARCH_MAX_LENGTH}
      />
      <button type="button" className="secondary-button" onClick={() => onSubmit()}>搜尋</button>
      {(draft || query) && <button type="button" className="secondary-button" onClick={onClear}>清除</button>}
    </div>
  )
}

function PagePagination({ pagination, onPageChange }: { pagination: Pagination; onPageChange: (page: number) => void }) {
  if (!pagination.total) return <div className="empty">沒有符合條件的資料。</div>
  return (
    <div className="pagination-controls">
      <span>第 {pagination.page}／{pagination.total_pages} 頁 · 共 {pagination.total.toLocaleString()} 筆</span>
      <div>
        <button type="button" className="secondary-button" disabled={!pagination.has_previous} onClick={() => onPageChange(pagination.page - 1)}>上一頁</button>
        <button type="button" className="secondary-button" disabled={!pagination.has_next} onClick={() => onPageChange(pagination.page + 1)}>下一頁</button>
      </div>
    </div>
  )
}

function DirectoryPagination({ meta, onPageChange }: { meta: Record<string, unknown>; onPageChange: (page: number) => void }) {
  const page = Number(meta.page ?? 1)
  const totalPages = Number(meta.total_pages ?? 0)
  const total = Number(meta.total ?? 0)
  if (!total) return <div className="empty">沒有符合條件的資料。</div>
  return (
    <div className="pagination-controls">
      <span>第 {page}／{totalPages} 頁 · 共 {total.toLocaleString()} 筆</span>
      <div>
        <button type="button" className="secondary-button" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>上一頁</button>
        <button type="button" className="secondary-button" disabled={page >= totalPages} onClick={() => onPageChange(page + 1)}>下一頁</button>
      </div>
    </div>
  )
}

function ProductTimeSummary({
  time,
  fallbackDate,
  fallbackEarliestDate,
}: {
  time?: ProductTime
  fallbackDate?: string | null
  fallbackEarliestDate?: string | null
}) {
  const dateRole = 'market_date'
  const dateTime = productTimeRoleDateTime(time, dateRole)
  const earliest = formatProductTimeRole(time, 'earliest_execution_date', fallbackEarliestDate ?? null)
  const dateValue = formatProductTimeRole(time, dateRole, fallbackDate ?? null)
  return (
    <div className="small-note product-time-summary" data-testid="product-time-summary">
      <div>
        {/* The page date is in the navbar (#661): only another day is written here. Issue 729: no 決策時間 or time note. */}
        <UnlessPageDate date={dateValue}><span>資料日期：{dateValue} · </span></UnlessPageDate>
        <span>規則最早執行日：{earliest}</span>
      </div>
      {dateTime && <time dateTime={dateTime} hidden />}
    </div>
  )
}

function NewsDetailPage() {
  const { newsId = '' } = useParams()
  const query = useQuery({ queryKey: ['news-detail', newsId], queryFn: ({ signal }) => getNewsDetail(newsId, { signal }), enabled: Boolean(newsId) })
  return <QueryState loading={query.isLoading} error={query.error} onRetry={() => void query.refetch()}>{query.data && <NewsDetailView item={query.data} />}</QueryState>
}

export const HOME_GROUPS_PARAM = 'groups'
// The home page's address with another hot-groups board; the other parameters (the list tabs) stay.
export function homeGroupsSearch(params: URLSearchParams, board: ThemeBoard): URLSearchParams {
  const next = new URLSearchParams(params)
  if (board === 'industry') next.delete(HOME_GROUPS_PARAM)
  else next.set(HOME_GROUPS_PARAM, board)
  return next
}

// The home page's header line and market line from /home/summary (Issue 1665); 選股工作台 (Issue 1711) has the same two
// under its own visible title (heading null).
export function HomeSummaryHeader({ data, loading, heading }: { data: HomeSummary | undefined; loading: boolean; heading?: string | null }) {
  const modeLabel = !data ? '' : data.mode === 'official' ? '官方單日快照' : data.mode === 'official_partial' ? '官方單日快照（資料仍待補）' : '尚無官方快照'
  return <>
    <TodayHeader
      loading={loading}
      asOf={data?.as_of}
      sourceLabel={data ? data.market.source_label ?? sourceLabel(data.market.source) : ''}
      modeLabel={modeLabel}
      badge={data && <QualityBadge kind="market" status={data.data_quality.latest_run} />}
      scopeText={data && `${data.scan_scope_label ?? '官方標的範圍；只有研究資料足夠的項目可進入行動摘要'} · ${data.market.instruments.toLocaleString()} 檔標的 · ${data.market.bars.toLocaleString()} 筆日行情`}
      heading={heading}
    />
    {/* Not while the summary loads (it would read 未取得); failed, the line says 未取得. */}
    {!loading && <MarketSummaryLine overview={data?.market_overview} />}
  </>
}

export function TodayPage() {
  // Issue 1665: the header line and the market line read /home/summary, the holding-risk alert /home/holdings; the
  // home page no longer loads the dashboard, whose themes, actions and signal counts it never showed.
  const summary = useQuery<HomeSummary>({ queryKey: ['home-summary'], queryFn: ({ signal }) => getHomeSummary({ signal }) })
  const holdings = useQuery<HomeHoldings>({ queryKey: ['home-holdings'], queryFn: ({ signal }) => getHomeHoldings({ signal }) })
  // Issue 1667: the hot-groups tab is in the URL (?groups=theme; the industry board writes nothing), so back from a group
  // or a stock it is the same; the list tabs already are (?list=).
  const [searchParams, setSearchParams] = useSearchParams()
  const board = parseBoard(searchParams.get(HOME_GROUPS_PARAM))
  const setBoard = (next: ThemeBoard) => setSearchParams(homeGroupsSearch(searchParams, next), { replace: true })
  // The chart beside the list from 1280px; below that a row opens its own card (#665, DESIGN_SYSTEM §5 候選列表).
  const wide = useMinWidth(TERMINAL_MIN_WIDTH)
  const hotGroups = useQuery({ queryKey: ['theme-board', board, TODAY_BOARD_LIMIT], queryFn: ({ signal }) => getThemeBoard(board, TODAY_BOARD_LIMIT, { signal }) })
  const candidates = useQuery({ queryKey: ['candidates', 'latest'], queryFn: ({ signal }) => getCandidates(undefined, undefined, { signal }) })
  const data = summary.data
  // PRODUCT_SPEC §2 (#493, Issue 549): header line → one-line market summary (the overview is on /market) → holding-risk alert → 今日名單 → hot groups (the news card left the home page,
  // Issue 625; news is in each candidate's reasons and on /news). The watched stocks moved to 我的追蹤 (/watch).
  // Issue 1663: the lists, the hot groups and the holding alert each load and retry on their own; Issue 1665: the header
  // and market lines wait for the summary alone, the alert for the holdings alone.
  return (
    <div className="page home-page">
      <HomeSummaryHeader data={data} loading={summary.isLoading} />
      <HoldingAlertState actions={holdings.data?.holding_actions} loading={holdings.isLoading} error={holdings.error} onRetry={() => void holdings.refetch()} />
      <TodayListsSection today={{ data: candidates.data, loading: candidates.isLoading, error: candidates.error, onRetry: () => void candidates.refetch() }} renderChart={(item) => <DeferredChart kind="candidate" item={item} eager={!wide} />} renderMainstreamChart={(item) => <DeferredChart kind="mainstream" item={item} eager={!wide} />} wide={wide}
        aiList={<AiListSection renderChart={(pick) => <DeferredChart kind="ai" pick={pick} eager={!wide} />} wide={wide} />} />
      <HotGroupsSection className="home-panel" title={<Term id="hot_group">熱門族群</Term>} aside={<WorkbenchLink board={board} />} board={board} onBoardChange={setBoard} data={hotGroups.data} loading={hotGroups.isLoading} error={hotGroups.error} onRetry={() => void hotGroups.refetch()} />
      {data?.data_quality.error && <div className="warning-box">官方擷取警告：{data.data_quality.error}</div>}
    </div>
  )
}

function StatCard({ label, value, detail }: { label: string; value: string; detail: string }) {
  return <div className="stat-card"><div className="muted">{label}</div><div className="stat-value">{value}</div><div className="stat-detail">{detail}</div></div>
}

function NewsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const filters = newsFiltersFromSearch(searchParams)
  const [page, setPage] = useState(1)
  const [pageCursors, setPageCursors] = useState<Array<string | undefined>>([undefined])
  const cursor = pageCursors[page - 1]
  const params = newsListParams(filters, cursor)
  const query = useQuery({ queryKey: ['news', params], queryFn: ({ signal }) => getNews(params, { signal }) })
  const resetPage = () => { setPage(1); setPageCursors([undefined]) }
  const changeFilters = (next: NewsFilters) => { setSearchParams(newsPageSearch(next), { replace: true }); resetPage() }
  const nextPage = (nextCursor: string) => { setPageCursors((current) => [...current.slice(0, page), nextCursor]); setPage(page + 1) }
  const previousPage = () => { if (page > 1) setPage(page - 1) }
  return <NewsListView filters={filters} onFiltersChange={changeFilters} query={{ data: query.data, loading: query.isLoading, error: query.error }} page={page} onNext={nextPage} onPrevious={previousPage} onReset={resetPage} />
}

function ThemesPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = parseThemeTab(searchParams.get('board'))
  const board: ThemeBoard = tab === 'heat' ? 'theme' : tab
  const [search, setSearch] = useState('')
  const query = useQuery({ queryKey: ['theme-board', board, THEME_BOARD_LIMIT], queryFn: ({ signal }) => getThemeBoard(board, THEME_BOARD_LIMIT, { signal }), enabled: tab !== 'heat' })
  // 今日名單 N 檔 on each row (Issue 522): the same latest list (and cache) as the today page.
  const candidates = useQuery({ queryKey: ['candidates', 'latest'], queryFn: ({ signal }) => getCandidates(undefined, undefined, { signal }) })
  // The 熱度 tab (theme_heat_v1, #1017).
  const heat = useQuery({ queryKey: ['theme-heat'], queryFn: ({ signal }) => getThemeHeat({ signal }), enabled: tab === 'heat' })
  const changeBoard = (next: ThemeTab) => setSearchParams(next === 'industry' ? {} : { board: next }, { replace: true })
  return <ThemesBoardView board={tab} onBoardChange={changeBoard} search={search} onSearchChange={setSearch} data={query.data} loading={query.isLoading} error={query.error} candidates={candidates.data} heat={{ data: heat.data, loading: heat.isLoading, error: heat.error }} />
}

function ThemePage() {
  const { themeId = '' } = useParams()
  const [memberPage, setMemberPage] = useState(1)
  const [memberSort, setMemberSort] = useState<ThemeMemberSort>(DEFAULT_MEMBER_SORT)
  useEffect(() => setMemberPage(1), [themeId])
  const detail = useQuery({ queryKey: ['theme', themeId], queryFn: ({ signal }) => getTheme(themeId, { signal }), enabled: Boolean(themeId) })
  const detailBoard = detail.data?.board
  const board: ThemeBoard | null = detailBoard === 'industry' || detailBoard === 'theme' ? detailBoard : null
  // Rank, quality and the same-board percentiles come from the board itself (shared cache with /themes).
  const boardQuery = useQuery({ queryKey: ['theme-board', board, THEME_BOARD_LIMIT], queryFn: ({ signal }) => getThemeBoard(board as ThemeBoard, THEME_BOARD_LIMIT, { signal }), enabled: board !== null })
  const members = useQuery({ queryKey: ['theme-members', themeId, memberSort, memberPage], queryFn: ({ signal }) => getThemeMembers(themeId, memberQuery(memberPage, memberSort), { signal }), enabled: Boolean(themeId) })
  const news = useQuery({ queryKey: ['theme-news', themeId], queryFn: ({ signal }) => getNews({ theme_id: themeId, limit: THEME_NEWS_LIMIT }, { signal }), enabled: Boolean(themeId) })
  if (detail.isLoading) return <Loading />
  if (detail.error) return <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} />
  if (!detail.data) return null
  return <ThemeDetailView
    detail={detail.data}
    board={{ data: boardQuery.data, loading: boardQuery.isLoading && board !== null, error: boardQuery.error }}
    members={{ data: members.data, loading: members.isLoading, error: members.error }}
    memberSort={memberSort}
    onMemberSortChange={(sort) => { setMemberSort(sort); setMemberPage(1) }}
    onMemberPageChange={setMemberPage}
    news={{ data: news.data, loading: news.isLoading, error: news.error }}
  />
}

function stockDirectoryColumns(dataAsOf: string | null): ReadonlyArray<Column<StockDirectoryRow>> {
  const instrumentOf = (row: StockDirectoryRow) => row.instrument ?? row
  return [
    { key: 'symbol', header: '代號', cell: (row) => { const instrument = instrumentOf(row); return <Link className="symbol-link" to={'/stocks/' + encodeURIComponent(instrument.exchange) + '/' + encodeURIComponent(instrument.symbol)}>{instrument.symbol}</Link> } },
    { key: 'name', header: '名稱', cell: (row) => instrumentOf(row).name },
    { key: 'exchange', header: '交易所', wideOnly: true, cell: (row) => marketDisplayLabel(instrumentOf(row).exchange) },
    { key: 'type', header: '類型', wideOnly: true, cell: (row) => instrumentTypeLabel(instrumentOf(row).instrument_type) },
    {
      // A column across stocks keeps two decimals (DESIGN_SYSTEM §3).
      key: 'close', header: '最近收盤（元）', num: true, cell: (row) => {
        const closeDate = row.latest_price != null ? staleCloseDateLabel(row.price_as_of, dataAsOf) : null
        return <>{formatTableNumber(row.latest_price ?? row.latest_bar?.close, 2)}{closeDate && <div className="small-note">{closeDate}</div>}</>
      },
    },
    { key: 'action', header: '目前研究動作', cell: (row) => <StockDirectoryAction row={row} /> },
  ]
}

// One column for the research action (Issue 602): data_quality only ever said the same thing (partial ⇔ 資料不足).
// Short of data, the first missing item goes under the label; any other action shows its label alone, whatever data_quality says.
export function stockDirectoryGap(row: Pick<StockDirectoryRow, 'action_state' | 'missing_data_priority'>): string | null {
  if (row.action_state !== 'data_insufficient') return null
  const field = row.missing_data_priority?.[0]?.field?.trim()
  return field ? productActionReasonLabel(field) : null
}

function StockDirectoryAction({ row }: { row: StockDirectoryRow }) {
  const gap = stockDirectoryGap(row)
  return <>{stockDirectoryActionLabel(row.action_state, row.action_label_zh)}{gap && <div className="small-note">{gap}</div>}</>
}

export const STOCK_SORTS: ReadonlyArray<{ id: StockSort; label: string }> = [
  { id: 'type', label: '類型（股票在前）' },
  { id: 'symbol', label: '代號' },
  { id: 'name', label: '名稱' },
  { id: 'close_desc', label: '最近收盤高到低' },
  { id: 'close_asc', label: '最近收盤低到高' },
]
export const DEFAULT_STOCK_SORT: StockSort = 'type'

export type StockDirectoryState = { search: string; page: number; type: string; watchlist: boolean; sort: StockSort }

// Any change but the page itself starts again from page 1.
export function changeStockDirectory(state: StockDirectoryState, change: Partial<Omit<StockDirectoryState, 'page'>>): StockDirectoryState {
  return { ...state, ...change, page: 1 }
}

// The default order sends no sort, so the first page is the same request (and cache) as before a sort was picked.
export function stockDirectoryParams(state: StockDirectoryState) {
  return {
    q: state.search || undefined,
    page: state.page,
    page_size: 30,
    instrument_type: state.type || undefined,
    watchlist_only: state.watchlist || undefined,
    sort: state.sort === DEFAULT_STOCK_SORT ? undefined : state.sort,
  }
}

export function StockSortSelect({ value, onChange }: { value: StockSort; onChange: (sort: StockSort) => void }) {
  return (
    <label className="member-sort">
      <span>排序</span>
      <select className="filter-select" aria-label="個股排序" value={value} onChange={(event) => onChange(event.target.value as StockSort)}>
        {STOCK_SORTS.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
      </select>
    </label>
  )
}

export const STOCK_DIRECTORY_NOTE = '單位：價格為各標的報價幣別的元，指數為點。空白表示未提供資料或數值待核實；最近收盤早於最新交易日時，下方括號標出它的日期。'
const stockDirectoryKey = (row: StockDirectoryRow) => (row.instrument ?? row).exchange + (row.instrument ?? row).symbol

// 640px and below (DESIGN_SYSTEM §5 個股清單, §5.1; #666): symbol and name with the close, then the research action with
// 市場 · 類型 in small type at its right (the data gap, when short of data, under the action).
function StockDirectoryCard({ row, dataAsOf }: { row: StockDirectoryRow; dataAsOf: string | null }) {
  const instrument = row.instrument ?? row
  const closeDate = row.latest_price != null ? staleCloseDateLabel(row.price_as_of, dataAsOf) : null
  return (
    <div className="stock-card">
      <div className="stock-card-head">
        <Link className="symbol-link stock-card-name" to={'/stocks/' + encodeURIComponent(instrument.exchange) + '/' + encodeURIComponent(instrument.symbol)}>{instrument.symbol} {instrument.name}</Link>
        <div className="stock-card-price">{formatTableNumber(row.latest_price ?? row.latest_bar?.close, 2)}{closeDate && <span className="small-note">{closeDate}</span>}</div>
      </div>
      <div className="stock-card-foot">
        <div className="stock-card-action"><StockDirectoryAction row={row} /></div>
        <div className="stock-card-meta">{marketDisplayLabel(instrument.exchange)} · {instrumentTypeLabel(instrument.instrument_type)}</div>
        <AddToCompareLink exchange={instrument.exchange} symbol={instrument.symbol} pickOnly />
      </div>
    </div>
  )
}

export function StockTable({ rows, dataAsOf, comparing }: { rows: StockDirectoryRow[]; dataAsOf: string | null; comparing?: string | null }) {
  if (!rows.length) return <div className="empty panel">沒有符合條件的股票。</div>
  return <>
    {/* The unit note is in the page title's 說明 (#666). */}
    <DataTable
      wrapClassName="stock-table-wrap"
      columns={withCompareColumn(stockDirectoryColumns(dataAsOf), comparing)}
      rows={rows}
      rowKey={stockDirectoryKey}
    />
    <CardList className="stock-cards" items={rows} itemKey={stockDirectoryKey} renderCard={(row) => <StockDirectoryCard row={row} dataAsOf={dataAsOf} />} />
  </>
}

// The 說明 fold of /stocks (#666): the unit note only; the directory lead left with Issue 732 (4-11).
export function StockDirectoryHelp() {
  return (
    <details className="details page-help">
      <summary>說明</summary>
      <div className="page-help-body">
        <p>{STOCK_DIRECTORY_NOTE}</p>
      </div>
    </details>
  )
}

export function stockDirectoryCountText(meta: Record<string, unknown>): string {
  return `共 ${Number(meta.total ?? 0).toLocaleString()} 筆`
}

// The directory's request (Issue 1666): one cache entry per filter state, and react-query's signal so a filter or page
// left before its answer came is aborted (its late answer cannot land on the new filter's screen).
export function stockDirectoryQuery(state: StockDirectoryState) {
  return {
    queryKey: ['stocks', state] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => getStocks(stockDirectoryParams(state), { signal }),
  }
}

// The directory's filters, sort and page in its URL (Issue 1667, DESIGN_SYSTEM §4 返回保留): the back button brings the
// same state, hence the same query key and the cached rows. Defaults write nothing; unknown values read as defaults.
const STOCK_TYPES: ReadonlySet<string> = new Set(['stock', 'etf', 'ipo'])
export function stockDirectoryFromSearch(params: URLSearchParams): StockDirectoryState {
  const sort = params.get('sort') ?? ''
  const page = Number(params.get('page'))
  const type = params.get('type') ?? ''
  return {
    // A hand-typed URL can be longer than the API takes (Issue 602).
    search: (params.get('q') ?? '').trim().slice(0, SEARCH_MAX_LENGTH),
    page: Number.isInteger(page) && page > 1 ? page : 1,
    type: STOCK_TYPES.has(type) ? type : '',
    watchlist: params.get('watchlist') === '1',
    sort: STOCK_SORTS.some((option) => option.id === sort) ? sort as StockSort : DEFAULT_STOCK_SORT,
  }
}

// carry: the parameters the directory keeps as they are while its filters change (the comparison being picked for,
// Issue 1670's ?compare=…&compare_as_of=…), written after its own.
export function stockDirectorySearch(state: StockDirectoryState, carry?: URLSearchParams): string {
  const params = new URLSearchParams()
  if (state.search) params.set('q', state.search)
  if (state.type) params.set('type', state.type)
  if (state.watchlist) params.set('watchlist', '1')
  if (state.sort !== DEFAULT_STOCK_SORT) params.set('sort', state.sort)
  if (state.page > 1) params.set('page', String(state.page))
  for (const key of [COMPARE_CARRY_PARAM, COMPARE_CARRY_AS_OF_PARAM]) {
    const value = carry?.get(key)
    if (value) params.set(key, value)
  }
  const text = params.toString()
  return text ? '?' + text : ''
}

function StocksPage() {
  // The navbar search lands here as /stocks?q=...; every filter is in the URL (stockDirectoryFromSearch).
  const [searchParams, setSearchParams] = useSearchParams()
  const state = stockDirectoryFromSearch(searchParams)
  const [draft, setDraft] = useState(state.search)
  useEffect(() => { setDraft(state.search) }, [state.search])
  // A filter change replaces the entry: the back button leaves the directory instead of stepping through filters.
  const show = (next: StockDirectoryState) => setSearchParams(stockDirectorySearch(next, searchParams), { replace: true })
  const change = (next: Partial<Omit<StockDirectoryState, 'page'>>) => show(changeStockDirectory(state, next))
  const { search, type, watchlist, sort } = state
  const setPage = (page: number) => show({ ...state, page })
  const query = useQuery(stockDirectoryQuery(state))
  const submit = (value = draft.trim()) => change({ search: value })
  const clear = () => { setDraft(''); change({ search: '' }) }
  // Issue 1666: the title and the filters draw at once and stay while a filter's rows load; only the list waits.
  return <div className="page">
    {/* #666: the eyebrow, the lead and the unit note fold into 說明 on the title line; the filters end with a short count. */}
    <section className="page-title stocks-title">
      <div className="page-title-row">
        <h1>個股</h1>
        <StockDirectoryHelp />
      </div>
      <ComparePickBanner />
      <div className="filter-row stocks-filter-row"><SearchBox draft={draft} query={search} placeholder="搜尋代號或名稱" onDraftChange={setDraft} onSubmit={submit} onClear={clear} /><div className="stocks-filter-tools"><select className="filter-select" value={type} onChange={(event) => change({ type: event.target.value })}><option value="">全部類型</option><option value="stock">股票</option><option value="etf">ETF</option><option value="ipo">新上市</option></select><label className="check-label"><input type="checkbox" checked={watchlist} onChange={(event) => change({ watchlist: event.target.checked })} /> 我的自選</label><StockSortSelect value={sort} onChange={(next) => change({ sort: next })} />{query.data && <span className="small-note stocks-count">{stockDirectoryCountText(query.data.meta)}</span>}</div></div>
    </section>
    {query.isLoading
      ? <Skeleton lines={8} label="個股清單載入中…" />
      : query.error
        ? <ErrorBox error={query.error} onRetry={() => void query.refetch()} />
        : query.data && <>
          {query.data.items.length ? <StockTable rows={query.data.items} dataAsOf={typeof query.data.meta.data_as_of === 'string' ? query.data.meta.data_as_of : null} comparing={searchParams.get('compare')} /> : <div className="empty panel">沒有符合條件的標的。</div>}
          <DirectoryPagination meta={query.data.meta} onPageChange={setPage} />
        </>}
  </div>
}

// Indicator provenance from the daily bars API (docs/spec/indicators.md): version, price basis and batch time.
export function IndicatorMetaRows({ bars }: { bars: StockBarsResponse | undefined }) {
  if (!bars) return <div className="metric-row"><span>技術指標</span><b>待核實</b></div>
  const meta = bars.indicators
  return <>
    <div className="metric-row"><span>技術指標版本</span><b>{meta.formula_version}</b></div>
    <div className="metric-row"><span>價格基準</span><b>{meta.price_basis === PRICE_BASIS ? '資料日原始價（前期依除權息、減資與面額變更換算）' : '待核實'}</b></div>
    <div className="metric-row"><span>日線指標計算時間</span><b>{meta.computed_at ? formatTaiwanDateTime(meta.computed_at) : '尚未計算'}</b></div>
    <div className="metric-row"><span>K 線資料日期</span><b>{formatDay(bars.data_as_of) ?? '待核實'}</b></div>
  </>
}

// #519: one row — the title, the names joined by 、, and each group's validity folded behind 有效期間 (UI_COPY_SPEC §8.2).
export function GroupPanel({ groups }: { groups: InstrumentDetail['groups'] }) {
  return <section className="panel stock-groups" aria-labelledby="stock-groups-title"><div className="panel-head">
    <h2 id="stock-groups-title">所屬族群</h2>
    {groups.length ? <>
      <span className="stock-group-names">{groups.map((group) => stockGroupLabel(group)).join('、')}</span>
      <details className="details stock-group-periods"><summary>有效期間</summary><div className="research-list">{groups.map((group) => <div className="research-list-item" key={group.id + '-' + group.valid_from}>
        <strong>{stockGroupLabel(group)}</strong>
        <span className="small-note">有效期間：{formatTaiwanDateTime(group.valid_from, true)}～{group.valid_to ? formatTaiwanDateTime(group.valid_to, true) : '截止日未提供'}</span>
      </div>)}</div></details>
    </> : <span className="empty">尚無可顯示的族群歸屬。</span>}
  </div></section>
}

export function BrokerBranchEntry({ exchange }: { exchange: string }) {
  const url = exchange === 'TWSE' ? 'https://bsr.twse.com.tw/bshtm/bsMenu.aspx' : exchange === 'TPEx' ? 'https://www.tpex.org.tw/web/stock/aftertrading/broker_trading/brokerBS.php' : null
  return <section className="broker-branch-entry" aria-labelledby="broker-branch-title">
    <h3 id="broker-branch-title">券商／分點</h3>
    {url ? <><a className="text-link" href={url} target="_blank" rel="noreferrer">前往{exchange === 'TWSE' ? '證交所' : '櫃買中心'}官方券商買賣查詢</a><p className="small-note">官方查詢需人工輸入驗證碼。{exchange === 'TPEx' ? '櫃買中心僅提供當日資料。' : ''}請在官方頁面輸入股票代號並完成驗證。</p></> : <p className="small-note">市場尚未核實，暫無對應官方查詢入口。</p>}
  </section>
}

// One stock's prices share its latest close's tick decimals; lots are whole, the exact shares sit beside them.
export function BarTable({ rows, instrumentType }: { rows: InstrumentDetail['bars']; instrumentType: string }) {
  const digits = priceDigits(rows.find((row) => typeof row.close === 'number' && Number.isFinite(row.close))?.close, instrumentType)
  const columns: ReadonlyArray<Column<InstrumentDetail['bars'][number]>> = [
    { key: 'date', header: '日期', cell: (row) => formatTaiwanDateTime(row.date, true) },
    { key: 'close', header: '收盤（元）', num: true, cell: (row) => formatTableNumber(row.close, digits) },
    { key: 'high', header: '最高（元）', num: true, cell: (row) => formatTableNumber(row.high, digits) },
    { key: 'low', header: '最低（元）', num: true, cell: (row) => formatTableNumber(row.low, digits) },
    { key: 'volume', header: '成交量（張）', num: true, cell: (row) => formatTableVolume(row.volume, row.source, row.volume_exact) },
    { key: 'shares', header: '成交股數（股）', num: true, cell: (row) => formatTableVolumeShares(row.volume, row.source, row.volume_exact) },
  ]
  return <DataTable
    wrapClassName="compact-table"
    note="單位：股價為各標的報價幣別的元，指數為點；成交量為張（股數 ÷ 1,000 四捨五入），成交股數為來源原值（股）。空白表示未提供資料、數值無效或成交量來源單位待核實。"
    columns={columns}
    rows={rows}
    rowKey={(row, index) => row.id ?? row.date ?? index}
  />
}

const CHIP_COLUMNS: ReadonlyArray<Column<InstrumentDetail['chips'][number]>> = [
  { key: 'date', header: '日期', cell: (row) => formatTaiwanDateTime(row.date, true) },
  { key: 'foreign', header: <><Term id="foreign_flow">外資買賣超</Term>（張）</>, num: true, cell: (row) => formatTableChip(row.foreign_buy, row.institutional?.source) },
  { key: 'trust', header: <><Term id="trust_flow">投信</Term>（張）</>, num: true, cell: (row) => formatTableChip(row.trust_buy, row.institutional?.source) },
  { key: 'dealer', header: <><Term id="dealer_flow">自營商</Term>（張）</>, num: true, cell: (row) => formatTableChip(row.dealer_buy, row.institutional?.source) },
  { key: 'margin', header: <><Term id="margin">融資增減</Term>（張）</>, num: true, cell: (row) => formatTableChip(row.margin_change, row.margin?.source, true) },
]

/** One line per value group: its official file, data date and collection time (Issue #395). */
function ChipGroupLine({ label, group }: { label: string; group: ChipGroupSource | null | undefined }) {
  if (!group) return <span>{label}：無資料</span>
  return <span>{label}：{sourceLabel(group.source)} · 資料截至：{formatTaiwanDateTime(group.data_as_of, true)} · 收集：{formatTaiwanDateTime(group.collected_at)}</span>
}

export function ChipTable({ rows }: { rows: InstrumentDetail['chips'] }) {
  return <>
    <details className="details chip-unit-note"><summary>說明</summary><p className="small-note">單位：張（三大法人為股數 ÷ 1,000 四捨五入，不足 500 股為 0）。三大法人為外資、投信、自營商；正值為買超，負值為賣超。融資正值為餘額增加，負值為減少。三大法人欄空白：官方三大法人表當天未列此股（只列當天有法人買賣的股票）；融資欄空白：當天不是融資標的，或官方融資餘額表未列此股；其他空白表示數值無效或來源單位待核實。</p></details>
    <DataTable wrapClassName="compact-table" columns={CHIP_COLUMNS} rows={rows} rowKey={(row, index) => row.id ?? row.date ?? index} />
    <details className="technical-details chip-source-details"><summary>資料來源</summary><div className="chip-source-list">{rows.map((row) => <div className="chip-source-row" key={`${row.date}-${row.source}`}><strong>{formatTaiwanDateTime(row.date, true)}</strong><ChipGroupLine label="法人" group={row.institutional} /><ChipGroupLine label="融資" group={row.margin} /></div>)}</div></details>
  </>
}

export function QualityPanel({ summary, rows }: { summary: InstrumentDetail['quality_summary']; rows: DataQualityRow[] }) {
  if (!summary) return <div className="panel"><h2>資料品質</h2><div className="empty">尚無依用途分開的資料品質摘要。</div></div>
  const researchDescription = productResearchDescription(summary.research.status, summary.research.missing_fields.map(fieldLabel))
  return <div className="panel"><h2><Term id="data_quality">資料品質</Term>（依用途）</h2><div className="quality-line"><strong>當日行情來源</strong><QualityBadge kind="market" status={summary.market.status} /><span>{productQualityLabel(summary.market.status, 'market')} · 資料日 {formatTaiwanDateTime(summary.market.as_of, true)}</span></div><div className="quality-line"><strong>策略判斷資料</strong><QualityBadge kind="research" status={summary.research.status} />{researchDescription && <span>{researchDescription}</span>}</div>{rows.length > 0 && <details className="technical-details"><summary>查看狀態變化紀錄</summary>{rows.slice(0, 5).map((row) => <div className="quality-line" key={row.entity_key + row.as_of_date}><span>{formatTaiwanDateTime(row.as_of_date, true)}</span><QualityBadge kind="generic" status={row.status} /><span>{row.missing_fields.map(fieldLabel).join('、') || '檢查完成'}</span></div>)}</details>}</div>
}


// The stock page counts a no-trade day toward 「距離 60 日條件還缺」 (the strategy needs 60 traded sessions), so its
// label must not say 「不算缺資料」 as the market coverage page does (UI_COPY_SPEC §6.1).
export const stockCoverageReasonLabels: Record<string, string> = {
  ...coverageReasonLabels,
  official_no_trade: '官方行情表列出但當日無成交（依規則仍算缺一日）',
  bar_invalid: '已收到行情但數值不完整',
  capital_reduction_halt: '減資或變更面額換發新股停止買賣（依規則仍算缺一日）',
}

export function CoveragePanel({ coverage }: { coverage: InstrumentDetail['coverage'] }) {
  if (!coverage) return <section className="panel"><h2>有效資料日數</h2><div className="empty">尚無可核實的交易日基準。</div></section>
  const labels = coverage.coverage_reasons.map((reason) => stockCoverageReasonLabels[reason] ?? '資料覆蓋仍待核實')
  const baselineLabel = coverage.verified_taiex_sessions == null ? '尚無可核實基準' : `${formatNumber(coverage.verified_taiex_sessions, 0)} 日`
  const barCountLabel = coverage.effective_bar_sessions == null ? '尚無可核實基準' : `${formatNumber(coverage.effective_bar_sessions, 0)} 日`
  const missing20Label = coverage.missing_bars_to_20 == null ? '尚無可核實基準' : coverage.missing_bars_to_20 > 0 ? `還缺 ${coverage.missing_bars_to_20} 日` : '已達成'
  const missing60Label = coverage.missing_bars_to_60 == null ? '尚無可核實基準' : coverage.missing_bars_to_60 > 0 ? `還缺 ${coverage.missing_bars_to_60} 日` : '已達成'
  const missingChipLabel = coverage.missing_chips_to_20 == null ? '尚無可核實基準' : coverage.missing_chips_to_20 > 0 ? `20 日還缺 ${coverage.missing_chips_to_20} 日` : '20 日已達成'
  return <section className="panel coverage-panel"><div className="section-head"><div><div className="eyebrow">研究資料覆蓋</div><h2>距離策略判斷還缺幾個有效交易日</h2></div><span className="small-note">基準 {baselineLabel}</span></div><div className="metric-row"><span>有效行情交易日</span><b>{barCountLabel}</b></div><div className="metric-row"><span>距離 20 日條件</span><b>{missing20Label}</b></div><div className="metric-row"><span>距離 60 日條件</span><b>{missing60Label}</b></div><div className="metric-row"><span>籌碼資料</span><b>{missingChipLabel}</b></div>{labels.length ? <div className="data-gap">目前原因：{labels.join('、')}</div> : <div className="small-note">目前沒有已知資料覆蓋缺口。</div>}<details className="technical-details"><summary>查看缺口日期與資料明細</summary><div className="small-note">20 日行情缺口：{coverage.missing_bar_dates_to_20.length ? coverage.missing_bar_dates_to_20.join('、') : '無'}</div><div className="small-note">60 日行情缺口：{coverage.missing_bar_dates_to_60.length ? coverage.missing_bar_dates_to_60.join('、') : '無'}</div><div className="small-note">20 日籌碼缺口：{coverage.missing_chip_dates_to_20.length ? coverage.missing_chip_dates_to_20.join('、') : '無'}</div></details></section>
}

// #519: one panel for the research action, its risk and time fold, and the tracking rows passed as children (DESIGN_SYSTEM §5 研究動作區).
export function ActionDetailPanel({ action, board, gap, children }: { action: ActionSummary | null; board?: StrategyBoard | null; gap?: { reasons: GapReason[] | undefined; missingFields: string[] } | null; children?: ReactNode }) {
  if (!action) return <section className="panel stock-action-detail"><div className="panel-head"><h2>研究動作</h2></div>{gap && <ResearchGapLine reasons={gap.reasons} missingFields={gap.missingFields} />}<div className="empty">尚無行動摘要。</div></section>
  const incomplete = ['data_insufficient', 'data_incomplete', 'insufficient_data'].includes(action.action_state)
  const instruction = action.display_instruction ?? action.action_instruction ?? actionLabel(action.action_state)
  // #519: one panel says a sentence once — the data-gap sentence the instruction already carries, and the primary reason
  // that is one of the gap causes, are not repeated (UI_COPY_SPEC §8.2 研究動作區).
  const fullGap = incomplete ? productActionReasonLabel(action.data_gap ?? '研究資料尚未完整，尚不能計算進場、失效與目標價。') : null
  const gapNote = fullGap && !instruction.includes(fullGap) ? fullGap : null
  const primary = action.primary_reason?.label
  const showPrimary = Boolean(primary) && !(gap?.reasons ?? []).some((reason) => reason.label === primary)
  const actionTitle = incomplete ? incompleteActionLabel(action.gap_reasons) : action.display_action ?? actionLabel(action.action_state)
  const detailReasons = action.display_reasons ?? action.reasons
  const showLevels = ['conditional_entry', 'wait_breakout', 'wait_pullback', 'hold_observe', 'reduce_exit'].includes(action.action_state)
  // #648: the same set as a strategy board row is written once, in the board; a pointer replaces the grid here.
  const levelsInBoard = showLevels && boardLevelsRow(board, action) !== null
  return <section className="panel stock-action-detail" aria-labelledby="stock-action-title">
    <div className="panel-head"><h2 id="stock-action-title">研究動作</h2><QualityBadge kind="research" status={action.data_quality} notApplicable={incomplete && gapNotApplicable(action.gap_reasons)} /></div>
    <div className="action-detail-summary"><strong>{actionTitle}</strong><span className="action-detail-instruction">{instruction}</span>{showPrimary && <span>{primary}</span>}</div>
    {action.position_quantity_status === 'unknown' && <div className="small-note"><span className="pill ambiguous">庫存數量待核實</span> 請先核對原記錄，再確認持倉狀態。</div>}
    {gap ? <ResearchGapLine reasons={gap.reasons} missingFields={gap.missingFields} note={gapNote} /> : gapNote && <div className="data-gap">{gapNote}</div>}
    <details className="technical-details"><summary>{levelsInBoard ? '查看風險提醒與時間' : '查看風險提醒、時間與價位'}</summary>
      <ProductTimeSummary time={action.product_time} fallbackDate={action.data_cutoff} fallbackEarliestDate={action.earliest_execution_date} />
      {levelsInBoard && <div className="small-note stock-detail-levels-ref" data-levels-ref>{LEVELS_IN_BOARD_TEXT}</div>}
      {showLevels && !levelsInBoard && <div className="level-grid stock-detail-levels">
        {action.trigger_price != null && <div><span>{levelFieldLabel('trigger_price', action.level_semantics)}</span><b className="level-entry">{formatNumber(action.trigger_price)}</b></div>}
        {action.entry_low != null && <div><span>{levelFieldLabel('entry_low', action.level_semantics)}</span><b className="level-entry">{formatNumber(action.entry_low)}</b></div>}
        {action.entry_high != null && <div><span>{levelFieldLabel('entry_high', action.level_semantics)}</span><b className="level-entry">{formatNumber(action.entry_high)}</b></div>}
        {action.invalid_price != null && <div><span><Term id="support">{levelFieldLabel('invalid_price', action.level_semantics)}</Term></span><b className="level-stop">{formatNumber(action.invalid_price)}</b></div>}
        {action.target_1 != null && <div><span><Term id="target">{levelFieldLabel('target_1', action.level_semantics)}</Term></span><b className="level-target">{formatNumber(action.target_1)}</b></div>}
        {action.risk_reward != null && <div><span><Term id="rr">風險報酬比</Term></span><b>{formatNumber(action.risk_reward)} 倍</b></div>}
      </div>}
      {detailReasons.length > 0 && <ul className="reason-list">{detailReasons.map((reason) => <li key={reason}>{action.display_reasons ? reason : productActionReasonLabel(reason)}</li>)}</ul>}
      {action.conflicts.length > 0 && <div className="warning-box">{action.conflicts.join('；')}</div>}
      {/* Issue 729: only another day and unverified level semantics are written; the pointer to 資料來源 left the page. */}
      <UnlessPageDate date={action.data_cutoff}><div className="small-note">資料日：{formatTaiwanDateTime(action.data_cutoff, true)}</div></UnlessPageDate>
      {!isVerifiedLevelSemantics(action.level_semantics) && <div className="small-note">價位語意：{levelSemanticsLabel(action.level_semantics)}</div>}
    </details>
    {children && <div className="action-detail-plan">{children}</div>}
  </section>
}

export function StockEventList({ events }: { events: InstrumentDetail['events'] }) {
  return <>
    {events.length > 0 && <section className="panel stock-event-list"><h2>官方事件紀錄</h2><div className="event-list">{events.map((item, index) => { const displayTitle = officialEventDisplayTitle(item.title, item.type); return <article className="event-item" key={`${item.date}-${item.type}-${index}`}><div className="small-note">事件日 {formatTaiwanDateTime(item.date, true)} · 來源 {sourceLabel(item.source)}</div><strong>{displayTitle}</strong>{item.description && <p>{item.description}</p>}{displayTitle !== (item.title || item.type || '官方事件') && <details className="technical-details"><summary>資料來源</summary><div>原始標題：{item.title || '—'} · 原始類型：{item.type || '—'}</div><div>資料截至：{formatTaiwanDateTime(item.data_as_of, true)}</div></details>}</article> })}</div></section>}
  </>
}

// /actions/:exchange/:symbol is the stock page's research tab (#278); old links keep working.
export function actionDetailRedirectPath(exchange: string, symbol: string): string {
  return stockResearchPath(exchange, symbol)
}

function ActionDetailRedirect() {
  const { exchange = '', symbol = '' } = useParams()
  return <Navigate replace to={actionDetailRedirectPath(exchange, symbol)} />
}

// /actions became /watch (#493); its query and a plan anchor (#plan-<id>) carry over, so old links still land.
export function watchRedirectPath(search: string, hash: string): string {
  return '/watch' + search + hash
}

export function WatchRedirect() {
  const location = useLocation()
  return <Navigate replace to={watchRedirectPath(location.search, location.hash)} />
}

type ActionFilterState = { q?: string; view: ActionView; include_etf?: boolean }

export const actionRequestFilters = ({ search, view, includeEtf }: ActionFilterParams): ActionFilterState => ({ q: search || undefined, view, include_etf: includeEtf || undefined })

// 我的追蹤's first-page request (one query key per filter state; Issue 1667 counts its requests on a return).
export function actionsFirstPageQuery(filters: ActionFilterState) {
  return {
    queryKey: ['actions', filters] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => getActions({ ...filters, limit: ACTIONS_PAGE_LIMIT }, { signal }),
  }
}


type TierCursors = Record<number, Array<string | null>>

// The tiers' requested pages kept in the history entry (a back or a reload of the entry brings them); anything else reads
// as none.
export function tierCursorsFromState(state: unknown): TierCursors {
  const value = (state as { tierCursors?: unknown } | null)?.tierCursors
  if (!value || typeof value !== 'object') return {}
  const cursors: TierCursors = {}
  for (const [tier, list] of Object.entries(value)) {
    if (/^[0-9]+$/.test(tier) && Array.isArray(list) && list.every((cursor) => cursor === null || typeof cursor === 'string')) cursors[Number(tier)] = list
  }
  return cursors
}

// 我的追蹤 (/watch, formerly the action centre; action_tier_v1, UI_COPY_SPEC §5): one first-page request for the counts
// and the top rows; each tier's 顯示更多 pages that tier only.
export function ActionsPage() {
  // Issue 1667: the search and filters are in the URL, the tiers' 顯示更多 pages in the history entry's state, so the
  // back button from a stock page shows the same rows from the cache.
  const [searchParams, setSearchParams] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { search, view, includeEtf } = actionFiltersFromSearch(searchParams, SEARCH_MAX_LENGTH)
  const [draft, setDraft] = useState(search)
  useEffect(() => { setDraft(search) }, [search])
  // Requested tier pages: per tier, the cursor of each page (null for the tier's first page).
  const tierCursors = tierCursorsFromState(location.state)
  const setTierCursors = (update: (current: TierCursors) => TierCursors) => {
    const next = update(tierCursors)
    if (next !== tierCursors) navigate({ pathname: location.pathname, search: location.search, hash: location.hash }, { replace: true, state: { tierCursors: next } })
  }
  // A filter change replaces the entry and starts every tier again from its first rows (the state is not carried).
  const showFilters = (next: Partial<ActionFilterParams>) => setSearchParams(actionFiltersSearch({ search, view, includeEtf, ...next }), { replace: true })
  const filters = actionRequestFilters({ search, view, includeEtf })
  const query = useQuery(actionsFirstPageQuery(filters))
  // A tier with rows but none on the first page shows its first rows on load (#301 review M2); 顯示更多 continues after them.
  const previews = query.data ? previewTiers(query.data) : []
  const requested = [
    ...previews.map((tier) => ({ tier, cursor: null, limit: ACTION_TIER_PREVIEW, preview: true })),
    ...Object.entries(tierCursors).flatMap(([tier, cursors]) => cursors.map((cursor) => ({ tier: Number(tier), cursor, limit: ACTIONS_PAGE_LIMIT, preview: false }))),
  ]
  const tierQueries = useQueries({
    queries: requested.map(({ tier, cursor, limit, preview }) => ({
      queryKey: ['actions', filters, 'tier', tier, preview ? 'preview' : cursor],
      queryFn: ({ signal }) => getActions({ ...filters, tier, cursor: cursor ?? undefined, limit }, { signal }),
    })),
  })
  const tierPages: Record<number, ActionsResponse[]> = {}
  const loadingTiers = new Set<number>()
  requested.forEach(({ tier }, index) => {
    const result = tierQueries[index]
    if (result?.data) (tierPages[tier] ??= []).push(result.data)
    if (result?.isLoading) loadingTiers.add(tier)
  })
  const submit = (value = draft.trim()) => showFilters({ search: value })
  const clear = () => { setDraft(''); showFilters({ search: '' }) }
  const lastPage = (tier: number) => tierPages[tier]?.[tierPages[tier].length - 1]
  const canLoadMore = (tier: number) => (!tierCursors[tier] && !previews.includes(tier)) || loadingTiers.has(tier) || Boolean(lastPage(tier)?.meta.next_cursor)
  const loadMore = (tier: number) => setTierCursors((current) => {
    const cursors = current[tier]
    const next = lastPage(tier)?.meta.next_cursor
    // After a preview the next page starts where the preview ended.
    if (!cursors) return previews.includes(tier) ? (next ? { ...current, [tier]: [next] } : current) : { ...current, [tier]: [null] }
    return next && !cursors.includes(next) ? { ...current, [tier]: [...cursors, next] } : current
  })
  return <div className="page actions-page">
    {/* Issue 732 (4-9): the title has no 說明 fold; the purpose and the hidden-row note left the page. */}
    <section className="page-title">
      <div className="eyebrow">追蹤與提醒</div>
      <div className="watch-title-row">
        <h1>我的追蹤</h1>
      </div>
      <div className="filter-row"><SearchBox draft={draft} query={search} placeholder="搜尋代號或名稱" onDraftChange={setDraft} onSubmit={submit} onClear={clear} /></div>
      {query.data && <ActionFilters summary={query.data.summary} view={view} includeEtf={includeEtf} searching={Boolean(search)} onViewChange={(next) => showFilters({ view: next })} onIncludeEtfChange={(next) => showFilters({ includeEtf: next })} />}
    </section>
    <PortfolioSubsection />
    <TrackingSection part="open" />
    <QueryState loading={query.isLoading} error={query.error} onRetry={() => void query.refetch()}>{query.data && <>
      {(query.data.summary.held_unknown ?? 0) > 0 && <p className="small-note">庫存數量待核實 {query.data.summary.held_unknown?.toLocaleString()} 筆；這些記錄尚未計入已核實持倉。</p>}
      <ActionTierList sections={tierSections(query.data, tierPages)} loadingTiers={loadingTiers} canLoadMore={canLoadMore} onMore={loadMore} />
    </>}</QueryState>
    <TrackingSection part="closed" />
  </div>
}

type PortfolioDraft = { symbol: string; exchange: string; unit: ShareUnit; quantity: string; average_cost: string; stop_price: string }

const emptyPortfolioDraft: PortfolioDraft = { symbol: '', exchange: '', unit: 'lot', quantity: '', average_cost: '', stop_price: '' }

export function PortfolioSubsection() {
  const query = useQuery({ queryKey: ['portfolio-subsection'], queryFn: ({ signal }) => getPortfolio({ page: 1, page_size: 20 }, { signal }) })
  const [draft, setDraft] = useState<PortfolioDraft>(emptyPortfolioDraft)
  const [busy, setBusy] = useState<number | 'save' | null>(null)
  const [message, setMessage] = useState('')
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!draft.symbol.trim() || !draft.quantity) { setMessage('請輸入代號與數量。'); return }
    let payload: PositionInput
    try {
      payload = { symbol: draft.symbol.trim(), exchange: draft.exchange || undefined, unit: draft.unit,
        quantity: positionQuantityFromText(draft.unit, draft.quantity),
        average_cost: portfolioValueFromText(draft.average_cost, '平均成本'),
        stop_price: portfolioValueFromText(draft.stop_price, '停損價') }
    } catch (error) { setMessage(error instanceof Error ? error.message : '請核對庫存輸入。'); return }
    setBusy('save'); setMessage('')
    try { await upsertPortfolio(payload); await query.refetch(); setDraft(emptyPortfolioDraft); setMessage('庫存已保存。') } catch (error) { setMessage(error instanceof Error ? error.message : '保存失敗。') } finally { setBusy(null) }
  }
  const remove = async (id: number) => {
    if (busy !== null) return
    setBusy(id); setMessage('')
    try { await deletePortfolio(id); await query.refetch(); setMessage('庫存已刪除。') } catch (error) { setMessage(error instanceof Error ? error.message : '刪除失敗。') } finally { setBusy(null) }
  }
  const editor = <details className="portfolio-editor"><summary>新增庫存</summary><p className="small-note">每張為 1,000 股，可輸入整數張或零股股數。</p><form className="inline-form" onSubmit={save}><input aria-label="庫存代號" placeholder="代號" value={draft.symbol} onChange={(event) => setDraft({ ...draft, symbol: event.target.value })} /><select aria-label="交易所" className="filter-select" value={draft.exchange} onChange={(event) => setDraft({ ...draft, exchange: event.target.value })}><option value="">交易所</option><option value="TWSE">上市（TWSE）</option><option value="TPEx">上櫃（TPEx）</option></select><select aria-label="交易單位" className="filter-select" value={draft.unit} onChange={(event) => setDraft({ ...draft, unit: event.target.value as ShareUnit })}><option value="lot">單位：張</option><option value="odd_lot">單位：零股</option></select><input aria-label={draft.unit === 'lot' ? '張數' : '股數'} type="text" inputMode="numeric" placeholder={draft.unit === 'lot' ? '張數' : '股數'} value={draft.quantity} onChange={(event) => setDraft({ ...draft, quantity: event.target.value })} /><input aria-label="平均成本／每股" type="text" inputMode="decimal" placeholder="平均成本／每股" value={draft.average_cost} onChange={(event) => setDraft({ ...draft, average_cost: event.target.value })} /><input aria-label="停損價" type="text" inputMode="decimal" placeholder="停損價" value={draft.stop_price} onChange={(event) => setDraft({ ...draft, stop_price: event.target.value })} /><button type="submit" className="secondary-button" disabled={busy !== null}>{busy === 'save' ? '儲存中…' : '儲存'}</button></form></details>
  const notice = message && <div className="small-note">{message}</div>
  // Without holdings the section is one line (DESIGN_SYSTEM §5 庫存一行), so the tiers start on the first screen.
  if (!query.data?.items.length) return <section className="card portfolio-line"><div className="portfolio-line-head"><h2>我的庫存</h2><div className="small-note">{query.isLoading ? '庫存載入中…' : query.error ? '庫存暫時無法載入，請稍後重新整理。' : '尚未建立庫存。'}</div></div>{editor}{notice}</section>
  return <section className="panel portfolio-subsection"><div className="section-head"><div><div className="eyebrow">行動優先級</div><h2>我的庫存</h2></div></div>{editor}{notice}<div className="position-list">{query.data.items.map((position) => <div className="position-card" key={position.id}><div className="position-head"><Link className="symbol-link" to={'/stocks/' + encodeURIComponent(position.instrument?.exchange ?? '') + '/' + encodeURIComponent(position.instrument?.symbol ?? '')}>{position.instrument?.symbol ?? '—'} {position.instrument?.name ?? ''}</Link><button type="button" className="delete-button" disabled={busy !== null} onClick={() => remove(position.id)}>{busy === position.id ? '刪除中…' : '刪除'}</button></div><div className="position-quantity"><div>持有 {formatShareQuantity(position.shares, position.shares_exact)}</div></div><div className="small-note">平均成本（報價幣別元／股） {formatPortfolioValue(position.average_cost, position.portfolio_value_status, 'average_cost')} · 停損價（報價幣別元／股） {formatPortfolioValue(position.stop_price, position.portfolio_value_status, 'stop_price')} · 收盤狀態 {formatPortfolioClose(position.portfolio_quote)} · 市值（報價幣別元） {formatPositionValuation(position.market_value, position.valuation_status, 'market_value')} · 未實現損益（報價幣別元） {formatPositionValuation(position.unrealized_pnl, position.valuation_status, 'unrealized_pnl')}</div>
        <details className="portfolio-quote-review" style={{ overflowWrap: 'anywhere' }}><summary>本地行情與試算</summary>
          <div className="small-note">本地收盤讀值（報價幣別元／股） {formatPortfolioClose(position.portfolio_quote, true)}</div>
          <div className="small-note">記錄來源 {formatQuoteRecord(position.portfolio_quote, 'source')} · 記錄日期 {formatQuoteRecord(position.portfolio_quote, 'date')}</div>
          <div className="small-note">市值本地試算（報價幣別元） {formatLocalPositionValuation(position.market_value, position.valuation_status, 'market_value')}</div>
          <div className="small-note">未實現損益本地試算（報價幣別元） {formatLocalPositionValuation(position.unrealized_pnl, position.valuation_status, 'unrealized_pnl')}</div>
        </details></div>)}</div></section>
}

function ResearchBacktestPage() {
  const query = useQuery<BacktestSummary>({ queryKey: ['backtest-summary'], queryFn: () => getBacktestSummary() })
  return <QueryState loading={query.isLoading} error={query.error} onRetry={() => void query.refetch()}>{query.data && <div className="page"><PageTitle eyebrow="研究詳細" title="技術回測" description="此頁只呈現固定規則的技術驗證；樣本不足時不輸出勝率或採用結論。" />{query.data.run ? <><div className="source-banner"><strong>{statusLabel(query.data.run.status)}</strong>{backtestStartedText(query.data.run) && <span>{backtestStartedText(query.data.run)}</span>}<span>資料截至 {formatTaiwanDateTime(query.data.run.data_as_of, true)}</span><QualityBadge status={query.data.run.assessment} /><span>可行動樣本 {query.data.run.zero_actionable_count}</span><span>{backtestTrackingLabel(query.data.run.tracking_version)}</span></div><BacktestTable groups={query.data.groups} /></> : <div className="empty panel">尚無回測紀錄。</div>}</div>}</QueryState>
}

function readMetadataRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function readMetadataList(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function BackfillCoveragePage() {
  const runs = useQuery({ queryKey: ['backfill-runs'], queryFn: () => getBackfillRuns({ page: 1, page_size: 10 }) })
  const coverage = useQuery({ queryKey: ['coverage'], queryFn: () => getCoverage() })
  const error = runs.error ?? coverage.error
  if (runs.isLoading || coverage.isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />
  const latest = runs.data?.items[0]
  const metadata = latest?.metadata ?? {}
  const manifest = readMetadataRecord(metadata.coverage_manifest_summary)
  const targets = readMetadataRecord(metadata.coverage_targets)
  const requested = readMetadataList(metadata.requested_calendar_dates).length
  const verified = readMetadataList(metadata.verified_trading_sessions).length
  const extensions = readMetadataList(metadata.extension_dates).length
  const skipped = readMetadataList(metadata.skipped_non_trading).length
  // A run from before #479 has no target_sessions: its target is the cap.
  const target = typeof metadata.target_sessions === 'number' ? metadata.target_sessions : typeof targets.ohlcv_taiex_sessions === 'number' ? targets.ohlcv_taiex_sessions : 65
  const closures = readMetadataList(metadata.confirmed_non_trading_dates).length
  const summary = coverage.data?.summary
  const coverageStatus = summary?.coverage_status ?? coverage.data?.baseline?.status ?? 'unknown'
  const coverageBadge = coverageStatus === 'manifest' ? 'complete' : coverageStatus === 'snapshot' ? 'official_snapshot' : 'unknown'
  return <div className="page"><PageTitle eyebrow="研究詳細" title="官方資料回補與覆蓋度" description="此頁只讀取回補稽核紀錄與目前資料覆蓋度，不提供直接啟動正式回補的操作。"><Link className="text-link" to="/system/data-quality">前往系統資料品質</Link></PageTitle><section className="panel"><div className="section-head"><div><h2>最近一次回補</h2><div className="small-note">回補由受控工作流程執行，日期與來源均保留稽核紀錄。</div></div>{latest && <QualityBadge status={latest.status} />}</div>{latest ? <div className="metric-grid"><div className="metric-card"><span>日期範圍</span><b>{latest.metadata.start_date as string}～{latest.metadata.end_date as string}</b></div><div className="metric-card"><span>原定日曆日期</span><b>{requested} 日</b></div><div className="metric-card"><span>已驗證交易日</span><b>{backfillSessionsLabel(verified, target, closures)}</b></div><div className="metric-card"><span>延伸補抓</span><b>{extensions} 日</b></div><div className="metric-card"><span>明確休市／無資料</span><b>{skipped} 日</b></div><div className="metric-card"><span>覆蓋目標</span><b>{manifest.target_met === true ? '已達成' : '尚未達成'}</b></div></div> : <div className="empty">尚無官方回補稽核紀錄。</div>}{latest?.error && <div className="data-gap">最近一次狀態說明：{latest.error}</div>}</section><section className="panel"><div className="section-head"><div><h2>目前市場資料覆蓋度</h2><div className="small-note">{summary?.baseline_message ?? coverage.data?.baseline?.message ?? '尚無可核實的官方交易日基準。'}</div></div>{summary && <QualityBadge kind="generic" status={coverageBadge} />}</div>{summary?.coverage_status === 'unknown' ? <div className="empty">尚未建立回補涵蓋基準；因此不計算全市場缺口原因。請先由受控流程產生回補稽核紀錄。</div> : summary ? <><CoverageSummaryMetrics summary={summary} snapshot={coverageStatus === 'snapshot'} /><div className="small-note">回補目標：{summary.target_met === null ? '尚無回補稽核基準' : summary.target_met ? '已達成' : '尚未達成'}；事件資料：{summary.verified_event_sessions} 個已核實查詢日。</div></> : <div className="empty">尚無覆蓋度摘要。</div>}</section><section className="panel"><h2>回補紀錄</h2>{runs.data?.items.length ? <BackfillRunTable runs={runs.data.items} /> :<div className="empty">尚無回補紀錄。</div>}</section></div>
}

function SystemDataPage() {
  const quality = useQuery({ queryKey: ['quality'], queryFn: () => getDataQuality({ page: 1, page_size: 30 }) })
  const raw = useQuery({ queryKey: ['raw'], queryFn: () => getRawPayloads({ page: 1, page_size: 30 }) })
  const runs = useQuery({ queryKey: ['runs'], queryFn: () => getIngestionRuns({ page: 1, page_size: 20 }) })
  const strategies = useQuery({ queryKey: ['strategies'], queryFn: () => getStrategies({ page: 1, page_size: 20 }) })
  const error = quality.error ?? raw.error ?? runs.error ?? strategies.error
  if (quality.isLoading || raw.isLoading || runs.isLoading || strategies.isLoading) return <Loading />
  if (error) return <ErrorBox error={error} />
  return <div className="page"><PageTitle eyebrow="系統頁" title="資料品質" description="管理型檢視：原始資料、擷取工作、資料品質與固定規則設定快照。"><div className="source-banner"><strong>官方資料</strong><span>此頁不在主導航，供稽核使用。</span></div><Link className="text-link" to="/research/coverage">查看官方資料回補與覆蓋度</Link></PageTitle><section className="panel"><h2>擷取狀態</h2><IngestionRunTable rows={runs.data?.items ?? []} /></section><section className="panel"><h2>原始來源</h2><RawTable rows={raw.data?.items ?? []} /></section><section className="panel"><h2>資料品質</h2><QualityTable rows={quality.data?.items ?? []} /></section><section className="panel"><h2>策略版本</h2><StrategyVersionList items={strategies.data?.items ?? []} variant="condition" labelFor={strategyLabel} badgeFor={(item) => <QualityBadge status={item.active ? 'complete' : 'inactive'} />} /></section></div>
}

const RAW_COLUMNS: ReadonlyArray<Column<RawPayload>> = [
  { key: 'collected', header: '擷取時間', cell: (row) => row.collected_at ?? '—' },
  { key: 'run', header: '資料批次', num: true, cell: (row) => formatTableNumber(row.ingestion_run_id, 0) },
  { key: 'source', header: '來源', cell: (row) => sourceLabel(row.source) },
  { key: 'date', header: '資料日', cell: (row) => row.data_as_of ?? '—' },
  { key: 'endpoint', header: '來源位置', cell: (row) => row.endpoint },
  { key: 'sha', header: '內容校驗碼', cellClassName: 'hash-cell', cell: (row) => row.sha256 ?? '—' },
]

export function RawTable({ rows }: { rows: RawPayload[] }) {
  if (!rows.length) return <div className="empty">尚無原始來源資料。</div>
  return <DataTable columns={RAW_COLUMNS} rows={rows} rowKey={(row) => row.id} />
}

type BacktestGroup = BacktestSummary['groups'][number]
const BACKTEST_COLUMNS: ReadonlyArray<Column<BacktestGroup>> = [
  { key: 'strategy', header: '策略', cell: (row) => `${strategyLabel(row.strategy)} · 規則版本 ${row.version}` },
  { key: 'type', header: '類型', cell: (row) => instrumentTypeLabel(row.instrument_type) },
  { key: 'horizon', header: '期限（交易日）', num: true, cell: (row) => formatTableNumber(row.horizon, 0) },
  { key: 'sample', header: '樣本（筆）', num: true, cell: (row) => formatTableNumber(row.sample, 0) },
  { key: 'comparable', header: '可比（筆）', num: true, cell: (row) => formatTableNumber(row.comparable, 0) },
  { key: 'incomparable', header: '不可比（筆）', num: true, cell: (row) => formatTableNumber(row.incomparable, 0) },
  { key: 'assessment', header: '評估', cell: (row) => <QualityBadge status={row.assessment} /> },
]

export function BacktestTable({ groups }: { groups: BacktestGroup[] }) {
  return <DataTable note="期限為訊號日之後的交易日數；樣本、可比與不可比的單位為筆。空白表示未提供資料或數值待核實。" columns={BACKTEST_COLUMNS} rows={groups} rowKey={backtestGroupKey} />
}

const BACKFILL_COLUMNS: ReadonlyArray<Column<BackfillRun>> = [
  { key: 'updated', header: '更新時間', cell: (run) => formatTaiwanDateTime(run.updated_at) },
  { key: 'range', header: '資料範圍', cell: (run) => `${run.metadata.start_date as string}～${run.metadata.end_date as string}` },
  { key: 'status', header: '狀態', cell: (run) => <QualityBadge status={run.status} /> },
  { key: 'records', header: '資料量（筆）', num: true, cell: (run) => formatTableNumber(run.records, 0) },
  { key: 'error', header: '錯誤', cell: (run) => run.error ?? '—' },
]

export function BackfillRunTable({ runs }: { runs: BackfillRun[] }) {
  return <DataTable note="資料量單位：筆。空白表示未提供資料或數值待核實。" columns={BACKFILL_COLUMNS} rows={runs} rowKey={(run) => run.id} />
}

const INGESTION_COLUMNS: ReadonlyArray<Column<IngestionRun>> = [
  { key: 'updated', header: '更新', cell: (run) => formatTaiwanDateTime(run.updated_at) },
  { key: 'source', header: '來源', cell: (run) => sourceLabel(run.source) },
  { key: 'date', header: '資料日', cell: (run) => run.run_date },
  { key: 'status', header: '狀態', cell: (run) => <QualityBadge status={run.status} /> },
  { key: 'records', header: '資料量（筆）', num: true, cell: (run) => formatTableNumber(run.records, 0) },
  { key: 'asOf', header: '資料截至', cell: (run) => formatTaiwanDateTime(run.data_as_of, true) },
  { key: 'error', header: '錯誤', cell: (run) => run.error ?? '—' },
]

export function IngestionRunTable({ rows }: { rows: IngestionRun[] }) {
  return <DataTable note="資料量單位：筆。空白表示未提供資料或數值待核實。" columns={INGESTION_COLUMNS} rows={rows} rowKey={(run) => run.id} />
}

function QualityTable({ rows }: { rows: DataQualityRow[] }) {
  if (!rows.length) return <div className="empty">尚無資料品質紀錄。</div>
  return <div className="quality-list">{rows.map((row) => <div className="quality-line" key={row.entity_key + row.as_of_date}><span>{row.as_of_date} · {row.entity_key}</span><QualityBadge status={row.status} /><span>{row.missing_fields.map(fieldLabel).join('、') || '完整'}</span></div>)}</div>
}

function ResearchStrategiesPage() {
  const query = useQuery({ queryKey: ['strategies'], queryFn: () => getStrategies({ page: 1, page_size: 50 }) })
  return <QueryState loading={query.isLoading} error={query.error} onRetry={() => void query.refetch()}>{query.data && <div className="page"><PageTitle eyebrow="研究詳細" title="策略版本" description="固定規則設定快照是稽核證據；產品行動摘要不改寫研究規則。" /><StrategyVersionList items={query.data.items} variant="panel" labelFor={strategyLabel} /></div>}</QueryState>
}

function GlossaryPage() {
  const query = useQuery<{ items: GlossaryTerm[] }>({ queryKey: ['glossary'], queryFn: () => getGlossary() })
  const terms = query.data?.items.length ? query.data.items : GLOSSARY
  return <QueryState loading={query.isLoading} error={query.error}><div className="page"><PageTitle eyebrow="用語" title="用語表" description="按 Enter／Space 或點擊任一詞彙開啟完整定義、用途、解讀方式與限制。" /><div className="glossary-grid">{terms.map((term) => <article className="panel" key={term.term_id}><h2><Term id={term.term_id}>{term.name.replaceAll('外陸資', '外資')}</Term></h2><p>{term.plain_definition.replaceAll('外陸資', '外資')}</p><div className="small-note">用途：{term.use}</div></article>)}</div></div></QueryState>
}

function NotFound() {
  return <div className="page"><div className="empty panel">找不到此頁。<Link className="text-link" to="/">回到今日名單</Link></div></div>
}

// Scripts loaded per route and per chart, kept in App.tsx so verify's scope rules read them as the shell's (Issue 1666; docs/spec/api_cache.md 前端). The home page's script holds neither
// the stock page nor ECharts: /market and /stocks/:exchange/:symbol load their page when opened, and the home lists'
// K-line card loads its code and its bars once its place is on screen.

const pageFallback = <div className="page"><Skeleton lines={4} /></div>

export const MarketRoute = deferredComponent(() => import('./market/MarketPage').then((module) => module.MarketPage), pageFallback, '大盤頁')
export const StockRoute = deferredComponent(() => import('./stock/StockPage').then((module) => module.StockPage), pageFallback, '個股頁')
// 個股比較 (Issue 1670): its own script, opened from the entries or a shared URL.
export const CompareRoute = deferredComponent(() => import('./compare/ComparePage').then((module) => module.ComparePage), pageFallback, '比較頁')
// AI 推薦逐筆 (Issue 1671): its own script, opened from the AI list and the AI tracking plans.
export const AiTraceRoute = deferredComponent(() => import('./aiTrace/AiTracePage').then((module) => module.AiTracePage), pageFallback, 'AI 推薦逐筆頁')
// 選股工作台 (Issue 1711): its own script, opened from the today page's 熱門族群 and the theme page; not in the navbar.
export const WorkbenchRoute = deferredComponent(() => import('./workbench/WorkbenchPage').then((module) => module.WorkbenchPage), pageFallback, '選股工作台')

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

export type DeferredChartProps = (
  | { kind: 'candidate'; item: CandidateItem }
  | { kind: 'mainstream'; item: Pick<MainstreamItem, 'instrument'> }
  | { kind: 'ai'; pick: AiListPick }
) & { eager?: boolean }

// The home lists' K-line card (today/CandidateChart, candidates/MainstreamChart). On a wide page the side card is drawn
// once its place is on screen; eager (a narrow row the user opened) draws it now — the tap asked for it.
export function DeferredChart(props: DeferredChartProps) {
  const chart = props.kind === 'candidate'
    ? <CandidateChart item={props.item} />
    : props.kind === 'mainstream'
      ? <MainstreamChart item={props.item} />
      : <AiPickChart pick={props.pick} />
  return props.eager ? chart : <WhenVisible placeholder={chartSlot}>{chart}</WhenVisible>
}

// Loads every deferred script now (the tests, before a server render of a route).
export function preloadRoutes() {
  return Promise.all([MarketRoute.preload(), StockRoute.preload(), CompareRoute.preload(), AiTraceRoute.preload(), WorkbenchRoute.preload(), CandidateChart.preload(), AiPickChart.preload(), MainstreamChart.preload()])
}

const trackingClient: TrackingClient = { plans: getTrackingPlans, plan: getTrackingPlan, add: addTrackingPlan, cancel: cancelTrackingPlan }

// Every route in one table, so a test can tell a redirect (/actions) from a page rendered in place (#493 review).
export const APP_ROUTES: ReadonlyArray<{ path: string; element: ReactElement }> = [
  { path: '/', element: <TodayPage /> },
  { path: '/market', element: <MarketRoute /> },
  { path: '/news/:newsId', element: <NewsDetailPage /> },
  { path: '/news', element: <NewsPage /> },
  { path: '/themes', element: <ThemesPage /> },
  { path: '/themes/:themeId', element: <ThemePage /> },
  { path: '/stocks', element: <StocksPage /> },
  { path: '/stocks/:exchange/:symbol', element: <StockRoute /> },
  { path: '/compare', element: <CompareRoute /> },
  { path: '/ai-picks', element: <AiTraceRoute /> },
  { path: '/workbench', element: <WorkbenchRoute /> },
  { path: '/watch', element: <ActionsPage /> },
  { path: '/actions', element: <WatchRedirect /> },
  { path: '/actions/:exchange/:symbol', element: <ActionDetailRedirect /> },
  { path: '/strategy', element: <StrategyPage /> },
  { path: '/system', element: <SystemPage /> },
  { path: '/system/data-quality', element: <SystemDataPage /> },
  { path: '/system/perf', element: <PerfPage /> },
  { path: '/research/backtest', element: <ResearchBacktestPage /> },
  { path: '/research/coverage', element: <BackfillCoveragePage /> },
  { path: '/research/strategies', element: <ResearchStrategiesPage /> },
  { path: '/glossary', element: <GlossaryPage /> },
  { path: '*', element: <NotFound /> },
]

export default function App() {
  return <TrackingClientProvider value={trackingClient}><Shell><Routes>
    {APP_ROUTES.map((route) => <Route key={route.path} path={route.path} element={route.element} />)}
  </Routes></Shell></TrackingClientProvider>
}
