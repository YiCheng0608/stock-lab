import { Link, useLocation } from 'react-router-dom'

import type { Column } from '../components/ui'
import { ADD_LABEL, COMPARE_MAX, addToComparePath, comparePath, parseStockKeys, stockKeyText } from './compare'

// The comparison a page was opened for: the compare page's 「從個股目錄挑選」 opens the directory as /stocks?compare=…,
// so each row's entry adds to it. Only the URL holds it (Issue 1670: no server-side selection).
export const COMPARE_CARRY_PARAM = 'compare'

export function carriedCompareKeys(search: string): ReturnType<typeof parseStockKeys> {
  return parseStockKeys(new URLSearchParams(search).get(COMPARE_CARRY_PARAM))
}

// 「加入比較」 on a stock (list row, stock page header, and the directory while picking; Issue 1670): opens /compare
// with this stock added to the comparison the page carries, or a new one. pickOnly: drawn only while the page carries
// a comparison (the directory), so the directory is unchanged otherwise.
export function AddToCompareLink({ exchange, symbol, pickOnly = false, className }: { exchange: string; symbol: string; pickOnly?: boolean; className?: string }) {
  const location = useLocation()
  const keys = carriedCompareKeys(location.search)
  if (pickOnly && !keys.length) return null
  const stock = { exchange, symbol }
  const added = keys.some((key) => stockKeyText(key) === stockKeyText(stock))
  return <Link
    className={['compare-entry', className].filter(Boolean).join(' ')}
    to={addToComparePath(stock, keys)}
    data-compare-entry={stockKeyText(stock)}
    aria-label={`${ADD_LABEL} ${symbol}`}
  >{added ? '已在比較' : ADD_LABEL}</Link>
}

// The directory's table while picking (?compare=…): one more column of entries; otherwise the columns as they are.
export function withCompareColumn<T extends { instrument?: { exchange: string; symbol: string } | null; exchange?: string; symbol?: string }>(
  columns: ReadonlyArray<Column<T>>,
  comparing: string | null | undefined,
): ReadonlyArray<Column<T>> {
  if (!parseStockKeys(comparing).length) return columns
  return [...columns, {
    key: 'compare',
    header: '比較',
    cell: (row) => {
      const instrument = row.instrument ?? row
      return instrument.exchange && instrument.symbol ? <AddToCompareLink exchange={instrument.exchange} symbol={instrument.symbol} pickOnly /> : null
    },
  }]
}

// The directory's line while picking: how many are chosen and the way back to the comparison.
export function ComparePickBanner() {
  const location = useLocation()
  const keys = carriedCompareKeys(location.search)
  if (!keys.length) return null
  return <p className="small-note compare-pick-banner" role="status">
    挑選要比較的股票：已選 {keys.length} 檔（最多 {COMPARE_MAX} 檔）{' '}
    <Link className="text-link" to={comparePath(keys)}>回到比較</Link>
  </p>
}
