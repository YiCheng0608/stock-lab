import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'

import { HomeSummaryHeader } from '../App'
import { getHomeSummary, getWorkbenchFlow, getWorkbenchHotStocks, getWorkbenchMine } from '../api'
import { Badge, CardList, DataTable, DateBadge, EmptyState, RetryButton, Skeleton, Tabs, cx, tabId, tabPanelId, type Column } from '../components/ui'
import { tracePath } from '../aiTrace/aiTrace'
import { relativeReturn, themeDetailPath } from '../themes/themeBoards'
import type {
  HomeSummary,
  WorkbenchFlowBoard,
  WorkbenchFlowGroup,
  WorkbenchFlowResponse,
  WorkbenchFlowStock,
  WorkbenchHotGroup,
  WorkbenchHotStock,
  WorkbenchHotStocksResponse,
  WorkbenchListKind,
  WorkbenchMineResponse,
  WorkbenchMineStock,
  WorkbenchStatus,
  WorkbenchTrend,
} from '../types'
import {
  AI_MARK,
  BREADTH_MISSING,
  NO_REPRESENTATIVES,
  PP,
  PRIOR_RANK_MISSING,
  FLOW_SOURCE,
  HOT_SOURCE,
  INFLOW,
  LIST_KINDS,
  LIST_LABELS,
  LOAD_ERROR,
  MINE_EMPTY,
  MINE_SOURCE,
  MINE_STOCK,
  NOT_RANKED,
  NO_MOVERS,
  OUTFLOW,
  SECTIONS,
  SOURCE_LABELS,
  WORKBENCH_BOARDS,
  WORKBENCH_QUERY_KEYS,
  WORKBENCH_SORTS,
  WORKBENCH_TITLE,
  WORKBENCH_WINDOWS,
  answerEmptyReason,
  answerEmptyText,
  boardEmptyText,
  changeCell,
  changeText,
  flowRankSource,
  groupsCell,
  hotGroups,
  isNoData,
  isSelected,
  listDateText,
  listStateText,
  mineCountText,
  mineIndex,
  parseView,
  shareCell,
  sortGroups,
  statusDetailText,
  strengthMissing,
  strengthOfWindow,
  topGroups,
  trendLabel,
  partialTurnoverText,
  trendOf,
  viewSearch,
  type GroupsCell,
  type MineIndex,
  type WorkbenchSort,
  type WorkbenchView,
  type WorkbenchWindow,
} from './workbench'
import '../styles/workbench.css'

// ---- small pieces ----

// 「—」 and its reason under it (DESIGN_SYSTEM §7 無資料), never 0.
function Missing({ reason }: { reason: string }) {
  return <span className="workbench-missing"><span aria-hidden="true">—</span><span className="workbench-reason">{reason}</span></span>
}

function Value({ text, reason }: { text: string | null; reason: string }) {
  return text === null ? <Missing reason={reason} /> : <span className="workbench-value">{text}</span>
}

function Cell({ cell }: { cell: { text: string | null; reason: string } }) {
  return <Value text={cell.text} reason={cell.reason} />
}

// 「N 檔無成交金額」 under a group's name when some members have none (the share counts the others).
function TurnoverNote({ group, total }: { group: WorkbenchFlowGroup; total: number | null | undefined }) {
  const note = partialTurnoverText(group, total)
  return note ? <span className="workbench-detail workbench-turnover-note"> {note}</span> : null
}

function Strength({ value, reason }: { value: number | null; reason: string }) {
  if (value === null) return <Missing reason={reason} />
  const { text, tone } = relativeReturn(value)
  return <span className={`workbench-value tone-${tone}`}>{text}</span>
}

function Trend({ trend }: { trend: WorkbenchTrend }) {
  return <span className={cx('workbench-trend', trend === 'no_data' && 'workbench-reason')} data-trend={trend}>{trendLabel(trend)}</span>
}

// 升溫／退潮／分歧 of 5, 10 and 20 days side by side.
function Trends({ group }: { group: WorkbenchFlowGroup }) {
  return <span className="workbench-trends">{([5, 10, 20] as const).map((window, index) => <span key={window}>{index > 0 && <span className="workbench-sep" aria-hidden="true">／</span>}<span className="sr-only">{window} 日</span><Trend trend={trendOf(group, window)} /></span>)}</span>
}

function MineBadge({ count }: { count: number }) {
  return count > 0 ? <Badge tone="primary" className="badge-compact workbench-mine-badge">{mineCountText(count)}</Badge> : null
}

const stockPath = (stock: { exchange: string; symbol: string }) => `/stocks/${encodeURIComponent(stock.exchange)}/${encodeURIComponent(stock.symbol)}`

function StockLink({ stock }: { stock: { exchange: string; symbol: string; name: string } }) {
  return <Link className="symbol-link" to={stockPath(stock)}>{stock.symbol} {stock.name}</Link>
}

function GroupLink({ group }: { group: { group_id: string; name: string } }) {
  return <Link className="symbol-link workbench-group-link" to={themeDetailPath(group.group_id)}>{group.name}</Link>
}

// A stock's place in one AI list: 入選 links to /ai-picks; no data is 「—」 and why.
function StatusCell({ kind, status }: { kind: WorkbenchListKind; status: WorkbenchStatus | undefined }) {
  if (!status || isNoData(status)) return <Missing reason={status?.detail || '無資料'} />
  const body = <><b>{status.label}</b> <span className="workbench-detail">{statusDetailText(status)}</span></>
  return isSelected(status)
    ? <Link className="symbol-link workbench-status workbench-selected" to={tracePath(kind)} data-status={status.code}>{body}</Link>
    : <span className="workbench-status" data-status={status.code}>{body}</span>
}

// One block: title, its badges and data date, its source line, then loading / failed / its body.
function Section({ section, badges, source, loading, error, onRetry, children }: {
  section: (typeof SECTIONS)[keyof typeof SECTIONS]
  badges?: ReactNode
  source?: ReactNode
  loading: boolean
  error: unknown
  onRetry: () => void
  children: ReactNode
}) {
  const failed = !loading && Boolean(error)
  return (
    <section className="card workbench-section" id={section.id} aria-labelledby={`${section.id}-title`} data-section={section.id}>
      <div className="workbench-section-head">
        <h2 id={`${section.id}-title`}>{section.title}</h2>
        {badges}
      </div>
      {source != null && !loading && !failed && <p className="small-note workbench-source">{source}</p>}
      {loading
        ? <Skeleton lines={4} label={section.loading} />
        : failed
          ? <EmptyState title={LOAD_ERROR} action={<RetryButton onRetry={onRetry} label={section.retry} />} />
          : children}
    </section>
  )
}

type Query<T> = { data: T | undefined; isLoading: boolean; isFetching: boolean; error: unknown; refetch: () => unknown }
// Loading, also while a retry of a failed block is under way (the retry shows it is working).
const loadingOf = (query: Query<unknown>) => query.isLoading || (Boolean(query.error) && !query.data && query.isFetching)
type FlowState = { loading: boolean; failed: boolean }

// ---- 我的關注 ----

function GroupTrends({ cell }: { cell: GroupsCell }) {
  if (cell.loading) return <span className="workbench-reason">{cell.reason}</span>
  if (cell.groups.length === 0) return <Missing reason={cell.reason ?? '—'} />
  return <span className="workbench-groups">{cell.groups.map((group) => <span key={group.group_id} className="workbench-group"><GroupLink group={group} /> <Trends group={group} /></span>)}</span>
}

function SourceBadges({ stock }: { stock: WorkbenchMineStock }) {
  return <span className="workbench-sources">{stock.sources.map((source) => <Badge key={source} className="badge-compact">{SOURCE_LABELS[source]}</Badge>)}</span>
}

function MineSection({ mine, flow, flowState }: { mine: Query<WorkbenchMineResponse>; flow: WorkbenchFlowResponse | undefined; flowState: FlowState }) {
  const data = mine.data
  const industry = flow?.boards.industry
  const theme = flow?.boards.theme
  const industryOf = (stock: WorkbenchMineStock) => groupsCell(stock.industry_ids, industry, flowState)
  const themeOf = (stock: WorkbenchMineStock) => groupsCell(stock.theme_ids, theme, flowState)
  const columns: Array<Column<WorkbenchMineStock>> = [
    { key: 'stock', header: '股票', cell: (stock) => <StockLink stock={stock} /> },
    { key: 'sources', header: '來源', cell: (stock) => <SourceBadges stock={stock} /> },
    { key: 'industry', header: '產業（5／10／20 日）', wrap: true, cell: (stock) => <GroupTrends cell={industryOf(stock)} /> },
    { key: 'theme', header: '題材（5／10／20 日）', wrap: true, cell: (stock) => <GroupTrends cell={themeOf(stock)} /> },
    ...LIST_KINDS.map((kind): Column<WorkbenchMineStock> => ({ key: kind, header: LIST_LABELS[kind], wrap: true, cell: (stock) => <StatusCell kind={kind} status={stock.status[kind]} /> })),
  ]
  const empty = data ? answerEmptyText(data.empty_reason === 'no_ai_list_reading' ? null : data.empty_reason) : null
  return (
    <Section section={SECTIONS.mine} loading={loadingOf(mine)} error={mine.error} onRetry={() => void mine.refetch()}
      badges={data && data.stocks.length > 0 && <span className="workbench-badges">
        {/* 短線、波段 are the AI lists' results (#1711 review 2): marked once in this block's head too. */}
        <Badge tone="accent" className="badge-compact workbench-ai-mark">{AI_MARK}</Badge>
        <span className="small-note workbench-list-date">{listDateText(data.session_date)}</span>
      </span>}
      source={`來源：${MINE_SOURCE}`}>
      {data && (data.stocks.length === 0
        ? <p className="small-note workbench-empty-line">{MINE_EMPTY}</p>
        : <>
          {empty && <p className="small-note workbench-reason">{empty}</p>}
          <DataTable wrapClassName="workbench-table-wrap" className="workbench-table" columns={columns} rows={data.stocks} rowKey={(stock) => stock.instrument_id} rowProps={(stock) => ({ 'data-instrument': stock.instrument_id })} />
          <CardList className="workbench-cards" items={data.stocks} itemKey={(stock) => stock.instrument_id} renderCard={(stock) => (
            <div className="workbench-card" data-instrument={stock.instrument_id}>
              <div className="workbench-card-head"><StockLink stock={stock} /><SourceBadges stock={stock} /></div>
              <dl className="board-card-grid workbench-card-grid workbench-status-grid">
                {LIST_KINDS.map((kind) => <div key={kind}><dt>{LIST_LABELS[kind]}</dt><dd><StatusCell kind={kind} status={stock.status[kind]} /></dd></div>)}
              </dl>
              <p className="workbench-card-line"><span className="workbench-label">產業</span> <GroupTrends cell={industryOf(stock)} /></p>
              <p className="workbench-card-line"><span className="workbench-label">題材</span> <GroupTrends cell={themeOf(stock)} /></p>
            </div>
          )} />
        </>)}
    </Section>
  )
}

// ---- 族群資金流 ----

function Representatives({ stocks, mine }: { stocks: ReadonlyArray<Pick<WorkbenchFlowStock, 'instrument_id' | 'exchange' | 'symbol' | 'name'>>; mine: MineIndex }) {
  if (stocks.length === 0) return <Missing reason={NO_REPRESENTATIVES} />
  return <span className="workbench-reps">{stocks.map((stock) => <span key={stock.instrument_id} className="workbench-rep"><StockLink stock={stock} />{mine.stocks.has(stock.instrument_id) && <Badge tone="primary" className="badge-compact">{MINE_STOCK}</Badge>}</span>)}</span>
}

function Rank({ group }: { group: WorkbenchFlowGroup }) {
  return <span className="workbench-rank">
    <b>{group.rank === null ? '—' : `#${group.rank}`}</b>
    <span className="workbench-detail">5 日前 {group.prior_rank === null ? `—（${PRIOR_RANK_MISSING}）` : `#${group.prior_rank}`}</span>
  </span>
}

function Breadth({ group }: { group: WorkbenchFlowGroup }) {
  const { up, down, flat } = group.breadth
  if (up + down + flat === 0) return <Missing reason={BREADTH_MISSING} />
  return <span className="workbench-value">{up}／{down}／{flat}</span>
}

function Movers({ label, items }: { label: string; items: WorkbenchFlowBoard['inflow'] }) {
  return <p className="workbench-movers" data-movers={label}>
    <span className="workbench-label">{label}</span>{' '}
    {items.length === 0
      ? <span className="workbench-reason">{NO_MOVERS}</span>
      : items.map((item, index) => <span key={item.group_id}>{index > 0 && '、'}<GroupLink group={item} /> <span className="workbench-value">{changeText(item.share_change_pp_5)}</span> {PP}</span>)}
  </p>
}

function FlowSection({ flow, view, mine }: { flow: Query<WorkbenchFlowResponse>; view: WorkbenchView; mine: MineIndex }) {
  const data = flow.data
  const board = data?.boards[view.board]
  const top = board ? topGroups(board, view.sort, mine) : []
  const sessions = data?.sessions.length ?? 0
  const columns: Array<Column<WorkbenchFlowGroup>> = [
    { key: 'rank', header: '名次', cell: (group) => <Rank group={group} /> },
    { key: 'name', header: '族群', wrap: true, cell: (group) => <><GroupLink group={group} /> <MineBadge count={mine.groups.get(group.group_id) ?? 0} /><TurnoverNote group={group} total={data?.total_turnover} /></> },
    { key: 'share', header: '占比（%）', num: true, cell: (group) => <Cell cell={shareCell(group, data?.total_turnover)} /> },
    { key: 'change', header: '占比變化 5 日（百分點）', num: true, cell: (group) => <Cell cell={changeCell(group, 5, data?.total_turnover)} /> },
    { key: 'rs1', header: '1 日相對（%）', num: true, cell: (group) => <Strength value={group.rs_1d} reason={strengthMissing(1, sessions)} /> },
    { key: 'rs5', header: '5 日相對（%）', num: true, cell: (group) => <Strength value={group.rs_5d} reason={strengthMissing(5, sessions)} /> },
    { key: 'breadth', header: '漲／跌／平（檔）', num: true, cell: (group) => <Breadth group={group} /> },
    { key: 'trend', header: '5 日', cell: (group) => <Trend trend={group.trend_5} /> },
    { key: 'reps', header: '代表股', wrap: true, cell: (group) => <Representatives stocks={group.representatives} mine={mine} /> },
  ]
  const boardEmpty = board ? boardEmptyText(board, data?.data_date ?? null) : null
  return (
    <Section section={SECTIONS.flow} loading={loadingOf(flow)} error={flow.error} onRetry={() => void flow.refetch()}
      badges={data && <span className="workbench-badges"><DateBadge date={data.data_date} /></span>}
      source={board ? `來源：${FLOW_SOURCE}；${flowRankSource(board)}` : `來源：${FLOW_SOURCE}`}>
      {data && (data.empty_reason || !board
        ? <EmptyState reason={answerEmptyReason(data.empty_reason) ?? answerEmptyReason('missing')} />
        : <>
          {boardEmpty || top.length === 0
            ? <p className="workbench-board-empty"><span aria-hidden="true">—</span> <span className="workbench-reason">{boardEmpty ?? `無資料（${board.label}沒有名次）`}</span></p>
            : <>
              <DataTable wrapClassName="workbench-table-wrap" className="workbench-table" columns={columns} rows={top} rowKey={(group) => group.group_id} rowProps={(group) => ({ 'data-group': group.group_id })} />
              <CardList className="workbench-cards" items={top} itemKey={(group) => group.group_id} renderCard={(group) => (
                <div className="workbench-card" data-group={group.group_id}>
                  <div className="workbench-card-head"><span><b className="workbench-card-rank">{group.rank === null ? '—' : `#${group.rank}`}</b> <GroupLink group={group} /> <MineBadge count={mine.groups.get(group.group_id) ?? 0} /><TurnoverNote group={group} total={data?.total_turnover} /></span><Trend trend={group.trend_5} /></div>
                  <dl className="board-card-grid workbench-card-grid">
                    <div><dt>占比（%）</dt><dd><Cell cell={shareCell(group, data?.total_turnover)} /></dd></div>
                    <div><dt>占比變化 5 日</dt><dd><Cell cell={changeCell(group, 5, data?.total_turnover)} /></dd></div>
                    <div><dt>5 日前名次</dt><dd>{group.prior_rank === null ? <Missing reason={PRIOR_RANK_MISSING} /> : `#${group.prior_rank}`}</dd></div>
                    <div><dt>1 日相對（%）</dt><dd><Strength value={group.rs_1d} reason={strengthMissing(1, sessions)} /></dd></div>
                    <div><dt>5 日相對（%）</dt><dd><Strength value={group.rs_5d} reason={strengthMissing(5, sessions)} /></dd></div>
                    <div><dt>漲／跌／平</dt><dd><Breadth group={group} /></dd></div>
                  </dl>
                  <p className="workbench-card-line"><span className="workbench-label">代表股</span> <Representatives stocks={group.representatives} mine={mine} /></p>
                </div>
              )} />
            </>}
          <Movers label={INFLOW} items={board.inflow} />
          <Movers label={OUTFLOW} items={board.outflow} />
        </>)}
    </Section>
  )
}

// ---- 5／10／20 日輪動 ----

function RotationSection({ flow, view, mine }: { flow: Query<WorkbenchFlowResponse>; view: WorkbenchView; mine: MineIndex }) {
  const data = flow.data
  const board = data?.boards[view.board]
  const rows = board ? sortGroups(board.groups, view, mine) : []
  const window: WorkbenchWindow = view.window
  const sessions = data?.sessions.length ?? 0
  const columns: Array<Column<WorkbenchFlowGroup>> = [
    { key: 'name', header: '族群', wrap: true, cell: (group) => <><GroupLink group={group} /> <MineBadge count={mine.groups.get(group.group_id) ?? 0} />{group.rank === null ? <span className="workbench-detail"> {NOT_RANKED}</span> : <span className="workbench-detail"> #{group.rank}</span>}<TurnoverNote group={group} total={data?.total_turnover} /></> },
    { key: 'share', header: '占比（%）', num: true, cell: (group) => <Cell cell={shareCell(group, data?.total_turnover)} /> },
    { key: 'change', header: `占比變化 ${window} 日（百分點）`, num: true, cell: (group) => <Cell cell={changeCell(group, window, data?.total_turnover)} /> },
    { key: 'rs', header: `${window} 日相對（%）`, num: true, cell: (group) => <Strength value={strengthOfWindow(group, window)} reason={strengthMissing(window, sessions)} /> },
    { key: 'trend5', header: '5 日', cell: (group) => <Trend trend={group.trend_5} /> },
    { key: 'trend10', header: '10 日', cell: (group) => <Trend trend={group.trend_10} /> },
    { key: 'trend20', header: '20 日', cell: (group) => <Trend trend={group.trend_20} /> },
  ]
  return (
    <Section section={SECTIONS.rotation} loading={loadingOf(flow)} error={flow.error} onRetry={() => void flow.refetch()}
      badges={data && <span className="workbench-badges"><DateBadge date={data.data_date} /></span>}
      source={`來源：${FLOW_SOURCE}`}>
      {data && (data.empty_reason || !board
        ? <EmptyState reason={answerEmptyReason(data.empty_reason) ?? answerEmptyReason('missing')} />
        : rows.length === 0
          ? <EmptyState reason={`${board.label}沒有有效成員的族群`} />
          : <>
            <DataTable wrapClassName="workbench-table-wrap" className="workbench-table workbench-rotation" columns={columns} rows={rows} rowKey={(group) => group.group_id} rowProps={(group) => ({ 'data-group': group.group_id })} />
            <CardList className="workbench-cards" items={rows} itemKey={(group) => group.group_id} restLabel={(count) => `顯示其餘 ${count} 個族群`} renderCard={(group) => (
              <div className="workbench-card" data-group={group.group_id}>
                <div className="workbench-card-head"><span><GroupLink group={group} /> <MineBadge count={mine.groups.get(group.group_id) ?? 0} /><TurnoverNote group={group} total={data?.total_turnover} /></span><span className="workbench-card-main"><Cell cell={shareCell(group, data?.total_turnover)} /><span className="workbench-detail">占比（%）</span></span></div>
                <dl className="board-card-grid workbench-card-grid">
                  <div><dt>占比變化 {window} 日</dt><dd><Cell cell={changeCell(group, window, data?.total_turnover)} /></dd></div>
                  <div><dt>{window} 日相對（%）</dt><dd><Strength value={strengthOfWindow(group, window)} reason={strengthMissing(window, sessions)} /></dd></div>
                  <div><dt>5／10／20 日</dt><dd><Trends group={group} /></dd></div>
                </dl>
              </div>
            )} />
          </>)}
    </Section>
  )
}

// ---- 熱門股名單狀態 ----

// One row per representative; a hot group without one still has a row (#1711 review 4), its stock null.
type HotRow = { group: WorkbenchHotGroup; stock: WorkbenchHotStock | null; first: boolean }

function HotGroupTitle({ group, mine }: { group: WorkbenchHotGroup; mine: MineIndex }) {
  return <span className="workbench-hot-group" data-group={group.group_id}><b>#{group.rank}</b> <GroupLink group={group} /> <MineBadge count={mine.groups.get(group.group_id) ?? 0} /></span>
}

function HotStock({ stock, mine }: { stock: WorkbenchHotStock | null; mine: MineIndex }) {
  if (!stock) return <Missing reason={NO_REPRESENTATIVES} />
  return <><StockLink stock={stock} />{mine.stocks.has(stock.instrument_id) && <> <Badge tone="primary" className="badge-compact">{MINE_STOCK}</Badge></>}</>
}

const hotRowKey = ({ group, stock }: HotRow) => `${group.group_id}-${stock ? stock.instrument_id : 'none'}`

function HotSection({ hot, view, mine }: { hot: Query<WorkbenchHotStocksResponse>; view: WorkbenchView; mine: MineIndex }) {
  const data = hot.data
  const board = data?.boards[view.board]
  const groups = data ? hotGroups(data, view.board, view.sort, mine) : []
  const rows: HotRow[] = groups.flatMap((group): HotRow[] => group.representatives.length
    ? group.representatives.map((stock, index) => ({ group, stock, first: index === 0 }))
    : [{ group, stock: null, first: true }])
  const columns: Array<Column<HotRow>> = [
    { key: 'stock', header: '代表股', cell: ({ stock }) => <HotStock stock={stock} mine={mine} /> },
    ...LIST_KINDS.map((kind): Column<HotRow> => ({ key: kind, header: LIST_LABELS[kind], wrap: true, cell: ({ stock }) => stock ? <StatusCell kind={kind} status={stock.status[kind]} /> : null })),
  ]
  const answerEmpty = data ? answerEmptyReason(data.empty_reason) : null
  const boardEmpty = board ? boardEmptyText(board, data?.data_date ?? null) : null
  return (
    <Section section={SECTIONS.hot} loading={loadingOf(hot)} error={hot.error} onRetry={() => void hot.refetch()}
      badges={<span className="workbench-badges">
        <Badge tone="accent" className="badge-compact workbench-ai-mark">{AI_MARK}</Badge>
        {data && <span className="small-note workbench-list-date">{listDateText(data.session_date)}</span>}
        {data?.data_date && <DateBadge date={data.data_date} />}
      </span>}
      source={data && <>來源：{HOT_SOURCE}{LIST_KINDS.map((kind) => <span key={kind} className="workbench-list-state" data-list={kind}>{listStateText(data, kind)}</span>)}</>}>
      {data && (answerEmpty
        ? <EmptyState reason={answerEmpty} />
        : !board || boardEmpty || rows.length === 0
          ? <p className="workbench-board-empty"><span aria-hidden="true">—</span> <span className="workbench-reason">{boardEmpty ?? '無資料（沒有熱門族群）'}</span></p>
          : <>
            <DataTable wrapClassName="workbench-table-wrap" className="workbench-table" columns={columns} rows={rows} rowKey={hotRowKey}
              rowProps={({ group, stock }) => ({ 'data-instrument': stock ? stock.instrument_id : undefined, 'data-group-row': group.group_id })}
              groupTitle={({ group, first }) => first ? <HotGroupTitle group={group} mine={mine} /> : null} />
            {/* 640px and below: one card per representative, the group as the card's class line; past 10 cards the rest
                fold (DESIGN_SYSTEM §5.1). A group without a representative is a card of its own. */}
            <CardList className="workbench-cards workbench-hot-cards" items={rows} itemKey={hotRowKey} renderCard={({ group, stock }) => (
              <div className="workbench-card" data-instrument={stock ? stock.instrument_id : undefined} data-group-row={group.group_id}>
                <div className="workbench-card-head"><HotStock stock={stock} mine={mine} /></div>
                <p className="workbench-card-class"><HotGroupTitle group={group} mine={mine} /></p>
                {stock && <dl className="board-card-grid workbench-card-grid workbench-status-grid">
                  {LIST_KINDS.map((kind) => <div key={kind}><dt>{LIST_LABELS[kind]}</dt><dd><StatusCell kind={kind} status={stock.status[kind]} /></dd></div>)}
                </dl>}
              </div>
            )} />
          </>)}
    </Section>
  )
}

// ---- the page ----

function Controls({ view, onChange }: { view: WorkbenchView; onChange: (view: WorkbenchView) => void }) {
  return (
    <div className="workbench-controls">
      <Tabs items={WORKBENCH_BOARDS} value={view.board} onChange={(board) => onChange({ ...view, board })} label="族群榜別" idPrefix="workbench-board" />
      <Tabs items={WORKBENCH_WINDOWS} value={`${view.window}`} onChange={(window) => onChange({ ...view, window: Number(window) as WorkbenchWindow })} label="輪動窗口" idPrefix="workbench-window" className="tabs-compact" />
      <label className="workbench-sort">
        <span>排序</span>
        <select className="filter-select" aria-label="族群排序" value={view.sort} onChange={(event) => onChange({ ...view, sort: event.target.value as WorkbenchSort })}>
          {WORKBENCH_SORTS.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
      </label>
    </div>
  )
}

// /workbench (Issue 1711, docs/spec/workbench.md): 我的關注 → 族群資金流 → 輪動 → 熱門股名單狀態, each loading and
// retrying on its own. The board, window and sort are the URL's (?board=&window=&sort=), so the way back is the same
// page from the cache (Issue 1667). The shared answers' query keys carry no personal parameter; the personal marks
// (我的 N 檔, 我的先) are merged here from /mine.
export function WorkbenchPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const view = parseView(searchParams)
  const setView = (next: WorkbenchView) => setSearchParams(viewSearch(searchParams, next), { replace: true })
  const summary = useQuery<HomeSummary>({ queryKey: ['home-summary'], queryFn: ({ signal }) => getHomeSummary({ signal }) })
  const mine = useQuery({ queryKey: [...WORKBENCH_QUERY_KEYS.mine], queryFn: ({ signal }) => getWorkbenchMine({ signal }) })
  const flow = useQuery({ queryKey: [...WORKBENCH_QUERY_KEYS.flow], queryFn: ({ signal }) => getWorkbenchFlow({ signal }) })
  const hot = useQuery({ queryKey: [...WORKBENCH_QUERY_KEYS.hotStocks], queryFn: ({ signal }) => getWorkbenchHotStocks({ signal }) })
  const index = mineIndex(mine.data)
  return (
    <div className="page workbench-page">
      <section className="page-title">
        <div className="page-title-row"><h1>{WORKBENCH_TITLE}</h1></div>
      </section>
      <HomeSummaryHeader data={summary.data} loading={summary.isLoading} heading={null} />
      <Controls view={view} onChange={setView} />
      <MineSection mine={mine} flow={flow.data} flowState={{ loading: loadingOf(flow), failed: !loadingOf(flow) && Boolean(flow.error) && !flow.data }} />
      <div id={tabPanelId('workbench-board', view.board)} role="tabpanel" aria-labelledby={tabId('workbench-board', view.board)} className="workbench-board-panel">
        <FlowSection flow={flow} view={view} mine={index} />
        <div id={tabPanelId('workbench-window', `${view.window}`)} role="tabpanel" aria-labelledby={tabId('workbench-window', `${view.window}`)}>
          <RotationSection flow={flow} view={view} mine={index} />
        </div>
        <HotSection hot={hot} view={view} mine={index} />
      </div>
    </div>
  )
}
