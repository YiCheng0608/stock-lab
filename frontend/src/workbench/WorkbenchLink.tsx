import { Link } from 'react-router-dom'

import { cx } from '../components/ui'
import { workbenchPath } from './workbenchPath'
// Its own styles: the entries show before /workbench's deferred chunk (and its workbench.css) loads.
import './workbenchEntry.css'

export const WORKBENCH_ENTRY = '選股工作台 →'

// The two entries (Issue 1711): the today page's 熱門族群 head and the theme page's header. Not in the main navigation.
export function WorkbenchLink({ board, className }: { board?: string | null; className?: string }) {
  return <Link className={cx('text-link workbench-entry', className)} to={workbenchPath(board)}>{WORKBENCH_ENTRY}</Link>
}
