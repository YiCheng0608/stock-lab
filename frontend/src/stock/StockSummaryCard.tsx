import { Link } from 'react-router-dom'

import { Term } from '../components/Term'
import { Badge, DateBadge } from '../components/ui'
import type { ActionSummary, StrategyBoard } from '../types'
import { STATUS_TONES, statusLabel, unmetText } from './strategyBoard'
import { LevelsCell } from './StrategyBoardPanel'
import { NO_BOARD_TEXT, SUMMARY_COLUMNS, SUMMARY_LINK, closestStrategy, stockVerdict } from './stockSummary'

// The summary card between the stock header and the tabs (#519; DESIGN_SYSTEM §5 個股摘要卡, UI_COPY_SPEC §8.2 摘要卡):
// can it be bought now, which condition is short, where the rule levels are. It reuses the strategy board's own blocks,
// so a level here is the same block as in the research tab, only not folded. No AI content.
export function StockSummaryCard({
  board,
  action,
  researchHref,
  onResearch,
}: {
  board: StrategyBoard | null | undefined
  action: ActionSummary | null | undefined
  researchHref: string
  onResearch?: () => void
}) {
  const verdict = stockVerdict(board, action)
  const row = closestStrategy(board)
  const date = board?.as_of ?? action?.data_cutoff ?? null
  // 完整條件 → ends the label row of the last column (DESIGN_SYSTEM §5 個股摘要卡). Another tab of the same page: replace,
  // like the tabs, so the back button and 「← 回到{列表}」 still lead to the list (Issue 1667 review).
  const link = <Link className="text-link stock-summary-link" to={researchHref} replace onClick={onResearch}>{SUMMARY_LINK}</Link>
  return (
    <section className="card stock-summary" aria-label="目前判斷摘要">
      <div className="stock-summary-col" data-summary-part="verdict">
        <div className="stock-summary-label"><span>{SUMMARY_COLUMNS.verdict}</span>{date && <DateBadge date={date} />}</div>
        <div className="stock-summary-verdict">
          <Badge tone={verdict.tone} dot className="stock-summary-badge" data-verdict={verdict.label}>{verdict.label}</Badge>
          <span className="stock-summary-reason">{verdict.reason}</span>
        </div>
      </div>
      <div className="stock-summary-col" data-summary-part="closest">
        <div className="stock-summary-label"><span>{SUMMARY_COLUMNS.closest}</span>{!row && link}</div>
        {row
          ? <>
            <div className="stock-summary-strategy">
              <strong><Term id={row.entry_type === 'breakout' ? 'breakout' : 'pullback'}>{row.label}</Term></strong>
              <Badge tone={STATUS_TONES[row.status] ?? 'default'} className="badge-compact" data-strategy-status={row.status}>{statusLabel(row.status)}</Badge>
            </div>
            {/* Issue 524: an incomplete or not-applicable row's line already says why (無法判斷：…), so no 差： in front; so does a
                row whose conditions all passed but whose RR is short (#580). */}
            <div className="stock-summary-unmet">{['data_incomplete', 'not_applicable'].includes(row.status) || row.risk_reward_shortfall ? '' : '差：'}{unmetText(row, action?.gap_reasons)}</div>
          </>
          : <div className="muted">{NO_BOARD_TEXT}</div>}
      </div>
      {row && <div className="stock-summary-col" data-summary-part="levels">
        <div className="stock-summary-label"><span>{SUMMARY_COLUMNS.levels}</span>{link}</div>
        <LevelsCell row={row} />
      </div>}
    </section>
  )
}
