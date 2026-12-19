import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Issue 1666: pages and charts load per route (MarketRoute, StockRoute and DeferredChart in src/App.tsx); ECharts and zrender go into one named chunk that only the
// chart scripts import, so the home page's first scripts never include it and a report can name it. React and the
// router get their own chunk: a manual chunk takes in the dependencies no other chunk claims, so without it React (a
// dependency of echarts-for-react) would land in the ECharts chunk and the home page would load that chunk after all.
const CHART_LIBRARIES = /[\\/]node_modules[\\/](?:\.pnpm[\\/])?(?:echarts|zrender|echarts-for-react|size-sensor)[@\\/]/
const VENDOR_LIBRARIES = /[\\/]node_modules[\\/](?:\.pnpm[\\/])?(?:react|react-dom|scheduler|react-router|react-router-dom|@remix-run[\\/+]router|@tanstack[\\/+]query-core|@tanstack[\\/+]react-query)[@\\/]/

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (CHART_LIBRARIES.test(id)) return 'echarts'
          if (VENDOR_LIBRARIES.test(id) || /commonjsHelpers/.test(id)) return 'vendor'
          return undefined
        },
      },
    },
  },
})
