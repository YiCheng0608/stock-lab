// The workflow tools' settings for Node (#1433): tools/ops/workflow.json beside this file,
// checked as workflow_config.py checks it (the keys, defaults and environment variables:
// docs/ops/WORKFLOW_CONFIG.md). load() throws an Error naming the file and the reason;
// a hook catches it, warns and goes on without the value (turn_hook.cjs). A key of DOCKER (#1503)
// never throws: a missing or bad one is null and docker_error says why (workflow_config.py).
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
const BOT = /^bot:[A-Za-z0-9][A-Za-z0-9_.-]*$/;
const isBotOrNull = (v) => v === null || (typeof v === "string" && BOT.test(v));
const isWindow = (v) =>
  Array.isArray(v) && v.length === 2 && v.every((t) => typeof t === "string" && TIME.test(t)) && v[0] < v[1];

const DISK_GB = ["host_min_gb", "docker_min_gb", "dispatch_host_min_gb", "dispatch_docker_min_gb"];
const DISK_KEYS = [...DISK_GB, "daily_at", "quiet"].sort();
// anonymous_volumes is not checked (workflow_config.py _disk_guard): not "delete" is "list".
const isDiskGuard = (v) =>
  v !== null && typeof v === "object" && !Array.isArray(v) &&
  Object.keys(v).filter((k) => k !== "anonymous_volumes").sort().join() === DISK_KEYS.join() &&
  DISK_GB.every((k) => isPositive(v[k])) &&
  typeof v.daily_at === "string" && TIME.test(v.daily_at) &&
  Array.isArray(v.quiet) && v.quiet.every(isWindow);

// process_health.py's checks (#1762), as workflow_config.py _process_health.
const HEALTH_LIMITS = [
  "waiting", "coordinators", "restored_tabs", "disk", "ci_minutes", "ci_cancelled", "handoffs", "schedule_overlap",
].sort();
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isProcessHealth = (v) =>
  isObject(v) && Object.keys(v).sort().join() === "daily_at,limits,weekly_issues" &&
  typeof v.daily_at === "string" && TIME.test(v.daily_at) && isPositive(v.weekly_issues) &&
  isObject(v.limits) && Object.keys(v.limits).sort().join() === HEALTH_LIMITS.join() &&
  Object.values(v.limits).every((n) => n === null || (Number.isInteger(n) && n >= 0));

const PROJECT = /^[a-z0-9][a-z0-9_-]*$/;
const PREFIX = /^[A-Za-z][A-Za-z_.-]*$/;
const isComposeProject = (v) => typeof v === "string" && PROJECT.test(v);
const isPrefixes = (v) =>
  Array.isArray(v) && v.length > 0 && v.every((p) => typeof p === "string" && PREFIX.test(p)) && new Set(v).size === v.length;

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
  close_notify_to: [isBotOrNull, "bot:<名稱>（英數、_ . -）或 null"],
  guard_rules: [isModuleOrNull, "模組名（tools/ops 底下的 .cjs 模組）或 null"],
  ci_rules: [isModuleOrNull, "模組名（tools/ci 底下的 Python 模組）或 null"],
  disk_guard: [
    isDiskGuard,
    '{"host_min_gb"、"docker_min_gb"、"dispatch_host_min_gb"、"dispatch_docker_min_gb": 正整數, "daily_at": "HH:MM", ' +
      '"quiet": [["HH:MM", "HH:MM"], …]}（這些鍵都要；另可有 anonymous_volumes，沒有別的鍵）',
  ],
  process_health: [
    isProcessHealth,
    '{"daily_at": "HH:MM", "weekly_issues": 正整數, "limits": {每項檢查: 0 以上的整數，或 null 表示不檢查}}（鍵都要，沒有別的鍵）',
  ],
};
// The Docker cleanup's keys (#1503), the same table as workflow_config.py DOCKER: a file without
// one, or with a bad one, is still read; the key is null and docker_error has the reason.
const DOCKER = {
  compose_project: [isComposeProject, "compose project 名（小寫英數開頭，只含小寫英數、_ -）"],
  task_prefixes: [isPrefixes, "任務資源名稱前綴的陣列（英文字母開頭，只含英文字母與 _ . -，至少一個、不重複）"],
};
// Keys a file may leave out: their value then (#1460; only Python uses event_sources and
// close_notify_to, #1918; #1465).
// guard_rules (#1499, only the hook reads it) is not one: a file without it cannot be read, so
// a lost line never turns the hook's docker rules off; null turns them off. ci_rules (#1514,
// only tools/ci/checks.py reads it) is required the same way.
const OPTIONAL = { event_sources: [], outbound_checks: [], close_notify_to: null };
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
  for (const [key, value] of Object.entries(OPTIONAL)) if (!(key in data)) data[key] = Array.isArray(value) ? [...value] : value;
  const missing = Object.keys(KEYS).filter((k) => !(k in data));
  if (missing.length) throw new Error(`${file}：缺鍵 ${missing.join("、")}`);
  const unknown = Object.keys(data).filter((k) => !(k in KEYS) && !(k in DOCKER) && !k.startsWith("$"));
  if (unknown.length) throw new Error(`${file}：不認得的鍵 ${unknown.join("、")}`);
  const out = {};
  for (const [key, [check, want]] of Object.entries(KEYS)) {
    if (!check(data[key])) throw new Error(`${file}：${key} 要是${want}：${JSON.stringify(data[key])}`);
    out[key] = data[key];
  }
  const problems = [];
  for (const [key, [check, want]] of Object.entries(DOCKER)) {
    if (!(key in data)) problems.push(`缺鍵 ${key}`);
    else if (!check(data[key])) problems.push(`${key} 要是${want}：${JSON.stringify(data[key])}`);
    out[key] = key in data && check(data[key]) ? data[key] : null;
  }
  out.docker_error = problems.length ? `${file}：${problems.join("；")}` : "";
  return out;
}

// $STOCK_DATA_DIR when set and not empty (the file is not read then), else
// <home>/<data_dir_name>; throws as load() does.
function dataDir(home, env = process.env, file = CONFIG) {
  const set = env[PATH_ENV.data_dir_name];
  if (set) return set;
  return path.join(home, load(file).data_dir_name);
}

module.exports = { CONFIG, KEYS, DOCKER, OPTIONAL, PATH_ENV, load, dataDir };
