// Issue 1663 evidence tool (not in the repo): headless Chrome over CDP against a running web container.
//   measure: N serial loads of the home page; time from navigation start until the AI list is readable
//            (section.ai-list with data-ai-list-state other than loading/error, recorded in the page by a
//            MutationObserver against performance.now()), plus the /api/dashboard response time.
//   shot:    one page with chosen API paths failed (500) or held (never answered), at 1280 and 390.
// usage: node home_probe.cjs measure --url URL --runs 30 --out FILE.jsonl [--timeout 60000]
//        node home_probe.cjs shot --url URL --name NAME --out DIR [--fail sub1,sub2] [--hold sub3] [--wait-ms 2500]
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const BROWSER = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'

class Cdp {
  constructor(url) {
    this.nextId = 1; this.pending = new Map(); this.listeners = []
    this.socket = new WebSocket(url)
    this.opened = new Promise((resolve, reject) => { this.socket.addEventListener('open', resolve, { once: true }); this.socket.addEventListener('error', () => reject(new Error('socket failed')), { once: true }) })
    this.socket.addEventListener('message', (event) => {
      const m = JSON.parse(event.data)
      if (m.id && this.pending.has(m.id)) { const p = this.pending.get(m.id); this.pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result) }
      else if (m.method) this.listeners.forEach((l) => l(m))
    })
  }
  send(method, params = {}) { const id = this.nextId++; return new Promise((resolve, reject) => { this.pending.set(id, { resolve, reject }); this.socket.send(JSON.stringify({ id, method, params })) }) }
  async evaluate(expression) { const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text); return r.result.value }
}

const MARK = `(() => {
  window.__listReadyAt = null; window.__listState = null
  const probe = () => {
    const el = document.querySelector('section.ai-list[data-ai-list-state]')
    const state = el && el.getAttribute('data-ai-list-state')
    if (state && state !== 'loading') { window.__listState = state; if (state !== 'error' && window.__listReadyAt === null) window.__listReadyAt = performance.now() }
  }
  new MutationObserver(probe).observe(document, { subtree: true, childList: true, attributes: true })
})()`

async function withBrowser(fn) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 't1663-chrome-'))
  const child = spawn(BROWSER, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check', '--disable-gpu', '--hide-scrollbars', '--disable-extensions', '--mute-audio', 'about:blank'], { stdio: 'ignore' })
  try {
    let text = ''
    for (let i = 0; i < 300 && !text.includes('\n'); i++) { try { text = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8') } catch {} ; await sleep(100) }
    const port = text.split('\n')[0].trim()
    const page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page')
    const cdp = new Cdp(page.webSocketDebuggerUrl); await cdp.opened
    await Promise.all([cdp.send('Page.enable'), cdp.send('Runtime.enable'), cdp.send('Network.enable')])
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: MARK })
    try { return await fn(cdp) } finally { await cdp.send('Browser.close').catch(() => {}) }
  } finally {
    await sleep(1000); if (child.exitCode === null) child.kill(); await sleep(500)
    fs.rmSync(profile, { recursive: true, force: true })
  }
}

function args(argv) { const o = {}; for (let i = 0; i < argv.length; i += 2) o[argv[i].replace(/^--/, '')] = argv[i + 1]; return o }

async function measure(o) {
  const runs = Number(o.runs ?? 30), timeout = Number(o.timeout ?? 60000), width = Number(o.width ?? 1280)
  fs.writeFileSync(o.out, '')
  await withBrowser(async (cdp) => {
    const requests = new Map()
    cdp.listeners.push(({ method, params }) => {
      if (method === 'Network.requestWillBeSent' && params.request.url.includes('/api/')) requests.set(params.requestId, { url: params.request.url, start: params.timestamp })
      if (method === 'Network.responseReceived' && requests.has(params.requestId)) requests.get(params.requestId).status = params.response.status
      if (method === 'Network.loadingFinished' && requests.has(params.requestId)) requests.get(params.requestId).end = params.timestamp
    })
    await cdp.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false })
    for (let run = 1; run <= runs; run++) {
      await cdp.send('Page.navigate', { url: 'about:blank' }); await sleep(300)
      requests.clear()
      const started = Date.now()
      await cdp.send('Page.navigate', { url: o.url })
      let ready = null, state = null
      while (Date.now() - started < timeout) {
        await sleep(50)
        try { [ready, state] = await cdp.evaluate('[window.__listReadyAt ?? null, window.__listState ?? null]') } catch { ready = null }
        if (ready !== null || state === 'error') break
      }
      let timing = null
      try { timing = await cdp.evaluate(`(() => { const n = performance.getEntriesByType('navigation')[0]; const ai = performance.getEntriesByType('resource').find((e) => e.name.includes('/api/ai-list')); const js = performance.getEntriesByType('resource').filter((e) => e.initiatorType === 'script' || e.name.endsWith('.js')); return { dcl: n && Math.round(n.domContentLoadedEventEnd), ai_start: ai && Math.round(ai.startTime), ai_end: ai && Math.round(ai.responseEnd), js_end: js.length ? Math.round(Math.max(...js.map((e) => e.responseEnd))) : null } })()`) } catch {}
      // Let the dashboard finish (or give up) before the next run, so runs stay serial.
      const until = Date.now() + timeout
      while (Date.now() < until && [...requests.values()].some((r) => r.url.includes('/api/dashboard') && r.end === undefined)) await sleep(100)
      const dash = [...requests.values()].find((r) => r.url.includes('/api/dashboard'))
      const row = { run, at: new Date(started).toISOString(), list_ready_ms: ready === null ? null : Math.round(ready), list_state: state, error: ready === null, timing,
        dashboard_ms: dash && dash.end ? Math.round((dash.end - dash.start) * 1000) : null, dashboard_status: dash?.status ?? null,
        api: [...requests.values()].map((r) => ({ path: new URL(r.url).pathname + new URL(r.url).search, status: r.status ?? null, ms: r.end ? Math.round((r.end - r.start) * 1000) : null })) }
      fs.appendFileSync(o.out, JSON.stringify(row) + '\n')
      console.log(run, row.list_ready_ms, row.list_state, row.dashboard_ms, row.dashboard_status, JSON.stringify(timing))
    }
  })
}

async function shot(o) {
  const fail = (o.fail ?? '').split(',').filter(Boolean), hold = (o.hold ?? '').split(',').filter(Boolean)
  fs.mkdirSync(o.out, { recursive: true })
  await withBrowser(async (cdp) => {
    if (fail.length || hold.length) {
      await cdp.send('Fetch.enable', { patterns: [{ urlPattern: '*/api/*' }] })
      cdp.listeners.push(({ method, params }) => {
        if (method !== 'Fetch.requestPaused') return
        const url = params.request.url
        if (fail.some((s) => url.includes(s))) cdp.send('Fetch.fulfillRequest', { requestId: params.requestId, responseCode: 500, responseHeaders: [{ name: 'Content-Type', value: 'application/json' }], body: Buffer.from('{"detail":"injected 500 (Issue 1663 screenshot)"}').toString('base64') })
        else if (hold.some((s) => url.includes(s))) { /* never answered */ }
        else cdp.send('Fetch.continueRequest', { requestId: params.requestId })
      })
    }
    for (const width of [1280, 390]) {
      await cdp.send('Page.navigate', { url: 'about:blank' }); await sleep(300)
      await cdp.send('Emulation.setDeviceMetricsOverride', { width, height: width <= 600 ? 844 : 900, deviceScaleFactor: 1, mobile: width <= 600 })
      await cdp.send('Page.navigate', { url: o.url })
      await sleep(Number(o['wait-ms'] ?? 6000))
      if (o.open) { await cdp.evaluate(`document.querySelectorAll(${JSON.stringify(o.open)}).forEach((d) => { d.open = true }); true`); await sleep(500) }
      const h = Math.min(await cdp.evaluate('document.documentElement.scrollHeight'), 5000)
      const shotData = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: h, scale: 1 } })
      fs.writeFileSync(path.join(o.out, `${o.name}-${width}.png`), Buffer.from(shotData.data, 'base64'))
      fs.writeFileSync(path.join(o.out, `${o.name}-${width}.txt`), await cdp.evaluate('document.body.innerText'))
      console.log('shot', o.name, width)
    }
  })
}

const [mode, ...rest] = process.argv.slice(2)
;(mode === 'measure' ? measure : shot)(args(rest)).catch((e) => { console.error(e); process.exitCode = 1 })
