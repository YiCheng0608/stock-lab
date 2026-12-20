import { Link } from 'react-router-dom'

import type { AiListKind, TrackingPlan } from '../types'
import { AI_TRACE_ENTRY, pickTracePath, tracePath } from './aiTrace'

// The entries of AI 推薦逐筆 (Issue 1671): each its own small component, one line in the page that has it.
// On the today page's AI list: the trace of that kind.
export function AiTraceLink({ kind }: { kind?: AiListKind }) {
  return <p className="ai-trace-entry"><Link className="text-link" to={tracePath(kind)}>{AI_TRACE_ENTRY}</Link></p>
}

// On a tracking plan made from an AI pick: the trace page at that pick.
export function PlanTraceLink({ pick }: { pick: TrackingPlan['ai_list'] }) {
  if (!pick) return null
  return <div className="small-note ai-trace-entry"><Link className="text-link" to={pickTracePath(pick)}>{AI_TRACE_ENTRY}</Link></div>
}
