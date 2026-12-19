#!/usr/bin/env node
// Claude Code PreToolUse hook (.claude/settings.json): blocks the tool calls AGENTS.md forbids.
// - Edit/Write: the target file's checkout is on branch master (the management checkout).
// - Edit/Write/NotebookEdit: the target is in the Claude Code memory directory and this session's
//   project checkout is on a task/* branch (#705; memoryDenial below).
// - Bash/PowerShell: git clean -x/-X, bare git stash, git stash pop/clear, git push --force/-f/
//   --force-with-lease/+refspec, recursive rm of the data directory (workflow.json data_dir_name
//   or the variable that holds its path, read by workflow_config.cjs).
// - Bash/PowerShell, by the project's rules (PROJECT RULES below): docker compose down -v/--volumes
//   of a project not named as a test project with -p; docker volume rm/prune and system prune
//   --volumes; docker compose build/create/run/scale/up/watch of a project that is neither a test
//   project nor production named outright (#976).
// - Bash/PowerShell/Monitor: orca worktree create without --no-parent, and a create or set that names a
//   parent (--parent-worktree/--parent-environment): new worktrees go through dispatch.sh (#1600;
//   orcaParentDenial below).
// - Bash/Monitor: an unquoted heredoc (<<EOF) whose body has a backtick the shell would run
//   (#1388; heredocBacktickDenial below).
// - Every file tool, Bash/PowerShell/Monitor, Artifact uploads and codebase-memory: a .env file (`.env`, or `.env.*` not
//   ending in `.example`, in any directory). See ENV RULES below for what each check covers.
// - Bash/PowerShell: text on its way to GitHub that an outbound check of workflow.json
//   outbound_checks refuses (#1465; Outbound content below).
// - Bash/PowerShell: a new Issue or PR body (gh issue|pr edit, gh api to issues/<n> or pulls/<n>)
//   that ends in a newline (#1552; trailingNewlineDenial below).
// - Bash/PowerShell/Monitor and Edit/Write/NotebookEdit: the Claude Code memory directory from a
//   task/* session (#705, #873; memoryDenial, memoryCommandDenial below).
// - Every tool call of a session in <data>/logs/retired-coordinators.jsonl, a coordinator that
//   take_over.sh closed and Orca restored (#1676; retiredDenial below). Run as the SessionStart
//   hook (resume), it only tells such a session and the user, and never blocks (sessionStart).
// This file is the core any project of this workflow uses: the values and rules of one project
// come from tools/ops/workflow.json and the module its guard_rules names (#1499,
// docs/ops/WORKFLOW_CONFIG.md「hook 的專案規則」), loaded only for a command that needs them.
// Reads the hook JSON on stdin; exit 2 with the reason on stderr blocks the call, exit 0 allows
// it. Any other exit would be a hook error Claude Code shows without blocking, so this script
// exits 2 on its own errors and on malformed input as well, and on settings or a project module
// it cannot use. Rollback: revert .claude/settings.json. Tests: tools/ops/agent_guard.test.cjs
// (node --test).
'use strict';

// Allowed commands: one regex per entry, tested against each whole command segment (trimmed,
// quotes kept). An entry here overrides every Bash/PowerShell rule below but those that read the
// whole command, not one segment: the size caps (MAX_COMMAND, MAX_CHECKED), the heredoc rule
// (heredocBacktickDenial; #1388, PR #1390 review suggestion 1) and the memory directory rule
// (memoryCommandDenial). Add one in a PR.
// Example: /^git push --force-with-lease origin task\/\S+$/
const ALLOW = [];

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

// git with its global options (-C <dir>, -c <k=v>, --no-pager, ...) before the subcommand.
const GIT = String.raw`(?:^|[\s(&;|])git(?:\s+(?:-C|-c|--git-dir|--work-tree)(?:\s+|=)\S+|\s+--?[\w-]+(?:=\S+)?)*\s+`;
const REMOVE = /(?:^|[\s(&;|])(?:rm|Remove-Item|ri|rmdir)(?=\s)/i;
const RECURSIVE = /\s(?:-[dfiIrRv]*[rR][dfiIrRv]*|--recursive|-rec\w*|-r)(?=[\s:]|$)/i;

const RULES = [
  {
    re: new RegExp(GIT + String.raw`clean\b.*\s-[A-Za-z]*[xX]`),
    reason: 'git clean -x／-X 會刪除 .gitignore 內的檔案（.local 副本、依賴、資料）',
  },
  {
    re: new RegExp(GIT + String.raw`stash\s+pop\b`),
    reason: 'stash 堆疊所有 worktree 共用，pop 可能取走別的 session 的變更；改用 git stash apply <sha>，再依 tag 找到自己那筆 drop',
  },
  {
    re: new RegExp(GIT + String.raw`stash\s+clear\b`),
    reason: 'git stash clear 會清掉所有 worktree 共用的 stash',
  },
  {
    re: new RegExp(GIT + String.raw`stash(?!\s+(?:push|apply|list|drop|show)\b)(?=\s|$)`),
    reason: '裸 git stash 進共用堆疊後分不出是誰的；改用 git stash push -u -m <唯一 tag>',
  },
  {
    re: new RegExp(
      GIT +
        String.raw`push\b(?:.*\s(?:--force(?:-with-lease)?(?:=\S*)?|-[A-Za-z]*f[A-Za-z]*)(?=\s|$)|.*\s\+\S)`,
    ),
    reason: '主線規則禁止強推（--force-with-lease 與 +refspec 也擋）',
  },
  {
    // The settings are read only for a recursive removal.
    test: (segment) => REMOVE.test(segment.bare) && RECURSIVE.test(segment.bare) && dataDirPattern().test(segment.raw),
    reason: '不得刪資料目錄（AGENTS.md「工具」）',
  },
  // The docker rules return the project's reason (PROJECT RULES), or false.
  {
    test: (segment, shell) => composeDownDenial(segment.raw, shell) && projectRules().REASONS.composeDown,
  },
  {
    test: (segment, shell) => volumeRemovalDenial(segment.raw, shell) && projectRules().REASONS.volumeRemoval,
  },
  {
    // The message names the project the hook read (#976).
    test: (segment, shell, ctx) => composeProjectDenial(segment.raw, shell, ctx),
  },
  {
    test: (segment, shell) => orcaParentDenial(segment.raw, shell),
  },
];

// ORCA PARENT (#1600). `orca worktree create` without --no-parent lets Orca pick a parent (the
// checkout it runs from, often the management checkout), and the task worktree then sits under
// master in Orca. A new worktree goes through the project's dispatch script, which passes
// --no-parent; this rule blocks the create that does not, a create or set that names a parent
// (--parent-worktree, --parent-environment), and leaves --help, list, rm and the rest alone.
// orcaCommands reads a command as the docker rules do (unwrap): orca as the first word after
// assignments (bash `X=1`, `out=$(`; PowerShell `$x =`, `$x=`), and the command in a quoted
// `"$(…)"` or backtick substitution; a word that only mentions orca (grep, echo, a message,
// heredoc bodies) is not a command. `bash -c "…"` and `env X=1 orca …` are not read.
const ORCA_PARENT_FLAG = /^--parent-(?:worktree|environment)(?:=|$)/;
const ORCA = /^orca(?:\.exe|\.cmd)?$/i;
const ORCA_VALUE_OPTION = /^--(?:environment|pairing-code)$/;

// The `orca worktree create|set` commands in `raw`, each as { verb, args } (args unwrapped).
function orcaCommands(raw, shell) {
  const texts = words(raw, shell).map((w) => w.text);
  const found = [];
  for (const text of texts) {
    const inner = unwrap(text);
    if (inner !== text && /\s/.test(inner)) {
      for (const segment of segments(inner, shell)) found.push(...orcaCommands(segment.raw, shell));
    }
  }
  let i = 0;
  let head = null;
  while (i < texts.length) {
    const text = unwrap(texts[i]);
    if (text === '=' || (/^\$[\w:]+$/.test(text) && texts[i + 1] === '=')) {
      i += 1;
      continue;
    }
    const assign = /^(\$)?[\w:]+\+?=/.exec(text);
    if (assign && !(assign[1] && text.length > assign[0].length)) {
      i += 1;
      continue;
    }
    head = assign ? text.slice(assign[0].length) : text;
    break;
  }
  if (head === null || !ORCA.test(path.win32.basename(head))) return found;
  const rest = texts.slice(i + 1).map(unwrap);
  let at = 0;
  while (at < rest.length && rest[at].startsWith('-')) at += ORCA_VALUE_OPTION.test(rest[at]) ? 2 : 1;
  if (rest[at] !== 'worktree' || !['create', 'set'].includes(rest[at + 1])) return found;
  found.push({ verb: rest[at + 1], args: rest.slice(at + 2) });
  return found;
}

const ORCA_DISPATCH =
  '開任務 worktree 一律用 bash tools/ops/dispatch.sh <issue> <slug> --task-file <檔> [--provider codex]' +
  '（AGENTS.md「任務生命週期」第 2 步）';
const ORCA_FIX = '修既有 worktree 的 parent 用 orca worktree set --worktree <選擇器> --no-parent';
function orcaParentDenial(raw, shell) {
  for (const { verb, args } of orcaCommands(raw, shell)) {
    if (args.includes('--help')) continue;
    if (args.some((a) => ORCA_PARENT_FLAG.test(a))) {
      return `不替 worktree 指定 parent（--parent-worktree／--parent-environment）；${ORCA_DISPATCH}；${ORCA_FIX}（#1600）`;
    }
    if (verb === 'create' && !args.includes('--no-parent')) {
      return `orca worktree create 沒帶 --no-parent，Orca 會把目前的 checkout 記成 parent；${ORCA_DISPATCH}；${ORCA_FIX}（#1600）`;
    }
  }
  return false;
}

// --- Settings and the project's rules (#1499; docs/ops/WORKFLOW_CONFIG.md「hook 的專案規則」) --------
// tools/ops/workflow.json, read through workflow_config.cjs once and only when a rule needs it:
// the data directory's name for a recursive removal, guard_rules for a docker command the
// docker rules read, outbound_checks for text on its way out. Settings that cannot be read
// throw: the hook blocks the call (main: hook error, call blocked, with the reason).
let settingsCache = null;
function settings(why) {
  if (settingsCache) return settingsCache;
  try {
    settingsCache = require(path.join(__dirname, 'workflow_config.cjs')).load();
  } catch (error) {
    throw new Error(`流程設定讀不到，${why}：${error.message}`);
  }
  return settingsCache;
}

// The data directory as a command may name it: data_dir_name, or the variable that holds its path
// (workflow_config.cjs PATH_ENV, the one dataDir() reads), case ignored.
let dataDirCache = null;
function dataDirPattern() {
  if (dataDirCache) return dataDirCache;
  const { data_dir_name: name } = settings('無法知道資料目錄名，遞迴刪除一律擋下');
  const variable = require(path.join(__dirname, 'workflow_config.cjs')).PATH_ENV.data_dir_name;
  dataDirCache = new RegExp(`${escapeRegExp(name)}|${escapeRegExp(variable)}`, 'i');
  return dataDirCache;
}

// PROJECT RULES. The docker rules (compose down -v, volume removal, the compose project rule) read
// their command here and ask the project which compose projects are production and which are test
// projects, and what to tell the agent: the module tools/ops/<guard_rules>.cjs gives
// - productionProjects(env): the names of production (strings; never a test project);
// - isTestProject(name): whether a name that is not production is a test project's (a boolean);
// - REASONS.composeDown, REASONS.volumeRemoval (the reason, a string) and REASONS.composeCreate(verb)
//   (what to write instead, a string after the project the hook read).
// Loaded once, only for a command those rules read (git status, Read and the rest never load it).
// A module that is missing, fails to load, lacks a part, throws or answers in another shape
// throws here, and the hook blocks the call. guard_rules is a required key (a file without it
// cannot be read: blocked); set to null the docker rules are off and stderr says so once, on a
// command they would read.
const NO_PROJECT_RULES = '沒有設定專案規則（tools/ops/workflow.json guard_rules 是 null），docker compose 與 volume 的規則不檢查';
let project; // undefined: not loaded yet; null: guard_rules is null
let projectNoted = false;

function loadProjectRules() {
  const name = settings('無法知道專案規則，docker 的 compose 與 volume 命令一律擋下').guard_rules;
  if (!name) return null;
  const fail = (why) => new Error(`專案規則 ${name} 不能用，docker 的 compose 與 volume 命令一律擋下：${why}`);
  const file = path.join(__dirname, `${name}.cjs`);
  if (!fs.existsSync(file)) throw fail(`${path.basename(__dirname)}/${name}.cjs 不存在`);
  let rules;
  try {
    rules = require(file);
  } catch (error) {
    throw fail(`載入失敗（${error.message}）`);
  }
  const missing = [];
  if (typeof rules?.productionProjects !== 'function') missing.push('productionProjects');
  if (typeof rules?.isTestProject !== 'function') missing.push('isTestProject');
  if (typeof rules?.REASONS?.composeDown !== 'string' || !rules.REASONS.composeDown) missing.push('REASONS.composeDown');
  if (typeof rules?.REASONS?.volumeRemoval !== 'string' || !rules.REASONS.volumeRemoval) missing.push('REASONS.volumeRemoval');
  if (typeof rules?.REASONS?.composeCreate !== 'function') missing.push('REASONS.composeCreate');
  if (missing.length) throw fail(`缺少 ${missing.join('、')}`);
  // Each call checked: a throw or an answer of another shape blocks.
  const call = (part, ok, want, ...args) => {
    let out;
    try {
      out = part === 'composeCreate' ? rules.REASONS.composeCreate(...args) : rules[part](...args);
    } catch (error) {
      throw new Error(`專案規則 ${name} 的 ${part} 執行失敗，docker 的 compose 與 volume 命令一律擋下：${error?.message ?? error}`);
    }
    if (!ok(out)) throw new Error(`專案規則 ${name} 的 ${part} 回傳格式不對（要是${want}），docker 的 compose 與 volume 命令一律擋下`);
    return out;
  };
  const names = (v) => Array.isArray(v) && v.every((n) => typeof n === 'string');
  return {
    name,
    REASONS: {
      composeDown: rules.REASONS.composeDown,
      volumeRemoval: rules.REASONS.volumeRemoval,
      composeCreate: (verb) => call('composeCreate', (v) => typeof v === 'string' && v !== '', '非空字串', verb),
    },
    production: () => call('productionProjects', names, '字串陣列', process.env).filter(Boolean),
    isTestProject: (n) => call('isTestProject', (v) => typeof v === 'boolean', 'true 或 false', n),
  };
}

// The project's rules, or null (and stderr says so, once) with guard_rules null. Throws as above.
function projectRules() {
  if (project === undefined) project = loadProjectRules();
  if (!project && !projectNoted) {
    process.stderr.write(`agent_guard: ${NO_PROJECT_RULES}\n`);
    projectNoted = true;
  }
  return project;
}

// Splits a command into segments at unquoted ; && || | & and newlines. `raw` keeps quoted text;
// `bare` replaces it with an empty quote pair so a rule only sees words the shell runs. Heredoc
// bodies and comments are dropped from both: they are input and notes, not commands.
function segments(command, shell = 'bash') {
  const out = [];
  let raw = '';
  let bare = '';
  let last = ''; // last character of `bare`: reading bare[bare.length - 1] flattens it, quadratic
  const heredocs = [];
  const add = (r, b = r) => {
    raw += r;
    bare += b;
    if (b) last = b[b.length - 1];
  };
  const flush = () => {
    if (raw.trim()) out.push({ raw: raw.trim(), bare: bare.trim() });
    raw = '';
    bare = '';
    last = '';
  };
  const escape = shell === 'powershell' ? '`' : '\\';
  let i = 0;
  while (i < command.length) {
    const ch = command[i];
    const rest = command.slice(i);
    if (ch === escape) {
      add(command.slice(i, i + 2));
      i += 2;
      continue;
    }
    const here = shell === 'powershell' && /^@(['"])\r?\n/.exec(rest);
    if (here) {
      const close = command.indexOf(`\n${here[1]}@`, i);
      const end = close < 0 ? command.length : close + 3;
      add(command.slice(i, end), '""');
      i = end;
      continue;
    }
    if (ch === "'" || ch === '"') {
      let j = i + 1;
      while (j < command.length && command[j] !== ch) j += ch === '"' && command[j] === escape ? 2 : 1;
      add(command.slice(i, j + 1), ch + ch);
      i = j + 1;
      continue;
    }
    const heredoc = shell === 'bash' && /^<<(-?)\s*(['"]?)([A-Za-z_][\w-]*)\2/.exec(rest);
    if (heredoc) {
      heredocs.push({ strip: heredoc[1] === '-', word: heredoc[3] });
      add('<<' + heredoc[3]);
      i += heredoc[0].length;
      continue;
    }
    if (ch === '#' && (last === '' || /\s/.test(last))) {
      while (i < command.length && command[i] !== '\n') i += 1;
      continue;
    }
    if (ch === '\n') {
      flush();
      i += 1;
      while (heredocs.length) {
        const { strip, word } = heredocs.shift();
        while (i < command.length) {
          const eol = command.indexOf('\n', i);
          const line = command.slice(i, eol < 0 ? command.length : eol).replace(/\r$/, '');
          i = eol < 0 ? command.length : eol + 1;
          if ((strip ? line.replace(/^\t+/, '') : line) === word) break;
        }
      }
      continue;
    }
    if (ch === ';' || ch === '|' || ch === '&') {
      flush();
      i += command[i + 1] === ch ? 2 : 1;
      continue;
    }
    add(ch);
    i += 1;
  }
  flush();
  return out;
}

// ENV RULES. The token the user keeps in .env must not reach an agent: block every tool call
// that names a .env file, and the commands that read one without naming it. Conservative on
// purpose: a command that only mentions a .env path (a commit message, a grep for the text) is
// blocked too. Not covered: obfuscated names (.e''nv, $(printf .env)), variables holding the
// path, and programs that open .env on their own (load_dotenv, compose env_file, docker build).
const ENV_REASON = '不得讀取、複製或改動 .env 或 auth.json（agent 只看 .env.example；.env 由使用者自己建，AGENTS.md）';
// A .env name: after a path separator, quote, space or similar, and not inside a longer word
// (process.env, .envrc). A trailing * or ? counts: `.env*` matches the file.
const ENV_NAME = /(?:^|[\s'"`=:/\\<>(,@{[])(auth\.json|\.env(?:\.[\w.*?-]*)?)(?=$|[\s'"`/\\)>,;:|&}\]*?])/gi;
const isEnvName = (name) => /^auth\.json$/i.test(name) || /^\.env(?:\..*)?$/i.test(name) && !/\.example$/i.test(name);
// A walk for .env files under a search root gives up (and blocks) past these.
const WALK_DEPTH = 12;
const WALK_LIMIT = 50000;

// The first .env name in `text`, or null.
function envMention(text) {
  if (typeof text !== 'string') return null;
  for (const match of text.matchAll(ENV_NAME)) {
    if (isEnvName(match[1].replace(/[*?]+$/, ''))) return match[1];
  }
  return null;
}

// A shell glob as an anchored regex: * ? [..] {a,b}; `**` and `*` both stay inside one name here.
function globRegex(glob) {
  let out = '';
  for (let i = 0; i < glob.length; i += 1) {
    const ch = glob[i];
    if (ch === '*') out += '[^/\\\\]*';
    else if (ch === '?') out += '[^/\\\\]';
    else if (ch === '[') {
      const end = glob.indexOf(']', i + 1);
      if (end < 0) out += '\\[';
      else {
        out += `[${glob.slice(i + 1, end).replace(/^!/, '^').replace(/\\/g, '\\\\')}]`;
        i = end;
      }
    } else if (ch === '{') {
      const end = glob.indexOf('}', i + 1);
      if (end < 0) out += '\\{';
      else {
        out += `(?:${glob.slice(i + 1, end).split(',').map(globRegex).map((r) => r.slice(1, -1)).join('|')})`;
        i = end;
      }
    } else out += ch.replace(/[.+^$()|\\]/g, '\\$&');
  }
  return `^${out}$`;
}

// Whether a glob over file names matches `name`. Bash leaves a leading dot to an explicit `.`.
// A glob that is no valid regex here ([z-a]) counts as a match: the shell may still expand it.
function globMatches(glob, name, shell) {
  if (shell === 'bash' && name.startsWith('.') && !glob.startsWith('.')) return false;
  try {
    return new RegExp(globRegex(glob), 'i').test(name);
  } catch {
    return true;
  }
}

// Shell words of a segment: quotes removed, `quoted` set when any part was quoted.
function words(raw, shell) {
  const escape = shell === 'powershell' ? '`' : '\\';
  const out = [];
  let word = null;
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (/\s/.test(ch)) {
      if (word) out.push(word);
      word = null;
      continue;
    }
    // A line continuation (bash `\`, PowerShell backtick, before a newline) is a space to the
    // shell: `docker compose -p x \⏎ up` is one command whose words go on (PR #977 review).
    const continuation = ch === escape && /^\r?\n/.exec(raw.slice(i + 1, i + 3));
    if (continuation) {
      if (word) out.push(word);
      word = null;
      i += continuation[0].length;
      continue;
    }
    word = word || { text: '', quoted: false };
    if (ch === escape && shell === 'bash' && i + 1 < raw.length) {
      word.text += raw[i + 1];
      i += 1;
    } else if (ch === "'" || ch === '"') {
      const end = raw.indexOf(ch, i + 1);
      const stop = end < 0 ? raw.length : end;
      word.text += raw.slice(i + 1, stop);
      word.quoted = true;
      i = stop;
    } else word.text += ch;
  }
  if (word) out.push(word);
  return out;
}

const HOME = process.env.HOME || process.env.USERPROFILE || '';

// An absolute path for a shell word, or null when it holds a variable or command substitution.
function resolveWord(text, cwd) {
  if (!text || /[$`]|^%|%$/.test(text)) return null;
  const home = text === '~' || /^~[/\\]/.test(text) ? HOME + text.slice(1) : text;
  if (!cwd && !path.isAbsolute(normalizeTarget(home))) return null;
  return path.resolve(normalizeTarget(cwd || '/'), normalizeTarget(home));
}

const isDir = (dir) => {
  try {
    return fs.statSync(dir).isDirectory();
  } catch {
    return false;
  }
};

// The .env names in `dir`; an unreadable directory counts as holding one (a hook error would
// let the call through).
function envNamesIn(dir) {
  try {
    return fs.readdirSync(dir).filter(isEnvName);
  } catch {
    return ['.env'];
  }
}

// .env files under `root`, skipping the paths in `skip` and .git (links not followed); 'too
// large' past WALK_LIMIT entries or below WALK_DEPTH levels, where the walk cannot vouch.
function envFilesUnder(root, skip = new Set(), limit = WALK_LIMIT) {
  const found = [];
  let seen = 0;
  const walk = (dir, depth) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return true; // unreadable to the search too
    }
    for (const entry of entries) {
      seen += 1;
      if (seen > limit) return false;
      const full = path.join(dir, entry.name);
      if (skip.has(full)) continue;
      if (entry.isFile() && isEnvName(entry.name)) found.push(full);
      if (entry.isDirectory() && entry.name !== '.git') {
        if (depth >= WALK_DEPTH || !walk(full, depth + 1)) return false;
      }
    }
    return true;
  };
  return walk(root, 0) ? found : 'too large';
}

// The files and whole directories git ignores under `root`, which ripgrep (and so Grep) leaves
// out; empty outside a repository.
function gitIgnoredUnder(root) {
  const result = spawnSync('git', ['-C', root, 'ls-files', '-z', '--others', '--ignored', '--exclude-standard', '--directory'], {
    encoding: 'utf8',
    timeout: 10000,
    maxBuffer: 64 * 1024 * 1024,
  });
  if (result.status !== 0) return new Set();
  return new Set(result.stdout.split('\0').filter(Boolean).map((p) => path.resolve(root, p.replace(/\/$/, ''))));
}

// The reason a search over `roots` would read a .env file, or null. `ignored` skips the paths
// git ignores; `keep` filters the file names the search would open.
function searchDenial(roots, { ignored = false, keep = () => true } = {}) {
  for (const root of roots) {
    if (!root) return `${ENV_REASON}；搜尋目錄含變數或無法解析，看不出會不會碰到 .env`;
    if (!isDir(root)) continue;
    const files = envFilesUnder(root, ignored ? gitIgnoredUnder(root) : undefined);
    if (files === 'too large') {
      return `${ENV_REASON}；${root} 超過 ${WALK_LIMIT} 個項目或 ${WALK_DEPTH} 層，無法確認底下沒有 .env，請改搜較小的目錄`;
    }
    const hit = files.find((file) => keep(path.basename(file)));
    if (hit) return `${ENV_REASON}；${root} 底下有 ${hit}，遞迴搜尋或複製會讀到它`;
  }
  return null;
}

// Commands that read every file under a directory: [command regex, recursive flag regex or null
// when the command always recurses, subcommand regex]. ripgrep skips hidden files such as .env
// unless told not to; git grep reads untracked and ignored files with --no-index/--untracked.
const RECURSIVE_READERS = [
  [/^(?:e|f|z)?grep$/i, /^(?:-[A-Za-z]*[rR][A-Za-z]*|--(?:dereference-)?recursive|--directories=recurse)$/],
  [/^(?:rg|ripgrep)$/i, /^(?:-[A-Za-z]*(?:u[A-Za-z]*u|\.)[A-Za-z]*|--hidden|--no-ignore[\w-]*)$/],
  [/^git$/i, /^--(?:no-index|untracked)$/, /^grep$/],
  [/^find$/i, /^-(?:exec|execdir|ok|okdir)$/],
  [/^(?:fd|fdfind)$/i, /^(?:-[A-Za-z]*[xX]|--exec(?:-batch)?)$/],
  [/^findstr$/i, /^\/s$/i],
  [/^(?:cp|Copy-Item|copy|cpi)$/i, /^(?:-[A-Za-z]*[rRa][A-Za-z]*|--recursive|--archive|-rec\w*)$/i],
  [/^(?:robocopy|xcopy|tar|zip|7z|Compress-Archive|rsync|scp)$/i, null],
];
// A recursive listing piped into a reader: `gci -Recurse | sls x`, `find . | xargs cat`.
const LISTERS = [
  [/^(?:Get-ChildItem|gci|ls|dir)$/i, /^-(?:r|rec\w*|s)$/i],
  [/^find$/i, null],
];
const PIPE_READERS = /^(?:Select-String|sls|Get-Content|gc|cat|type|Copy-Item|cpi|cp|xargs|ForEach-Object|%)$/i;
const CHDIR = /^(?:cd|pushd|Set-Location|sl|chdir)$/i;
const INTERPRETER = /^(?:python[\d.]*|py|node|deno|bun|bash|sh|zsh|pwsh|powershell|ruby|perl|php)(?:\.exe)?$/i;
// powershell -EncodedCommand (and its -e/-ec/-enc abbreviations, with -, -- or / in front)
// hides the script in base64; a quoted '-enc ...' passed on (Start-Process -ArgumentList) too.
const POWERSHELL = /^(?:pwsh|powershell)(?:\.exe)?$/i;
const ENCODED = /^(?:--?|\/)(?:e|ec|en\w*)(?=\s|$)/i;

// The target of `file` with links and 8.3 short names (ENV~1) resolved, or null.
function realName(file) {
  try {
    return fs.realpathSync.native(file);
  } catch {
    return null;
  }
}

// Docker commands that print a container's environment, where compose put the env file's values
// (#353, #360; docs/ops/SETUP.md Docker compose). Blocked: compose config/convert unless -q/--quiet,
// --no-interpolate or --services is written bare after config (not as the value of the option
// before it: `--profile -q`), with no -o/--output, --environment or --variables and no flag set
// with `=` that could turn one back off (`--quiet=false`); inspect of a container, image or
// service unless --format/-f reads no Env, no whole Config, not `.` and not `$`; run/exec whose
// command holds an env/printenv word or `environ`. Not covered: a variable echoed by name
// (`sh -c 'echo $TOKEN'`), other ways a program inside prints its environment.
const DOCKER = /^docker(?:-compose)?(?:\.exe)?$/i;
// docker and docker compose options before the subcommand that take a value.
const DOCKER_VALUE_OPTION = /^(?:-[cHlfp]|--(?:config|context|host|log-level|tlscacert|tlscert|tlskey|file|project-name|env-file|profile|project-directory|ansi|parallel|progress))$/;
// Words that name a group of subcommands: `docker compose config`, `docker container inspect`.
const DOCKER_GROUP = /^(?:compose|stack|container|image|service|network|volume|context|buildx|builder|plugin|node|secret|system)$/i;
const COMPOSE_SAFE = /^(?:-q|--quiet|--no-interpolate|--services)$/;
const COMPOSE_PRINTS = /^(?:-o|--output(?:=|$)|--environment$|--variables$)/;
// A safe flag given a value (--quiet=true), or any flag set to false the way pflag reads it.
const COMPOSE_FLAG_VALUE = /^(?:(?:-q|--quiet|--no-interpolate|--services)=|-[^=]*=(?:false|f|0)$)/i;
// compose config options that take a value: a safe flag right after one is that value.
const CONFIG_VALUE_OPTION = /^(?:-o|--(?:output|format|hash))$/;
// inspect of these shows no environment.
const INSPECT_SAFE_GROUP = /^(?:network|volume|context)$/i;
const ENV_WORD = /^(?:env|printenv)(?:\.exe)?$/i;

// The --format/-f value of an inspect, or null without one.
function inspectFormat(args) {
  for (const [i, arg] of args.entries()) {
    if (arg === '--format' || arg === '-f') return args[i + 1] ?? '';
    if (arg.startsWith('--format=')) return arg.slice('--format='.length);
    if (/^-f./.test(arg)) return arg.slice(2);
  }
  return null;
}

// A format that reads no environment: no Env field, no whole Config/ContainerConfig, no bare `.`
// and no `$` (the template's root object, as `.`; variables are blocked along with it).
const safeFormat = (format) =>
  Boolean(format) &&
  !/env/i.test(format) &&
  !format.includes('$') &&
  !/(?<!Host)Config\b(?!\.\w)/.test(format) &&
  !/(?:^|[\s({|])\.(?=\s*(?:$|[\s)}|]))/.test(format);

// Whether compose config with these words (compose's own, from after `compose`) prints nothing of
// the env file: a bare safe flag after config/convert that is not the value of the word before it,
// nothing that writes or lists values, and no flag set with `=` that may undo the safe one.
function quietConfig(rest) {
  if (rest.some((t) => COMPOSE_PRINTS.test(t) || COMPOSE_FLAG_VALUE.test(t))) return false;
  const at = rest.findIndex((t) => /^(?:config|convert)$/i.test(t));
  return rest.some(
    (t, j) => j > at && COMPOSE_SAFE.test(t) && !DOCKER_VALUE_OPTION.test(rest[j - 1]) && !CONFIG_VALUE_OPTION.test(rest[j - 1]),
  );
}

// A word without the ( $( @( <( >( or backtick that open a subshell, a command substitution or a
// process substitution, an assignment in front of one (`out=$(docker`, and PowerShell's `$out=(`,
// `$env:X=$(`, `$out+=$(` written without spaces), and the ) or backtick that close it (#341, #372,
// PR #370 review): `(docker compose down -v)` runs docker as much as the bare command does.
const unwrap = (text) => text.replace(/^(?:\$?[\w:]+\+?=(?=[$@(`]))?(?:[$@<>]?\(|`)+/, '').replace(/[)`]+$/, '');

// The docker commands in `raw`, each as `sub` (the subcommand words, lowercased; `compose` first
// for docker-compose), `args` (the words after them) and `all` (every word after docker, options
// included), with `subAt` (where each subcommand word is in `all`; -1 for the `compose` of
// docker-compose) and `assigns` (the words before docker: `X=1 docker …`). A quoted word that starts a command with docker (`sh -c "docker compose config"`)
// counts as a command too; one that only mentions docker (a commit message) does not. Words are
// taken as the shell runs them inside a subshell or a command substitution (unwrap).
function dockerCommands(raw, shell) {
  const texts = words(raw, shell).map((w) => unwrap(w.text));
  const found = [];
  for (const text of texts) {
    if (text !== raw && /\s/.test(text) && /docker/i.test(text)) {
      for (const inner of segments(text, shell)) {
        const first = words(inner.raw, shell)
          .map((w) => unwrap(w.text))
          .find((t) => !/^\w+=/.test(t));
        if (first && DOCKER.test(path.basename(normalizeTarget(first)))) found.push(...dockerCommands(inner.raw, shell));
      }
    }
  }
  const at = texts.findIndex((t) => DOCKER.test(path.basename(normalizeTarget(t))));
  if (at < 0) return found;
  const sub = /compose/i.test(path.basename(normalizeTarget(texts[at]))) ? ['compose'] : [];
  const subAt = sub.map(() => -1);
  let i = at + 1;
  while (i < texts.length) {
    const text = texts[i];
    const word = i - at - 1;
    i += text.startsWith('-') && DOCKER_VALUE_OPTION.test(text) ? 2 : 1;
    if (text.startsWith('-')) continue;
    sub.push(text.toLowerCase());
    subAt.push(word);
    if (!DOCKER_GROUP.test(text)) break;
  }
  found.push({ sub, subAt, args: texts.slice(i), all: texts.slice(at + 1), assigns: texts.slice(0, at) });
  return found;
}

// The words after compose (or stack), subcommand included, or [] when it is not compose. Any word
// counts as the subcommand: an option this parser does not know (one that takes a value) must
// not hide it.
function composeWords({ sub, args }) {
  const compose = sub.findIndex((s) => s === 'compose' || s === 'stack');
  return compose < 0 ? [] : [...sub.slice(compose + 1), ...args];
}

// compose down that removes the project's named volumes: -v (alone or among short flags) or
// --volumes in any form, after `down` (#341). Allowed only when every -p/--project-name names a
// test project (testProject). Without -p compose takes the project from COMPOSE_PROJECT_NAME, the
// env file or the directory, which the hook cannot see, so that is blocked too. With no project
// rules set it is not judged (projectRules).
function downRemovesVolumes(command) {
  const rest = composeWords(command);
  const down = rest.findIndex((t) => /^down$/i.test(t));
  if (down < 0) return false;
  const volumes = rest.slice(down + 1).some((t) => /^--volumes(?:=|$)/i.test(t) || /^-(?!-)[A-Za-z]*v/.test(t));
  if (!volumes || !projectRules()) return false;
  const projects = [];
  command.all.forEach((t, j) => {
    if (t === '-p' || t === '--project-name') projects.push(command.all[j + 1] ?? '');
    else if (t.startsWith('--project-name=')) projects.push(t.slice('--project-name='.length));
    else if (/^-p./.test(t)) projects.push(t.slice(2));
  });
  return !projects.length || projects.some((p) => !testProject(p));
}

const composeDownDenial = (raw, shell) => dockerCommands(raw, shell).some(downRemovesVolumes);

// A test project's name by the project's rules, never one of production. Only called once
// projectRules() has answered rules.
function testProject(name) {
  const rules = projectRules();
  return !rules.production().includes(name) && rules.isTestProject(name);
}

// A compose volume is `<project>_<volume>`; the project may itself hold an underscore, so any
// prefix before an underscore that names a test project will do (t1_data, deploy_smoke_data). A
// volume of production (`<production>_…`) never passes, nor does a name the hook cannot read
// (a variable).
function testVolume(name) {
  if (projectRules().production().some((p) => name.startsWith(`${p}_`))) return false;
  return [...name.matchAll(/_/g)].some((m) => m.index > 0 && testProject(name.slice(0, m.index)));
}

// docker volume rm／remove／prune and docker system prune --volumes delete named volumes
// (#342 decision 7), like compose down -v: rm passes only when every volume it names is a test
// project's; volume prune only with --filter label=com.docker.compose.project=<test project>;
// system prune --volumes never (no filter of it is limited to one project's volumes). With no
// project rules set none of them is judged (projectRules).
function removesVolumes({ sub, args }) {
  const [group, verb] = sub.slice(-2).map((s) => s.toLowerCase());
  if (group === 'system' && verb === 'prune') return args.some((t) => /^--volumes(?:=|$)/i.test(t)) && Boolean(projectRules());
  if (group !== 'volume') return false;
  if (verb === 'rm' || verb === 'remove') {
    if (!projectRules()) return false;
    const names = args.filter((t) => !t.startsWith('-'));
    return !names.length || !names.every(testVolume);
  }
  if (verb === 'prune') {
    if (!projectRules()) return false;
    const filters = [];
    args.forEach((t, j) => {
      if (t === '--filter') filters.push(args[j + 1] ?? '');
      else if (t.startsWith('--filter=')) filters.push(t.slice('--filter='.length));
    });
    const label = 'label=com.docker.compose.project=';
    return !filters.some((f) => f.startsWith(label) && testProject(f.slice(label.length)));
  }
  return false;
}

const volumeRemovalDenial = (raw, shell) => dockerCommands(raw, shell).some(removesVolumes);

// COMPOSE PROJECT RULE (#976; PR #895 t-evaltiming, PR #975 flaky-notify). The compose commands
// that create a project's containers, images, networks or volumes (`docker compose --help`,
// Compose v5) run only in a test project, by the rule of testProject, or in production named
// outright (the project's productionProjects: a release has the agent build and recreate it by
// hand). Anything else leaves resources the task's cleanup never removes and docker volume rm
// refuses. With no project rules set this is not judged. Not counted: pull (pulls the image names
// of the compose file, none of them made here), commit (an image named by the caller), start,
// exec and the rest, which make nothing new. The project is compose's: the last -p/--project-name
// before the subcommand (compose takes none after it), else COMPOSE_PROJECT_NAME (a prefix, an
// earlier assignment in the command, or the session's environment), else the compose file's
// name: or the directory name, which the hook does not take as an answer: it blocks.
const COMPOSE_CREATES = /^(?:build|create|run|scale|up|watch)$/;
const ASSIGN = /^([A-Za-z_]\w*)=([\s\S]*)$/;
const UNKNOWN = Symbol('unknown'); // assigned a value the hook cannot read: $(…), an array
const UNSET = Symbol('unset');

// The environment value of `name` for a command at this point, or UNKNOWN, or undefined.
function envValue(name, ctx) {
  const value = ctx.env.has(name) ? ctx.env.get(name) : process.env[name];
  return value === UNSET || value === '' ? undefined : value;
}

// A word with its $NAME, ${NAME} (PowerShell: $NAME, $env:NAME) taken from earlier assignments in
// the command and the hook's environment, or null when some part of it cannot be read.
function expandWord(text, ctx, shell) {
  if (/`|\$\(|\$\{[^}]*[^\w}]/.test(text)) return null;
  const variable = shell === 'powershell' ? /\$(env:)?([A-Za-z_]\w*)/gi : /\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g;
  let readable = true;
  const out = text.replace(variable, (match, a, b) => {
    const env = shell === 'powershell' && a;
    const name = shell === 'powershell' ? b : a || b;
    const key = shell === 'powershell' ? name.toLowerCase() : name;
    const value = !env && ctx.vars.has(key) ? ctx.vars.get(key) : env || shell === 'bash' ? envValue(name, ctx) : undefined;
    if (typeof value === 'string') return value;
    readable = false;
    return '';
  });
  return readable && !out.includes('$') ? out : null;
}

// Keeps the assignments of one segment for the segments after it: bash `P=x`, `export X=y`,
// `unset X`; PowerShell `$P = 'x'`, `$env:X = 'y'`.
function trackAssignments(segment, shell, ctx) {
  if (shell === 'powershell') {
    const m = /^\$(env:)?([A-Za-z_]\w*)\s*=\s*([\s\S]*)$/i.exec(segment.raw);
    if (!m) return;
    const value = words(m[3], shell);
    const text = value.length === 1 ? expandWord(value[0].text, ctx, shell) : null;
    if (m[1]) ctx.env.set(m[2], text ?? UNKNOWN);
    else ctx.vars.set(m[2].toLowerCase(), text ?? UNKNOWN);
    return;
  }
  const [head, ...rest] = words(segment.raw, shell).map((w) => w.text);
  if (head === 'unset') {
    for (const name of rest) {
      ctx.vars.delete(name);
      ctx.env.set(name, UNSET);
    }
    return;
  }
  const exported = head === 'export';
  const list = exported ? rest : [head, ...rest];
  // A command after assignments (`X=1 docker …`): they last for that command alone.
  if (!exported && !list.every((w) => ASSIGN.test(w ?? ''))) return;
  for (const word of list) {
    const m = ASSIGN.exec(word);
    if (!m) {
      if (ctx.vars.has(word)) ctx.env.set(word, ctx.vars.get(word)); // export P
      continue;
    }
    const value = expandWord(m[2], ctx, shell) ?? UNKNOWN;
    ctx.vars.set(m[1], value);
    if (exported || envValue(m[1], ctx) !== undefined) ctx.env.set(m[1], value);
  }
}

// The reason one docker command creates resources of a project that is no test project, or null.
function composeCreateDenial(command, shell, ctx) {
  const at = command.sub.indexOf('compose');
  const verb = at < 0 ? undefined : command.sub[at + 1];
  if (!verb || !COMPOSE_CREATES.test(verb)) return null;
  const rules = projectRules();
  if (!rules) return null;
  const before = command.all.slice(0, command.subAt[at + 1]);
  let written = null;
  before.forEach((t, j) => {
    if (t === '-p' || t === '--project-name') written = before[j + 1] ?? '';
    else if (t.startsWith('--project-name=')) written = t.slice('--project-name='.length);
    else if (/^-p./.test(t)) written = t.slice(2).replace(/^=/, '');
  });
  const prefix = command.assigns
    .map((t) => ASSIGN.exec(t))
    .filter((m) => m && m[1] === 'COMPOSE_PROJECT_NAME')
    .pop();
  let name;
  let from;
  if (written !== null) {
    name = expandWord(written, ctx, shell);
    from = `-p ${written}`;
  } else if (prefix) {
    // `COMPOSE_PROJECT_NAME= docker compose …` unsets it: compose goes to the directory name.
    if (prefix[2] !== '') name = expandWord(prefix[2], ctx, shell);
    from = `前綴 COMPOSE_PROJECT_NAME=${prefix[2]}`;
  } else {
    const env = envValue('COMPOSE_PROJECT_NAME', ctx);
    if (env !== undefined) {
      name = typeof env === 'string' ? env : null;
      from = '環境變數 COMPOSE_PROJECT_NAME';
    }
  }
  if (typeof name === 'string' && (testProject(name) || rules.production().includes(name))) return null;
  const dir = ctx.cwd ? path.basename(ctx.cwd).toLowerCase() : null;
  const read =
    name === undefined
      ? `沒寫 -p／--project-name，也沒有 COMPOSE_PROJECT_NAME，project 會是 compose 檔的 name 或目錄名（目前目錄是「${dir ?? 'hook 不知道'}」）`
      : name === null
        ? `hook 讀不出 project 名稱（${from}）`
        : `project 是「${name}」（${from}），不是測試 project`;
  return `docker compose ${verb} 會建立 compose project 的容器、image、network 或 volume；${read}。${rules.REASONS.composeCreate(verb)}`;
}

const composeProjectDenial = (raw, shell, ctx) => {
  for (const command of dockerCommands(raw, shell)) {
    const reason = composeCreateDenial(command, shell, ctx);
    if (reason) return reason;
  }
  return null;
};

// The reason a docker command in `raw` prints environment values, or null.
function dockerDenial(raw, shell) {
  for (const command of dockerCommands(raw, shell)) {
    const reason = dockerEnvDenial(command);
    if (reason) return reason;
  }
  return null;
}

function dockerEnvDenial({ sub, args }) {
  const command = sub[sub.length - 1];
  const rest = composeWords({ sub, args });
  if (rest.some((t) => /^(?:config|convert)$/i.test(t))) {
    if (quietConfig(rest)) return null;
    return (
      `${ENV_REASON}；compose config 會把 env file 的值展開印出，只放行 config 後面直接寫 -q／--quiet、` +
      '--no-interpolate、--services（不加 -o／--output、--environment、--variables，也不寫 --quiet=false 這類帶 = 的旗標）'
    );
  }
  if (command === 'inspect' && !INSPECT_SAFE_GROUP.test(sub[sub.length - 2] || '')) {
    if (safeFormat(inspectFormat(args))) return null;
    return (
      `${ENV_REASON}；docker inspect 會印出容器的環境變數（env file 的值），` +
      "請加 --format 只取需要的欄位，例如 --format '{{.State.Status}}'（不取 Env、整個 .Config、. 或 $）"
    );
  }
  if (command === 'run' || command === 'exec') {
    const printer = args
      .flatMap((a) => a.split(/[\s;|&()`'"]+/))
      .find((t) => ENV_WORD.test(path.basename(normalizeTarget(t))) || /environ/i.test(t));
    if (printer) return `${ENV_REASON}；docker ${sub.join(' ')} 裡的 ${printer} 會印出容器的環境變數（env file 的值）`;
  }
  return null;
}

// The reason one Bash/PowerShell segment reads or writes a .env file, or null. `ctx` carries the
// session cwd (null when a `cd` made it unknown) and whether a later segment reads piped input.
function envSegmentDenial(segment, shell, ctx) {
  const named = envMention(segment.raw);
  if (named) return `${ENV_REASON}（命令提到 ${named}）`;
  const docker = dockerDenial(segment.raw, shell);
  if (docker) return docker;
  const list = words(segment.raw, shell).filter((w) => !/^[<>]|^\d?>/.test(w.text));
  const [head, ...args] = list.map((w) => w.text.replace(/^\(+/, ''));
  if (!head) return null;
  const texts = words(segment.raw, shell).map((w) => w.text.replace(/^\d*[<>]+&?/, ''));
  const shellAt = texts.findIndex((t) => POWERSHELL.test(path.basename(normalizeTarget(t))));
  if (shellAt >= 0 && texts.slice(shellAt + 1).some((t) => ENCODED.test(t))) {
    return `${ENV_REASON}；-EncodedCommand 的內容看不出會不會讀 .env，改用明文 -Command`;
  }
  for (const text of texts) {
    const file = resolveWord(text, ctx.cwd);
    const real = file && realName(file);
    if (real && isEnvName(path.basename(real))) return `${ENV_REASON}（${text} 就是 ${real}）`;
  }
  const matches = ([command, flag, sub]) =>
    command.test(head) && (!flag || args.some((a) => flag.test(a))) && (!sub || args.some((a) => sub.test(a)));
  // A listing prints names, not contents: its globs matter only when its output is read on.
  const listing = LISTERS.some(([command]) => command.test(head));
  for (const word of listing && !ctx.piped ? [] : list.slice(1)) {
    if (!/[*?[]/.test(word.text) || /[$`{]/.test(word.text) || (shell === 'bash' && word.quoted)) continue;
    const glob = word.text.split(/[/\\]/).pop();
    const dir = resolveWord(word.text.slice(0, word.text.length - glob.length) || '.', ctx.cwd);
    const names = dir && isDir(dir) ? envNamesIn(dir) : ['.env', '.env.local'];
    const hit = names.find((name) => globMatches(glob, name, shell));
    if (hit) return `${ENV_REASON}（${word.text} 會展開到 ${hit}）`;
  }
  const roots = () => {
    const dirs = args.filter((a) => !a.startsWith('-')).map((a) => resolveWord(a, ctx.cwd));
    const existing = dirs.filter((d) => d === null || isDir(d));
    return existing.length ? existing : [ctx.cwd];
  };
  if (RECURSIVE_READERS.some(matches)) return searchDenial(roots());
  if (ctx.piped && LISTERS.some(matches)) return searchDenial(roots());
  return null;
}

// --- Outbound content (#834, #1465; docs/ops/WORKFLOW_CONFIG.md 出站內容檢查) -------------------
// Text on its way to GitHub goes through the outbound checks tools/ops/workflow.json
// outbound_checks names (each project's own modules, listed in docs/ops/WORKFLOW_CONFIG.md).
// Read, and only these (any other command skips this section on one regex):
// - gh issue comment|create|new|edit and gh pr comment|create|new|edit|review: --body/-b,
//   --body-file/-F, and the --title/-t of create, new and edit.
// - gh api to issues, pulls, comments or graphql (or an endpoint held in a variable): every
//   -f/--raw-field and -F/--field value (key=@<file> read), and --input <file> (its JSON's
//   strings decoded too).
// - bash tools/ops/push_pr_assets.sh --dir <dir> (not --dry-run): every file it would push but
//   the images (.png .jpg .jpeg .gif .webp), as UTF-8.
// - git push whose target is pr-assets/*: a refspec naming it, the current branch or its push
//   target or upstream without a refspec, --all/--branches/--mirror with local pr-assets/*
//   branches. The files of the pushed commit the remote-tracking branch lacks (all without
//   one), renames and copies included, images left out.
// A body the hook cannot read blocks: a file it cannot open or decode, a value the shell expands
// (a variable or command substitution outside single quotes; $(cat <<'WORD' ... WORD) is read,
// its delimiter being quoted), stdin other than a heredoc with a quoted delimiter on the gh
// command itself (or, in PowerShell, a single-quoted here-string piped straight into it), a body
// file this command has not written yet unless a heredoc with a quoted delimiter writes it, a
// pushed refspec held in a variable that mentions pr-assets. A check is tools/ops/<name>.cjs and
// gives NAME (what it looks for), REFUSAL.hook (the reason on a hit) and hits(text) ([line, kind]
// pairs, never the value). A guard fails closed: settings that cannot be read, a check that
// cannot be loaded, lacks a part, throws or answers in another shape throws here, and the hook
// blocks the call (main: hook error, call blocked, with the reason). With no check set the text
// goes out and stderr says so once.
const QUOTE_EXIT = /(?:^|[\s(&;|'"`/\\])(?:gh|git)(?:\.exe)?['"]?\s|pr-assets|push_pr_assets/i;
const QUOTE_IMAGE = /\.(?:png|jpe?g|gif|webp)$/i;
const QUOTE_MAX_FILES = 2000;
const NO_OUTBOUND_CHECKS = '沒有設定出站內容檢查（tools/ops/workflow.json outbound_checks），送上 GitHub 的內容沒有檢查';
let outbound = null;
let outboundNoted = false;

// The outbound checks of workflow.json, loaded once: [{ name, NAME, refusal, hits }]. Throws.
function outboundChecks() {
  if (outbound) return outbound;
  const fail = (name, why) => new Error(`出站內容檢查 ${name} 不能用，送上 GitHub 的內容一律擋下：${why}`);
  const names = settings('無法知道要跑哪些出站內容檢查，送上 GitHub 的內容一律擋下').outbound_checks;
  const loaded = [];
  for (const name of names) {
    const file = path.join(__dirname, `${name}.cjs`);
    if (!fs.existsSync(file)) throw fail(name, `${path.basename(__dirname)}/${name}.cjs 不存在`);
    let check;
    try {
      check = require(file);
    } catch (error) {
      throw fail(name, `載入失敗（${error.message}）`);
    }
    const missing = [];
    if (typeof check?.NAME !== 'string' || !check.NAME) missing.push('NAME');
    if (typeof check?.REFUSAL?.hook !== 'string' || !check.REFUSAL.hook) missing.push('REFUSAL.hook');
    if (typeof check?.hits !== 'function') missing.push('hits');
    if (missing.length) throw fail(name, `缺少 ${missing.join('、')}`);
    loaded.push({ name, NAME: check.NAME, refusal: check.REFUSAL.hook, hits: check.hits });
  }
  outbound = loaded;
  return outbound;
}

// The checks to run, or null (and stderr says so, once) when none is set. Throws as outboundChecks.
function activeChecks() {
  const checks = outboundChecks();
  if (checks.length) return checks;
  if (!outboundNoted) process.stderr.write(`agent_guard: ${NO_OUTBOUND_CHECKS}\n`);
  outboundNoted = true;
  return null;
}

// The reason a body the hook cannot read (`detail` says which) may not go out, or null with no check set.
function unreadable(detail) {
  const checks = activeChecks();
  if (!checks) return null;
  return `要送上 GitHub 的本文 hook 讀不到，無法檢查有沒有${checks.map((c) => c.NAME).join('、')}；改用 --body-file <檔>（${detail}）`;
}

// The reason `text` (from `label`) may not go out, or null. A check that throws or answers anything
// but [line, kind] pairs throws.
function outboundTextDenial(label, text) {
  for (const check of activeChecks() || []) {
    let found;
    try {
      found = check.hits(text);
    } catch (error) {
      throw new Error(`出站內容檢查 ${check.name} 執行失敗，送上 GitHub 的內容一律擋下：${error?.message ?? error}`);
    }
    const shape =
      Array.isArray(found) &&
      found.every((hit) => Array.isArray(hit) && hit.length === 2 && Number.isInteger(hit[0]) && hit[0] > 0 && typeof hit[1] === 'string' && hit[1]);
    if (!shape) throw new Error(`出站內容檢查 ${check.name} 的 hits() 回傳格式不對（要是 [行號, 樣式] 的陣列），送上 GitHub 的內容一律擋下`);
    if (found.length) return `${check.refusal}（${label} ${found.slice(0, 5).map(([line, kind]) => `${line}: ${kind}`).join('、')}）`;
  }
  return null;
}

// A JSON file's strings (a \u escape decoded) after its raw text, so both are checked.
function withJsonStrings(text) {
  const strings = [];
  const walk = (v) => {
    if (typeof v === 'string') strings.push(v);
    else if (v && typeof v === 'object') Object.values(v).forEach(walk);
  };
  try {
    walk(JSON.parse(text));
  } catch {}
  return [text, ...strings].join('\n');
}

// Words of a segment as words() reads them, each with `dynamic` set when the shell expands
// something in it: $ or a backtick outside single quotes (bash), $ outside single quotes
// (PowerShell, whose escape is the backtick).
function quoteWords(raw, shell) {
  const escape = shell === 'powershell' ? '`' : '\\';
  const out = [];
  let word = null;
  const start = () => (word = word || { text: '', dynamic: false });
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (/\s/.test(ch)) {
      if (word) out.push(word);
      word = null;
      continue;
    }
    start();
    if (ch === escape && i + 1 < raw.length) {
      word.text += raw[i + 1];
      i += 1;
    } else if (ch === "'") {
      const end = raw.indexOf("'", i + 1);
      const stop = end < 0 ? raw.length : end;
      word.text += raw.slice(i + 1, stop);
      i = stop;
    } else if (ch === '"') {
      let j = i + 1;
      while (j < raw.length && raw[j] !== '"') {
        // In bash's double quotes \ escapes only $ ` " \ and a newline.
        if (raw[j] === escape && j + 1 < raw.length && (shell === 'powershell' || '$`"\\\n'.includes(raw[j + 1]))) {
          word.text += raw[j + 1];
          j += 2;
          continue;
        }
        if (raw[j] === '$' || (shell === 'bash' && raw[j] === '`')) word.dynamic = true;
        word.text += raw[j];
        j += 1;
      }
      i = j;
    } else {
      if (ch === '$' || (shell === 'bash' && ch === '`')) word.dynamic = true;
      word.text += ch;
    }
  }
  if (word) out.push(word);
  return out;
}

// The body of the heredoc whose operator ends at `at` in `command` (`word` its delimiter, `strip`
// for <<-): the lines after the operator's line, up to the delimiter's line, each ending in a
// newline as the shell feeds them (a heredoc's text always ends in one, #1552).
function heredocBody(command, at, word, strip) {
  const lines = [];
  let i = command.indexOf('\n', at);
  if (i < 0) return '';
  i += 1;
  while (i <= command.length) {
    const eol = command.indexOf('\n', i);
    const line = command.slice(i, eol < 0 ? command.length : eol).replace(/\r$/, '');
    if ((strip ? line.replace(/^\t+/, '') : line) === word) break;
    lines.push(line);
    if (eol < 0) break;
    i = eol + 1;
  }
  return lines.map((line) => `${line}\n`).join('');
}

const HEREDOC = /<<(-?)\s*(['"]?)([A-Za-z_][\w-]*)\2/;

// The text the heredoc operator on `line` (at offset `at` of `command`) feeds, or null when its
// delimiter is not quoted (the shell expands the body) or there is none.
function quotedHeredocOn(command, at, line) {
  const op = HEREDOC.exec(line);
  if (!op || !op[2] || line.includes('<<<')) return null;
  return heredocBody(command, at + op.index + op[0].length, op[3], op[1] === '-');
}

// The heredoc `segment` (found at offset `from` of `command`) has itself, as quotedHeredocOn
// reads it; null without one. segments() keeps a heredoc operator in the raw text of its own
// segment, so the first operator after the segment's start is that one.
function segmentHeredoc(command, from, segment) {
  if (!segment.raw.includes('<<')) return null;
  const at = command.indexOf(segment.raw.split(/<<|\r?\n/)[0], from);
  if (at < 0) return null;
  const eol = command.indexOf('\n', at);
  return quotedHeredocOn(command, at, command.slice(at, eol < 0 ? command.length : eol));
}

// The text gh reads on stdin for `segment`, or null when the hook cannot read it.
function stdinBody(segment, command, shell) {
  if (shell === 'powershell') {
    const at = command.indexOf(segment.raw.split(/\r?\n/)[0]);
    const here = at < 0 ? null : /@'\r?\n([\s\S]*?)\r?\n'@\s*\|\s*$/.exec(command.slice(0, at));
    // PowerShell ends what it pipes to a native command with a newline (#1552).
    return here ? `${here[1]}\n` : null;
  }
  return segmentHeredoc(command, 0, segment);
}

// UNQUOTED HEREDOC WITH A BACKTICK (#1388). In a heredoc whose delimiter is not quoted
// (<<EOF, <<-EOF) the shell runs each `...` of the body and puts its output there: a comment
// written that way reaches GitHub with the code spans gone (#1355 7484002732, #1387
// 7511405697). A body with a backtick the shell would run is blocked; $(...) and $VAR are
// meant to expand and pass, and so does \` (a literal backtick). A delimiter with any quote or
// backslash (<<'EOF', <<"EOF", <<\EOF, <<E'OF') expands nothing and passes, and so does a
// here-string (<<<). Read line by line over the whole command, quotes and comments included, so
// a heredoc inside $( ... ), sh -c '...' or several on one line count too; the bodies of quoted
// heredocs are skipped, so text about <<EOF in them is not read as an operator. Blocking too
// much costs less than letting one through: an operator inside a quoted string, a comment or a
// shift (grep '<<EOF' f, $((1<<3))) is read as one too, and every line after it up to the one
// equal to its delimiter as its body, a quoted heredoc there included; the message says to move
// such a << to a call of its own. Not caught, the other way round: a quoted operator in a
// comment or a string (# use <<'EOF') makes the real unquoted heredoc after it part of its body,
// skipped. ALLOW does not apply: the rule reads the whole command, not one segment. Each line is
// read once as it comes, nothing kept (PR #1390 review suggestion 4); the line shown in the
// message is cut to HEREDOC_SHOWN characters.
const HEREDOC_OPERATOR = /(?<!<)<<(?!<)(-?)[ \t]*((?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;&|<>()'"\\`])+)/g;
const HEREDOC_BACKTICK_REASON =
  '不加引號的 heredoc 本文裡有反引號，shell 會把 `…` 當命令執行、換成它的輸出，寫出去的字就少了（#1388）；' +
  "改用 <<'EOF'，要的值先算好寫成字面，或之後用 sed 替換；這個 << 不是 heredoc 時（字串、註解、位移），拆到另一次呼叫";
const HEREDOC_SHOWN = 120;

// Whether `line` has a backtick the shell runs (not \`).
function hasBacktick(line) {
  for (let i = 0; i < line.length; i += 1) {
    if (line[i] === '\\') i += 1;
    else if (line[i] === '`') return true;
  }
  return false;
}

// `text` cut to HEREDOC_SHOWN characters (code points), with … when cut.
function shown(text) {
  const chars = Array.from(text.slice(0, HEREDOC_SHOWN * 2 + 1));
  return chars.length > HEREDOC_SHOWN ? `${chars.slice(0, HEREDOC_SHOWN).join('')}…` : text;
}

function heredocBacktickDenial(command) {
  let i = 0;
  // The next line without its \n and a trailing \r; i moves past it.
  const nextLine = () => {
    const eol = command.indexOf('\n', i);
    const end = eol < 0 ? command.length : eol;
    const line = command.slice(i, command[end - 1] === '\r' ? end - 1 : end);
    i = end + 1;
    return line;
  };
  while (i < command.length) {
    const ops = [...nextLine().matchAll(HEREDOC_OPERATOR)];
    for (const op of ops) {
      const quoted = /['"\\]/.test(op[2]);
      const word = op[2].replace(/\\(.)/g, '$1').replace(/['"]/g, '');
      while (i < command.length) {
        const line = nextLine();
        if ((op[1] === '-' ? line.replace(/^\t+/, '') : line) === word) break;
        if (!quoted && hasBacktick(line)) return `擋下 <<${op[1]}${op[2]}（本文「${shown(line.trim())}」）：${HEREDOC_BACKTICK_REASON}`;
      }
    }
  }
  return null;
}

// The body a heredoc with a quoted delimiter writes to `file` in `command` (the same segment
// redirects to the file and has the heredoc), or null.
function writtenBody(command, file) {
  const escaped = file.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const target = new RegExp(String.raw`>\s*['"]?${escaped}['"]?(?=[\s;&|]|$)`);
  let at = 0;
  for (const line of command.split('\n')) {
    for (const segment of segments(line, 'bash')) {
      if (target.test(segment.raw)) return segmentHeredoc(command, at, segment);
    }
    at += line.length + 1;
  }
  return null;
}

// The text of one value to publish ({ text, dynamic, file, json }), or a denial.
function quoteBody(entry, ctx, segment, command, shell) {
  const { text: value, file } = entry;
  if (file) {
    if (value === '-') {
      const body = stdinBody(segment, command, shell);
      return body === null ? { denial: unreadable(`本文來自 stdin，只讀得到 gh 這段命令上分隔字加引號的 heredoc`) } : { text: body, label: 'stdin' };
    }
    const target = resolveWord(value, ctx.cwd);
    if (!target || entry.dynamic) return { denial: unreadable(`${value}`) };
    try {
      return { text: new TextDecoder('utf-8', { fatal: true }).decode(fs.readFileSync(target)), label: value };
    } catch (error) {
      // Not written yet: a heredoc earlier in this command writes it (cat > f <<'EOF' ... ; gh
      // ... --body-file f), with its body all in the command.
      const body = error.code === 'ENOENT' && shell === 'bash' ? writtenBody(command, value) : null;
      if (body !== null) return { text: body, label: value };
      return { denial: unreadable(`${value}：${error.code || error.message}`) };
    }
  }
  if (!entry.dynamic) return { text: value, label: 'body' };
  // $(cat <<'WORD' ... WORD): a quoted delimiter, so the shell expands nothing in the body.
  const cat = /^\$\(cat\s+<<-?\s*(['"])([A-Za-z_][\w-]*)\1[^\n]*\n([\s\S]*)\n[\t ]*\2[\t ]*\n?\s*\)$/.exec(value);
  if (!cat) return { denial: unreadable(`本文含變數或命令替換`) };
  // Command substitution drops every trailing newline (#1552, PR #1553 review must-fix 2).
  let end = cat[3].length;
  while (end > 0 && cat[3][end - 1] === '\n') end -= 1;
  return { text: cat[3].slice(0, end), label: 'body' };
}

const GH_BODY = { '--body': false, '-b': false, '--body-file': true, '-F': true };
const GH_ACTIONS = { issue: /^(?:comment|create|new|edit)$/, pr: /^(?:comment|create|new|edit|review)$/ };
const GH_TITLED = /^(?:create|new|edit)$/;
const GH_API_VALUE = /^(?:-X|--method|-H|--header|-f|--raw-field|-F|--field|--input|-q|--jq|-t|--template|--hostname|-p|--preview|--cache)$/;
const GH_API_ENDPOINT = /(?:^|\/)(?:issues|pulls|comments|graphql)(?:[/?]|$)/;
// An endpoint that is one Issue or PR itself (its body replaced by a PATCH), not its comments
// (#1552): the number written out, a variable or a {placeholder}.
const GH_API_ITEM = /(?:^|\/)(?:issues|pulls)\/(?:\d+|\$\{?\w+\}?|\{\w+\})\/?(?:\?.*)?$/;

// The values a gh command (`args` the words after gh, as quoteWords gives them) publishes:
// { text, dynamic, file, json, edit } (--input's file is a JSON request; `edit` marks a value
// that replaces an Issue's or PR's body, read back and uploaded again, #1552).
function ghBodies(args) {
  const out = [];
  const [group, action] = args.map((w) => w.text);
  const entry = (word, text, file = false, json = false, edit = false) => ({ text, dynamic: word.dynamic, file, json, edit });
  if (GH_ACTIONS[group] && GH_ACTIONS[group].test(action || '')) {
    const titled = GH_TITLED.test(action);
    const edit = action === 'edit';
    for (let i = 2; i < args.length; i += 1) {
      const arg = args[i].text;
      const eq = /^(--body(?:-file)?|--title)=([\s\S]*)$/.exec(arg);
      if (eq && (eq[1] !== '--title' || titled)) out.push(entry(args[i], eq[2], eq[1] === '--body-file', false, edit && eq[1] !== '--title'));
      else if (Object.hasOwn(GH_BODY, arg) || (titled && (arg === '--title' || arg === '-t'))) {
        if (args[i + 1]) out.push(entry(args[i + 1], args[i + 1].text, GH_BODY[arg] === true, false, edit && Object.hasOwn(GH_BODY, arg)));
        i += 1;
      } else if (/^-[bF]./.test(arg) || (titled && /^-t./.test(arg))) out.push(entry(args[i], arg.slice(2), arg[1] === 'F', false, edit && arg[1] !== 't'));
    }
    return out;
  }
  if (group !== 'api') return out;
  let endpoint = null;
  for (let i = 1; i < args.length; i += 1) {
    const word = args[i];
    const long = /^(--[\w-]+)=([\s\S]*)$/.exec(word.text);
    let flag = word.text;
    let value = null;
    let source = word;
    if (long) [flag, value] = [long[1], long[2]];
    else if (GH_API_VALUE.test(word.text)) {
      source = args[i + 1] || { text: '', dynamic: false };
      value = source.text;
      i += 1;
    } else if (/^-[fF]./.test(word.text)) [flag, value] = [word.text.slice(0, 2), word.text.slice(2)];
    if (value === null) {
      if (endpoint === null && !word.text.startsWith('-')) endpoint = word;
      continue;
    }
    if (flag === '--input') out.push(entry(source, value, true, true));
    else if (/^(?:-f|--raw-field|-F|--field)$/.test(flag)) {
      const field = /^([^=]*)=([\s\S]*)$/.exec(value);
      if (!field) continue;
      const typed = flag === '-F' || flag === '--field';
      const at = typed && field[2].startsWith('@');
      out.push({ ...entry(source, at ? field[2].slice(1) : field[2], at), key: field[1] });
    }
  }
  if (!endpoint || !(endpoint.dynamic || GH_API_ENDPOINT.test(endpoint.text))) return [];
  // To one Issue or PR: its body field, or the body of an --input request (#1552).
  if (GH_API_ITEM.test(endpoint.text)) for (const e of out) e.edit = e.json || e.key === 'body';
  return out;
}

// The text of a file as UTF-8, or an Error.
function utf8(bytes) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return new Error('不是 UTF-8');
  }
}

// The files a push_pr_assets.sh --dir would push (hidden ones skipped, as the script does), but
// the images.
function assetFiles(dir) {
  const files = [];
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      if (entry.name.startsWith('.')) continue;
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (!QUOTE_IMAGE.test(entry.name)) files.push(full);
      if (files.length > QUOTE_MAX_FILES) throw new Error(`超過 ${QUOTE_MAX_FILES} 個檔`);
    }
  };
  walk(dir);
  return files;
}

const runGit = (cwd, args, encoding = 'utf8') =>
  spawnSync('git', ['-C', cwd, ...args], { encoding, timeout: 10000, maxBuffer: 256 * 1024 * 1024 });
const gitOut = (cwd, args) => {
  const result = runGit(cwd, args);
  return result.status === 0 ? result.stdout.trim() : '';
};
// git push options that take a value as the next word.
const PUSH_VALUE = /^(?:-o|--push-option|--repo|--receive-pack|--exec)$/;
const PUSH_ALL = /^(?:--all|--branches|--mirror)$/;

// The [src, dst branch] pairs of a git push (`args` the words after push) that go to pr-assets/*,
// with the remote; a denial when a target cannot be read.
function prAssetsTargets(args, cwd) {
  const plain = [];
  let all = false;
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i];
    if (PUSH_VALUE.test(arg.text)) i += 1;
    else if (PUSH_ALL.test(arg.text)) all = true;
    else if (!arg.text.startsWith('-')) plain.push(arg);
  }
  const [remoteWord, ...refspecs] = plain;
  const remote = remoteWord ? remoteWord.text : 'origin';
  const current = gitOut(cwd, ['symbolic-ref', '--quiet', '--short', 'HEAD']);
  const targets = [];
  const add = (src, dst) => dst.startsWith('pr-assets/') && targets.push([src, dst]);
  if (all) {
    for (const branch of gitOut(cwd, ['for-each-ref', '--format=%(refname:short)', 'refs/heads/pr-assets/']).split('\n')) {
      if (branch) add(branch, branch);
    }
  }
  if (!refspecs.length && !all) {
    const upstreams = ['@{push}', '@{upstream}'].map((ref) => gitOut(cwd, ['rev-parse', '--abbrev-ref', '--symbolic-full-name', ref]));
    for (const dst of [current, ...upstreams.map((u) => u.replace(/^[^/]+\//, ''))]) {
      if (dst && dst.startsWith('pr-assets/')) {
        add('HEAD', dst);
        break;
      }
    }
  }
  for (const word of refspecs) {
    if (word.dynamic) {
      if (/pr-assets/.test(word.text)) return { denial: unreadable(`推送的 ${word.text} 含變數，看不出推什麼；改用 bash tools/ops/push_pr_assets.sh`) };
      continue;
    }
    const colon = word.text.lastIndexOf(':');
    const src = colon < 0 ? word.text : word.text.slice(0, colon);
    let dst = (colon < 0 ? word.text : word.text.slice(colon + 1)).replace(/^refs\/heads\//, '');
    if (dst === 'HEAD') dst = current;
    if (src) add(src, dst); // an empty src deletes: no file is pushed
  }
  return { remote, targets };
}

// The reason a git push to pr-assets/* may not go out (an outbound check hits), or null.
function prAssetsPushDenial(args, cwd) {
  if (!cwd) return unreadable(`git 的工作目錄讀不出`);
  const pushed = prAssetsTargets(args, cwd);
  if ('denial' in pushed) return pushed.denial; // null: no outbound check is set
  const { remote, targets } = pushed;
  for (const [src, dst] of targets) {
    const tracking = `refs/remotes/${remote}/${dst}`;
    const known = runGit(cwd, ['rev-parse', '--verify', '--quiet', tracking]).status === 0;
    const list = known
      ? runGit(cwd, ['diff', '--name-only', '-z', '--no-renames', '--diff-filter=d', tracking, src, '--'])
      : runGit(cwd, ['ls-tree', '-r', '-z', '--name-only', src]);
    if (list.status !== 0) return unreadable(`git 讀不出 ${src} 的檔案`);
    const files = list.stdout.split('\0').filter((f) => f && !QUOTE_IMAGE.test(f));
    if (files.length > QUOTE_MAX_FILES) return unreadable(`${src} 超過 ${QUOTE_MAX_FILES} 個檔`);
    for (const file of files) {
      const shown = runGit(cwd, ['show', `${src}:${file}`], 'buffer');
      const text = shown.status === 0 ? utf8(shown.stdout) : new Error('git 讀不出');
      if (text instanceof Error) return unreadable(`${src}:${file}：${text.message}`);
      const reason = outboundTextDenial(file, text);
      if (reason) return reason;
    }
  }
  return null;
}

// BODY WITH TRAILING NEWLINES (#1552). gh issue view --json body --jq .body prints the body and a
// newline, and GitHub keeps a body as sent: read back and uploaded unchanged, an Issue or PR body
// grows a line each time (#1314 100 lines, #1 16). A value that replaces a body (gh issue|pr edit
// --body/--body-file, gh api to issues/<n> or pulls/<n>: the body field, or the body of an --input
// request) may not end in a newline, even one: one kept would come back as two. Comments and
// create are not read back and uploaded again, so they pass.
// The hook reads the file before the command runs, so a strip in the same call is not seen
// (PR #1553 review must-fix 1): the message says to strip in a call of its own.
const TRAILING_FIX =
  "先單獨一次呼叫去掉尾端的換行，例如 perl -0777 -pi -e 's/\\s+\\z//' <檔>，下一次呼叫再送" +
  '（hook 在命令執行前讀檔，同一個命令裡的去換行它看不到）；heredoc 寫的本文一定以換行結尾，同樣寫檔後分兩次呼叫去掉再送，' +
  "或用 --body \"$(cat <<'EOF' … EOF)\"（命令替換會去掉尾端換行）；PowerShell 的 here-string 經管線送 -F - 會被補上換行，" +
  '改成寫檔去掉後用 --body-file <檔>；換行後若還有全形空白或 NBSP，perl 的位元組模式去不掉，要手動刪';

// The number of newlines in the whitespace `text` ends with (0 when it ends in other text).
function trailingNewlines(text) {
  let count = 0;
  for (let i = text.length - 1; i >= 0 && /\s/.test(text[i]); i -= 1) if (text[i] === '\n') count += 1;
  return count;
}

// The reason the body `entry` replaces (read as `body`) may not go out, or null.
function trailingNewlineDenial(entry, body) {
  let text = body.text;
  let where;
  if (typeof text !== 'string') return null; // unread: no outbound check set (unreadable())
  if (entry.json) {
    try {
      text = JSON.parse(text)?.body;
    } catch {
      text = null;
    }
    if (typeof text !== 'string') return null;
    where = `${body.label} 的 body 欄位`;
  } else if (entry.file) where = body.label === 'stdin' ? 'stdin 的本文' : `檔案 ${body.label}`;
  else where = entry.key ? `${entry.key} 欄位` : '--body 的值';
  const count = trailingNewlines(text);
  if (!count) return null;
  return (
    `改 Issue／PR 本文時尾端不能有換行（${where}，尾端有 ${count} 個換行）：gh issue view --json body --jq .body 讀回時會再多一個，` +
    `照樣上傳本文就一次長一行（#1552）；${TRAILING_FIX}`
  );
}

// The reason one segment would publish text an outbound check refuses, or null.
function quoteSegmentDenial(segment, shell, ctx, command) {
  if (!QUOTE_EXIT.test(segment.raw)) return null;
  // Values as written (a body of "$(cat x)" must stay unreadable); command names as the shell runs them.
  const list = quoteWords(segment.raw, shell);
  const texts = list.map((w) => w.text);
  const base = (t) => path.basename(normalizeTarget(unwrap(t))).toLowerCase();
  const gh = texts.findIndex((t) => /^gh(?:\.exe)?$/.test(base(t)));
  if (gh >= 0) {
    for (const entry of ghBodies(list.slice(gh + 1))) {
      const body = quoteBody(entry, ctx, segment, command, shell);
      if (body.denial) return body.denial;
      const reason = outboundTextDenial(body.label, entry.json ? withJsonStrings(body.text) : body.text);
      if (reason) return reason;
      const trailing = entry.edit ? trailingNewlineDenial(entry, body) : null;
      if (trailing) return trailing;
    }
  }
  const assets = texts.findIndex((t) => base(t) === 'push_pr_assets.sh');
  if (assets >= 0 && !texts.includes('--dry-run')) {
    const at = texts.indexOf('--dir', assets);
    const dir = at >= 0 && !list[at + 1]?.dynamic ? resolveWord(texts[at + 1] || '', ctx.cwd) : null;
    if (!dir) return unreadable(`push_pr_assets.sh 的 --dir 讀不出`);
    let files;
    try {
      files = assetFiles(dir);
    } catch (error) {
      return unreadable(`${dir}：${error.code || error.message}`);
    }
    for (const file of files) {
      let text;
      try {
        text = utf8(fs.readFileSync(file));
      } catch (error) {
        text = new Error(error.code || error.message);
      }
      if (text instanceof Error) return unreadable(`${file}：${text.message}`);
      const reason = outboundTextDenial(path.relative(dir, file), text);
      if (reason) return reason;
    }
  }
  const git = texts.findIndex((t) => /^git(?:\.exe)?$/.test(base(t)));
  if (git >= 0) {
    // git's global options (-C <dir>, -c <k=v>) before the subcommand.
    let i = git + 1;
    let cwd = ctx.cwd;
    while (i < texts.length && texts[i].startsWith('-')) {
      if (texts[i] === '-C') cwd = list[i + 1]?.dynamic ? null : resolveWord(texts[i + 1] || '', cwd);
      i += /^(?:-C|-c|--git-dir|--work-tree)$/.test(texts[i]) ? 2 : 1;
    }
    if (texts[i] === 'push') return prAssetsPushDenial(list.slice(i + 1), cwd);
  }
  return null;
}

// Past these sizes the checks could outrun the hook timeout, and Claude Code runs a call whose
// hook timed out (checked by hand, #353): block instead. Heredoc bodies count only toward the
// first; they are dropped before the per-word checks.
const MAX_COMMAND = 5000000;
const MAX_CHECKED = 100000;
const TOO_LONG = '命令太長，hook 無法在逾時前檢查完；長內容請先用 Write 寫檔';

// The reason a Bash/PowerShell command is blocked, or null. `cwd` is the session's directory.
function commandDenial(command, shell = 'bash', allow = ALLOW, cwd = process.cwd()) {
  if (command.length > MAX_COMMAND) return `擋下：${TOO_LONG}（${command.length} 字元，上限 ${MAX_COMMAND}）`;
  const list = segments(command, shell);
  const checked = list.reduce((sum, s) => sum + s.raw.length, 0);
  if (checked > MAX_CHECKED) return `擋下：${TOO_LONG}（heredoc 以外 ${checked} 字元，上限 ${MAX_CHECKED}）`;
  const heredoc = shell === 'bash' && heredocBacktickDenial(command);
  if (heredoc) return heredoc;
  // vars/env: the assignments of earlier segments, for the compose project rule (#976).
  const ctx = { cwd: normalizeTarget(cwd), piped: false, vars: new Map(), env: new Map() };
  const heads = list.map((s) => words(s.raw, shell)[0]?.text || '');
  const lastReader = heads.findLastIndex((head) => PIPE_READERS.test(head));
  // Heredoc and here-string bodies are dropped from segments; fed to an interpreter they are code.
  const script = list.find((s, i) => INTERPRETER.test(path.basename(normalizeTarget(heads[i]))));
  const inBody = script && !allow.some((re) => re.test(script.raw)) && envMention(command);
  if (inBody) return `擋下「${script.raw}」：${ENV_REASON}（交給直譯器的內容提到 ${inBody}）。真的需要時請使用者執行`;
  for (const [index, segment] of list.entries()) {
    if (allow.some((re) => re.test(segment.raw))) continue;
    for (const rule of RULES) {
      const hit = rule.test ? rule.test(segment, shell, ctx) : rule.re.test(segment.bare);
      if (hit) {
        return (
          `擋下「${segment.raw}」：${typeof hit === 'string' ? hit : rule.reason}。真的需要時請使用者執行，` +
          '或在 tools/ops/agent_guard.cjs 開頭的放行清單加一條（另開 PR）'
        );
      }
    }
    ctx.piped = index < lastReader;
    const reason = envSegmentDenial(segment, shell, ctx);
    if (reason) return `擋下「${segment.raw}」：${reason}。真的需要時請使用者執行`;
    const quote = quoteSegmentDenial(segment, shell, ctx, command);
    if (quote) return `擋下：${quote}`;
    const [head, ...rest] = words(segment.raw, shell).map((w) => w.text);
    if (head && CHDIR.test(head)) {
      const target = rest.find((w) => !/^-\w/.test(w)) || '~';
      ctx.cwd = target === '-' ? null : resolveWord(target, ctx.cwd);
    }
    trackAssignments(segment, shell, ctx);
  }
  return null;
}

// The reason a file tool's path is a .env file, or null; a link or short name is judged by the
// file it names.
function envFileDenial(file, cwd) {
  if (typeof file !== 'string' || !file) return null;
  const named = envMention(file);
  if (named) return `${file}：${ENV_REASON}`;
  try {
    // .native also expands 8.3 short names (ENV~1), which fs.realpathSync leaves as given.
    const real = fs.realpathSync.native(path.resolve(normalizeTarget(cwd || process.cwd()), normalizeTarget(file)));
    if (isEnvName(path.basename(real))) return `${file} 連到 ${real}：${ENV_REASON}`;
  } catch {
    // not there yet: the name above is all there is to judge
  }
  return null;
}

// Grep is ripgrep with hidden files on and .gitignore honoured: a directory search reads every
// .env under it that git does not ignore, unless `glob` or `type` leaves it out.
function grepDenial(tool, cwd) {
  const named = envMention(tool.path) || envMention(tool.glob);
  if (named) return `${named}：${ENV_REASON}`;
  const base = normalizeTarget(cwd || process.cwd());
  const root = tool.path ? path.resolve(base, normalizeTarget(tool.path)) : base;
  if (!isDir(root)) return envFileDenial(tool.path, cwd);
  if (typeof tool.type === 'string' && tool.type && !/env/i.test(tool.type)) return null;
  const globs = typeof tool.glob === 'string' ? tool.glob.split(/\s+/).filter(Boolean) : [];
  const compiles = (glob) => {
    try {
      return Boolean(new RegExp(globRegex(glob.replace(/^!/, '').split('/').pop())));
    } catch {
      return false;
    }
  };
  if (!globs.every(compiles)) return `${ENV_REASON}；glob ${tool.glob} 無法解析，看不出會不會搜到 .env`;
  const hits = (glob, name) => globMatches(glob.split('/').pop(), name, 'grep');
  const only = globs.filter((g) => !g.startsWith('!'));
  const not = globs.filter((g) => g.startsWith('!')).map((g) => g.slice(1));
  const keep = (name) => (!only.length || only.some((g) => hits(g, name))) && !not.some((g) => hits(g, name));
  return searchDenial([root], { ignored: true, keep });
}

// Upload and MCP tools take local paths under keys of their own, relative to the session cwd or
// to their `root`/`localDir`: every string is judged by name and, when it is an existing path,
// by the file it names (links, 8.3 short names). Too many strings block (hook timeout).
const MAX_STRINGS = 5000;
function uploadDenial(tool, cwd) {
  const strings = [];
  const collect = (value) => {
    if (typeof value === 'string') strings.push(value);
    else if (value && typeof value === 'object') Object.values(value).forEach(collect);
  };
  collect(tool);
  if (strings.length > MAX_STRINGS) return `${ENV_REASON}；輸入有 ${strings.length} 個字串，hook 無法在逾時前檢查完`;
  const base = normalizeTarget(cwd || process.cwd());
  const bases = [base, ...[tool.root, tool.localDir].filter((b) => typeof b === 'string' && b).map((b) => path.resolve(base, normalizeTarget(b)))];
  for (const text of strings) {
    const named = envMention(text);
    if (named) return `${named}：${ENV_REASON}`;
    if (!text || text.length > 1024 || /[\r\n\0]/.test(text)) continue;
    for (const dir of bases) {
      const real = realName(path.resolve(dir, normalizeTarget(text)));
      if (real && isEnvName(path.basename(real))) return `${text} 就是 ${real}：${ENV_REASON}`;
    }
  }
  return null;
}

// C:\x, C:/x and Git Bash /c/x name the same file on Windows; elsewhere paths stay as given.
function normalizeTarget(file, platform = process.platform) {
  if (platform !== 'win32') return file;
  return file
    .replace(/\\/g, '/')
    .replace(/^(?:\/(?:cygdrive\/)?([a-zA-Z])(?=\/|$)|([a-zA-Z]):)/, (_, posix, dos) => `${(posix || dos).toUpperCase()}:`);
}

// The nearest existing directory holding `file`, or null.
function existingDir(file) {
  let dir = file;
  for (;;) {
    try {
      if (fs.statSync(dir).isDirectory()) return dir;
    } catch {
      // not there yet: try the parent
    }
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

// The branch checked out where `dir` is, or null (not a repository, detached HEAD).
function branchAt(dir) {
  const result = spawnSync('git', ['-C', dir, 'symbolic-ref', '--short', '-q', 'HEAD'], {
    encoding: 'utf8',
    timeout: 10000,
  });
  if (result.error) throw result.error;
  return result.status === 0 ? result.stdout.trim() : null;
}

function fileDenial(file, cwd) {
  if (typeof file !== 'string' || !file) return null;
  const target = path.resolve(normalizeTarget(cwd || process.cwd()), normalizeTarget(file));
  const dir = existingDir(target);
  if (dir && branchAt(dir) === 'master') {
    return `${file} 所在的 checkout 在 master：在 worktree 改檔，不在 master 管理 checkout 改檔（AGENTS.md「工具」）`;
  }
  return null;
}

// --- the Claude Code memory directory (#705; docs/COORDINATOR.md「記憶」) -----------------
// Only the coordinator and the user change the memories: a session whose project checkout is on
// a task/* branch (an engineer) may not Edit/Write/NotebookEdit into the memory directory, as
// its real location or through any other path to it (the profile's symlink). The directories:
// <$CLAUDE_CONFIG_DIR and ~/.claude>/projects/<slug>/memory, the slug the main checkout's path
// with every character but A-Z a-z 0-9 turned into "-" (as Claude Code and memory_check.py name
// it), and $STOCK_MEMORY_DIR; each also as it resolves. Bash, PowerShell and Monitor commands that
// name one are refused by memoryCommandDenial below (#873).
const MEMORY_REASON = '記憶只由統籌與使用者改；把會過期的記憶寫進 PR 本文「會過期的記憶」（docs/COORDINATOR.md「記憶」）';

function samePathKey(file) {
  const forward = normalizeTarget(file).replace(/\\/g, '/').replace(/\/+$/, '');
  // NTFS and APFS (macOS's default) compare names without case; Linux file systems do not.
  return process.platform === 'win32' || process.platform === 'darwin' ? forward.toLowerCase() : forward;
}

function within(file, dir) {
  const f = samePathKey(file);
  const d = samePathKey(dir);
  return f === d || f.startsWith(`${d}/`);
}

// `file` as it resolves: its nearest existing directory resolved (links, 8.3 names), the rest as
// written.
function resolvedTarget(file) {
  const dir = existingDir(file);
  const real = dir && realName(dir);
  return real ? path.join(real, path.relative(dir, file)) : file;
}

function memoryDirs(projectDir) {
  const result = spawnSync('git', ['-C', projectDir, 'rev-parse', '--path-format=absolute', '--git-common-dir'], {
    encoding: 'utf8',
    timeout: 10000,
  });
  if (result.error) throw result.error;
  const dirs = [];
  if (result.status === 0 && result.stdout.trim()) {
    const main = normalizeTarget(path.dirname(result.stdout.trim())).replace(/\\/g, '/');
    const slug = main.replace(/[^A-Za-z0-9]/g, '-');
    for (const base of [process.env.CLAUDE_CONFIG_DIR, path.join(os.homedir(), '.claude')]) {
      if (base) dirs.push(path.join(normalizeTarget(base), 'projects', slug, 'memory'));
    }
  }
  if (process.env.STOCK_MEMORY_DIR) dirs.push(normalizeTarget(process.env.STOCK_MEMORY_DIR));
  return [...dirs, ...dirs.map(realName).filter(Boolean)];
}

function memoryDenial(file, cwd) {
  if (typeof file !== 'string' || !file) return null;
  const projectDir = normalizeTarget(process.env.CLAUDE_PROJECT_DIR || cwd || process.cwd());
  if (!(branchAt(projectDir) || '').startsWith('task/')) return null;
  const target = path.resolve(normalizeTarget(cwd || process.cwd()), normalizeTarget(file));
  const forms = [target, resolvedTarget(target)];
  const dir = memoryDirs(projectDir).find((d) => forms.some((f) => within(f, d)));
  return dir ? `${file} 在記憶目錄 ${dir}，這個 session 在 task/* branch：${MEMORY_REASON}` : null;
}

// Bash, PowerShell and Monitor commands (#873): in a task/* session, a command that names a memory
// directory anywhere in its text (heredoc bodies included) is refused, whatever it does with it:
// #861, #864 and #866 wrote memories with `sed -i` and `echo >>`, stopped at the permission menu
// that path raised and sat there for hours. Compared after quotes are dropped, backslashes turned
// into "/", ~, $HOME, ${HOME}, $env:USERPROFILE, %USERPROFILE%, $CLAUDE_CONFIG_DIR and
// $STOCK_MEMORY_DIR replaced with their values, /c/ (Git Bash) turned into C:, case ignored; a glob
// in the slug (projects/*/memory) counts too. Reading a memory with the Read tool is not affected.
const COMMAND_PATH_VARS = [
  [['HOME', 'USERPROFILE'], () => os.homedir()],
  [['CLAUDE_CONFIG_DIR'], () => process.env.CLAUDE_CONFIG_DIR],
  [['STOCK_MEMORY_DIR'], () => process.env.STOCK_MEMORY_DIR],
];
const PATH_END = '(?=/|$|[^a-z0-9_.-])';
const escapeRegExp = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const commandPathKey = (file) => normalizeTarget(file).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();

function commandPathText(command) {
  let text = command.replace(/["'`]/g, '').replace(/\\/g, '/');
  for (const [names, value] of COMMAND_PATH_VARS) {
    const dir = value();
    if (!dir) continue;
    const forms = names.map((n) => `\\$\\{${n}\\}|\\$env:${n}\\b|\\$${n}\\b|%${n}%`).join('|');
    text = text.replace(new RegExp(forms, 'gi'), () => commandPathKey(dir));
  }
  return text
    .replace(/(^|[\s=;|&(<>,])~(?=\/|$|\s)/g, (_, before) => before + commandPathKey(os.homedir()))
    .replace(/(^|[\s=;|&(<>,])\/(?:cygdrive\/)?([a-zA-Z])(?=\/)/g, (_, before, drive) => `${before}${drive}:`)
    .replace(/\/{2,}/g, '/')
    .toLowerCase();
}

function memoryCommandDenial(command, cwd) {
  const projectDir = normalizeTarget(process.env.CLAUDE_PROJECT_DIR || cwd || process.cwd());
  if (!(branchAt(projectDir) || '').startsWith('task/')) return null;
  const text = commandPathText(command);
  for (const dir of memoryDirs(projectDir)) {
    const key = commandPathKey(dir);
    const projects = path.posix.dirname(path.posix.dirname(key));
    const named = [new RegExp(escapeRegExp(key) + PATH_END)];
    if (path.posix.basename(key) === 'memory' && path.posix.basename(projects) === 'projects') {
      named.push(new RegExp(`${escapeRegExp(projects)}/[^/\\s]*[*?[][^/\\s]*/memory${PATH_END}`));
    }
    if (named.some((re) => re.test(text))) {
      return `命令提到記憶目錄 ${dir}，這個 session 在 task/* branch：${MEMORY_REASON}`;
    }
  }
  return null;
}

// Tool input fields this script reads as text. Any other type is malformed input, which blocks.
const TEXT_FIELDS = ['file_path', 'notebook_path', 'path', 'glob', 'type', 'pattern', 'command'];
// Tools that upload or read local files under keys of their own: every string is checked.
const UPLOADERS = /^(?:Artifact|ArtifactData|DesignSync|mcp__codebase-memory-mcp__.*)$/;

function denial(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new TypeError('hook input is not an object');
  const tool = input.tool_input ?? {};
  if (typeof tool !== 'object' || Array.isArray(tool)) throw new TypeError('tool_input is not an object');
  const name = input.tool_name;
  if (typeof name !== 'string') throw new TypeError('tool_name is not a string');
  if (input.cwd != null && typeof input.cwd !== 'string') throw new TypeError('cwd is not a string');
  if (!UPLOADERS.test(name)) {
    for (const field of TEXT_FIELDS) {
      if (tool[field] != null && typeof tool[field] !== 'string') throw new TypeError(`tool_input.${field} is not a string`);
    }
  }
  switch (name) {
    case 'apply_patch': {
      if (typeof tool.command !== 'string') throw new TypeError('missing patch');
      const targets = [...tool.command.matchAll(/^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$/gm)];
      if (!targets.length) throw new TypeError('missing patch target');
      for (const [, target] of targets) {
        const reason = denial({cwd: input.cwd, tool_name: 'Edit', tool_input: {file_path: target.trim()}});
        if (reason) return reason;
      }
      return null;
    }
    case 'Edit':
    case 'Write':
      return (
        envFileDenial(tool.file_path, input.cwd) ||
        fileDenial(tool.file_path, input.cwd) ||
        memoryDenial(tool.file_path, input.cwd)
      );
    case 'Read':
      return envFileDenial(tool.file_path, input.cwd);
    case 'NotebookEdit':
      return envFileDenial(tool.notebook_path, input.cwd) || memoryDenial(tool.notebook_path, input.cwd);
    case 'Grep':
      return grepDenial(tool, input.cwd);
    case 'Glob': {
      const named = envMention(tool.pattern) || envMention(tool.path);
      return named ? `${named}：${ENV_REASON}` : null;
    }
    case 'Bash':
    case 'PowerShell':
    case 'Monitor': // runs its command in the Bash tool's shell
      return typeof tool.command === 'string'
        ? memoryCommandDenial(tool.command, input.cwd) ||
            commandDenial(tool.command, name === 'PowerShell' ? 'powershell' : 'bash', ALLOW, input.cwd || process.cwd())
        : null;
    default: {
      return UPLOADERS.test(name) ? uploadDenial(tool, input.cwd) : null;
    }
  }
}

// RETIRED COORDINATORS (#1676). Orca's relay restores coordinator terminals take_over.sh closed
// (`claude --resume`, 2026-12-19 nine of them, 2026-12-20 two); a notification injected there
// could start a turn that patrols, overwrites the heartbeat and opens yet another coordinator.
// take_over.sh appends each old session to <data>/logs/retired-coordinators.jsonl (one JSON object
// a line: session_id, terminal_handle, successor_session_id, successor_terminal_handle,
// retired_at; docs/ops/COORDINATOR_REFERENCE.md 退役清單), and every tool call of a session
// there is refused, by the hook input's session_id alone: never by the heartbeat, which names the
// old coordinator until the new one's take_over.sh runs. The rule never blocks on its own failure:
// no session_id, a data directory that cannot be named, a list that does not exist or cannot be
// read, and rows that cannot be read refuse nothing, and stderr gets one line (notes).
const RETIRED_FILE = 'retired-coordinators.jsonl';
const RETIRED_ID = /^[A-Za-z0-9_-]+$/;

function retiredDenial(input, notes) {
  const id = input && typeof input === 'object' && !Array.isArray(input) ? input.session_id : undefined;
  if (typeof id !== 'string' || !id) return null;
  let file;
  try {
    file = path.join(require(path.join(__dirname, 'workflow_config.cjs')).dataDir(os.homedir()), 'logs', RETIRED_FILE);
  } catch (error) {
    notes.push(`退役清單的資料目錄定不出來，不擋：${error.message}`);
    return null;
  }
  let text;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch (error) {
    notes.push(error.code === 'ENOENT' ? `退役清單不存在，不擋：${file}` : `退役清單讀不到，不擋：${file}（${error.code || error.message}）`);
    return null;
  }
  let bad = 0;
  let found = null;
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let row;
    try {
      row = JSON.parse(line);
    } catch {
      bad += 1;
      continue;
    }
    if (!row || typeof row !== 'object' || Array.isArray(row) || typeof row.session_id !== 'string' || !RETIRED_ID.test(row.session_id)) {
      bad += 1;
      continue;
    }
    if (row.session_id === id && !found) found = row;
  }
  if (bad) notes.push(`退役清單有 ${bad} 列讀不懂，略過：${file}`);
  if (!found) return null;
  const text_ = (v) => (typeof v === 'string' && v ? v : '（未記）');
  return (
    `這個 session（${id}）是已換手退役的舊統籌：${text_(found.retired_at)} 由 terminal ${text_(found.successor_terminal_handle)}` +
    `（session ${text_(found.successor_session_id)}）接手（${file}）。任何工具呼叫都擋下：不要再巡邏、寫心跳或開統籌；` +
    `這多半是 Orca 自動還原的分頁，請關掉這個分頁，有事到 terminal ${text_(found.successor_terminal_handle)} 講（#1676）`
  );
}

// SessionStart (matcher resume, .claude/settings.json; #1676 範圍 4): a retired session that is
// resumed gets the reason as a systemMessage, which the terminal shows at once, and as context for
// the model. The hook cannot end the session (tested on Claude Code 2.1.353: `continue: false` is
// not honoured at SessionStart, the resumed session takes turns as before), so the PreToolUse rule
// above is what refuses. Never blocks and never fails: exit 0 whatever happens.
function sessionStart(input, notes) {
  let reason = null;
  try {
    reason = retiredDenial(input, notes);
  } catch (error) {
    notes.push(`SessionStart 檢查失敗，不提示：${error.message}`);
  }
  if (reason) {
    process.stdout.write(
      `${JSON.stringify({
        systemMessage: `${reason}。`,
        hookSpecificOutput: {
          hookEventName: 'SessionStart',
          additionalContext: `${reason}。不要呼叫任何工具，只回覆使用者請關掉這個分頁。`,
        },
      })}\n`,
    );
  }
  for (const note of notes) process.stderr.write(`agent_guard: ${note}\n`);
  process.exit(0);
}

function main() {
  let reason;
  const notes = [];
  try {
    const input = JSON.parse(fs.readFileSync(0, 'utf8'));
    if (input && input.hook_event_name === 'SessionStart') return sessionStart(input, notes);
    reason = retiredDenial(input, notes) || denial(input);
  } catch (error) {
    // Only exit 2 blocks: any other exit lets the call run unchecked, so an error blocks too.
    process.stderr.write(`agent_guard: hook error, call blocked: ${error.message}\n`);
    process.exit(2);
  }
  // The reason first: what the agent reads starts with it; the notes come after.
  if (reason) process.stderr.write(`agent_guard: ${reason}。\n`);
  for (const note of notes) process.stderr.write(`agent_guard: ${note}\n`);
  if (reason) process.exit(2);
}

if (require.main === module) main();

module.exports = { ALLOW, commandDenial, denial, retiredDenial, envFilesUnder, envMention, normalizeTarget, segments };
