import { Link } from 'react-router-dom'

import type { AiListKind, TrackingPlan } from '../types'
import { cx } from '../components/ui'
import { AI_TRACE_ENTRY, pickTracePath, tracePath } from './aiTrace'
// Its own styles: the entries show before /ai-picks' deferred chunk (and its aiTrace.css) loads.
import './aiTraceEntry.css'

// The entries of AI 推薦逐筆 (Issue 1671): each its own small component, one line in the page that has it.
// On the today page's AI list: the trace of that kind.
export function AiTraceLink({ kind }: { kind?: AiListKind }) {
  return <p className="ai-trace-entry"><Link className="text-link" to={tracePath(kind)}>{AI_TRACE_ENTRY}</Link></p>
}

// On a tracking plan made from an AI pick: the trace page at that pick. The card's wide copy is `plan-wide-only`; its
// phone copy is in the card's 更多 fold (DESIGN_SYSTEM §7 追蹤計畫卡).
export function PlanTraceLink({ pick, className }: { pick: TrackingPlan['ai_list']; className?: string }) {
  if (!pick) return null
  return <div className={cx('small-note ai-trace-entry', className)}><Link className="text-link" to={pickTracePath(pick)}>{AI_TRACE_ENTRY}</Link></div>
}
