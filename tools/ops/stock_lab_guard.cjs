// stock-lab's rules for the PreToolUse hook (#1499; docs/ops/WORKFLOW_CONFIG.md「hook 的專案規則」):
// the compose project names agent_guard.cjs's docker rules judge by, and the reasons it gives.
// tools/ops/workflow.json guard_rules names this module; agent_guard.cjs loads it only for a
// command one of those rules reads (compose down -v, docker volume rm／prune, system prune
// --volumes, compose build／create／run／scale／up／watch) and blocks the call when it cannot be
// loaded, lacks a part, throws or answers in another shape. The rules themselves (which command
// counts, where the project name comes from) stay in agent_guard.cjs.
//
// - productionProjects(env): the names of production, never a test project: workflow.json
//   compose_project (#1503: the one close_task.sh and sweep.sh read) and STOCK_COMPOSE_PROJECT
//   (tools/ops/deploy.sh), as tools/compose/test_project.sh reads them. A compose_project that
//   is missing or bad throws (the hook then blocks).
// - isTestProject(name): the rule of test_project.sh: starts with t<n> or task-<n> (the task's,
//   docs/WORKFLOW.md 本機檢查) or has smoke as one of its words. Production is ruled out by the
//   hook before it asks.
// - REASONS: composeDown and volumeRemoval (the whole reason), composeCreate(verb) (what to write
//   instead, after the hook says which project it read).
'use strict';

const path = require('path');

// workflow.json compose_project, read once; throws when it cannot be used.
let production;
function PRODUCTION() {
  if (production) return production;
  const settings = require(path.join(__dirname, 'workflow_config.cjs')).load();
  if (!settings.compose_project) throw new Error(`沒有正式 compose project 名：${settings.docker_error}`);
  production = settings.compose_project;
  return production;
}
const TEST_PROJECT = /^(?:t\d+|task-\d+)(?:[-_][a-z0-9_-]*)?$|^(?=[a-z0-9][a-z0-9_-]*$)(?:.*[-_])?smoke(?:[-_].*)?$/;

const productionProjects = (env = process.env) => [PRODUCTION(), env.STOCK_COMPOSE_PROJECT].filter(Boolean);

const isTestProject = (name) => TEST_PROJECT.test(name);

const REASONS = {
  composeDown:
    'docker compose down -v／--volumes 會刪掉 project 的 named volume（正式 project 的 stock-data 就是正式 DB）；' +
    '只放行以 -p 明寫的測試 project（t<n>、task-<n> 開頭，或含 smoke 一詞），例如 docker compose -p task-<issue> down --volumes',
  volumeRemoval:
    'docker volume rm／volume prune／system prune --volumes 會刪 named volume（正式 project 的 stock-data 就是正式 DB）；' +
    'volume rm 只放行測試 project 的 volume（t<n>_、task-<n>_ 開頭，或 project 名含 smoke 一詞，例如 t342_stock-data），' +
    'volume prune 要加 --filter label=com.docker.compose.project=<測試 project>，system prune --volumes 一律擋',
  composeCreate: (verb) =>
    'project 要以 t<n>、task-<n> 開頭或含 smoke 一詞（tools/compose/test_project.sh），否則 close_task.sh 與 sweep.sh 清不掉、' +
    `docker volume rm 也會被擋（#976）。改寫成 docker compose -p t<pr> ${verb} …（或 -p task-<issue>），例如 docker compose -p t975 run --rm …；` +
    `正式 project 要寫明 -p ${PRODUCTION()}`,
};

module.exports = { productionProjects, isTestProject, REASONS };
