// 個股比較 (Issue 1670; docs/spec/compare.md, UI_COPY_SPEC 個股比較): 2～5 stocks on one base date. The selection lives in
// the page URL only (?stocks=TWSE:2330,TPEx:6488&as_of=YYYY-MM-DD), never on the server. Kept free of React so the
// regression modules drive it under Node.

import { formatDay } from '../dates'
import { formatCanonicalShareLots, formatFixed, isVerifiedChipFlowSource } from '../units'
import type { CompareItem, CompareMetric, CompareMetricId, CompareResponse, CompareSectionId } from '../types'

export const COMPARE_MIN = 2
export const COMPARE_MAX = 5
export const COMPARE_PATH = '/compare'

export type StockKey = { exchange: string; symbol: string }

export function stockKeyText(key: StockKey): string {
  return `${key.exchange}:${key.symbol}`
}

// ?stocks= as the API reads it: EXCHANGE:SYMBOL joined by commas; malformed parts and repeats dropped, at most five kept.
export function parseStockKeys(value: string | null | undefined): StockKey[] {
  const keys: StockKey[] = []
  for (const part of (value ?? '').split(',')) {
    const [exchange, symbol, ...rest] = part.trim().split(':')
    if (rest.length || !exchange?.trim() || !symbol?.trim()) continue
    const key = { exchange: exchange.trim(), symbol: symbol.trim() }
    if (!keys.some((item) => stockKeyText(item) === stockKeyText(key))) keys.push(key)
  }
  return keys.slice(0, COMPARE_MAX)
}

export function comparePath(keys: readonly StockKey[], asOf?: string | null): string {
  const query = new URLSearchParams()
  if (keys.length) query.set('stocks', keys.map(stockKeyText).join(','))
  if (asOf) query.set('as_of', asOf)
  const encoded = query.toString().replace(/%3A/g, ':').replace(/%2C/g, ',')
  return encoded ? `${COMPARE_PATH}?${encoded}` : COMPARE_PATH
}

// The entry from a stock (directory row, list row, stock page): the page with this stock added to KEYS (the comparison
// the link was opened from, when there is one); a stock already in it or a sixth one changes nothing.
export function addToComparePath(stock: StockKey, keys: readonly StockKey[] = [], asOf?: string | null): string {
  const present = keys.some((key) => stockKeyText(key) === stockKeyText(stock))
  return comparePath(present || keys.length >= COMPARE_MAX ? keys : [...keys, stock], asOf)
}

export function removeFromComparePath(stock: StockKey, keys: readonly StockKey[], asOf?: string | null): string {
  return comparePath(keys.filter((key) => stockKeyText(key) !== stockKeyText(stock)), asOf)
}

export const COMPARE_EYEBROW = '個股比較'
export const COMPARE_TITLE = '同基準日比較'
export const BASE_DATE_LABEL = '基準日'
export const ADD_LABEL = '加入比較'
export const NOT_RECOMMENDATION = '並排列出數值，不排名、不建議哪一檔較好。'
export const MISSING_NOTE = '「—」表示無資料，下方寫原因；不以 0 代替。'

export function compareCountText(count: number): string {
  if (count === 0) return `尚未選股票：從個股目錄、名單或個股頁按「${ADD_LABEL}」，或在上方輸入代號，選 ${COMPARE_MIN}～${COMPARE_MAX} 檔。`
  if (count < COMPARE_MIN) return `再加 ${COMPARE_MIN - count} 檔就能比較（最多 ${COMPARE_MAX} 檔）。`
  return count >= COMPARE_MAX ? `已選 ${count} 檔（上限 ${COMPARE_MAX} 檔）` : `已選 ${count} 檔（最多 ${COMPARE_MAX} 檔）`
}

export const SECTION_LABELS: Record<CompareSectionId, string> = {
  relative_strength: '相對強弱',
  price_volume: '量價',
  chips: '籌碼',
  revenue: '營收',
  valuation: '估值',
  risk: '風險',
}

// Row names carry the unit (UI_COPY_SPEC §8.4), so a cell is only the number.
export const METRIC_LABELS: Record<CompareMetricId, string> = {
  rs_market_20d: '20 日相對大盤（%）',
  rs_group_20d: '20 日相對產業（%）',
  change_1d: '漲跌幅（%）',
  return_20d: '20 日漲跌幅（%）',
  volume_ratio_20d: '量比（對前 20 日均量，倍）',
  institutional_net_1d: '法人買賣超（張）',
  institutional_net_5d: '法人 5 日買賣超（張）',
  revenue_yoy: '月營收年增（%）',
  pe_ratio: '本益比（倍）',
  pb_ratio: '股價淨值比（倍）',
  dividend_yield: '殖利率（%）',
  volatility_20d: '20 日波動率（年化，%）',
  max_drawdown_60d: '60 日最大回撤（%）',
}

const SOURCE_NAMES: Record<string, string> = {
  twse: '臺灣證券交易所',
  tpex: '證券櫃檯買賣中心',
  twse_index: '臺灣證券交易所 加權指數',
  twse_index_ohlcv: '臺灣證券交易所 加權指數',
  twse_t86: '臺灣證券交易所 三大法人',
  tpex_3insti: '證券櫃檯買賣中心 三大法人',
  mops_t187ap05: '公開資訊觀測站 月營收',
  mops_t21sc03: '公開資訊觀測站 營業收入統計表',
  twse_bwibbu_d: '臺灣證券交易所 本益比、殖利率及股價淨值比',
  tpex_pe_qry_date: '證券櫃檯買賣中心 本益比、殖利率及股價淨值比',
  group_daily_scores: '族群分數（系統計算）',
}

// One stored source key ("twse", "twse_t86", "twse + twse_index_ohlcv") by name; an unlisted twse_… / tpex_… key by its
// exchange, any other as stored.
export function compareSourceLabel(source: string): string {
  return source
    .split(' + ')
    .map((part) => {
      const key = part.trim().toLowerCase()
      // An unlisted official feed by its exchange (twse_…, tpex_…); anything else as stored.
      return SOURCE_NAMES[key] ?? SOURCE_NAMES[key.split('_')[0]] ?? part.trim()
    })
    .join('、')
}

// The sources of a section's values across the stocks, each named once.
export function sectionSources(items: readonly CompareItem[], metrics: readonly CompareMetricId[]): string[] {
  const names: string[] = []
  for (const metric of metrics) {
    for (const item of items) {
      const source = item.metrics[metric]?.source
      if (!source || item.metrics[metric]?.value == null) continue
      for (const name of compareSourceLabel(source).split('、')) if (!names.includes(name)) names.push(name)
    }
  }
  return names
}

function signedPercent(fraction: number, digits = 2): string {
  return formatFixed(fraction * 100, digits, true)
}

// A value as its cell shows it, without unit (the row name has it); null when there is none to show.
export function metricValueText(id: CompareMetricId, metric: CompareMetric | undefined): string | null {
  const value = metric?.value
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  switch (id) {
    case 'rs_market_20d':
    case 'rs_group_20d':
    case 'change_1d':
    case 'return_20d':
      return signedPercent(value)
    case 'revenue_yoy':
      return signedPercent(value, 1)
    case 'max_drawdown_60d':
      return formatFixed(value * 100, 2)
    case 'volatility_20d':
      return formatFixed(value * 100, 1)
    case 'dividend_yield':
      return formatFixed(value * 100, 2)
    case 'volume_ratio_20d':
    case 'pe_ratio':
    case 'pb_ratio':
      return formatFixed(value, 2)
    case 'institutional_net_1d':
    case 'institutional_net_5d': {
      // Shares to whole lots, only from a verified institutional source (units.ts).
      if (!isVerifiedChipFlowSource(metric?.source) || !Number.isSafeInteger(value)) return null
      const lots = formatCanonicalShareLots(String(value))
      return lots == null ? null : (value > 0 && lots !== '0' ? '+' : '') + lots
    }
  }
}

// Red up, green down (DESIGN_SYSTEM §5 漲跌文字) for the signed returns; the rest are plain.
export function metricTone(id: CompareMetricId, metric: CompareMetric | undefined): 'up' | 'down' | null {
  const value = metric?.value
  if (typeof value !== 'number' || !['rs_market_20d', 'rs_group_20d', 'change_1d', 'return_20d', 'revenue_yoy', 'institutional_net_1d', 'institutional_net_5d'].includes(id)) return null
  const shown = metricValueText(id, metric)
  if (!shown || /^0(\.0+)?$/.test(shown)) return null
  return value > 0 ? 'up' : value < 0 ? 'down' : null
}

function detailNumber(metric: CompareMetric | undefined, key: string): number | null {
  const value = metric?.detail?.[key]
  return typeof value === 'number' ? value : null
}

function detailText(metric: CompareMetric | undefined, key: string): string | null {
  const value = metric?.detail?.[key]
  return typeof value === 'string' && value ? value : null
}

// Why a value is missing, in words (UI_COPY_SPEC 個股比較 無資料原因).
export function missingReasonText(id: CompareMetricId, metric: CompareMetric | undefined): string {
  const need = detailNumber(metric, 'need')
  const have = detailNumber(metric, 'have')
  const sessions = need == null ? '' : `${need - 1} 個交易日`
  switch (metric?.reason) {
    case 'not_found': return '查無此股票'
    case 'no_base_date': return '沒有可用的基準日（加權指數日線未收集）'
    case 'not_listed': return '基準日尚未上市'
    case 'halted': return '停牌：基準日暫停交易'
    case 'no_bar': return '基準日無成交資料'
    case 'new_listing':
      return id === 'revenue_yoy'
        ? '新上市：尚未有已公布的月營收'
        : id === 'institutional_net_5d'
          ? '新上市：上市未滿 5 個交易日'
          : `新上市：上市未滿 ${sessions || '區間'}${have == null ? '' : `（現有 ${have} 日）`}`
    case 'short_history': return `日線不足：需要 ${need ?? '—'} 根，現有 ${have ?? '—'} 根`
    case 'window_gap': return `區間內有 ${detailNumber(metric, 'missing') ?? '部分'} 個交易日無日線`
    case 'taiex_missing': return '加權指數區間日線不足'
    case 'not_applicable': return id === 'revenue_yoy' ? 'ETF 不申報月營收，不適用' : id === 'rs_group_20d' ? 'ETF 不歸入產業，不適用' : 'ETF 沒有本益比、股價淨值比與殖利率，不適用'
    case 'no_group': return '未歸入產業族群'
    case 'group_not_scored': return `${detailText(metric, 'group_name') ?? '所屬產業'}基準日未計分`
    case 'source_blank': return id === 'pe_ratio' ? '來源未提供（虧損或無盈餘時交易所不計算）' : '來源未提供'
    case 'not_published':
      if (id === 'institutional_net_5d') {
        const missing = detailNumber(metric, 'missing')
        return missing == null ? '近 5 日有未記錄的日子' : `近 5 日有 ${missing} 日未記錄`
      }
      return id === 'revenue_yoy' ? '未記錄：基準日以前沒有已公布的月營收' : '未記錄：來源未公布或尚未收集'
    default: return '無資料'
  }
}

// A note under a value: the month of a revenue, the industry of the relative strength, a data date not the base date.
export function metricNote(id: CompareMetricId, metric: CompareMetric | undefined, baseDate: string | null): string | null {
  if (metric?.value == null) return id === 'rs_group_20d' && metric?.reason !== 'group_not_scored' ? detailText(metric, 'group_name') : null
  if (id === 'revenue_yoy') {
    const month = /^(\d{4})-(\d{2})/.exec(detailText(metric, 'revenue_month') ?? metric.as_of ?? '')
    return month ? `${month[1]} 年 ${Number(month[2])} 月` : null
  }
  if (id === 'rs_group_20d') return detailText(metric, 'group_name')
  if (metric.as_of && baseDate && metric.as_of !== baseDate) return `資料 ${formatDay(metric.as_of)}`
  return null
}

// The base date picker: 「最新」 first, then the sessions the API lists (newest first). An as_of the list does not hold
// (an older URL) is kept as an option, so the select shows what the page uses.
export function baseDateOptions(data: Pick<CompareResponse, 'sessions' | 'as_of' | 'latest_as_of'>): Array<{ value: string; label: string }> {
  const latest = data.sessions[0] ?? data.latest_as_of
  const options = [{ value: '', label: latest ? `最新（${formatDay(latest)}）` : '最新' }]
  for (const day of data.sessions.slice(1)) options.push({ value: day, label: formatDay(day) ?? day })
  if (data.as_of && data.as_of !== latest && !data.sessions.includes(data.as_of)) options.push({ value: data.as_of, label: formatDay(data.as_of) ?? data.as_of })
  return options
}

export function selectedBaseDate(data: Pick<CompareResponse, 'sessions' | 'as_of'>): string {
  return data.as_of && data.as_of !== data.sessions[0] ? data.as_of : ''
}

// A requested day that is not a session is read as the session before it; the page says so.
export function baseDateShiftText(data: Pick<CompareResponse, 'as_of' | 'requested_as_of'>): string | null {
  if (!data.requested_as_of || !data.as_of || data.requested_as_of === data.as_of) return null
  return `${formatDay(data.requested_as_of)} 不是交易日或晚於最新資料，以前一個交易日 ${formatDay(data.as_of)} 為基準日。`
}
