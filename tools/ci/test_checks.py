"""Test routing without running product services or writing fixtures."""

import contextlib
import io
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

import pr_live
from checks import (
    ROOT,
    ac_results,
    anchors,
    change_flags,
    changed_paths,
    documentation_errors,
    heading_slug,
    high_risk,
    markdown_errors,
    owns_errors,
    path_matches,
    pr_changes,
    pr_errors,
)
from stock_lab_checks import (
    HIGH_RISK_PATHS,
    LINT_COMMANDS,
    RUNTIME_PATHS,
    WINDOWS_SCRIPT,
    repository_errors,
    CASH_ENGINES,
    CASH_KNOWN,
    CASH_WRAPPERS,
    RESEARCH_OWN_URIS,
    no_cash_errors,
    research_read_errors,
    research_tool_errors,
    signal_wait_errors,
    topic_index_errors,
    windows_runtime_errors,
)


class RoutingTests(unittest.TestCase):
    def test_docs_only_skips_product_jobs(self):
        self.assertEqual(
            change_flags(["docs/ROADMAP.md", "README.md"]),
            {"python": False, "frontend": False},
        )

    def test_frontend_change(self):
        self.assertEqual(
            change_flags(["frontend/scripts/ci-test.cjs"]),
            {"python": False, "frontend": True},
        )
        self.assertEqual(
            change_flags(["frontend/src/App.tsx"]), {"python": False, "frontend": True}
        )

    def test_backend_also_checks_frontend_contracts(self):
        self.assertEqual(
            change_flags(["backend/app/example.py"]), {"python": True, "frontend": True}
        )

    def test_shared_runner_and_workflow_require_both(self):
        for name in [
            "tools/ci/checks.py",
            ".github/workflows/ci.yml",
            "tools/deleted-runner.py",
        ]:
            self.assertTrue(all(change_flags([name]).values()))

    def test_product_markdown_skips_product_jobs(self):
        for name in [
            "frontend/README.md",
            "backend/README.md",
            "tools/README.md",
            "frontend/NOTES.MD",
        ]:
            self.assertEqual(
                change_flags([name]), {"python": False, "frontend": False}, name
            )

    def test_the_llm_prompts_require_python(self):
        # The worker reads them and backend tests pin their SHA-256 (PR #1151 review).
        # So are the ones of the weekly process check (#1762).
        for folder in ("backend/worker/prompts", "tools/ops/prompts"):
            self.assertTrue(list((ROOT / folder).glob("*.md")), folder)
        for path in [
            *(ROOT / "backend/worker/prompts").glob("*.md"),
            *(ROOT / "tools/ops/prompts").glob("*.md"),
        ]:
            name = path.relative_to(ROOT).as_posix()
            self.assertEqual(
                change_flags([name]), {"python": True, "frontend": False}, name
            )

    def test_markdown_does_not_hide_product_code(self):
        self.assertEqual(
            change_flags(["frontend/README.md", "frontend/scripts/ci-test.cjs"]),
            {"python": False, "frontend": True},
        )
        self.assertEqual(
            change_flags(["frontend/README.md", "frontend/src/App.tsx"]),
            {"python": False, "frontend": True},
        )
        self.assertEqual(
            change_flags(["backend/README.md", "backend/app/example.py"]),
            {"python": True, "frontend": True},
        )

    def test_shared_markdown_still_requires_both(self):
        for name in ["tools/ci/README.md", ".github/workflows/README.md"]:
            self.assertEqual(
                change_flags([name]), {"python": True, "frontend": True}, name
            )

    def test_the_image_build_context_requires_python(self):
        # The docker job runs with the python flag (#333 review S4).
        self.assertEqual(
            change_flags([".dockerignore"]), {"python": True, "frontend": False}
        )
        self.assertTrue(change_flags(["backend/Dockerfile"])["python"])

    def test_the_compose_files_require_python(self):
        # The compose job runs with the python or the frontend flag (#335).
        for name in ["docker-compose.yml", "docker-compose.dev.yml"]:
            self.assertEqual(
                change_flags([name]), {"python": True, "frontend": False}, name
            )

    def test_dependency_constraints_require_python(self):
        self.assertTrue(
            change_flags(["backend/validation-requirements.lock.txt"])["python"]
        )

    def test_unread_frontend_and_docs_paths_stay_out_of_python(self):
        for name in [
            "frontend/src/App.tsx",
            "frontend/src/api.ts",
            "frontend/package.json",
            "frontend/pnpm-lock.yaml",
            "frontend/vite.config.ts",
            "frontend/scripts/ci-test.cjs",
            "frontend/src/NOTES.md",
            "docs/ROADMAP.md",
            "docs/DATA_SOURCES.md",
            "docs/INDUSTRY_CLASSIFICATION.md",
        ]:
            self.assertFalse(change_flags([name])["python"], name)

    def test_frontend_files_literally_read_by_backend_tests_require_python(self):
        # Principle: whatever backend/tests reads from the working tree must run the backend job.
        # node_modules is installed from package.json and pnpm-lock.yaml, which are routed above.
        read = set()
        for path in sorted((ROOT / "backend/tests").glob("*.py")):
            read.update(
                re.findall(
                    r"frontend/(?!node_modules)[\w./-]+",
                    path.read_text(encoding="utf-8"),
                )
            )
        for name in sorted(read):
            self.assertTrue(change_flags([name])["python"], name)

    def test_docs_read_by_backend_tests_require_python(self):
        for path in sorted((ROOT / "backend/tests").glob("*.py")):
            for parts in re.findall(
                r'"docs"((?: / "[\w.-]+")+)', path.read_text(encoding="utf-8")
            ):
                name = "/".join(re.findall(r'"([\w.-]+)"', parts))
                self.assertTrue(change_flags([f"docs/{name}"])["python"], name)
        self.assertTrue(change_flags(["docs/ops/SETUP.md"])["python"])

    def test_links(self):
        self.assertEqual(
            markdown_errors(
                "README.md",
                "# X\n[ok](docs/ROADMAP.md) [web](https://example.com) [anchor](#x)",
            ),
            [],
        )
        self.assertEqual(
            len(markdown_errors("README.md", "[bad](nonexistent-ci-link-target.md)")), 1
        )

    def test_missing_links_with_titles(self):
        for title in ['"title"', "'title'", "(title)"]:
            self.assertEqual(
                len(
                    markdown_errors(
                        "README.md", f"[bad](nonexistent-ci-link-target.md {title})"
                    )
                ),
                1,
            )

    def test_reference_links_and_footnotes(self):
        self.assertEqual(
            len(
                markdown_errors(
                    "README.md",
                    "[bad][missing]\n\n[missing]: nonexistent-ci-link-target.md 'title'",
                )
            ),
            1,
        )
        self.assertEqual(
            markdown_errors("README.md", "[^note]: This is prose, not a link."), []
        )

    def test_fenced_examples_are_not_links(self):
        self.assertEqual(
            markdown_errors(
                "README.md", "```md\n[example](nonexistent-ci-link-target.md)\n```"
            ),
            [],
        )
        # A fence indented under a list item is still a fence.
        self.assertEqual(
            markdown_errors(
                "README.md",
                "1. Step\n\n   ```text\n   [x](nonexistent-ci-link-target.md)\n   ```",
            ),
            [],
        )


class AnchorTests(unittest.TestCase):
    def test_slugs_of_headings_the_docs_link_to(self):
        # Each heading as written in docs/, and the anchor an existing link uses for it.
        for heading, anchor in [
            ("V1 範圍基線（2026-10-17 核定）", "v1-範圍基線2026-10-17-核定"),  # ROADMAP
            ("統籌 session", "統籌-session"),  # COORDINATOR
            ("Review 與合併", "review-與合併"),  # WORKFLOW
            (
                "daily／news 工作的註冊與管理",
                "dailynews-工作的註冊與管理",
            ),  # ops/platform/windows
            (
                "資料庫、migration 與 readiness",
                "資料庫migration-與-readiness",
            ),  # ops/SETUP
            ("8.1 今日／個股清單壓縮卡", "81-今日個股清單壓縮卡"),  # UI_COPY_SPEC
            ("8.4 數值表格、單位與空白", "84-數值表格單位與空白"),  # UI_COPY_SPEC
            ("價位、ETF 與生命週期", "價位etf-與生命週期"),  # spec/README
            ("strategy_levels_v1", "strategy_levels_v1"),  # spec/strategy_levels
            ("策略框架與 registry", "策略框架與-registry"),  # spec/README
        ]:
            self.assertEqual(heading_slug(heading), anchor, heading)

    def test_inline_markup_leaves_its_text(self):
        self.assertEqual(
            heading_slug("`breakout_v1` 與 [連結](x.md)"), "breakout_v1-與-連結"
        )
        self.assertEqual(heading_slug('<a id="x"></a>A／B'), "ab")

    def test_repeated_headings_html_ids_and_fences(self):
        text = '# 限制\n## 限制\n<a id="action-merge"></a>\n```md\n# 範例\n```\n'
        self.assertEqual(anchors(text), {"限制", "限制-1", "action-merge"})

    def test_anchors_into_markdown_files(self):
        roadmap = "docs/ROADMAP.md#v1-範圍基線2026-10-17-核定"
        self.assertEqual(
            markdown_errors(
                "README.md",
                f"[a]({roadmap}) [b](docs/COORDINATOR.md#%E7%B5%B1%E7%B1%8C-session) "
                "[c](tools/ci/checks.py#L1) [d](docs/PRODUCT_SPEC.md#action-merge)",
            ),
            [],
        )
        self.assertEqual(
            markdown_errors(
                "README.md", "[a](docs/ROADMAP.md#v1-範圍基線) [b](#nowhere)"
            ),
            [
                "README.md: no heading makes the anchor of docs/ROADMAP.md#v1-範圍基線",
                "README.md: no heading makes the anchor of #nowhere",
            ],
        )

    def test_absolute_links_into_master(self):
        repo = "https://github.com/YiCheng0608/stock-lab"
        self.assertEqual(
            markdown_errors(
                "docs/x.md",
                f"[a]({repo}/blob/master/docs/COORDINATOR.md#統籌-session) "
                f"[b]({repo}/tree/master/tools/ci) [c]({repo}/blob/pr-assets/gone.png) "
                f"[d]({repo}/issues/312)",
            ),
            [],
        )
        self.assertEqual(
            len(
                markdown_errors(
                    "docs/x.md",
                    f"[a]({repo}/blob/master/docs/GONE.md) "
                    f"[b]({repo}/blob/master/docs/ROADMAP.md#gone)",
                )
            ),
            2,
        )

    def test_every_document_link_and_owns_line_holds(self):
        self.assertEqual(documentation_errors(), [])


class OwnsTests(unittest.TestCase):
    def test_every_doc_has_an_owns_line(self):
        docs = sorted(p.name for p in (ROOT / "docs").glob("*.md"))
        self.assertTrue(docs)
        for name in [f"docs/{d}" for d in docs] + ["AGENTS.md"]:
            first = (ROOT / name).read_text(encoding="utf-8").split("\n", 1)[0]
            self.assertTrue(first.startswith("<!-- owns: "), name)

    def test_missing_empty_and_repeated_concepts(self):
        self.assertEqual(
            owns_errors(
                {
                    "AGENTS.md": "<!-- owns: 角色、流程變更 -->\n# A",
                    "docs/a.md": "# A\n<!-- owns: x -->",
                    "docs/b.md": "<!-- owns: 排程, Review -->\n",
                    "docs/c.md": "<!-- owns: review、、流程變更 -->\n",
                }
            ),
            [
                "docs/a.md: the first line is not <!-- owns: <concepts> -->",
                "docs/c.md: concept 'review' already owned by docs/b.md",
                "docs/c.md: empty concept in the owns line",
                "docs/c.md: concept '流程變更' already owned by AGENTS.md",
            ],
        )


class LintTests(unittest.TestCase):
    def test_lint_covers_whole_backend_and_tools_with_repository_settings(self):
        self.assertEqual(
            [command[:2] for command in LINT_COMMANDS],
            [("ruff", "check"), ("ruff", "format")],
        )
        self.assertIn("--check", LINT_COMMANDS[1])
        for command in LINT_COMMANDS:
            self.assertEqual(command[-2:], ("backend", "tools"))
            self.assertNotIn("--isolated", command)
            self.assertFalse(
                any(
                    arg.startswith(("--select", "--ignore", "--config"))
                    for arg in command
                ),
                command,
            )
        self.assertTrue((ROOT / "ruff.toml").is_file())

    def test_the_backend_image_has_the_repository_job_tools(self):
        """The local checks run in the backend image (#339) with the pins CI's repository
        job installs."""

        def pins(path: str) -> list[list[str]]:
            text = (ROOT / path).read_text(encoding="utf-8")
            return [
                re.findall(r"\S+==\S+", line)
                for line in text.splitlines()
                if "pip install" in line and "ruff==" in line
            ]

        ci = pins(".github/workflows/ci.yml")
        self.assertEqual(len(ci), 1, ci)
        self.assertIn("PyYAML==6.0.3", ci[0])
        self.assertEqual(pins("backend/Dockerfile"), ci)


# Real merged PRs (body, changed paths, labels, non-merge commit messages) from the GitHub API.
SAMPLES = json.loads((ROOT / "tools/ci/pr_samples.json").read_text(encoding="utf-8"))
GOOD_BODY = """Closes #12

## 怎麼驗證

- [x] AC 逐條結果：
  - AC-1：`pytest tests/test_x.py`／3 passed／2026-10-16
  - AC-2：[留言](https://github.com/o/r/issues/12#issuecomment-1)

![desktop](https://example.com/a.png)

## 欄位

- 會過期的記憶：無
"""
API = ["backend/app/api.py"]
# The samples were merged before rule f (#705); sample() adds the line they lack.
STALE_MEMORY_NONE = "\n- 會過期的記憶：無\n"


def rules(errors: list[str]) -> list[str]:
    return sorted({error.split(":", 1)[0] for error in errors})


class PrGateTests(unittest.TestCase):
    def check(self, body=GOOD_BODY, paths=(), labels=(), commits=None):
        return pr_errors(body, list(paths), list(labels), commits or {"a" * 40: "x"})

    def sample(self, number, labels=None, stale_memory=STALE_MEMORY_NONE):
        sample = SAMPLES[number]
        return pr_errors(
            sample["body"] + stale_memory,
            sample["paths"],
            sample["labels"] if labels is None else labels,
            sample["commits"],
        )

    def test_pr_209_passes_every_rule(self):
        self.assertEqual(self.sample("209"), [])

    def test_f_a_product_change_names_its_stale_memories(self):
        self.assertEqual(self.check(paths=API), [])
        for filled in (
            "- 會過期的記憶：`memory-upkeep-rule.md` 改成指向 COORDINATOR「記憶」",
            "- **會過期的記憶**: 無",
            "- 會過期的記憶：\n  - `a.md` 刪除\n  - `b.md` 併入 `c.md`",
        ):
            body = GOOD_BODY.replace("- 會過期的記憶：無", filled)
            self.assertEqual(self.check(body, API), [], filled)
        for empty in (
            "- 會過期的記憶：",
            "- 會過期的記憶： ／",
            "- 會過期的記憶：<!-- x -->",
        ):
            body = GOOD_BODY.replace("- 會過期的記憶：無", empty)
            errors = self.check(body, API)
            self.assertEqual(rules(errors), ["f"], empty)
            self.assertIn("「會過期的記憶」 is empty", errors[0])
            self.assertIn("'- 會過期的記憶：無'", errors[0])
        # Prose naming the field is not the field; a heading is not a list line.
        for missing in ("", "本文要寫會過期的記憶：無", "## 會過期的記憶：無"):
            body = GOOD_BODY.replace("- 會過期的記憶：無", missing)
            errors = self.check(body, API)
            self.assertEqual(rules(errors), ["f"], missing)
            self.assertIn("no 「會過期的記憶」 line", errors[0])
            self.assertIn("'- 會過期的記憶：無'", errors[0])

    def test_g_an_unmasked_fugle_quote_in_the_body_fails(self):
        """#834: the body as GitHub keeps it, HTML comments included; the error names
        the line and the pattern, never the quote. The numbers are the fixture's."""
        raw = "2618 觸及規則進場價 47.75（10:03 前後；10:02:41 成交 47.80）\n"
        masked = raw.replace("10:02:41 成交 47.80", "<時間> 成交 <價>")
        self.assertEqual(self.check(GOOD_BODY + masked, API), [])
        for body in (GOOD_BODY + raw, GOOD_BODY + f"<!-- {raw} -->", raw + GOOD_BODY):
            errors = self.check(body, ["docs/ROADMAP.md"])
            self.assertEqual(rules(errors), ["g"], body)
            self.assertIn("template:trade", errors[0])
            self.assertNotIn("47.80", errors[0])
        self.assertIn("line 1 ", self.check(raw + GOOD_BODY)[0])
        quotes = '{"bids": [{"price": 47.75}]}\n漲停鎖住（委買 200.00'
        errors = self.check(GOOD_BODY + quotes)
        self.assertEqual(
            sorted(error.split("(")[1].split(")")[0] for error in errors),
            ["field:bids", "template:bid"],
        )

    def test_f_applies_only_when_a_does(self):
        body = GOOD_BODY.replace("- 會過期的記憶：無", "")
        self.assertEqual(self.check(body, ["docs/ROADMAP.md"]), [])
        self.assertEqual(self.check(body, ["tools/ci/checks.py"]), [])
        self.assertEqual(
            rules(self.check(body, ["tools/ops/memory_check.py"])), ["d", "f"]
        )

    def test_pr_223_fails_only_d(self):
        paths = SAMPLES["223"]["paths"]
        self.assertIn("backend/alembic/versions/0016_group_score_archive.py", paths)
        self.assertIn("backend/worker/pipeline.py", paths)
        errors = self.sample("223")
        self.assertEqual(rules(errors), ["d"], errors)
        self.assertEqual(self.sample("223", labels=["independent-review"]), [])
        # As merged, before rule f (#705): f fails as well.
        unfilled = self.sample("223", ["independent-review"], stale_memory="")
        self.assertEqual(rules(unfilled), ["f"])

    def test_a_product_change_needs_closes(self):
        self.assertEqual(self.check(paths=API), [])
        body = GOOD_BODY.replace("Closes #12", "Part of #12")
        self.assertEqual(rules(self.check(body, API)), ["a"])
        # The template placeholder is not a closing reference.
        body = GOOD_BODY.replace("Closes #12", "Closes #<issue>")
        self.assertEqual(rules(self.check(body, API)), ["a"])

    def test_a_applies_to_product_and_high_risk_paths_only(self):
        body = GOOD_BODY.replace("Closes #12", "")
        for path in [
            "backend/app/api.py",
            "backend/worker/cli.py",
            "backend/alembic/env.py",
            "backend/data/x.json",
            "frontend/src/App.tsx",
            "tools/ops/watchdog.sh",
            "tools/Invoke-WorkerJob.ps1",
        ]:
            self.assertIn("a", rules(self.check(body, [path])), path)
        for path in [
            "docs/ROADMAP.md",
            "backend/tests/test_api.py",
            "frontend/src/search.test.ts",
            "frontend/src/news/news.test.tsx",
            "frontend/scripts/ci-test.cjs",
            "tools/ci/checks.py",
            ".github/workflows/ci.yml",
        ]:
            self.assertEqual(self.check(body, [path]), [], path)

    def test_b_every_ac_needs_a_result(self):
        body = GOOD_BODY.replace(
            "  - AC-2：[留言](https://github.com/o/r/issues/12#issuecomment-1)",
            "  - AC-2：\n  - **AC-3**： ／ ／",
        )
        errors = self.check(body, API)
        self.assertEqual(rules(errors), ["b"])
        self.assertEqual(
            [e for e in errors if "AC-2" in e or "AC-3" in e], errors, errors
        )
        self.assertEqual(len(errors), 2, errors)

    def test_b_result_may_be_nested_under_the_item(self):
        body = GOOD_BODY.replace(
            "  - AC-2：[留言](https://github.com/o/r/issues/12#issuecomment-1)",
            "  - **AC-2**：\n    - 副本讀回 820 列\n  - AC-3：\n\n    ```\n    ok\n    ```",
        )
        self.assertEqual(ac_results(body).keys(), {"AC-1", "AC-2", "AC-3"})
        self.assertEqual(self.check(body, API), [])

    def test_b_template_guidance_and_empty_template_lines_fail(self):
        body = (
            "Closes #12\n\n- AC 逐條結果：\n"
            "  <!-- 每條一行：AC-n：命令或查詢／輸出或連結／資料日期 -->\n"
            "  - AC-1：\n  - AC-2：\n"
        )
        self.assertEqual(rules(self.check(body, ["docs/x.md"])), ["b"])
        self.assertEqual(len(self.check(body, ["docs/x.md"])), 2)

    def test_b_section_required_only_when_a_applies(self):
        body = "Closes #12\n\n## 做了什麼\n\n- 會過期的記憶：無\n"
        self.assertEqual(rules(self.check(body, API)), ["b"])
        self.assertEqual(self.check(body, ["docs/ROADMAP.md"]), [])
        listed_nothing = body + "\n- [x] AC 逐條結果：不適用\n"
        self.assertEqual(rules(self.check(listed_nothing, API)), ["b"])
        self.assertEqual(self.check(listed_nothing, ["docs/ROADMAP.md"]), [])

    def test_unfilled_template_fails_and_filled_template_passes(self):
        template = (ROOT / "docs/templates/pull-request.md").read_text(encoding="utf-8")
        errors = self.check(template, API)
        self.assertEqual(rules(errors), ["a", "b", "f"], errors)
        # no Closes, AC-1..3 empty, 會過期的記憶 empty (#705)
        self.assertEqual(len(errors), 5, errors)
        filled = template.replace("#<issue>", "#12").replace(
            "- 會過期的記憶：", "- 會過期的記憶：無"
        )
        for n in (1, 2, 3):
            filled = filled.replace(
                f"  - AC-{n}：\n", f"  - AC-{n}：`pytest -k x`／1 passed／無\n"
            )
        self.assertEqual(self.check(filled, API), [])

    def test_b_prose_naming_the_section_is_not_the_section(self):
        body = "## 做了什麼\n\n- b. 「AC 逐條結果」區每條要有內容\n\n" + GOOD_BODY
        self.assertEqual(ac_results(body).keys(), {"AC-1", "AC-2"})
        self.assertEqual(self.check(body, API), [])

    def test_b_section_ends_at_next_heading(self):
        body = GOOD_BODY + "\n## 未做\n\n- AC-9 之後再說\n"
        self.assertEqual(ac_results(body).keys(), {"AC-1", "AC-2"})

    def test_c_frontend_source_needs_screenshot(self):
        body = GOOD_BODY.replace("![desktop](https://example.com/a.png)", "")
        app = ["frontend/src/App.tsx"]
        self.assertEqual(rules(self.check(body, app)), ["c"])
        self.assertEqual(self.check(body, ["frontend/src/units.test.ts"]), [])
        for evidence in [
            "![m](https://example.com/m.png)",
            '<img width="390" src="https://example.com/m.png">',
            "[截圖](https://github.com/o/r/blob/pr-assets/12/m.png)",
        ]:
            self.assertEqual(self.check(body + evidence, app), [], evidence)

    def test_d_high_risk_paths_need_label(self):
        for path in [
            "backend/alembic/versions/0016_group_score_archive.py",
            "backend/app/migrations.py",
            "backend/app/migration_revisions.py",
            "backend/app/indicators.py",
            "backend/worker/pipeline.py",
            "tools/ops/agent_guard.cjs",
            "tools/Register-WorkerSchedule.ps1",
        ]:
            self.assertEqual(rules(self.check(paths=[path])), ["d"], path)
            labelled = self.check(paths=[path], labels=["independent-review"])
            self.assertEqual(labelled, [], path)
        for path in [
            "backend/app/api.py",
            "tools/ci/x.ps1",
            "tools/ci/checks.py",
            "x/tools/a.ps1",
        ]:
            self.assertEqual(high_risk([path]), [], path)

    def test_high_risk_entries_exist(self):
        for entry in HIGH_RISK_PATHS:
            if WINDOWS_SCRIPT.search(entry):
                # tools/*.ps1 stays high risk with no file: a PR that adds one and lets
                # checks.py pass it still needs an independent review (#683, PR #686 review).
                continue
            self.assertTrue(list(ROOT.glob(entry.rstrip("/"))), entry)

    def test_e_reads_only_commits_since_the_merge_base(self):
        # git range in a temporary repository: master moved after the PR opened.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            sha = PrRange.build(repo)
            fork, paths, commits = pr_changes(sha["M"], repo)
            errors = pr_errors(GOOD_BODY, paths, [], commits)
            self.assertEqual((fork, errors), (sha["M"], []))
            _, paths, commits = pr_changes(sha["A"], repo)  # stale base
            self.assertEqual(
                rules(
                    pr_errors(GOOD_BODY.replace("Closes #12", ""), paths, [], commits)
                ),
                ["a", "d", "e"],
            )

    def test_e_commit_messages_without_closing_keywords(self):
        for message in [
            "Fix #12 typo",
            "[226] fixes #3",
            "closed #4",
            "Resolves: #5",
            "body\n\nCloses #6",
            "RESOLVE #7",
        ]:
            errors = self.check(paths=["docs/x.md"], commits={"b" * 40: message})
            self.assertEqual(rules(errors), ["e"], message)
        for message in [
            "[226] Gate PRs on Closes in the body",
            "prefix #12",
            "Refs #12",
            "fix the #12 regression later",
            "Close the gate (#12)",
        ]:
            errors = self.check(paths=["docs/x.md"], commits={"b" * 40: message})
            self.assertEqual(errors, [], message)


class PrRange(unittest.TestCase):
    """pr_changes against the base branch tip, in a throwaway repository.

    A (master when the PR opened) -> P (PR: docs only); A -> M (master later: a worker
    file, a commit naming 'fixes #9'). CI checks out a merge ref with parents (M, P).
    """

    @staticmethod
    def git(repo: Path, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=repo,
            text=True,
        ).strip()

    @classmethod
    def build(cls, repo: Path) -> dict[str, str]:
        def git(*args: str) -> str:
            return cls.git(repo, *args)

        def commit(path: str, message: str) -> str:
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(message, encoding="utf-8")
            git("add", path)
            git("commit", "-q", "-m", message)
            return git("rev-parse", "HEAD")

        git("init", "-q", "-b", "master")
        sha = {"A": commit("README.md", "start")}
        git("checkout", "-q", "-b", "pr")
        sha["P"] = commit("docs/x.md", "[1] Docs")
        git("checkout", "-q", "master")
        sha["M"] = commit("backend/worker/x.py", "Worker change, fixes #9")
        git("checkout", "-q", "--detach", sha["M"])
        git("merge", "-q", "--no-ff", "-m", "Merge P into M", "pr")
        return sha

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.sha = self.build(self.repo)

    def test_merge_ref_with_current_tip_is_only_the_pr(self):
        fork, paths, commits = pr_changes(self.sha["M"], self.repo)
        self.assertEqual(fork, self.sha["M"])
        self.assertEqual(paths, ["docs/x.md"])
        self.assertEqual(list(commits), [self.sha["P"]])

    def test_stale_base_would_count_master_commits(self):
        # Why CI passes origin/<base ref>: the old base is an ancestor of the merge ref.
        _, paths, commits = pr_changes(self.sha["A"], self.repo)
        self.assertIn("backend/worker/x.py", paths)
        self.assertIn(self.sha["M"], commits)

    def test_base_ahead_of_the_branch_uses_the_merge_base(self):
        self.git(self.repo, "checkout", "-q", "pr")
        self.assertIn("backend/worker/x.py", changed_paths(self.sha["M"], self.repo))
        fork, paths, commits = pr_changes(self.sha["M"], self.repo)
        self.assertEqual(fork, self.sha["A"])
        self.assertEqual(paths, ["docs/x.md"])
        self.assertEqual(list(commits), [self.sha["P"]])

    def test_branch_that_merged_master_is_only_the_pr(self):
        def git(*args: str) -> str:
            return self.git(self.repo, *args)

        git("checkout", "-q", "pr")
        git("merge", "-q", "--no-ff", "-m", "Merge master into pr", "master")
        head = git("rev-parse", "HEAD")
        git("checkout", "-q", "--detach", self.sha["M"])
        git("merge", "-q", "--no-ff", "-m", "Merge pr into M", head)
        fork, paths, commits = pr_changes(self.sha["M"], self.repo)
        self.assertEqual((fork, paths), (self.sha["M"], ["docs/x.md"]))
        self.assertEqual(list(commits), [self.sha["P"]])

    def test_base_must_be_a_full_sha(self):
        with self.assertRaises(ValueError):
            pr_changes("master", self.repo)


class RepositoryWorkingTree(unittest.TestCase):
    """`checks.py repository` on an uncommitted `git merge --no-commit` (#228).

    A -> P (branch: docs/x.md); A -> M (master: docs/m.md). The branch merges master
    without committing, so HEAD is still P; the check must judge the merge result.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

        def git(*args: str) -> str:
            return PrRange.git(self.repo, *args)

        def commit(path: str, text: str) -> str:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text, encoding="utf-8")
            git("add", path)
            git("commit", "-q", "-m", path)
            return git("rev-parse", "HEAD")

        git("init", "-q", "-b", "master")
        # The copy runs with its own ROOT, so it checks this repository.
        commit("tools/ci/checks.py", (ROOT / "tools/ci/checks.py").read_text("utf-8"))
        # The project's rules workflow.json ci_rules names (#1514).
        commit(
            "tools/ci/stock_lab_checks.py",
            (ROOT / "tools/ci/stock_lab_checks.py").read_text("utf-8"),
        )
        # The repository its absolute links name (#1433): the workflow settings' loader.
        for name in ("tools/ops/workflow.json", "tools/ops/workflow_config.py"):
            commit(name, (ROOT / name).read_text("utf-8"))
        commit("README.md", "start\n")
        git("checkout", "-q", "-b", "pr")
        commit("docs/x.md", "<!-- owns: x -->\n# X\n")
        git("checkout", "-q", "master")
        # Unchanged against the base, yet its link into the branch's file is checked.
        self.master = commit("docs/m.md", "<!-- owns: m -->\n[x](x.md#x)\n")
        git("checkout", "-q", "pr")
        # Quiet: -q still prints "stopped before committing" to stderr.
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
            + ["merge", "-q", "--no-ff", "--no-commit", "master"],
            cwd=self.repo,
            capture_output=True,
            check=True,
        )
        self.git = git

    def run_check(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", "tools/ci/checks.py", "repository"]
            + ["--base", self.master],
            cwd=self.repo,
            capture_output=True,
            text=True,
        )

    def resolve(self, text: str) -> None:
        # README.md is the same on both sides; only the merge resolution touches it.
        (self.repo / "README.md").write_text(text, encoding="utf-8")
        self.git("add", "README.md")

    def edit(self, path: str, text: str) -> subprocess.CompletedProcess:
        (self.repo / path).write_text(text, encoding="utf-8")
        return self.run_check()

    def test_clean_merge_result_has_only_the_branch_change(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("passed for 1 changed paths", result.stdout)

    def test_whitespace_in_the_merge_result_fails(self):
        self.resolve("start \n")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("README.md:1: trailing whitespace", result.stdout)

    def test_file_only_the_merge_touched_is_read(self):
        self.resolve("start\n[gone](missing.md)\n")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("README.md: missing relative link missing.md", result.stderr)

    def test_a_renamed_heading_breaks_the_link_of_an_unchanged_file(self):
        result = self.edit("docs/x.md", "<!-- owns: x -->\n# Y\n")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("docs/m.md: no heading makes the anchor of x.md#x", result.stderr)

    def test_a_concept_owned_twice_fails(self):
        result = self.edit("docs/x.md", "<!-- owns: M -->\n# X\n")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "docs/x.md: concept 'M' already owned by docs/m.md", result.stderr
        )

    def test_a_doc_without_an_owns_line_fails(self):
        result = self.edit("docs/x.md", "# X\n")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("docs/x.md: the first line is not <!-- owns:", result.stderr)

    def test_windows_logic_in_the_runtime_fails(self):
        (self.repo / "backend/worker").mkdir(parents=True)
        result = self.edit("backend/worker/w.py", "import msvcrt\n")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "backend/worker/w.py:1: Windows execution layer (msvcrt)", result.stderr
        )


class WorkflowTriggers(unittest.TestCase):
    """CI runs on PRs into and pushes to every long-lived branch (#288, #332).

    The integration branches come from close_task.sh, the one list of them; it may be
    empty (#428).
    """

    def test_ci_runs_on_every_long_lived_branch(self):
        import yaml

        close_task = (ROOT / "tools/ops/close_task.sh").read_text(encoding="utf-8")
        (listed,) = re.findall(r"^integration_branches=\((.*)\)$", close_task, re.M)
        long_lived = ["master", "release/**", *listed.split()]
        # pr.yml's `pr` is a required check too (#1758): a branch it leaves out would wait
        # for it forever.
        for name, events in (
            ("ci.yml", ("pull_request", "push")),
            ("pr.yml", ("pull_request",)),
        ):
            workflow = yaml.load(
                (ROOT / ".github/workflows" / name).read_text(encoding="utf-8"),
                Loader=yaml.BaseLoader,
            )
            self.assertEqual(
                [e for e in workflow["on"] if e in ("pull_request", "push")],
                list(events),
            )
            for event in events:
                with self.subTest(workflow=name, event=event):
                    self.assertEqual(workflow["on"][event]["branches"], long_lived)


class PrWorkflow(unittest.TestCase):
    """An edited body or a label reruns only the text check, and the two required checks
    never stand in for each other (#1758).

    With edited, labeled and unlabeled in ci.yml every edit ran the whole suite again and
    cancelled the run under way: 50 extra runs of 43 heads in the 200 before 2026-12-23.
    """

    HEAD = "a" * 40
    TIP = "b" * 40

    def setUp(self):
        import yaml

        self.workflows = {
            path.name: yaml.load(
                path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader
            )
            for path in (ROOT / ".github/workflows").glob("*.yml")
        }

    def test_an_edit_or_a_label_starts_the_text_check_alone(self):
        text = {"edited", "labeled", "unlabeled"}
        code = {"opened", "synchronize", "reopened"}
        types = {
            name: set(workflow["on"]["pull_request"]["types"])
            for name, workflow in self.workflows.items()
        }
        self.assertEqual(types, {"ci.yml": code, "pr.yml": code | text})

    def test_each_required_check_comes_from_one_workflow(self):
        """GitHub takes the newest check of a name on the head: `required` from two workflows
        would let a green text check hide a red suite."""
        names = [
            (job.get("name", key), file)
            for file, workflow in self.workflows.items()
            for key, job in workflow["jobs"].items()
        ]
        for name, file in (("required", "ci.yml"), ("pr", "pr.yml")):
            with self.subTest(name):
                self.assertEqual([f for n, f in names if n == name], [file])

    def test_the_events_and_the_slots_look_for_this_workflow(self):
        """event_queue.text_check_red (slots.ci_red reads it too) finds the check by the two
        names; renamed here alone, a red text check would tell nobody."""
        source = (ROOT / "tools/ops/event_queue.py").read_text(encoding="utf-8")
        name = self.workflows["pr.yml"]["name"]
        self.assertIn(
            f'c.get("workflowName") == "{name}" and c.get("name") == "pr"', source
        )

    def test_the_text_check_always_runs_to_its_end(self):
        """A cancelled or skipped `pr` would block the PR, or pass without reading it."""
        workflow = self.workflows["pr.yml"]
        job = workflow["jobs"]["pr"]
        self.assertNotIn("concurrency", workflow)
        for key in ("concurrency", "if", "needs", "continue-on-error"):
            self.assertNotIn(key, job)
        self.assertEqual(set(workflow["permissions"].values()), {"read"})
        (step,) = [s for s in job["steps"] if "run" in s]
        self.assertEqual(step["run"], "python3 -B tools/ci/pr_live.py")
        self.assertNotIn("continue-on-error", step)
        # The text itself is read by pr_live.py, never taken from the event.
        self.assertEqual(
            set(step["env"]), {"TOKEN", "PR_NUMBER", "HEAD_SHA", "PYTHONUTF8"}
        )

    def live(self, *, code=0, changed=(), runs=()) -> tuple[int, dict, list]:
        """pr_live.main() on a PR with two labels; (exit code, checks.py's environment, its
        command). `changed` are the times its base was changed, `runs` ci.yml's runs."""
        # A full first page, so the base change is on the second.
        events = [{"event": "labeled", "created_at": "2026-12-23T00:00:00Z"}] * 100
        events += [{"event": "base_ref_changed", "created_at": t} for t in changed]
        pull = {
            "body": "the body now",
            "labels": [{"name": "x"}, {"name": "y"}],
            "base": {"ref": "master"},
        }

        def get(path):
            if path == "pulls/7":
                return pull
            if path.startswith("issues/7/events?"):
                page = int(path.rpartition("=")[2])
                return events[100 * (page - 1) : 100 * page]
            self.assertIn(f"workflows/ci.yml/runs?event=pull_request&head_sha={self.HEAD}", path)  # fmt: skip
            return {"workflow_runs": [{"created_at": t} for t in runs]}

        env = {
            "PR_NUMBER": "7",
            "HEAD_SHA": self.HEAD,
            "TOKEN": "t0ken",
            # What the event said: older than the PR now.
            "PR_BODY": "the body before",
        }
        with (
            unittest.mock.patch.dict(os.environ, env),
            unittest.mock.patch.object(pr_live, "get", get),
            unittest.mock.patch.object(
                pr_live.subprocess, "check_output", return_value=self.TIP + "\n"
            ) as tip,
            unittest.mock.patch.object(
                pr_live.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], code),
            ) as run,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = pr_live.main()
        self.assertEqual(tip.call_args.args[0][-1], "refs/remotes/origin/master")
        return result, run.call_args.kwargs["env"], run.call_args.args[0]

    def test_it_judges_the_text_and_labels_as_they_are_now(self):
        code, env, command = self.live()
        self.assertEqual(code, 0)
        self.assertEqual(env["PR_BODY"], "the body now")
        self.assertEqual(json.loads(env["PR_LABELS"]), ["x", "y"])
        self.assertNotIn("TOKEN", env)
        # The base branch tip as fetched, not the event's base.sha (PrRange).
        self.assertEqual(command[-3:], ["pr", "--base", self.TIP])

    def test_a_refused_text_is_red(self):
        self.assertEqual(self.live(code=1)[0], 1)

    def test_a_changed_base_is_red_until_the_suite_ran_again(self):
        """`required` of the run against the old base stays on the head: only a run created
        after the change counts."""
        before, change, after = (f"2026-12-23T0{h}:00:00Z" for h in (1, 2, 3))
        self.assertEqual(self.live(changed=[change], runs=[before])[0], 1)
        self.assertEqual(self.live(changed=[change], runs=[after, before])[0], 0)
        self.assertEqual(self.live(changed=[before, after], runs=[change])[0], 1)
        # A head no run started on has no `required` either, so nothing stale to refuse.
        self.assertEqual(self.live(changed=[change])[0], 0)

    def test_an_api_that_does_not_answer_is_red_not_green(self):
        env = {
            "GITHUB_API_URL": "http://127.0.0.1:9",
            "GITHUB_REPOSITORY": "o/r",
            "TOKEN": "t0ken",
            "PR_LIVE_RETRY_SECONDS": "0",
        }
        with unittest.mock.patch.dict(os.environ, env), self.assertRaises(OSError):
            pr_live.get("pulls/7")


class EnvExample(unittest.TestCase):
    """.env.example holds keys and comments only; .env stays out of Git (#337)."""

    def test_env_example_has_only_empty_keys_and_comments(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        active = {}
        for line in text.splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            self.assertEqual((sep, value), ("=", ""), line)
            active[key] = value
        self.assertEqual(
            sorted(active),
            [
                "CLAUDE_CODE_OAUTH_TOKEN",
                "FUGLE_API_KEY",
                "GH_TOKEN",
                "STOCK_SKIP_NEWS_LLM",
                "STOCK_WAKE_TOKEN",
                "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_CHAT_ID",
            ],
        )
        commented = set(re.findall(r"^# ([A-Z][A-Z0-9_]*)=", text, re.M))
        self.assertLessEqual({"TZ", "STOCK_DATA_DIR"}, commented)
        # Compose fixes TZ and STOCK_DATA_DIR in the containers: comments only.
        self.assertNotRegex(text, r"(?m)^(TZ|STOCK_DATA_DIR)=")
        # The key news-llm and candidate-notes keep in the claude -p environment.
        news_llm = (ROOT / "backend/worker/news_llm.py").read_text(encoding="utf-8")
        self.assertIn('OAUTH_TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"', news_llm)

    def test_env_files_are_ignored_and_the_example_is_not(self):
        def ignored(path: str) -> bool:
            result = subprocess.run(
                ["git", "check-ignore", "--no-index", "-q", path], cwd=ROOT
            )
            self.assertIn(result.returncode, (0, 1), path)
            return result.returncode == 0

        for path in (".env", ".env.local", ".env.production"):
            self.assertTrue(ignored(path), path)
        self.assertFalse(ignored(".env.example"))


class ShellLineEndings(unittest.TestCase):
    """Scripts run in Linux containers stay LF on a Windows checkout (#335).

    A CRLF shell script fails there, and a bind-mounted one has no execute bit, so the
    compose entrypoint is also executable in Git (the image chmods it besides).
    """

    def test_every_shell_script_is_lf_in_the_index_and_by_attribute(self):
        listed = subprocess.check_output(
            ["git", "ls-files", "--eol", "-s", "--", "*.sh"], cwd=ROOT, text=True
        )
        # <mode> <sha> <stage>, then i/<eol> w/<eol> attr/<attributes>, then the path.
        rows = {
            name: (stage, eol)
            for stage, eol, name in (line.split("\t") for line in listed.splitlines())
        }
        self.assertIn("backend/docker/entrypoint.sh", rows)
        for name, (stage, eol) in rows.items():
            with self.subTest(name=name):
                self.assertEqual(eol.split()[0], "i/lf")
                self.assertIn("eol=lf", eol.split())
                if name == "backend/docker/entrypoint.sh":
                    self.assertEqual(stage.split()[0], "100755")


class WindowsRuntime(unittest.TestCase):
    """The Windows execution layer does not come back (#331, #341).

    What runs in the containers (RUNTIME_PATHS) has no Windows logic in its code, and the
    repository has no Windows script (#683).
    """

    def check(self, files: dict[str, str]) -> list[str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return windows_runtime_errors(sorted(files), root)

    def test_the_working_tree_has_no_windows_execution_layer(self):
        self.assertEqual(windows_runtime_errors(), [])

    def test_windows_logic_in_runtime_code_fails(self):
        code = [
            "import msvcrt",
            "kernel32 = ctypes.windll.kernel32",
            "windows = sys.platform == 'win32'",
            'windows = sys.platform.startswith("win")',
            'windows = os.name == "nt"',
            'windows = platform.system() == "Windows"',
            "flags = subprocess.CREATE_NEW_PROCESS_GROUP",
            "subprocess.run(cmd, creationflags=0x08000000)",
            'query = "SELECT * FROM Win32_OperatingSystem"',
            'run(["powershell", "-File", "x.ps1"])',
            'run(["schtasks", "/query"])',
            'run(["taskkill", "/F", "/PID", pid])',
            'exe = venv / "Scripts" / "pythonw.exe"',
            'cli = "claude.exe"',
            # PR #370 review: code before a comment on the same line is still code.
            "from msvcrt import getch  # one key at a time",
            "windows = sys.platform in ('win32', 'cygwin')",
            "windows = os.name in ('nt',)",
            "posix = sys.platform not in {'win32'}",
            'run(["cmd.exe", "/c", "dir"])',
            "run('cmd /c rmdir x', shell=True)",
            # A cmd switch right after the slash, in any case (#372).
            "run('cmd /K dir', shell=True)",
            "run('cmd /d /c dir', shell=True)",
            "run('cmd /E:ON /V:ON /c dir', shell=True)",
            "run('cmd /?', shell=True)",
            "os.startfile(path)",
            "process.send_signal(signal.CTRL_BREAK_EVENT)",
            "prototype = ctypes.WINFUNCTYPE(ctypes.c_int)",
        ]
        errors = self.check({"backend/worker/w.py": "\n".join(code) + "\n"})
        self.assertEqual(len(errors), len(code), errors)
        for number, error in enumerate(errors, 1):
            self.assertTrue(
                error.startswith(f"backend/worker/w.py:{number}: Windows"), error
            )

    def test_each_runtime_kind_of_file_is_read(self):
        files = {
            "backend/Dockerfile": "RUN powershell -c x\n",
            "backend/docker/entrypoint.sh": "exec pythonw -m x\n",
            "docker-compose.yml": "command: [schtasks]\n",
            "tools/ops/watchdog.sh": 'python="$repo_root/.venv/Scripts/python.exe"\n',
            "backend/app/a.py": "import winreg\n",
        }
        self.assertEqual(len(self.check(files)), len(files))

    def test_comments_docstrings_and_host_tools_pass(self):
        files = {
            "backend/worker/w.py": (
                '"""What tools/Invoke-WorkerJob.ps1 did, without msvcrt or WMI."""\n\n\n'
                "def f():\n"
                '    """The Windows branches (pythonw.exe) went with Task Scheduler."""\n'
                "    return 1  # never os.name == 'nt'\n"
                # A refusal off POSIX or Linux names no Windows (schedule_runs, worker.job).
                'if os.name != "posix":\n'
                "    pass\n"
                'linux = sys.platform.startswith("linux")\n'
                # A Path named cmd divided is no cmd.exe switch (#372, PR #370 review).
                'target = cmd / "x" / name\n'
                "target = cmd / name\n"
                "target = cmd /name\n"
            ),
            "tools/ops/watchdog.sh": '# Register-Watchdog.ps1 ran this.\necho "${x#win32}"\n',
            # Agent tools on the Windows host keep their handling (#331 審查結論 3).
            "tools/ops/close_task.sh": "cmd /d /c rmdir x; powershell -c x\n",
            "tools/ops/coordinator_lib.sh": 'c="$repo_root/.venv/Scripts/python.exe"\n',
        }
        self.assertEqual(self.check(files), [])

    def test_a_runtime_file_it_cannot_read_is_an_error(self):
        errors = self.check({"backend/worker/w.py": "def (\n"})
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("backend/worker/w.py: not read"), errors)

    def test_any_windows_script_fails(self):
        # The four Task Scheduler scripts had an exception until #683 removed them.
        files = {
            "tools/Invoke-WorkerJob.ps1": "x\n",
            "tools/Register-WorkerSchedule.ps1": "x\n",
            "tools/ops/Register-Monitor.ps1": "x\n",
            "tools/ops/Register-Watchdog.ps1": "x\n",
            "tools/ops/Register-Daily.ps1": "x\n",
            "tools/run.CMD": "x\n",
            "a/b.bat": "x\n",
        }
        self.assertEqual(
            [error.split(":")[0] for error in self.check(files)],
            [
                "a/b.bat",
                "tools/Invoke-WorkerJob.ps1",
                "tools/Register-WorkerSchedule.ps1",
                "tools/ops/Register-Daily.ps1",
                "tools/ops/Register-Monitor.ps1",
                "tools/ops/Register-Watchdog.ps1",
                "tools/run.CMD",
            ],
        )

    def test_what_serve_runs_is_runtime_code(self):
        serve = (ROOT / "backend/worker/serve.py").read_text(encoding="utf-8")
        scripts = re.findall(r'ROOT / "tools" / "ops" / "([\w.]+)"', serve)
        self.assertIn("watchdog.sh", scripts)
        self.assertIn("monitor.sh", scripts)
        for script in scripts:
            name = f"tools/ops/{script}"
            self.assertTrue(any(path_matches(name, p) for p in RUNTIME_PATHS), name)


class TopicIndex(unittest.TestCase):
    """The index of research topics is what its sources give (#1876). What makes it stale is
    in backend/tests/test_topic_index.py."""

    def test_the_working_tree_index_is_current(self):
        self.assertEqual(topic_index_errors(), [])

    def test_a_missing_tool_is_not_a_pass_where_there_is_research(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(topic_index_errors(Path(tmp)), [])
            (Path(tmp) / "docs/spec").mkdir(parents=True)
            (Path(tmp) / "docs/spec/evidence.md").write_text("x", encoding="utf-8")
            self.assertEqual(len(topic_index_errors(Path(tmp))), 1)

    def test_the_repository_mode_asks_it(self):
        with unittest.mock.patch(
            "stock_lab_checks.topic_index_errors", return_value=["old"]
        ):
            self.assertIn("old", repository_errors())


class ResearchRead(unittest.TestCase):
    """The research DB on a :ro mount is read with tools/research/read_db.py (#1865)."""

    MOUNT = 'docker run --rm -v stock-lab-research:/data:ro "$IMG" \\\n'
    OLD = "  python -c \"c=sqlite3.connect('file:/data/stock.db?mode=ro', uri=True)\"\n"
    NEW = "  python -B tools/research/read_db.py --sql - < q.sql\n"

    def check(self, files: dict[str, str]) -> list[str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return research_read_errors(sorted(files), root)

    @staticmethod
    def block(text: str) -> str:
        return f"# X\n\n```bash\n{text}```\n"

    def test_the_working_tree_reads_it_through_the_entry(self):
        self.assertEqual(research_read_errors(), [])

    def test_the_old_example_fails_and_names_line_and_entry(self):
        errors = self.check({"docs/ops/R.md": self.block(self.MOUNT + self.OLD)})
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("docs/ops/R.md:5: "), errors)
        self.assertIn("tools/research/read_db.py", errors[0])

    def test_each_way_to_write_it_fails(self):
        immutable = self.OLD.replace("mode=ro", "immutable=1")
        array = 'R=(-v stock-lab-research:/data:ro)\ndocker run "${R[@]}" "$IMG" \\\n'
        long = "docker run --mount src=stock-lab-research,dst=/data,readonly x \\\n"
        indented = (
            "1. x\n\n   ```bash\n   " + self.MOUNT + "   " + self.OLD + "   ```\n"
        )
        files = {
            "docs/a.md": self.block(self.MOUNT + immutable),
            "docs/b.md": self.block(array + self.OLD),
            "docs/c.md": self.block(long + self.OLD),
            "docs/d.md": indented,
            ".claude/skills/x/SKILL.md": self.block(self.MOUNT + self.OLD),
            "tools/research/x.sh": self.MOUNT + self.OLD,
        }
        self.assertEqual(
            [error.split(":")[0] for error in self.check(files)], sorted(files)
        )

    def test_the_entry_other_volumes_prose_and_the_record_pass(self):
        bad = self.block(self.MOUNT + self.OLD)
        files = {
            "docs/a.md": self.block(self.MOUNT + self.NEW),
            "docs/b.md": bad.replace("stock-lab-research", "stock-lab_stock-data"),
            "docs/c.md": bad.replace("/data:ro", "/data"),
            # The mount and the connection in two blocks are two commands.
            "docs/d.md": self.block(self.MOUNT + self.NEW) + self.block(self.OLD),
            "docs/e.md": "`stock-lab-research:/data:ro` with `?mode=ro` failed.\n",
            "docs/spec/evidence.md": bad,
            "tools/ci/test_x.py": self.MOUNT + self.OLD,
        }
        self.assertEqual(self.check(files), [])


class ResearchTool(unittest.TestCase):
    """A tool of tools/research opens the research DB through read_db.py (#1881): the third
    time one that did not failed on the :ro volume was #1875."""

    OWN = 'con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)\n'
    SHARED = "con = lib.connect_read_only(db)\n"

    def check(self, files: dict[str, str], known: dict[str, int]) -> list[str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return research_tool_errors(sorted(files), root, known)

    def test_the_working_tree_has_only_the_known_ones(self):
        self.assertEqual(research_tool_errors(), [])

    def test_the_repository_mode_asks_it(self):
        with unittest.mock.patch(
            "stock_lab_checks.research_tool_errors", return_value=["own"]
        ):
            self.assertIn("own", repository_errors())

    def test_the_known_list_only_gets_shorter(self):
        first = {
            "backtest_baseline": 1,
            "history_backfill": 1,
            "industry_members": 1,
            "news_full_name_aliases": 1,
            "news_relation_diff": 2,
            "news_two_char_hits": 1,
            "restore_instruments": 1,
            "synthetic_history": 1,
        }
        for name, count in RESEARCH_OWN_URIS.items():
            self.assertLessEqual(count, first.get(Path(name).stem, 0), name)

    def test_a_new_tool_with_its_own_connection_fails(self):
        new = "tools/research/round99_research.py"
        for text in (self.OWN, self.OWN.replace("mode=ro", "immutable=1")):
            errors = self.check({new: "import sqlite3\n" + text}, {})
            self.assertEqual(len(errors), 1, errors)
            self.assertTrue(errors[0].startswith(f"{new}:2: "), errors)
            self.assertIn("evidence_lib.connect_read_only", errors[0])

    def test_a_known_tool_may_not_get_another_nor_keep_a_number_it_lost(self):
        old = "tools/research/old.py"
        self.assertEqual(self.check({old: self.OWN}, {old: 1}), [])
        self.assertIn("2 mode=ro", self.check({old: self.OWN * 2}, {old: 1})[0])
        self.assertIn("lower its number", self.check({old: self.SHARED}, {old: 1})[0])

    def test_the_entry_the_shared_connection_tests_and_other_tools_pass(self):
        files = {
            "tools/research/read_db.py": self.OWN,
            "tools/research/round99_research.py": self.SHARED,
            "tools/research/test_x.py": self.OWN,
            "tools/ops/x.py": self.OWN,
        }
        self.assertEqual(self.check(files, {}), [])


class NoCashBuys(unittest.TestCase):
    """A research tool takes the engine's buys without cash out by the shared judgement
    (#1934, the second time after #1411)."""

    NEW = "tools/research/round99_research.py"
    ENGINE = (
        "import portfolio_research as pr\n"
        "def run(picks, quote):\n"
        "    done = pr.simulate(picks, quote, 0, 9, 5, None)\n"
        "    return len(done.positions)\n"
    )

    def check(self, text: str, known: dict[str, int] | None = None) -> list[str]:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / self.NEW).parent.mkdir(parents=True)
        (root / self.NEW).write_text(text, encoding="utf-8")
        return no_cash_errors([self.NEW], root, known or {})

    def assert_red(self, text: str, line: int, what: str):
        errors = self.check(text)
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith(f"{self.NEW}: 1 read(s)"), errors)
        self.assertIn(f"line {line}: ", errors[0])
        self.assertIn(what, errors[0])
        self.assertIn("portfolio_research.with_cash", errors[0])

    def test_the_working_tree_has_only_the_known_ones(self):
        self.assertEqual(no_cash_errors(), [])

    def test_the_repository_mode_asks_it(self):
        with unittest.mock.patch(
            "stock_lab_checks.no_cash_errors", return_value=["own"]
        ):
            self.assertIn("own", repository_errors())

    def test_the_known_list_only_gets_shorter(self):
        first = {
            "backtest_baseline": 2,
            "entry_compare": 5,
            "explore_research": 4,
            "forward_watch": 2,
            "hold_grid": 2,
            "loss_attribution": 3,
            "mainstream_research": 2,
            "model_research": 2,
            "momentum_baseline": 6,
            "momentum_gap": 4,
            "pool_gap_concentration": 3,
            "portfolio_research": 4,
            "rank_ablation": 8,
            "round10_research": 2,
            "round11_research": 2,
            "round12_research": 2,
            "round13_research": 2,
            "round14_research": 4,
            "round15_research": 5,
            "round16_research": 5,
            "round17_research": 5,
            "round18_research": 5,
            "round19_research": 4,
            "round20_research": 5,
            "round21_research": 3,
            "round23_research": 2,
            "round24_research": 2,
            "round25_research": 2,
            "round26_research": 2,
            "round28_al1_research": 2,
            "round28_al2_research": 2,
            "round29_research": 2,
            "round30_research": 2,
            "round32_research": 2,
            "round33_research": 2,
            "round34_research": 2,
            "round37_research": 2,
            "round39_research": 2,
            "round40_research": 2,
            "round41_research": 3,
            "round42_research": 2,
            "round43_research": 2,
            "round47_research": 2,
            "round50_research": 3,
            "round55_research": 3,
            "round56_research": 4,
            "round57_research": 3,
            "round58_research": 2,
            "round59_research": 4,
            "round5_research": 2,
            "round60_research": 2,
            "round61_research": 1,
            "round64_research": 1,
            "round65_research": 1,
            "round66_research": 1,
            "round6_research": 2,
            "round7_research": 2,
            "round8_research": 2,
            "round9_research": 2,
            "same_pool_compare": 4,
            "simple_baselines": 3,
            "trade_timing": 3,
        }
        for name, count in CASH_KNOWN.items():
            self.assertLessEqual(count, first.get(name, 0), name)

    def test_the_functions_it_names_exist(self):
        for module, name in CASH_ENGINES | CASH_WRAPPERS:
            path = ROOT / "tools/research" / f"{module}.py"
            self.assertIn(f"\ndef {name}(", path.read_text(encoding="utf-8"), module)

    def test_the_engine_called_by_its_module_fails(self):
        self.assert_red(self.ENGINE, 3, "simulate()")
        loaded = self.ENGINE.replace(
            "import portfolio_research as pr", 'pr = lib._load("portfolio_research")'
        )
        self.assert_red(loaded, 3, "simulate()")

    def test_the_engine_imported_by_name_fails(self):
        for name in ("simulate", "simulate as trade_them"):
            called = name.rpartition(" ")[2]
            self.assert_red(
                f"from portfolio_research import {name}\n"
                f"def run(picks, quote):\n    return {called}(picks, quote, 0, 9, 5, 5)\n",
                3,
                "simulate()",
            )

    def test_the_engine_of_one_account_fails(self):
        self.assert_red(
            "import explore_research as ex\n"
            "def run(a, b, quote):\n    return ex.simulate_events(a, b, quote, 0, 9, None)\n",
            3,
            "simulate_events()",
        )

    def test_a_frozen_wrapper_fails(self):
        for module, call in (
            ("same_pool_compare", "curves"),
            ("backtest_baseline", "baseline"),
            ("backtest_baseline", "trade_return"),
            ("momentum_baseline", "trade"),
            ("round66_research", "engines"),
        ):
            with self.subTest(call=call):
                self.assert_red(
                    f"import {module} as m\ndef run(x):\n    return m.{call}(x)\n",
                    3,
                    f"{module}.{call}()",
                )
        # reached through another tool
        self.assert_red(
            "def run(x):\n    return tzp.bb.trade_return(x)\n", 2, "return()"
        )

    def test_a_return_of_ones_own_fails(self):
        self.assert_red(
            "def net(p):\n    return p.proceeds / p.cost - 1\n", 2, ".proceeds"
        )

    def test_two_engines_and_one_of_them_wrapped_fails(self):
        text = (
            "import portfolio_research as pr\n"
            "def run(a, b, q):\n"
            "    one = pr.with_cash(pr.simulate(a, q, 0, 9, 5, 5), q, 9)\n"
            "    return one, pr.simulate(b, q, 0, 9, 5, None)\n"
        )
        self.assert_red(text, 4, "simulate()")

    def test_the_shared_judgement_passes(self):
        self.assertEqual(
            self.check(
                "import backtest_baseline as bb\n"
                "import portfolio_research as pr\n"
                "import same_pool_compare as sp\n"
                "def run(picks, quote):\n"
                "    done = pr.with_cash(pr.simulate(picks, quote, 0, 9, 5, 5), quote, 9)\n"
                "    return [pr.paid_return(p) for p in done.positions]\n"
                "def column(x):\n"
                "    curve = sp.curves(x)\n"
                "    return [p for p in curve.positions['ai'] if not pr.no_cash(p)]\n"
                "def write(p):\n"
                "    return f'{p.proceeds:.10f}'\n"
            ),
            [],
        )

    def test_a_function_only_named_and_others_of_the_name_pass(self):
        self.assertEqual(
            self.check(
                "import backtest_baseline as bb\n"
                "import portfolio_research as pr\n"
                "import trade_research as tr\n"
                "CODE = [pr.simulate, bb.trade_return, bb.baseline]\n"
                "def run(args):\n"
                "    return args.simulate and tr.baseline(args)\n"
            ),
            [],
        )

    def test_a_known_number_fails_both_ways(self):
        name = "round99_research"
        self.assertEqual(self.check(self.ENGINE, {name: 1}), [])
        twice = self.ENGINE + self.ENGINE.split("\n", 1)[1]
        self.assertIn("2 read(s)", self.check(twice, {name: 1})[0])
        self.assertIn("lower its number", self.check(self.ENGINE, {name: 2})[0])


class SignalledChildWait(unittest.TestCase):
    """#2033: a SIGTERM just before the child's time.sleep(120) waited for its end."""

    NEW = "backend/tests/test_new.py"
    LONG = "child = [sys.executable, '-c', 'import time; time.sleep(120)']\n"
    TERM = "process.send_signal(signal.SIGTERM)\n"

    def check(self, text: str, name: str = NEW) -> list[str]:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / name).parent.mkdir(parents=True)
        (root / name).write_text(text, encoding="utf-8")
        return signal_wait_errors([name], root)

    def test_the_working_tree_has_none(self):
        self.assertEqual(signal_wait_errors(), [])

    def test_the_repository_mode_asks_it(self):
        with unittest.mock.patch(
            "stock_lab_checks.signal_wait_errors", return_value=["own"]
        ):
            self.assertIn("own", repository_errors())

    def test_a_long_wait_of_a_signalled_child_fails(self):
        for send in (
            self.TERM,
            "process.terminate()\n",
            "os.kill(pid, signal.SIGINT)\n",
            "os.killpg(pid, signal.SIGUSR1)\n",
            "process.send_signal(signum)\n",
        ):
            errors = self.check(self.LONG + send)
            self.assertEqual(len(errors), 1, (send, errors))
            self.assertTrue(errors[0].startswith(f"{self.NEW}:1: "), errors)
            self.assertIn("time.sleep(120)", errors[0])
        for wait in ("signal.pause()", "sleep(30)", "time.sleep(7.5)"):
            self.assertEqual(
                len(self.check(f"child = 'x; {wait}'\n" + self.TERM)), 1, wait
            )

    def test_the_line_of_a_wait_in_a_longer_source_is_named(self):
        joined = "child = (\n    'import time\\n'\n    'time.sleep(120)'\n)\n"
        block = 'child = """\nimport time\ntime.sleep(120)\n"""\n'
        for text in (joined, block):
            (error,) = self.check(text + self.TERM, "tools/ops/test_new.py")
            self.assertTrue(error.startswith("tools/ops/test_new.py:3: "), error)

    def test_what_no_signal_can_wait_for_passes(self):
        short = "child = 'while True: time.sleep(0.05)'\n"
        for text in (
            short + self.TERM,
            "child = 'time.sleep(2)'\n" + self.TERM,
            # Only killed, or only asked whether it lives.
            self.LONG
            + "process.kill()\nos.kill(pid, signal.SIGKILL)\nos.kill(pid, 0)\n",
            # The test's own sleep, a docstring, a shell's sleep.
            "time.sleep(30)\n" + self.TERM,
            'def f():\n    """Was time.sleep(120)."""\n    ' + self.TERM,
            "child = 'exec sleep 60'\n" + self.TERM,
        ):
            self.assertEqual(self.check(text), [], text)
        self.assertEqual(self.check(self.LONG + self.TERM, "tools/ops/run.py"), [])


class CheckoutTime(unittest.TestCase):
    """A job that checks out the whole history has at least 10 minutes.

    The fetch of every branch and tag took 5 minutes twice on PR #432 (runs 41689678889
    and 41694319556, an attempt before it 73 seconds) and cancelled `changes` at its
    5-minute limit, which made `required` red; `repository`, with the same checkout,
    had 10.
    """

    MINIMUM = 10

    def test_every_full_checkout_job_has_room_for_a_slow_fetch(self):
        import yaml

        jobs = {
            name: job
            for path in (ROOT / ".github/workflows").glob("*.yml")
            for name, job in yaml.load(
                path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader
            )["jobs"].items()
        }
        full = [
            name
            for name, job in jobs.items()
            if any(
                step.get("with", {}).get("fetch-depth") == "0"
                for step in job.get("steps", [])
            )
        ]
        self.assertLessEqual({"changes", "pr"}, set(full))
        for name in full:
            with self.subTest(job=name):
                self.assertGreaterEqual(
                    int(jobs[name]["timeout-minutes"]), self.MINIMUM
                )


class CheckoutStall(unittest.TestCase):
    """A checkout whose connection goes silent fails and is tried again (#1959).

    `git fetch` got no byte and hung until the 30-minute limit of its job in runs
    51975754289 and 52195865596, which made `required` red. actions/checkout (d23441a4)
    tries a failed fetch 3 times, 10 to 20 seconds apart, but sets no time limit, and git
    has none either; it hands the job's environment to git, so the two variables give one.

    The limit is 1 byte/s: upload-pack sends a 5-byte keepalive every 5 seconds while it
    prepares the pack, and checkout asks for no progress output, so 1000 bytes/s cut off a
    fetch that was only waiting for the server (measured 2026-12-28).
    """

    LIMIT = "GIT_HTTP_LOW_SPEED_LIMIT"
    TIME = "GIT_HTTP_LOW_SPEED_TIME"
    ATTEMPTS = 3
    WAIT = 20
    # curl averages the speed over some seconds: 60 took 66.6 to fail.
    LAG = 10
    KEEPALIVE = b"0005\x01"
    KEEPALIVE_SECONDS = 5

    def checkouts(self):
        """(workflow/job, the job's limit in seconds, the environment) of every checkout."""
        import yaml

        for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
            workflow = yaml.load(
                path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader
            )
            for name, job in workflow["jobs"].items():
                for step in job.get("steps", []):
                    if step.get("uses", "").startswith("actions/checkout@"):
                        env = {
                            **workflow.get("env", {}),
                            **job.get("env", {}),
                            **step.get("env", {}),
                        }
                        yield (
                            f"{path.name}/{name}",
                            60 * int(job["timeout-minutes"]),
                            env,
                        )

    def test_every_checkout_gives_up_within_its_job(self):
        found = list(self.checkouts())
        self.assertLessEqual(
            {"ci.yml/backend", "ci.yml/suite", "pr.yml/pr"},
            {name for name, *_ in found},
        )
        for name, job_seconds, env in found:
            with self.subTest(job=name):
                for key in (self.LIMIT, self.TIME):
                    self.assertGreater(
                        int(env.get(key, 0)),
                        0,
                        f"{name}: 沒設 {key}，卡住的 git fetch 會等到 job 上限（#1959）",
                    )
                self.assertLessEqual(
                    int(env[self.LIMIT]),
                    len(self.KEEPALIVE) // self.KEEPALIVE_SECONDS,
                    f"{name}: {self.LIMIT} 高於保活封包的速度，會砍掉還在準備的 fetch",
                )
                worst = (
                    self.ATTEMPTS * (int(env[self.TIME]) + self.LAG)
                    + (self.ATTEMPTS - 1) * self.WAIT
                )
                self.assertLess(
                    worst,
                    job_seconds,
                    f"{name}: 三次都卡死要 {worst} 秒，超過 job 上限",
                )

    def answer_with_keepalives(self, listener, waiting, stop):
        """A server that lists one ref and then never gets the pack ready."""

        def packet(data):
            return b"%04x" % (len(data) + 4) + data

        head = (
            "HTTP/1.1 200 OK\r\nConnection: close\r\n"
            "Content-Type: application/x-git-upload-pack-{}\r\n\r\n"
        )
        refs = b"1" * 40 + b" refs/heads/master\0side-band-64k\n"
        with contextlib.suppress(OSError):
            connection, _ = listener.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(
                    head.format("advertisement").encode()
                    + packet(b"# service=git-upload-pack\n")
                    + b"0000"
                    + packet(refs)
                    + b"0000"
                )
            connection, _ = listener.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(head.format("result").encode() + packet(b"NAK\n"))
                waiting.set()
                while not stop.is_set():
                    connection.sendall(self.KEEPALIVE)
                    stop.wait(self.KEEPALIVE_SECONDS)

    def test_a_silent_connection_fails_and_a_slow_server_does_not(self):
        """The workflow's own limit with a shorter time, against servers on 127.0.0.1."""
        limit = next(
            env for name, _, env in self.checkouts() if name == "ci.yml/backend"
        )[self.LIMIT]
        # Longer than the time between keepalives, shorter than the deadline.
        cases = {
            "silent": {self.LIMIT: limit, self.TIME: "2"},
            "silent, no variables": {},
            "keepalives": {self.LIMIT: limit, self.TIME: "8"},
        }
        clean = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_") and not key.lower().endswith("_proxy")
        } | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        waiting, stop = threading.Event(), threading.Event()
        with (
            tempfile.TemporaryDirectory() as folder,
            # Never accepted here: the system completes the connection, nobody answers.
            socket.create_server(("127.0.0.1", 0)) as silent,
            socket.create_server(("127.0.0.1", 0)) as slow,
        ):
            server = threading.Thread(
                target=self.answer_with_keepalives,
                args=(slow, waiting, stop),
                daemon=True,
            )
            server.start()
            repos, running, codes, errors = {}, {}, {}, {}
            try:
                for name, variables in cases.items():
                    repo = repos[name] = Path(folder, name.replace(" ", "-"))
                    subprocess.run(["git", "init", "-q", repo], check=True, env=clean)
                    port = (slow if name == "keepalives" else silent).getsockname()[1]
                    with open(repo / "stderr", "wb") as stderr:
                        running[name] = subprocess.Popen(
                            ["git", "-c", "protocol.version=2", "fetch", "--no-tags"]
                            + [f"http://127.0.0.1:{port}/r", "master"],
                            cwd=repo,
                            env=clean | variables,
                            stderr=stderr,
                            # Its own group: git leaves git-remote-http behind.
                            start_new_session=True,
                        )
                time.sleep(11)
                for name, process in running.items():
                    codes[name] = process.poll()
                    log = repos[name] / "stderr"
                    errors[name] = log.read_text(errors="replace")
            finally:
                stop.set()
                for process in running.values():
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
        self.assertNotIn(codes["silent"], (None, 0), errors["silent"])
        self.assertIn("too slow", errors["silent"])
        self.assertIsNone(codes["silent, no variables"], errors["silent, no variables"])
        self.assertTrue(waiting.is_set(), errors["keepalives"])
        self.assertIsNone(codes["keepalives"], errors["keepalives"])


class BackendTime(unittest.TestCase):
    """The backend job runs the whole suite under pytest-xdist with room for a slow runner.

    In #379's week (108 runs, 2026-10-30 to 11-04) its pytest took 462 seconds at the median
    and 669 at the slowest, while a slow runner twice took the serial job past 30 minutes on
    master (runs 41699184706 and 41714283264), which made `required` red; close_task.sh then
    refuses until a rerun is green. PR #446's own first run took 706 seconds (run
    41764869855), past that week's slowest. The pytest step has 20 minutes, about 1.7
    times the slowest seen (706); the job 10 more for the checkout (5 minutes at its slowest, CheckoutTime), setup
    and pip, so a hung pytest stops at its step and the Summary step still runs.

    By 2026-11-14 the whole suite took 803 to about 1220 seconds on one runner, and PR #741's
    run 43638579583 passed the 20 minutes (#746). Split in two shards, the rest one reached
    the 20 minutes in run 46267382819 (#1165); in four the slowest took 900 seconds (run
    51057058823). It now runs as eight side by side (suite_split.py BACKEND_SHARDS, #1758),
    estimated at some 240 seconds each and under 400 on a runner 1.6 times slower: the 20 minutes stay, with each shard expected at no more than half of them.
    """

    PYTEST_MINIMUM = 20
    JOB_MARGIN = 10

    def setUp(self):
        import yaml

        self.jobs = yaml.load(
            (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )["jobs"]
        self.job = self.jobs["backend"]
        (self.pytest,) = [
            s for s in self.job["steps"] if "-m pytest" in s.get("run", "")
        ]

    def test_the_backend_suite_has_room_for_a_slow_runner(self):
        step = int(self.pytest["timeout-minutes"])
        self.assertGreaterEqual(step, self.PYTEST_MINIMUM)
        self.assertGreaterEqual(
            int(self.job["timeout-minutes"]), step + self.JOB_MARGIN
        )

    def test_the_summary_runs_after_a_red_or_hung_pytest(self):
        (summary,) = [s for s in self.job["steps"] if s.get("name") == "Summary"]
        self.assertEqual(summary.get("if"), "always()")
        self.assertEqual(summary["env"]["OUTCOME"], "${{ steps.pytest.outcome }}")
        self.assertEqual(self.pytest.get("id"), "pytest")


class WorkflowInlinePython(unittest.TestCase):
    """Every Python script written inline in a workflow step compiles (#746).

    PR #748's first run had a mismatched quote in the backend Summary step's heredoc: pytest
    passed in both shards and the step then failed with a SyntaxError, ten minutes in. Here it
    fails in the repository job instead.
    """

    # Interpreter flags before `-` or `-c` (python3 -B - <<'PY') are matched too.
    HEREDOC = re.compile(
        r"\bpython3?(?: -[A-Za-z]+)* - <<'(?P<end>\w+)'\n(?P<source>.*?)\n(?P=end)$",
        re.DOTALL | re.MULTILINE,
    )
    DASH_C = re.compile(r'\bpython3?(?: -[A-Za-z]+)* -c "(?P<source>[^"]*)"')

    def scripts(self) -> list[tuple[tuple[str, str, str], str]]:
        """((workflow file, job, step name), source) of every inline script."""
        import yaml

        found = []
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            workflow = yaml.load(
                path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader
            )
            for job_name, job in workflow["jobs"].items():
                for step in job.get("steps", []):
                    run = step.get("run", "")
                    where = (path.name, job_name, step.get("name", ""))
                    for pattern in (self.HEREDOC, self.DASH_C):
                        found += [(where, m["source"]) for m in pattern.finditer(run)]
        return found

    def test_every_inline_script_compiles(self):
        scripts = self.scripts()
        # Not vacuous: the two steps whose scripts are the longest are found.
        where = {w for w, _ in scripts}
        self.assertIn(("ci.yml", "backend", "Summary"), where)
        self.assertIn(
            ("ci.yml", "required", "Require every applicable check to succeed"), where
        )
        for place, source in scripts:
            with self.subTest(place):
                compile(source, " ".join(place), "exec")

    def test_a_mismatched_quote_is_caught(self):
        """The mutation of PR #748's run 43643799589."""
        source = "import os\nout = f\"## backend {os.environ['SHARD']}\n')\n"
        with self.assertRaises(SyntaxError):
            compile(source, "summary", "exec")
        for command in ("python3 -", "python3 -B -", "python -I -B -"):
            with self.subTest(command):
                run = f"{command} <<'PY'\n{source}PY\n"
                (match,) = self.HEREDOC.finditer(run)
                self.assertEqual(match["source"] + "\n", source)
        (match,) = self.DASH_C.finditer('python -B -c "import app" && echo ok')
        self.assertEqual(match["source"], "import app")


class BackendParallel(unittest.TestCase):
    """The backend job runs pytest-xdist, and a failing test makes it and required red (#442).

    The #379 experiment job continued on error, so its conclusion was success whatever the
    tests did; the formal job must not, or a red suite would merge.
    """

    def setUp(self):
        import yaml

        self.jobs = yaml.load(
            (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )["jobs"]
        self.job = self.jobs["backend"]

    def test_the_suite_runs_on_every_core(self):
        (step,) = [s for s in self.job["steps"] if "-m pytest" in s.get("run", "")]
        self.assertIn('-n "$(nproc)"', step["run"])
        self.assertIn("--dist loadgroup", step["run"])
        self.assertIn("-p suite_split", step["run"])
        # Each shard's files (suite_split.py BACKEND_SHARDS, #746; test_suite_split.Shards).
        self.assertRegex(step["run"], r'"\$\{selection\[@\]\}"\s*$')
        (install,) = [s for s in self.job["steps"] if "pip install" in s.get("run", "")]
        self.assertIn("pytest-xdist==", install["run"])
        self.assertIn("execnet==", install["run"])

    def test_a_red_backend_turns_required_red(self):
        # A pipe (| tee) without pipefail would hide pytest's exit code.
        (pytest,) = [s for s in self.job["steps"] if "-m pytest" in s.get("run", "")]
        self.assertIn("set -euo pipefail", pytest["run"])
        for step in self.job["steps"]:
            with self.subTest(
                step=step.get("name") or step.get("uses") or step.get("run")
            ):
                self.assertNotIn("continue-on-error", step)
        self.assertNotIn("continue-on-error", self.job)
        self.assertIn("backend", self.jobs["required"]["needs"])
        self.assertIn(
            "('backend', 'python')", json.dumps(self.jobs["required"]["steps"])
        )

    def test_the_experiment_job_is_gone(self):
        self.assertNotIn("backend-xdist", self.jobs)


class RequiredJob(unittest.TestCase):
    """A run cancelled for another run of the same PR head leaves required green (#421).

    Opening a PR and labeling it started two runs on one head until #1758, as closing and
    reopening it at once still does; concurrency cancels the first, and its required, run by always() on needs that are all cancelled, used to be
    a failure that kept the PR BLOCKED although the other run passed. The tests run the
    script of required's step from ci.yml against a local stand-in for the Actions API:
    a needs failure is still red, and a cancelled run is green only when a newer run of
    the same workflow, PR and head exists, whose own required then decides.
    """

    RUN = 1000
    WORKFLOW = 7
    HEAD = "a" * 40
    PR = 421

    def setUp(self):
        import http.server
        import threading

        import yaml

        self.jobs = yaml.load(
            (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )["jobs"]
        self.job = self.jobs["required"]
        (step,) = self.job["steps"]
        (self.script,) = re.findall(
            r"^python3 - <<'PY'\n(.*)^PY$", step["run"], re.M | re.S
        )
        self.runs: list[dict] = []
        self.requests: list[tuple[str, str]] = []
        test = self

        class Api(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                test.requests.append((self.path, self.headers.get("Authorization", "")))
                own = f"/repos/o/r/actions/runs/{test.RUN}"
                listed = f"/repos/o/r/actions/workflows/{test.WORKFLOW}/runs?"
                if self.path == own:
                    body = test.make_run(test.RUN)
                elif (
                    self.path.startswith(listed)
                    and f"head_sha={test.HEAD}" in self.path
                ):
                    body = {"workflow_runs": [test.make_run(test.RUN), *test.runs]}
                else:
                    self.send_error(404)
                    return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def make_run(
        self,
        run_id,
        *,
        workflow=None,
        head=None,
        pr=None,
        created=None,
        conclusion=None,
    ):
        # A run's created_at follows its id unless given: the same second can hold two
        # runs whose ids are in either order (PR #432: 41686965825 was cancelled while
        # 41686965798, created the same second, went on).
        second = 30 + run_id - self.RUN
        return {
            "id": run_id,
            "workflow_id": workflow or self.WORKFLOW,
            "head_sha": head or self.HEAD,
            "pull_requests": [{"number": pr or self.PR}],
            "created_at": created or f"2026-11-03T17:43:{second:02d}Z",
            "conclusion": conclusion,
        }

    def results(self, result="success"):
        needs = {name: {"result": result, "outputs": {}} for name in self.job["needs"]}
        if result == "success":
            needs["changes"]["outputs"] = {"python": "true", "frontend": "true"}
        return needs

    def required(self, needs, event="pull_request", api=None):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GITHUB_", "TOKEN"))
        }
        env.update(
            RESULTS=json.dumps(needs),
            EVENT=event,
            TOKEN="t0ken",
            GITHUB_API_URL=api or f"http://127.0.0.1:{self.server.server_port}",
            GITHUB_REPOSITORY="o/r",
            GITHUB_RUN_ID=str(self.RUN),
        )
        return subprocess.run(
            [sys.executable, "-I", "-c", self.script],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def cancelled(self):
        """The needs of a run concurrency cancelled seconds after it started."""
        return self.results("cancelled")

    def test_required_runs_after_any_needs_result(self):
        # success() would skip required when a need fails, and a skipped required check
        # passes the ruleset; cancelled() would leave a cancelled run without a verdict.
        self.assertEqual(self.job["if"], "always()")

    def test_every_check_green_passes(self):
        result = self.required(self.results())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.requests, [])

    def test_a_failed_need_is_red_even_when_a_newer_run_exists(self):
        self.runs = [self.make_run(self.RUN + 1)]
        for name in self.job["needs"]:
            for others in ("success", "cancelled"):
                with self.subTest(need=name, others=others):
                    needs = self.results(others)
                    needs[name]["result"] = "failure"
                    self.assertNotEqual(self.required(needs).returncode, 0)

    def test_a_cancelled_run_with_a_newer_run_of_the_same_pr_head_passes(self):
        self.runs = [self.make_run(self.RUN - 1), self.make_run(self.RUN + 1)]
        result = self.required(self.cancelled())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.RUN + 1), result.stdout)
        self.assertTrue(self.requests)
        self.assertTrue(all(auth == "Bearer t0ken" for _, auth in self.requests))

    def test_a_cancelled_run_with_a_lower_id_run_of_the_same_second_passes(self):
        # PR #432: opening the PR and labeling it created both runs at 17:43:21Z, and
        # concurrency cancelled the one with the higher id.
        same = "2026-11-03T17:43:30Z"
        self.runs = [self.make_run(self.RUN - 27, created=same)]
        result = self.required(self.cancelled())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.RUN - 27), result.stdout)

    def test_a_cancelled_run_without_a_newer_run_of_the_same_pr_head_is_red(self):
        cases = {
            "only older runs": [self.make_run(self.RUN - 1)],
            "a later run that was cancelled too": [
                self.make_run(self.RUN + 1, conclusion="cancelled")
            ],
            "an earlier run that finished": [
                self.make_run(self.RUN - 1, conclusion="success")
            ],
            "another workflow": [
                self.make_run(self.RUN + 1, workflow=self.WORKFLOW + 1)
            ],
            "another head": [self.make_run(self.RUN + 1, head="b" * 40)],
            "another PR": [self.make_run(self.RUN + 1, pr=self.PR + 1)],
        }
        for case, runs in cases.items():
            with self.subTest(case=case):
                self.runs = runs
                self.assertNotEqual(self.required(self.cancelled()).returncode, 0)

    def test_a_cancelled_run_outside_a_pr_or_without_the_api_is_red(self):
        self.runs = [self.make_run(self.RUN + 1)]
        for event in ("push", "schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                self.assertNotEqual(
                    self.required(self.cancelled(), event=event).returncode, 0
                )
        with self.subTest(api="unreachable"):
            result = self.required(self.cancelled(), api="http://127.0.0.1:9")
            self.assertNotEqual(result.returncode, 0)

    def test_the_job_may_read_the_runs_and_nothing_else(self):
        self.assertEqual(self.job.get("permissions"), {"actions": "read"})
        env = self.job["env"]
        self.assertEqual(env.get("TOKEN"), "${{ github.token }}")


@unittest.skipIf(os.name == "nt", "runs the verify job's bash step with fake commands")
class VerifyFonts(unittest.TestCase):
    """The verify job's font step ends a hung apt-get inside its limits and says where (#489).

    On 2026-11-04 the step's `apt-get update && apt-get install fonts-noto-cjk` ran 12 to
    over 15 minutes three times and the job was cancelled at its 15-minute limit. The step's
    run text from ci.yml runs here with fake sudo, apt-get, dpkg, fc-list and fc-cache first
    on PATH, and the script's limits cut to seconds: a hung apt-get must end the step red well
    inside WAIT with the command, its seconds and the diagnosis; a cached copy must not touch
    apt at all.
    """

    WAIT = 30  # seconds the test gives the step; a step with no limit of its own is still waiting
    FAKES = {
        "sudo": 'exec "$@"\n',
        "fc-cache": "exit 0\n",
        "fc-list": '[ -e "$FAKE_FONTS/NotoSansCJK-Regular.ttc" ] && echo "Noto Sans CJK TC"\n'
        "exit 0\n",
        "dpkg": 'printf "%s\\n" "$FAKE_FONTS" "$FAKE_FONTS/NotoSansCJK-Regular.ttc"\n',
        "apt-get": 'echo "apt-get $*" >> "$FAKE_CALLS"\n'
        'case "$FAKE_APT" in\n'
        "  hang) exec sleep 600 ;;\n"
        "  fail) exit 100 ;;\n"
        "esac\n"
        'case " $* " in *" install "*)\n'
        '  mkdir -p "$FAKE_FONTS" && echo font > "$FAKE_FONTS/NotoSansCJK-Regular.ttc" ;;\n'
        "esac\n",
    }

    def setUp(self):
        import yaml

        self.job = yaml.load(
            (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )["jobs"]["verify"]
        (self.step,) = [
            s
            for s in self.job["steps"]
            if re.search(r"fonts-noto-cjk|install_fonts\.sh", s.get("run", ""))
        ]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        for name, body in self.FAKES.items():
            path = fake_bin / name
            path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        self.fonts = self.tmp / "system" / "fonts"  # stands in for /usr/share/fonts/...
        self.calls = self.tmp / "calls.log"
        self.env = {
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.tmp / "home"),
            "RUNNER_TEMP": str(self.tmp),
            "V": str(self.tmp / "verify"),
            "GITHUB_ENV": str(self.tmp / "github_env"),
            "FAKE_FONTS": str(self.fonts),
            "FAKE_CALLS": str(self.calls),
            "VERIFY_FONTS_UPDATE_TIMEOUT": "2",
            "VERIFY_FONTS_INSTALL_TIMEOUT": "2",
            "VERIFY_FONTS_RESTORE_TIMEOUT": "2",
            "VERIFY_FONTS_ATTEMPTS": "2",
        }

    def run_step(self, apt: str) -> tuple[int, str, float]:
        import signal
        import time

        started = time.monotonic()
        process = subprocess.Popen(
            ["bash", "-e", "-c", self.step["run"]],
            cwd=ROOT,
            env={**self.env, "FAKE_APT": apt},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=self.WAIT)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            self.fail(
                f"the font step was still waiting on a hung apt-get after {self.WAIT} s:\n{output}"
            )
        return process.returncode, output, time.monotonic() - started

    def apt_calls(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_a_hung_apt_get_fails_the_step_with_a_diagnosis(self):
        status, output, took = self.run_step("hang")
        self.assertNotEqual(status, 0, output)
        self.assertLess(took, self.WAIT)
        self.assertRegex(
            output, r"逾時：apt-get update（第 1／2 次） 跑了 \d+ 秒仍未結束"
        )
        self.assertIn("逾時：apt-get update（第 2／2 次）", output)
        self.assertIn("---- 診斷：", output)
        self.assertIn(
            "::error title=verify fonts::fonts-noto-cjk 試了 2 次都沒裝好", output
        )
        self.assertEqual(len(self.apt_calls()), 2, self.apt_calls())

    def test_a_cached_copy_skips_apt(self):
        status, output, _ = self.run_step("ok")
        self.assertEqual(status, 0, output)
        self.assertIn("字型就緒（apt）", output)
        self.assertEqual(
            [call.split()[-1] for call in self.apt_calls()],
            ["update", "fonts-noto-cjk"],
        )
        tarball = self.tmp / "home/.cache/verify-fonts/fonts-noto-cjk.tar"
        self.assertTrue(tarball.is_file())
        # A fresh runner: the font is gone, the cache is back, and apt would fail.
        (self.fonts / "NotoSansCJK-Regular.ttc").unlink()
        self.calls.unlink()
        status, output, _ = self.run_step("fail")
        self.assertEqual(status, 0, output)
        self.assertIn("字型就緒（快取）", output)
        self.assertTrue((self.fonts / "NotoSansCJK-Regular.ttc").is_file())
        self.assertEqual(self.apt_calls(), [])

    def test_the_limits_fit_inside_the_step_and_the_cache_cannot_fail_the_job(self):
        script = (ROOT / "tools/verify/install_fonts.sh").read_text(encoding="utf-8")

        def default(name: str) -> int:
            (value,) = re.findall(rf"\${{VERIFY_FONTS_{name}:-(\d+)}}", script)
            return int(value)

        kill_after = 5  # timeout --kill-after per command
        worst = default("ATTEMPTS") * (
            default("UPDATE_TIMEOUT") + default("INSTALL_TIMEOUT") + 2 * kill_after
        ) + 2 * (default("RESTORE_TIMEOUT") + kill_after)
        self.assertIn(f"--kill-after={kill_after} ", script)
        self.assertLess(worst, int(self.step["timeout-minutes"]) * 60)
        self.assertLess(
            int(self.step["timeout-minutes"]), int(self.job["timeout-minutes"])
        )
        caches = [s for s in self.job["steps"] if "actions/cache/" in s.get("uses", "")]
        self.assertEqual(len(caches), 2, caches)
        for step in caches:
            with self.subTest(step=step["name"]):
                self.assertEqual(step.get("continue-on-error"), "true")
                self.assertIn("timeout-minutes", step)


class ProjectRules(unittest.TestCase):
    """CI 的專案規則壞了就擋（#1514 AC-3）：設定讀不到、設了的 ci_rules 模組不存在、
    import 失敗、缺必要的部分、執行時拋例外或回傳格式不對，四個模式都非 0 結束、stderr
    寫原因；changes 不寫任何旗標。沒有設定（ci_rules 是 null）時只跑通用規則、印一行提示，
    changes 把 workflow 讀的每個旗標都給 true。

    Each test runs the CLI in a temporary repository holding the core, the settings and
    their loader, the outbound core (no check set, so rule g passes) and ci.yml.
    """

    MODES = ("changes", "repository", "lint", "pr")
    COPIED = (
        "tools/ci/checks.py",
        "tools/ci/stock_lab_checks.py",
        "tools/ops/workflow.json",
        "tools/ops/workflow_config.py",
        "tools/ops/outbound.py",
        ".github/workflows/ci.yml",
    )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        for name in self.COPIED:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(
                (ROOT / name).read_text(encoding="utf-8"), encoding="utf-8"
            )
        self.settings(outbound_checks=[])
        PrRange.git(self.repo, "init", "-q", "-b", "master")
        PrRange.git(self.repo, "add", ".")
        PrRange.git(self.repo, "commit", "-q", "-m", "base")
        self.base = PrRange.git(self.repo, "rev-parse", "HEAD")
        (self.repo / "backend/app").mkdir(parents=True)
        (self.repo / "backend/app/a.py").write_text("x = 1\n", encoding="utf-8")
        PrRange.git(self.repo, "add", ".")
        PrRange.git(self.repo, "commit", "-q", "-m", "change")

    def settings(self, **change) -> None:
        path = self.repo / "tools/ops/workflow.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(change)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def rules(self, source: str, name: str = "bad_rules") -> None:
        (self.repo / f"tools/ci/{name}.py").write_text(source, encoding="utf-8")
        self.settings(ci_rules=name)

    def run_mode(self, mode: str) -> tuple[subprocess.CompletedProcess, str]:
        output = self.repo.parent / f"{self.repo.name}-github-output"
        output.write_text("", encoding="utf-8")
        self.addCleanup(output.unlink, missing_ok=True)
        env = {
            **os.environ,
            "GITHUB_OUTPUT": str(output),
            "PR_BODY": "Closes #1\n",
            "PR_LABELS": "[]",
        }
        result = subprocess.run(
            [sys.executable, "-B", "tools/ci/checks.py", mode, "--base", self.base],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=env,
        )
        return result, output.read_text(encoding="utf-8")

    def assert_blocked(self, *reason: str) -> None:
        for mode in self.MODES:
            result, output = self.run_mode(mode)
            self.assertNotEqual(result.returncode, 0, (mode, result.stdout))
            self.assertIn(f"checks.py {mode}: CI 專案規則不能用", result.stderr, mode)
            for words in reason:
                self.assertIn(words, result.stderr, mode)
            # changes never gives a flag, so no job is skipped on a false one.
            self.assertEqual(output, "", mode)
            self.assertNotIn('"required"', result.stdout, mode)

    def test_the_settings_cannot_be_read(self):
        (self.repo / "tools/ops/workflow.json").unlink()
        self.assert_blocked("流程設定讀不到", "workflow.json")

    def test_a_file_without_ci_rules_cannot_be_read(self):
        path = self.repo / "tools/ops/workflow.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["ci_rules"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assert_blocked("缺鍵 ci_rules")

    def test_the_module_set_does_not_exist(self):
        self.settings(ci_rules="no_such_rules")
        self.assert_blocked("ci/no_such_rules.py 不存在")

    def test_the_module_fails_to_import(self):
        self.rules("import no_such_module_anywhere\n")
        self.assert_blocked("bad_rules 載入失敗：ModuleNotFoundError")
        self.rules("raise SystemExit(0)\n", "exits_rules")
        self.assert_blocked("exits_rules 載入失敗：SystemExit")

    def test_the_module_lacks_a_part(self):
        source = (ROOT / "tools/ci/stock_lab_checks.py").read_text(encoding="utf-8")
        self.rules(source + "\ndel product_paths, SCREENSHOT_SCOPE\n")
        self.assert_blocked("bad_rules 缺少 product_paths、SCREENSHOT_SCOPE")
        self.rules(source + "\nHIGH_RISK_PATHS = 'tools/ops/'\n", "value_rules")
        self.assert_blocked("value_rules.HIGH_RISK_PATHS 要是路徑樣式的字串陣列")

    RAISING = (
        "HIGH_RISK_PATHS = ()\n"
        "SCREENSHOT_SCOPE = 'ui'\n"
        "def change_flags(paths): raise RuntimeError('boom')\n"
        "def lint_commands(): raise RuntimeError('boom')\n"
        "def product_paths(paths): raise RuntimeError('boom')\n"
        "def screenshot_paths(paths): raise RuntimeError('boom')\n"
        "def repository_errors(): raise RuntimeError('boom')\n"
    )

    def test_the_module_raises(self):
        self.rules(self.RAISING)
        self.assert_blocked("拋出 RuntimeError: boom")
        self.rules(self.RAISING.replace("raise RuntimeError('boom')", "exit(3)"), "ex")
        self.assert_blocked("拋出 SystemExit: 3")

    def test_the_module_answers_in_the_wrong_shape(self):
        self.rules(self.RAISING.replace("raise RuntimeError('boom')", "return None"))
        self.assert_blocked("回傳的格式不對")
        flags = self.RAISING.replace("raise RuntimeError('boom')", "return ['x']")
        self.rules(flags.replace("return ['x']", "return {'python': 'yes'}", 1), "f")
        result, output = self.run_mode("changes")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("f.change_flags 回傳的格式不對", result.stderr)
        self.assertEqual(output, "")

    def test_without_project_rules_only_the_core_runs(self):
        self.settings(ci_rules=None)
        notice = "沒有設定 CI 專案規則（tools/ops/workflow.json ci_rules 是 null）"
        result, output = self.run_mode("changes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(notice, result.stderr)
        # Every output ci.yml reads from the changes job, true: more jobs, never fewer.
        self.assertEqual(output.split(), ["frontend=true", "python=true"])
        result, _ = self.run_mode("lint")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(notice, result.stderr)
        self.assertIn("沒有 lint 命令", result.stdout)
        result, _ = self.run_mode("repository")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(notice, result.stderr)
        # backend/app is no product path without rules: no AC section, no label asked.
        result, _ = self.run_mode("pr")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(notice, result.stderr)
        self.assertEqual(result.stderr.count(notice), 1)
        # The core's rules still run: e, a closing keyword in a commit message.
        (self.repo / "x.md").write_text("x\n", encoding="utf-8")
        PrRange.git(self.repo, "add", ".")
        PrRange.git(self.repo, "commit", "-q", "-m", "fixes #3")
        result, _ = self.run_mode("pr")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("e: commit", result.stderr)

    def test_stock_labs_rules_are_the_ones_set(self):
        """The settings name stock_lab_checks, and a change to backend/app runs python."""
        result, output = self.run_mode("changes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.split(), ["python=true", "frontend=true"])
        self.assertNotIn("沒有設定 CI 專案規則", result.stderr)


class EventSourcesRunInTheContainer(unittest.TestCase):
    def test_every_event_source_is_runtime_code(self):
        """#1514: the modules workflow.json event_sources names run in the scheduler
        container (the monitor loads them; the host runner runs their read there), so
        the Windows check reads them; a new source cannot be left out."""
        sources = json.loads(
            (ROOT / "tools/ops/workflow.json").read_text(encoding="utf-8")
        )["event_sources"]
        self.assertIn("stock_lab_events", sources)
        for source in sources:
            name = f"tools/ops/{source}.py"
            self.assertTrue((ROOT / name).is_file(), name)
            self.assertTrue(any(path_matches(name, p) for p in RUNTIME_PATHS), name)


if __name__ == "__main__":
    unittest.main()
