// The workbench's address (Issue 1711), apart from its page so the entries on the home and theme pages load nothing else.
export const WORKBENCH_PATH = '/workbench'

// The entry keeps the board the user is on (?board=theme; the industry board writes nothing).
export function workbenchPath(board?: string | null): string {
  return board === 'theme' ? `${WORKBENCH_PATH}?board=theme` : WORKBENCH_PATH
}
