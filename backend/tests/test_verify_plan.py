"""tools/verify/verify_plan.py, which pages the CI verify job checks (Issue #245).

The rules live in the 驗證範圍 tables of the features files; these tests run
them on made-up change sets and keep the route table in step with
backend/app/api.py (every route mapped to a page or excluded with a reason).

Frontend cases run on a small frontend tree written to tmp_path, not on the
repository's frontend: the backend job does not run for frontend changes.  The
repository's frontend tables are checked by verify_plan.py itself, which the CI
verify job runs on every change.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API_SOURCE = (ROOT / "backend" / "app" / "api.py").read_text(encoding="utf-8")


def _load():
    spec = importlib.util.spec_from_file_location(
        "verify_plan", ROOT / "tools" / "verify" / "verify_plan.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_plan"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


verify_plan = _load()
RULES = verify_plan.load_rules()
ALL = list(verify_plan.PAGES)
FE = verify_plan.FRONTEND  # the frontend source directory, relative to the repository

# A frontend tree shaped like the real one: App.tsx and main.tsx are the shell;
# the view modules are the files the features tables list.
TREE = {
    "main.tsx": "import App from './App'\nimport './styles.css'\n",
    "App.tsx": (
        "import { Card } from './components/ui'\n"
        "import { HotGroupsSection } from './themes/ThemeViews'\n"
        "import { StockBarsChart } from './stock/StockBarsChart'\n"
        "import { NewsCard } from './news/NewsViews'\n"
        "import { TodayHeader } from './today/TodayViews'\n"
        "import { AiListSection } from './today/AiListSection'\n"
        "import { CandidateChart } from './today/CandidateChart'\n"
        "import { MarketPage } from './market/MarketPage'\n"
        "import { MainstreamChart } from './candidates/MainstreamChart'\n"
        "import { TodayListsSection } from './candidates/MainstreamViews'\n"
        "const StockPage = () => import('./stock/StockPage')\n"
        "const ComparePage = () => import('./compare/ComparePage')\n"
        "import { AddToCompareLink } from './compare/AddToCompare'\n"
        "const AiTracePage = () => import('./aiTrace/AiTracePage')\n"
        "const WorkbenchPage = () => import('./workbench/WorkbenchPage')\n"
        "import { WorkbenchLink } from './workbench/WorkbenchLink'\n"
    ),
    "styles.css": "body {}\n",
    "components/ui/index.ts": (
        "export { Card } from './Card'\nexport { ScoreBar } from './ScoreBar'\n"
    ),
    "components/ui/Card.tsx": "export const Card = 1\n",
    # Issue 654: the score bar and strength block, used by the today, themes and stocks pages.
    "components/ui/ScoreBar.tsx": "export const ScoreBar = 1\n",
    "themes/ThemeViews.tsx": (
        "import { readChartTheme } from '../stock/stockBars'\n"
        "import { WorkbenchLink } from '../workbench/WorkbenchLink'\n"
    ),
    "themes/themeBoards.test.tsx": "import { X } from './ThemeViews'\n",
    "stock/StockBarsChart.tsx": "import { bars } from './stockBars'\n",
    "today/CandidateChart.tsx": (
        "import { StockBarsChart } from '../stock/StockBarsChart'\n"
    ),
    "stock/StockHeader.tsx": (
        "import { quote } from './stockBars'\n"
        "import { AddToCompareLink } from '../compare/AddToCompare'\n"
    ),
    "stock/stockBars.ts": "export const bars = 1\n",
    "stock/StrategyBoardPanel.tsx": (
        "import { ScoreDetails } from '../candidates/CandidateViews'\n"
        "import { unmetText } from './strategyBoard'\n"
    ),
    "stock/strategyBoard.ts": "export const unmetText = 1\n",
    "stock/StockSummaryCard.tsx": (
        "import { LevelsCell } from './StrategyBoardPanel'\n"
        "import { stockVerdict } from './stockSummary'\n"
    ),
    "stock/stockSummary.ts": "import { unmetText } from './strategyBoard'\n",
    "stock/StockCutoffControl.tsx": "export const StockCutoffControl = 1\n",
    # Issue 1666: the stock page, out of App.tsx and loaded with its route.
    "stock/StockPage.tsx": (
        "import { StockHeader } from './StockHeader'\n"
        "import { StockSummaryCard } from './StockSummaryCard'\n"
    ),
    "news/NewsViews.tsx": "export const AiBadge = 1\n",
    "candidates/CandidateViews.tsx": (
        "import { AiBadge } from '../news/NewsViews'\n"
        "import { AddPlanButton } from '../tracking/TrackingViews'\n"
    ),
    # Issue 769: the today page's list switch and its second list (主流族群前 20), and that list's chart.
    "candidates/MainstreamViews.tsx": (
        "import { CandidatesSection } from './CandidateViews'\n"
        "import { H2Section } from './H2Views'\n"
        "import { X4Section } from './X4Views'\n"
        "import { mainstreamState } from './mainstream'\n"
        "import { ScreenList } from './ScreenList'\n"
    ),
    "candidates/mainstream.ts": "export const mainstreamState = 1\n",
    # Issue 882: the third list (接近年高前 20), its copy and the rows both lists share.
    "candidates/H2Views.tsx": (
        "import { h2State } from './h2'\nimport { ScreenList } from './ScreenList'\n"
        "import { RecentPicksList } from './RecentPicksViews'\n"
    ),
    "candidates/h2.ts": "export const h2State = 1\n",
    # #1019: the fourth list (盈餘殖利率前 20) and its copy.
    "candidates/X4Views.tsx": (
        "import { x4State } from './x4'\nimport { ScreenList } from './ScreenList'\n"
        "import { RecentPicksList } from './RecentPicksViews'\n"
    ),
    "candidates/x4.ts": "export const x4State = 1\n",
    # #1021: 近 60 日入選過 of the third and fourth lists.
    "candidates/RecentPicksViews.tsx": "import { recentPickRows } from './recentPicks'\n",
    "candidates/recentPicks.ts": "export const recentPickRows = 1\n",
    "candidates/ScreenList.tsx": (
        "import { Sparkline } from './CandidateViews'\n"
        "import { AddToCompareLink } from '../compare/AddToCompare'\n"
    ),
    "candidates/MainstreamChart.tsx": (
        "import { StockBarsChart } from '../stock/StockBarsChart'\n"
    ),
    "tracking/TrackingViews.tsx": (
        "import { planStatus } from './tracking'\n"
        "import { PlanTraceLink } from '../aiTrace/AiTraceLink'\n"
    ),
    "tracking/tracking.ts": "export const planStatus = 1\n",
    "today/TodayViews.tsx": (
        "import { Card } from '../components/ui'\n"
        "import { summaryItems } from '../market/marketOverview'\n"
    ),
    # Issue 1146: the AI list on the 今日名單 tab, mounted by App.tsx.
    "today/AiListSection.tsx": (
        "import { Card } from '../components/ui'\n"
        "import { aiListHead } from './aiList'\n"
        "import { AiTraceLink } from '../aiTrace/AiTraceLink'\n"
    ),
    "today/aiList.ts": "export const aiListHead = 1\n",
    # Issue 549: the market page belongs to the today page's features file.
    "market/MarketPage.tsx": "import { MarketOverviewPanel } from './MarketViews'\n",
    "market/MarketViews.tsx": (
        "import { available } from './marketOverview'\n"
        "import { StockBarsChart } from '../stock/StockBarsChart'\n"
    ),
    "market/marketOverview.ts": "import { isFiniteNumber } from '../stock/stockBars'\n",
    "actions/ActionViews.tsx": "import { actionKey } from './actionTiers'\n",
    "actions/actionTiers.ts": "export const actionKey = 1\n",
    "stock/stockTabs.ts": "export const STOCK_TABS = 1\n",
    "stock/StockFundamentalsPanel.tsx": (
        "import { Card } from '../components/ui'\n"
        "import { revenueText } from './stockFundamentals'\n"
    ),
    "stock/stockFundamentals.ts": "export const revenueText = 1\n",
    # #1670: the compare page, loaded with its route, and the entry the lists and the
    # stock header share.
    "compare/ComparePage.tsx": (
        "import { CompareTable } from './CompareTable'\n"
        "import { comparePath } from './compare'\n"
    ),
    "compare/CompareTable.tsx": "import { metricValueText } from './compare'\n",
    "compare/AddToCompare.tsx": "import { addToComparePath } from './compare'\n",
    "compare/compare.ts": "export const comparePath = 1\n",
    # #1671: the AI pick trace page, loaded with its route, and its entry in the AI
    # list and the AI tracking plan card.
    "aiTrace/AiTracePage.tsx": (
        "import { tracePath } from './aiTrace'\n"
        "import { aiLevelParts } from '../today/aiList'\n"
        "import { planStatus } from '../tracking/tracking'\n"
    ),
    "aiTrace/AiTraceLink.tsx": "import { tracePath } from './aiTrace'\n",
    "aiTrace/aiTrace.ts": "export const tracePath = 1\n",
    # #1711: the workbench page, loaded with its route, and its entry on the today
    # page's hot groups and the theme page's header.
    "workbench/WorkbenchPage.tsx": (
        "import { parseView } from './workbench'\n"
        "import { tracePath } from '../aiTrace/aiTrace'\n"
    ),
    "workbench/workbench.ts": "import { WORKBENCH_PATH } from './workbenchPath'\n",
    "workbench/WorkbenchLink.tsx": "import { workbenchPath } from './workbenchPath'\n",
    "workbench/workbenchPath.ts": "export const WORKBENCH_PATH = 1\n",
}


@pytest.fixture
def importers(tmp_path: Path) -> dict[str, set[str]]:
    for name, text in TREE.items():
        path = tmp_path / FE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return verify_plan.frontend_importers(tmp_path)


def plan(
    *paths: str, importers=None, api_source: str | None = API_SOURCE, api_lines=()
):
    return verify_plan.plan_for(
        list(paths), RULES, api_source, set(api_lines), importers or {}
    )


def route_lines(route: str, source: str = API_SOURCE) -> set[int]:
    """A line inside the function body of ``route`` (not its decorator)."""

    (statement,) = [s for s in verify_plan.api_statements(source) if s.route == route]
    return {statement.end}


# ---- AC-1: the page range of each kind of change ----


def test_single_frontend_page_verifies_only_that_page(importers):
    result = plan(FE + "today/TodayViews.tsx", importers=importers)
    assert result.pages == ["today"]


def test_the_second_today_list_verifies_the_today_page(importers):
    # Issue 769: the switch is imported by App.tsx, so without its row it would verify every page.
    for name in ("MainstreamViews.tsx", "mainstream.ts", "MainstreamChart.tsx"):
        assert plan(FE + "candidates/" + name, importers=importers).pages == ["today"]


def test_the_third_today_list_verifies_the_today_page(importers):
    # Issue 882: its view is listed; its copy and the shared rows reach the page through it.
    for name in ("H2Views.tsx", "h2.ts", "ScreenList.tsx"):
        assert plan(FE + "candidates/" + name, importers=importers).pages == ["today"]


def test_the_fourth_today_list_verifies_the_today_page(importers):
    # #1019: its view is listed; its copy reaches the page through it.
    for name in ("X4Views.tsx", "x4.ts"):
        assert plan(FE + "candidates/" + name, importers=importers).pages == ["today"]


def test_frontend_file_shared_by_some_pages_verifies_those_pages(importers):
    # The market page draws TAIEX with it too (Issue 549).
    result = plan(FE + "stock/StockBarsChart.tsx", importers=importers)
    assert result.pages == ["today", "stocks", "actions"]
    # Not listed: the pages of the listed files importing it.
    result = plan(FE + "stock/stockBars.ts", importers=importers)
    assert result.pages == ["today", "themes", "stocks", "actions"]


def test_api_endpoint_verifies_the_pages_that_use_it():
    lines = route_lines("GET /candidates")
    assert plan("backend/app/api.py", api_lines=lines).pages == ["today"]
    lines = route_lines("GET /themes/{theme_id}/members")
    assert plan("backend/app/api.py", api_lines=lines).pages == ["themes"]
    # The market page's TAIEX chart reads it too (Issue 549).
    lines = route_lines("GET /stocks/{exchange}/{symbol}/bars")
    assert plan("backend/app/api.py", api_lines=lines).pages == [
        "today",
        "stocks",
        "actions",
    ]


def test_api_route_not_on_a_page_is_not_verified():
    result = plan("backend/app/api.py", api_lines=route_lines("GET /coverage"))
    assert result.pages == []
    assert "不屬於五頁" in result.files[0][2]


SOURCE = '''"""A small api.py."""
from fastapi import APIRouter

router = APIRouter()
LIMIT = 10


def helper():
    return LIMIT


@router.get("/candidates")
def candidates():
    return helper()


@router.get("/stocks")
def stocks():
    candidates = 1  # a local named like another route is not that route
    return candidates


@router.get("/health")
def health():
    return 1
'''


def line_of(text: str, source: str = SOURCE) -> int:
    return source.splitlines().index(text) + 1


def test_api_helper_change_reaches_the_routes_that_use_it():
    assert verify_plan.touched_routes(SOURCE, {line_of("LIMIT = 10")}) == {
        "GET /candidates": {"LIMIT"}
    }
    lines = [line_of("    return LIMIT")]
    assert plan("backend/app/api.py", api_source=SOURCE, api_lines=lines).pages == [
        "today"
    ]


def test_api_route_change_does_not_reach_a_local_of_the_same_name():
    lines = {line_of("    return helper()")}
    assert set(verify_plan.touched_routes(SOURCE, lines)) == {"GET /candidates"}


def test_api_router_change_reaches_every_route():
    touched = verify_plan.touched_routes(SOURCE, {line_of("router = APIRouter()")})
    assert set(touched) == {"GET /candidates", "GET /stocks", "GET /health"}


def test_api_import_change_reaches_the_routes_through_the_router():
    result = plan("backend/app/api.py", api_source=SOURCE, api_lines=[2])
    assert result.pages == ["today", "stocks"]


def test_api_change_outside_routes_is_not_verified():
    # The module docstring and the blank line after the import.
    result = plan("backend/app/api.py", api_source=SOURCE, api_lines=[1, 3])
    assert result.pages == []


def test_api_deletion_marks_the_lines_around_it():
    diff = "@@ -10,3 +9,0 @@\n-a\n-b\n-c\n@@ -20 +18,2 @@\n+x\n+y\n"
    assert verify_plan.changed_lines(diff) == {9, 10, 18, 19}


def test_api_deleted_verifies_every_page():
    assert plan("backend/app/api.py", api_source=None).pages == ALL


def test_style_and_shared_component_verify_every_page(importers):
    for name in (
        "styles.css",
        "components/ui/Card.tsx",
        "components/ui/ScoreBar.tsx",
        "components/ui/index.ts",
        "App.tsx",
        "main.tsx",
    ):
        assert plan(FE + name, importers=importers).pages == ALL, name


def test_frontend_file_nothing_imports_verifies_every_page(importers):
    assert plan(FE + "styles/tokens.css", importers=importers).pages == ALL


def test_worker_schema_and_unlisted_paths_verify_every_page():
    for path in (
        "backend/worker/cli.py",
        "backend/app/scoring.py",
        "backend/alembic/versions/0099_new.py",
        "backend/requirements.txt",
        "somewhere/new.txt",
    ):
        assert plan(path).pages == ALL, path


def test_verify_tools_verify_every_page():
    for path in (
        "tools/verify/page_checks.py",
        "tools/verify/verify_plan.py",
        ".claude/skills/verify-stock-lab/features/today.md",
        ".claude/skills/verify-stock-lab/db_facts.py",
        "tools/ops/screenshot.cjs",
        ".github/workflows/ci.yml",
    ):
        assert plan(path).pages == ALL, path


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_nightly_and_manual_runs_verify_every_page(event, tmp_path):
    # #251: master's nightly run checks all five pages whatever its last push changed.
    assert verify_plan.plan_for_event(event).pages == ALL
    output = tmp_path / "output"
    assert (
        verify_plan.main(
            ["--base", "0" * 40, "--event", event, "--output", str(output)]
        )
        == 0
    )
    assert output.read_text(encoding="utf-8") == f"pages={','.join(ALL)}\n"


def test_pull_requests_and_pushes_follow_the_diff():
    for event in ("pull_request", "push", ""):
        assert verify_plan.plan_for_event(event) is None


def test_docs_and_tests_only_are_not_verified(importers):
    result = plan(
        "docs/WORKFLOW.md",
        "AGENTS.md",
        "backend/tests/test_api.py",
        FE + "themes/themeBoards.test.tsx",
        FE + "news/news.fixtures.ts",
        "tools/ci/checks.py",
        "docs/templates/pull-request.md",
        importers=importers,
    )
    assert result.pages == []
    assert {scope for _, scope, _ in result.files} == {"不驗"}


def test_plan_names_a_reason_for_each_page(importers):
    result = plan(
        FE + "today/TodayViews.tsx",
        "backend/app/api.py",
        importers=importers,
        api_lines=route_lines("GET /themes/{theme_id}/members"),
    )
    assert result.pages == ["today", "themes"]
    text = verify_plan.markdown(result, "- head")
    assert "| 今日名單 `/` | `" + FE + "today/TodayViews.tsx` |" in text
    route = "`backend/app/api.py` `GET /themes/{theme_id}/members`"
    assert "| 族群 `/themes` | " + route + " |" in text
    assert "- 範圍：不驗" in verify_plan.markdown(plan("docs/a.md"), "- head")


def test_glob_patterns():
    def match(pattern: str, path: str) -> bool:
        return bool(verify_plan.glob_regex(pattern).match(path))

    assert match("**/*.md", "AGENTS.md") and match("**/*.md", "docs/a/b.md")
    assert match("src/**/*.test.ts", "src/a.test.ts")
    assert match("src/**/*.test.ts", "src/x/y/a.test.ts")
    assert not match("src/*.ts", "src/x/a.ts")
    assert not match("docs/**", "docsx/a.md")


# ---- the tables stay in step with the code ----


def test_every_api_route_is_on_a_page_or_excluded():
    problems = verify_plan.route_problems(API_SOURCE, RULES)
    assert problems == [], "\n".join(problems)


def test_route_problems_names_an_unmapped_route():
    source = (
        API_SOURCE + '\n\n@router.get("/new-thing")\ndef new_thing():\n    return 1\n'
    )
    assert (
        "route `GET /new-thing` 沒有列在任何 features 檔的驗證範圍，"
        "也不在 README 的「不屬於五頁的 route」"
    ) in verify_plan.route_problems(source, RULES)


def test_api_routes_match_the_router():
    """The decorators verify_plan reads are every route FastAPI serves."""

    from app.api import API_PREFIX, router

    served = {
        f"{method} {route.path.removeprefix(API_PREFIX)}"
        for route in router.routes
        for method in route.methods - {"HEAD", "OPTIONS"}
    }
    assert served == set(verify_plan.api_routes(API_SOURCE))


def test_frontend_tables_match_the_tree(importers, tmp_path):
    assert verify_plan.frontend_problems(RULES, importers, tmp_path) == []


def test_frontend_problems_name_a_missing_page_and_a_missing_file(importers, tmp_path):
    rules = verify_plan.load_rules()
    rules.frontend[FE + "news/NewsViews.tsx"] = {"news"}
    rules.frontend[FE + "gone.tsx"] = {"news"}
    problems = verify_plan.frontend_problems(rules, importers, tmp_path)
    assert f"驗證範圍列了前端檔 `{FE}gone.tsx`，檔案不存在" in problems
    assert (
        f"前端檔 `{FE}news/NewsViews.tsx` 被 `{FE}candidates/CandidateViews.tsx` "
        "import，驗證範圍少了 today、stocks、actions"
    ) in problems
