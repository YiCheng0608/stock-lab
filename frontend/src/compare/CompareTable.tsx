import { Link } from 'react-router-dom'

import { DataTable, type Column } from '../components/ui'
import type { CompareItem, CompareMetricId, CompareResponse } from '../types'
import {
  METRIC_LABELS,
  MISSING_NOTE,
  SECTION_LABELS,
  metricNote,
  metricTone,
  metricValueText,
  missingReasonText,
  sectionSources,
  type StockKey,
} from './compare'

type Row = { id: CompareMetricId; section: CompareResponse['sections'][number] }

function stockHref(item: CompareItem): string | null {
  return item.instrument ? `/stocks/${encodeURIComponent(item.instrument.exchange)}/${encodeURIComponent(item.instrument.symbol)}` : null
}

// One stock's cell: the value (red up, green down where it is a change), or 「—」 and the reason under it (DESIGN_SYSTEM
// §7 無資料); a muted note for the revenue month, the industry, or a data date that is not the base date.
function MetricCell({ id, item, baseDate }: { id: CompareMetricId; item: CompareItem; baseDate: string | null }) {
  const metric = item.metrics[id]
  const text = metricValueText(id, metric)
  const note = metricNote(id, metric, baseDate)
  if (text == null) {
    return <span className="compare-cell compare-missing" data-reason={metric?.reason ?? 'none'}>
      <span aria-hidden="true">—</span>
      <span className="compare-reason">{missingReasonText(id, metric)}</span>
      {note && <span className="compare-note">{note}</span>}
    </span>
  }
  const tone = metricTone(id, metric)
  return <span className="compare-cell">
    <span className={tone ? `compare-value tone-${tone}` : 'compare-value'}>{text}</span>
    {note && <span className="compare-note">{note}</span>}
  </span>
}

// The comparison table (DESIGN_SYSTEM §5.1 橫捲: values compared across columns): a row per value, grouped by section
// with the section's sources in its title row; a column per stock in the URL's order. Under 640px the item column stays
// on the left while the stocks scroll.
export function CompareTable({ data, onRemove }: { data: CompareResponse; onRemove?: (key: StockKey) => void }) {
  const rows: Row[] = data.sections.flatMap((section) => section.metrics.map((id) => ({ id, section })))
  const columns: Array<Column<Row>> = [
    { key: 'metric', header: '項目', cellClassName: 'compare-metric', cell: (row) => METRIC_LABELS[row.id] },
    ...data.items.map((item): Column<Row> => {
      const href = stockHref(item)
      const [exchange, symbol] = item.key.split(':')
      return {
        key: item.key,
        num: true,
        header: <span className="compare-stock-head" data-stock={item.key}>
          {href && item.instrument ? <Link className="symbol-link" to={href}>{item.instrument.symbol} {item.instrument.name}</Link> : <span>{symbol ?? item.key}</span>}
          {onRemove && <button type="button" className="btn btn-ghost btn-sm compare-remove" aria-label={`從比較移除 ${symbol ?? item.key}`} onClick={() => onRemove({ exchange: exchange ?? '', symbol: symbol ?? '' })}>移除</button>}
        </span>,
        cell: (row) => <MetricCell id={row.id} item={item} baseDate={data.as_of} />,
      }
    }),
  ]
  return <DataTable
    className="compare-table"
    wrapClassName="compare-table-wrap"
    note={MISSING_NOTE}
    columns={columns}
    rows={rows}
    rowKey={(row) => row.id}
    rowProps={(row) => ({ 'data-metric': row.id })}
    groupTitle={(row, index) => {
      if (index > 0 && rows[index - 1].section.id === row.section.id) return null
      const sources = sectionSources(data.items, row.section.metrics)
      return <span className="compare-section" data-section={row.section.id}>
        <b>{SECTION_LABELS[row.section.id]}</b>
        {sources.length > 0 && <span className="compare-section-source">來源：{sources.join('、')}</span>}
      </span>
    }}
  />
}
