import type { ReactNode } from 'react'

import { Button } from './Button'
import { cx } from './cx'

// Centered muted "無資料" plus one line of reason, no illustration (DESIGN_SYSTEM §5). ACTION (e.g. a RetryButton) sits under the reason.
export function EmptyState({ title = '無資料', reason, action, className }: { title?: ReactNode; reason?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={cx('empty-state', className)} role="status">
      <strong className="empty-state-title">{title}</strong>
      {reason != null && <span className="empty-state-reason">{reason}</span>}
      {action != null && <span className="empty-state-action">{action}</span>}
    </div>
  )
}

export const RETRY_LABEL = '重試'

// A failed block's own retry (Issue 1663): a small secondary button that refetches that block only, so one slow or
// failed request never asks for a reload of the whole page. LABEL names the block for assistive tech (it starts with 重試).
export function RetryButton({ onRetry, label }: { onRetry: () => void; label?: string }) {
  return <Button size="sm" className="retry-button" onClick={onRetry} aria-label={label}>{RETRY_LABEL}</Button>
}
