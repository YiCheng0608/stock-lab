// The workflow tools' settings for Node (#1433): tools/ops/workflow.json beside this file,
// checked as workflow_config.py checks it (the keys, defaults and environment variables:
// docs/ops/WORKFLOW_CONFIG.md). load() throws an Error naming the file and the reason;
// a hook catches it, warns and goes on without the value (turn_hook.cjs).
"use strict";

const fs = require("fs");
const path = require("path");

const CONFIG = path.join(__dirname, "workflow.json");

const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;
const TIME = /^([01]\d|2[0-3]):([0-5]\d)$/;
const isName = (v) => typeof v === "string" && NAME.test(v);
const isText = (v) => typeof v === "string" && v.trim() !== "" && !v.includes("\n");
const isPositive = (v) => Number.isInteger(v) && v > 0;
const isPort = (v) => Number.isInteger(v) && v > 0 && v < 65536;
const MODULE = /^[A-Za-z_][A-Za-z0-9_]*$/;
const isModules = (v) =>
  Array.isArray(v) && v.every((m) => typeof m === "string" && MODULE.test(m)) && new Set(v).size === v.length;
const isModuleOrNull = (v) => v === null || (typeof v === "string" && MODULE.test(v));
const isWindow = (v) =>
  Array.isArray(v) && v.length === 2 && v.every((t) => typeof t === "string" && TIME.test(t)) && v[0] < v[1];

// key: [check, what a good value is] — the same table as workflow_config.py KEYS.
const KEYS = {
  github_owner: [isName, "GitHub 帳號名（英數、_ . -）"],
  github_repo: [isName, "repo 名（英數、_ . -）"],
  project_number: [isPositive, "正整數"],
  governance_issue: [isPositive, "正整數"],
  coordinator_mark: [isText, "單行、非空的字串"],
  data_dir_name: [isName, "目錄名（英數、_ . -）"],
  release_dir_name: [isName, "目錄名（英數、_ . -）"],
  slots: [isPositive, "正整數"],
  daily_window: [isWindow, '["HH:MM", "HH:MM"]，開始早於結束'],
  wake_listener_port: [isPort, "1～65535 的整數"],
  wake_service: [isName, "服務名（英數、_ . -）"],
  governance_body_limit: [isPositive, "正整數（位元組）"],
  event_sources: [isModules, "模組名的陣列（tools/ops 底下的 Python 模組，不重複，可空）"],
  outbound_checks: [isModules, "模組名的陣列（tools/ops 底下的 .py 與 .cjs 模組，不重複，可空）"],
  guard_rules: [isModuleOrNull, "模組名（tools/ops 底下的 .cjs 模組）或 null"],
};
// Keys a file may leave out: their value then (#1460; only Python uses event_sources; #1465).
// guard_rules (#1499, only the hook reads it) is not one: a file without it cannot be read, so
// a lost line never turns the hook's docker rules off; null turns them off.
const OPTIONAL = { event_sources: [], outbound_checks: [] };
// Paths made of a key: the variable wins, else <home>/<key's value>.
const PATH_ENV = { data_dir_name: "STOCK_DATA_DIR", release_dir_name: "STOCK_RELEASE_DIR" };

function load(file = CONFIG) {
  let text;
  try {
    text = fs.readFileSync(file, "utf8");
  } catch (e) {
    throw new Error(`${file}：讀不到（${e.code || e.message}）`);
  }
  let data;
  try {
    data = JSON.parse(text);
  } catch (e) {
    throw new Error(`${file}：不是有效的 JSON（${e.message}）`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error(`${file}：最外層要是物件`);
  for (const [key, value] of Object.entries(OPTIONAL)) if (!(key in data)) data[key] = [...value];
  const missing = Object.keys(KEYS).filter((k) => !(k in data));
  if (missing.length) throw new Error(`${file}：缺鍵 ${missing.join("、")}`);
  const unknown = Object.keys(data).filter((k) => !(k in KEYS) && !k.startsWith("$"));
  if (unknown.length) throw new Error(`${file}：不認得的鍵 ${unknown.join("、")}`);
  const out = {};
  for (const [key, [check, want]] of Object.entries(KEYS)) {
    if (!check(data[key])) throw new Error(`${file}：${key} 要是${want}：${JSON.stringify(data[key])}`);
    out[key] = data[key];
  }
  return out;
}

// $STOCK_DATA_DIR when set and not empty (the file is not read then), else
// <home>/<data_dir_name>; throws as load() does.
function dataDir(home, env = process.env, file = CONFIG) {
  const set = env[PATH_ENV.data_dir_name];
  if (set) return set;
  return path.join(home, load(file).data_dir_name);
}

module.exports = { CONFIG, KEYS, OPTIONAL, PATH_ENV, load, dataDir };
