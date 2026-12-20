import ReactEChartsModule from 'echarts-for-react'
import type { buildTrendChartOption } from './themeBoards'

// Vite resolves the ESM default export; under plain Node (scripts/ci-test.cjs) the CJS build arrives as its module object.
const ReactECharts = (ReactEChartsModule as unknown as { default?: typeof ReactEChartsModule }).default ?? ReactEChartsModule

export const TREND_CHART_HEIGHT = 240

// The /themes/:id heat line (ECharts), its own script (Issue 1666): ThemeViews also draws the home page's hot groups,
// which must not download ECharts.
export function TrendChart({ option }: { option: ReturnType<typeof buildTrendChartOption> }) {
  return <ReactECharts option={option} notMerge lazyUpdate autoResize opts={{ renderer: 'canvas' }} style={{ width: '100%', height: TREND_CHART_HEIGHT }} role="img" aria-label="族群熱度分數走勢圖；數值見下方資料表" />
}
