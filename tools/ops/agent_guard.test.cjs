// Tests for agent_guard.cjs: node --test tools/ops/agent_guard.test.cjs (CI repository job).
// Git repositories are created in a temporary directory removed after the run; no test writes
// into a real checkout or runs a blocked command.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { after, before, describe, test } = require('node:test');

const { commandDenial, denial, envFilesUnder, normalizeTarget, segments } = require('./agent_guard.cjs');
const { quoteHits } = require('./quote_guard.cjs');

const SCRIPT = path.join(__dirname, 'agent_guard.cjs');
const ROOT = path.resolve(__dirname, '..', '..');
// Tools .claude/settings.json must route through this script; the .env rules need every one
// that reads, searches or writes a file.
const MATCHED_TOOLS = ['Artifact', 'ArtifactData', 'Bash', 'DesignSync', 'Edit', 'Glob', 'Grep', 'Monitor', 'NotebookEdit', 'PowerShell', 'Read', 'Write'];

function hook(input, env = process.env) {
  const result = spawnSync(process.execPath, [SCRIPT], {
    input: typeof input === 'string' ? input : JSON.stringify(input),
    encoding: 'utf8',
    env,
  });
  return { code: result.status, stderr: result.stderr };
}

const bash = (command) => ({ tool_name: 'Bash', tool_input: { command } });

// The compose project rule reads COMPOSE_PROJECT_NAME of the session (#976), which an engineer's
// session has (dispatch.sh): every test sets it itself, so the results do not depend on who runs them.
delete process.env.COMPOSE_PROJECT_NAME;
// A hook input with a session_id reads <data>/logs/retired-coordinators.jsonl (#1676): every run
// gets a data directory that does not exist, never the real one (the tests of that rule make
// their own).
process.env.STOCK_DATA_DIR = path.join(os.tmpdir(), `agent-guard-test-no-data-${process.pid}`);

describe('Bash rules', () => {
  const blocked = {
    'git clean -x': ['git clean -fdx', 'git clean -xfd', 'git clean -dfx', 'git clean -fX', 'git -C ../x clean -f -x'],
    'bare git stash': ['git stash', 'git stash -u', 'git stash save wip', 'cd a && git stash'],
    'git stash pop': ['git stash pop', 'git stash pop stash@{0}'],
    'git stash clear': ['git stash clear'],
    'force push': [
      'git push --force',
      'git push -f origin x',
      'git push origin x --force-with-lease',
      'git push --force-with-lease=x:abc origin x',
      'git push origin +master',
      'git push -uf origin x',
    ],
    'data dir rm': [
      'rm -rf ~/stock-lab-data',
      'rm -r "C:/Users/me/stock-lab-data/logs"',
      'rm -fr "$STOCK_DATA_DIR"',
      'rm --recursive ${STOCK_DATA_DIR}/raw',
    ],
  };
  for (const [rule, commands] of Object.entries(blocked)) {
    test(`blocks ${rule}`, () => {
      for (const command of commands) assert.ok(commandDenial(command), command);
    });
  }

  test('allows the safe forms', () => {
    for (const command of [
      'git clean -n',
      'git clean -fd',
      'git stash push -u -m task-226',
      'git stash apply 0123abc',
      'git stash list --format="%H %gs"',
      'git stash drop stash@{1}',
      'git stash show -p stash@{0}',
      'git push -u origin task/226-pr-gate',
      'git push origin HEAD --follow-tags',
      'rm -rf build',
      'rm ~/stock-lab-data/logs/handoff-x.json',
      'git status',
    ]) {
      assert.equal(commandDenial(command), null, command);
    }
  });

  test('ignores quoted text, heredoc bodies and comments', () => {
    for (const command of [
      'grep -n "git stash" docs/WORKFLOW.md',
      "git commit -m 'Block git clean -fdx and git push --force'",
      'gh issue comment 1 --body "do not run git stash clear; use push"',
      'cat > note.md <<\'EOF\'\ngit stash\ngit clean -fdx\nEOF\ngit status',
      'cat <<-EOF\n\tgit stash pop\n\tEOF',
      'git status # never git stash here',
    ]) {
      assert.equal(commandDenial(command), null, command);
    }
    assert.ok(commandDenial('cat <<EOF\nx\nEOF\ngit stash clear'), 'command after the heredoc');
  });

  test('checks every segment', () => {
    assert.ok(commandDenial('git status; git stash'));
    assert.ok(commandDenial('git fetch || git push -f'));
    assert.ok(commandDenial('ls\ngit clean -xdf'));
  });

  test('PowerShell quoting', () => {
    assert.ok(commandDenial('git stash clear', 'powershell'));
    assert.ok(commandDenial('Remove-Item -Recurse -Force "$env:STOCK_DATA_DIR\\raw"', 'powershell'));
    assert.equal(commandDenial('Remove-Item -Force C:\\Users\\me\\stock-lab-data\\x.json', 'powershell'), null);
    assert.equal(commandDenial("git commit -m @'\ngit stash 'x'\n'@", 'powershell'), null);
    assert.equal(commandDenial('Write-Output "a `"git stash`" b"', 'powershell'), null);
  });

  test('the allow list overrides the rules for a matching segment only', () => {
    const allow = [/^git push --force-with-lease origin task\/\S+$/];
    assert.equal(commandDenial('git push --force-with-lease origin task/1-x', 'bash', allow), null);
    assert.ok(commandDenial('git push --force origin task/1-x', 'bash', allow));
    assert.ok(commandDenial('git push --force-with-lease origin task/1-x; git stash', 'bash', allow));
  });
});

// #1388: the shell runs `...` in the body of an unquoted heredoc, so the text loses those spans.
describe('unquoted heredoc with a backtick', () => {
  test('the forms of #1355 and #1387 are blocked (#1388)', () => {
    // #1355 7484002732: a 決定： comment written with <<EOF to fill in ${T}.
    const decision =
      'T=$(TZ=Asia/Taipei date "+%Y-%m-%d %H:%M")\n' +
      'cat > /tmp/c.md <<EOF\n決定：照建議做\n\n- 欄位改名為 `name`（${T}）\nEOF\n' +
      'gh issue comment 1355 --body-file /tmp/c.md';
    // #1387 7511405697: a <<EOF body with several code spans, one of them a path.
    const report =
      'T=$(date +%H:%M)\ncat > /Users/me/t1387/c.md <<EOF\n回報：${T} 審查\n\n' +
      '- `fund_events` 與 `fund_holdings` 依 `docs/DATA_SOURCES.md` 的來源\nEOF';
    for (const command of [decision, report]) {
      const reason = commandDenial(command);
      assert.match(reason, /不加引號的 heredoc/, command);
      assert.match(reason, /<<'EOF'/, command);
      assert.match(reason, /#1388/, command);
    }
    assert.match(commandDenial(report), /<<EOF（本文「- `fund_events`/);
  });

  test('<<-, several heredocs, $( ... ), sh -c and backticks in a comment or quotes of the body are blocked (#1388)', () => {
    for (const command of [
      'cat <<-EOF\n\tsee `x`\n\tEOF',
      "cat > a <<'A' > b <<B\nfine `a`\nA\nbad `b`\nB",
      "cat > a <<'A'\nfine\nA\ncat > b <<B\nbad `b`\nB",
      'gh issue comment 1 --body "$(cat <<EOF\nuse `name`\nEOF\n)"',
      "sh -c 'cat <<EOF\nuse `name`\nEOF'",
      'bash -c "cat <<EOF > f\n`date`\nEOF"',
      'cat <<EOF\n# a comment with `x`\nEOF',
      'cat <<EOF\n"a string with `x`"\nEOF',
      "cat <<EOF\n'single quotes do not stop `x` either'\nEOF",
      'cat <<END_1 >f\n`x`\nEND_1',
      'cat <<EOF\nno end line, `x`',
      'cat <<EOF\r\nwindows line `x`\r\nEOF\r\n',
      'cat <<EOF\n\\\\`x`\nEOF',
    ]) {
      assert.match(commandDenial(command) || '', /不加引號的 heredoc/, command);
    }
  });

  test('quoted heredocs, unquoted ones without a backtick and here-strings pass (#1388)', () => {
    for (const command of [
      "cat > c.md <<'EOF'\n- `name` and $(not run)\nEOF\ngh issue comment 1 --body-file c.md",
      'cat > c.md <<"EOF"\n- `name`\nEOF',
      'cat > c.md <<\\EOF\n- `name`\nEOF',
      "cat > c.md <<E'OF'\n- `name`\nEOF",
      "cat <<-'EOF'\n\t`name`\n\tEOF",
      'T=$(date)\ncat > c.md <<EOF\n回報：${T} $(git rev-parse HEAD) $USER\nEOF',
      'cat <<EOF\nan escaped \\`name\\` stays literal\nEOF',
      'grep -c x <<< "`date` is the shell\'s, not a heredoc body"',
      'cat <<<"plain"\necho done',
      "cat > doc.md <<'EOF'\nwrite cat <<EOF here\n`x`\nEOF\nEOF",
      "cat <<'A' <<B\n`a`\nA\nplain $b\nB",
      'echo $((1 << 3))',
      'git log --oneline -5',
      'cat <<EOF\nno backticks\nEOF\necho `date`',
    ]) {
      assert.equal(commandDenial(command), null, command);
    }
  });

  test('tools/ops scripts the way agents call them pass (#1388)', () => {
    for (const command of [
      "cat > /Users/me/t1/c.md <<'EOF'\n回報：開工\n\n- branch：`task/1-x`\nEOF\nbash tools/ops/comment.sh 1 --body-file /Users/me/t1/c.md",
      'bash tools/ops/patrol.sh',
      'bash tools/ops/dispatch.sh 1388 heredoc-guard --task-file /Users/me/t1388/task/task.md',
      "gh pr create --title x --body-file - <<'EOF'\n## 做了什麼\n- `agent_guard.cjs`\nEOF",
    ]) {
      assert.equal(commandDenial(command), null, command);
    }
  });

  test('PowerShell is not read as bash heredocs; the hook process blocks through Bash and Monitor (#1388)', () => {
    assert.equal(commandDenial('Write-Output @"\n<<EOF\n`n\n"@', 'powershell'), null);
    const command = 'cat > /tmp/c.md <<EOF\nuse `name`\nEOF';
    for (const tool_name of ['Bash', 'Monitor']) {
      const result = hook({ tool_name, tool_input: { command } });
      assert.equal(result.code, 2, tool_name);
      assert.match(result.stderr, /不加引號的 heredoc/, tool_name);
    }
    assert.equal(hook(bash("cat > /tmp/c.md <<'EOF'\nuse `name`\nEOF")).code, 0);
  });

  test('a long command finishes fast (#1388)', () => {
    const t0 = Date.now();
    assert.equal(commandDenial('cat <<EOF\n' + 'line of text\n'.repeat(300000) + 'EOF', 'bash', []), null);
    assert.ok(Date.now() - t0 < 3000, `${Date.now() - t0} ms`);
  });

  // PR #1390 review suggestions 1-5 (#1499).
  test('the allow list does not apply to the heredoc rule (PR #1390 review 1)', () => {
    const command = 'cat > c.md <<EOF\nuse `name`\nEOF';
    assert.match(commandDenial(command, 'bash', [/.*/]) || '', /不加引號的 heredoc/);
  });

  test('a << that is no heredoc is read as one; the message says to move it to a call of its own (PR #1390 review 2)', () => {
    for (const [command, op] of [
      ["echo $((1<<3))\ncat > c.md <<'EOF'\n`x`\nEOF\n3", '<<3'],
      ["git log --format='%h <<%an>>' -1\ncat > c.md <<'EOF'\n`x`\nEOF", '<<%an'],
      ["grep -n '<<EOF' f\ncat > c.md <<'EOF'\n`x`\nEOF", '<<EOF'],
    ]) {
      const reason = commandDenial(command) || '';
      assert.ok(reason.startsWith(`擋下 ${op}（`), `${command}: ${reason}`);
      assert.match(reason, /這個 << 不是 heredoc 時（字串、註解、位移），拆到另一次呼叫/, command);
    }
  });

  test('not caught: a quoted operator in a comment or a string makes the next heredoc its body (PR #1390 review 3)', () => {
    // Documented in GUARDRAILS as a gap; this pins it so that a fix updates the doc too.
    for (const command of ["# use <<'EOF'\ncat > c.md <<EOF\n`x`\nEOF\nEOF", "echo \"<<'EOF'\"\ncat > c.md <<EOF\n`x`\nEOF\nEOF"]) {
      assert.equal(commandDenial(command), null, command);
    }
  });

  test('a 4.9 MB heredoc of short lines is read in one pass (PR #1390 review 4)', () => {
    const t0 = Date.now();
    const body = 'ab\n'.repeat(Math.floor(4.9e6 / 3));
    assert.equal(commandDenial('cat <<EOF\n' + body + 'EOF', 'bash', []), null);
    assert.match(commandDenial('cat <<EOF\n' + body + '`x`\nEOF', 'bash', []) || '', /本文「`x`」/);
    assert.ok(Date.now() - t0 < 3000, `${Date.now() - t0} ms`);
  });

  test('the body line in the message is cut to 120 characters (PR #1390 review 5)', () => {
    const line = '`x` ' + '長'.repeat(300);
    const reason = commandDenial(`cat <<EOF\n${line}\nEOF`);
    assert.ok(reason.includes(`本文「${Array.from(line).slice(0, 120).join('')}…」`), reason);
    assert.ok(!reason.includes(line));
    assert.match(commandDenial('cat <<EOF\nshort `x`\nEOF'), /本文「short `x`」/);
  });
});

describe('path forms', () => {
  test('C:\\, C:/ and /c/ are the same file on Windows', () => {
    for (const form of ['C:\\Users\\me\\repo\\a.md', 'C:/Users/me/repo/a.md', '/c/Users/me/repo/a.md', 'c:\\Users\\me\\repo\\a.md']) {
      assert.equal(normalizeTarget(form, 'win32'), 'C:/Users/me/repo/a.md', form);
    }
    assert.equal(normalizeTarget('/cygdrive/c/x', 'win32'), 'C:/x');
    assert.equal(normalizeTarget('/c', 'win32'), 'C:');
  });

  test('POSIX paths stay as given elsewhere', () => {
    assert.equal(normalizeTarget('/c/Users/me/a.md', 'linux'), '/c/Users/me/a.md');
  });
});

describe('hook process', () => {
  let tmp;
  let master;
  let task;
  let detached;
  const env = process.env;
  const git = (cwd, ...args) => {
    const result = spawnSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@t', ...args], { cwd, env, encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
  };

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-')));
    master = path.join(tmp, 'master');
    task = path.join(tmp, 'task');
    detached = path.join(tmp, 'detached');
    for (const dir of [master, task, detached]) {
      fs.mkdirSync(dir);
      git(dir, 'init', '-q', '-b', 'master');
    }
    git(task, 'checkout', '-q', '-b', 'task/1-x');
    git(detached, 'commit', '-q', '--allow-empty', '-m', 'x');
    git(detached, 'checkout', '-q', '--detach');
    fs.writeFileSync(path.join(master, 'README.md'), 'x\n');
  });

  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  const write = (file) => ({ tool_name: 'Write', tool_input: { file_path: file, content: 'x' } });
  const edit = (file) => ({ tool_name: 'Edit', tool_input: { file_path: file, old_string: 'x', new_string: 'y' } });

  test('Write or Edit into a master checkout exits 2 with the reason', () => {
    for (const input of [
      write(path.join(master, 'README.md')),
      edit(path.join(master, 'README.md')),
      write(path.join(master, 'not', 'yet', 'there.md')),
      write(path.join(master, '.git', 'config')),
    ]) {
      const result = hook(input, env);
      assert.equal(result.code, 2, input.tool_input.file_path);
      assert.match(result.stderr, /在 worktree 改檔/);
    }
  });

  test('every path form of a master checkout is blocked on Windows', { skip: process.platform !== 'win32' }, () => {
    const forward = master.replace(/\\/g, '/');
    const gitBash = forward.replace(/^([A-Za-z]):/, (_, d) => `/${d.toLowerCase()}`);
    for (const form of [master, forward, gitBash]) {
      assert.equal(hook(write(`${form}${form === master ? '\\' : '/'}a.md`), env).code, 2, form);
    }
  });

  test('Write elsewhere exits 0', () => {
    for (const file of [
      path.join(task, 'a.md'),
      path.join(task, 'new', 'dir', 'a.md'),
      path.join(detached, 'a.md'),
      path.join(tmp, 'plain', 'a.md'),
    ]) {
      const result = hook(write(file), env);
      assert.equal(result.code, 0, `${file}: ${result.stderr}`);
    }
  });

  test('a relative path resolves against the session cwd', () => {
    assert.equal(hook({ ...write('README.md'), cwd: master }, env).code, 2);
    assert.equal(hook({ ...write('README.md'), cwd: task }, env).code, 0);
  });

  test('Codex apply_patch checks all paths including moves', () => {
    const check = (command, cwd = task) => denial({cwd, tool_name: 'apply_patch', tool_input: {command}});
    assert.equal(check('*** Add File: notes.md'), null);
    assert.match(check('*** Add File: notes.md', master), /在 worktree 改檔/);
    assert.ok(check('*** Update File: notes.md\n*** Move to: .env'));
    assert.ok(check('*** Delete File: .env'));
    assert.ok(check('*** Update File: .codex/auth.json'));
    assert.ok(denial({tool_name: 'Bash', tool_input: {command: 'cat ~/.codex/auth.json'}}));
    assert.throws(() => check('no targets'));
  });

  test('Bash: allowed 0, blocked 2 with the reason', () => {
    assert.equal(hook(bash('git stash push -u -m x')).code, 0);
    assert.equal(hook(bash('git stash apply 0123abc')).code, 0);
    for (const command of ['git stash', 'git clean -fdx', 'git stash clear']) {
      const result = hook(bash(command));
      assert.equal(result.code, 2, command);
      assert.match(result.stderr, /^agent_guard: 擋下/);
    }
    assert.equal(hook({ tool_name: 'PowerShell', tool_input: { command: 'git stash pop' } }).code, 2);
  });

  test('other tools pass and broken input blocks the call', () => {
    assert.equal(hook({ tool_name: 'Read', tool_input: { file_path: path.join(master, 'README.md') } }, env).code, 0);
    const broken = hook('not json');
    assert.equal(broken.code, 2);
    assert.match(broken.stderr, /hook error, call blocked/);
  });

  test('.claude/settings.json runs this script for every matched tool', { skip: process.platform === 'win32' && 'Git Bash vs WSL bash on PATH; checked by hand' }, () => {
    const settings = JSON.parse(fs.readFileSync(path.join(ROOT, '.claude', 'settings.json'), 'utf8'));
    const [entry] = settings.hooks.PreToolUse;
    assert.deepEqual(entry.matcher.split('|').sort(), [...MATCHED_TOOLS, 'mcp__codebase-memory-mcp__.*'].sort());
    const [{ command }] = entry.hooks;
    const run = (input) =>
      spawnSync('bash', ['-c', command], { input: JSON.stringify(input), env: { ...env, CLAUDE_PROJECT_DIR: ROOT }, encoding: 'utf8' });
    assert.equal(run(bash('git stash clear')).status, 2);
    assert.equal(run(bash('git status')).status, 0);
    assert.equal(run(write(path.join(master, 'README.md'))).status, 2);
  });
});

// The memory directory (#705): a sandbox home holds the real one, ~/.claude/projects/<slug>/memory,
// and a sandbox CLAUDE_CONFIG_DIR links to it the way the Orca profile does (a junction on
// Windows, a symlink elsewhere). No test touches the real memory directory or profile.
describe('memory directory rules', () => {
  let tmp;
  let task;
  let master;
  let real;
  let linked;
  let env;
  const git = (cwd, ...args) => {
    const result = spawnSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@t', ...args], { cwd, encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim();
  };
  const slugOf = (repo) => {
    const common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir');
    return normalizeTarget(path.dirname(common)).replace(/\\/g, '/').replace(/[^A-Za-z0-9]/g, '-');
  };
  const write = (file) => ({ tool_name: 'Write', tool_input: { file_path: file, content: 'x' } });
  const edit = (file) => ({ tool_name: 'Edit', tool_input: { file_path: file, old_string: 'x', new_string: 'y' } });
  const notebook = (file) => ({ tool_name: 'NotebookEdit', tool_input: { notebook_path: file, new_source: 'x' } });
  const from = (projectDir) => ({ ...env, CLAUDE_PROJECT_DIR: projectDir });

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-memory-')));
    task = path.join(tmp, 'repo');
    fs.mkdirSync(task);
    git(task, 'init', '-q', '-b', 'master');
    git(task, 'commit', '-q', '--allow-empty', '-m', 'x');
    // The management checkout stays on master; the engineer's worktree is on task/*.
    master = task;
    const worktree = path.join(tmp, 'wt');
    git(task, 'worktree', 'add', '-q', '-b', 'task/705-x', worktree);
    task = worktree;
    const slug = slugOf(master);
    assert.equal(slugOf(task), slug);
    const home = path.join(tmp, 'home');
    real = path.join(home, '.claude', 'projects', slug, 'memory');
    fs.mkdirSync(real, { recursive: true });
    fs.writeFileSync(path.join(real, 'MEMORY.md'), 'x\n');
    const config = path.join(tmp, 'profile', 'home');
    fs.mkdirSync(path.join(config, 'projects', slug), { recursive: true });
    linked = path.join(config, 'projects', slug, 'memory');
    fs.symlinkSync(real, linked, process.platform === 'win32' ? 'junction' : 'dir');
    env = Object.fromEntries(
      Object.entries(process.env).filter(([k]) => !/^(?:CLAUDE_CONFIG_DIR|CLAUDE_PROJECT_DIR|STOCK_MEMORY_DIR)$/.test(k)),
    );
    Object.assign(env, { HOME: home, USERPROFILE: home, CLAUDE_CONFIG_DIR: config });
  });

  after(() => {
    fs.rmSync(linked, { recursive: false, force: true });
    fs.rmSync(tmp, { recursive: true, force: true });
  });

  test('an engineer session (task/*) writing the real location is blocked', () => {
    for (const input of [
      write(path.join(real, 'MEMORY.md')),
      edit(path.join(real, 'MEMORY.md')),
      write(path.join(real, 'new-memory.md')),
      notebook(path.join(real, 'x.ipynb')),
    ]) {
      const result = hook(input, from(task));
      assert.equal(result.code, 2, JSON.stringify(input));
      assert.match(result.stderr, /記憶只由統籌與使用者改/);
      assert.match(result.stderr, /會過期的記憶/);
    }
  });

  test('an engineer session writing through the profile link is blocked', () => {
    for (const input of [write(path.join(linked, 'MEMORY.md')), edit(path.join(linked, 'new.md'))]) {
      const result = hook(input, from(task));
      assert.equal(result.code, 2, JSON.stringify(input));
      assert.match(result.stderr, /記憶只由統籌與使用者改/);
    }
  });

  test('STOCK_MEMORY_DIR names a memory directory too', () => {
    const other = path.join(tmp, 'other-memory');
    fs.mkdirSync(other, { recursive: true });
    assert.equal(hook(write(path.join(other, 'a.md')), from(task)).code, 0);
    assert.equal(hook(write(path.join(other, 'a.md')), { ...from(task), STOCK_MEMORY_DIR: other }).code, 2);
  });

  test('the management checkout (master) writes the memory directory', () => {
    for (const input of [write(path.join(real, 'MEMORY.md')), edit(path.join(linked, 'MEMORY.md'))]) {
      const result = hook(input, from(master));
      assert.equal(result.code, 0, result.stderr);
    }
  });

  test('other paths are not affected', () => {
    const sibling = path.join(path.dirname(real), 'memory-old', 'a.md');
    for (const file of [
      path.join(task, 'a.md'),
      sibling,
      path.join(path.dirname(path.dirname(real)), 'C--other-project', 'memory', 'a.md'),
      path.join(tmp, 'a.md'),
    ]) {
      const result = hook(write(file), from(task));
      assert.equal(result.code, 0, `${file}: ${result.stderr}`);
    }
    // Reading memories stays allowed.
    assert.equal(hook({ tool_name: 'Read', tool_input: { file_path: path.join(real, 'MEMORY.md') } }, from(task)).code, 0);
  });

  // Bash and PowerShell (#873): #861 `sed -i`, #864 and #866 `echo >> …/memory/MEMORY.md`.
  const ps = (command) => ({ tool_name: 'PowerShell', tool_input: { command } });
  const forward = (dir) => normalizeTarget(dir).replace(/\\/g, '/');
  const backslash = (dir) => forward(dir).replace(/\//g, '\\');
  const commands = (dir) => {
    const f = `${forward(dir)}/MEMORY.md`;
    const b = `${backslash(dir)}\\MEMORY.md`;
    return [
      bash(`echo '- x' >> ${f}`),
      bash(`sed -i 's/a/b/' "${f}"`),
      bash(`printf 'x\\n' | tee -a '${f}'`),
      bash(`cp /tmp/x.md ${path.posix.dirname(f)}/new.md`),
      ps(`Add-Content -Path '${b}' -Value 'x'`),
      ps(`Set-Content -LiteralPath "${b}" -Value x -Encoding utf8`),
      bash(`echo x >> "${b}"`),
    ];
  };

  test('an engineer session (task/*) naming a memory directory in Bash or PowerShell is blocked', () => {
    for (const dir of [real, linked]) {
      for (const input of commands(dir)) {
        const result = hook(input, from(task));
        assert.equal(result.code, 2, `${input.tool_input.command}: ${result.stderr}`);
        assert.match(result.stderr, /記憶只由統籌與使用者改/);
        assert.match(result.stderr, /會過期的記憶/);
      }
    }
  });

  test('~, $HOME, $env:USERPROFILE, $CLAUDE_CONFIG_DIR, upper case and a slug glob name it too', () => {
    const slug = path.basename(path.dirname(real));
    for (const input of [
      bash(`echo x >> ~/.claude/projects/${slug}/memory/MEMORY.md`),
      bash(`sed -i 's/a/b/' "$HOME/.claude/projects/${slug}/memory/a.md"`),
      bash(`tee -a \${HOME}/.claude/projects/${slug}/memory/a.md < x`),
      bash(`cp x "$CLAUDE_CONFIG_DIR/projects/${slug}/memory/"`),
      bash(`echo x >> ~/.claude/projects/*/memory/MEMORY.md`),
      bash(`echo x >> ${forward(real).toUpperCase()}/MEMORY.md`),
      // Git Bash's /c/… for C:/… (Windows paths only).
      ...(/^[A-Za-z]:\//.test(forward(real))
        ? [bash(`sed -i 's/a/b/' /${forward(real)[0].toLowerCase()}${forward(real).slice(2)}/MEMORY.md`)]
        : []),
      ps(`Add-Content "$env:USERPROFILE\\.claude\\projects\\${slug}\\memory\\MEMORY.md" x`),
      ps(`Set-Content -Path $env:CLAUDE_CONFIG_DIR\\projects\\${slug}\\memory\\a.md -Value x`),
    ]) {
      const result = hook(input, from(task));
      assert.equal(result.code, 2, `${input.tool_input.command}: ${result.stderr}`);
      assert.match(result.stderr, /記憶只由統籌與使用者改/);
    }
    const other = path.join(tmp, 'other-memory');
    const named = bash(`echo x >> ${forward(other)}/a.md`);
    assert.equal(hook(named, from(task)).code, 0);
    assert.equal(hook(named, { ...from(task), STOCK_MEMORY_DIR: other }).code, 2);
    assert.equal(hook(bash('echo x >> $STOCK_MEMORY_DIR/a.md'), { ...from(task), STOCK_MEMORY_DIR: other }).code, 2);
  });

  test('the same commands in the management checkout (master) are allowed', () => {
    for (const dir of [real, linked]) {
      for (const input of commands(dir)) {
        const result = hook(input, from(master));
        assert.equal(result.code, 0, `${input.tool_input.command}: ${result.stderr}`);
      }
    }
  });

  test('commands that name no memory directory are not affected', () => {
    const sibling = forward(path.join(path.dirname(real), 'memory-old'));
    for (const input of [
      bash(`echo x >> ${forward(task)}/a.md`),
      bash(`sed -i 's/a/b/' ${sibling}/a.md`),
      bash(`cp a.md ${forward(path.join(path.dirname(path.dirname(real)), 'C--other-project', 'memory'))}/a.md`),
      bash('grep -n memory docs/COORDINATOR.md'),
      ps(`Add-Content -Path '${backslash(tmp)}\\memory.md' -Value x`),
      ps("Set-Content -Path .\\MEMORY.md -Value x"),
    ]) {
      const result = hook(input, from(task));
      assert.equal(result.code, 0, `${input.tool_input.command}: ${result.stderr}`);
    }
  });
});

// .env files: every fixture is a fake file in a temporary directory; no test opens a real .env.
describe('.env rules', () => {
  const NAMED = ['.env', 'frontend/.env.local', 'C:/Users/YiCheng/stock-lab-release/.env'];
  const EXAMPLES = ['.env.example', 'frontend/.env.local.example', 'C:/Users/YiCheng/stock-lab-release/.env.example'];
  let tmp;
  let plain; // not a repository: .env, .env.example and sub/.env.local
  let repo; // a repository whose .gitignore leaves out .env
  let clean; // only .env.example
  const fake = (file) => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, 'FAKE_TOKEN=not-a-real-token\n');
  };

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-env-')));
    plain = path.join(tmp, 'plain');
    repo = path.join(tmp, 'repo');
    clean = path.join(tmp, 'clean');
    for (const file of ['.env', '.env.example', path.join('sub', '.env.local')]) fake(path.join(plain, file));
    fake(path.join(repo, '.env'));
    fs.writeFileSync(path.join(repo, '.gitignore'), '.env\n.env.*\n!.env.example\n');
    assert.equal(spawnSync('git', ['init', '-q', repo]).status, 0);
    fake(path.join(clean, '.env.example'));
    fs.writeFileSync(path.join(clean, 'a.py'), 'x = 1\n');
  });

  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  const blocked = (input) => {
    const reason = denial(input);
    assert.ok(reason, JSON.stringify(input));
    assert.match(reason, /\.env/);
  };
  const allowed = (input) => assert.equal(denial(input), null, JSON.stringify(input));
  const unix = (dir) => dir.replace(/\\/g, '/'); // bash takes a backslash as an escape

  test('Read, Edit, Write and NotebookEdit block a .env file and pass .env.example', () => {
    const forms = [...NAMED, 'C:\\Users\\YiCheng\\stock-lab-release\\.env', '/c/Users/YiCheng/stock-lab-release/.env', '.env.production', '.ENV'];
    for (const file of forms) {
      blocked({ tool_name: 'Read', tool_input: { file_path: file }, cwd: clean });
      blocked({ tool_name: 'Edit', tool_input: { file_path: file, old_string: 'a', new_string: 'b' }, cwd: clean });
      blocked({ tool_name: 'Write', tool_input: { file_path: file, content: 'x' }, cwd: clean });
      blocked({ tool_name: 'NotebookEdit', tool_input: { notebook_path: file, new_source: 'x' }, cwd: clean });
    }
    for (const file of [...EXAMPLES, 'process.env.ts', '.envrc', 'docs/env.md']) {
      allowed({ tool_name: 'Read', tool_input: { file_path: file }, cwd: clean });
      allowed({ tool_name: 'Write', tool_input: { file_path: path.join(clean, file), content: 'x' }, cwd: clean });
    }
  });

  test('Read through a link to a .env file is blocked', (t) => {
    const link = path.join(tmp, 'notes.txt');
    try {
      fs.symlinkSync(path.join(plain, '.env'), link);
    } catch {
      t.skip('no symlink permission');
      return;
    }
    blocked({ tool_name: 'Read', tool_input: { file_path: link } });
  });

  test('Grep blocks a .env path or glob and a directory whose .env it would read', () => {
    for (const file of NAMED) blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: file }, cwd: clean });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: clean, glob: '.env*' } });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain } });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: path.join(plain, 'sub') } });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN' }, cwd: plain });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain, glob: '*' } });
  });

  test('Grep passes a search that leaves every .env out', () => {
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: path.join(clean, '.env.example') } });
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: clean } });
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: repo } }); // .gitignore'd: ripgrep skips it
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain, glob: '*.py' } });
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain, glob: '!.env*' } });
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain, type: 'py' } });
  });

  test('Glob blocks a .env pattern or path', () => {
    for (const pattern of ['**/.env', '.env.*', '**/.env*', 'frontend/.env.local']) blocked({ tool_name: 'Glob', tool_input: { pattern } });
    blocked({ tool_name: 'Glob', tool_input: { pattern: '*', path: 'C:/Users/YiCheng/stock-lab-release/.env' } });
    for (const pattern of ['**/*.py', '**/.env.example', '**/*']) allowed({ tool_name: 'Glob', tool_input: { pattern } });
  });

  test('codebase-memory tools block a .env path; other MCP tools are not checked', () => {
    blocked({ tool_name: 'mcp__codebase-memory-mcp__get_code_snippet', tool_input: { qualified_name: 'frontend/.env.local' } });
    blocked({ tool_name: 'mcp__codebase-memory-mcp__search_code', tool_input: { pattern: 'TOKEN', file_pattern: '.env' } });
    allowed({ tool_name: 'mcp__codebase-memory-mcp__search_code', tool_input: { pattern: 'env_file', file_pattern: '*.yml' } });
    allowed({ tool_name: 'mcp__claude_ai_Claude_Docs__update', tool_input: { payload: 'copy .env.example to .env' } });
  });

  // One entry per way a shell reads or writes a file; {f} is each of NAMED.
  const READS = {
    cat: ['bash', 'cat {f}'],
    type: ['powershell', 'type {f}'],
    'Get-Content': ['powershell', 'Get-Content -Raw "{f}"'],
    less: ['bash', 'less {f}'],
    head: ['bash', 'head -n 5 {f}'],
    tail: ['bash', 'tail {f}'],
    grep: ['bash', 'grep TOKEN {f}'],
    rg: ['bash', 'rg -n TOKEN "{f}"'],
    'Select-String': ['powershell', "Select-String -Path '{f}' -Pattern TOKEN"],
    cp: ['bash', 'cp {f} /tmp/x'],
    'Copy-Item': ['powershell', 'Copy-Item {f} $env:TEMP\\x'],
    source: ['bash', 'source {f}'],
    'dot source': ['bash', '. {f}'],
    python: ['bash', `python -c "print(open('{f}').read())"`],
    'python heredoc': ['bash', 'python - <<EOF\nprint(open("{f}").read())\nEOF'],
    'docker cp': ['bash', 'docker cp {f} app:/app/x'],
    'input redirect': ['bash', 'wc -c < {f}'],
    'output redirect': ['bash', 'echo FAKE >> {f}'],
    rm: ['bash', 'rm -f {f}'],
  };
  for (const [method, [shell, template]] of Object.entries(READS)) {
    test(`Bash/PowerShell: ${method} of a .env path is blocked, of .env.example passes`, () => {
      for (const file of NAMED) assert.ok(commandDenial(template.replaceAll('{f}', file), shell, [], clean), `${method} ${file}`);
      for (const file of EXAMPLES) assert.equal(commandDenial(template.replaceAll('{f}', file), shell, [], clean), null, `${method} ${file}`);
    });
  }

  // #360: compose config is allowed only in the forms that print no env file value; the docker
  // commands that list a container's environment stay blocked.
  const DOCKER_ALLOWED = [
    'docker compose config -q',
    'docker compose config --quiet',
    'docker compose config --no-interpolate',
    'docker compose config --services',
    'docker compose -f docker-compose.yml -f docker-compose.dev.yml -p t360 config -q',
    'docker compose --env-file ./fake-env.txt config --services',
    'docker-compose config --no-interpolate',
    'docker.exe compose config --quiet',
    'MSYS_NO_PATHCONV=1 docker compose config -q && echo ok',
    'bash -c "docker compose config -q"',
    'docker compose convert --services',
    'docker compose config -q --format json',
    'docker compose --profile dev config --quiet',
    'docker compose ps',
    'docker compose -p t360 up -d --build',
    "docker inspect --format '{{.State.Status}}' t360-api-1",
    'docker inspect -f "{{.Config.Image}} {{json .Mounts}}" t360-api-1',
    "docker container inspect --format='{{.State.Health.Status}}' t360-api-1",
    "docker image inspect --format '{{.Id}}' python:3.12-slim",
    "docker inspect -f '{{json .HostConfig}}' t360-api-1",
    'docker network inspect t360_default',
    'docker volume inspect t360_stock-data',
    'docker compose -p t360 run --rm api python -m worker.cli status',
    'docker compose exec api python -m pytest -q',
    'docker run --rm -e STOCK_DATA_DIR=/data --env-file ./fake-env.txt alpine true',
    'git commit -m "allow docker compose config -q, block docker inspect"',
    '(docker compose config -q)',
    "out=$(docker inspect --format '{{.State.Status}}' t360-api-1)",
    // A process substitution or a PowerShell assignment without spaces, of a command that prints
    // no environment (#372).
    'diff <(docker compose config -q) <(docker compose config --services)',
    "$out=$(docker inspect --format '{{.State.Status}}' t360-api-1)",
    '$env:X=$(docker compose config -q)',
    'git commit -m "diff <(docker compose config) <(docker compose -f b.yml config) later"',
  ];
  const DOCKER_BLOCKED = [
    'docker compose config',
    'docker compose -f docker-compose.yml config',
    'docker compose config --format json',
    'docker compose config --hash "*"',
    'docker compose config -q -o out.yml',
    'docker compose config --services --output=out.yml',
    'docker compose config --services --environment',
    'docker compose config --no-interpolate --variables',
    'docker compose --unknown-option x config',
    // PR #364 review: a safe flag turned back off, given a value, or eaten as an option's value.
    'docker compose config -q --quiet=false',
    'docker compose config --no-interpolate --no-interpolate=false',
    'docker compose config --services --services=false',
    'docker compose config --quiet=true',
    'docker compose config -q --dry-run=false',
    'docker compose config --profile -q',
    'docker compose config --format -q',
    'docker compose -q config',
    'docker compose --unknown-option x -q config',
    'docker-compose config',
    'docker compose convert',
    'docker stack config -c docker-compose.yml',
    'bash -c "docker compose config"',
    "sh -lc 'STOCK_GIT_HEAD=x docker compose config'",
    'docker inspect t360-api-1',
    'docker container inspect t360-api-1',
    'docker image inspect python:3.12-slim',
    "docker inspect --format '{{.Config.Env}}' t360-api-1",
    "docker inspect --format='{{json .Config}}' t360-api-1",
    "docker inspect -f '{{json .}}' t360-api-1",
    "docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' t360-api-1",
    "docker inspect -f '{{index .Config \"Env\"}}' t360-api-1",
    "docker inspect -f '{{json .ContainerConfig}}' t360-api-1",
    'docker inspect --format "" t360-api-1',
    "docker inspect --format '{{json $}}' t360-api-1",
    "docker inspect -f '{{$}}' t360-api-1",
    "docker inspect -f '{{range $k, $v := .Config}}{{$v}}{{end}}' t360-api-1",
    'docker compose run --rm api env',
    'docker compose run --rm api /usr/bin/env',
    'docker compose exec api printenv',
    'docker exec t360-api-1 env',
    'docker container exec t360-api-1 printenv CLAUDE_CODE_OAUTH_TOKEN',
    'docker exec t360-api-1 sh -c "env | sort"',
    'docker exec t360-api-1 cat /proc/1/environ',
    `docker compose run --rm api python -c "import os; print(os.environ)"`,
    'docker run --rm --env-file ./fake-env.txt alpine env',
    // A subshell or a command substitution (PR #370 review).
    '(docker compose config)',
    'out=$(docker compose config)',
    '$(docker inspect t360-api-1)',
    'x=`docker inspect t360-api-1`',
    '(docker compose run --rm api env)',
    'echo "$(docker exec t360-api-1 printenv)"',
    // A process substitution, and a PowerShell assignment without spaces (#372, PR #370 review).
    'diff <(docker compose config) <(docker compose -f b.yml config)',
    'cat <(docker inspect t360-api-1)',
    'cat >(docker compose config)',
    'cat < <(docker compose run --rm api env)',
    '$out=$(docker compose config)',
    '$out=(docker inspect t360-api-1)',
    '$out=@(docker exec t360-api-1 printenv)',
    '$env:X=$(docker compose config)',
    '$out+=$(docker compose config)',
    `pwsh -c '$out=$(docker compose config)'`,
  ];

  for (const shell of ['bash', 'powershell']) {
    test(`${shell}: docker commands that print no environment pass (#360)`, () => {
      for (const command of DOCKER_ALLOWED) assert.equal(commandDenial(command, shell, [], clean), null, command);
    });

    test(`${shell}: docker commands that print the environment are blocked (#360)`, () => {
      for (const command of DOCKER_BLOCKED) assert.ok(commandDenial(command, shell, [], clean), command);
    });
  }

  // #341: compose down that removes named volumes, like git clean -x: blocked unless -p names a
  // test project (tools/compose/test_project.sh).
  const DOWN_BLOCKED = [
    'docker compose down -v',
    'docker compose down --volumes',
    'docker compose down --volumes=true',
    'docker compose down --rmi all -v',
    'docker compose down -t 0 -v',
    'docker compose down -vt 0',
    'docker compose down --remove-orphans --volumes --rmi local',
    'docker compose -f docker-compose.yml -f docker-compose.dev.yml down -v',
    'docker compose -p stock-lab down -v',
    'docker compose --project-name stock-lab down --volumes',
    'docker compose --project-name=stock-lab-release down -v',
    'docker compose -p task-341 -p stock-lab down -v',
    'docker compose -p stock-lab -p task-1 down -v',
    'docker compose -p task-1 --project-name=stock-lab down --volumes',
    'docker compose -p my-app down -v',
    'docker compose -p t341x down -v',
    'docker compose -p= down -v',
    'docker-compose down -v',
    'docker.exe compose down --volumes',
    'docker --context default compose down -v',
    'MSYS_NO_PATHCONV=1 docker compose down -v',
    'cd ../stock-lab-release && docker compose down -v',
    'COMPOSE_PROJECT_NAME=task-341 docker compose down -v',
    'bash -c "docker compose down -v"',
    "sh -lc 'docker compose -p stock-lab down --volumes'",
    // A subshell or a command substitution runs it all the same (PR #370 review).
    '(docker compose down -v)',
    '(docker compose -p stock-lab down --volumes)',
    'out=$(docker compose down -v)',
    '$(docker compose down -v)',
    '@(docker compose down --volumes)',
    'echo "$(docker compose down -v)"',
    'x=`docker compose down -v`',
    '(cd ../stock-lab-release && docker compose down -v)',
    // A process substitution, and a PowerShell assignment without spaces (#372, PR #370 review).
    'cat <(docker compose down -v)',
    'cat >(docker compose -p stock-lab down --volumes)',
    'cat < <(docker compose down -v)',
    '$out=$(docker compose down -v)',
    '$out=(docker compose down -v)',
    '$out=@(docker compose -p stock-lab down --volumes)',
    '$env:X=$(docker compose down -v)',
    '$out+=$(docker compose down -v)',
    `pwsh -c '$out=(docker compose down -v)'`,
  ];
  const DOWN_ALLOWED = [
    'docker compose down',
    'docker compose down --rmi all --remove-orphans',
    'docker compose -p stock-lab down',
    'docker compose -p task-341 down --volumes --rmi all',
    'docker compose -p task-341 -f docker-compose.yml -f docker-compose.dev.yml down --volumes --rmi all',
    'docker compose --project-name t341 down -v',
    'docker compose --project-name=t341-a down -v',
    'docker compose -pt341_b down -v',
    'docker compose -p deploy-smoke-341 down -v',
    'docker compose -f docker-compose.yml down -v -p task-341',
    'docker compose -p t341 up -d -V',
    'docker compose rm -v -f',
    'docker volume rm t341_stock-data',
    'git commit -m "block compose down -v of the production project"',
    '(docker compose -p task-341 down --volumes --rmi all)',
    'out=$(docker compose -p t341 down -v)',
    '(docker compose down)',
    'cat <(docker compose -p task-372 down -v)',
    'cat >(docker compose -p t372 down --volumes)',
    '$out=$(docker compose -p task-372 down -v)',
    '$out=(docker compose -p t372 down --volumes)',
    '$env:X=$(docker compose -p deploy-smoke-372 down -v)',
    '$out=$(docker compose down)',
  ];

  for (const shell of ['bash', 'powershell']) {
    test(`${shell}: compose down -v of a project not named as a test project is blocked (#341)`, () => {
      for (const command of DOWN_BLOCKED) assert.match(commandDenial(command, shell, [], clean) || '', /down -v/, command);
    });

    test(`${shell}: compose down without -v, or of a test project, passes (#341)`, () => {
      for (const command of DOWN_ALLOWED) assert.equal(commandDenial(command, shell, [], clean), null, command);
    });
  }

  // #342 decision 7: docker volume rm／prune and system prune --volumes delete named volumes too.
  const VOLUME_BLOCKED = [
    'docker volume rm stock-lab_stock-data',
    'docker volume remove stock-lab_stock-data',
    'docker volume rm -f stock-lab_stock-data',
    'docker volume rm t342_stock-data stock-lab_stock-data',
    'docker volume rm stock-data',
    'docker volume rm my-app_stock-data',
    'docker volume rm t342x_stock-data',
    'docker volume rm _t342_stock-data',
    'docker volume rm "$V"',
    'docker volume rm $(docker volume ls -q)',
    'docker volume rm',
    'docker.exe volume rm stock-lab_stock-data',
    'docker --context default volume rm stock-lab_stock-data',
    'docker volume prune',
    'docker volume prune -f',
    'docker volume prune -a -f',
    'docker volume prune --filter label=com.docker.compose.project=stock-lab',
    'docker volume prune --filter=label=com.docker.compose.project=my-app',
    'docker volume prune --filter label=foo=t342',
    'docker system prune --volumes',
    'docker system prune -a -f --volumes',
    'docker system prune --volumes=true',
    'docker system prune --volumes --filter label=com.docker.compose.project=t342',
    'bash -c "docker volume prune -f"',
    '(docker volume rm stock-lab_stock-data)',
    'out=$(docker system prune -f --volumes)',
    'MSYS_NO_PATHCONV=1 docker volume rm stock-lab_stock-data',
  ];
  const VOLUME_ALLOWED = [
    'docker volume ls',
    'docker volume ls -q --filter label=com.docker.compose.project=stock-lab',
    'docker volume inspect stock-lab_stock-data',
    'docker volume create t342_x',
    'docker volume rm t342_stock-data',
    'docker volume rm -f t342-rehearsal_stock-data task-342_stock-data',
    'docker volume rm deploy_smoke_stock-data',
    'docker volume rm t342_a_stock-data',
    'docker volume prune -f --filter label=com.docker.compose.project=t342',
    'docker volume prune --filter=label=com.docker.compose.project=task-342',
    'docker system prune',
    'docker system prune -f',
    'docker image prune -f',
    'git commit -m "block docker volume rm stock-lab_stock-data"',
  ];

  for (const shell of ['bash', 'powershell']) {
    test(`${shell}: docker volume rm／prune and system prune --volumes of production are blocked (#342)`, () => {
      for (const command of VOLUME_BLOCKED) {
        assert.match(commandDenial(command, shell, [], clean) || '', /named volume/, command);
      }
    });

    test(`${shell}: volume commands that keep production's volumes pass (#342)`, () => {
      for (const command of VOLUME_ALLOWED) assert.equal(commandDenial(command, shell, [], clean), null, command);
    });
  }

  test('a volume of the project STOCK_COMPOSE_PROJECT names is blocked (#342)', () => {
    const saved = process.env.STOCK_COMPOSE_PROJECT;
    process.env.STOCK_COMPOSE_PROJECT = 't1-prod';
    try {
      assert.ok(commandDenial('docker volume rm t1-prod_stock-data', 'bash', [], clean));
      assert.ok(commandDenial('docker volume prune --filter label=com.docker.compose.project=t1-prod', 'bash', [], clean));
      assert.equal(commandDenial('docker volume rm t1-other_stock-data', 'bash', [], clean), null);
    } finally {
      if (saved === undefined) delete process.env.STOCK_COMPOSE_PROJECT;
      else process.env.STOCK_COMPOSE_PROJECT = saved;
    }
  });

  test('the hook process blocks docker volume rm through Bash and PowerShell (#342)', () => {
    for (const tool_name of ['Bash', 'PowerShell']) {
      const result = hook({ tool_name, tool_input: { command: 'docker volume rm stock-lab_stock-data' } });
      assert.equal(result.code, 2, tool_name);
      assert.match(result.stderr, /named volume/, tool_name);
    }
    assert.equal(hook(bash('docker volume rm t342_stock-data')).code, 0);
  });

  test('compose down -v of the project STOCK_COMPOSE_PROJECT names is blocked (#341)', () => {
    const saved = process.env.STOCK_COMPOSE_PROJECT;
    process.env.STOCK_COMPOSE_PROJECT = 't1-prod';
    try {
      assert.ok(commandDenial('docker compose -p t1-prod down -v', 'bash', [], clean));
      assert.equal(commandDenial('docker compose -p t1-other down -v', 'bash', [], clean), null);
    } finally {
      if (saved === undefined) delete process.env.STOCK_COMPOSE_PROJECT;
      else process.env.STOCK_COMPOSE_PROJECT = saved;
    }
  });

  test('the hook process blocks compose down -v through Bash and PowerShell (#341)', () => {
    for (const tool_name of ['Bash', 'PowerShell']) {
      const result = hook({ tool_name, tool_input: { command: 'docker compose down -v' } });
      assert.equal(result.code, 2, tool_name);
      assert.match(result.stderr, /named volume/, tool_name);
    }
    assert.equal(hook(bash('docker compose -p task-341 down --volumes')).code, 0);
  });

  test('COMPOSE_PROJECT_NAME of the session is not read: compose down -v without -p is blocked (#341)', () => {
    // dispatch.sh starts an engineer's claude with COMPOSE_PROJECT_NAME=task-<issue>; compose
    // would use it, but -p is what the hook goes by.
    const env = { ...process.env, COMPOSE_PROJECT_NAME: 'task-341' };
    for (const command of ['docker compose down -v', 'docker compose down --volumes --rmi all']) {
      assert.equal(hook(bash(command), env).code, 2, command);
    }
    assert.equal(hook(bash('docker compose -p task-341 down -v'), env).code, 0);
  });

  test('the hook process allows compose config -q and blocks docker inspect (#360)', () => {
    assert.equal(hook(bash('docker compose config -q')).code, 0);
    const result = hook(bash('docker inspect t360-api-1'));
    assert.equal(result.code, 2);
    assert.match(result.stderr, /--format/);
  });

  test('Bash/PowerShell: a glob that expands to a .env file is blocked', () => {
    assert.ok(commandDenial('cat .*', 'bash', [], plain));
    assert.ok(commandDenial('cat .e?v', 'bash', [], plain));
    assert.ok(commandDenial(`cat ${unix(plain)}/.[e]*`, 'bash', [], clean));
    assert.ok(commandDenial('Get-Content *', 'powershell', [], plain));
    assert.ok(commandDenial('ls -a .* | xargs cat', 'bash', [], plain));
    assert.equal(commandDenial('cat *', 'bash', [], plain), null, 'bash * skips dot files');
    assert.equal(commandDenial('cat .*', 'bash', [], clean), null, 'nothing to expand to');
    assert.equal(commandDenial('ls -a .*', 'bash', [], plain), null, 'names only');
  });

  test('Bash/PowerShell: a recursive read of a directory holding a .env file is blocked', () => {
    for (const [shell, command] of [
      ['bash', `grep -rn TOKEN ${unix(plain)}`],
      ['bash', `grep -R TOKEN "${unix(path.join(plain, 'sub'))}"`],
      ['bash', 'grep -rn TOKEN .'],
      ['bash', `cd ${unix(plain)} && grep -r TOKEN`],
      ['bash', `rg --hidden TOKEN ${unix(plain)}`],
      ['bash', `rg -uu TOKEN ${unix(plain)}`],
      ['bash', `cp -r ${unix(plain)} /tmp/copy`],
      ['bash', `tar czf x.tgz ${unix(plain)}`],
      ['bash', `find ${unix(plain)} -type f | xargs cat`],
      ['powershell', `Get-ChildItem -Recurse ${plain} | Select-String TOKEN`],
      ['powershell', `Copy-Item -Recurse ${plain} C:\\x`],
      ['powershell', `findstr /s TOKEN ${plain}\\*`],
    ]) {
      assert.ok(commandDenial(command, shell, [], plain), command);
    }
    assert.ok(commandDenial('cd "$SOMEWHERE" && grep -rn TOKEN .', 'bash', [], clean), 'unknown directory');
    for (const [shell, command] of [
      ['bash', `grep -rn TOKEN ${unix(clean)}`],
      ['bash', `rg TOKEN ${unix(plain)}`], // ripgrep skips hidden files
      ['bash', `cp -r ${unix(clean)} /tmp/copy`],
      ['bash', `ls -R ${unix(plain)}`],
      ['powershell', `Get-ChildItem -Recurse ${plain}`],
      ['bash', `cd ${unix(clean)} && grep -rn TOKEN .`],
    ]) {
      assert.equal(commandDenial(command, shell, [], plain), null, command);
    }
  });

  test('Bash/PowerShell: commands that only look like .env pass', () => {
    for (const [shell, command] of [
      ['bash', 'node -e "console.log(process.env.HOME)"'],
      ['powershell', 'Write-Output $env:PATH'],
      ['bash', 'cat .envrc'],
      ['bash', 'cp .env.example /tmp/x'],
      ['bash', "cat > note.md <<'EOF'\ncopy .env.example to .env\nEOF"],
      ['bash', 'git status'],
    ]) {
      assert.equal(commandDenial(command, shell, [], clean), null, command);
    }
  });

  test('the hook process exits 2 on Read and cat of a fake .env file', () => {
    const file = path.join(plain, '.env');
    for (const input of [
      { tool_name: 'Read', tool_input: { file_path: file } },
      { tool_name: 'Bash', tool_input: { command: `cat "${file}"` } },
      { tool_name: 'PowerShell', tool_input: { command: `Get-Content '${file}'` } },
      { tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain } },
    ]) {
      const result = hook(input);
      assert.equal(result.code, 2, input.tool_name);
      assert.match(result.stderr, /^agent_guard: .*\.env/);
      assert.doesNotMatch(result.stderr, /not-a-real-token/);
    }
    assert.equal(hook({ tool_name: 'Read', tool_input: { file_path: path.join(plain, '.env.example') } }).code, 0);
  });

  test('a hook error or malformed input blocks the call', () => {
    for (const [label, input] of [
      ['glob that is no valid regex', { tool_name: 'Bash', tool_input: { command: 'cat .[z-a] .e?v' }, cwd: plain }],
      ['Grep glob that is no valid regex', { tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: plain, glob: '![z-a]' } }],
      ['Grep path of the wrong type', { tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: 42 } }],
      ['stdin that is not JSON', 'not json'],
      ['tool_input that is not an object', { tool_name: 'Read', tool_input: 'x' }],
      ['Read file_path of the wrong type', { tool_name: 'Read', tool_input: { file_path: 42 } }],
      ['JSON null', 'null'],
      ['JSON array', '[]'],
      ['tool_input that is an array', { tool_name: 'Read', tool_input: [] }],
      ['tool_name that is not a string', { tool_name: 5, tool_input: {} }],
      ['cwd that is not a string', { tool_name: 'Read', tool_input: { file_path: 'a.md' }, cwd: 5 }],
    ]) {
      const result = hook(input);
      assert.equal(result.code, 2, label);
      assert.doesNotMatch(result.stderr, /not-a-real-token/, label);
    }
    assert.ok(commandDenial('cat .[z-a] .e?v', 'bash', [], plain));
    assert.ok(commandDenial('cat .[z-a]', 'bash', [], plain), 'a glob that does not compile counts as a match');
  });

  test('Monitor runs its command through the Bash rules', () => {
    blocked({ tool_name: 'Monitor', tool_input: { command: 'tail -f frontend/.env.local', description: 'x', timeout_ms: 1000 } });
    blocked({ tool_name: 'Monitor', tool_input: { command: 'grep -r TOKEN .', description: 'x', timeout_ms: 1000 }, cwd: plain });
    assert.match(denial({ tool_name: 'Monitor', tool_input: { command: 'git stash', description: 'x', timeout_ms: 1000 } }), /裸 git stash/);
    allowed({ tool_name: 'Monitor', tool_input: { command: 'tail -f run.log', description: '.env check', timeout_ms: 1000 }, cwd: clean });
    allowed({ tool_name: 'Monitor', tool_input: { ws: { url: 'wss://example.com/x' }, description: 'x', timeout_ms: 1000 } });
  });

  test('Artifact, ArtifactData and DesignSync block an upload of a .env file', () => {
    const url = 'https://claude.ai/artifact/x';
    blocked({ tool_name: 'Artifact', tool_input: { url, asset: true, file_path: 'C:/Users/YiCheng/stock-lab-release/.env' } });
    blocked({ tool_name: 'Artifact', tool_input: { url, asset: true, file_paths: ['a.png', '.env'] } });
    blocked({ tool_name: 'Artifact', tool_input: { file_path: 'page.html', files: { 'notes.txt': 'frontend/.env.local' } } });
    blocked({ tool_name: 'Artifact', tool_input: { file_path: 'page.html', files: { 'notes.txt': { from: '.env.production' } } } });
    blocked({ tool_name: 'ArtifactData', tool_input: { url, action: 'set', collection: 'c', doc_id: 'd', file_path: '.env' } });
    blocked({ tool_name: 'DesignSync', tool_input: { method: 'write_files', files: [{ path: 'a', localPath: '.env' }] } });
    allowed({ tool_name: 'Artifact', tool_input: { file_path: 'page.html', files: { 'a.js': 'a.js' }, description: 'x' } });
    allowed({ tool_name: 'ArtifactData', tool_input: { url, action: 'get', collection: 'c', doc_id: 'd' } });
  });

  // Aliases of plain/.env: its 8.3 short name (Windows) and a link (where links can be made).
  test('uploads through a short name or a link to a .env file are blocked', (t) => {
    const aliases = [];
    const short = shortName(path.join(plain, '.env'));
    if (short) aliases.push(short);
    const link = path.join(tmp, 'upload-link.txt');
    try {
      fs.symlinkSync(path.join(plain, '.env'), link);
      aliases.push(link);
    } catch {
      // no symlink permission (Windows without developer mode)
    }
    if (!aliases.length) {
      t.skip('neither 8.3 names nor symlinks here');
      return;
    }
    const url = 'https://claude.ai/artifact/x';
    for (const alias of aliases) {
      const name = path.basename(alias);
      blocked({ tool_name: 'Artifact', tool_input: { url, asset: true, file_path: alias } });
      blocked({ tool_name: 'Artifact', tool_input: { file_path: 'page.html', root: path.dirname(alias), files: { 'n.txt': name } } });
      blocked({ tool_name: 'ArtifactData', tool_input: { url, action: 'set', collection: 'c', doc_id: 'd', file_path: name }, cwd: path.dirname(alias) });
      blocked({ tool_name: 'DesignSync', tool_input: { method: 'write_files', localDir: path.dirname(alias), files: [{ path: 'a', localPath: name }] } });
    }
    allowed({ tool_name: 'Artifact', tool_input: { url, asset: true, file_path: path.join(clean, 'a.py') } });
  });

  // The 8.3 short name of `file` (Windows), or null when the volume has none.
  const shortName = (file) => {
    if (process.platform !== 'win32') return null;
    const result = spawnSync('cmd.exe', ['/d', '/s', '/c', `"for %I in ("${file}") do @echo %~sI"`], {
      encoding: 'utf8',
      windowsVerbatimArguments: true,
    });
    const short = result.stdout.trim();
    return result.status === 0 && short && path.basename(short) !== path.basename(file) ? short : null;
  };

  test('a short 8.3 name of a .env file is blocked', { skip: process.platform !== 'win32' && 'Windows only' }, (t) => {
    const short = shortName(path.join(plain, '.env'));
    if (!short) {
      t.skip('8.3 names are off on this volume');
      return;
    }
    blocked({ tool_name: 'Read', tool_input: { file_path: short } });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: short } });
    assert.ok(commandDenial(`cat ${path.basename(short)}`, 'bash', [], plain), short);
  });

  test('git grep over untracked files and find -exec are recursive reads', () => {
    assert.ok(commandDenial('git grep --no-index TOKEN', 'bash', [], repo));
    assert.ok(commandDenial(`git -C ${unix(repo)} grep --untracked TOKEN`, 'bash', [], clean));
    assert.ok(commandDenial('find . -type f -exec cat {} +', 'bash', [], plain));
    assert.ok(commandDenial('find . -name "*.txt" -execdir grep TOKEN {} ;', 'bash', [], plain));
    assert.equal(commandDenial('git grep TOKEN', 'bash', [], repo), null, 'tracked files only');
    assert.equal(commandDenial('find . -type f -exec cat {} +', 'bash', [], clean), null);
    assert.equal(commandDenial('git diff --no-index a.txt b.txt', 'bash', [], repo), null, 'not git grep');
  });

  test('fd -x/-X/--exec are recursive reads', () => {
    for (const command of ['fd -H -x cat', 'fd -HX cat', 'fd --exec cat', 'fd -t f --exec-batch grep TOKEN']) {
      assert.ok(commandDenial(command, 'bash', [], plain), command);
    }
    assert.equal(commandDenial('fd -H -x cat', 'bash', [], clean), null);
    assert.equal(commandDenial('fd -e py', 'bash', [], plain), null, 'names only');
  });

  test('a Grep walk that cannot finish blocks; node_modules counts unless git ignores it', () => {
    const deep = path.join(tmp, 'deep');
    fs.mkdirSync(path.join(deep, ...Array.from({ length: 14 }, (_, i) => `d${i}`)), { recursive: true });
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: deep } });
    const modules = path.join(tmp, 'modules');
    fake(path.join(modules, 'node_modules', 'pkg', '.env'));
    blocked({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: modules } });
    for (let i = 0; i < 6; i += 1) fs.writeFileSync(path.join(clean, `f${i}.txt`), 'x\n');
    assert.equal(envFilesUnder(clean, undefined, 5), 'too large', 'past the entry limit');
    assert.deepEqual(envFilesUnder(clean, undefined, 50), [], 'under the entry limit');
    fake(path.join(repo, 'node_modules', 'pkg', '.env'));
    fs.appendFileSync(path.join(repo, '.gitignore'), 'node_modules/\n');
    allowed({ tool_name: 'Grep', tool_input: { pattern: 'TOKEN', path: repo } });
  });

  test('powershell -EncodedCommand is blocked', () => {
    for (const [shell, command] of [
      ['powershell', 'powershell -enc SQBFAFgA'],
      ['bash', 'pwsh -NoProfile -EncodedCommand SQBFAFgA'],
      ['bash', 'powershell.exe -e SQBFAFgA'],
      ['powershell', 'pwsh -ec SQBFAFgA'],
      ['powershell', 'powershell /enc SQBFAFgA'],
      ['bash', 'pwsh --EncodedCommand SQBFAFgA'],
      ['powershell', "Start-Process powershell -ArgumentList '-enc SQBFAFgA'"],
    ]) {
      assert.ok(commandDenial(command, shell, [], clean), command);
    }
    assert.equal(commandDenial('powershell -NoProfile -ExecutionPolicy Bypass -File x.ps1', 'bash', [], clean), null);
  });

  // Claude Code runs a call whose hook timed out, so the checks must finish well inside it.
  test('long commands finish fast: no quadratic scan, and the size caps block', () => {
    const start = Date.now();
    segments(`echo ${'a#'.repeat(100000)}`);
    assert.ok(Date.now() - start < 1500, `segments of 200k a#: ${Date.now() - start} ms`);
    for (const command of [`echo ${'a#'.repeat(100000)}`, 'true; '.repeat(100000), `echo ${'x'.repeat(6000000)}`]) {
      const t0 = Date.now();
      assert.match(commandDenial(command, 'bash', [], clean), /命令太長/);
      assert.ok(Date.now() - t0 < 3000, `${command.length} chars: ${Date.now() - t0} ms`);
    }
    const heredoc = "cat > a.txt <<'EOF'\n" + 'line of text\n'.repeat(80000) + 'EOF';
    assert.equal(commandDenial(heredoc, 'bash', [], clean), null, 'a long heredoc body is not checked word by word');
    const huge = "cat > a.txt <<'EOF'\n" + 'l\n'.repeat(3000000) + 'EOF';
    assert.match(commandDenial(huge, 'bash', [], clean), /命令太長/, 'past 5 MB with the heredoc body');
  });

  test('.claude/settings.json routes every file-reading tool to this script', () => {
    const settings = JSON.parse(fs.readFileSync(path.join(ROOT, '.claude', 'settings.json'), 'utf8'));
    const [{ timeout }] = settings.hooks.PreToolUse[0].hooks;
    assert.ok(Number.isFinite(timeout) && timeout >= 30, `explicit hook timeout: ${timeout}`);
    const matcher = new RegExp(`^(?:${settings.hooks.PreToolUse[0].matcher})$`);
    for (const tool of [...MATCHED_TOOLS, 'mcp__codebase-memory-mcp__search_code', 'mcp__codebase-memory-mcp__get_code_snippet']) {
      assert.ok(matcher.test(tool), tool);
    }
  });
});

// --- compose project (#976): compose that creates resources runs in a test project ----------
// PR #895 (`-p t-evaltiming`) and PR #975 (`-p flaky-notify`) left volumes that sweep.sh never
// removes and docker volume rm refuses.
describe('compose project rule', () => {
  let tmp;
  let management; // a directory named like the management checkout: compose's project would be stock-lab
  before(() => {
    tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-guard-976-'));
    management = path.join(tmp, 'stock-lab');
    fs.mkdirSync(management);
  });
  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  const withEnv = (vars, fn) => {
    const saved = Object.fromEntries(Object.keys(vars).map((k) => [k, process.env[k]]));
    for (const [k, v] of Object.entries(vars)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
    try {
      return fn();
    } finally {
      for (const [k, v] of Object.entries(saved)) {
        if (v === undefined) delete process.env[k];
        else process.env[k] = v;
      }
    }
  };

  const CREATE_BLOCKED = [
    // The two precedents and the management checkout without -p (AC-1).
    'docker compose -p flaky-notify run --rm api python -B -m pytest -p no:cacheprovider -q backend/tests/test_notify_card.py',
    'docker compose -p t-evaltiming up -d',
    'docker compose run --rm api python -m worker.cli status',
    'docker compose up -d --build',
    'docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build',
    'docker compose create',
    'docker compose build api',
    'docker compose watch',
    'docker compose scale api=2',
    'docker compose -p my-app build',
    'docker compose -p t976x up -d',
    'docker compose -p stock-lab-release up -d',
    'docker compose -p smokey up -d',
    'docker compose -p= run --rm api true',
    'docker compose --project-name flaky-notify run --rm api true',
    'docker compose --project-name=t-evaltiming up',
    // compose takes the last -p, and none after the subcommand (run's -p is --publish).
    'docker compose -p task-976 -p flaky-notify up -d',
    'docker compose run --rm -p 8000:8000 api true',
    'docker compose -p "$P" build api',
    'docker-compose -p flaky-notify up',
    'docker.exe compose up -d',
    'docker --context default compose -p flaky-notify up -d',
    'MSYS_NO_PATHCONV=1 docker compose run --rm api true',
    'cd ../x && docker compose up -d',
    'bash -c "docker compose -p flaky-notify run --rm api true"',
    '(docker compose up -d)',
    'out=$(docker compose -p flaky-notify run --rm api true)',
  ];
  // docs/WORKFLOW.md 本機檢查, docs/templates, docs/ops/SETUP.md, docs/RELEASE.md and the
  // commands that make nothing new (AC-2).
  const CREATE_ALLOWED = [
    'docker compose -p task-976 run --rm --build "${GIT_RO[@]}" api python -B -m pytest -p no:cacheprovider -q backend/tests/test_x.py',
    'docker compose -p task-976 run --rm --build api ruff check --no-cache backend tools',
    'docker compose -p task-976 run --rm --build api ruff format --check --no-cache backend tools',
    'docker compose -p task-976 -f docker-compose.yml -f docker-compose.dev.yml run --rm --build web pnpm run test:ci',
    'docker compose -p task-976 run --rm --build "${GIT_RO[@]}" api python -B tools/ci/checks.py repository --base 4c4a15930a7a0f8ea434d9790c6d4fe9aa5d8514',
    'docker compose -p t975 run --rm api python -m pytest -q',
    'docker compose -p t975-review run --rm api true',
    'docker compose -p task-976-verify up -d',
    'docker compose -p deploy-smoke-976 up -d',
    'docker compose -p smoke build',
    'docker compose -pt976 up -d',
    'docker compose -p=t976 up -d',
    'docker compose --project-name=task-976 create',
    'docker compose --project-name t976 build',
    'docker compose -p flaky-notify -p t976 up -d',
    'docker compose -p task-976 run --rm -p 8000:8000 api true',
    'docker-compose -p t976 up -d',
    'bash -c "docker compose -p t976 run --rm api true"',
    '(docker compose -p task-976 up -d)',
    // Production named outright: docs/ops/SETUP.md (recreate scheduler), docs/RELEASE.md (init-db).
    'docker compose -p stock-lab up -d --no-build --force-recreate scheduler',
    'STOCK_RELEASE_TAG=v1.3.0 docker compose -p stock-lab up -d --no-build --force-recreate scheduler',
    'docker compose -p stock-lab run --rm --no-deps api python -m worker.cli init-db',
    // Nothing new is created.
    'docker compose ps',
    'docker compose logs scheduler',
    'docker compose down',
    'docker compose stop',
    'docker compose start',
    'docker compose pull',
    'docker compose exec api python -m pytest -q',
    'docker compose -p flaky-notify ps',
    'docker compose -p flaky-notify down',
    'docker compose -p stock-lab exec scheduler python -m worker.cli maintenance status',
    'docker compose -p task-976 -f docker-compose.yml -f docker-compose.dev.yml down --volumes --rmi all',
    'docker exec stock-lab-scheduler-1 python -m worker.cli status',
    'git commit -m "block docker compose up -d outside a test project"',
  ];
  // A line continuation is a space to the shell (PR #977 review): bash `\`, PowerShell backtick,
  // each in its own shell (the other one reads that character otherwise).
  const continued = (lines, mark) => lines.join(` ${mark}\n  `);
  const CONTINUED = (mark) => ({
    blocked: [
      continued(['docker compose -p flaky-notify', 'run --rm api true'], mark),
      continued(['docker compose -f docker-compose.yml', '-p flaky-notify', 'up -d'], mark),
      continued(['docker', 'compose -p flaky up -d'], mark),
      continued(['docker compose -p', 'flaky up -d'], mark),
      continued(['docker compose -p flaky-notify', 'up -d'], mark),
      continued(['docker compose', 'run --rm api true'], mark),
    ],
    allowed: [
      continued(['docker compose -p task-976', 'run --rm api true'], mark),
      continued(['docker compose -f docker-compose.yml', '-p t976', 'up -d'], mark),
    ],
  });
  const CONTINUATION = { bash: CONTINUED('\\'), powershell: CONTINUED('`') };

  for (const shell of ['bash', 'powershell']) {
    test(`${shell}: compose build／create／run／scale／up／watch outside a test project is blocked (#976)`, () => {
      for (const command of [...CREATE_BLOCKED, ...CONTINUATION[shell].blocked]) {
        assert.match(commandDenial(command, shell, [], management) || '', /#976/, command);
      }
    });

    test(`${shell}: compose commands of the docs, of a test or production project, and that create nothing pass (#976)`, () => {
      for (const command of [...CREATE_ALLOWED, ...CONTINUATION[shell].allowed]) {
        assert.equal(commandDenial(command, shell, [], management), null, command);
      }
    });
  }

  test('a line continuation does not hide the docker subcommand of the other rules either (PR #977 review)', () => {
    assert.match(commandDenial('docker \\\n  inspect t976-api-1', 'bash', [], management) || '', /--format/);
    assert.match(commandDenial('docker compose -p stock-lab `\n  down -v', 'powershell', [], management) || '', /down -v/);
  });

  test('the message names the project the hook read and how to write it (#976)', () => {
    const cases = {
      'docker compose -p flaky-notify run --rm api true': '「flaky-notify」（-p flaky-notify）',
      'docker compose -p t-evaltiming up -d': '「t-evaltiming」（-p t-evaltiming）',
      'docker compose run --rm api true': '目錄名（目前目錄是「stock-lab」）',
      'docker compose -p "$P" build api': 'hook 讀不出 project 名稱（-p $P）',
    };
    for (const [command, read] of Object.entries(cases)) {
      const reason = commandDenial(command, 'bash', [], management) || '';
      assert.ok(reason.includes(read), `${command}: ${reason}`);
      assert.ok(reason.includes('docker compose -p t975 run --rm'), reason);
      assert.ok(reason.includes('-p task-<issue>'), reason);
    }
  });

  test('bash: COMPOSE_PROJECT_NAME as a prefix or an earlier assignment names the project (#976)', () => {
    const allowed = [
      'COMPOSE_PROJECT_NAME=task-976 docker compose run --rm api true',
      'COMPOSE_PROJECT_NAME=t976 MSYS_NO_PATHCONV=1 docker compose up -d',
      'export COMPOSE_PROJECT_NAME=task-976; docker compose up -d',
      'export COMPOSE_PROJECT_NAME=task-976 && docker compose build',
      'P=t976; docker compose -p "$P" up -d',
      'P=t976 && docker compose -p ${P} up -d',
      'N=976; docker compose -p "task-$N" up -d',
      // docs/RELEASE.md 含 migration 的版本, as written there.
      'TAG=v1.3.0 P=stock-lab\nR=/x\n(cd "$R" && STOCK_RELEASE_TAG="$TAG" STOCK_GIT_HEAD="$(git rev-parse HEAD)" docker compose -p "$P" build api)',
      'TAG=v1.3.0 P=stock-lab\n(cd "$R" && STOCK_RELEASE_TAG="$TAG" docker compose -p "$P" run --rm --no-deps api python -m worker.cli init-db)',
      // .claude/skills/verify-stock-lab: the function's body is no compose run of its own.
      'P=task-976-verify\ndc() { MSYS_NO_PATHCONV=1 docker compose -p "$P" "$@"; }\ndc up -d',
    ];
    const blocked = [
      'COMPOSE_PROJECT_NAME=flaky-notify docker compose run --rm api true',
      'P=flaky-notify; docker compose -p "$P" up -d',
      'P="$(pwd)"; docker compose -p "$P" up -d',
      'docker compose -p "${GIT_RO[@]}" up -d',
      // Not exported, and the session has none: compose does not see it.
      'COMPOSE_PROJECT_NAME=t976; docker compose up -d',
      'export COMPOSE_PROJECT_NAME=t976; unset COMPOSE_PROJECT_NAME; docker compose up -d',
      // A prefix lasts for its own command alone.
      'COMPOSE_PROJECT_NAME=t976 true; docker compose up -d',
    ];
    for (const command of allowed) assert.equal(commandDenial(command, 'bash', [], management), null, command);
    for (const command of blocked) assert.match(commandDenial(command, 'bash', [], management) || '', /#976/, command);
  });

  test('powershell: $env:COMPOSE_PROJECT_NAME and $P set earlier name the project (#976)', () => {
    const allowed = [
      "$env:COMPOSE_PROJECT_NAME = 'task-976'; docker compose up -d",
      "$env:COMPOSE_PROJECT_NAME='t976'; docker compose run --rm api true",
      "$P = 't976'; docker compose -p $P up -d",
    ];
    const blocked = [
      "$env:COMPOSE_PROJECT_NAME = 'flaky-notify'; docker compose up -d",
      "$P = 'flaky-notify'; docker compose -p $P up -d",
      'docker compose -p $P up -d',
    ];
    for (const command of allowed) assert.equal(commandDenial(command, 'powershell', [], management), null, command);
    for (const command of blocked) assert.match(commandDenial(command, 'powershell', [], management) || '', /#976/, command);
  });

  test('COMPOSE_PROJECT_NAME of the session names the project; -p comes first (#976)', () => {
    const run = (command, value) => hook({ ...bash(command), cwd: management }, { ...process.env, COMPOSE_PROJECT_NAME: value });
    assert.equal(run('docker compose run --rm api true', 'task-976').code, 0);
    assert.equal(run('docker compose up -d --build', 't976').code, 0);
    const result = run('docker compose run --rm api true', 'flaky-notify');
    assert.equal(result.code, 2);
    assert.ok(result.stderr.includes('「flaky-notify」（環境變數 COMPOSE_PROJECT_NAME）'), result.stderr);
    assert.equal(run('docker compose -p flaky-notify up -d', 'task-976').code, 2);
    assert.equal(run('docker compose -p t976 up -d', 'flaky-notify').code, 0);
    // An empty prefix unsets it: compose goes to the directory name.
    assert.equal(run('COMPOSE_PROJECT_NAME= docker compose up -d', 'task-976').code, 2);
    assert.equal(run('docker compose run --rm api true', '').code, 2);
  });

  test('compose up of the project STOCK_COMPOSE_PROJECT names passes, of another production name not (#976)', () => {
    withEnv({ STOCK_COMPOSE_PROJECT: 'prod-976' }, () => {
      assert.equal(commandDenial('docker compose -p prod-976 up -d', 'bash', [], management), null);
      assert.ok(commandDenial('docker compose -p prod-977 up -d', 'bash', [], management));
    });
    withEnv({ STOCK_COMPOSE_PROJECT: undefined }, () => {
      assert.ok(commandDenial('docker compose -p prod-976 up -d', 'bash', [], management));
    });
    // An empty STOCK_COMPOSE_PROJECT names no project: -p "" stays blocked (PR #977 review).
    withEnv({ STOCK_COMPOSE_PROJECT: '' }, () => {
      assert.ok(commandDenial('docker compose -p "" up -d', 'bash', [], management));
      assert.ok(commandDenial('docker compose -p= up -d', 'bash', [], management));
    });
  });

  test('the hook process blocks compose run of a project not named as a test project through Bash, PowerShell and Monitor (#976)', () => {
    for (const tool_name of ['Bash', 'PowerShell', 'Monitor']) {
      const result = hook({ tool_name, tool_input: { command: 'docker compose -p flaky-notify run --rm api true' }, cwd: management });
      assert.equal(result.code, 2, tool_name);
      assert.match(result.stderr, /「flaky-notify」/, tool_name);
      const ok = hook({ tool_name, tool_input: { command: 'docker compose -p t975 run --rm api true' }, cwd: management });
      assert.equal(ok.code, 0, tool_name);
    }
  });
});

// --- Fugle quotes (#834): every way to GitHub refuses an unmasked quote -----------------------
describe('Fugle quotes', () => {
  const CASES = JSON.parse(fs.readFileSync(path.join(__dirname, 'quote_guard_cases.json'), 'utf8'));
  // The fixture's 2618 (backend/tests/fixtures/fugle_intraday/20261116.json), as printed and masked.
  const RAW = '回報：dry-run\n\n2618 長榮航 觸及規則進場價 47.75（10:03 前後；10:02:41 成交 47.80）\n';
  const MASKED = '回報：dry-run\n\n2618 長榮航 觸及規則進場價 47.75（10:03 前後；<時間> 成交 <價>）\n';
  // MASKED as a new body: no trailing newline, which gh issue|pr edit may not send (#1552).
  const CLEAN = MASKED.trimEnd();
  const QUOTE = /本文有沒遮的富果報價/;
  const UNREADABLE = /hook 讀不到/;
  let tmp;
  let raw;
  let masked;
  const git = (cwd, ...args) => {
    const result = spawnSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@t', ...args], { cwd, encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim();
  };
  const deny = (command, shell = 'bash') => commandDenial(command, shell, [], tmp);

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-quote-')));
    raw = path.join(tmp, 'raw.md').replace(/\\/g, '/');
    masked = path.join(tmp, 'masked.md').replace(/\\/g, '/');
    fs.writeFileSync(raw, RAW);
    fs.writeFileSync(masked, CLEAN);
  });

  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  test('the shared cases hit as quote_guard.py hits them', () => {
    for (const { text, kinds } of CASES.hit) {
      const found = new Set(quoteHits(text).map((hit) => hit.replace(/^\d+: /, '')));
      assert.deepEqual([...found].sort(), [...kinds].sort(), text);
    }
    for (const text of CASES.pass) assert.deepEqual(quoteHits(text), [], text);
  });

  test('gh issue and gh pr: --body and --body-file with a quote block, masked pass', () => {
    const subs = ['issue comment 5', 'issue create --title x', 'issue edit 5', 'pr comment 5', 'pr create --title x', 'pr edit 5', 'pr review 5 --comment'];
    for (const sub of subs) {
      for (const [flag, bad, good] of [
        ['--body-file', raw, masked],
        ['-F', raw, masked],
        ['--body', JSON.stringify(RAW), JSON.stringify(CLEAN)],
        ['-b', JSON.stringify(RAW), JSON.stringify(CLEAN)],
      ]) {
        const reason = deny(`gh ${sub} ${flag} ${bad}`);
        assert.match(reason || '', QUOTE, `${sub} ${flag}`);
        assert.match(reason, /template:trade/);
        assert.ok(!reason.includes('47.80'), 'the reason names no quote');
        assert.equal(deny(`gh ${sub} ${flag} ${good}`), null, `${sub} ${flag} masked`);
      }
      assert.match(deny(`gh ${sub} --body-file=${raw}`) || '', QUOTE);
    }
    // PowerShell, and the gh.exe path.
    assert.match(deny(`gh pr comment 5 --body-file '${raw}'`, 'powershell') || '', QUOTE);
    assert.match(deny(`"C:/Program Files/GitHub CLI/gh.exe" pr comment 5 -F ${raw}`) || '', QUOTE);
  });

  test('a body the hook cannot read blocks', () => {
    for (const command of [
      'gh issue comment 5 --body-file missing.md',
      `gh issue comment 5 --body-file ${tmp.replace(/\\/g, '/')}`,
      'gh pr create --body-file "$BODY"',
      'gh pr edit 5 --body "$(cat x.md)"',
      'gh pr comment 5 --body "$TEXT"',
      'cat x.md | gh issue comment 5 -F -',
      'gh api repos/o/r/issues/5/comments -F body=@missing.md',
      'gh api repos/o/r/issues/5/comments --input missing.json',
      'gh api repos/o/r/issues/5/comments -f body="$X"',
    ]) {
      assert.match(deny(command) || '', UNREADABLE, command);
    }
  });

  test("a body on stdin from a heredoc, or $(cat <<'EOF'), is read from the command", () => {
    const quoted = "<<'EOF'";
    assert.match(deny(`gh issue comment 5 -F - ${quoted}\n${RAW}EOF`) || '', QUOTE);
    assert.equal(deny(`gh issue comment 5 -F - ${quoted}\n${MASKED}EOF`), null);
    assert.equal(deny(`gh issue comment 5 -F - <<"EOF"\n${MASKED}EOF`), null, 'a double-quoted delimiter expands nothing either');
    assert.match(deny(`gh pr create --title x --body "$(cat ${quoted}\n${RAW}EOF\n)"`) || '', QUOTE);
    assert.equal(deny(`gh pr create --title x --body "$(cat ${quoted}\n${MASKED}EOF\n)"`), null);
    assert.match(deny(`@'\n${RAW}'@ | gh issue comment 5 -F -`, 'powershell') || '', QUOTE);
    assert.equal(deny(`@'\n${MASKED}'@ | gh issue comment 5 -F -`, 'powershell'), null);
  });

  test('stdin the hook cannot read blocks (review 6934157548 must-fix 1)', () => {
    const quoted = "<<'EOF'";
    for (const [command, shell] of [
      // Unquoted delimiter: the shell expands $(...) before gh reads it.
      [`gh issue comment 5 -F - <<EOF\n$(cat ${raw})\nEOF`, 'bash'],
      // A pipe feeds gh; the heredoc is another command's.
      [`cat ${raw} | gh issue comment 5 -F - ; cat <<'X' > y.md\n${MASKED}X`, 'bash'],
      [`cat ${quoted} | gh issue comment 5 --body-file -\n${MASKED}EOF`, 'bash'],
      [`gh issue comment 5 -F - <<< "${MASKED}"`, 'bash'],
      [`@"\n${MASKED}"@ | gh issue comment 5 -F -`, 'powershell'],
      [`Get-Content ${raw} | gh issue comment 5 -F -`, 'powershell'],
    ]) {
      assert.match(deny(command, shell) || '', UNREADABLE, command);
    }
  });

  test('titles, every gh api field and graphql are checked (must-fix 2)', () => {
    for (const sub of ['issue create', 'issue new', 'issue edit 5', 'pr create', 'pr edit 5']) {
      for (const flag of ['--title ', '-t ', '--title=']) {
        assert.match(deny(`gh ${sub} ${flag}"委買 47.75" --body x`) || '', QUOTE, `${sub} ${flag}`);
        assert.equal(deny(`gh ${sub} ${flag}"委買 <價>" --body x`), null, `${sub} ${flag}`);
      }
      assert.match(deny(`gh ${sub} --title "$TITLE" --body x`) || '', UNREADABLE);
    }
    const trade = '10:02:41 成交 47.80';
    assert.match(deny(`gh api repos/o/r/pulls/5/reviews -f 'comments[][body]=${trade}'`) || '', QUOTE);
    assert.match(deny(`gh api repos/o/r/issues/5 -X PATCH -f title='${trade}'`) || '', QUOTE);
    assert.equal(deny("gh api repos/o/r/pulls/5/reviews -f 'comments[][body]=<時間> 成交 <價>' -F per_page=100"), null);
    const mutation = (body) => `gh api graphql -f query='mutation($id:ID!){addComment(input:{subjectId:$id,body:"${body}"}){clientMutationId}}' -f id=I_1`;
    assert.match(deny(mutation(trade)) || '', QUOTE);
    assert.equal(deny(mutation('<時間> 成交 <價>')), null, 'a $ inside single quotes is no variable');
    assert.match(deny(`gh api graphql -F body=@${raw} -f query='x'`) || '', QUOTE);
  });

  test('a body file a heredoc of the same command writes is read from the command', () => {
    const quoted = "<<'EOF'";
    const file = `${tmp.replace(/\\/g, '/')}/later.md`;
    for (const write of [`cat > ${file} ${quoted}`, `cat ${quoted} > "${file}"`]) {
      assert.match(deny(`${write}\n${RAW}EOF\ngh issue comment 5 --body-file ${file}`) || '', QUOTE, write);
      assert.equal(deny(`${write}\n${MASKED}EOF\ngh issue comment 5 --body-file ${file}`), null, write);
    }
    // Written by something the hook cannot read, or another file: still unreadable.
    assert.match(deny(`cp x.md ${file} && gh issue comment 5 --body-file ${file}`) || '', UNREADABLE);
    assert.match(deny(`cat > ${file}.bak ${quoted}\n${MASKED}EOF\ngh issue comment 5 --body-file ${file}`) || '', UNREADABLE);
    const expanded = `cat > ${file} <<EOF\n$(cat ${raw})\nEOF\ngh issue comment 5 --body-file ${file}`;
    assert.match(deny(expanded) || '', UNREADABLE, 'an unquoted delimiter expands');
  });

  test('gh api to issues, pulls and comments: body, body-file and input', () => {
    let n = 0;
    const json = (body) => {
      n += 1;
      const file = path.join(tmp, `input-${n}.json`).replace(/\\/g, '/');
      // ensure_ascii as Python writes it: the hook decodes the JSON's strings too.
      const ascii = JSON.stringify({ body }).replace(/[\u0080-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);
      fs.writeFileSync(file, ascii);
      return file;
    };
    const endpoints = [
      'repos/o/r/issues/5/comments',
      'repos/o/r/pulls/5/reviews',
      'repos/o/r/issues/comments/77',
      'repos/o/r/pulls/5',
      'repos/{owner}/{repo}/issues/5/comments',
      '"repos/$GH_REPO/issues/$n/comments"',
    ];
    for (const endpoint of endpoints) {
      for (const [bad, good] of [
        [`-f body=${JSON.stringify(RAW)}`, `-f body=${JSON.stringify(CLEAN)}`],
        [`--raw-field body=${JSON.stringify(RAW)}`, `--raw-field body=${JSON.stringify(CLEAN)}`],
        [`-F body=@${raw}`, `-F body=@${masked}`],
        [`--field=body=@${raw}`, `--field=body=@${masked}`],
        [`--input ${json(RAW)}`, `--input ${json(CLEAN)}`],
        [`--input=${json(RAW)}`, `--input=${json(CLEAN)}`],
      ]) {
        assert.match(deny(`gh api ${endpoint} --method POST ${bad}`) || '', QUOTE, `${endpoint} ${bad}`);
        assert.equal(deny(`gh api ${endpoint} -X PATCH ${good}`), null, `${endpoint} ${good}`);
      }
    }
    // Other endpoints and other fields are not posts of a body.
    assert.equal(deny(`gh api repos/o/r/actions/runs -f body=${JSON.stringify(RAW)}`), null);
    assert.equal(deny('gh api repos/o/r/issues/5/comments -f title=x -F per_page=100'), null);
  });

  test('push_pr_assets.sh: every file of --dir but the images (must-fix 3c)', () => {
    const dir = path.join(tmp, 'assets');
    fs.mkdirSync(path.join(dir, 'sub'), { recursive: true });
    for (const image of ['shot.png', 'a.JPG', 'b.jpeg', 'c.gif', 'd.webp']) fs.writeFileSync(path.join(dir, image), RAW);
    fs.writeFileSync(path.join(dir, '.hidden.md'), RAW); // hidden: the script skips it
    fs.mkdirSync(path.join(dir, '.git'), { recursive: true });
    fs.writeFileSync(path.join(dir, '.git', 'x.log'), RAW);
    fs.writeFileSync(path.join(dir, 'sub', 'dryrun.log'), MASKED);
    const command = `bash tools/ops/push_pr_assets.sh --issue 834 --dir ${dir.replace(/\\/g, '/')}`;
    assert.equal(deny(command), null);
    for (const name of ['a.md', 'a.txt', 'a.json', 'a.jsonl', 'sub/a.log', 'dryrun.out', 'a.csv', 'a.html', 'sub/dryrun']) {
      fs.writeFileSync(path.join(dir, name), RAW);
      const reason = deny(command);
      assert.match(reason || '', QUOTE, name);
      assert.ok(reason.includes(path.normalize(name)), reason);
      assert.equal(deny(`${command} --dry-run`), null, 'a dry run pushes nothing');
      fs.writeFileSync(path.join(dir, name), MASKED);
      assert.equal(deny(command), null, name);
    }
    fs.writeFileSync(path.join(dir, 'blob.bin'), Buffer.from([0xff, 0xfe, 0x00]));
    assert.match(deny(command) || '', /blob\.bin：不是 UTF-8/);
    fs.rmSync(path.join(dir, 'blob.bin'));
    assert.match(deny('bash tools/ops/push_pr_assets.sh --issue 834 --dir "$OUT"') || '', UNREADABLE);
    assert.match(deny(`bash tools/ops/push_pr_assets.sh --issue 834 --dir ${tmp.replace(/\\/g, '/')}/missing`) || '', UNREADABLE);
  });

  test('git push to pr-assets/*: the files the remote-tracking branch lacks', () => {
    const repo = path.join(tmp, 'repo');
    fs.mkdirSync(repo);
    git(repo, 'init', '-q', '-b', 'master');
    fs.writeFileSync(path.join(repo, 'evidence.md'), MASKED);
    fs.writeFileSync(path.join(repo, 'shot.png'), RAW);
    git(repo, 'add', '.');
    git(repo, 'commit', '-q', '-m', 'masked');
    const clean = git(repo, 'rev-parse', 'HEAD');
    const at = (command) => commandDenial(command, 'bash', [], repo);
    const push = (src) => at(`git push --quiet origin ${src}:refs/heads/pr-assets/834`);
    assert.equal(push(clean), null);
    fs.writeFileSync(path.join(repo, 'dryrun.out'), RAW); // no text extension: checked all the same
    git(repo, 'add', '.');
    git(repo, 'commit', '-q', '-m', 'raw');
    const dirty = git(repo, 'rev-parse', 'HEAD');
    assert.match(push(dirty) || '', /dryrun\.out 3: template:trade/);
    assert.match(push('HEAD') || '', QUOTE);
    assert.match(commandDenial(`git -C ${repo.replace(/\\/g, '/')} push origin HEAD:pr-assets/834`, 'bash', [], tmp) || '', QUOTE);
    assert.match(at('git push -o ci.skip --push-option=x origin HEAD:pr-assets/834') || '', QUOTE, 'option values are no remote');
    git(repo, 'branch', 'pr-assets/834', dirty);
    assert.match(at('git push origin pr-assets/834') || '', QUOTE);
    // Without pr-assets on the command (must-fix 3b): --all, --mirror, and the current branch.
    for (const command of ['git push --all origin', 'git push --mirror origin', 'git push --branches']) {
      assert.match(at(command) || '', QUOTE, command);
    }
    assert.equal(at('git push origin master'), null);
    git(repo, 'checkout', '-q', 'pr-assets/834');
    for (const command of ['git push', 'git push origin', 'git push origin HEAD', 'git push -u origin HEAD']) {
      assert.match(at(command) || '', QUOTE, command);
    }
    git(repo, 'checkout', '-q', '-b', 'work', 'master');
    git(repo, 'remote', 'add', 'origin', path.join(tmp, 'nowhere.git')); // never fetched or pushed
    git(repo, 'config', 'branch.work.remote', 'origin');
    git(repo, 'config', 'branch.work.merge', 'refs/heads/pr-assets/834');
    git(repo, 'update-ref', 'refs/remotes/origin/pr-assets/834', clean);
    git(repo, 'reset', '-q', '--hard', dirty);
    assert.match(at('git push') || '', QUOTE, 'the upstream is pr-assets/*');
    git(repo, 'checkout', '-q', 'master');
    // What the remote already has is not pushed again: only the files changed since.
    git(repo, 'update-ref', 'refs/remotes/origin/pr-assets/834', dirty);
    fs.writeFileSync(path.join(repo, 'more.md'), MASKED);
    git(repo, 'add', '.');
    git(repo, 'commit', '-q', '-m', 'more');
    assert.equal(push('HEAD'), null);
    // A rename of a file the remote has with a quote is a new file there (must-fix 3a).
    git(repo, 'mv', 'dryrun.out', 'renamed.jsonl');
    git(repo, 'commit', '-q', '-m', 'rename');
    assert.match(push('HEAD') || '', /renamed\.jsonl 3: template:trade/);
    assert.match(push('"$commit"') || '', UNREADABLE, 'a pushed commit held in a variable');
    assert.match(at('git push origin "$commit:refs/heads/pr-assets/834"') || '', UNREADABLE);
    assert.equal(push(''), null, 'a deletion pushes no file');
    assert.equal(at(`git push origin ${dirty}:refs/heads/task/834-x`), null, 'not pr-assets');
  });

  test('other commands are not read: no body, no other exit', () => {
    for (const command of [
      `cat ${raw}`,
      `cp ${raw} ${tmp.replace(/\\/g, '/')}/copy.md`,
      'gh issue view 834 --comments',
      'gh pr view 5 --json body',
      'gh pr edit 5 --add-label independent-review',
      'gh pr review 5 --approve',
      'echo "10:02:41 成交 47.80"',
      'git push origin task/834-quote-guard',
    ]) {
      assert.equal(deny(command), null, command);
    }
  });

  test('the hook exits 2 on a hit, and on its own error (no quote_patterns.json)', () => {
    const run = (script, command) =>
      spawnSync(process.execPath, [script], { input: JSON.stringify({ ...bash(command), cwd: tmp }), encoding: 'utf8' });
    const blocked = run(SCRIPT, `gh issue comment 5 --body-file ${raw}`);
    assert.equal(blocked.status, 2);
    assert.match(blocked.stderr, QUOTE);
    assert.ok(!blocked.stderr.includes('47.80'));
    assert.equal(run(SCRIPT, `gh issue comment 5 --body-file ${masked}`).status, 0);
    const alone = path.join(tmp, 'alone');
    fs.mkdirSync(alone);
    // Everything the hook loads but the patterns (#1465: the settings and the project's check).
    for (const file of ['agent_guard.cjs', 'workflow_config.cjs', 'workflow.json', 'quote_guard.cjs']) {
      fs.copyFileSync(path.join(__dirname, file), path.join(alone, file));
    }
    const broken = run(path.join(alone, 'agent_guard.cjs'), `gh issue comment 5 --body-file ${masked}`);
    assert.equal(broken.status, 2);
    assert.match(broken.stderr, /hook error, call blocked/);
    assert.match(broken.stderr, /quote_patterns\.json/);
    assert.equal(run(path.join(alone, 'agent_guard.cjs'), 'git status').status, 0, 'other commands never read the patterns');
  });
});

// --- Body with trailing newlines (#1552): a new Issue/PR body may not end in a newline ----------
describe('body with trailing newlines', () => {
  const BODY = '## 目標\n\n| 項 | 狀態 |\n| --- | --- |\n| a | 做完 |';
  const TRAILING = /改 Issue／PR 本文時尾端不能有換行/;
  // `text` in single quotes: the shell passes its newlines as they are (BODY has no quote).
  const sq = (text) => `'${text}'`;
  let tmp;
  let n = 0;
  const deny = (command, shell = 'bash') => commandDenial(command, shell, [], tmp);
  // A file in the temporary directory holding `text`; its path with forward slashes.
  const file = (text, ext = 'md') => {
    n += 1;
    const name = path.join(tmp, `body-${n}.${ext}`);
    fs.writeFileSync(name, text);
    return name.replace(/\\/g, '/');
  };
  // `gh issue view --json body --jq .body > f`: the body, and the newline jq prints after it.
  const readBack = (stored) => file(`${stored}\n`);
  // perl -0777 -pi -e 's/\s+\z//' <file>
  const strip = (name) => fs.writeFileSync(name, fs.readFileSync(name, 'utf8').replace(/\s+$/, ''));

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-trailing-')));
  });
  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  test('gh issue edit and gh pr edit: a body file or value ending in a newline blocks; the message names it and how to strip', () => {
    for (const sub of ['issue edit 5', 'pr edit 5']) {
      for (const tail of ['\n', '\n\n\n', '\r\n', '\n \n\t']) {
        const bad = file(`${BODY}${tail}`);
        for (const command of [
          `gh ${sub} --body-file ${bad}`,
          `gh ${sub} -F ${bad}`,
          `gh ${sub} --body-file=${bad}`,
          `gh ${sub} -F${bad}`,
          `gh ${sub} --title x --body-file '${bad}'`,
        ]) {
          const reason = deny(command);
          assert.match(reason || '', TRAILING, `${command} ${JSON.stringify(tail)}`);
          assert.ok(reason.includes(`檔案 ${bad}`), reason);
          assert.ok(reason.includes("perl -0777 -pi -e 's/\\s+\\z//' <檔>"), reason);
          assert.ok(reason.includes('#1552'), reason);
        }
        assert.match(deny(`gh ${sub} --body-file '${bad}'`, 'powershell') || '', TRAILING);
        strip(bad);
        assert.equal(deny(`gh ${sub} --body-file ${bad}`), null, `${sub} stripped`);
      }
      for (const flag of ['--body ', '-b ', '--body=']) {
        const reason = deny(`gh ${sub} ${flag}${sq(`${BODY}\n\n`)}`);
        assert.match(reason || '', TRAILING, `${sub} ${flag}`);
        assert.match(reason, /--body 的值，尾端有 2 個換行/);
        assert.equal(deny(`gh ${sub} ${flag}${sq(BODY)}`), null, `${sub} ${flag}`);
      }
      // Trailing spaces on the last line do not grow when read back; only newlines count.
      assert.equal(deny(`gh ${sub} --body-file ${file(`${BODY}  `)}`), null);
      // A title is not read back as the body.
      assert.equal(deny(`gh ${sub} --title ${sq('x\n')} --body-file ${file(BODY)}`), null);
    }
  });

  test('gh api to an Issue or PR: the body field and the body of --input block; other fields pass', () => {
    const endpoints = [
      'repos/o/r/issues/5',
      'repos/o/r/pulls/5',
      'repos/{owner}/{repo}/issues/1314',
      '"repos/$GH_REPO/issues/$n"',
      'repos/o/r/issues/${N}/',
    ];
    for (const endpoint of endpoints) {
      const bad = file(`${BODY}\n`);
      const good = file(BODY);
      const input = (body) => file(JSON.stringify({ body, title: 'x' }), 'json');
      for (const [badArgs, goodArgs, where] of [
        [`-F body=@${bad}`, `-F body=@${good}`, `檔案 ${bad}`],
        [`--field=body=@${bad}`, `--field=body=@${good}`, `檔案 ${bad}`],
        [`-f body=${sq(`${BODY}\n`)}`, `-f body=${sq(BODY)}`, 'body 欄位'],
        [`--raw-field body=${sq(`${BODY}\n`)}`, `--raw-field body=${sq(BODY)}`, 'body 欄位'],
        [`--input ${input(`${BODY}\n`)}`, `--input ${input(BODY)}`, '的 body 欄位'],
      ]) {
        const reason = deny(`gh api -X PATCH ${endpoint} ${badArgs}`);
        assert.match(reason || '', TRAILING, `${endpoint} ${badArgs}`);
        assert.ok(reason.includes(where), reason);
        assert.equal(deny(`gh api -X PATCH ${endpoint} ${goodArgs}`), null, `${endpoint} ${goodArgs}`);
      }
      assert.equal(deny(`gh api -X PATCH ${endpoint} -f title=${sq('x\n')} -F body=@${good}`), null);
      assert.equal(deny(`gh api -X PATCH ${endpoint} --input ${file(JSON.stringify({ title: 'x\n' }), 'json')}`), null);
    }
  });

  test('comments, reviews and create are not read back and uploaded again: they pass', () => {
    const body = file(`${BODY}\n\n`);
    for (const command of [
      `gh issue comment 5 --body-file ${body}`,
      `gh pr comment 5 -F ${body}`,
      `gh pr review 5 --comment --body-file ${body}`,
      `gh issue create --title x --body-file ${body}`,
      `gh pr create --title x --body-file ${body}`,
      `gh api repos/o/r/issues/5/comments -F body=@${body}`,
      `gh api -X PATCH repos/o/r/issues/comments/77 -F body=@${body}`,
      `gh api repos/o/r/pulls/5/reviews -f body=${sq(`${BODY}\n`)}`,
      `gh api repos/o/r/issues -f title=x -F body=@${body}`,
      "gh issue comment 5 -F - <<'EOF'\n回報：x\nEOF",
      `cat > ${tmp}/c.md <<'EOF'\n回報：x\nEOF\ngh issue comment 5 --body-file ${tmp}/c.md`,
    ]) {
      assert.equal(deny(command), null, command);
    }
  });

  test('a heredoc always ends in a newline: as the edit body it blocks; $(cat <<EOF) strips it and passes', () => {
    const quoted = "<<'EOF'";
    const later = `${tmp}/later.md`;
    for (const command of [
      `gh issue edit 5 --body-file - ${quoted}\n${BODY}\nEOF`,
      `cat > ${later} ${quoted}\n${BODY}\nEOF\ngh issue edit 5 --body-file ${later}`,
      `cat ${quoted} > "${later}"\n${BODY}\nEOF\ngh pr edit 5 --body-file ${later}`,
    ]) {
      const reason = deny(command);
      assert.match(reason || '', TRAILING, command);
      assert.match(reason, /heredoc 寫的本文一定以換行結尾/);
    }
    const ps = deny(`@'\n${BODY}\n'@ | gh issue edit 5 -F -`, 'powershell');
    assert.match(ps || '', TRAILING);
    assert.match(ps, /PowerShell 的 here-string 經管線送 -F - 會被補上換行/);
    assert.equal(deny(`gh issue edit 5 --body "$(cat ${quoted}\n${BODY}\nEOF\n)"`), null);
    // Command substitution drops every trailing newline: blank lines before EOF pass too (PR #1553 must-fix 2).
    assert.equal(deny(`gh issue edit 5 --body "$(cat ${quoted}\n${BODY}\n\n\nEOF\n)"`), null);
  });

  test('a strip in the same call is not seen: the message says to strip in a call of its own (PR #1553 must-fix 1)', () => {
    const f = file(`${BODY}\n`);
    const reason = deny(`perl -0777 -pi -e 's/\\s+\\z//' ${f} && gh issue edit 5 --body-file ${f}`);
    assert.match(reason || '', TRAILING);
    assert.ok(reason.includes('先單獨一次呼叫去掉尾端的換行'), reason);
    assert.ok(reason.includes('下一次呼叫再送'), reason);
    assert.ok(reason.includes('同一個命令裡的去換行它看不到'), reason);
  });

  test('read back and uploaded unchanged, twice: the body never grows (AC-3)', () => {
    // GitHub keeps a body as sent; gh issue view --json body --jq .body adds a newline.
    for (const start of [BODY, `${BODY}\n`, `${BODY}\n\n\n`]) {
      let stored = start;
      const lengths = [stored.length];
      for (let round = 0; round < 2; round += 1) {
        const f = readBack(stored);
        const command = `gh issue edit 1314 --body-file ${f}`;
        assert.match(deny(command) || '', TRAILING, `round ${round}: uploaded unchanged`);
        strip(f);
        assert.equal(deny(command), null, `round ${round}: stripped`);
        stored = fs.readFileSync(f, 'utf8');
        lengths.push(stored.length);
      }
      assert.equal(stored, BODY, JSON.stringify(start));
      assert.ok(lengths[2] === lengths[1] && lengths[1] <= lengths[0], `lengths ${lengths}`);
    }
  });

  test('the hook process: exit 2 with the reason on a trailing newline, exit 0 once stripped', () => {
    const f = readBack(BODY);
    const blocked = hook({ ...bash(`gh issue edit 5 --body-file ${f}`), cwd: tmp });
    assert.equal(blocked.code, 2);
    assert.match(blocked.stderr, TRAILING);
    strip(f);
    const passed = hook({ ...bash(`gh issue edit 5 --body-file ${f}`), cwd: tmp });
    assert.equal(passed.code, 0, passed.stderr);
  });
});

// --- Outbound checks (#1465): the hook loads workflow.json outbound_checks and fails closed --------
describe('outbound checks', () => {
  const RAW = '回報：dry-run\n\n2618 長榮航 觸及規則進場價 47.75（10:03 前後；10:02:41 成交 47.80）\n';
  let tmp;
  // A copy of the hook beside its settings loader, the given outbound_checks and modules.
  const sandbox = (name, checks, modules = {}, config = null) => {
    const dir = path.join(tmp, name);
    fs.mkdirSync(dir);
    for (const file of ['agent_guard.cjs', 'workflow_config.cjs', 'quote_guard.cjs', 'quote_patterns.json']) {
      fs.copyFileSync(path.join(__dirname, file), path.join(dir, file));
    }
    const settings = JSON.parse(fs.readFileSync(path.join(__dirname, 'workflow.json'), 'utf8'));
    settings.outbound_checks = checks;
    fs.writeFileSync(path.join(dir, 'workflow.json'), config ?? JSON.stringify(settings));
    for (const [file, text] of Object.entries(modules)) fs.writeFileSync(path.join(dir, file), text);
    fs.writeFileSync(path.join(dir, 'raw.md'), RAW);
    return dir;
  };
  const run = (dir, command) =>
    spawnSync(process.execPath, [path.join(dir, 'agent_guard.cjs')], {
      input: JSON.stringify({ ...bash(command), cwd: dir }),
      encoding: 'utf8',
    });
  const GOOD = "module.exports = { NAME: 'x', REFUSAL: { hook: 'x' }, hits: () => [] };";

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-outbound-')));
  });
  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  test('the configured check blocks as before; the message is the check\'s', () => {
    const dir = sandbox('quote', ['quote_guard']);
    const result = run(dir, `gh issue comment 5 --body-file ${dir}/raw.md`);
    assert.equal(result.status, 2);
    assert.match(result.stderr, /本文有沒遮的富果報價，不得送上 GitHub/);
    assert.match(result.stderr, /raw\.md 3: template:trade/);
    assert.ok(!result.stderr.includes('47.80'));
  });

  for (const [name, modules, reason] of [
    ['missing', {}, /bad\.cjs 不存在/],
    ['throws on require', { 'bad.cjs': "throw new Error('boom at load');" }, /bad 不能用.*載入失敗（boom at load）/],
    ['lacks a part', { 'bad.cjs': "module.exports = { NAME: 'x', hits: () => [] };" }, /bad 不能用.*缺少 REFUSAL\.hook/],
    ['throws on hits', { 'bad.cjs': GOOD.replace('() => []', "() => { throw new Error('boom in hits'); }") }, /bad 執行失敗.*boom in hits/],
    ['answers hits strings', { 'bad.cjs': GOOD.replace('() => []', "() => ['3: kind']") }, /bad 的 hits\(\) 回傳格式不對/],
    ['answers hits no array', { 'bad.cjs': GOOD.replace('() => []', '() => null') }, /bad 的 hits\(\) 回傳格式不對/],
  ]) {
    test(`a check that is ${name} blocks every way out, with the reason`, () => {
      const dir = sandbox(name.replace(/\s/g, '-'), ['bad', 'quote_guard'], modules);
      for (const command of [
        `gh issue comment 5 --body-file ${dir}/raw.md`,
        'gh pr comment 5 --body "clean text"',
        'gh issue comment 5 --body "$X"',
      ]) {
        const result = run(dir, command);
        assert.equal(result.status, 2, `${command}: ${result.stderr}`);
        // A body the hook cannot read never reaches hits(): a check that loads blocks it as unreadable.
        if (command.includes('$X') && /hits/.test(name)) continue;
        assert.match(result.stderr, /hook error, call blocked/, command);
        assert.match(result.stderr, reason, command);
      }
      assert.equal(run(dir, 'git status').status, 0, 'a command that sends nothing still runs');
    });
  }

  test('settings that cannot be read block what would go out', () => {
    const dir = sandbox('no-settings', [], {}, '{ not json');
    const result = run(dir, 'gh pr comment 5 --body "clean text"');
    assert.equal(result.status, 2);
    assert.match(result.stderr, /流程設定讀不到，無法知道要跑哪些出站內容檢查/);
    assert.equal(run(dir, 'git status').status, 0);
  });

  test('with no check set the text goes out, and stderr says so', () => {
    const dir = sandbox('none', []);
    for (const command of [`gh issue comment 5 --body-file ${dir}/raw.md`, 'gh issue comment 5 --body "$X"']) {
      const result = run(dir, command);
      assert.equal(result.status, 0, `${command}: ${result.stderr}`);
      assert.match(result.stderr, /沒有設定出站內容檢查/);
    }
    const quiet = run(dir, 'git status');
    assert.equal(quiet.status, 0);
    assert.equal(quiet.stderr, '', 'only a command that sends text says it');
  });
});

// --- Project rules (#1499): the data directory's name and the compose rules come from the settings ----
describe('project rules', () => {
  let tmp;
  const SETTINGS = JSON.parse(fs.readFileSync(path.join(__dirname, 'workflow.json'), 'utf8'));
  // A copy of the hook beside its settings loader, the given settings and modules.
  const sandbox = (name, change = {}, modules = {}, config = null) => {
    const dir = path.join(tmp, name);
    fs.mkdirSync(dir);
    for (const file of ['agent_guard.cjs', 'workflow_config.cjs', 'stock_lab_guard.cjs', 'quote_guard.cjs', 'quote_patterns.json']) {
      fs.copyFileSync(path.join(__dirname, file), path.join(dir, file));
    }
    const settings = { ...SETTINGS, ...change };
    for (const [key, value] of Object.entries(change)) if (value === undefined) delete settings[key];
    fs.writeFileSync(path.join(dir, 'workflow.json'), config ?? JSON.stringify(settings));
    for (const [file, text] of Object.entries(modules)) fs.writeFileSync(path.join(dir, file), text);
    return dir;
  };
  const run = (dir, input) =>
    spawnSync(process.execPath, [path.join(dir, 'agent_guard.cjs')], {
      input: JSON.stringify({ cwd: dir, ...(typeof input === 'string' ? bash(input) : input) }),
      encoding: 'utf8',
      env: { ...process.env, STOCK_COMPOSE_PROJECT: '' },
    });
  // Commands each docker rule reads (compose down -v, volume rm, system prune --volumes, the
  // compose project rule), all of them allowed by stock-lab's rules but the third.
  const DOCKER = ['docker compose -p task-1 down -v', 'docker volume rm t1_data', 'docker system prune --volumes', 'docker compose -p t1 up -d'];
  const REMOVE = 'rm -rf build';
  // A module that leaves a file when it is loaded.
  const marker = (dir) => path.join(dir, 'loaded');
  const MARKING = (dir) =>
    `require('fs').writeFileSync(${JSON.stringify(marker(dir))}, 'x'); module.exports = require('./stock_lab_guard.cjs');`;
  const GOOD = fs.readFileSync(path.join(__dirname, 'stock_lab_guard.cjs'), 'utf8');

  before(() => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'guard-project-')));
  });
  after(() => fs.rmSync(tmp, { recursive: true, force: true }));

  test("stock-lab's module gives the rules as before", () => {
    const dir = sandbox('stock-lab');
    for (const command of [DOCKER[0], DOCKER[1], DOCKER[3]]) assert.equal(run(dir, command).status, 0, command);
    for (const command of [DOCKER[2], 'docker compose -p stock-lab down -v', 'docker volume rm stock-lab_stock-data', 'docker compose -p x up -d']) {
      const result = run(dir, command);
      assert.equal(result.status, 2, command);
      assert.doesNotMatch(result.stderr, /hook error/, command);
    }
    assert.match(run(dir, 'docker compose -p x up -d').stderr, /tools\/compose\/test_project\.sh/);
    assert.match(run(dir, 'rm -rf ~/stock-lab-data').stderr, /不得刪資料目錄/);
  });

  test('the data directory rule reads data_dir_name and the variable workflow_config.cjs names', () => {
    const dir = sandbox('data-dir', { data_dir_name: 'other-data' });
    assert.equal(run(dir, 'rm -rf ~/other-data/logs').status, 2);
    assert.equal(run(dir, 'rm -rf "$STOCK_DATA_DIR"').status, 2);
    assert.equal(run(dir, 'rm -rf ~/stock-lab-data').status, 0, "another project's name is not this one's");
  });

  // AC-3: each way the settings or the module cannot be used blocks, with the reason.
  for (const [name, change, modules, config, reason] of [
    ['settings that cannot be read', {}, {}, '{ not json', /流程設定讀不到，無法知道專案規則.*不是有效的 JSON/],
    ['a module that does not exist', { guard_rules: 'bad' }, {}, null, /專案規則 bad 不能用.*bad\.cjs 不存在/],
    ['a module that fails to load', { guard_rules: 'bad' }, { 'bad.cjs': "throw new Error('boom at load');" }, null, /專案規則 bad 不能用.*載入失敗（boom at load）/],
    [
      'a module that lacks a part',
      { guard_rules: 'bad' },
      { 'bad.cjs': GOOD.replace('isTestProject, REASONS', 'REASONS') },
      null,
      /專案規則 bad 不能用.*缺少 isTestProject/,
    ],
    [
      'a module that throws',
      { guard_rules: 'bad' },
      { 'bad.cjs': GOOD.replace('TEST_PROJECT.test(name);', "{ throw new Error('boom in rule'); };") },
      null,
      /專案規則 bad 的 isTestProject 執行失敗.*boom in rule/,
    ],
    [
      'a module that answers in another shape',
      { guard_rules: 'bad' },
      { 'bad.cjs': GOOD.replace('[PRODUCTION(), env.STOCK_COMPOSE_PROJECT].filter(Boolean)', "'stock-lab'") },
      null,
      /專案規則 bad 的 productionProjects 回傳格式不對/,
    ],
    // #1503: the production project comes from workflow.json compose_project.
    ['settings without compose_project', { compose_project: undefined }, {}, null, /productionProjects 執行失敗.*沒有正式 compose project 名.*缺鍵 compose_project/],
    ['a compose_project that is no project name', { compose_project: 'Stock Lab' }, {}, null, /productionProjects 執行失敗.*compose_project 要是/],
  ]) {
    test(`${name} blocks every docker rule with the reason; other calls run`, () => {
      const dir = sandbox(name.replace(/\s/g, '-'), change, modules, config);
      // system prune --volumes asks a loaded module nothing more: it is blocked by the rule itself.
      const calls = /throws|shape|compose_project/.test(name) ? [DOCKER[0], DOCKER[1], DOCKER[3]] : DOCKER;
      for (const command of calls) {
        const result = run(dir, command);
        assert.equal(result.status, 2, `${command}: ${result.stderr}`);
        assert.match(result.stderr, /agent_guard: hook error, call blocked: /, command);
        assert.match(result.stderr, reason, command);
      }
      assert.equal(run(dir, 'git status').status, 0, 'git status');
      assert.equal(run(dir, { tool_name: 'Read', tool_input: { file_path: path.join(dir, 'workflow.json') } }).status, 0, 'Read');
    });
  }

  test('settings that cannot be read block a recursive removal too, and nothing else', () => {
    const dir = sandbox('no-settings-rm', {}, {}, '{ not json');
    const result = run(dir, REMOVE);
    assert.equal(result.status, 2);
    assert.match(result.stderr, /hook error, call blocked: 流程設定讀不到，無法知道資料目錄名，遞迴刪除一律擋下/);
    assert.equal(run(dir, 'rm build/x.txt').status, 0);
  });

  test('calls that need no project rule never load the module', () => {
    const dir = sandbox('lazy', { guard_rules: 'marking' });
    fs.writeFileSync(path.join(dir, 'marking.cjs'), MARKING(dir));
    for (const input of [
      'git status',
      REMOVE,
      'docker compose -p task-1 ps',
      'docker compose -p task-1 down',
      'docker volume ls',
      { tool_name: 'Read', tool_input: { file_path: path.join(dir, 'workflow.json') } },
      { tool_name: 'Write', tool_input: { file_path: path.join(dir, 'x.txt'), content: 'x' } },
    ]) {
      assert.equal(run(dir, input).status, 0, JSON.stringify(input));
      assert.ok(!fs.existsSync(marker(dir)), `loaded for ${JSON.stringify(input)}`);
    }
    assert.equal(run(dir, DOCKER[0]).status, 0);
    assert.ok(fs.existsSync(marker(dir)), 'a docker rule loads it');
  });

  // PR #1500 review must-fix 1: a lost line must not turn the rules that keep production's volumes off.
  test('a settings file without guard_rules blocks every docker rule', () => {
    const dir = sandbox('guard-rules-left-out', { guard_rules: undefined });
    for (const command of [...DOCKER, 'docker volume rm stock-lab_stock-data', REMOVE]) {
      const result = run(dir, command);
      assert.equal(result.status, 2, `${command}: ${result.stderr}`);
      assert.match(result.stderr, /agent_guard: hook error, call blocked: 流程設定讀不到.*缺鍵 guard_rules/, command);
    }
    assert.equal(run(dir, 'git status').status, 0);
  });

  test('with guard_rules null only the core rules run, and stderr says so', () => {
    const dir = sandbox('guard-rules-null', { guard_rules: null });
    for (const command of [...DOCKER, 'docker compose -p stock-lab down -v', 'docker volume rm stock-lab_stock-data', 'docker compose up -d']) {
      const result = run(dir, command);
      assert.equal(result.status, 0, `${command}: ${result.stderr}`);
      assert.match(result.stderr, /沒有設定專案規則（tools\/ops\/workflow\.json guard_rules 是 null）/, command);
    }
    const env = ['cat', '.env'].join(' ');
    for (const command of ['git clean -fdx', 'git stash', 'git push -f', 'rm -rf ~/stock-lab-data', env, 'cat <<EOF\n`x`\nEOF']) {
      assert.equal(run(dir, command).status, 2, command);
    }
    const quiet = run(dir, 'git status');
    assert.equal(quiet.status, 0);
    assert.equal(quiet.stderr, '', 'only a command a docker rule reads says it');
  });
});

test('Codex hooks route Bash, patches and index calls through the guard', () => {
  const { hooks } = JSON.parse(fs.readFileSync(path.join(ROOT, '.codex', 'hooks.json'), 'utf8'));
  for (const tool of ['Bash', 'apply_patch', 'mcp__codebase-memory-mcp__search_graph']) {
    assert.ok(hooks.PreToolUse.some(group => new RegExp(group.matcher).test(tool) &&
      group.hooks.some(hook => hook.command.includes('tools/ops/agent_guard.cjs'))));
  }
  assert.ok(hooks.PreCompact[0].hooks[0].command.includes('compact_hook.sh'));
  for (const event of ['UserPromptSubmit', 'Stop', 'SessionEnd']) {
    assert.ok(hooks[event][0].hooks[0].command.includes('turn_hook.cjs'));
  }
});

describe('orca worktree parent (#1600)', () => {
  const NO_PARENT = [
    'orca worktree create --repo id:r1 --name task-9-x --setup skip --json',
    'cd /repo && orca worktree create --name task-9-x',
    'ORCA_ENV=1 /Applications/Orca.app/Contents/Resources/bin/orca worktree create --name x',
    // dispatch.sh's own line without --no-parent, and the result taken into a variable (PR #1601 review).
    'out="$(orca worktree create --repo id:r --name task-9-x --setup skip --json)"',
    'wt=$(orca worktree create --repo id:r --name task-9-x --json)',
    'orca --environment local worktree create --name x',
  ];
  const PS_NO_PARENT = [
    'orca worktree create --name x',
    '$wt = orca worktree create --repo id:r --name x --json | ConvertFrom-Json',
    '$wt=orca worktree create --name x --json',
  ];
  const PARENT = [
    'orca worktree create --name x --no-parent --parent-worktree branch:master',
    'orca worktree create --name x --parent-worktree=path:/repo',
    'orca worktree create --name x --no-parent --parent-environment local',
    'orca worktree set --worktree path:/w --parent-worktree branch:master',
    'orca worktree set --worktree path:/w --parent-worktree=active',
  ];
  const ALLOWED = [
    'orca worktree create --repo id:r1 --name task-9-x --no-parent --setup skip --json',
    'orca worktree set --worktree path:/w --no-parent',
    'orca worktree set --worktree path:/w --display-name x',
    'orca worktree list --json',
    'orca worktree rm --worktree path:/w --force',
    'orca worktree create --help',
    'out="$(orca worktree create --repo id:r --name task-9-x --no-parent --setup skip --json)"',
    'wt=$(orca worktree create --name x --no-parent --json)',
    '$wt = orca worktree create --name x --no-parent --json',
    'orca terminal send --terminal t1 --text 不要用 orca worktree create',
    'gh issue comment 9 --body "改用 dispatch.sh，不要 orca worktree create --name x"',
    // Only mentioned, not run: the first word is not orca, or a heredoc body.
    'grep -n "orca worktree create" docs/WORKFLOW.md',
    "echo 'orca worktree create --name x'",
    "cat > /tmp/n.md <<'EOF'\norca worktree create --name x\nEOF",
    'bash tools/ops/dispatch.sh 9 x --task-file /tmp/t.md --provider codex',
  ];

  test('blocks a create without --no-parent and a create or set naming a parent', () => {
    for (const command of NO_PARENT) assert.match(commandDenial(command) || '', /沒帶 --no-parent.*dispatch\.sh.*--no-parent/, command);
    for (const command of PARENT) assert.match(commandDenial(command) || '', /--parent-worktree.*dispatch\.sh.*--no-parent/, command);
    for (const command of PS_NO_PARENT) assert.match(commandDenial(command, 'powershell') || '', /沒帶 --no-parent.*dispatch\.sh/, command);
    assert.match(commandDenial('& orca.exe worktree set --worktree path:C:/w --parent-worktree active', 'powershell') || '', /dispatch\.sh/);
  });

  test('passes --no-parent, other orca commands and text that only mentions the command', () => {
    for (const command of ALLOWED) assert.equal(commandDenial(command), null, command);
    assert.equal(commandDenial('$wt = orca worktree create --name x --no-parent --json', 'powershell'), null);
  });

  // Claude Code sends tool_name/tool_input; Codex sends the same keys plus its own fields
  // (session_id, turn_id, hook_event_name, model, tool_use_id) and runs shell commands as Bash.
  const claude = (command, tool = 'Bash') => ({ tool_name: tool, tool_input: { command } });
  const codex = (command) => ({
    session_id: 's1', turn_id: 't1', transcript_path: null, cwd: process.cwd(), hook_event_name: 'PreToolUse',
    model: 'gpt-5.5', permission_mode: 'default', tool_name: 'Bash', tool_use_id: 'call_1', tool_input: { command },
  });
  for (const [format, input] of [['Claude', claude], ['Codex', codex]]) {
    test(`${format} input: exit 2 naming dispatch.sh, exit 0 with --no-parent`, () => {
      for (const command of [NO_PARENT[0], PARENT[0], PARENT[3]]) {
        const result = hook(input(command));
        assert.equal(result.code, 2, command);
        assert.match(result.stderr, /^agent_guard: 擋下.*dispatch\.sh/, command);
      }
      for (const command of [ALLOWED[0], ALLOWED[1], ALLOWED[3]]) assert.equal(hook(input(command)).code, 0, command);
    });
  }
  test('Claude PowerShell input is blocked too', () => {
    assert.equal(hook(claude(NO_PARENT[0], 'PowerShell')).code, 2);
  });
});

// Retired coordinators (#1676): Orca restores a coordinator terminal that take_over.sh closed
// (`claude --resume`), and the session could patrol, overwrite the heartbeat and open another
// coordinator. take_over.sh appends the old session to <data>/logs/retired-coordinators.jsonl;
// every tool call of a session in it is refused, by session_id alone. The data directory is a
// temporary one (STOCK_DATA_DIR), never the real one.
describe('retired coordinator sessions', () => {
  let data;
  let logs;
  let env;
  const OLD = 'e1761e70-0000-4000-8000-000000000001';
  const NOW_ID = '50e127a4-0000-4000-8000-000000000002';
  const row = (old, next, handle = 'term_new') =>
    JSON.stringify({
      session_id: old,
      terminal_handle: 'term_old',
      successor_session_id: next,
      successor_terminal_handle: handle,
      retired_at: '2026-12-19T10:36:00Z',
    });
  const call = (sessionId, tool = bash('git status')) => (sessionId === undefined ? tool : { ...tool, session_id: sessionId });
  before(() => {
    data = fs.mkdtempSync(path.join(os.tmpdir(), 'guard-retired-'));
    logs = path.join(data, 'logs');
    fs.mkdirSync(logs);
    env = { ...process.env, STOCK_DATA_DIR: data };
  });
  after(() => fs.rmSync(data, { recursive: true, force: true }));
  const list = (text) => fs.writeFileSync(path.join(logs, 'retired-coordinators.jsonl'), text);
  const unlist = () => fs.rmSync(path.join(logs, 'retired-coordinators.jsonl'), { recursive: true, force: true });

  test('refuses every tool call of a retired session, naming the successor and the tab', () => {
    list(`${row(OLD, NOW_ID)}\n`);
    for (const tool of [
      bash('bash tools/ops/patrol.sh'),
      bash('git status'),
      { tool_name: 'Read', tool_input: { file_path: 'README.md' } },
      { tool_name: 'Monitor', tool_input: { command: 'true' } },
      { tool_name: 'mcp__codebase-memory-mcp__search_code', tool_input: { pattern: 'x' } },
    ]) {
      const result = hook(call(OLD, tool), env);
      assert.equal(result.code, 2, tool.tool_name);
      assert.match(result.stderr, /已換手退役.*term_new.*請關掉這個分頁/, tool.tool_name);
    }
  });

  test('the current coordinator (the successor in the list) is not refused', () => {
    list(`${row(OLD, NOW_ID)}\n`);
    assert.equal(hook(call(NOW_ID), env).code, 0);
  });

  test('a new coordinator that has not run take_over.sh yet is not refused', () => {
    // The heartbeat still names the old coordinator; only the list decides.
    fs.writeFileSync(
      path.join(logs, 'coordinator-heartbeat.json'),
      JSON.stringify({ session_id: NOW_ID, terminal_handle: 'term_now', written_at: '2026-12-19T10:00:00Z' }),
    );
    list(`${row(OLD, NOW_ID)}\n`);
    assert.equal(hook(call('9adde082-0000-4000-8000-000000000003', bash('bash tools/ops/take_over.sh term_now')), env).code, 0);
  });

  test('an engineer session, and input without a session id, are not refused', () => {
    list(`${row(OLD, NOW_ID)}\n`);
    assert.equal(hook(call('616e62d7-0000-4000-8000-000000000004'), env).code, 0);
    assert.equal(hook(call(undefined), env).code, 0);
    assert.equal(hook(call(''), env).code, 0);
    // The other rules still apply to it.
    assert.equal(hook(call('616e62d7-0000-4000-8000-000000000004', bash('git stash clear')), env).code, 2);
  });

  test('a list that does not exist or cannot be read refuses nothing and says so on one line', () => {
    unlist();
    let result = hook(call(OLD), env);
    assert.equal(result.code, 0);
    assert.match(result.stderr, /^agent_guard: 退役清單不存在，不擋：.*retired-coordinators\.jsonl\n$/);
    fs.mkdirSync(path.join(logs, 'retired-coordinators.jsonl'));
    result = hook(call(OLD), env);
    assert.equal(result.code, 0);
    assert.match(result.stderr, /^agent_guard: 退役清單讀不到，不擋：.*retired-coordinators\.jsonl/);
    assert.equal(result.stderr.trim().split('\n').length, 1);
    unlist();
  });

  // SessionStart (resume): the hook cannot end the session (Claude Code 2.1.353 runs the turn
  // after `continue: false`), so it only tells the user and the model; it never blocks.
  const start = (sessionId) => {
    const result = spawnSync(process.execPath, [SCRIPT], {
      input: JSON.stringify({ session_id: sessionId, hook_event_name: 'SessionStart', source: 'resume', cwd: ROOT }),
      encoding: 'utf8',
      env,
    });
    return { code: result.status, stdout: result.stdout, stderr: result.stderr };
  };
  test('SessionStart tells a resumed retired session and the user to close the tab, exit 0', () => {
    list(`${row(OLD, NOW_ID)}\n`);
    const result = start(OLD);
    assert.equal(result.code, 0);
    const out = JSON.parse(result.stdout);
    assert.match(out.systemMessage, /已換手退役.*term_new.*請關掉這個分頁/);
    assert.equal(out.hookSpecificOutput.hookEventName, 'SessionStart');
    assert.match(out.hookSpecificOutput.additionalContext, /不要呼叫任何工具/);
    for (const id of [NOW_ID, '616e62d7-0000-4000-8000-000000000004']) {
      const other = start(id);
      assert.equal(other.code, 0);
      assert.equal(other.stdout, '');
    }
    unlist();
    assert.deepEqual([start(OLD).code, start(OLD).stdout], [0, '']);
  });

  test('settings run the guard on SessionStart resume', () => {
    const settings = JSON.parse(fs.readFileSync(path.join(ROOT, '.claude', 'settings.json'), 'utf8'));
    const [entry] = settings.hooks.SessionStart;
    assert.equal(entry.matcher, 'resume');
    assert.equal(entry.hooks[0].command, 'node "$CLAUDE_PROJECT_DIR/tools/ops/agent_guard.cjs"');
  });

  test('a broken row refuses nothing by itself; the rows that can be read still count', () => {
    list(`{"session_id":\n[]\n{"session_id":7}\n${row(OLD, NOW_ID)}\n`);
    const old = hook(call(OLD), env);
    assert.equal(old.code, 2);
    const other = hook(call('616e62d7-0000-4000-8000-000000000004'), env);
    assert.equal(other.code, 0);
    assert.match(other.stderr, /^agent_guard: 退役清單有 3 列讀不懂，略過：/);
    unlist();
  });
});
