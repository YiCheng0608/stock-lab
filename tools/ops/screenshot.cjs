#!/usr/bin/env node
// Headless Edge (or Chrome) screenshots over the DevTools protocol (Issue #227).
// For each width: go to about:blank, resize, load the page, wait until no skeleton / aria-busy element and no
// request is left, wait for the web fonts (up to FONT_WAIT_MS a run),
// open every <details>, then save <name>-<width>.png (full page) and <name>-<width>.txt
// (document.body.innerText). Prints one JSON line per width with scrollWidth, clientWidth,
// console errors and failed /api/ responses. Exit 1 when a width never became ready.
'use strict'

const { spawn, spawnSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const USAGE = `usage: node tools/ops/screenshot.cjs --url <page> --out <dir> [options]

  --url <page>         page to capture, e.g. http://127.0.0.1:4227/themes
  --out <dir>          output directory (created when missing)
  --name <name>        file prefix; default from the URL path ("/" -> "today")
  --widths <list>      comma separated viewport widths; default 1280,390
  --wait-for <css>     also wait until this selector exists
  --click <css>        after the page is ready, click this element and wait again;
                       repeatable, in order (e.g. --click '#stock-tab-research')
  --type <css>=<text>  after the clicks, focus this element, type the text and wait again;
                       repeatable, in order (e.g. --type '.navbar-search input=示範'); split at the
                       first "=", so the selector cannot contain "=" (the text can)
  --timeout-ms <n>     per-width ready timeout; default 60000
  --browser <path>     browser executable; default $SCREENSHOT_BROWSER, then Edge, then Chrome
  -h, --help           show this help

Writes <out>/<name>-<width>.png and <out>/<name>-<width>.txt and prints one JSON line per
width: {"url","finalUrl","width","ready","png","txt","scrollWidth","clientWidth","overflow",
"candidateRows","graphics","touchTargets","consoleErrors","httpErrors","httpErrorCount","apiRequests","apiRequestCount","missingClicks","pendingRequests","fonts"}
(fonts, Issue 1844: {"loaded","waitedMs","pending","failed"}: loaded false when the page was measured and captured
without all its web fonts, after waiting at most 5 s a run; pending: the font requests given up on, failed: the ones that
failed. Neither makes a width not ready. Another origin's font that answers 429 or 5xx is not in httpErrors; any other 4xx,
e.g. a mistyped font URL, is in both. pendingRequests: when a width never became ready, the requests still in flight when the wait gave up, each
{"url","method","seconds"} with seconds since it was sent, the first 20; [] when ready. candidateRows: per
shown today-list row, its rank, the number block's scroll and client width, and the number cells the
AI button covers or the row's edge cuts; null when that probe throws. httpErrors lists the first 50
failed responses, httpErrorCount counts all of them; apiRequests: the /api/ requests of the width, answered, failed,
cancelled or still in flight at the end, as {"url","status","seconds"} (status null without a response), the 20
slowest first; apiRequestCount counts all of them, Issue 1824; graphics: every score bar and strength block with its
label, value, fill share and colour, Issue 654; touchTargets: at 640px and below, the shown controls under 44 x 44 px,
{"width","checked","small","smallCount"}, null when that probe throws, Issue 1667). Exit 0 when every width became ready, 1 otherwise, 2 on usage.`

// Phone widths use mobile emulation; heights are the viewport before the full-page capture.
const MOBILE_MAX_WIDTH = 600
const VIEWPORT_HEIGHT = { desktop: 900, mobile: 844 }
const MAX_CAPTURE_HEIGHT = 20000
// A cold browser start on a shared CI runner can take well over 30 s.
const BROWSER_START_MS = 90000
const POLL_MS = 250
// The page is ready after this many consecutive polls with no loading marker.
const STABLE_POLLS = 3
const LOADING_SELECTOR = '.skeleton, [aria-busy="true"]'
// The app ships no favicon; its 404 is not a page failure.
const IGNORED_HTTP = /\/favicon\.ico(\?|$)/
const HTTP_ERRORS_SHOWN = 50
const PENDING_SHOWN = 20
// Web fonts (Issue 1844): how long one run, all widths together, waits for them once nothing else is loading. A run and
// not a width, so a font host that hangs costs CI verify this much per browser start and no more.
const FONT_WAIT_MS = 5000
const API_REQUEST = /^https?:\/\/[^/]+\/api\//
const API_REQUESTS_SHOWN = 20

function parseArgs(argv) {
  const options = { widths: [1280, 390], timeoutMs: 60000, clicks: [], types: [] }
  const names = {
    '--url': 'url', '--out': 'out', '--name': 'name', '--widths': 'widths',
    '--wait-for': 'waitFor', '--timeout-ms': 'timeoutMs', '--browser': 'browser', '--click': 'clicks', '--type': 'types',
  }
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (arg === '-h' || arg === '--help') return { help: true }
    const key = names[arg]
    if (!key) throw new Error(`unknown argument: ${arg}`)
    const value = argv[i + 1]
    if (value === undefined || value.startsWith('--')) throw new Error(`${arg} needs a value`)
    i += 1
    if (key === 'widths') {
      options.widths = value.split(',').map((item) => Number(item.trim()))
      if (!options.widths.length || options.widths.some((w) => !Number.isInteger(w) || w < 200 || w > 4000)) {
        throw new Error('--widths must be integers between 200 and 4000')
      }
    } else if (key === 'clicks') {
      options.clicks.push(value)
    } else if (key === 'types') {
      const split = value.indexOf('=')
      if (split < 1 || split === value.length - 1) throw new Error('--type must be <css>=<text>')
      options.types.push({ selector: value.slice(0, split), text: value.slice(split + 1) })
    } else if (key === 'timeoutMs') {
      options.timeoutMs = Number(value)
      if (!Number.isInteger(options.timeoutMs) || options.timeoutMs <= 0) throw new Error('--timeout-ms must be a positive integer')
    } else {
      options[key] = value
    }
  }
  if (!options.url) throw new Error('--url is required')
  if (!options.out) throw new Error('--out is required')
  if (!/^https?:\/\//.test(options.url)) throw new Error('--url must start with http:// or https://')
  if (options.name !== undefined && !/^[A-Za-z0-9._-]+$/.test(options.name)) throw new Error('--name may only use letters, digits, ".", "_" and "-"')
  options.name = options.name ?? defaultName(options.url)
  return options
}

// "/" -> "today", "/themes?board=theme" -> "themes-board-theme", "/stocks/TWSE/2330" -> "stocks-TWSE-2330".
function defaultName(url) {
  const parsed = new URL(url)
  const parts = [parsed.pathname, parsed.search].join('-').split(/[^A-Za-z0-9]+/).filter(Boolean)
  return parts.length ? parts.join('-') : 'today'
}

function findBrowser(env = process.env, platform = process.platform, exists = fs.existsSync) {
  if (env.SCREENSHOT_BROWSER) return env.SCREENSHOT_BROWSER
  const candidates = platform === 'win32'
    ? [
        path.join(env['ProgramFiles(x86)'] ?? 'C:\\Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        path.join(env.ProgramFiles ?? 'C:\\Program Files', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        path.join(env.ProgramFiles ?? 'C:\\Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe'),
      ]
    : platform === 'darwin'
      ? ['/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
      : ['/usr/bin/microsoft-edge', '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser']
  return candidates.find((candidate) => exists(candidate)) ?? null
}

function browserArgs(profileDir, platform = process.platform) {
  const args = [
    '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profileDir}`,
    '--no-first-run', '--no-default-browser-check', '--disable-gpu', '--hide-scrollbars',
    '--disable-extensions', '--mute-audio',
  ]
  // Ubuntu 24.04 restricts unprivileged user namespaces, which the Chrome sandbox needs;
  // CI containers also give /dev/shm too little room for the renderer.
  if (platform === 'linux') args.push('--no-sandbox', '--disable-dev-shm-usage')
  return [...args, 'about:blank']
}

function viewport(width) {
  const mobile = width <= MOBILE_MAX_WIDTH
  return { width, height: mobile ? VIEWPORT_HEIGHT.mobile : VIEWPORT_HEIGHT.desktop, deviceScaleFactor: 1, mobile }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// The browser writes DevToolsActivePort once it listens; stop early when it fails first.
async function waitForPortFile(file, child, stderr, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const text = fs.readFileSync(file, 'utf8')
      if (text.includes('\n')) return text
    } catch {
      // not written yet
    }
    // Exit 0 is not a failure: msedge.exe on Windows can hand off to another process and exit.
    if ((child.exitCode !== null && child.exitCode !== 0) || child.signalCode !== null) {
      throw new Error(`browser exited (${child.exitCode ?? child.signalCode}) before listening; stderr: ${stderr.tail() || '(empty)'}`)
    }
    await sleep(100)
  }
  throw new Error(`browser did not write ${file} within ${timeoutMs} ms; stderr: ${stderr.tail() || '(empty)'}`)
}

// Keeps the last few KB of the browser's stderr for error messages.
function stderrTail(stream, limit = 4000) {
  let text = ''
  stream.setEncoding('utf8')
  stream.on('data', (chunk) => { text = (text + chunk).slice(-limit) })
  return { tail: () => text.trim().split('\n').slice(-15).join(' | ') }
}

class Cdp {
  constructor(url) {
    this.nextId = 1
    this.pending = new Map()
    this.listeners = []
    this.socket = new WebSocket(url)
    this.opened = new Promise((resolve, reject) => {
      this.socket.addEventListener('open', resolve, { once: true })
      this.socket.addEventListener('error', () => reject(new Error('DevTools socket failed')), { once: true })
    })
    this.socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data)
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id)
        this.pending.delete(message.id)
        if (message.error) reject(new Error(`${message.error.message} (${message.error.code})`))
        else resolve(message.result)
      } else if (message.method) {
        this.listeners.forEach((listener) => listener(message))
      }
    })
  }

  send(method, params = {}) {
    const id = this.nextId
    this.nextId += 1
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      this.socket.send(JSON.stringify({ id, method, params }))
    })
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
    if (result.exceptionDetails) throw new Error(`page script failed: ${result.exceptionDetails.text}`)
    return result.result.value
  }

  close() {
    this.socket.close()
  }
}

// A font (or font style sheet) in flight holds back the load event, so once the font wait is over the page counts as
// loaded when its scripts have run (DOMContentLoaded ended) instead.
const READY_PROBE = (waitFor, fontsGivenUp = false) => `(() => {
  ${fontsGivenUp
    ? "if (!(performance.getEntriesByType('navigation')[0]?.domContentLoadedEventEnd > 0)) return false"
    : "if (document.readyState !== 'complete') return false"}
  if (document.querySelector(${JSON.stringify(LOADING_SELECTOR)})) return false
  ${waitFor ? `if (!document.querySelector(${JSON.stringify(waitFor)})) return false` : ''}
  return true
})()`

const FONTS_LOADING_PROBE = "document.fonts.status === 'loading'"
const FONT_FACE_FAILED_PROBE = "Array.from(document.fonts).some((face) => face.status === 'error')"
// A pending style sheet blocks the page's scripts: removing its <link> lets the page start without it.
const DROP_STYLE_SHEETS = (urls) => `(() => {
  const urls = ${JSON.stringify(urls)}
  document.querySelectorAll('link[rel~="stylesheet"]').forEach((link) => { if (urls.includes(link.href)) link.remove() })
})()`

// The today list's rows (Issue 608): a clipped or covered number leaves the page width alone (the list's
// overflow: hidden cuts it), so T1's overflow cannot see it. Per shown row: the number block's scroll and client
// width, the number labels and values the AI button covers, and the ones past the row's left or right edge.
// Empty when the page has no candidate row; null when the probe throws (Issue 609), so one bad row cannot fail
// the whole capture: T17 judges a missing measurement as a failure.
const CANDIDATE_ROWS_PROBE = `(() => { try {
  const box = (el) => el.getBoundingClientRect()
  const label = (el) => (el.tagName === 'DT' ? 'dt ' : 'dd ') + el.textContent.replace(/\\s+/g, ' ').trim()
  return Array.from(document.querySelectorAll('.candidate-row')).filter((row) => !row.hidden).map((row) => {
    const nums = row.querySelector('.candidate-row-nums')
    const toggle = row.querySelector('.candidate-ai-toggle')
    const cells = nums ? Array.from(nums.querySelectorAll(':scope > div > dt, :scope > div > dd')) : []
    const edge = box(row)
    const t = toggle ? box(toggle) : null
    const covered = t ? cells.filter((cell) => {
      const c = box(cell)
      return Math.min(c.right, t.right) - Math.max(c.left, t.left) > 0.5 && Math.min(c.bottom, t.bottom) - Math.max(c.top, t.top) > 0.5
    }) : []
    const clipped = cells.filter((cell) => { const c = box(cell); return c.right > edge.right + 0.5 || c.left < edge.left - 0.5 })
    return {
      rank: Number(row.dataset.candidateRank),
      numsScrollWidth: nums ? nums.scrollWidth : null,
      numsClientWidth: nums ? nums.clientWidth : null,
      covered: covered.map(label),
      clipped: clipped.map(label),
    }
  })
} catch (error) { return null } })()`

// Issue 654: every score bar (.score-bar) and strength block (.strength-chip) in document order, after every
// <details> is open: its aria-label and data value, the fill's share of the track (null without a fill, or when the
// track has no width, e.g. a hidden row), and for a block the rendered ::before colour and opacity next to the
// --color-up / --color-down tokens resolved the same way, so page_checks.py can tell the hue and step.
const GRAPHICS_PROBE = `(() => { try {
  const resolve = (token) => {
    const probe = document.createElement('span')
    probe.style.color = 'var(' + token + ')'
    document.body.appendChild(probe)
    const value = getComputedStyle(probe).color
    probe.remove()
    return value
  }
  const tokens = { up: resolve('--color-up'), down: resolve('--color-down') }
  const items = Array.from(document.querySelectorAll('.score-bar, .strength-chip')).map((el) => {
    if (el.classList.contains('score-bar')) {
      const track = el.querySelector('.score-bar-track')
      const fill = el.querySelector('.score-bar-fill')
      const width = track ? track.getBoundingClientRect().width : 0
      return {
        kind: 'bar',
        label: el.getAttribute('aria-label'),
        score: el.dataset.score ?? null,
        fill: fill && width > 0 ? Math.round((fill.getBoundingClientRect().width / width) * 1000) / 1000 : null,
        hasFill: Boolean(fill),
        trackWidth: Math.round(width * 10) / 10,
        // A row hidden on purpose (the today list past its first 10) has no box; a shown one always does.
        visible: el.getClientRects().length > 0,
      }
    }
    const before = getComputedStyle(el, '::before')
    return {
      kind: 'chip',
      label: el.getAttribute('aria-label'),
      strength: el.dataset.strength ?? null,
      text: el.textContent,
      background: before.backgroundColor,
      opacity: Number(before.opacity),
    }
  })
  return { tokens, items }
} catch (error) { return null } })()`

// Issue 668: each shown row's open detail, after every <details> is open. Squeezing the AI note into a narrow
// column leaves innerText alone, so page_checks.py reads the boxes: the note's text width and font size (the text is
// the first part's <dd>, or the empty-state line), the side block's box, and the AI badge's box with the detail's
// leaf elements it intersects (not its own text). Empty when the page has no open detail; null when the probe throws
// (Issue 609): T21 judges a missing measurement as undetermined.
// Issue 1667 (DESIGN_SYSTEM §8 觸控區): at 640px and below every main control is at least 44 x 44 px. Every shown link,
// button, form control, suggestion option and tab, after every <details> is open, except the inline ones the rule leaves
// out (a text link or a term in a sentence); a check box or radio counts with its whole label. Returns the width, how
// many were measured and the first TOUCH_SHOWN too small (tag, class, text, size) with their count; above 640px nothing
// is measured (checked 0). null when the probe throws, which page_checks.py judges undetermined.
const TOUCH_MIN_PX = 44
const TOUCH_MAX_WIDTH = 640
const TOUCH_SHOWN = 30
const TOUCH_SELECTOR = 'a[href], button, select, textarea, input:not([type="hidden"]), [role="option"], [role="tab"]'
const TOUCH_EXEMPT = '.text-link, .term-button, .sr-only, .sr-only *'
const TOUCH_TARGETS_PROBE = `(() => { try {
  const width = window.innerWidth
  if (width > ${TOUCH_MAX_WIDTH}) return { width, checked: 0, small: [], smallCount: 0 }
  const round = (value) => Math.round(value * 10) / 10
  const small = []
  let checked = 0
  for (const el of Array.from(document.querySelectorAll(${JSON.stringify(TOUCH_SELECTOR)}))) {
    if (el.matches(${JSON.stringify(TOUCH_EXEMPT)})) continue
    const own = el.getBoundingClientRect()
    if (!own.width || !own.height || getComputedStyle(el).visibility === 'hidden') continue
    const label = el.matches('input[type="checkbox"], input[type="radio"]') ? el.closest('label') : null
    const box = label ? label.getBoundingClientRect() : own
    checked += 1
    if (box.width + 0.5 >= ${TOUCH_MIN_PX} && box.height + 0.5 >= ${TOUCH_MIN_PX}) continue
    small.push({
      tag: el.tagName.toLowerCase(),
      className: typeof el.className === 'string' ? el.className : '',
      text: (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim().slice(0, 20),
      width: round(box.width),
      height: round(box.height),
    })
  }
  return { width, checked, small: small.slice(0, ${TOUCH_SHOWN}), smallCount: small.length }
} catch (error) { return null } })()`

const CANDIDATE_DETAILS_PROBE = `(() => { try {
  const rect = (el) => { const b = el.getBoundingClientRect(); return { left: Math.round(b.left * 10) / 10, right: Math.round(b.right * 10) / 10, top: Math.round(b.top * 10) / 10, bottom: Math.round(b.bottom * 10) / 10, width: Math.round(b.width * 10) / 10 } }
  const meets = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5
  const label = (el) => el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).join('.') : '') + ' ' + el.textContent.replace(/\\s+/g, ' ').trim().slice(0, 30)
  return Array.from(document.querySelectorAll('.candidate-row > .candidate-detail[open]')).filter((detail) => !detail.closest('.candidate-row').hidden && detail.getClientRects().length > 0).map((detail) => {
    const note = detail.querySelector('.candidate-note')
    const text = note ? note.querySelector('.candidate-note-parts dd, .candidate-note-empty') : null
    const side = detail.querySelector('.candidate-detail-side')
    const badge = note ? note.querySelector('.ai-inference-head .badge') : null
    const b = badge ? badge.getBoundingClientRect() : null
    const overlaps = b ? Array.from(detail.querySelectorAll('*')).filter((el) => el.children.length === 0 && el !== badge && !badge.contains(el) && el.getClientRects().length > 0 && meets(el.getBoundingClientRect(), b)).map(label) : []
    return {
      rank: Number(detail.closest('.candidate-row').dataset.candidateRank),
      noteState: note ? note.dataset.noteState ?? null : null,
      note: note ? rect(note) : null,
      textWidth: text ? Math.round(text.getBoundingClientRect().width * 10) / 10 : null,
      fontSize: text ? parseFloat(getComputedStyle(text).fontSize) : null,
      side: side ? rect(side) : null,
      badge: badge ? rect(badge) : null,
      badgeOverlaps: overlaps,
    }
  })
} catch (error) { return null } })()`

// Ready: no loading marker, no request in flight (the navbar date badge has no skeleton), and the web fonts loaded or
// given up on. The font wait has its own limit (watch.fontBudgetMs), so it does not use up timeoutMs.
async function waitReady(cdp, watch, waitFor, timeoutMs) {
  let deadline = Date.now() + timeoutMs
  let stable = 0
  while (Date.now() < deadline) {
    const started = Date.now()
    const idle = Array.from(watch.inflight.values()).every((request) => request.font)
    const fontsPending = idle && (watch.inflight.size > 0 || (await cdp.evaluate(FONTS_LOADING_PROBE)))
    if (fontsPending && watch.fontBudgetMs > 0) {
      stable = 0
      await sleep(POLL_MS)
      const spent = Date.now() - started
      watch.fontBudgetMs -= spent
      watch.fonts.waitedMs += spent
      deadline += spent
      continue
    }
    if (fontsPending) await giveUpStyleSheets(cdp, watch)
    stable = idle && (await cdp.evaluate(READY_PROBE(waitFor, fontsPending))) ? stable + 1 : 0
    if (stable >= STABLE_POLLS) return true
    await sleep(POLL_MS)
  }
  watch.pending = pendingRequests(watch)
  return false
}

async function giveUpStyleSheets(cdp, watch) {
  const urls = Array.from(watch.inflight.values()).filter((request) => request.styleSheet).map((request) => request.url)
  if (!urls.length) return
  urls.forEach((url) => watch.fonts.dropped.add(url))
  await cdp.evaluate(DROP_STYLE_SHEETS(urls))
}

// The width's web fonts at the moment of the measurement.
function fontReport(watch, faceFailed) {
  const waiting = Array.from(watch.inflight.values()).filter((request) => request.font).map((request) => request.url)
  const pending = Array.from(new Set([...watch.fonts.dropped, ...waiting]))
  const failed = Array.from(watch.fonts.failed)
  return {
    loaded: !pending.length && !failed.length && !faceFailed,
    waitedMs: watch.fonts.waitedMs,
    pending: pending.slice(0, PENDING_SHOWN),
    failed: failed.slice(0, PENDING_SHOWN),
  }
}

// A font file, or a style sheet from another origin: the app's own CSS is same-origin, the web fonts' is not. Every
// external style sheet counts as a font because Google Fonts' is the only one: adding another external CSS means changing
// this, or its failure passes for a missing font. The app serves no font itself either: a same-origin font that hangs
// also ends as ready (exit 0), so look at this again before self-hosting the fonts.
function fontRequest(params) {
  let external = false
  try {
    external = new URL(params.request.url).origin !== new URL(params.documentURL).origin
  } catch {
    // no document URL: not another origin's
  }
  const styleSheet = external && params.type === 'Stylesheet'
  const font = styleSheet || params.type === 'Font'
  return { font, styleSheet, externalFont: font && external }
}

// What a wait that gave up was still waiting for (Issue 1351): url, method and seconds since sent.
function pendingRequests(watch, now = Date.now()) {
  return Array.from(watch.inflight.values()).slice(0, PENDING_SHOWN).map((request) => ({
    url: request.url,
    method: request.method,
    seconds: Math.round((now - request.sentAt) / 100) / 10,
  }))
}

// The width's requests from the browser's Network events (Issue 1824): what is in flight, and how long each /api/
// request took until its body ended, it failed or it was cancelled. The event's own clock, not this process's.
function trackRequest(watch, method, params) {
  if (method === 'Network.requestWillBeSent') {
    // A redirect reuses the request id; keep the first send time, show the latest URL.
    const first = watch.inflight.get(params.requestId)
    watch.inflight.set(params.requestId, {
      url: params.request.url,
      method: params.request.method,
      sentAt: first?.sentAt ?? Date.now(),
      startedAt: first?.startedAt ?? params.timestamp,
      status: null,
      ...fontRequest(params),
    })
    return
  }
  // Every DevTools event comes through here, some without params: the method first.
  const ended = method === 'Network.loadingFinished' || method === 'Network.loadingFailed'
  if (!ended && method !== 'Network.responseReceived') return
  const request = watch.inflight.get(params.requestId)
  if (!request) return
  if (!ended) {
    request.status = params.response.status
  } else {
    watch.inflight.delete(params.requestId)
    if (request.font && (request.status >= 400 || (method === 'Network.loadingFailed' && !params.canceled))) watch.fonts.failed.add(request.url)
    if (API_REQUEST.test(request.url)) watch.apiRequests.push(apiRequest(request, params.timestamp - request.startedAt))
  }
}

function apiRequest(request, seconds) {
  return { url: request.url, status: request.status, seconds: Math.round(seconds * 1000) / 1000 }
}

// Slowest first, so a cut list never hides the slowest; what is still in flight counts with its time so far.
function apiRequests(watch, now = Date.now()) {
  const waiting = Array.from(watch.inflight.values()).filter((request) => API_REQUEST.test(request.url))
    .map((request) => apiRequest(request, (now - request.sentAt) / 1000))
  const all = [...watch.apiRequests, ...waiting].sort((a, b) => b.seconds - a.seconds)
  return { apiRequests: all.slice(0, API_REQUESTS_SHOWN), apiRequestCount: all.length }
}

const newFonts = () => ({ waitedMs: 0, dropped: new Set(), failed: new Set() })

async function captureWidth(cdp, options, width, watch) {
  // Leave the previous width's page before resizing (Issue 1351): resized, the old page starts requests for its
  // new layout (a phone chart's bars, another font slice), the navigation then cancels them and the browser sends
  // no loadingFinished or loadingFailed, so they would stay in flight and the width would never become ready.
  await cdp.send('Page.navigate', { url: 'about:blank' })
  await sleep(POLL_MS)
  // Cleared after the old page is gone: what its unload logs belongs to no width.
  watch.consoleErrors.length = 0
  watch.httpErrors.length = 0
  watch.apiRequests.length = 0
  watch.inflight.clear()
  watch.pending = []
  watch.fonts = newFonts()
  await cdp.send('Emulation.setDeviceMetricsOverride', viewport(width))
  await cdp.send('Page.navigate', { url: options.url })
  await sleep(POLL_MS)
  let ready = await waitReady(cdp, watch, options.waitFor, options.timeoutMs)
  const missingClicks = []
  for (const selector of options.clicks) {
    const clicked = await cdp.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true })()`)
    if (!clicked) missingClicks.push(selector)
    await sleep(POLL_MS)
    ready = (await waitReady(cdp, watch, options.waitFor, options.timeoutMs)) && ready
  }
  for (const { selector, text } of options.types) {
    const focused = await cdp.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.focus(); return document.activeElement === el })()`)
    if (!focused) { missingClicks.push(selector); continue }
    await cdp.send('Input.insertText', { text })
    await sleep(POLL_MS)
    ready = (await waitReady(cdp, watch, options.waitFor, options.timeoutMs)) && ready
  }
  if (missingClicks.length) ready = false
  await cdp.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true }); true")
  // Opening <details> can mount more content; give it one more settle.
  if (ready) ready = await waitReady(cdp, watch, options.waitFor, Math.min(options.timeoutMs, 10000))
  const metrics = await cdp.evaluate(`({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    scrollHeight: document.documentElement.scrollHeight,
    text: document.body ? document.body.innerText : '',
    finalUrl: location.href,
    candidateRows: ${CANDIDATE_ROWS_PROBE},
    graphics: ${GRAPHICS_PROBE},
    candidateDetails: ${CANDIDATE_DETAILS_PROBE},
    touchTargets: ${TOUCH_TARGETS_PROBE},
    fontFaceFailed: ${FONT_FACE_FAILED_PROBE},
  })`)
  const fonts = fontReport(watch, metrics.fontFaceFailed)
  const shot = await cdp.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: Math.max(width, metrics.scrollWidth), height: Math.min(metrics.scrollHeight, MAX_CAPTURE_HEIGHT), scale: 1 },
  })
  const png = path.join(options.out, `${options.name}-${width}.png`)
  const txt = path.join(options.out, `${options.name}-${width}.txt`)
  fs.writeFileSync(png, Buffer.from(shot.data, 'base64'))
  fs.writeFileSync(txt, metrics.text, 'utf8')
  return {
    url: options.url,
    // Where the page ended up after client-side redirects (#493: /actions must land on /watch).
    finalUrl: metrics.finalUrl,
    width,
    ready,
    png: png.split(path.sep).join('/'),
    txt: txt.split(path.sep).join('/'),
    scrollWidth: metrics.scrollWidth,
    clientWidth: metrics.clientWidth,
    overflow: metrics.scrollWidth > metrics.clientWidth,
    candidateRows: metrics.candidateRows,
    graphics: metrics.graphics,
    candidateDetails: metrics.candidateDetails,
    touchTargets: metrics.touchTargets,
    consoleErrors: watch.consoleErrors.slice(0, 10),
    // The list is capped; the count tells page_checks.py whether it saw every failed response (Issue 609).
    httpErrors: watch.httpErrors.slice(0, HTTP_ERRORS_SHOWN),
    httpErrorCount: watch.httpErrors.length,
    ...apiRequests(watch),
    missingClicks,
    pendingRequests: ready ? [] : watch.pending,
    fonts,
  }
}

// Browser helper processes can hold profile files for a few seconds after the browser exits.
async function removeProfile(profileDir) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      fs.rmSync(profileDir, { recursive: true, force: true })
      return
    } catch (error) {
      if (attempt >= 20) {
        console.error(`screenshot: warning: could not remove ${profileDir}: ${error.message}`)
        return
      }
      await sleep(500)
    }
  }
}

async function run(options) {
  const browser = options.browser ?? findBrowser()
  if (!browser) throw new Error('no Edge or Chrome found; pass --browser or set SCREENSHOT_BROWSER')
  fs.mkdirSync(options.out, { recursive: true })
  // The profile lives in the system temp dir: a browser helper that writes after removeProfile
  // must not leave it in the output directory (Issue 750).
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'stock-lab-browser-'))
  const child = spawn(browser, browserArgs(profileDir), { stdio: ['ignore', 'ignore', 'pipe'] })
  const stderr = stderrTail(child.stderr)
  const exited = new Promise((resolve) => child.once('exit', resolve))
  let cdp
  let allReady = true
  try {
    const active = await waitForPortFile(path.join(profileDir, 'DevToolsActivePort'), child, stderr, BROWSER_START_MS)
    const port = active.split('\n')[0].trim()
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
    const page = targets.find((target) => target.type === 'page')
    if (!page) throw new Error('browser has no page target')
    cdp = new Cdp(page.webSocketDebuggerUrl)
    await cdp.opened
    const watch = { consoleErrors: [], httpErrors: [], apiRequests: [], inflight: new Map(), pending: [], fonts: newFonts(), fontBudgetMs: FONT_WAIT_MS }
    cdp.listeners.push((message) => {
      const { method, params } = message
      // Another origin's font host that is busy (429, 5xx) is reported in fonts.failed only: the page itself is not
      // broken. Any other 4xx is: a mistyped font URL answers 400 every time.
      const fontHostBusy = method === 'Network.responseReceived' && (params.response.status === 429 || params.response.status >= 500)
        && watch.inflight.get(params.requestId)?.externalFont
      trackRequest(watch, method, params)
      if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
        watch.consoleErrors.push(params.args.map((arg) => arg.value ?? arg.description ?? '').join(' ').slice(0, 300))
      } else if (method === 'Runtime.exceptionThrown') {
        watch.consoleErrors.push((params.exceptionDetails.exception?.description ?? params.exceptionDetails.text).slice(0, 300))
      } else if (method === 'Network.responseReceived' && params.response.status >= 400 && !fontHostBusy && !IGNORED_HTTP.test(params.response.url)) {
        watch.httpErrors.push(`${params.response.status} ${params.response.url}`)
      }
    })
    await Promise.all([cdp.send('Page.enable'), cdp.send('Runtime.enable'), cdp.send('Network.enable')])
    for (const width of options.widths) {
      const result = await captureWidth(cdp, options, width, watch)
      allReady = allReady && result.ready
      console.log(JSON.stringify(result))
    }
  } finally {
    if (cdp) {
      await cdp.send('Browser.close').catch(() => {})
      cdp.close()
    }
    await Promise.race([exited, sleep(5000)])
    if (child.exitCode === null) child.kill()
    await Promise.race([exited, sleep(5000)])
    await removeProfile(profileDir)
  }
  return allReady ? 0 : 1
}

function main(argv) {
  let options
  try {
    options = parseArgs(argv)
  } catch (error) {
    console.error(`screenshot: ${error.message}\n\n${USAGE}`)
    return Promise.resolve(2)
  }
  if (options.help) {
    console.log(USAGE)
    return Promise.resolve(0)
  }
  return run(options).catch((error) => {
    console.error(`screenshot: ${error.message}`)
    return 1
  })
}

if (require.main === module) {
  // Node 20 keeps the WebSocket global behind a flag; Node 22 has it by default.
  if (typeof WebSocket === 'undefined') {
    const result = spawnSync(process.execPath, ['--experimental-websocket', __filename, ...process.argv.slice(2)], { stdio: 'inherit' })
    process.exit(result.status ?? 1)
  }
  main(process.argv.slice(2)).then((code) => { process.exitCode = code })
}

module.exports = { FONT_WAIT_MS, apiRequests, trackRequest, pendingRequests, parseArgs, defaultName, findBrowser, browserArgs, viewport, CANDIDATE_ROWS_PROBE, CANDIDATE_DETAILS_PROBE, TOUCH_TARGETS_PROBE, TOUCH_MIN_PX, USAGE }
