import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'

import { getAiTrace } from '../api'
import { Badge, EmptyState, RetryButton, Skeleton, Tabs, cx } from '../components/ui'
import { AI_LIST_ENTRY_CONDITION, AI_LIST_EXIT, aiLevelParts, aiReasonRefs } from '../today/aiList'
import { planStatus } from '../tracking/tracking'
import type { AiListReason, AiTracePick, AiTraceReading, AiTraceResponse } from '../types'
import {
  AI_TRACE_EMPTY, AI_TRACE_ERROR, AI_TRACE_KINDS, AI_TRACE_LATEST, AI_TRACE_LOADING, AI_TRACE_NOW, AI_TRACE_OLDER, AI_TRACE_PLAN, AI_TRACE_REASONS,
  AI_TRACE_RESULT, AI_TRACE_TITLE, openHoldText, otherResults, pickAnchor, pushTone, readingMeta, readingTitle, resultTone, stockPath, traceBefore, traceKind,
  tracePath,
} from './aiTrace'
import './aiTrace.css'

function Reasons({ reasons }: { reasons: readonly AiListReason[] }) {
  if (!reasons.length) return null
  return (
    <div className="ai-trace-reasons">
      <span className="ai-trace-label">{AI_TRACE_REASONS}</span>
      <ul>
        {reasons.map((reason, index) => {
          const { news } = aiReasonRefs(reason)
          return (
            <li key={index}>
              {reason.text}
              {news.map((item) => <span key={item.id}>{' '}<Link className="text-link" to={`/news/${item.id}`}>{item.label}</Link></span>)}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

// The AI's part of a pick (§7 LLM 推論: the accent rule on its left, apart from the facts): method, levels, conditions, reasons.
function Inference({ pick }: { pick: AiTracePick }) {
  return (
    <div className="ai-trace-inference">
      {pick.levels
        ? (
          <p className="ai-trace-levels">
            {aiLevelParts(pick.levels).map((part, index) => (
              <span key={part.label}>
                {index > 0 && '｜'}
                <span className="ai-trace-level">{part.label} <b className={cx('ai-trace-price', part.className)}>{part.value}</b></span>
              </span>
            ))}
          </p>
        )
        : <p className="ai-trace-no-levels">{pick.levels_text}</p>}
      {pick.entry_condition && <p className="ai-trace-condition">{AI_LIST_ENTRY_CONDITION}：{pick.entry_condition}</p>}
      {pick.exit_conditions.length > 0 && <p className="ai-trace-condition">{AI_LIST_EXIT}：{pick.exit_conditions.map((item) => item.text).join('；')}</p>}
      <Reasons reasons={pick.reasons} />
    </div>
  )
}

// The facts of a pick: where it stands now (with the price date) or its scored result, the other horizons, the user's plan.
function Facts({ pick }: { pick: AiTracePick }) {
  const others = otherResults(pick)
  const hold = pick.result ? openHoldText(pick.result) : null
  const plan = pick.plan ? planStatus(pick.plan.status) : null
  return (
    <div className="ai-trace-facts">
      {pick.result
        ? (
          <p className="ai-trace-fact" data-trace-result={pick.result.state}>
            <span className="ai-trace-label">{AI_TRACE_RESULT}</span>
            <Badge tone={resultTone(pick.result.state)} className="badge-compact">{pick.result.horizon_text}</Badge>
            <span className="ai-trace-value">{pick.result.text.replace(`${pick.result.horizon_text} `, '')}</span>
            {hold && <span className="ai-trace-muted">{hold}</span>}
          </p>
        )
        : pick.current
          ? (
            <p className="ai-trace-fact" data-trace-current={pick.current.state}>
              <span className="ai-trace-label">{AI_TRACE_NOW}</span>
              <span className="ai-trace-value">{pick.current.text}</span>
              <span className="ai-trace-muted">{pick.primary_horizon_text} 結算前</span>
            </p>
          )
          : <p className="ai-trace-fact ai-trace-muted"><span className="ai-trace-label">{AI_TRACE_RESULT}</span>{pick.primary_horizon_text} 尚未結算</p>}
      {others && <p className="ai-trace-muted ai-trace-others">{others}</p>}
      {plan && pick.plan && (
        <p className="ai-trace-fact">
          <span className="ai-trace-label">{AI_TRACE_PLAN}</span>
          <Link className="text-link" to={`/watch#plan-${pick.plan.id}`}>{plan.label}</Link>
        </p>
      )}
    </div>
  )
}

function PickRow({ pick }: { pick: AiTracePick }) {
  return (
    <li className="ai-trace-pick" id={pickAnchor(pick.pick_id)} data-pick-id={pick.pick_id}>
      <p className="ai-trace-pick-title">
        <span className="candidate-rank" aria-label={`第 ${pick.rank} 名`}>{pick.rank}</span>{' '}
        <Link className="symbol-link" to={stockPath(pick)}><strong>{pick.symbol}</strong> {pick.name}</Link>{' '}
        <span className="ai-trace-method">{pick.method_text}</span>
      </p>
      <Inference pick={pick} />
      <Facts pick={pick} />
    </li>
  )
}

export function ReadingCard({ reading, mark }: { reading: AiTraceReading; mark: string }) {
  return (
    <section className="card ai-trace-reading" aria-label={readingTitle(reading)} data-push={reading.push.state} data-reading-id={reading.reading_id}>
      <div className="ai-trace-head">
        <h2>{readingTitle(reading)}</h2>
        <Badge tone={pushTone(reading.push.state)} className="badge-compact ai-trace-push">{reading.push.text}</Badge>
        <span className="ai-trace-muted">{reading.push.detail}</span>
        <Badge tone="accent" dot className="badge-compact ai-trace-mark">{mark}</Badge>
      </div>
      <p className="small-note ai-trace-meta">{readingMeta(reading)}</p>
      {reading.picks.length
        ? <ol className="ai-trace-picks">{reading.picks.map((pick) => <PickRow key={pick.pick_id} pick={pick} />)}</ol>
        : <p className="ai-trace-muted">AI 沒有列股票{reading.empty_reason ? `：${reading.empty_reason}` : ''}</p>}
    </section>
  )
}

export function AiTraceView({ data }: { data: AiTraceResponse }) {
  if (!data.readings.length) return <p className="ai-trace-muted">{AI_TRACE_EMPTY}</p>
  return <div className="ai-trace-list">{data.readings.map((reading) => <ReadingCard key={reading.reading_id} reading={reading} mark={data.mark} />)}</div>
}

// /ai-picks (Issue 1671): the latest 10 days of lists (?kind= one kind, ?before= older ones), newest first.
export function AiTracePage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const location = useLocation()
  const kind = traceKind(params)
  const before = traceBefore(params)
  const query = useQuery({ queryKey: ['ai-trace', kind ?? 'all', before ?? 'latest'], queryFn: ({ signal }) => getAiTrace(kind, before, { signal }) })
  const data = query.data
  // A link to one pick (a tracking plan's entry) scrolls to it once its list is drawn.
  useEffect(() => {
    if (!data || !location.hash.startsWith('#ai-pick-')) return
    document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: 'start' })
  }, [data, location.hash])
  return (
    <div className="page ai-trace-page">
      <section className="page-title ai-trace-title">
        <div className="page-title-row"><h1>{AI_TRACE_TITLE}</h1></div>
        {data?.note && <p className="small-note ai-trace-note">{data.note}</p>}
        <Tabs items={AI_TRACE_KINDS} value={kind ?? 'all'} onChange={(next) => navigate(tracePath(next === 'all' ? undefined : next))} label="AI 名單份別" idPrefix="ai-trace" className="tabs-compact" />
      </section>
      <div id={`ai-trace-panel-${kind ?? 'all'}`} role="tabpanel" aria-labelledby={`ai-trace-tab-${kind ?? 'all'}`}>
        {query.isLoading
          ? <Skeleton lines={6} label={AI_TRACE_LOADING} />
          : query.error && !data
            ? <EmptyState title={AI_TRACE_ERROR} action={<RetryButton onRetry={() => void query.refetch()} label="重試載入這頁的資料" />} />
            : data && <AiTraceView data={data} />}
        {data && (before || data.next_before) && (
          <p className="ai-trace-pager">
            {before && <Link className="text-link" to={tracePath(kind)}>{AI_TRACE_LATEST}</Link>}
            {data.next_before && <Link className="text-link" to={tracePath(kind, data.next_before)}>{AI_TRACE_OLDER}</Link>}
          </p>
        )}
      </div>
    </div>
  )
}
