import type {
  BacktestSummary,
  BackfillRun,
  CandidatesResponse,
  AiListKind,
  AiListResponse,
  CoverageReport,
  Dashboard,
  HomeHoldings,
  HomeSummary,
  MainstreamResponse,
  H2Response,
  X4Response,
  DataDate,
  ActionSummary,
  ActionsResponse,
  ActionView,
  CursorPage,
  DataQualityRow,
  EventListRow,
  GroupDetail,
  GroupRow,
  IngestionRun,
  Instrument,
  InstrumentDetail,
  NewsItem,
  GlossaryTerm,
  StockBarsInterval,
  StockBarsResponse,
  StockDirectoryRow,
  ThemeBoard,
  ThemeBoardResponse,
  ThemeHeatResponse,
  ThemeDetail,
  ThemeMembersResponse,
  Paginated,
  Position,
  PositionInput,
  RawPayload,
  Signal,
  StrategyRow,
  SignalTrackingResponse,
  AddPlanPayload,
  AddPlanResponse,
  TrackingPlanDetail,
  TrackingPlansResponse,
} from './types'

import { candidatesPath } from './candidates/candidates'
import { assertPortfolioValue } from './portfolioValues'
import { STOCK_BARS_LIMIT, stockBarsPath } from './stock/stockBars'
import { THEME_BOARD_LIMIT, themeBoardPath } from './themes/themeBoards'

const API_BASE = import.meta.env.VITE_API_BASE ?? 'http://127.0.0.1:8000/api'

// A non-2xx response; `code` is the API's string `detail` (e.g. a tracking plan rule code), when it has one.
export class ApiError extends Error {
  readonly status: number
  readonly code: string | null

  constructor(status: number, body: string) {
    super(`API ${status}: ${body}`)
    this.status = status
    let code: string | null = null
    try {
      const detail = (JSON.parse(body) as { detail?: unknown }).detail
      if (typeof detail === 'string') code = detail
    } catch {
      code = null
    }
    this.code = code
  }
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(API_BASE + path, signal ? { signal } : undefined)
  if (!response.ok) {
    throw new ApiError(response.status, await response.text())
  }
  return response.json() as Promise<T>
}

async function post<T>(path: string, payload: unknown): Promise<T> {
  const response = await fetch(API_BASE + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    throw new ApiError(response.status, await response.text())
  }
  return response.json() as Promise<T>
}

async function del<T>(path: string): Promise<T> {
  const response = await fetch(API_BASE + path, { method: 'DELETE' })
  if (!response.ok) {
    throw new Error(`API ${response.status}: ${await response.text()}`)
  }
  return response.json() as Promise<T>
}

type PageParams = { q?: string; page?: number; page_size?: number }

function queryString(params: Record<string, string | number | boolean | undefined>): string {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') query.set(key, String(value))
  })
  const encoded = query.toString()
  return encoded ? `?${encoded}` : ''
}

export const getDashboard = () => get<Dashboard>('/dashboard')
// The home page's header and market line, and its holding-risk alert, each alone (Issue 1665): neither waits for the dashboard.
export const getHomeSummary = () => get<HomeSummary>('/home/summary')
export const getHomeHoldings = () => get<HomeHoldings>('/home/holdings')
// The navbar's data date alone, the same as_of as /dashboard (Issue 601): pages other than home no longer load the dashboard for it.
export const getDataDate = () => get<DataDate>('/data-date')
// Without a date the API returns the latest candidate run; limit is 1–20 (default 20).
export const getCandidates = (date?: string, limit?: number) => get<CandidatesResponse>(candidatesPath(date, limit))
// The AI list (#1146): the latest session's, or the one before it with the reason the latest has none; status=missing without any.
// kind: the short or the hold list (#1232); the API's default is hold.
export const getAiList = (kind?: AiListKind, date?: string) => get<AiListResponse>(`/ai-list${queryString({ kind, date })}`)
// 每筆風險額度 (Issue 1508): a whole number of yuan; /ai-list reads it back as sizing.
export const saveRiskSetting = (perTradeRisk: number) => post<{ per_trade_risk: number }>('/settings/risk', { per_trade_risk: perTradeRisk })
export const clearRiskSetting = () => del<{ per_trade_risk: null }>('/settings/risk')
// 主流族群前 20 (#768): the latest stored list without a date.
export const getMainstream = (date?: string) => get<MainstreamResponse>(`/mainstream${queryString({ date })}`)
// 接近年高前 20 (#881/#882): the latest stored H2 list without a date; /api/strategy-lists/h2 is /api/h2 with the
// recent_picks of 「近 60 日入選過」 (#1021).
export const getH2 = (date?: string) => get<H2Response>(`/strategy-lists/h2${queryString({ date })}`)
// 盈餘殖利率前 20 (#1016/#1019): the latest stored X4 list without a date.
export const getX4 = (date?: string) => get<X4Response>(`/strategy-lists/x4${queryString({ date })}`)
export const getGroups = (params: PageParams = {}) =>
  get<Paginated<GroupRow>>(`/groups${queryString(params)}`)
export const getGroup = (id: string) => get<GroupDetail>(`/groups/${encodeURIComponent(id)}`)
export const getInstruments = (params: PageParams = {}) =>
  get<Paginated<Instrument>>(`/instruments${queryString(params)}`)
// Navbar suggestions (Issue 599): path from search.ts suggestionPath, the only request made while typing.
export const getInstrumentSuggestions = (path: string, signal: AbortSignal) =>
  get<Paginated<Instrument>>(path, signal).then((page) => page.items)
export const getInstrument = (symbol: string, exchange?: string) =>
  get<InstrumentDetail>(
    `/instruments/${encodeURIComponent(symbol)}${exchange ? `?exchange=${encodeURIComponent(exchange)}` : ''}`,
  )
export const getSignals = (
  params: PageParams & { status?: string; instrument_symbol?: string } = {},
) => get<Paginated<Signal>>(
  `/signals${queryString({
    q: params.q,
    page: params.page,
    page_size: params.page_size,
    status: params.status,
    instrument_symbol: params.instrument_symbol,
  })}`,
)
export const getEvents = (params: PageParams & { event_type?: string; exchange?: string } = {}) =>
  get<Paginated<EventListRow>>(
    `/events${queryString({
      q: params.q,
      page: params.page,
      page_size: params.page_size,
      event_type: params.event_type,
      exchange: params.exchange,
    })}`,
  )
export const getTrackingPlans = (params: { status?: 'open' | 'closed' | 'all'; page?: number; page_size?: number } = {}) =>
  get<TrackingPlansResponse>(`/tracking${queryString(params)}`)
export const getTrackingPlan = (planId: number) => get<TrackingPlanDetail>(`/tracking/plans/${planId}`)
export const addTrackingPlan = (payload: AddPlanPayload) =>
  post<AddPlanResponse>('/tracking', payload)
export const cancelTrackingPlan = (planId: number) =>
  post<{ plan: AddPlanResponse['plan'] }>(`/tracking/plans/${planId}/cancel`, {})
export const getTrackingSignal = (signalKey: string) =>
  get<SignalTrackingResponse>(`/tracking/${encodeURIComponent(signalKey)}`)
export const getPortfolio = (params: PageParams = {}) =>
  get<Paginated<Position>>(`/portfolio${queryString(params)}`)
export const upsertPortfolio = (payload: PositionInput) => {
  assertPortfolioValue(payload.average_cost, '平均成本')
  assertPortfolioValue(payload.stop_price, '停損價')
  assertPortfolioValue(payload.risk_budget, '風險額度')
  return post<Position>('/portfolio', payload)
}
export const deletePortfolio = (positionId: number) =>
  del<{ status: string; id: number }>(`/portfolio/${positionId}`)
export const getDataQuality = (params: PageParams & { entity_type?: string; status?: string } = {}) =>
  get<Paginated<DataQualityRow>>(
    `/data-quality${queryString({
      q: params.q,
      page: params.page,
      page_size: params.page_size,
      entity_type: params.entity_type,
      status: params.status,
    })}`,
  )
export const getRawPayloads = (params: PageParams & { ingestion_run_id?: number; source?: string } = {}) =>
  get<Paginated<RawPayload>>(
    `/raw-payloads${queryString({
      q: params.q,
      page: params.page,
      page_size: params.page_size,
      ingestion_run_id: params.ingestion_run_id,
      source: params.source,
    })}`,
  )
export const getIngestionRuns = (params: PageParams = {}) =>
  get<Paginated<IngestionRun>>(`/ingestion-runs${queryString(params)}`)
export const getStrategies = (params: PageParams = {}) =>
  get<Paginated<StrategyRow>>(`/strategies${queryString(params)}`)
export const getBacktestSummary = (runId?: number) =>
  get<BacktestSummary>(`/backtest/summary${runId ? `?run_id=${runId}` : ''}`)
export const getBackfillRuns = (params: PageParams & { status?: string } = {}) =>
  get<Paginated<BackfillRun>>(`/backfill-runs${queryString({
    q: params.q,
    page: params.page,
    page_size: params.page_size,
    status: params.status,
  })}`)
export const getBackfillRun = (runId: number) => get<BackfillRun>(`/backfill-runs/${runId}`)
export const getCoverage = (params: {
  start_date?: string
  end_date?: string
  scope?: string
  exchange?: string
  symbol?: string
} = {}) => get<CoverageReport>(`/coverage${queryString(params)}`)

export type CursorParams = {
  cursor?: string
  limit?: number
  q?: string
  category?: string
  symbol?: string
  theme_id?: string
  source_kind?: string
  impact_direction?: string
  time_consistency?: string
  state?: string
  held_only?: boolean
  watchlist_only?: boolean
  verified_only?: boolean
  view?: ActionView
  include_etf?: boolean
  tier?: number
}

export const getNews = (params: CursorParams = {}) =>
  get<CursorPage<NewsItem>>(`/news${queryString(params)}`)
export const getNewsDetail = (newsId: string) =>
  get<NewsItem>(`/news/${encodeURIComponent(newsId)}`)

export const getThemeBoard = (board: ThemeBoard, limit = THEME_BOARD_LIMIT) =>
  get<ThemeBoardResponse>(themeBoardPath(board, limit))


export const getThemeHeat = () => get<ThemeHeatResponse>('/theme-heat')

export const getTheme = (id: string) => get<ThemeDetail>(`/themes/${encodeURIComponent(id)}`)
export const getThemeMembers = (id: string, params: PageParams & { sort?: string } = {}) =>
  get<ThemeMembersResponse>(`/themes/${encodeURIComponent(id)}/members${queryString(params)}`)

// The q of /stocks, /instruments and /signals is at most this long; longer is a 422 (Issue 602).
export const SEARCH_MAX_LENGTH = 100
// /api/stocks sort values (Issue 602); the API answers any other value with a 422.
export type StockSort = 'type' | 'symbol' | 'name' | 'close_desc' | 'close_asc'
export const getStocks = (params: PageParams & { exchange?: string; instrument_type?: string; theme_id?: string; watchlist_only?: boolean; sort?: StockSort } = {}) =>
  get<{ items: StockDirectoryRow[]; meta: Record<string, unknown> }>(`/stocks${queryString(params)}`)

export const getStock = (exchange: string, symbol: string, asOf?: string) =>
  get<InstrumentDetail & { decision_summary: ActionSummary | null; news?: NewsItem[] }>(
    `/stocks/${encodeURIComponent(exchange)}/${encodeURIComponent(symbol)}${queryString({ as_of: asOf })}`,
  )

export const getStockBars = (exchange: string, symbol: string, interval: StockBarsInterval, limit = STOCK_BARS_LIMIT) =>
  get<StockBarsResponse>(stockBarsPath(exchange, symbol, interval, limit))

export const getActions = (params: CursorParams = {}) =>
  get<ActionsResponse>(`/actions${queryString(params)}`)

export const getAction = (exchange: string, symbol: string) =>
  get<{ decision_summary: ActionSummary }>(
    `/actions/${encodeURIComponent(exchange)}/${encodeURIComponent(symbol)}`,
  )

export const getGlossary = (params: { q?: string; category?: string } = {}) =>
  get<{ items: GlossaryTerm[]; meta: { version: string; total: number } }>(`/glossary${queryString(params)}`)
