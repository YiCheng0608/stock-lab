// stock-lab's outbound check for Node (#1465; #834, docs/DATA_SOURCES.md 盤中報價): unmasked Fugle
// quotes, the rules of quote_guard.py hits() on the one copy of the patterns, quote_patterns.json.
// tools/ops/workflow.json outbound_checks names it; the hook (agent_guard.cjs) loads it and runs it
// on every text it finds on its way to GitHub. What an outbound check gives: NAME, REFUSAL.hook and
// hits(text) (docs/ops/WORKFLOW_CONFIG.md 出站內容檢查). quote_guard_cases.json binds the two
// implementations: agent_guard.test.cjs runs it here, backend/tests/test_quote_guard.py there.
'use strict';

const fs = require('node:fs');
const path = require('node:path');

// What the check looks for, in the hook's 「無法檢查有沒有 <NAME>」.
const NAME = '富果報價';
// The hook's reason on a hit (the lines and kinds follow it).
const REFUSAL = {
  hook: '本文有沒遮的富果報價，不得送上 GitHub；先跑 python tools/ops/quote_guard.py mask <檔> 再貼（docs/DATA_SOURCES.md 盤中報價）',
};
const OPENERS = { '[': ']', '{': '}', '(': ')' };
let quoteCompiled = null;

function quotePatterns() {
  if (!quoteCompiled) {
    const data = JSON.parse(fs.readFileSync(path.join(__dirname, 'quote_patterns.json'), 'utf8'));
    const names = data.fields.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
    quoteCompiled = {
      templates: Object.entries(data.templates).map(([key, rx]) => [key, new RegExp(rx)]),
      fields: new RegExp(`(?<![A-Za-z0-9_])(${names})${data.field_head}`, 'g'),
      scalar: new RegExp(data.scalar, 'y'),
      reprOpen: new RegExp(data.repr.open, 'g'),
      reprValue: new RegExp(data.repr.value),
      record: new RegExp(data.record),
      levels: data.levels,
    };
  }
  return quoteCompiled;
}

// quote_guard.py value_end: the balanced close of the bracket at `start`, quotes skipped, or the
// end of its line when it never closes.
function quoteValueEnd(text, start) {
  const stack = [];
  let quote = '';
  for (let i = start; i < text.length; i += 1) {
    const ch = text[i];
    if (quote) {
      if (ch === '\\') i += 1;
      else if (ch === quote) quote = '';
    } else if (ch === '"' || ch === "'") quote = ch;
    else if (OPENERS[ch]) stack.push(OPENERS[ch]);
    else if (stack.length && ch === stack[stack.length - 1]) {
      stack.pop();
      if (!stack.length) return i + 1;
    }
  }
  const lineEnd = text.indexOf('\n', start);
  return lineEnd < 0 ? text.length : lineEnd;
}

const isNumber = (v) => typeof v === 'number';

// Every hit of `text` as `<line>: <kind>`, the rules of quote_guard.py hits().
function quoteHits(text) {
  const c = quotePatterns();
  const templateHits = (line) => c.templates.filter(([, re]) => re.test(line)).map(([key]) => `template:${key}`);
  const found = new Set();
  text.split('\n').forEach((line, i) => {
    const add = (kind) => found.add(`${i + 1}: ${kind}`);
    templateHits(line).forEach(add);
    const match = c.record.exec(line);
    let record = null;
    try {
      const value = match && JSON.parse(match[1]);
      if (value && typeof value === 'object' && !Array.isArray(value)) record = value;
    } catch {}
    if (record && typeof record.text === 'string') {
      if (templateHits(record.text).length) add('message');
    } else if (line.startsWith('--- message ')) add('message');
    const levels = record && record[c.levels.key];
    if (levels && typeof levels === 'object' && !Array.isArray(levels)) {
      const entries = Object.values(levels).filter((e) => e && typeof e === 'object');
      if (entries.some((e) => c.levels.quotes.some((name) => isNumber(e[name])))) add('levels');
    }
  });
  const lineOf = (at) => text.slice(0, at).split('\n').length;
  for (const match of text.matchAll(c.fields)) {
    const at = match.index + match[0].length;
    let hit;
    if (OPENERS[text[at]]) hit = /[0-9]/.test(text.slice(at, quoteValueEnd(text, at)));
    else {
      c.scalar.lastIndex = at;
      hit = c.scalar.test(text);
    }
    if (hit) found.add(`${lineOf(match.index)}: field:${match[1]}`);
  }
  for (const match of text.matchAll(c.reprOpen)) {
    const open = match.index + match[0].length;
    if (c.reprValue.test(text.slice(open, quoteValueEnd(text, open - 1)))) found.add(`${lineOf(match.index)}: repr:Quote`);
  }
  return [...found];
}

// The outbound check's hits: [line, kind] pairs, in quoteHits' order.
function hits(text) {
  return quoteHits(text).map((hit) => {
    const at = hit.indexOf(': ');
    return [Number(hit.slice(0, at)), hit.slice(at + 2)];
  });
}

module.exports = { NAME, REFUSAL, hits, quoteHits };
