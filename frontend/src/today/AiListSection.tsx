import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'

import { clearRiskSetting, getAiList, saveRiskSetting } from '../api'
import { chartToggleLabel, nextChartRank } from '../candidates/candidates'
import { Badge, RetryButton, Tabs, cx, tabId, tabPanelId } from '../components/ui'
import { AddPlanButton } from '../tracking/TrackingViews'
import { AddToCompareLink } from '../compare/AddToCompare'
import { AiTraceLink } from '../aiTrace/AiTraceLink'
import type { AiListKind, AiListPick, AiListReason, AiListResponse, AiListSizing } from '../types'
import {
  AI_LIST_ENTRY_CONDITION, AI_LIST_ERROR, AI_LIST_EXIT, AI_LIST_GAPS, AI_LIST_INPUT_GAPS, AI_LIST_KINDS, AI_LIST_LEVEL_REFS, AI_LIST_LOADING, AI_LIST_MARK, AI_LIST_MORE,
  AI_LIST_TITLES, AI_SHORT_NOTE, aiLevelParts, aiListHead, aiListKind, aiListMarket, aiListMeta, aiListMissing, aiListSearch, aiListStaleBadge, aiListState, aiNoLevelsText, aiPickName, aiPickPath,
  aiCanTrack, aiNotApplicableText, aiReasonRefs, RISK_CLEAR, RISK_INPUT_LABEL, RISK_SAVE, sizingParts, submitRiskSetting,
} from './aiList'
import type { RiskSettingClient } from './aiList'
import './aiList.css'

// The AI lists on the 今日名單 tab (#1146, Issue 1232; UI_COPY_SPEC §10 AI 名單, DESIGN_SYSTEM §7): the tabs 短線／持有 (the
// hot-groups card's Tabs, ?list=short|hold, the short list first), then the latest list of the tab with its date, a
// warning badge when it is not today's, 「AI 推論，未經驗證」, then each pick's rank, method, levels and reasons. Only
// levels that passed the program's check are shown; the K-line card beside the list (from 1280px) or under the row
// draws them as AI lines (#1142 4/4 row 26).
export function AiListSection({ renderChart, wide = false }: { renderChart?: (pick: AiListPick) => ReactNode; wide?: boolean }) {
  const [searchParams, setSearchParams] = useSearchParams()
  const kind = aiListKind(searchParams)
  const query = useQuery({ queryKey: ['ai-list', kind, 'latest'], queryFn: ({ signal }) => getAiList(kind, undefined, { signal }) })
  const onKindChange = (next: AiListKind) => setSearchParams(aiListSearch(searchParams, next), { replace: true })
  // Its own request and retry (Issue 1663): a slow or failed dashboard never holds the list; a retry reads 載入中 again
  // (a refetch with no data puts the query back to pending).
  return <AiListView key={kind} kind={kind} onKindChange={onKindChange} data={query.data} loading={query.isLoading} error={query.error} onRetry={() => void query.refetch()} renderChart={renderChart} wide={wide} />
}

function AiBadge() {
  return <Badge tone="accent" dot className="badge-compact ai-list-mark">{AI_LIST_MARK}</Badge>
}

function ReasonItem({ reason }: { reason: AiListReason }) {
  const { news, others } = aiReasonRefs(reason)
  return (
    <li className="ai-list-reason">
      <span>{reason.text}</span>
      {news.length > 0 && (
        <span className="ai-list-refs">
          {news.map((item) => <Link key={item.id} className="text-link" to={`/news/${item.id}`}>{item.label}</Link>)}
        </span>
      )}
      {others.length > 0 && <span className="ai-list-refs muted">依據 {others.join('、')}</span>}
    </li>
  )
}

function Reasons({ reasons, className }: { reasons: readonly AiListReason[]; className?: string }) {
  if (reasons.length === 0) return null
  return <ul className={cx('ai-list-reasons', className)}>{reasons.map((reason, index) => <ReasonItem key={index} reason={reason} />)}</ul>
}

// The levels (§7 entry/stop/target colours, mono prices, each label with its price unbroken), or the sentence instead.
function Levels({ pick }: { pick: AiListPick }) {
  const none = aiNoLevelsText(pick)
  if (none || !pick.levels) return <p className={cx('ai-list-no-levels', pick.expired && 'ai-list-expired')}>{none}</p>
  return (
    <p className="ai-list-levels">
      {aiLevelParts(pick.levels).map((part, index) => (
        <span key={part.label}>
          {index > 0 && '｜'}
          <span className="ai-list-level">{part.label} <b className={cx('ai-list-price', part.className)}>{part.value}</b></span>
        </span>
      ))}
    </p>
  )
}

// The sizing line: muted --text-sm, its numbers mono and tabular.
function SizingLine({ value }: { value: string }) {
  return (
    <span className="ai-list-sizing" data-part="sizing">
      {sizingParts(value).map((part, index) => part.number ? <span key={index} className="ai-list-sizing-number">{part.text}</span> : part.text)}
    </span>
  )
}

// 每筆風險額度 (Issue 1508): one folded line at the end of the block, its summary the API's line; open, the amount field, 儲存
// and 清除 (not primary) and how the lots are made. Not in the block's head: a line there pushes 1280's 2nd pick off the
// first screen (DESIGN_SYSTEM §4). CLIENT is the API and the lists' refetch unless given.
export function RiskSettingRow({ sizing, client }: { sizing: AiListSizing; client?: RiskSettingClient }) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const api: RiskSettingClient = client ?? { save: saveRiskSetting, clear: clearRiskSetting, refresh: () => queryClient.invalidateQueries({ queryKey: ['ai-list'] }) }
  const run = async (action: 'save' | 'clear') => {
    setBusy(true)
    try {
      const next = await submitRiskSetting(action, draft, api)
      setDraft(next.draft)
      setError(next.error)
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="ai-list-risk" data-part="risk-setting">
      <summary>{sizing.text}</summary>
      <form className="ai-list-risk-form" onSubmit={(event) => { event.preventDefault(); void run('save') }}>
        <label className="ai-list-risk-field">
          <span>{RISK_INPUT_LABEL}</span>
          <input className="input" type="text" inputMode="numeric" autoComplete="off" value={draft} aria-invalid={error ? true : undefined} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <button type="submit" className="secondary-button" disabled={busy}>{RISK_SAVE}</button>
        <button type="button" className="secondary-button" disabled={busy || sizing.per_trade_risk === null} onClick={() => void run('clear')}>{RISK_CLEAR}</button>
      </form>
      {error && <p className="ai-list-risk-error" role="status">{error}</p>}
      <p className="ai-list-risk-basis">{sizing.basis_text}</p>
    </details>
  )
}

type RowChart = { open: boolean; onToggle: () => void; content: ReactNode }

function PickRow({ pick, selected, onSelect, chart, horizon }: { pick: AiListPick; selected: boolean; onSelect?: () => void; chart?: RowChart; horizon?: string | null }) {
  const chartId = `ai-list-chart-${pick.rank}`
  return (
    <li className={cx('ai-list-row', selected && 'ai-list-row-selected')} data-ai-rank={pick.rank} data-levels={pick.levels ? 'shown' : 'hidden'}>
      <p className="ai-list-row-title">
        {onSelect
          ? <button type="button" className="candidate-rank candidate-rank-button" aria-label={`第 ${pick.rank} 名，顯示走勢圖`} aria-pressed={selected} onClick={onSelect}>{pick.rank}</button>
          : chart
            ? <button type="button" className="candidate-rank candidate-rank-button" aria-label={chartToggleLabel(pick.rank, chart.open)} aria-expanded={chart.open} aria-controls={chartId} onClick={chart.onToggle}>{pick.rank}</button>
            : <span className="candidate-rank" aria-label={`第 ${pick.rank} 名`}>{pick.rank}</span>}{' '}
        <Link className="symbol-link ai-list-name" to={aiPickPath(pick)}><strong>{pick.symbol}</strong> {pick.name}</Link>{' '}
        <span className="ai-list-method">{pick.method_text}</span>
        {/* The same stock in the other list (Issue 1223 Q11 A): a neutral badge 「也在持有 #n」／「也在短線 #n」. */}
        {pick.also_in && <>{' '}<Badge className="badge-compact ai-list-also">{pick.also_in.text}</Badge></>}
        {/* The short list's horizon (checks_json.horizon_end, its 5th session). */}
        {horizon && <>{' '}<span className="ai-list-horizon">{horizon}</span></>}
      </p>
      <Levels pick={pick} />
      {aiNotApplicableText(pick) && <p className="ai-list-not-applicable" data-open-check="not_applicable">{aiNotApplicableText(pick)}</p>}
      {pick.corporate_action_text && <p className="ai-list-corporate">{pick.corporate_action_text}</p>}
      <Reasons reasons={pick.reasons} />
      {/* 加入追蹤 (Issue 1148): only a pick whose levels passed and are still valid; the plan keeps them (UI_COPY_SPEC §12). */}
      {/* The lots of the 每筆風險額度 (Issue 1508) beside it, its own flex item so 加入追蹤 stays a whole line; the same picks
          (levels shown) as the button, so the row is no taller at 1280. */}
      {aiCanTrack(pick) && (
        <div className="ai-list-track">
          <AddPlanButton pickId={pick.pick_id} openPlanId={pick.open_plan_id} />
          {pick.sizing && <SizingLine value={pick.sizing.text} />}
        </div>
      )}
      <p className="ai-list-compare"><AddToCompareLink exchange={pick.exchange ?? 'TWSE'} symbol={pick.symbol} /></p>
      {/* The conditions and the levels' basis folded (PR #1153 review 3: two picks on the first screen at 1280×800). */}
      {((pick.levels && pick.entry_condition) || pick.exit_conditions.length > 0 || pick.level_refs.length > 0) && (
        <details className="ai-list-more">
          <summary>{AI_LIST_MORE}</summary>
          {pick.levels && pick.entry_condition && <p className="ai-list-condition">{AI_LIST_ENTRY_CONDITION}：{pick.entry_condition}</p>}
          {pick.exit_conditions.length > 0 && <p className="ai-list-condition">{AI_LIST_EXIT}：{pick.exit_conditions.map((item) => item.text).join('；')}</p>}
          {pick.level_refs.length > 0 && (
            <div className="ai-list-level-refs">
              <p className="ai-list-condition">{AI_LIST_LEVEL_REFS}</p>
              <ul>{pick.level_refs.map((line) => <li key={line}>{line}</li>)}</ul>
            </div>
          )}
        </details>
      )}
      {chart && (
        <div className="ai-list-chart" id={chartId} hidden={!chart.open} role={chart.open ? 'region' : undefined} aria-label={chart.open ? `${aiPickName(pick)} 走勢圖` : undefined}>
          {chart.open && chart.content}
        </div>
      )}
    </li>
  )
}

// wide: from 1280px the picked stock's K-line card is beside the list (the first until another rank is pressed);
// below that a rank opens the card under its row, none at first (no chart mounts, no /bars is fetched).
export function AiPickList({ picks, renderChart, wide = false, initialChartRank = null, horizon = null }: { picks: AiListPick[]; renderChart?: (pick: AiListPick) => ReactNode; wide?: boolean; initialChartRank?: number | null; horizon?: string | null }) {
  const [picked, setPicked] = useState<number | null>(null)
  const [chartRank, setChartRank] = useState<number | null>(initialChartRank)
  const lastWide = useRef(wide)
  useEffect(() => {
    if (lastWide.current === wide) return
    lastWide.current = wide
    setPicked(null)
    setChartRank(null)
  }, [wide])
  const terminal = !!renderChart && wide
  const selected = picks.find((pick) => pick.rank === picked) ?? picks[0]
  const list = (
    <ol className="ai-list-picks">
      {picks.map((pick) => (
        <PickRow key={pick.symbol} pick={pick} horizon={horizon} selected={terminal && pick === selected} onSelect={terminal ? () => setPicked(pick.rank) : undefined}
          chart={renderChart && !wide ? { open: chartRank === pick.rank, onToggle: () => setChartRank((current) => nextChartRank(current, pick.rank)), content: chartRank === pick.rank ? renderChart(pick) : null } : undefined} />
      ))}
    </ol>
  )
  if (!terminal || !selected) return list
  return (
    <div className="ai-list-terminal">
      <div className="ai-list-terminal-list">{list}</div>
      <aside className="ai-list-terminal-chart" aria-label={`${aiPickName(selected)} 走勢圖`} data-ai-chart-rank={selected.rank}>{renderChart(selected)}</aside>
    </div>
  )
}

// KIND is the tab (the short list unless given; data of another kind says its own); ONKINDCHANGE switches the tab;
// ONRETRY refetches a list that failed to load (Issue 1663).
export function AiListView({ data, loading = false, error = null, renderChart, wide = false, initialChartRank = null, kind: shownKind, onKindChange, onRetry }: { data: AiListResponse | undefined; loading?: boolean; error?: unknown; renderChart?: (pick: AiListPick) => ReactNode; wide?: boolean; initialChartRank?: number | null; kind?: AiListKind; onKindChange?: (kind: AiListKind) => void; onRetry?: () => void }) {
  const kind: AiListKind = shownKind ?? data?.kind ?? 'short'
  const done = data?.status === 'done'
  const stale = data ? aiListStaleBadge(data) : null
  const state = data ? aiListState(data) : null
  const market = data ? aiListMarket(data) : null
  const head = data && done ? aiListHead(data) : null
  return (
    <section className="ai-inference ai-list" aria-labelledby="ai-list-title" data-ai-list-state={data?.status ?? (loading ? 'loading' : 'error')}>
      <div className="ai-list-head">
        <h2 id="ai-list-title">{AI_LIST_TITLES[kind]}</h2>
        {head && <span className="ai-list-date">{head}</span>}
        {/* The day's state (Issue 1603) first, then the old list's mark 「舊單，非今日訊號（MM/DD）」: an old list is never
            today's signal. No line of its own: it would push the second pick's levels out of 1280×800. */}
        {state && <Badge tone={state.tone} className="badge-compact ai-list-state" data-ai-list-briefing={data?.briefing?.state}>{state.label}</Badge>}
        {state?.detail && <span className="ai-list-date ai-list-generated">{state.detail}</span>}
        {stale && <Badge tone="warning" className="badge-compact ai-list-stale">{stale}</Badge>}
        <AiBadge />
        <Tabs items={AI_LIST_KINDS} value={kind} onChange={onKindChange ?? (() => undefined)} label="AI 名單份別" idPrefix="ai-list" className="tabs-compact ai-list-tabs" />
      </div>
      <div id={tabPanelId('ai-list', kind)} role="tabpanel" aria-labelledby={tabId('ai-list', kind)}>
      {kind === 'short' && <p className="ai-list-note">{data?.note ?? AI_SHORT_NOTE}</p>}
      {data?.failure && <p className="ai-list-failure" role="status">{data.failure.text}</p>}
      {!data
        ? (
          <p className="ai-list-empty">
            {loading ? AI_LIST_LOADING : error ? AI_LIST_ERROR : AI_LIST_LOADING}
            {!loading && Boolean(error) && onRetry && <>{' '}<RetryButton onRetry={onRetry} label="重試載入 AI 名單" /></>}
          </p>
        )
        : !done
          ? (!data.failure && <p className="ai-list-empty">{data.missing_text ?? aiListMissing(kind)}</p>)
          : (
            <>
              <p className="small-note ai-list-meta">{aiListMeta(data)}</p>
              {/* The market's reasons folded under its one-line summary (PR #1153 review 3: the first screen). */}
              {market && (
                <details className="ai-list-block ai-list-market" data-part="market">
                  <summary>{market}</summary>
                  <Reasons reasons={data.market?.reasons ?? []} />
                </details>
              )}
              {data.sectors.length > 0 && (
                <p className="ai-list-sectors" data-part="sectors">族群：{data.sectors.map((sector) => `${sector.name} ${sector.direction_text}`).join('、')}</p>
              )}
              {/* 同族群 (Issue 1504): the program's line from the input snapshot's groups, after the AI's sectors; none without one.
                  Folded under its one-line summary so two picks stay on 1280×800's first screen (DESIGN_SYSTEM §4). */}
              {data.group_overlap?.text && (
                <details className="ai-list-overlap" data-part="group-overlap">
                  <summary>{data.group_overlap.summary ?? data.group_overlap.text}</summary>
                  <p className="ai-list-overlap-text">{data.group_overlap.text}</p>
                </details>
              )}
              {data.picks.length === 0
                ? <p className="ai-list-empty">{data.empty_text}</p>
                : <AiPickList picks={data.picks} renderChart={renderChart} wide={wide} initialChartRank={initialChartRank} horizon={kind === 'short' ? data.horizon_text : null} />}
              {data.data_gaps.length > 0 && <p className="small-note ai-list-gaps">{AI_LIST_GAPS}：{data.data_gaps.join('；')}</p>}
              {data.input_gaps.length > 0 && <p className="small-note ai-list-gaps">{AI_LIST_INPUT_GAPS}：{data.input_gaps.join('；')}</p>}
              {/* 每筆風險額度 (Issue 1508): after the list, before the rule list's fold; both tabs share the one amount. A tab
                  without a list has no lots to make, so no row. */}
              {data.sizing && <RiskSettingRow sizing={data.sizing} />}
              <AiTraceLink kind={kind} />
            </>
          )}
      {data && !done && data.session_date && <AiTraceLink kind={kind} />}
      </div>
    </section>
  )
}
