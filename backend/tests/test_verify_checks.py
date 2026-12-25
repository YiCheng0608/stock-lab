"""tools/verify/page_checks.py, the CI checks of the five main pages (Issue #243).

The features labels must match the implemented checks (a check labeled CI in
features/*.md without code, or code without a CI label, fails).  The checks
themselves run on hand-written page text and API payloads; the CI ``verify``
job runs them on real screenshots of the fixture database.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime
from types import SimpleNamespace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FEATURES = ROOT / ".claude" / "skills" / "verify-stock-lab" / "features"


def _load():
    spec = importlib.util.spec_from_file_location(
        "page_checks", ROOT / "tools" / "verify" / "page_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["page_checks"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


page_checks = _load()


# ---- features labels ----


def test_every_ci_check_in_features_is_implemented():
    labels = page_checks.feature_checks()
    assert all(labels[page] for page in page_checks.PAGES), labels
    assert page_checks.registry_problems(labels, page_checks.CHECKS) == []


def test_every_feature_check_has_a_type():
    for page, codes in page_checks.feature_checks().items():
        for code, kind in codes.items():
            assert kind in ("CI", "人工"), (page, code, kind)


def _features_with(tmp_path: Path, page: str, row: str) -> Path:
    copy = tmp_path / "features"
    shutil.copytree(FEATURES, copy)
    path = copy / f"{page}.md"
    text = path.read_text(encoding="utf-8")
    head, rest = text.split("\n## 檢查\n", 1)
    section, tail = rest.split("\n## ", 1)
    path.write_text(
        head + "\n## 檢查\n" + section.rstrip("\n") + f"\n{row}\n\n## " + tail,
        encoding="utf-8",
    )
    return copy


def test_a_new_ci_check_without_code_fails(tmp_path):
    features = _features_with(tmp_path, "today", "| T99 | CI | 新檢查 | 某條件 |")
    problems = page_checks.registry_problems(
        page_checks.feature_checks(features), page_checks.CHECKS
    )
    assert problems == ["today.md T99: labeled CI but not implemented"]


def test_every_manual_check_has_a_sampler():
    labels = page_checks.feature_checks()
    manual = {
        (page, code)
        for page, codes in labels.items()
        for code, kind in codes.items()
        if kind == "人工"
    }
    assert {("news", "N7"), ("news", "N8"), ("today", "T10")} <= manual
    assert all(code in page_checks.MANUAL[page] for page, code in manual)


def test_a_manual_check_without_a_sampler_fails(tmp_path):
    # #251: the sample is fixed by code, not picked by whoever judges it.
    features = _features_with(
        tmp_path, "news", "| N99 | 人工 | 摘要合理 | agent 判斷 |"
    )
    labels = page_checks.feature_checks(features)
    assert labels["news"]["N99"] == "人工"
    assert page_checks.registry_problems(labels, page_checks.CHECKS) == [
        "news.md N99: labeled 人工 but has no sampler"
    ]


def test_a_sampler_without_a_manual_label_fails(tmp_path):
    features = tmp_path / "features"
    shutil.copytree(FEATURES, features)
    path = features / "today.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("| T10 | 人工 |", "| T10 | CI |"),
        encoding="utf-8",
    )
    problems = page_checks.registry_problems(
        page_checks.feature_checks(features), page_checks.CHECKS
    )
    assert problems == [
        "today.md T10: labeled CI but not implemented",
        "today T10: sampled but today.md does not label it 人工",
    ]


def test_a_check_without_a_type_fails(tmp_path):
    features = _features_with(tmp_path, "themes", "| G99 | 新檢查 | 某條件 |")
    problems = page_checks.registry_problems(
        page_checks.feature_checks(features), page_checks.CHECKS
    )
    assert problems == ["themes.md G99: 類型 is '新檢查', not CI or 人工"]


def test_code_that_features_label_manual_fails(tmp_path):
    features = tmp_path / "features"
    shutil.copytree(FEATURES, features)
    path = features / "actions.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("| A5 | CI |", "| A5 | 人工 |"),
        encoding="utf-8",
    )
    problems = page_checks.registry_problems(
        page_checks.feature_checks(features), page_checks.CHECKS
    )
    assert problems == [
        "actions.md A5: labeled 人工 but has no sampler",
        "actions A5: implemented but actions.md does not label it CI",
    ]


# ---- page text ----


def test_normalize_keeps_tabs_and_collapses_spaces():
    assert page_checks.normalize("  資料　 2026/10/16  ") == "資料 2026/10/16"
    assert page_checks.normalize("排名\t族群\t") == "排名\t族群\t"


def test_normalize_treats_unicode_spaces_as_spaces():
    # Issue #249: news 2845's title has "\xa0 ", which the browser shows as one space.
    title = "交易真相\xa0 網友反問"
    assert page_checks.normalize(title) == "交易真相 網友反問"
    assert page_checks.normalize(" 資料 2026/10/16\xa0") == "資料 2026/10/16"
    # The expected string from the API is normalized too, not only the page text.
    assert page_checks.Text("p.txt", "交易真相 網友反問\n").has(title)


def test_text_skips_blank_lines_and_keeps_line_numbers():
    text = page_checks.Text("p.txt", "明日候選\n\n  \n資料 2026/10/16\n3 檔\n")
    assert text.lines == ["明日候選", "資料 2026/10/16", "3 檔"]
    i = text.find("明日候選")
    assert text.after(i) == "資料 2026/10/16"
    assert text.after(i, 2) == "3 檔"
    assert text.after(i, 3) is None
    assert text.at(text.find("3 檔")) == "p.txt 第 5 行"


# ---- checks on fake pages ----


class FakeRun(page_checks.Run):
    """Serves fixed API payloads and page text instead of HTTP and screenshots."""

    def __init__(self, tmp_path, payloads, pages, facts=None, metas=None):
        super().__init__(
            "http://api",
            "http://web",
            tmp_path / "db",
            tmp_path / "out",
            now=datetime(2026, 10, 24, 12, tzinfo=page_checks.TAIPEI),
        )
        self.payloads = payloads
        self.pages = pages
        self.fake_facts = facts or {}
        self.metas = metas or {}

    def get(self, path, name=None):
        if path not in self.payloads:
            raise page_checks.Undetermined(f"/api/{path} 回 404")
        return self.payloads[path]

    def facts(self, stock=None):
        return self.fake_facts

    def shoot(self, shot):
        return self.metas.get(
            shot.name, {width: {"width": width, "ready": True} for width in shot.widths}
        )

    def text(self, shot, width=1280):
        key = f"{shot.name}-{width}"
        if key not in self.pages:
            raise page_checks.Undetermined(f"{key} 未 ready")
        return page_checks.Text(f"{key}.txt", self.pages[key])


def _candidates(count=2, inference=True):
    return {
        "status": "success",
        "trading_date": "2026-10-16",
        "candidate_count": count,
        "items": [
            {
                "rank": n + 1,
                "instrument": {"symbol": f"910{n}"},
                "components": {"news_sentiment": {"inference": inference}},
                # #1 has a note, #2 none: their entries read AI 推論 ▸ and AI 說明 ▸.
                "llm_note": {"status": "done"} if n == 0 else None,
            }
            for n in range(count)
        ],
    }


# The 1280 list (#510): the navbar's 今日名單 link, the section title (no eyebrow), then rows
# whose title line starts `#<rank> <symbol> <name>`, then the opened detail.
TODAY_CANDIDATES = (
    "今日名單\n我的追蹤\n"
    "規則名單\n資料 2026/10/16\n2 檔\n2026/10/16 收盤後條件成立\n策略說明 →\n"
    "#1 9100 示範一 上市 · 半導體（產業 #1）\n突破型\n2026/10/16 收盤已突破 21.10 元\n"
    "收盤（元）\n21.10\n+0.48%\nRR\n1.60 倍\nAI 推論 ▸\n"
    "AI 進出點說明\nAI 推論\n" + page_checks.CANDIDATE_DISCLAIMER + "\n來源：訊號 a\n"
    "#2 9101 示範二 上櫃 · 無所屬族群\n回踩型\n2026/10/16 已拉回到支撐區\n"
    "收盤（元）\n13.20\n漲跌待核實\nRR\n1.60 倍\nAI 說明 ▸\n"
    "AI 進出點說明\nAI 推論\n" + page_checks.CANDIDATE_DISCLAIMER + "\n來源：訊號 b\n"
    "熱門族群\n#1\n半導體\n"
)


def test_t7_and_t8_pass_on_matching_text(tmp_path):
    run = FakeRun(
        tmp_path,
        {"candidates": _candidates()},
        {"today-1280": TODAY_CANDIDATES},
        {"candidate_run_latest_trading_date": "2026-10-16"},
    )
    assert "名次列 2、來源行 2 = items" in page_checks.t7(run)
    result = page_checks.t8(run)
    assert "`AI 推論` 2 行" in result and "`AI 推論 ▸` 1、`AI 說明 ▸` 1" in result


def test_t7_fails_on_the_old_candidate_rows(tmp_path):
    # Before #493 the rank was a cell of its own (`#1<TAB>9100 …`), and before #276 a card
    # (`#1` on a line of its own); neither is a 今日名單 row.
    for old in ("\t", "\n"):
        page = TODAY_CANDIDATES.replace("#1 ", "#1" + old).replace("#2 ", "#2" + old)
        run = FakeRun(
            tmp_path,
            {"candidates": _candidates()},
            {"today-1280": page},
            {"candidate_run_latest_trading_date": "2026-10-16"},
        )
        with pytest.raises(
            page_checks.Fail, match=r"`#n` 名次列 \[\]，預期依 items \[1, 2\]"
        ):
            page_checks.t7(run)


def test_t7_reads_the_section_title_not_the_navbar_link(tmp_path):
    # #493: the navbar 今日名單 comes first; since #1146 the section title is 規則名單 (the
    # rule list folded under the AI list), and the navbar link is never taken for it.
    page = TODAY_CANDIDATES.replace("規則名單\n資料", "資料", 1)
    run = FakeRun(
        tmp_path,
        {"candidates": _candidates()},
        {"today-1280": page},
        {"candidate_run_latest_trading_date": "2026-10-16"},
    )
    with pytest.raises(page_checks.Fail, match="缺整行 `規則名單`"):
        page_checks.t7(run)


def test_t7_counts_only_the_rank_rows_before_the_groups(tmp_path):
    # The group rows' `#1` after 熱門族群 is not a candidate row.
    run = FakeRun(
        tmp_path,
        {"candidates": _candidates(count=1)},
        {"today-1280": TODAY_CANDIDATES.replace("2 檔", "1 檔")},
        {"candidate_run_latest_trading_date": "2026-10-16"},
    )
    with pytest.raises(
        page_checks.Fail, match=r"`#n` 名次列 \[1, 2\]，預期依 items \[1\]"
    ):
        page_checks.t7(run)


def test_t8_fails_when_an_ai_entry_does_not_match_the_note(tmp_path):
    page = TODAY_CANDIDATES.replace("AI 說明 ▸", "AI 推論 ▸")
    run = FakeRun(tmp_path, {"candidates": _candidates()}, {"today-1280": page})
    with pytest.raises(
        page_checks.Fail, match="`AI 推論 ▸` 2 個、`AI 說明 ▸` 0 個，預期 1／1"
    ):
        page_checks.t8(run)


# The 1280 hot groups card (#510): one head line, the date and the returns note once, then
# five rows of two lines (`#n`, the name, the score; the returns).
def _board(count=6):
    return {
        "meta": {"trading_date": "2026-10-16"},
        "items": [{"display_name": f"族群{n}"} for n in range(1, count + 1)],
    }


TODAY_GROUPS = (
    "熱門族群\n產業\n題材\n完整排行 →\n資料 2026/10/16\n"
    + page_checks.GROUP_RETURNS_NOTE
    + "\n"
    + "".join(
        f"#{n}\n族群{n}\n分數 8{n}.00\n1 日 +0.10% 5 日 +1.00% 20 日 +2.00%\n"
        for n in range(1, 6)
    )
    + page_checks.FOOTER_FIRST_LINE
    + "\n"
)


def test_t5_passes_on_the_five_two_line_rows(tmp_path):
    run = FakeRun(
        tmp_path,
        {"themes?board=industry&limit=5": _board()},
        {"today-1280": TODAY_GROUPS},
    )
    assert page_checks.t5(run).startswith("5 列（`#n` 與名稱）= items 前 5 名")


def test_t5_fails_on_a_missing_note_or_a_row_out_of_order(tmp_path):
    payloads = {"themes?board=industry&limit=5": _board()}
    no_note = TODAY_GROUPS.replace(page_checks.GROUP_RETURNS_NOTE + "\n", "")
    run = FakeRun(tmp_path, payloads, {"today-1280": no_note})
    with pytest.raises(
        page_checks.Fail, match="缺整行 `1／5／20 日為相對加權指數的報酬`"
    ):
        page_checks.t5(run)
    swapped = TODAY_GROUPS.replace("#1\n族群1\n", "#1\n族群2\n", 1)
    run = FakeRun(tmp_path, payloads, {"today-1280": swapped})
    with pytest.raises(page_checks.Fail, match="`熱門族群` 列 \\['族群2', '族群2'"):
        page_checks.t5(run)


def test_t7_fails_when_the_page_drops_the_candidates(tmp_path):
    run = FakeRun(
        tmp_path,
        {"candidates": _candidates()},
        {"today-1280": "規則名單\n資料 2026/10/16\n2 檔\n"},
        {"candidate_run_latest_trading_date": "2026-10-16"},
    )
    with pytest.raises(page_checks.Fail, match=r"`#n` 名次列 \[\]，預期依 items"):
        page_checks.t7(run)


def test_t8_fails_on_inference_marks_on_facts_or_repeated(tmp_path):
    # #661 AC-2: the 來源 line is a fact (no 推論), one 「AI 推論」 per AI note block, and an
    # inferred reason that already says 「（推論）」 has no second 推論 badge.
    cases = [
        (
            TODAY_CANDIDATES.replace("來源：訊號 b", "來源：訊號 b（推論）"),
            "#2 9101 來源行帶推論字樣",
        ),
        (
            TODAY_CANDIDATES.replace(
                "AI 進出點說明\nAI 推論\n", "AI 進出點說明\nAI 推論\nAI 推論\n", 1
            ),
            "`AI 推論` 3 行，預期每個 AI 進出點說明區塊一個",
        ),
        (
            TODAY_CANDIDATES.replace(
                "來源：訊號 a\n", "來源：訊號 a\n近 3 日 1 則偏多新聞（推論）\n推論\n"
            ),
            "推論理由後又有 `推論` badge",
        ),
    ]
    for page, message in cases:
        run = FakeRun(tmp_path, {"candidates": _candidates()}, {"today-1280": page})
        with pytest.raises(page_checks.Fail, match=message):
            page_checks.t8(run)


# ---- T11 market overview, T12 block order (#276) ----


def _overview(tpex_status="available"):
    twse = {
        "exchange": "TWSE",
        "status": "available",
        "index": {"close": 46041.43, "change": -846.34, "change_pct": -0.0181},
        "turnover": {
            "value": 933437473560,
            "scope": "twse_all_securities",
            "scope_label": "集中市場總計（含 ETF、權證等）",
        },
        "breadth": {
            "advancers": 247,
            "decliners": 756,
            "unchanged": 74,
            "limit_up": 3,
            "limit_down": 5,
        },
    }
    tpex = (
        {
            "exchange": "TPEx",
            "status": "available",
            "index": {"close": 381.69, "change": -13.73, "change_pct": -0.0347},
            "turnover": {
                "value": 225545000000,
                "scope": "tpex_stocks",
                "scope_label": "上櫃股票",
            },
            "breadth": {
                "advancers": 146,
                "decliners": 659,
                "unchanged": 63,
                "limit_up": 17,
                "limit_down": 11,
            },
        }
        if tpex_status == "available"
        else {"exchange": "TPEx", "status": "unavailable", "reason": "not_collected"}
    )
    return {
        "market_overview": {"trading_date": "2026-10-22", "exchanges": [twse, tpex]}
    }


def _summary(**extra):
    row = {
        "trading_date": "2026-10-22",
        "index_close": 46041.43,
        "index_change": -846.34,
        "turnover": 933437473560,
        "advancers": 247,
        "decliners": 756,
    }
    return {**row, **extra}


TPEX_SUMMARY = {
    "trading_date": "2026-10-22",
    "index_close": 381.69,
    "index_change": -13.73,
    "turnover": 225545000000,
    "advancers": 146,
    "decliners": 659,
}
# The market page (/market, Issue 549): the overview block's title, date badge and 資料說明, then the widgets.
OVERVIEW_PAGE = (
    "大盤\n上市、上櫃的收盤概況與加權指數走勢。\n大盤概況\n資料 2026/10/22\n資料說明\n"
    "成交金額範圍：上市為集中市場總計（含 ETF、權證等）；上櫃為上櫃股票\n"
    "加權指數\n點\n46,041.43\n-846.34（-1.81%）\n"
    "櫃買指數\n點\n381.69\n-13.73（-3.47%）\n"
    "成交金額\n億元\n上市 9,334.37 集中市場總計\n上櫃 2,255.45 上櫃股票\n"
    "漲跌家數（股票）\n括號為漲停／跌停\n"
    "上市 上漲 247 · 下跌 756 · 平盤 74（3／5）\n"
    "上櫃 上漲 146 · 下跌 659 · 平盤 63（17／11）\n"
)


def test_t11_passes_when_the_widgets_show_the_api_and_db_values(tmp_path):
    run = FakeRun(
        tmp_path,
        {"dashboard": _overview()},
        {"market-1280": OVERVIEW_PAGE},
        {"market_summary_latest": {"TWSE": _summary(), "TPEx": TPEX_SUMMARY}},
    )
    assert "TWSE 46,041.43、TPEx 381.69" in page_checks.t11(run)


def test_t11_fails_on_a_widget_that_differs_from_the_api(tmp_path):
    run = FakeRun(
        tmp_path,
        {"dashboard": _overview()},
        {"market-1280": OVERVIEW_PAGE.replace("上市 9,334.37", "上市 9,334.38")},
        {"market_summary_latest": {"TWSE": _summary(), "TPEx": TPEX_SUMMARY}},
    )
    with pytest.raises(
        page_checks.Fail, match="TWSE 缺整行 `上市 9,334.37 集中市場總計`"
    ):
        page_checks.t11(run)


def test_t11_fails_on_an_api_value_that_differs_from_the_db(tmp_path):
    facts = {"TWSE": _summary(advancers=248), "TPEx": TPEX_SUMMARY}
    run = FakeRun(
        tmp_path,
        {"dashboard": _overview()},
        {"market-1280": OVERVIEW_PAGE},
        {"market_summary_latest": facts},
    )
    with pytest.raises(
        page_checks.Fail, match="TWSE breadth.advancers 247 ≠ DB advancers 248"
    ):
        page_checks.t11(run)


def test_t11_unavailable_needs_its_copy_and_no_db_row_of_the_day(tmp_path):
    page = (
        OVERVIEW_PAGE.replace("；上櫃為上櫃股票", "")
        .replace("381.69\n-13.73（-3.47%）", "上櫃大盤資料未取得")
        .replace("上櫃 2,255.45 上櫃股票", "上櫃大盤資料未取得")
    )
    facts = {"market_summary_latest": {"TWSE": _summary()}}
    run = FakeRun(
        tmp_path, {"dashboard": _overview("unavailable")}, {"market-1280": page}, facts
    )
    assert "TPEx 未取得" in page_checks.t11(run)
    facts = {"market_summary_latest": {"TWSE": _summary(), "TPEx": TPEX_SUMMARY}}
    run = FakeRun(
        tmp_path, {"dashboard": _overview("unavailable")}, {"market-1280": page}, facts
    )
    with pytest.raises(
        page_checks.Fail,
        match="TPEx 為 unavailable，但 DB market_summaries 有 2026-10-22 的列",
    ):
        page_checks.t11(run)


def test_fixed_rounds_like_the_page():
    # formatFixed rounds with JS toFixed: the exact binary value, a tie away from
    # zero. Python round() keeps a tie even (1.125 -> 1.12) and would fail T11.
    assert page_checks.fixed(1.125, 2) == "1.13"
    assert page_checks.fixed(-1.125, 2, True) == "-1.13"
    assert page_checks.fixed(1234.5, 0) == "1,235"
    assert page_checks.fixed(2.675, 2) == "2.67"  # 2.67499999… in binary, as toFixed
    assert page_checks.fixed(0.004, 2, True) == "0.00"  # rounds to zero: no sign


def test_t11_passes_on_a_change_that_rounds_at_a_half(tmp_path):
    overview = _overview()
    twse = overview["market_overview"]["exchanges"][0]
    twse["index"] = {"close": 46041.43, "change": 1.125, "change_pct": 0.0000244}
    page = OVERVIEW_PAGE.replace("-846.34（-1.81%）", "+1.13（0.00%）")
    run = FakeRun(
        tmp_path,
        {"dashboard": overview},
        {"market-1280": page},
        {
            "market_summary_latest": {
                "TWSE": _summary(index_change=1.125),
                "TPEx": TPEX_SUMMARY,
            }
        },
    )
    assert "TWSE 46,041.43" in page_checks.t11(run)


def test_t11_fails_on_the_old_page_without_an_overview(tmp_path):
    run = FakeRun(
        tmp_path,
        {"dashboard": _overview()},
        {"market-1280": "資料截至\n2026/10/22\nTWSE／TPEx 官方資料\n"},
        {"market_summary_latest": {"TWSE": _summary(), "TPEx": TPEX_SUMMARY}},
    )
    with pytest.raises(page_checks.Fail, match="TWSE 缺整行 `46,041.43`"):
        page_checks.t11(run)


def test_t11_reads_the_market_page_and_its_date_badge(tmp_path):
    facts = {"market_summary_latest": {"TWSE": _summary(), "TPEx": TPEX_SUMMARY}}
    # Issue 549: the overview on the today page no longer counts.
    run = FakeRun(
        tmp_path, {"dashboard": _overview()}, {"today-1280": OVERVIEW_PAGE}, facts
    )
    with pytest.raises(page_checks.Undetermined, match="market-1280 未 ready"):
        page_checks.t11(run)
    page = OVERVIEW_PAGE.replace(
        "大盤概況\n資料 2026/10/22", "大盤概況\n資料 2026/10/21"
    )
    run = FakeRun(tmp_path, {"dashboard": _overview()}, {"market-1280": page}, facts)
    with pytest.raises(
        page_checks.Fail, match="下一行是 '資料 2026/10/21'，預期 `資料 2026/10/22`"
    ):
        page_checks.t11(run)
    # #661: with the page date (the navbar's) the same day, the card has no badge of its own.
    same_day = {**_overview(), "as_of": "2026-10-22T09:00:00"}
    run = FakeRun(
        tmp_path, {"dashboard": same_day}, {"market-1280": OVERVIEW_PAGE}, facts
    )
    with pytest.raises(
        page_checks.Fail, match="`大盤概況` 與頁面同日 2026/10/22，不應再有日期 badge"
    ):
        page_checks.t11(run)
    run = FakeRun(
        tmp_path,
        {"dashboard": same_day},
        {
            "market-1280": OVERVIEW_PAGE.replace(
                "大盤概況\n資料 2026/10/22\n", "大盤概況\n"
            )
        },
        facts,
    )
    page_checks.t11(run)


def test_today_shots_include_the_market_page():
    shots = page_checks.today_shots(None)
    # The shared chart of another row is selected through ?index= (Issue 564), at 1280 only.
    assert [(shot.name, shot.path, shot.widths) for shot in shots] == [
        ("today", "/", (1280, 390)),
        # The other phone widths for the touch targets (T31, #1667).
        ("today-touch", "/", (360, 430)),
        # The AI list's hold tab (#1232); the page opens on the short tab.
        ("today-ai-hold", "/?list=hold", (1280, 390)),
        # The page's second list (Issue 769), selected through ?list=.
        ("today-mainstream", "/?list=mainstream", (1280, 390)),
        # And its third (Issue 882).
        ("today-h2", "/?list=h2", (1280, 390)),
        # And its fourth (#1019).
        ("today-x4", "/?list=x4", (1280, 390)),
        # 近 60 日入選過 of the third and fourth (#1021), selected through ?view=.
        ("today-h2-recent", "/?list=h2&view=recent", (1280, 390)),
        ("today-x4-recent", "/?list=x4&view=recent", (1280, 390)),
        ("market", "/market", (1280, 390)),
        ("market-tpex", "/market?index=tpex", (1280,)),
        ("market-tx", "/market?index=tx", (1280,)),
    ]


# The today page's one market line (Issue 549): the two indexes, the date, the link.
SUMMARY_PAGE = (
    "規則名單\n資料 2026/10/22\n資料截至 2026/10/22 · TWSE／TPEx 官方資料 · 官方單日快照\n"
    "大盤\n加權 46,041.43 -1.81%\n櫃買 381.69 -3.47%\n資料 2026/10/22\n看大盤 →\n"
    "條件已成立 · 依評分排序\n規則名單\n資料 2026/10/16\n2 檔\n"
)


def test_t14_passes_on_the_summary_line(tmp_path):
    run = FakeRun(tmp_path, {"dashboard": _overview()}, {"today-1280": SUMMARY_PAGE})
    assert "`加權 46,041.43 -1.81%`" in page_checks.t14(run)


def test_t14_unavailable_and_missing_pct(tmp_path):
    overview = _overview("unavailable")
    overview["market_overview"]["exchanges"][0]["index"]["change_pct"] = None
    page = SUMMARY_PAGE.replace("-1.81%", "—").replace(
        "櫃買 381.69 -3.47%", "櫃買 未取得"
    )
    run = FakeRun(tmp_path, {"dashboard": overview}, {"today-1280": page})
    assert "`櫃買 未取得`" in page_checks.t14(run)


def test_t14_fails_on_a_wrong_value_or_the_old_widgets(tmp_path):
    page = SUMMARY_PAGE.replace("-3.47%", "-3.48%")
    run = FakeRun(tmp_path, {"dashboard": _overview()}, {"today-1280": page})
    with pytest.raises(page_checks.Fail, match="預期 `加權 46,041.43 -1.81%`"):
        page_checks.t14(run)
    page = SUMMARY_PAGE + "漲跌家數（股票）\n括號為漲停／跌停\n"
    run = FakeRun(tmp_path, {"dashboard": _overview()}, {"today-1280": page})
    with pytest.raises(page_checks.Fail, match="仍有大盤概況"):
        page_checks.t14(run)
    # The old page: four widgets and no summary line.
    run = FakeRun(tmp_path, {"dashboard": _overview()}, {"today-1280": OVERVIEW_PAGE})
    with pytest.raises(page_checks.Fail, match="缺整行 `加權 46,041.43 -1.81%`"):
        page_checks.t14(run)


def _taiex_bars(closes):
    """Close-only twse_index rows (開＝高＝低＝收) as the bars API returns them today; None is a suspended day."""

    bars = [
        {
            "date": f"2026-10-{day:02d}",
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "is_suspended": close is None,
        }
        for day, close in closes
    ]
    return {
        "count": len(bars),
        "data_as_of": bars[-1]["date"] if bars else None,
        "bars": bars,
    }


TAIEX_PATH = "stocks/TWSE/TAIEX/bars?interval=day&limit=250"
TPEX_PATH = "stocks/TPEx/TPEX/bars?interval=day&limit=250"
TX_PATH = "stocks/TAIFEX/TX/bars?interval=day&limit=250"
ATTRIBUTION = "資料來源：臺灣期貨交易所（政府資料開放平臺，政府資料開放授權條款第1版）"
# One stock-page K-line card per page (decision 6715021190, Issue 552/564): 加權指數 by default with close-only
# rows, the TPEx index selected through ?index= with no bars (no instrument yet: 404), TX with one real bar in whole
# points, then its footer. Each page has the index table before the chart.
TABLE_HEAD = "大盤概況\n資料 2026/10/22\n指數總表\n資料 2026/10/22\n"
TAIEX_PAGE = TABLE_HEAD + (
    "技術指標\n加權指數日線\n資料 2026/10/22\n日K\n週K\nMA5\n"
    "來源 臺灣證券交易所\n最近 2 根日線\n查看圖表資料表（最近 30 根）\n"
    "日期\t開（點）\t高（點）\t低（點）\t收（點）\t成交量（張）\tMA5（點）\n"
    "2026/10/22\t46,041.43\t46,041.43\t46,041.43\t46,041.43\t\t\n"
    "2026/10/21\t46,887.77\t46,887.77\t46,887.77\t46,887.77\t\t\n"
)
TPEX_PAGE = TABLE_HEAD + (
    "技術指標\n櫃買指數日線\n資料日期未提供\n日K\n週K\n無資料\n來源未提供日線\n"
)
TX_PAGE = TABLE_HEAD + (
    "技術指標\n台指期近月日線\n資料 2026/10/22\n日K\n週K\n"
    "來源 臺灣期貨交易所\n最近 1 根日線\n查看圖表資料表（最近 30 根）\n"
    "日期\t開（點）\t高（點）\t低（點）\t收（點）\t成交量（口）\tMA5（點）\n"
    "2026/10/22\t46,100\t46,330\t45,900\t46,272\t55,226\t\n"
    "2026/10/22 合約 2026/11 · 未平倉 115,258 口 · 結算價 46,234\n"
    f"自 2026/10/22 起收集，無更早歷史；近月合約：每月第三個週三（到期日）起改用次月，換月不做價差調整；只含一般交易時段\n{ATTRIBUTION}\n"
)


def _chart_pages(taiex=TAIEX_PAGE, tpex=TPEX_PAGE, tx=TX_PAGE):
    return {"market-1280": taiex, "market-tpex-1280": tpex, "market-tx-1280": tx}


def _payloads(taiex_close=46041.43):
    tx = {
        "date": "2026-10-22",
        "open": 46100,
        "high": 46330,
        "low": 45900,
        "close": 46272,
    }
    return {
        TAIEX_PATH: _taiex_bars([(21, 46887.77), (22, taiex_close)]),
        TX_PATH: {"count": 1, "data_as_of": "2026-10-22", "bars": [tx]},
    }


def test_t15_passes_on_the_shared_chart_of_each_selection(tmp_path):
    run = FakeRun(tmp_path, _payloads(), _chart_pages())
    summary = page_checks.t15(run)
    assert "`2026/10/22\t46,041.43\t46,041.43\t46,041.43\t46,041.43`" in summary
    assert "`櫃買指數日線` `來源未提供日線`" in summary
    assert "`2026/10/22\t46,100\t46,330\t45,900\t46,272`" in summary


def test_t15_fails_on_a_wrong_close_a_missing_chart_or_attribution(tmp_path):
    run = FakeRun(tmp_path, _payloads(46041.44), _chart_pages())
    with pytest.raises(page_checks.Fail, match="資料表缺最新一根"):
        page_checks.t15(run)
    run = FakeRun(
        tmp_path,
        _payloads(),
        _chart_pages(tpex=TPEX_PAGE.replace("櫃買指數日線\n", "")),
    )
    with pytest.raises(page_checks.Fail, match="缺整行 `櫃買指數日線`"):
        page_checks.t15(run)
    page = TX_PAGE.replace(ATTRIBUTION, "資料來源：臺灣期貨交易所")
    run = FakeRun(tmp_path, _payloads(), _chart_pages(tx=page))
    with pytest.raises(page_checks.Fail, match="台指期之後缺整行"):
        page_checks.t15(run)
    # TX in two decimals (an index's format) is not the futures card.
    page = TX_PAGE.replace(
        "46,100\t46,330\t45,900\t46,272", "46,100.00\t46,330.00\t45,900.00\t46,272.00"
    )
    run = FakeRun(tmp_path, _payloads(), _chart_pages(tx=page))
    with pytest.raises(page_checks.Fail, match="`台指期近月日線`：資料表缺最新一根"):
        page_checks.t15(run)
    # A meta line with more than the count (the close-line chart, or before Issue 729) is not the whole line.
    old = TAIEX_PAGE.replace(
        "最近 2 根日線\n", "最近 2 根日線；缺日不補、停牌不畫 K 線\n"
    )
    run = FakeRun(tmp_path, _payloads(), _chart_pages(taiex=old))
    with pytest.raises(page_checks.Fail, match="缺整行 `最近 2 根日線"):
        page_checks.t15(run)


def test_t15_fails_on_more_than_one_chart_or_a_chart_before_the_table(tmp_path):
    # The page before Issue 564: three charts on /market.
    page = TAIEX_PAGE + "櫃買指數日線\n台指期近月日線\n"
    run = FakeRun(tmp_path, _payloads(), _chart_pages(taiex=page))
    with pytest.raises(page_checks.Fail, match="只該有 `加權指數日線` 一張圖"):
        page_checks.t15(run)
    # ?index=tx still drawing 加權指數 is a selection the URL did not keep.
    page = TX_PAGE.replace("台指期近月日線", "加權指數日線")
    run = FakeRun(tmp_path, _payloads(), _chart_pages(tx=page))
    with pytest.raises(page_checks.Fail, match="缺整行 `台指期近月日線`"):
        page_checks.t15(run)
    page = TAIEX_PAGE.replace("指數總表\n", "") + "指數總表\n"
    run = FakeRun(tmp_path, _payloads(), _chart_pages(taiex=page))
    with pytest.raises(page_checks.Fail, match="不在 `指數總表` 之後"):
        page_checks.t15(run)


def test_t15_newest_row_skips_a_suspended_day(tmp_path):
    payloads = {
        **_payloads(),
        TAIEX_PATH: _taiex_bars([(21, 46887.77), (22, 46041.43), (23, None)]),
    }
    page = TAIEX_PAGE.replace(
        "加權指數日線\n資料 2026/10/22", "加權指數日線\n資料 2026/10/23"
    ).replace("最近 2 根", "最近 3 根")
    run = FakeRun(tmp_path, payloads, _chart_pages(taiex=page))
    assert "`2026/10/22\t46,041.43" in page_checks.t15(run)


def test_t15_without_bars_needs_the_empty_copy(tmp_path):
    empty = "\n資料日期未提供\n日K\n週K\n無資料\n來源未提供日線\n"
    pages = _chart_pages(
        taiex=f"{TABLE_HEAD}技術指標\n加權指數日線{empty}",
        tx=f"{TABLE_HEAD}技術指標\n台指期近月日線{empty}{ATTRIBUTION}\n",
    )
    run = FakeRun(tmp_path, {TAIEX_PATH: _taiex_bars([])}, pages)
    assert "`加權指數日線` `來源未提供日線`" in page_checks.t15(run)
    run = FakeRun(tmp_path, {TAIEX_PATH: _taiex_bars([])}, _chart_pages())
    with pytest.raises(page_checks.Fail, match="缺整行 `來源未提供日線`"):
        page_checks.t15(run)


# ---- T16: the index table (Issue 564) ----

FRED = "資料來源：FinMind（個人非商業使用）"  # the US attribution, gone from the page (Issue 633)


def _index(key, group, **extra):
    row = {
        "key": key,
        "group": group,
        "status": "available",
        "trading_date": "2026-10-22" if group == "tw" else "2026-10-21",
        "expected_date": "2026-10-22" if group == "tw" else "2026-10-21",
        "freshness": "latest",
        "close": 46041.43,
        "change": -846.34,
        "change_pct": -0.0181,
        "ma60": {
            "status": "available",
            "required_closes": 60,
            "ma60": 44012.5,
            "position": "above",
        },
        "source": {"label": "FRED" if group == "us" else "臺灣證券交易所"},
    }
    row.update(extra)
    return row


def _indexes(**changes):
    rows = [
        _index("taiex", "tw"),
        _index(
            "tpex",
            "tw",
            close=395.42,
            change=2.1,
            change_pct=0.005339,
            trading_date="2026-10-21",
            freshness="stale",
            ma60={"status": "insufficient", "required_closes": 60, "close_count": 42},
            source={"label": "證券櫃檯買賣中心"},
        ),
        _index(
            "tx",
            "tw",
            close=46110,
            change=None,
            change_pct=None,
            change_status="contract_roll",
            contract_month="202611",
            ma60={
                "status": "available",
                "required_closes": 60,
                "ma60": 46502.4,
                "position": "below",
            },
            source={"label": "臺灣期貨交易所"},
        ),
        _index("spx", "us", close=7353.73, change=-334.89, change_pct=-0.043557),
        _index(
            "ixic",
            "us",
            close=24579.42,
            change=264.42,
            change_pct=0.010875,
            ma60={
                "status": "unavailable",
                "required_closes": 60,
                "reason": "indicator_not_computed",
            },
        ),
        _index(
            "dji",
            "us",
            close=51285.73,
            change=-40.25,
            change_pct=-0.000784,
            trading_date="2026-10-20",
            freshness="us_market_closed",
            ma60={
                "status": "available",
                "required_closes": 60,
                "ma60": 51285.73,
                "position": "equal",
            },
        ),
        {
            "key": "sox",
            "group": "us",
            "status": "unavailable",
            "reason": "fetch_failed",
            "last_attempt_date": "2026-10-22",
            "ma60": None,
            "source": {"label": "FRED"},
        },
    ]
    for key, extra in changes.items():
        rows = [{**row, **extra} if row["key"] == key else row for row in rows]
    return {
        "dashboard": {
            # #661: the page date the navbar states; a row of that day writes no date.
            "as_of": "2026-10-22T09:00:00",
            "market_overview": {"trading_date": "2026-10-22", "indexes": rows},
        }
    }


US_PAGE_ROW = (
    "S&P 500\t7,353.73\t-334.89\t-4.36%\t2026/10/21\t之上 季線 44,012.50\tFRED\n"
)
# Issue 633: the page lists the three Taiwan rows; the API (_indexes) still has the US rows.
# #661 (decision 6835320079 D-c): no 資料日 column; a row of another day than the page date
# (2026/10/22) has its 「資料 …」 line under the name.  #861: that line is a block (the
# name cell's last <div>), so innerText breaks after it too and the cells start a line of
# their own with a tab (#858's market-1280.txt lines 45-46).
# #666: the 來源 sentence is the first line of the table's 資料說明, not under the table.
INDEX_PAGE = (
    "大盤概況\n指數總表\n資料說明\n"
    f"{page_checks.INDEX_SOURCE_NOTE}\n"
    f"{ATTRIBUTION}\n"
    "指數\t收盤（點）\t漲跌\t漲跌幅\t相對季線（MA60）\t來源\n"
    "加權指數\t46,041.43\t-846.34\t-1.81%\t之上 季線 44,012.50\t臺灣證券交易所\n"
    "櫃買指數\n資料 2026/10/21 非最新\n\t395.42\t+2.10\t+0.53%\t資料不足（42／60 日）\t證券櫃檯買賣中心\n"
    "台指期近月 合約 2026/11\t46,110\t換月\t換月\t之下 季線 46,502\t臺灣期貨交易所\n"
    "台指期近月 2026/10/22 換月（2026/10 → 2026/11），與前一筆是不同合約，不計漲跌\n"
    "點一列，下方圖表切換為該指數的日 K\n"
    "技術指標 indicators/v1\n加權指數日線\n"
)
INDEX_HINT = "點一列，下方圖表切換為該指數的日 K\n"
TX_ROW = (
    "台指期近月 合約 2026/11\t46,110\t換月\t換月\t之下 季線 46,502\t臺灣期貨交易所\n"
)


def test_t16_passes_on_the_index_table(tmp_path):
    run = FakeRun(tmp_path, _indexes(), {"market-1280": INDEX_PAGE})
    summary = page_checks.t16(run)
    assert summary.endswith("；沒有美股列")
    assert f"`{TX_ROW.strip()}`" in summary
    assert "`櫃買指數 ⏎ 資料 2026/10/21 非最新 ⏎ \t395.42" in summary
    assert "費城半導體指數" not in summary


def test_t16_states_only_a_row_of_another_day(tmp_path):
    # #661 AC-3: a row of the page date that still writes its date, a row of another day
    # without its line, the 資料日 column back, or the 來源 sentence twice all fail.
    late_tx = _indexes(tx={"trading_date": "2026-10-21", "freshness": "stale"})
    page = INDEX_PAGE.replace(
        TX_ROW,
        TX_ROW.replace("合約 2026/11\t", "合約 2026/11\n資料 2026/10/21 非最新\n\t"),
    )
    assert (
        "台指期近月 合約 2026/11 ⏎ 資料 2026/10/21 非最新 ⏎ \t46,110"
        in page_checks.t16(FakeRun(tmp_path, late_tx, {"market-1280": page}))
    )
    with pytest.raises(page_checks.Fail, match="tx：缺整行"):
        page_checks.t16(FakeRun(tmp_path, late_tx, {"market-1280": INDEX_PAGE}))
    # #861: the 資料 line and the cells on one line (what index_row_line expected before;
    # innerText breaks after the name cell's <div>) fail.
    page = INDEX_PAGE.replace(
        TX_ROW,
        TX_ROW.replace("合約 2026/11\t", "合約 2026/11\n資料 2026/10/21 非最新\t"),
    )
    with pytest.raises(
        page_checks.Fail, match="tx：`台指期近月 合約 2026/11` 下一行是"
    ):
        page_checks.t16(FakeRun(tmp_path, late_tx, {"market-1280": page}))
    page = INDEX_PAGE.replace(
        "加權指數\t46,041.43", "加權指數\n資料 2026/10/22\n\t46,041.43"
    )
    with pytest.raises(page_checks.Fail, match="taiex：缺整行"):
        page_checks.t16(FakeRun(tmp_path, _indexes(), {"market-1280": page}))
    page = INDEX_PAGE.replace("漲跌幅\t相對季線", "漲跌幅\t資料日\t相對季線")
    with pytest.raises(page_checks.Fail, match="仍有 `資料日` 欄"):
        page_checks.t16(FakeRun(tmp_path, _indexes(), {"market-1280": page}))
    page = INDEX_PAGE.replace(
        INDEX_HINT, f"{page_checks.INDEX_SOURCE_NOTE}\n{INDEX_HINT}"
    )
    with pytest.raises(page_checks.Fail, match="2 行，預期 1 行"):
        page_checks.t16(FakeRun(tmp_path, _indexes(), {"market-1280": page}))


def test_t16_reads_a_missing_row_as_three_lines(tmp_path):
    # #861: the missing-data reason is the same <div> as the 資料 line, so the cells
    # start their own line too; the reason and the cells on one line fail.
    missing = {
        "status": "unavailable",
        "reason": "fetch_failed",
        "last_attempt_date": "2026-10-22",
        "ma60": None,
    }
    old = "櫃買指數\n資料 2026/10/21 非最新\n\t395.42\t+2.10\t+0.53%\t資料不足（42／60 日）\t證券櫃檯買賣中心\n"
    reason = "無資料：最近一次擷取失敗（2026/10/22）"
    page = INDEX_PAGE.replace(
        old, f"櫃買指數\n{reason}\n\t—\t—\t—\t—\t證券櫃檯買賣中心\n"
    )
    assert f"`櫃買指數 ⏎ {reason} ⏎ \t—\t—" in page_checks.t16(
        FakeRun(tmp_path, _indexes(tpex=missing), {"market-1280": page})
    )
    page = INDEX_PAGE.replace(
        old, f"櫃買指數\n{reason}\t—\t—\t—\t—\t證券櫃檯買賣中心\n"
    )
    with pytest.raises(page_checks.Fail, match="tpex：`櫃買指數` 下一行是"):
        page_checks.t16(
            FakeRun(tmp_path, _indexes(tpex=missing), {"market-1280": page})
        )


def test_t16_needs_the_source_in_the_table_explanation(tmp_path):
    # #666: the 來源 sentence under the table (the layout before) fails; it belongs in 資料說明.
    page = INDEX_PAGE.replace(f"{page_checks.INDEX_SOURCE_NOTE}\n", "").replace(
        INDEX_HINT, f"{page_checks.INDEX_SOURCE_NOTE}\n{INDEX_HINT}"
    )
    with pytest.raises(page_checks.Fail, match="不在 `指數總表` 的資料說明內"):
        page_checks.t16(FakeRun(tmp_path, _indexes(), {"market-1280": page}))


def test_t16_fails_on_a_wrong_cell_order_or_a_us_row(tmp_path):
    # MA60 from another value than the API's (AC-3: the page shows the stored ma60).
    page = INDEX_PAGE.replace("之上 季線 44,012.50\t臺灣", "之上 季線 44,012.49\t臺灣")
    run = FakeRun(tmp_path, _indexes(), {"market-1280": page})
    with pytest.raises(page_checks.Fail, match="taiex：缺整行"):
        page_checks.t16(run)
    # A roll day with a blank change instead of its reason (decision 6725073156).
    page = INDEX_PAGE.replace("46,110\t換月\t換月", "46,110\t—\t—")
    run = FakeRun(tmp_path, _indexes(), {"market-1280": page})
    with pytest.raises(page_checks.Fail, match="tx：缺整行"):
        page_checks.t16(run)
    # Rows out of order.
    tx = TX_ROW
    page = INDEX_PAGE.replace(tx, "").replace(
        "加權指數\t46,041.43", tx + "加權指數\t46,041.43"
    )
    run = FakeRun(tmp_path, _indexes(), {"market-1280": page})
    with pytest.raises(page_checks.Fail, match="tx：缺整行 .*或不在前一列之後"):
        page_checks.t16(run)
    # The table after the chart, or without the attribution in 資料說明.
    page = INDEX_PAGE.replace("技術指標 indicators/v1\n加權指數日線\n", "").replace(
        "大盤概況\n", "大盤概況\n加權指數日線\n"
    )
    run = FakeRun(tmp_path, _indexes(), {"market-1280": page})
    with pytest.raises(
        page_checks.Fail, match="不在 `大盤概況` 與 `加權指數日線` 之間"
    ):
        page_checks.t16(run)
    run = FakeRun(
        tmp_path,
        _indexes(),
        {"market-1280": INDEX_PAGE.replace(f"{ATTRIBUTION}\n", "")},
    )
    with pytest.raises(page_checks.Fail, match="資料說明"):
        page_checks.t16(run)
    # Issue 633: a US row, its group title or its attribution is back on the page.
    for line, shown in (
        (US_PAGE_ROW, "S&P 500"),
        ("美股（前一交易日）\n", "美股（前一交易日）"),
        (f"{FRED}\n", FRED),
    ):
        page = INDEX_PAGE.replace(
            "台指期近月 2026/10/22 換月", line + "台指期近月 2026/10/22 換月"
        )
        run = FakeRun(tmp_path, _indexes(), {"market-1280": page})
        with pytest.raises(page_checks.Fail, match="大盤頁仍有美股的") as error:
            page_checks.t16(run)
        assert f"`{shown}`" in str(error.value)
    run = FakeRun(
        tmp_path,
        {"dashboard": {"market_overview": {"indexes": []}}},
        {"market-1280": INDEX_PAGE},
    )
    with pytest.raises(page_checks.Fail, match="indexes 的台股列是"):
        page_checks.t16(run)


def test_t12_needs_the_candidates_before_groups_and_no_news_card(tmp_path):
    page = "規則名單\n資料 2026/10/16\n熱門族群\n資料 2026/10/16\n"
    run = FakeRun(tmp_path, {}, {"today-1280": page})
    assert "`規則名單`" in page_checks.t12(run)
    run = FakeRun(tmp_path, {}, {"today-1280": "規則名單\n資料 2026/10/16\n"})
    with pytest.raises(page_checks.Fail, match="缺整行 `熱門族群`"):
        page_checks.t12(run)
    swapped = "熱門族群\n規則名單\n"
    run = FakeRun(tmp_path, {}, {"today-1280": swapped})
    with pytest.raises(page_checks.Fail, match="區塊順序 `熱門族群` → `規則名單`"):
        page_checks.t12(run)
    # Issue 625: the news card left the home page.
    run = FakeRun(tmp_path, {}, {"today-1280": page + "重點新聞\n"})
    with pytest.raises(page_checks.Fail, match="首頁仍有整行 `重點新聞`"):
        page_checks.t12(run)


def test_a_missing_api_makes_the_check_undetermined(tmp_path):
    run = FakeRun(tmp_path, {}, {"today-1280": TODAY_CANDIDATES})
    with pytest.raises(page_checks.Undetermined) as error:
        page_checks.t7(run)
    assert str(error.value) == "無法判定：/api/candidates 回 404"


def test_a5_reports_the_line_of_an_inference_mark(tmp_path):
    run = FakeRun(tmp_path, {}, {"actions-1280": "我的庫存\n\n理由（推論）\n"})
    with pytest.raises(page_checks.Fail, match="actions-1280.txt 第 3 行"):
        page_checks.a5(run)


MEMBER_HEADER = "代號\t名稱\t市場\t收盤（元）\t漲跌幅（%）\t成交金額（億元）\t5 日相對（%）\t20 日相對（%）\n"
# 9102 has the most turnover, 9101 the highest close, 9201 no turnover.
MEMBERS = [
    {"symbol": "9102", "exchange": "TWSE", "name": "示範封測", "turnover": 5e9},
    {"symbol": "9101", "exchange": "TWSE", "name": "示範晶圓", "turnover": 1e9},
    {"symbol": "9201", "exchange": "TPEx", "name": "示範矽材", "turnover": None},
]
# The 1280 rows as innerText: the stale 9201 has its bar date under the close.
MEMBER_ROWS = {
    "9101": "9101\t示範晶圓 候選 #1\t上市\t1,085.00\t+3.63\t10.00\t+4.50\t+10.00\n",
    "9102": "9102\t示範封測\t上市\t52.30\t-0.24\t50.00\t+3.50\t+8.00\n",
    "9201": "9201\t示範矽材\t上櫃\t25.10\n資料 2026/10/15\t\t\t+2.50\t+6.00\n",
}


def _theme_run(tmp_path, total, pager, items=None, rows=None):
    theme = "official-industry-x"
    items = MEMBERS if items is None else items
    members = {
        "meta": {"total": total, "data_as_of": "2026-10-16"},
        "items": items,
    }
    board = {
        "meta": {"trading_date": "2026-10-16"},
        "items": [{"theme_id": theme, "display_name": "半導體"}],
    }
    rows = [item["symbol"] for item in items] if rows is None else rows
    page = MEMBER_HEADER + "".join(MEMBER_ROWS[symbol] for symbol in rows) + pager
    return FakeRun(
        tmp_path,
        {
            "themes?board=industry&limit=5": board,
            f"themes/{theme}": {"theme": {"display_name": "半導體"}},
            f"themes/{theme}/members?page=1&page_size=30&sort=turnover": members,
        },
        {"theme-detail-1280": page},
    )


@pytest.mark.parametrize(
    ("total", "pager"), [(3, "共 3 檔"), (31, "第 1／2 頁 · 共 31 檔")]
)
def test_g6_follows_the_member_pager(tmp_path, total, pager):
    assert pager in page_checks.g6(_theme_run(tmp_path, total, pager))


def test_g6_fails_on_the_wrong_pager(tmp_path):
    with pytest.raises(page_checks.Fail, match="缺整行 `第 1／2 頁 · 共 31 檔`"):
        page_checks.g6(_theme_run(tmp_path, 31, "共 31 檔"))


def test_g6_fails_on_the_old_member_header(tmp_path):
    run = _theme_run(tmp_path, 3, "共 3 檔")
    old = "代號\t名稱\t市場\t角色\t收盤\t資料日期\n"
    run.pages["theme-detail-1280"] = run.pages["theme-detail-1280"].replace(
        MEMBER_HEADER, old
    )
    with pytest.raises(page_checks.Fail, match="缺成員表頭"):
        page_checks.g6(run)


def test_g8_passes_when_the_page_lists_members_by_turnover(tmp_path):
    detail = page_checks.g8(_theme_run(tmp_path, 3, "共 3 檔"))
    assert "9102、9101、9201" in detail


def test_g8_fails_on_the_old_page_sorted_by_close(tmp_path):
    # Before #280 the page asked for sort=price: the highest close came first.
    run = _theme_run(tmp_path, 3, "共 3 檔", rows=["9101", "9102", "9201"])
    with pytest.raises(page_checks.Fail, match="頁面成員順序"):
        page_checks.g8(run)


# Issue 522: the industry board as screenshot.cjs reads it, one list at every width with each
# row's five components opened: `#<rank>`, the name, the extremes, the returns, the score, the
# button, then the components as label and value lines.
G3_ITEMS = [
    {
        "rank": 1,
        "display_name": "水泥",
        "components": {
            "relative_return": 0.968,
            "breadth": 0.97,
            "volume_strength": 0.85,
            "institutional_flow": 0.91,
            "catalyst": 0.3,
        },
        "eligible_members": 7,
        "member_count": 7,
    },
    {
        "rank": 2,
        "display_name": "半導體",
        "components": {
            "relative_return": 0.125,
            "breadth": None,
            "volume_strength": 0.5,
            "institutional_flow": 0,
            "catalyst": 0.94,
        },
        "eligible_members": 70,
        "member_count": 82,
    },
]
G3_ROWS = {
    1: "#1\n水泥\n廣度 97・催化劑 30\n1 日 +2.68%\n5 日 +8.03%\n20 日 +18.25%\n分數 87.62\n五分項 ▾\n"
    "相對報酬\n97\n廣度\n97\n量能\n85\n法人\n91\n催化劑\n30\n成員（檔）\n7／7\n族群詳情 →\n",
    # 0.125 shows 13 (toFixed rounds the tie up), the null breadth 「—」.
    2: "#2\n半導體\n催化劑 94・法人 0\n1 日 -0.12%\n5 日 +1.00%\n20 日 —\n分數 40.10\n五分項 ▾\n"
    "相對報酬\n13\n廣度\n—\n量能\n50\n法人\n0\n催化劑\n94\n成員（檔）\n70／82\n族群詳情 →\n",
}
# #666: the board line is 「共 N 個」 (the tab names the board).
G3_HEAD = "族群排行\n族群\n產業\n題材\n共 2 個\n資料 2026/11/05\n說明\n"
# Before Issue 522: the 12-column table at 1280 and one card per group at 390.
G3_OLD_WIDE = (
    "產業榜 · 共 2 個族群\n資料 2026/11/05\n"
    "排名\t族群\t分數（0–100）\t相對報酬\t廣度\t量能\t法人\t催化劑\t1 日（%）\t5 日（%）\t20 日（%）\t成員（檔）\n"
    "1\t水泥\n熱門族群\t87.62\t97\t97\t85\t91\t30\t+2.68\t+8.03\t+18.25\t7／7\n"
    "2\t半導體\n熱門族群\t40.10\t13\t—\t50\t0\t94\t-0.12\t+1.00\t—\t70／82\n"
)
G3_OLD_NARROW = "產業榜 · 共 2 個族群\n資料 2026/11/05\n#1\n水泥\n87.62\n熱門族群\n相對報酬\n97\n#2\n半導體\n40.10\n"


def _g3_run(tmp_path, wide, narrow, items=None):
    return FakeRun(
        tmp_path,
        {"themes?board=industry&limit=100": {"items": items or G3_ITEMS, "meta": {}}},
        {"themes-1280": wide, "themes-390": narrow},
    )


def test_g3_passes_on_the_two_line_board(tmp_path):
    page = G3_HEAD + G3_ROWS[1] + G3_ROWS[2]
    detail = page_checks.g3(_g3_run(tmp_path, page, page))
    assert "`#1` → `水泥`" in detail and "`#2` → `半導體`" in detail


def test_g3_fails_on_the_old_table(tmp_path):
    with pytest.raises(page_checks.Fail, match="仍有 `排名\\\\t族群` 表頭"):
        page_checks.g3(_g3_run(tmp_path, G3_OLD_WIDE, G3_OLD_NARROW))


def test_g3_fails_on_the_old_phone_cards(tmp_path):
    page = G3_HEAD + G3_ROWS[1] + G3_ROWS[2]
    with pytest.raises(
        page_checks.Fail,
        match="themes-390.txt `#1` 之後缺 `分數 …` 行|themes-390.txt `#1` 的五分項",
    ):
        page_checks.g3(_g3_run(tmp_path, page, G3_OLD_NARROW))


def test_g3_fails_when_a_component_differs_from_the_api(tmp_path):
    page = G3_HEAD + G3_ROWS[1] + G3_ROWS[2].replace("相對報酬\n13\n", "相對報酬\n12\n")
    with pytest.raises(page_checks.Fail, match="`#2` 的五分項是"):
        page_checks.g3(_g3_run(tmp_path, page, page))


def test_g4_fails_when_the_suggestions_are_back(tmp_path):
    # Issue 627: the themes page dropped the news theme suggestions.
    run = FakeRun(tmp_path, {}, {"themes-1280": "族群榜\n共 2 個\n"})
    assert "沒有新聞題材建議區" in page_checks.g4(run)
    page = "族群榜\n新聞聚合 · AI 推論\n新聞題材建議\n2 個建議\n"
    run = FakeRun(tmp_path, {}, {"themes-1280": page})
    with pytest.raises(page_checks.Fail, match="族群頁仍有 `新聞題材建議`"):
        page_checks.g4(run)


def test_g8_fails_when_the_api_is_not_sorted_by_turnover(tmp_path):
    items = [MEMBERS[1], MEMBERS[0], MEMBERS[2]]
    with pytest.raises(page_checks.Fail, match="不是依成交金額由大到小"):
        page_checks.g8(_theme_run(tmp_path, 3, "共 3 檔", items=items))


def test_g8_needs_a_member_without_turnover_last(tmp_path):
    items = [MEMBERS[2], MEMBERS[0], MEMBERS[1]]
    with pytest.raises(page_checks.Fail, match="不是依成交金額由大到小"):
        page_checks.g8(_theme_run(tmp_path, 3, "共 3 檔", items=items))


def test_page_usable_reports_errors_and_overflow(tmp_path):
    metas = {
        "today": {
            1280: {"width": 1280, "ready": True, "consoleErrors": ["boom"]},
            390: {
                "width": 390,
                "ready": True,
                "overflow": True,
                "scrollWidth": 420,
                "clientWidth": 390,
            },
        }
    }
    run = FakeRun(tmp_path, {}, {}, metas=metas)
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t1(run)
    assert str(error.value) == (
        "today-1280 consoleErrors ['boom']；"
        "today-390 橫向捲動 scrollWidth 420 > clientWidth 390"
    )


# ---- T17: the today list's number block at 390 (Issue 608) ----


def _row(rank, scroll=300, client=300, covered=(), clipped=()):
    return {
        "rank": rank,
        "numsScrollWidth": scroll,
        "numsClientWidth": client,
        "covered": list(covered),
        "clipped": list(clipped),
    }


def _t17_run(tmp_path, rows, payload=None, ready=True):
    metas = {"today": {390: {"width": 390, "ready": ready, "candidateRows": rows}}}
    payloads = {"candidates": _candidates() if payload is None else payload}
    return FakeRun(tmp_path, payloads, {}, metas=metas)


def test_t17_passes_when_every_row_fits(tmp_path):
    run = _t17_run(tmp_path, [_row(1), _row(2)])
    assert page_checks.t17(run) == (
        "390：2 列數字區不溢出、不被 AI 按鈕蓋住、沒有超出列邊"
    )


def test_t17_fails_on_the_issue_608_row(tmp_path):
    # The #606 measurement: the block wider than its column, the total under the button, its label cut.
    rows = [
        _row(1, 349, 246, ["dd 76"], ["dt 總分（0–100）"]),
        _row(2, 342, 246, ["dd 74"]),
    ]
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t17(_t17_run(tmp_path, rows))
    assert str(error.value) == (
        "#1 數字區 scrollWidth 349 > clientWidth 246；#1 被 AI 按鈕蓋住：dd 76；"
        "#1 超出列邊被切：dt 總分（0–100）；"
        "#2 數字區 scrollWidth 342 > clientWidth 246；#2 被 AI 按鈕蓋住：dd 74"
    )


def test_t17_needs_every_candidate_measured(tmp_path):
    # The rest of the list is measured too (the screenshot opens its <details>).
    with pytest.raises(
        page_checks.Fail, match=r"量到的候選列 \[1\]，預期依 items \[1, 2\]"
    ):
        page_checks.t17(_t17_run(tmp_path, [_row(1)]))
    old_tool = {"today": {390: {"width": 390, "ready": True}}}
    run = FakeRun(tmp_path, {"candidates": _candidates()}, {}, metas=old_tool)
    with pytest.raises(page_checks.Fail, match="沒有 candidateRows"):
        page_checks.t17(run)


def test_t17_without_candidates_or_a_ready_shot(tmp_path):
    empty = {"status": "success", "trading_date": "2026-10-16", "items": []}
    assert page_checks.t17(_t17_run(tmp_path, [], empty)) == "沒有候選列"
    with pytest.raises(page_checks.Undetermined, match="today-390 未 ready"):
        page_checks.t17(_t17_run(tmp_path, [_row(1), _row(2)], ready=False))


# ---- T20: below 1280px a row opens its own K-line card (Issue 665) ----


def _t20_items():
    payload = _candidates()
    for item in payload["items"]:
        item["instrument"]["name"] = f"示範{item['rank']}"
    return payload


T20_ROW_1 = (
    "#1 9100 示範1 上市 · 半導體（產業 #1）\n突破型\n收盤（元）\n21.10\nAI 推論 ▸\n"
)
T20_ROW_2 = "#2 9101 示範2 上櫃 · 無所屬族群\n回踩型\n收盤（元）\n13.20\nAI 說明 ▸\n"
T20_CARD = (
    "技術指標\n9100 示範1\n日K\n週K\n"
    "規則價位線：進場 21.10 元（虛線）、停損 20.00 元、目標 23.00 元\n"
    "最近 130 根日線\n"
)
T20_CLOSED = "規則名單\n2 檔\n" + T20_ROW_1 + T20_ROW_2 + "熱門族群\n#1\n半導體\n"
T20_OPEN = (
    "規則名單\n2 檔\n" + T20_ROW_1 + T20_CARD + T20_ROW_2 + "熱門族群\n#1\n半導體\n"
)


def _t20_run(tmp_path, closed=T20_CLOSED, opened=T20_OPEN, meta=None, payload=None):
    metas = {
        "today-chart": {390: {"width": 390, "ready": True, **(meta or {})}},
    }
    pages = {"today-390": closed}
    if opened is not None:
        pages["today-chart-390"] = opened
    payloads = {"candidates": _t20_items() if payload is None else payload}
    return FakeRun(tmp_path, payloads, pages, metas=metas)


def test_t20_shot_clicks_row_1s_chart_toggle_at_390():
    shot = page_checks.TODAY_CHART
    assert (shot.path, shot.widths) == ("/", (390,))
    assert shot.clicks == (
        '.candidate-row[data-candidate-rank="1"] .candidate-chart-toggle',
    )


def test_t20_passes_when_the_card_opens_under_row_1_only(tmp_path):
    assert page_checks.t20(_t20_run(tmp_path)) == (
        "390 初次沒有 K 線卡；點 `#1` 後 `9100 示範1` 在第 1 列下方一次，"
        "含 `規則價位線：`（today-chart-390.txt 第 12 行），其他列沒有"
    )


def test_t20_fails_before_issue_665_when_the_toggle_is_missing(tmp_path):
    # Before #665 the rank was the aria-pressed picker of a hidden chart: no .candidate-chart-toggle to click.
    run = _t20_run(
        tmp_path,
        opened=T20_CLOSED,
        meta={"ready": False, "missingClicks": [page_checks.CHART_TOGGLE]},
    )
    with pytest.raises(page_checks.Fail, match="找不到第 1 列的開圖按鈕"):
        page_checks.t20(run)


@pytest.mark.parametrize(
    ("closed", "opened", "message"),
    [
        (T20_OPEN, T20_OPEN, r"390 初次載入就有 K 線卡標題 \['9100 示範1'\]"),
        (
            T20_CLOSED,
            "規則名單\n" + T20_ROW_1 + T20_ROW_2 + T20_CARD + "熱門族群\n",
            "不在第 1 列與下一列之間",
        ),
        (
            T20_CLOSED,
            T20_OPEN.replace("規則價位線：", "價位："),
            "沒有 `規則價位線：` 行",
        ),
        (
            T20_CLOSED,
            T20_OPEN + "9101 示範2\n",
            r"其他列也有 K 線卡 \['9101 示範2'\]",
        ),
        (T20_CLOSED, T20_OPEN + "9100 示範1\n", "有 2 行，預期 1"),
    ],
)
def test_t20_fails(tmp_path, closed, opened, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t20(_t20_run(tmp_path, closed, opened))


def test_t20_without_candidates_or_a_ready_shot(tmp_path):
    empty = {"status": "success", "trading_date": "2026-10-16", "items": []}
    assert page_checks.t20(_t20_run(tmp_path, payload=empty)) == (
        "沒有候選列，沒有可開的 K 線卡"
    )
    with pytest.raises(page_checks.Undetermined, match="today-chart-390 未 ready"):
        page_checks.t20(_t20_run(tmp_path, meta={"ready": False}))


# ---- T21: from 1280px the open detail in the list column (Issue 668) ----


def _detail(rank, text=431.6, size=16, overlaps=(), badge=True):
    return {
        "rank": rank,
        "noteState": "done",
        "textWidth": text,
        "fontSize": size,
        "badge": {"left": 477.6, "right": 554.6} if badge else None,
        "badgeOverlaps": list(overlaps),
    }


def _t21_run(tmp_path, wide=None, normal=None, payload=None, ready=True):
    def meta(width, details):
        return {width: {"width": width, "ready": ready, "candidateDetails": details}}

    default = [_detail(1), _detail(2)]
    metas = {
        "today": meta(1280, default if normal is None else normal),
        "today-wide": meta(1440, default if wide is None else wide),
    }
    payloads = {"candidates": _candidates() if payload is None else payload}
    return FakeRun(tmp_path, payloads, {}, metas=metas)


def test_t21_wide_shot_is_today_at_1440():
    assert (page_checks.TODAY_WIDE.path, page_checks.TODAY_WIDE.widths) == (
        "/",
        (1440,),
    )


def test_t21_passes_when_the_note_has_room(tmp_path):
    # The Issue 668 fix on the fixture: the note 431.6px of 16px text, the 14px empty-state line 30.8 characters.
    run = _t21_run(tmp_path, normal=[_detail(1, 431.6, 14), _detail(2)])
    assert page_checks.t21(run) == (
        "today-1280、today-wide-1440：2 列明細的 AI 進出點說明每行至少 20 字、"
        "AI 推論 badge 不與其他元素重疊"
    )


def test_t21_fails_on_the_issue_668_detail(tmp_path):
    # The measurement before the fix: the note 24px wide, the badge over 「目標一／二」.
    squeezed = [
        _detail(1, 24, 16, ["button.term-button 目標一／二"]),
        _detail(2, 34.8, 16, ["button.term-button 目標一／二"]),
    ]
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t21(_t21_run(tmp_path, normal=squeezed))
    assert str(error.value) == (
        "today-1280 #1 AI 進出點說明內文寬 24px（字級 16px，約 1.5 字）< 20 字；"
        "today-1280 #1 AI 推論 badge 與其他元素重疊：button.term-button 目標一／二；"
        "today-1280 #2 AI 進出點說明內文寬 34.8px（字級 16px，約 2.2 字）< 20 字；"
        "today-1280 #2 AI 推論 badge 與其他元素重疊：button.term-button 目標一／二"
    )


@pytest.mark.parametrize(
    ("wide", "message"),
    [
        ([_detail(1, 300), _detail(2)], r"today-wide-1440 #1 .*約 18\.8 字）< 20 字"),
        ([_detail(1, None), _detail(2)], "today-wide-1440 #1 沒有 AI 進出點說明的內文"),
        (
            [_detail(1), _detail(2, badge=False)],
            "today-wide-1440 #2 沒有 AI 推論 badge",
        ),
        ([_detail(1)], r"today-wide-1440 量到的明細 \[1\]，預期依 items \[1, 2\]"),
    ],
)
def test_t21_fails(tmp_path, wide, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t21(_t21_run(tmp_path, wide=wide))


def test_t21_undetermined_without_a_measurement(tmp_path):
    # A probe that throws reports null (Issue 609); an older screenshot.cjs has no field at all.
    with pytest.raises(
        page_checks.Undetermined, match="today-1280 沒有 candidateDetails 量測"
    ):
        page_checks.t21(_t21_null(tmp_path))
    with pytest.raises(page_checks.Undetermined, match="today-1280 未 ready"):
        page_checks.t21(_t21_run(tmp_path, ready=False))


def _t21_null(tmp_path):
    run = _t21_run(tmp_path)
    run.metas["today"][1280]["candidateDetails"] = None
    return run


def test_t21_without_candidates(tmp_path):
    empty = {"status": "success", "trading_date": "2026-10-16", "items": []}
    assert page_checks.t21(_t21_run(tmp_path, [], [], empty)) == "沒有候選列"


# ---- T19 / G9 / S15: score bars and strength blocks (Issue 654) ----

UP, DOWN = "rgb(239, 68, 68)", "rgb(34, 197, 94)"
TOKENS = {"up": UP, "down": DOWN}


def _bar(label, value, fill=None):
    if value is None:
        return {
            "kind": "bar",
            "label": f"{label} 無資料",
            "score": "none",
            "fill": None,
            "hasFill": False,
            "trackWidth": 72,
            "visible": True,
        }
    share = value / 100 if fill is None else fill
    return {
        "kind": "bar",
        "label": f"{label} {value}（0–100）",
        "score": str(value),
        "fill": share,
        "hasFill": True,
        "trackWidth": 72,
        "visible": True,
    }


NO_BACKGROUND = (
    "rgba(0, 0, 0, 0)"  # Chrome's computed ::before background when no rule sets one
)


def _chip(window, text, strength, background=NO_BACKGROUND, opacity=1.0):
    label = f"{window} 日相對加權指數 " + ("無資料" if strength == "none" else text)
    return {
        "kind": "chip",
        "label": label,
        "strength": strength,
        "text": text,
        "background": background,
        "opacity": opacity,
    }


def _component(score, items=True):
    return {"score": score, "items": {"x": {}} if items else {}}


def _scored(scores):
    keys = ("technical", "chips", "news_sentiment", "group")
    return {key: _component(score) for key, score in zip(keys, scores)}


def _t19_run(tmp_path, items, ready=True):
    candidates = {
        "status": "success",
        "trading_date": "2026-10-16",
        "items": [{"rank": 1, "components": _scored([0.75, 0.44, None, 1])}],
    }
    board = {
        "items": [
            {
                "theme_id": "i-1",
                "display_name": "半導體",
                "relative_returns": {"1d": 0.012, "5d": -0.0045, "20d": None},
            }
        ]
    }
    metas = {
        "today": {
            1280: {
                "width": 1280,
                "ready": ready,
                "graphics": {"tokens": TOKENS, "items": items},
            }
        }
    }
    payloads = {"candidates": candidates, "themes?board=industry&limit=5": board}
    return FakeRun(tmp_path, payloads, {}, metas=metas)


T19_ITEMS = [
    _bar("技術", 75),
    _bar("籌碼", 44),
    _bar("新聞情緒", None),
    _bar("族群", 100),
    _chip(1, "+1.20%", "up"),
    _chip(5, "-0.45%", "down"),
    _chip(20, "—", "none"),
]


def test_want_chip_steps_follow_the_shown_two_decimals():
    cases = [
        (0.004, "+0.40%", "up"),
        (0.00999, "+1.00%", "up"),
        (-0.0299, "-2.99%", "down"),
        (0.03, "+3.00%", "up"),
        (-0.06, "-6.00%", "down"),
        (0.00004, "0.00%", "flat"),
        (-0.00004, "0.00%", "flat"),
        (None, "—", "none"),
        # toFixed(2) has no thousands separators (PR 658 review): 1,050.00 would not parse.
        (10.5, "+1050.00%", "up"),
        (-12.345, "-1234.50%", "down"),
    ]
    for value, text, strength in cases:
        chip = page_checks.want_chip("1 日", value)
        assert (chip["text"], chip["strength"]) == (text, strength), value
    assert page_checks.want_bar("技術", 0.746) == {
        "label": "技術 75（0–100）",
        "score": "75",
        "fill": 0.746,
    }
    assert page_checks.want_bar("族群", None)["fill"] is None


def test_bar_fill_needs_a_track_unless_the_row_is_hidden():
    # PR 658 review: a shown bar whose track lost its width (CSS 0 wide) must fail, not be skipped.
    want = [page_checks.want_bar("技術", 0.75)]
    flat = dict(_bar("技術", 75), trackWidth=0, fill=None)
    assert page_checks.bar_problems("x", [flat], want) == [
        "x 第 1 條（技術 75（0–100）） 看得到但底軌寬度 0，量不到填色"
    ]
    # The today list's rows past the first 10 are hidden on purpose: nothing drawn, nothing to measure.
    assert page_checks.bar_problems("x", [dict(flat, visible=False)], want) == []
    # Hidden rows still need their value right.
    wrong = dict(flat, visible=False, score="74", label="技術 74（0–100）")
    assert page_checks.bar_problems("x", [wrong], want) == [
        "x 第 1 條（技術 75（0–100）） 是 `技術 74（0–100）` data-score=74"
    ]


def test_strength_tones_and_no_background_mirror_the_frontend():
    # page_checks.py mirrors StrengthTone (ScoreBar.tsx); styles.css draws no background or ::before on the
    # return text (Issue 675; Issue 654's steps and opacities are gone).
    source = (ROOT / "frontend/src/components/ui/ScoreBar.tsx").read_text(
        encoding="utf-8"
    )
    tones = re.search(r"export type StrengthTone = ([^\n]*)", source)
    assert tones, "StrengthTone not found in ScoreBar.tsx"
    assert tuple(re.findall(r"'(\w+)'", tones[1])) == page_checks.STRENGTH_TONES
    assert "STRENGTH_STEPS" not in source
    styles = (ROOT / "frontend/src/styles.css").read_text(encoding="utf-8")
    rules = [line for line in styles.splitlines() if line.startswith(".strength-")]
    assert rules
    assert not [
        line
        for line in rules
        if re.search(r"::before|background|opacity|strength-l\d", line)
    ]


@pytest.mark.parametrize(
    ("color", "opacity", "transparent"),
    [
        ("rgba(0, 0, 0, 0)", 1.0, True),
        ("transparent", 1.0, True),
        ("rgb(0 0 0 / 0%)", 1.0, True),
        ("rgb(239, 68, 68)", 0.0, True),
        ("rgb(239, 68, 68)", 0.16, False),
        ("rgba(239, 68, 68, 0.3)", 1.0, False),
        ("rgb(55, 65, 81)", 1.0, False),
        (None, None, False),
    ],
)
def test_is_transparent(color, opacity, transparent):
    assert page_checks.is_transparent(color, opacity) is transparent


def test_t19_passes_when_bars_and_blocks_match_the_api(tmp_path):
    assert page_checks.t19(_t19_run(tmp_path, T19_ITEMS)) == (
        "4 條分項橫條（1 檔×4）與 3 個漲跌文字無底色（1 族群×3）= API"
    )


def test_t19_fails_on_the_issue_654_blocks(tmp_path):
    # Issue 675: what the probe measured before (a tinted ::before per step, flat on --color-bg-elevated) fails.
    old = T19_ITEMS[:4] + [
        _chip(1, "+1.20%", "up", background=UP, opacity=0.3),
        _chip(5, "-0.45%", "down", background=DOWN, opacity=0.16),
        _chip(20, "—", "none"),
    ]
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t19(_t19_run(tmp_path, old))
    assert str(error.value) == (
        f"熱門族群 第 1 個漲跌文字（1 日相對加權指數 +1.20%） 有底色 {UP}（--color-up）、不透明度 0.3，預期沒有底色；"
        f"熱門族群 第 2 個漲跌文字（5 日相對加權指數 -0.45%） 有底色 {DOWN}（--color-down）、不透明度 0.16，預期沒有底色"
    )


@pytest.mark.parametrize(
    ("index", "change", "message"),
    [
        (
            0,
            {"fill": 0.375},
            "今日名單明細 第 1 條（技術 75（0–100）） 填色比例 0.375，預期 0.750",
        ),
        (
            2,
            {"hasFill": True},
            "今日名單明細 第 3 條（新聞情緒 無資料） 無資料卻畫了填色",
        ),
        (
            1,
            {"score": "0", "label": "籌碼 0（0–100）"},
            "今日名單明細 第 2 條（籌碼 44（0–100）） 是 `籌碼 0（0–100）` data-score=0",
        ),
        (
            4,
            {"background": DOWN},
            f"熱門族群 第 1 個漲跌文字（1 日相對加權指數 +1.20%） 有底色 {DOWN}（--color-down）、不透明度 1.0，預期沒有底色",
        ),
        (
            5,
            {"background": "rgb(55, 65, 81)", "opacity": 0.5},
            "熱門族群 第 2 個漲跌文字（5 日相對加權指數 -0.45%） 有底色 rgb(55, 65, 81)、不透明度 0.5，預期沒有底色",
        ),
        (
            4,
            {"strength": "down"},
            "熱門族群 第 1 個漲跌文字（1 日相對加權指數 +1.20%） 是 `1 日相對加權指數 +1.20%` down `+1.20%`",
        ),
        (
            6,
            {"background": UP},
            f"熱門族群 第 3 個漲跌文字（20 日相對加權指數 無資料） 有底色 {UP}（--color-up）、不透明度 1.0，預期沒有底色",
        ),
    ],
)
def test_t19_fails_on_a_wrong_fill_hue_or_step(tmp_path, index, change, message):
    items = [dict(item) for item in T19_ITEMS]
    items[index].update(change)
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t19(_t19_run(tmp_path, items))
    assert str(error.value) == message


def test_t19_needs_the_measurement_and_every_graphic(tmp_path):
    with pytest.raises(
        page_checks.Fail, match="今日名單明細 有 3 條分數橫條，預期 4 條"
    ):
        page_checks.t19(_t19_run(tmp_path, T19_ITEMS[1:]))
    run = _t19_run(tmp_path, T19_ITEMS)
    run.metas = {"today": {1280: {"width": 1280, "ready": True}}}
    with pytest.raises(page_checks.Fail, match="today-1280 沒有 graphics 量測"):
        page_checks.t19(run)
    with pytest.raises(page_checks.Undetermined, match="today-1280 未 ready"):
        page_checks.t19(_t19_run(tmp_path, T19_ITEMS, ready=False))


def _board_item(theme_id, components, returns):
    keys = (
        "relative_return",
        "breadth",
        "volume_strength",
        "institutional_flow",
        "catalyst",
    )
    return {
        "theme_id": theme_id,
        "display_name": theme_id,
        "components": dict(zip(keys, components)),
        "relative_returns": dict(zip(("1d", "5d", "20d"), returns)),
    }


def test_g9_checks_both_boards_and_the_detail(tmp_path):
    industry = _board_item("i-1", (0.9, 0.75, None, 0.25, 1), (0.012, 0, 0.08))
    theme = _board_item("t-1", (0.4, 0.25, 0.1, 0.9, None), (-0.031, 0.051, None))
    row_bars = [
        _bar("相對報酬", 90),
        _bar("廣度", 75),
        _bar("量能", None),
        _bar("法人", 25),
        _bar("催化劑", 100),
    ]
    row_chips = [
        _chip(1, "+1.20%", "up"),
        _chip(5, "0.00%", "flat"),
        _chip(20, "+8.00%", "up"),
    ]
    theme_items = [
        _chip(1, "-3.10%", "down"),
        _chip(5, "+5.10%", "up"),
        _chip(20, "—", "none"),
        _bar("相對報酬", 40),
        _bar("廣度", 25),
        _bar("量能", 10),
        _bar("法人", 90),
        _bar("催化劑", None),
    ]

    def meta(items):
        return {
            1280: {
                "width": 1280,
                "ready": True,
                "graphics": {"tokens": TOKENS, "items": items},
            }
        }

    payloads = {
        "themes?board=industry&limit=5": {"items": [industry]},
        "themes?board=industry&limit=100": {"items": [industry]},
        "themes?board=theme&limit=100": {"items": [theme]},
        "themes/i-1": {"board": "industry", "theme": {"metrics": {}}},
    }
    metas = {
        "themes": meta(row_chips + row_bars),
        "themes-theme": meta(theme_items),
        "theme-detail": meta(row_bars + row_chips),
    }
    run = FakeRun(tmp_path, payloads, {}, metas=metas)
    assert (
        page_checks.g9(run)
        == "industry 1 列、theme 1 列與詳情 `i-1`：五分項橫條與 1／5／20 日漲跌文字（無底色）= API"
    )
    metas["theme-detail"] = meta(
        row_bars[:4] + [_bar("催化劑", 100, fill=0.5)] + row_chips
    )
    with pytest.raises(
        page_checks.Fail,
        match=r"theme-detail-1280 第 5 條（催化劑 100（0–100）） 填色比例 0.5，預期 1.000",
    ):
        page_checks.g9(FakeRun(tmp_path, payloads, {}, metas=metas))


def test_s15_bars_follow_the_candidate_components(tmp_path):
    stock = page_checks.Stock("TWSE", "9101")
    components = _scored([0.75, 0.44, 0.92, None])
    components["group"][
        "items"
    ] = {}  # no sub-items: ScoreDetails draws no title row for it
    payloads = {"stocks/TWSE/9101": {"candidate": {"components": components}}}

    def run(items):
        metas = {
            "stock-research": {
                1280: {
                    "width": 1280,
                    "ready": True,
                    "graphics": {"tokens": TOKENS, "items": items},
                }
            }
        }
        return FakeRun(tmp_path, payloads, {}, metas=metas)

    assert (
        page_checks.s15(
            run([_bar("技術", 75), _bar("籌碼", 44), _bar("新聞情緒", 92)]), stock
        )
        == "評分細節 3 個分項橫條 = stock.json candidate"
    )
    with pytest.raises(page_checks.Fail, match="有 4 條分數橫條，預期 3 條"):
        page_checks.s15(
            run(
                [
                    _bar("技術", 75),
                    _bar("籌碼", 44),
                    _bar("新聞情緒", 92),
                    _bar("族群", None),
                ]
            ),
            stock,
        )
    payloads["stocks/TWSE/9101"] = {"candidate": None}
    assert page_checks.s15(run([]), stock) == "不是每日候選：研究條件分頁沒有分數橫條"


# ---- T18: the rows' sparkline closes (Issue 653) ----


def _with_closes(tmp_path, *recents, closes_on_day=(21.1, 13.2)):
    payload = _candidates(len(recents))
    for item, recent, close in zip(payload["items"], recents, closes_on_day):
        item["market"] = {"close": close}
        if recent is not None:
            item["recent_closes"] = recent
    return FakeRun(tmp_path, {"candidates": payload}, {})


def test_t18_passes_on_closes_that_end_at_the_list_date(tmp_path):
    run = _with_closes(
        tmp_path,
        {
            "dates": ["2026-10-14", "2026-10-15", "2026-10-16"],
            "closes": [20.0, None, 21.1],
        },
        {"dates": ["2026-10-15", "2026-10-16"], "closes": [None, 13.2]},
    )
    assert page_checks.t18(run) == (
        "2 列 recent_closes：≤ 30 個交易日、由舊到新、止於 2026-10-16、名單日收盤 = market.close；"
        "1 列有 2 個以上收盤（畫線），缺日 2 個（留空）"
    )


def test_t18_fails_on_closes_the_line_cannot_draw(tmp_path):
    run = _with_closes(
        tmp_path,
        None,
        {
            "dates": ["2026-10-16", "2026-10-15", "2026-10-17"],
            "closes": [13.0, 0, 13.2],
        },
    )
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t18(run)
    assert str(error.value) == (
        "#1 9100 沒有 recent_closes；#2 9101 日期不是由舊到新、不重複；"
        "#2 9101 最後一日 2026-10-17 晚於名單日 2026-10-16；#2 9101 收盤不是正數或 null：[0]"
    )
    wrong = _with_closes(
        tmp_path,
        {"dates": ["2026-10-15", "2026-10-16"], "closes": [20.0, 20.5]},
        {"dates": ["2026-10-16"], "closes": [13.2, 13.3]},
    )
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t18(wrong)
    assert str(error.value) == (
        "#1 9100 名單日收盤 20.5 ≠ market.close 21.1；#2 9101 dates 1 筆、closes 2 筆"
    )


def test_t18_without_candidates(tmp_path):
    empty = {"status": "success", "trading_date": "2026-10-16", "items": []}
    assert page_checks.t18(FakeRun(tmp_path, {"candidates": empty}, {})) == "沒有候選列"


def test_known_failures_do_not_fail_the_run_until_they_pass(tmp_path, monkeypatch):
    monkeypatch.setitem(
        page_checks.KNOWN_FAILURES,
        ("actions", "A5"),
        page_checks.Known("https://example/1", "出現 LLM 推論標記", "2026-11-20"),
    )
    clean = FakeRun(
        tmp_path, {}, {"actions-1280": "我的庫存\n2330\t2026/10/22\t策略總表 →\n"}
    )
    marked = FakeRun(tmp_path, {}, {"actions-1280": "AI 推論\n"})
    monkeypatch.setitem(page_checks.CHECKS, "actions", {"A5": page_checks.a5})
    (failing,) = page_checks.run_page(marked, "actions", [])
    assert (failing.state, failing.failed, failing.status) == (
        "失敗",
        False,
        "失敗（已知）",
    )
    (passing,) = page_checks.run_page(clean, "actions", [])
    assert passing.failed and "從 KNOWN_FAILURES 移除 actions A5" in passing.detail


# ---- KNOWN_FAILURES expire (#311) ----

ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/311"
PAGE_CHECKS = "tools/verify/page_checks.py"


def _entry_sources(text: str) -> dict[tuple[str, str], str]:
    """(page, code) -> the source of its ``Known(...)`` in KNOWN_FAILURES."""

    for node in ast.parse(text).body:
        target = (
            getattr(node, "target", None)
            or (getattr(node, "targets", None) or [None])[0]
        )
        if getattr(target, "id", None) == "KNOWN_FAILURES":
            return {
                ast.literal_eval(key): ast.get_source_segment(text, value)
                for key, value in zip(node.value.keys, node.value.values)
            }
    raise AssertionError("KNOWN_FAILURES not found")


def _added(source: str) -> date:
    """The day of the commit that added ``source`` to page_checks.py; today when uncommitted."""

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, encoding="utf-8", check=True
        ).stdout

    if source not in git("show", f"HEAD:{PAGE_CHECKS}"):
        return datetime.now(page_checks.TAIPEI).date()
    day = git("log", "-1", "--format=%cs", "-S", source, "--", PAGE_CHECKS).strip()
    return date.fromisoformat(day)


def test_known_failures_expire_within_30_days_of_the_commit_that_added_them():
    sources = _entry_sources((ROOT / PAGE_CHECKS).read_text(encoding="utf-8"))
    assert sources.keys() == page_checks.KNOWN_FAILURES.keys()
    assert (
        page_checks.known_problems(
            page_checks.KNOWN_FAILURES, lambda key: _added(sources[key])
        )
        == []
    )


def test_an_entry_is_read_from_the_source_and_dated_today_until_committed():
    text = (
        "KNOWN_FAILURES: dict[tuple[str, str], Known] = {\n"
        '    ("today", "T5"): Known(\n'
        f'        "{ISSUE}", "缺新聞標題整行", "2026-11-20"\n'
        "    ),\n"
        "}\n"
    )
    (source,) = _entry_sources(text).values()
    assert source.startswith("Known(") and source.endswith(")")
    assert _added(source) == datetime.now(page_checks.TAIPEI).date()
    # Committed text gets the day of the commit that added it.
    committed = "KNOWN_FAILURES: dict[tuple[str, str], Known] = {}"
    assert _added(committed) <= datetime.now(page_checks.TAIPEI).date()


def test_known_requires_expires():
    with pytest.raises(TypeError):
        page_checks.Known(ISSUE, "缺新聞標題整行")


def test_known_problems_flag_a_missing_or_late_expires():
    def problems(entry, key=("today", "T5")):
        return page_checks.known_problems({key: entry}, lambda key: date(2026, 10, 28))

    assert page_checks.known_problems({}, lambda key: date(2026, 10, 28)) == []
    assert problems(page_checks.Known(ISSUE, "缺新聞標題整行", "2026-11-27")) == []
    assert problems(page_checks.Known(ISSUE, "缺新聞標題整行", "2026-10-28")) == []
    assert problems(SimpleNamespace(issue=ISSUE, match="缺新聞標題整行")) == [
        "KNOWN_FAILURES today T5：缺 expires 或不是 YYYY-MM-DD（None）"
    ]
    assert problems(page_checks.Known(ISSUE, "缺新聞標題整行", "2026-11-28")) == [
        "KNOWN_FAILURES today T5：expires 2026-11-28 要在加入日 2026-10-28 起 30 天內"
    ]
    assert problems(page_checks.Known(ISSUE, "缺新聞標題整行", "2026-10-27")) == [
        "KNOWN_FAILURES today T5：expires 2026-10-27 要在加入日 2026-10-28 起 30 天內"
    ]
    assert problems(page_checks.Known(ISSUE, "缺新聞標題整行", "2026/11/20")) == [
        "KNOWN_FAILURES today T5：缺 expires 或不是 YYYY-MM-DD（'2026/11/20'）"
    ]
    assert problems(page_checks.Known("#233", "", "2026-11-20"), ("today", "T99")) == [
        "KNOWN_FAILURES today T99：不是 CHECKS 裡的檢查",
        "KNOWN_FAILURES today T99：issue 要是 stock-lab 的 Issue 連結",
        "KNOWN_FAILURES today T99：缺 match",
    ]


def _a5_known(monkeypatch, expires):
    monkeypatch.setitem(
        page_checks.KNOWN_FAILURES,
        ("actions", "A5"),
        page_checks.Known(ISSUE, "出現 LLM 推論標記", expires),
    )
    monkeypatch.setitem(page_checks.CHECKS, "actions", {"A5": page_checks.a5})


def test_an_expired_known_failure_fails_as_usual(tmp_path, monkeypatch):
    # FakeRun runs on 2026-10-24 (Taipei): the entry counts through its expires day.
    marked = FakeRun(tmp_path, {}, {"actions-1280": "AI 推論\n"})
    _a5_known(monkeypatch, "2026-10-24")
    (known,) = page_checks.run_page(marked, "actions", [])
    assert (known.status, known.failed, known.known) == ("失敗（已知）", False, ISSUE)
    _a5_known(monkeypatch, "2026-10-23")
    (expired,) = page_checks.run_page(marked, "actions", [])
    assert (expired.status, expired.failed, expired.known) == ("失敗", True, None)
    assert expired.detail.endswith(f"（已知失敗 {ISSUE} 已於 2026-10-23 到期）")
    clean = FakeRun(
        tmp_path, {}, {"actions-1280": "我的庫存\n2330\t2026/10/22\t策略總表 →\n"}
    )
    (passing,) = page_checks.run_page(clean, "actions", [])
    assert (passing.status, passing.failed) == ("通過", False)
    assert passing.detail.endswith("；KNOWN_FAILURES 的 actions A5 已到期，移除")


def test_page_checks_exits_1_on_an_expired_known_failure(tmp_path, monkeypatch):
    marked = FakeRun(tmp_path, {}, {"actions-1280": "AI 推論\n"})
    monkeypatch.setattr(page_checks, "Run", lambda *args: marked)
    monkeypatch.setattr(page_checks, "stocks_for", lambda run, fixture: [])
    monkeypatch.setattr(page_checks, "prefetch", lambda *args: None)
    monkeypatch.setattr(page_checks, "write_samples", lambda run, pages: [])
    monkeypatch.setattr(page_checks, "registry_problems", lambda *args: [])
    argv = ["--api", "http://api", "--web", "http://web", "--db", str(tmp_path / "db")]
    argv += ["--out", str(tmp_path / "out"), "--pages", "actions"]
    _a5_known(monkeypatch, "2026-10-24")
    assert page_checks.main(argv) == 0
    _a5_known(monkeypatch, "2026-10-23")
    assert page_checks.main(argv) == 1


AI_DONE = {"status": "done", "inference": True, "impact_direction": "positive"}


def _n6_run(tmp_path, generated_at, shown):
    ai = {
        "status": "done",
        "inference": True,
        "model": "m",
        "prompt_version": "news_v1",
        "generated_at": generated_at,
    }
    page = f"來源事實\nAI 摘要與判讀\nAI 推論\n產生時間 {shown}\n"
    return FakeRun(
        tmp_path,
        {
            "news?category=domestic&limit=20": {"items": [{"id": "7", "ai": ai}]},
            "news/7": {"ai": ai},
        },
        {"news-detail-1280": page},
    )


def test_n6_needs_the_taipei_generated_time(tmp_path):
    run = _n6_run(tmp_path, "2026-10-21T16:01:32.746332+00:00", "2026/10/22 00:01")
    assert "產生時間 2026/10/22 00:01" in page_checks.n6(run)
    assert page_checks.taipei_minute("2026-10-21T16:01:32Z") == "2026/10/22 00:01"


def test_n6_fails_when_the_generated_time_is_pending(tmp_path):
    # #234: the page wrote 待核實 while the API had a time.
    run = _n6_run(tmp_path, "2026-10-21T16:01:32.746332+00:00", "待核實")
    with pytest.raises(page_checks.Fail, match="缺整行 `產生時間 2026/10/22 00:01`"):
        page_checks.n6(run)


def test_n6_fails_when_generated_at_has_no_zone(tmp_path):
    run = _n6_run(tmp_path, "2026-10-21T16:01:32.746332", "待核實")
    with pytest.raises(page_checks.Fail, match="沒有時區"):
        page_checks.n6(run)


def test_display_title_matches_the_frontend_cases():
    """#523: the same cases the frontend news test runs through cleanNewsLead."""

    cases = json.loads(
        (ROOT / "frontend" / "src" / "news" / "newsLead.cases.json").read_text(
            encoding="utf-8"
        )
    )["cases"]
    assert len(cases) >= 20
    wrong = [
        (case["why"], page_checks.display_title(case["input"]), case["output"])
        for case in cases
        if page_checks.display_title(case["input"]) != case["output"]
    ]
    assert wrong == []
    assert page_checks.display_title(None) == "標題未提供"


def _n2_run(tmp_path, domestic_page):
    items = [{"id": "1", "title": "■ 台積電狠甩英特爾"}]
    empty = {
        "news-international-1280": "目前沒有符合條件的國際新聞。\n",
        "news-official-1280": "目前沒有符合條件的官方公告。\n",
    }
    return FakeRun(
        tmp_path,
        {
            "news?category=domestic&limit=20": {"items": items},
            "news?category=international&limit=20": {"items": []},
            "news?source_kind=official_disclosure&limit=20": {"items": []},
        },
        {"news-1280": domestic_page, **empty},
    )


def test_n2_reads_the_cleaned_title(tmp_path):
    # #523: the page drops the leading ■; the API keeps the source title.
    page = "新聞\n台積電狠甩英特爾\n可能正向\nAI 推論\nYahoo奇摩股市\n·\n發布於 2026/11/05 23:49\n展開\n"
    assert "domestic 前 1 則" in page_checks.n2(_n2_run(tmp_path, page))
    raw = page.replace("台積電狠甩英特爾", "■ 台積電狠甩英特爾")
    with pytest.raises(page_checks.Fail, match="缺 `台積電狠甩英特爾`"):
        page_checks.n2(_n2_run(tmp_path, raw))


def test_news_source_label_matches_the_frontend():
    presentation = (ROOT / "frontend" / "src" / "presentation.ts").read_text(
        encoding="utf-8"
    )
    for label in (
        "公開資訊觀測站公告",
        "櫃買中心官方資料",
        "證交所官方資料",
        "官方公告資料",
    ):
        assert f"'{label}'" in presentation
    assert page_checks.news_source_label("MOPS") == "公開資訊觀測站公告"
    assert page_checks.news_source_label("mops_material") == "公開資訊觀測站公告"
    assert page_checks.news_source_label("tpex_news") == "櫃買中心官方資料"
    assert page_checks.news_source_label(None) == "官方公告資料"


def test_status_summary_leaves_out_the_evidence():
    results = [
        page_checks.Result("actions", "A2", "通過", "庫存 2330 台積電 100 股"),
        page_checks.Result("actions", "A3", "失敗", "預期 X，實際 Y"),
    ]
    full = page_checks.summary_markdown(results, ["actions"], "## head")
    status = page_checks.summary_markdown(results, ["actions"], "## head", False)
    assert "台積電" in full and "預期 X" in full
    assert "台積電" not in status and "預期 X" not in status
    assert "### 我的追蹤 `/watch`：失敗" in status
    assert "| A2 | 通過 |" in status and "| A3 | 失敗 |" in status


# ---- A18: /watch is 我的追蹤 and /actions redirects there (#493) ----

WATCH_PAGE = "今日名單\n我的追蹤\n族群\n追蹤與提醒\n我的追蹤\n我的庫存\n"


def _a18_run(tmp_path, final_url, legacy_page=WATCH_PAGE):
    metas = {"actions-legacy": {1280: {"width": 1280, "ready": True}}}
    if final_url is not None:
        metas["actions-legacy"][1280]["finalUrl"] = final_url
    return FakeRun(
        tmp_path,
        {},
        {"actions-1280": WATCH_PAGE, "actions-legacy-1280": legacy_page},
        metas=metas,
    )


def test_a18_passes_when_actions_lands_on_watch_with_query_and_anchor(tmp_path):
    run = _a18_run(tmp_path, "http://127.0.0.1:4173/watch?from=legacy#plan-0")
    assert "轉到 `/watch?from=legacy#plan-0`" in page_checks.a18(run)


@pytest.mark.parametrize(
    "final_url",
    [
        # The pre-#493 app rendered the page at /actions itself: same text, no redirect.
        "http://127.0.0.1:4173/actions?from=legacy#plan-0",
        "http://127.0.0.1:4173/watch",
        "http://127.0.0.1:4173/watch?from=legacy",
    ],
)
def test_a18_fails_when_the_redirect_drops_the_url_or_does_not_happen(
    tmp_path, final_url
):
    with pytest.raises(page_checks.Fail, match=r"預期 `/watch\?from=legacy#plan-0`"):
        page_checks.a18(_a18_run(tmp_path, final_url))


def test_a18_fails_without_the_landing_url_or_on_a_404(tmp_path):
    with pytest.raises(page_checks.Fail, match="沒有 finalUrl"):
        page_checks.a18(_a18_run(tmp_path, None))
    with pytest.raises(page_checks.Fail, match="`/actions` 是找不到此頁"):
        page_checks.a18(
            _a18_run(tmp_path, "http://x/watch", "找不到此頁。\n回到今日名單\n")
        )


# ---- stock page summary card and strategy board (#519) ----

STOCK = page_checks.Stock("TWSE", "2884")
OBSERVED_ROW = {
    "label": "突破條件",
    "status": "observation",
    "levels": {"kind": "observation"},
}
PASSED_ROW = {
    "label": "回踩條件",
    "status": "conditional",
    "levels": {"kind": "actionable"},
}


def _stock_payload(board=None, action=None):
    return {"strategy_board": board, "decision_summary": action}


def _summary_page(
    verdict, reason, closest="最接近成立\n突破條件\n觀察\n差：收盤未突破前 20 日高點\n"
):
    # StockSummaryCard as innerText: the three column labels, the date badge beside the first.
    return (
        "2884\n玉山金\n資料 2026/11/05\n來源 臺灣證券交易所\n"
        f"目前判斷\n資料 2026/11/05\n{verdict}\n{reason}\n{closest}"
        "規則價位\n條件未成立・觀察價位\n收盤（元） ≥\n50.20\n完整條件 →\n"
        "走勢\n籌碼\n"
    )


def _s11(tmp_path, payload, page):
    run = FakeRun(tmp_path, {"stocks/TWSE/2884": payload}, {"stock-1280": page})
    return page_checks.s11(run, STOCK)


def test_s11_passes_on_the_candidate_verdict(tmp_path):
    board = {
        "as_of": "2026-11-05",
        "candidate": {"rank": 1, "total_score": 0.814, "strategy": "pullback_v1"},
        "strategies": [OBSERVED_ROW, PASSED_ROW],
    }
    page = _summary_page("條件成立", "每日候選第 1 名 · 總分 81 · 回踩條件")
    result = _s11(
        tmp_path, _stock_payload(board, {"action_state": "conditional_entry"}), page
    )
    assert "摘要卡 `條件成立`：`每日候選第 1 名 · 總分 81 · 回踩條件`" in result


def test_s11_reads_the_gap_reasons_and_the_primary_reason(tmp_path):
    gaps = [
        {"label": "上市（櫃）後只有 41 個交易日，未滿 60 個交易日"},
        {"label": "近 60 個交易日有 3 天官方行情無成交"},
    ]
    action = {"action_state": "data_insufficient", "gap_reasons": gaps}
    payload = _stock_payload({"strategies": [OBSERVED_ROW]}, action)
    reason = "；".join(g["label"] for g in gaps)
    assert reason in _s11(tmp_path, payload, _summary_page("資料不足", reason))
    observed = _stock_payload(
        {"strategies": [OBSERVED_ROW]},
        {
            "action_state": "no_condition",
            "primary_reason": {"label": "回踩條件差 1 項：支撐區"},
        },
    )
    assert "`觀察`" in _s11(
        tmp_path, observed, _summary_page("觀察", "回踩條件差 1 項：支撐區")
    )
    with pytest.raises(page_checks.Fail, match="預期 `回踩條件差 1 項：支撐區`"):
        _s11(tmp_path, observed, _summary_page("觀察", "突破條件差 2 項：價格、量能"))


def test_s11_fails_on_a_wrong_verdict_or_the_old_page(tmp_path):
    payload = _stock_payload(
        {"strategies": [{**PASSED_ROW}]}, {"action_state": "conditional_entry"}
    )
    with pytest.raises(page_checks.Fail, match="預期判斷 `條件成立`"):
        _s11(tmp_path, payload, _summary_page("觀察", "x"))
    # Before #519 the header was followed by the cutoff form and the tabs.
    old = "2884\n玉山金\n資料 2026/11/05\n來源 臺灣證券交易所\n研究截止日期\n走勢\n"
    with pytest.raises(page_checks.Fail, match="缺整行 `目前判斷`"):
        _s11(tmp_path, payload, old)
    no_link = _summary_page("條件成立", "不在這個資料日的每日候選名單").replace(
        "完整條件 →\n", ""
    )
    with pytest.raises(page_checks.Fail, match="缺整行 `完整條件 →`"):
        _s11(tmp_path, payload, no_link)


def test_s11_without_any_judgement_reads_no_data(tmp_path):
    page = _summary_page(
        "無資料", "尚無行動摘要。", closest="最接近成立\n此股尚無策略判定資料。\n"
    ).replace("規則價位\n條件未成立・觀察價位\n收盤（元） ≥\n50.20\n", "")
    assert "`無資料`" in _s11(tmp_path, _stock_payload(), page)


def _board_page(summary_label: bool) -> str:
    summary = (
        "目前判斷\n觀察\n規則價位\n條件未成立・觀察價位\n" if summary_label else ""
    )
    return (
        f"{summary}走勢\n進出場\n策略總表\n資料 2026/11/05\n價位規則 v1\n"
        "突破條件\t\n觀察\t收盤未突破前 20 日高點\n條件未成立・觀察價位\n"
        "回踩條件\t\n成立\t全部達成\n"
    )


def test_s10_counts_only_the_board_observation_labels(tmp_path):
    board = {
        "as_of": "2026-11-05",
        "candidate": None,
        "strategies": [OBSERVED_ROW, PASSED_ROW],
    }
    run = FakeRun(
        tmp_path,
        {"stocks/TWSE/2884": {"strategy_board": board}},
        {"stock-research-1280": _board_page(summary_label=True)},
    )
    assert "觀察價位 1 列" in page_checks.s10(run, STOCK)


# ---- stock page 圖優先 and one set of levels (#648) ----

LEVELS_ROW = {
    "label": "突破條件",
    "status": "conditional",
    "levels": {"kind": "actionable", "invalid_price": 2364.0, "target_1": 2458.0},
}
HEADER = "2884\n玉山金\n資料 2026/11/05\n來源 臺灣證券交易所\n"
CHART = "K 線\n資料 2026/11/05\n日K\n週K\nMA5\n"
SUMMARY = "目前判斷\n條件成立\n規則價位\n停損（元）\n2,364.00\n2,458.00／2,508.00\n"
TABS = "走勢\n籌碼\n財務\n新聞與公告\n進出場\n資料來源\n"
BOARD = (
    "策略總表\n資料 2026/11/05\n突破型\n"
    "進場、停損與目標價見下方策略總表「突破條件」列。\n"
    "突破條件\t\n成立\t全部達成\t2,400.00\t2,364.00\t2,458.00／2,508.00\n"
    "研究動作\n查看風險提醒與時間\n價位見上方策略總表。\n"
)
# #656: the 走勢 tab's 技術指標 card holds the indicator panels and the chart data table.
INDICATORS = (
    "技術指標 indicators/v1\n技術指標\n資料 2026/11/05\nMACD\nRSI\nKD\n布林\n"
    "日線批次計算於 2026/11/05 17:30（台灣時間）\n查看圖表資料表（最近 30 根）\n"
)
MAIN = HEADER + CHART + SUMMARY + TABS + INDICATORS


def _s14(tmp_path, main, research, board=None):
    payload = {"strategy_board": board or {"strategies": [LEVELS_ROW]}}
    run = FakeRun(
        tmp_path,
        {"stocks/TWSE/2884": payload},
        {"stock-1280": main, "stock-research-1280": research},
    )
    return page_checks.s14(run, STOCK)


def test_s14_passes_on_chart_first_and_one_set_of_levels(tmp_path):
    result = _s14(tmp_path, MAIN, HEADER + CHART + SUMMARY + TABS + BOARD)
    assert "`2,364.00` 1 次" in result and "`2,458.00` 1 次" in result


def test_s14_fails_on_the_old_order_and_the_chart_in_the_tab(tmp_path):
    # Before #648: header, summary card, tabs, then the chart card inside the 走勢 tab.
    old_main = HEADER + SUMMARY + TABS + CHART
    with pytest.raises(page_checks.Fail, match="要在摘要卡 `目前判斷`"):
        _s14(tmp_path, old_main, HEADER + SUMMARY + TABS + BOARD)
    twice = HEADER + CHART + SUMMARY + TABS + CHART + INDICATORS
    with pytest.raises(page_checks.Fail, match="有 2 行，預期 1"):
        _s14(tmp_path, twice, HEADER + CHART + SUMMARY + TABS + BOARD)


def test_s14_fails_when_the_indicators_stay_in_the_chart_card(tmp_path):
    # #648 left the panels and the data table in the K-line card above the tabs; #656 moves them into 走勢.
    old_chart = CHART + "MACD\nRSI\nKD\n布林\n查看圖表資料表（最近 30 根）\n"
    research = HEADER + CHART + SUMMARY + TABS + BOARD
    with pytest.raises(page_checks.Fail, match="K 線卡內不該有指標面板或資料表"):
        _s14(tmp_path, HEADER + old_chart + SUMMARY + TABS, research)
    with pytest.raises(page_checks.Fail, match="整行 `技術指標` 有 0 行，預期 1"):
        _s14(tmp_path, HEADER + CHART + SUMMARY + TABS, research)
    no_table = INDICATORS.replace("查看圖表資料表（最近 30 根）\n", "")
    with pytest.raises(page_checks.Fail, match="卡缺：\\['查看圖表資料表"):
        _s14(tmp_path, HEADER + CHART + SUMMARY + TABS + no_table, research)
    with pytest.raises(page_checks.Fail, match="預期只在走勢分頁"):
        _s14(tmp_path, MAIN, research + INDICATORS)


def test_s14_fails_when_the_research_tab_repeats_the_levels(tmp_path):
    # Before #648: the candidate sentence and the research action's grid repeated the board's set.
    repeated = BOARD.replace(
        "進場、停損與目標價見下方策略總表「突破條件」列。",
        "規則進場價 2,400.00 元（T+1 起），停損 2,364.00 元，目標 2,458.00 元",
    ).replace("價位見上方策略總表。", "停損（元）\n2,364.00\n目標一（元）\n2,458.00")
    with pytest.raises(page_checks.Fail, match="`2,364.00`（invalid_price）出現 3 次"):
        _s14(tmp_path, MAIN, HEADER + CHART + SUMMARY + TABS + repeated)


def test_s14_without_actionable_levels_checks_the_order_only(tmp_path):
    board = {"strategies": [OBSERVED_ROW]}
    assert "不計次" in _s14(tmp_path, MAIN, HEADER + CHART + SUMMARY + TABS, board)


# ---- stock page 財務 tab (#528) ----

FUNDAMENTAL_ROWS = [
    {
        "period_end": "2026-09-30",
        "fiscal_period": "Q3",
        "announcement_date": "2026-11-05",
        "revenue": 385478.0,
        "eps": -0.52,
        "roe": None,
        "source": "mops_fundamental",
        "data_as_of": "2026-09-30",
    },
    {
        "period_end": "2026-06-30",
        "fiscal_period": "Q2",
        "announcement_date": "2026-10-30",
        "revenue": None,
        "eps": 49.33,
        "roe": None,
        "source": "mops_fundamental",
        "data_as_of": "2026-06-30",
    },
]


def _financials_page(rows_text: str, badge: str = "資料 2026/09/30\n") -> str:
    # StockFundamentalsPanel as innerText: eyebrow, title, badge, 說明, table, source line.
    return (
        "走勢\n籌碼\n財務\n新聞與公告\n財務資料\n季報營收與 EPS\n"
        f"{badge}說明\n期別\t年初至季底累計營收（億元）\t年初至季底累計 EPS（元）\t"
        f"ROE（%）\t可得日\t來源\n{rows_text}來源：公開資訊觀測站 季報\n"
    )


ROWS_TEXT = (
    "2026 年第 3 季\t3.85\t-0.52\t來源未提供\t2026/11/05\t公開資訊觀測站 季報\n"
    "2026 年第 2 季\t來源未提供\t49.33\t來源未提供\t2026/10/30\t公開資訊觀測站 季報\n"
)


def _s12(tmp_path, payload, page):
    run = FakeRun(
        tmp_path, {"stocks/TWSE/2884": payload}, {"stock-financials-1280": page}
    )
    return page_checks.s12(run, STOCK)


def test_s12_passes_when_every_row_matches_the_api(tmp_path):
    payload = {
        "fundamentals": FUNDAMENTAL_ROWS,
        "instrument": {"instrument_type": "stock"},
    }
    result = _s12(tmp_path, payload, _financials_page(ROWS_TEXT))
    assert "2 列與 API 相同" in result
    assert "資料 2026/09/30" in result


def test_s12_fails_on_a_wrong_value_order_or_badge(tmp_path):
    payload = {
        "fundamentals": FUNDAMENTAL_ROWS,
        "instrument": {"instrument_type": "stock"},
    }
    # A missing revenue shown as 0 is not 來源未提供.
    zero = ROWS_TEXT.replace("2 季\t來源未提供", "2 季\t0.00")
    with pytest.raises(page_checks.Fail, match="2026 年第 2 季\t來源未提供"):
        _s12(tmp_path, payload, _financials_page(zero))
    swapped = "\n".join(reversed(ROWS_TEXT.strip().split("\n"))) + "\n"
    with pytest.raises(page_checks.Fail, match="順序"):
        _s12(tmp_path, payload, _financials_page(swapped))
    with pytest.raises(page_checks.Fail, match="缺 `資料 2026/09/30`"):
        _s12(tmp_path, payload, _financials_page(ROWS_TEXT, badge=""))


def test_s12_fails_on_the_old_page_without_the_tab(tmp_path):
    payload = {"fundamentals": [], "instrument": {"instrument_type": "stock"}}
    with pytest.raises(page_checks.Fail, match="缺整行 `季報營收與 EPS`"):
        _s12(tmp_path, payload, "走勢\n籌碼\n新聞與公告\n")


def test_s12_reads_the_empty_reason_by_instrument_type(tmp_path):
    etf = {"fundamentals": [], "instrument": {"instrument_type": "etf"}}
    page = _financials_page("無資料\nETF 沒有公司財報，不適用。\n", badge="")
    assert "ETF 沒有公司財報，不適用。" in _s12(tmp_path, etf, page)
    stock = {"fundamentals": [], "instrument": {"instrument_type": "stock"}}
    with pytest.raises(page_checks.Fail, match="尚未收集到這檔的季報"):
        _s12(tmp_path, stock, page)
    with pytest.raises(page_checks.Fail, match="沒有期別列|卻有期別列"):
        _s12(
            tmp_path,
            etf,
            _financials_page("ETF 沒有公司財報，不適用。\n" + ROWS_TEXT, badge=""),
        )


# ---- stock page 財務 tab: the 月營收 card (#530) ----

MONTHLY_ROWS = [
    {
        "revenue_month": "2026-09",
        "revenue": 511857399.0,
        "yoy": 54.648,
        "announcement_date": "2026-10-12",
        "source": "mops_t21sc03",
        "data_as_of": "2026-09-30",
    },
    {
        "revenue_month": "2026-08",
        "revenue": 514805337.0,
        "yoy": None,
        "announcement_date": "2026-09-10",
        "source": "mops_t21sc03",
        "data_as_of": "2026-08-31",
    },
]
MONTHLY_TEXT = (
    "2026 年 9 月\t5,118.57\t+54.6\t2026/10/12\t公開資訊觀測站 營業收入統計表\n"
    "2026 年 8 月\t5,148.05\t來源未提供\t2026/09/10\t公開資訊觀測站 營業收入統計表\n"
)


def _monthly_page(rows_text: str, badge: str = "資料 2026/09/30\n") -> str:
    # The quarterly card (empty here) and then the 月營收 card, as innerText.
    return _financials_page(
        "無資料\n尚未收集到這檔的季報：官方季報快照與彙總報表都沒有這檔。\n", badge=""
    ) + (
        f"財務資料\n月營收\n{badge}說明\n月份\t營收（億元）\t年增率（%）\t可得日\t來源\n"
        f"{rows_text}來源：公開資訊觀測站 營業收入統計表\n"
    )


def _s13(tmp_path, payload, page):
    run = FakeRun(
        tmp_path, {"stocks/TWSE/2884": payload}, {"stock-financials-1280": page}
    )
    return page_checks.s13(run, STOCK)


def test_s13_passes_when_every_month_matches_the_api(tmp_path):
    payload = {
        "monthly_revenues": MONTHLY_ROWS,
        "instrument": {"instrument_type": "stock"},
    }
    result = _s13(tmp_path, payload, _monthly_page(MONTHLY_TEXT))
    assert "2 個月與 API 相同" in result and "資料 2026/09/30" in result


def test_s13_fails_on_a_wrong_value_order_or_badge(tmp_path):
    payload = {
        "monthly_revenues": MONTHLY_ROWS,
        "instrument": {"instrument_type": "stock"},
    }
    # An unsigned yoy, and a missing yoy shown as 0.
    with pytest.raises(page_checks.Fail, match=r"\+54\.6"):
        _s13(tmp_path, payload, _monthly_page(MONTHLY_TEXT.replace("+54.6", "54.6")))
    with pytest.raises(page_checks.Fail, match="來源未提供"):
        _s13(
            tmp_path, payload, _monthly_page(MONTHLY_TEXT.replace("來源未提供", "0.0"))
        )
    swapped = "\n".join(reversed(MONTHLY_TEXT.strip().split("\n"))) + "\n"
    with pytest.raises(page_checks.Fail, match="順序"):
        _s13(tmp_path, payload, _monthly_page(swapped))
    with pytest.raises(page_checks.Fail, match="缺 `資料 2026/09/30`"):
        _s13(tmp_path, payload, _monthly_page(MONTHLY_TEXT, badge=""))
    with pytest.raises(page_checks.Fail, match="缺整行 `月營收`"):
        _s13(tmp_path, payload, _financials_page(ROWS_TEXT))


def test_s13_reads_the_empty_reason_by_instrument_type(tmp_path):
    etf = {"monthly_revenues": [], "instrument": {"instrument_type": "etf"}}
    page = _monthly_page("", badge="").replace(
        "說明\n月份\t營收（億元）\t年增率（%）\t可得日\t來源\n來源：公開資訊觀測站 營業收入統計表\n",
        "無資料\nETF 不申報月營收，不適用。\n",
    )
    assert "ETF 不申報月營收，不適用。" in _s13(tmp_path, etf, page)
    stock = {"monthly_revenues": [], "instrument": {"instrument_type": "stock"}}
    with pytest.raises(page_checks.Fail, match="尚未收集到這檔的月營收"):
        _s13(tmp_path, stock, page)
    with pytest.raises(page_checks.Fail, match="卻有月份列"):
        _s13(tmp_path, etf, page + MONTHLY_TEXT)


def _s2(tmp_path, rows):
    payload = {
        "items": [
            {"instrument": {"symbol": symbol, "instrument_type": kind}}
            for symbol, kind in rows
        ],
        "meta": {"total": len(rows)},
    }
    page = (
        "代號\t名稱\t交易所\t類型\t最近收盤（元）\t目前研究動作\n"
        + "".join(f"{symbol}\t名稱\n" for symbol, _ in rows)
        + f"第 1／1 頁 · 共 {len(rows)} 筆\n"
    )
    run = FakeRun(
        tmp_path, {"stocks?page=1&page_size=30": payload}, {"stocks-1280": page}
    )
    return page_checks.s2(run, None)


def test_s2_passes_on_the_type_then_symbol_order(tmp_path):
    # #602: stocks first, then ETFs and new listings, each by symbol.
    rows = [("1101", "stock"), ("3105", "stock"), ("0050", "etf"), ("7795", "ipo")]
    assert "類型→代號順序" in _s2(tmp_path, rows)


@pytest.mark.parametrize(
    "rows",
    [
        # The old exchange-then-symbol order put a TPEx bond ETF first.
        [("00679B", "etf"), ("1101", "stock")],
        [("2330", "stock"), ("1101", "stock")],
    ],
)
def test_s2_fails_on_another_order(tmp_path, rows):
    with pytest.raises(page_checks.Fail, match="類型→代號"):
        _s2(tmp_path, rows)


# ---- T22 (Issue 681): the 隔夜美股 line and 費半 on the semiconductor rows ----


def _us_index(symbol, change_pct, freshness="latest", day="2026-11-13", **extra):
    return {
        "symbol": symbol,
        "status": "available",
        "trading_date": day,
        "freshness": freshness,
        "close": 100.0,
        "change_pct": change_pct,
        **extra,
    }


def _overnight(indexes=None, links=(["SOX"], [])):
    us = {
        "reference_date": "2026-11-14",
        "expected_date": "2026-11-13",
        "indexes": indexes
        or [
            _us_index("SPX", 0.005362),
            _us_index("IXIC", -0.004975),
            _us_index("DJI", 0.0),
            _us_index("SOX", 0.020408),
        ],
        "group_links": {"SOX": ["theme-cowos"]},
    }
    items = [
        {
            "rank": n,
            "instrument": {"symbol": symbol, "name": name},
            "overnight_us_links": list(link),
        }
        for n, (symbol, name, link) in enumerate(
            zip(("2330", "2881"), ("台積電", "富邦金"), links), start=1
        )
    ]
    return {"candidates": {"status": "success", "items": items, "overnight_us": us}}


US_LINE = (
    "隔夜美股 資料 2026/11/13 S&P 500 +0.54% · NASDAQ -0.50% · 道瓊 0.00% · 費半 +2.04%"
)
SOX_ROW = "#1 2330 台積電 費半 +2.04% 上市 · 半導體（產業 #1）"
US_PAGE = (
    "規則名單\n10 檔\n"
    f"{US_LINE}\n"
    f"{SOX_ROW}\n"
    "#2 2881 富邦金 上市 · 金融（產業，未排名）\n"
    "熱門族群\n"
)


def test_t22_passes_on_the_line_and_the_sox_row(tmp_path):
    summary = page_checks.t22(FakeRun(tmp_path, _overnight(), {"today-1280": US_PAGE}))
    assert f"`{US_LINE}`" in summary and "1／2 列標費半" in summary


def test_t22_fails_without_overnight_us_as_before_issue_681(tmp_path):
    before = _overnight()
    del before["candidates"]["overnight_us"]
    page = US_PAGE.replace(f"{US_LINE}\n", "").replace(" 費半 +2.04%", "")
    with pytest.raises(page_checks.Fail, match="沒有 overnight_us"):
        page_checks.t22(FakeRun(tmp_path, before, {"today-1280": page}))


def test_t22_mirrors_pending_stale_and_failed_indexes(tmp_path):
    stale = [
        _us_index(s, p, "stale", "2026-11-12")
        for s, p in (
            ("SPX", 0.005362),
            ("IXIC", -0.00001),
            ("DJI", None),
            ("SOX", 0.02),
        )
    ]
    line = "隔夜美股 美股尚未更新 資料 2026/11/12 S&P 500 +0.54% · NASDAQ -0.00% · 道瓊 — · 費半 +2.00%"
    page = US_PAGE.replace(US_LINE, line).replace(
        "費半 +2.04% 上市", "費半 +2.00% 非最新 上市"
    )
    assert f"`{line}`" in page_checks.t22(
        FakeRun(tmp_path, _overnight(stale), {"today-1280": page})
    )
    # The row's stale 費半 without 非最新 fails.
    with pytest.raises(page_checks.Fail, match="開頭不是"):
        page_checks.t22(
            FakeRun(
                tmp_path,
                _overnight(stale),
                {
                    "today-1280": US_PAGE.replace(US_LINE, line).replace(
                        "+2.04%", "+2.00%"
                    )
                },
            )
        )
    failed = [
        _us_index("SPX", 0.005362),
        {"symbol": "IXIC", "status": "unavailable", "reason": "fetch_failed"},
        _us_index("DJI", 0.0, "stale", "2026-11-12"),
        {"symbol": "SOX", "status": "unavailable", "reason": "not_collected"},
    ]
    line = (
        "隔夜美股 S&P 500 +0.54%（2026/11/13） · NASDAQ 未取得 · "
        "道瓊 0.00%（2026/11/12） 非最新 · 費半 未取得"
    )
    page = US_PAGE.replace(US_LINE, line).replace(" 費半 +2.04%", "")
    assert f"`{line}`" in page_checks.t22(
        FakeRun(tmp_path, _overnight(failed), {"today-1280": page})
    )


def test_t22_fails_on_a_wrong_or_misplaced_line_or_row(tmp_path):
    cases = [
        (US_PAGE.replace("+0.54%", "+0.53%"), "預期恰一行"),
        (US_PAGE.replace(f"{US_LINE}\n", "") + f"{US_LINE}\n", "不在標題"),
        # Missing, or after the market and group (where the ellipsis cuts it).
        (US_PAGE.replace("台積電 費半 +2.04% 上市", "台積電 上市"), "開頭不是"),
        (
            US_PAGE.replace(
                SOX_ROW, "#1 2330 台積電 上市 · 半導體（產業 #1） · 費半 +2.04%"
            ),
            "開頭不是",
        ),
        (US_PAGE.replace("富邦金 上市", "富邦金 費半 +2.04% 上市"), "卻有美股"),
    ]
    for page, message in cases:
        with pytest.raises(page_checks.Fail, match=message):
            page_checks.t22(FakeRun(tmp_path, _overnight(), {"today-1280": page}))


# ---- T25 (Issue 755): the 開盤前檢查 line, the rows' 隔夜新聞 mark and the chosen row's news ----


def _preopen(status="checked", news=(2, 0)):
    payload = _overnight()
    payload["candidates"]["preopen_check"] = {
        "status": status,
        "definition": "名單產生之後才收到的新聞",
        "checked_at": "2026-11-16T00:20:04+00:00" if status == "checked" else None,
        "window_start": "2026-11-13T14:03:53+00:00" if status == "checked" else None,
        "instruments_with_news": sum(1 for count in news if count),
    }
    for item, count in zip(payload["candidates"]["items"], news):
        item["preopen_news"] = (
            {"count": count, "negative": 1 if count else 0}
            if status == "checked"
            else None
        )
    return payload


PREOPEN_LINE = "開盤前檢查 2026/11/16 08:20 · 隔夜新聞 1 檔"
PREOPEN_PAGE = (
    "規則名單\n10 檔\n"
    f"{US_LINE}\n"
    f"{PREOPEN_LINE}\n"
    "#1 2330 台積電 費半 +2.04% 上市 · 半導體（產業 #1）\n"
    "隔夜新聞 2（可能負向 1）\n"
    "隔夜新聞（開盤前檢查 2026/11/16 08:20）\n"
    "名單產生之後才收到的新聞\n"
    "#2 2881 富邦金 上市 · 金融（產業，未排名）\n"
    "熱門族群\n"
)
PREOPEN_MARK = "隔夜新聞 2（可能負向 1）\n"


def test_t25_passes_on_news_none_and_not_checked(tmp_path):
    summary = page_checks.t25(
        FakeRun(tmp_path, _preopen(), {"today-1280": PREOPEN_PAGE})
    )
    assert f"`{PREOPEN_LINE}`" in summary and "1／2 列標隔夜新聞" in summary
    none = (
        PREOPEN_PAGE.replace("隔夜新聞 1 檔", "隔夜新聞 0 檔")
        .replace(PREOPEN_MARK, "")
        .replace("隔夜新聞（開盤前檢查", "隔夜新聞 無（開盤前檢查")
    )
    assert "0／2 列" in page_checks.t25(
        FakeRun(tmp_path, _preopen(news=(0, 0)), {"today-1280": none})
    )
    pending = (
        PREOPEN_PAGE.replace(PREOPEN_LINE, "開盤前檢查 尚未檢查（每個交易日 08:20）")
        .replace(PREOPEN_MARK, "")
        .replace("隔夜新聞（開盤前檢查 2026/11/16 08:20）", "隔夜新聞 尚未檢查")
    )
    assert "尚未檢查" in page_checks.t25(
        FakeRun(tmp_path, _preopen("not_checked"), {"today-1280": pending})
    )


def test_t25_fails_without_preopen_check_as_before_issue_755(tmp_path):
    with pytest.raises(page_checks.Fail, match="沒有 preopen_check"):
        page_checks.t25(FakeRun(tmp_path, _overnight(), {"today-1280": US_PAGE}))


def test_t25_fails_on_a_wrong_line_mark_or_panel(tmp_path):
    cases = [
        (PREOPEN_PAGE.replace("08:20 · ", "08:21 · "), "預期恰一行"),
        (
            PREOPEN_PAGE.replace(f"{PREOPEN_LINE}\n", "").replace(
                f"{US_LINE}\n", f"{PREOPEN_LINE}\n{US_LINE}\n"
            ),
            "不在 `隔夜美股`",
        ),
        (PREOPEN_PAGE.replace("（可能負向 1）", ""), "預期 `隔夜新聞 2（可能負向 1）`"),
        (
            PREOPEN_PAGE.replace("未排名）\n", "未排名）\n隔夜新聞 1\n"),
            "卻有標記",
        ),
        # Review 6889365957: on the title line the ellipsis cut it off on a phone.
        (
            PREOPEN_PAGE.replace("+2.04% 上市", "+2.04% 隔夜新聞 2 上市"),
            "要在下一行",
        ),
        (PREOPEN_PAGE.replace(f"{US_LINE}\n", ""), "不在 `隔夜美股`"),
        (PREOPEN_PAGE.replace("名單產生之後才收到的新聞\n", ""), "不是定義"),
        (
            PREOPEN_PAGE.replace("隔夜新聞（開盤前檢查", "隔夜新聞 無（開盤前檢查"),
            "缺選中個股",
        ),
    ]
    for page, message in cases:
        with pytest.raises(page_checks.Fail, match=message):
            page_checks.t25(FakeRun(tmp_path, _preopen(), {"today-1280": page}))


# ---- T23 and S16 (Issue 729): the copy that left the pages does not come back ----

# The 今日名單 head before Issue 729 (Issue 693's line, the T+1 clause and the disclaimer) and after it.
HEAD_BEFORE_729 = (
    "規則名單\n10 檔\n"
    "2026/11/13 收盤後條件成立，最早下一個交易日（T+1）才可研究進場。評分只用於排序，不代表勝率或預期報酬。\n"
    "順勢籌碼型 · 策略說明 →\n"
    "現行規則尚無證據：照名單價位進出，回測扣成本後沒有贏過同日母體。 研究結論 →\n"
    f"{US_LINE}\n"
    "#1 2330 台積電 上市 · 半導體（產業 #1）\n"
    "來源：訊號 breakout_v3 · 行情 臺灣證券交易所 · 籌碼 臺灣證券交易所 · 族群 hot_group_v1 · 新聞方向 LLM 判讀 news_v3\n"
    "熱門族群\n"
    "T 日收盤訊號 · 最早 T+1 執行 · T+5／T+20 追蹤\n"
)
HEAD_AFTER_729 = (
    "今日名單\n10 檔\n2026/11/13 收盤後條件成立\n順勢籌碼型 · 策略說明 →\n"
    f"{US_LINE}\n"
    "#1 2330 台積電 上市 · 半導體（產業 #1）\n"
    "來源：行情 臺灣證券交易所 · 籌碼 臺灣證券交易所 · 新聞方向 AI 判讀\n"
    "熱門族群\n僅使用官方資料\n"
)


def _today_pages(page):
    return {"today-1280": page, "today-390": page}


def test_removed_copy_is_71_distinct_phrases():
    assert len(page_checks.REMOVED_COPY) == len(set(page_checks.REMOVED_COPY)) == 71
    assert page_checks.REMOVED_COPY[:2] == ("現行規則尚無證據", "研究結論")


def test_removed_copy_mirrors_the_frontend_list():
    """Issue 732: verify does not read frontend files, so its REMOVED_COPY is a copy; the two lists stay the same."""

    source = (ROOT / "frontend/src/removedCopy.fixtures.ts").read_text(encoding="utf-8")
    body = source[source.index("REMOVED_COPY") : source.index("\n]\n")]
    lines = [line.strip() for line in body.splitlines()[1:]]
    # Every entry is one `'phrase',` line, so a phrase in another form cannot slip past the comparison.
    entries = [line for line in lines if line and not line.startswith("//")]
    matches = [re.fullmatch(r"'([^']+)',", line) for line in entries]
    assert [line for line, match in zip(entries, matches) if not match] == []
    phrases = tuple(match.group(1) for match in matches if match)
    assert phrases == page_checks.REMOVED_COPY


def test_t23_passes_without_the_removed_copy(tmp_path):
    summary = page_checks.t23(FakeRun(tmp_path, {}, _today_pages(HEAD_AFTER_729)))
    assert "沒有 71 句" in summary


def test_t23_fails_on_the_head_before_issue_729(tmp_path):
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.t23(FakeRun(tmp_path, {}, _today_pages(HEAD_BEFORE_729)))
    message = str(raised.value)
    for phrase in (
        "現行規則尚無證據",
        "研究結論",
        "才可研究進場",
        "評分只用於排序",
        "hot_group_v1",
        "LLM 判讀",
        "T 日收盤訊號",
    ):
        assert f"`{phrase}`" in message


def test_t23_fails_on_one_phrase_on_the_phone_only(tmp_path):
    pages = {
        "today-1280": HEAD_AFTER_729,
        "today-390": HEAD_AFTER_729 + "此為研究工具與資料摘要，不構成投資建議。\n",
    }
    with pytest.raises(page_checks.Fail, match="today-390：`此為研究工具與資料摘要`"):
        page_checks.t23(FakeRun(tmp_path, {}, pages))


def test_t23_fails_on_the_derived_tpex_note_before_issue_747(tmp_path):
    # The fixture's TPEx change is derived; before Issue 747 the header's 資料說明 (opened by screenshot.cjs) said how.
    before = (
        "TWSE／TPEx 官方資料 · 官方單日快照\n資料說明\n官方標的範圍 · 1,950 檔標的\n"
        "櫃買指數漲跌幅依前一日收市指數計算\n紅色為上漲、綠色為下跌（台股慣例）\n"
    )
    with pytest.raises(
        page_checks.Fail,
        match="today-1280：`依前一日收市指數計算`（today-1280.txt 第 4 行",
    ):
        page_checks.t23(FakeRun(tmp_path, {}, _today_pages(before + HEAD_AFTER_729)))


def _stock_pages(extra=None):
    pages = {
        "stock-1280": "K 線\n目前判斷\n僅使用官方資料\n",
        "stock-390": "K 線\n目前判斷\n",
    }
    for tab in ("chips", "financials", "research", "news", "data"):
        pages[f"stock-{tab}-1280"] = f"{tab}\n"
    pages["stock-data-1280"] = "原始時間、來源與技術指標\n技術指標 indicators/v1\n"
    pages.update(extra or {})
    return pages


def test_s16_passes_and_keeps_the_formula_version_on_the_source_tab(tmp_path):
    summary = page_checks.s16(
        FakeRun(tmp_path, {}, _stock_pages()), page_checks.Stock("TWSE", "9101")
    )
    assert "六個分頁" in summary and "#732" not in summary


def test_s16_fails_on_the_stock_page_before_issue_729(tmp_path):
    before = _stock_pages(
        {
            "stock-1280": "K 線\n此為研究工具與資料摘要，不構成投資建議、報酬保證或自動下單指令。\n",
            "stock-chips-1280": "來源稽核原值：外資（股） 120,000\n法人：臺灣證券交易所 三大法人（twse_t86） · 資料截至：2026/10/16\n",
            "stock-research-1280": "決策時間：未記錄 · 規則最早執行日：2026/10/19\n價位語意：規則參考價 · 規則與官方資料詳見「資料來源」分頁。\n",
            "stock-financials-1280": "營收是單月…月營收不納入策略或評分。\n",
            "stock-390": "最近 130 根日線；缺日不補、停牌不畫 K 線\n技術指標 indicators/v1\n",
        }
    )
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.s16(
            FakeRun(tmp_path, {}, before), page_checks.Stock("TWSE", "9101")
        )
    message = str(raised.value)
    for shot, phrase in (
        ("stock-1280", "此為研究工具與資料摘要"),
        ("stock-chips-1280", "來源稽核原值"),
        ("stock-chips-1280", "（twse_t86）"),
        ("stock-research-1280", "決策時間"),
        ("stock-research-1280", "規則與官方資料詳見"),
        ("stock-financials-1280", "不納入策略或評分"),
        ("stock-390", "缺日不補"),
        ("stock-390", "indicators/v1"),
    ):
        assert shot in message and f"`{phrase}`" in message
    assert "stock-data-1280" not in message


def test_s16_checks_the_news_tab_again_since_issue_732(tmp_path):
    # Before Issue 732 the news tab's AI candidate row wrote 模型 … · 提示版本 … · 核對規則 ….
    pages = _stock_pages(
        {
            "stock-news-1280": "AI 候選 · 1 檔（推論 1）\n"
            "模型 m · 提示版本 news_v4 · 核對規則 ai-candidate-source/v2。規則核實：…\n"
        }
    )
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.s16(FakeRun(tmp_path, {}, pages), page_checks.Stock("TWSE", "9101"))
    message = str(raised.value)
    assert "stock-news-1280" in message
    assert "`提示版本`" in message and "`核對規則`" in message


# ---- T24, N9, G10, S17, A19 (Issue 732): the other pages show none of the removed copy ----
# Each BEFORE is lines of the master page text before Issue 732 (CI verify-1 of PR 734); each AFTER the same page
# with them taken off. Decisions 6881593041 and 6883315647.

MARKET_BEFORE = (
    "大盤\n說明\n"
    "上市、上櫃的收盤概況，以及加權、櫃買、台指期近月三檔指數的總表；點一列看它的日 K。\n"
    "大盤概況\n資料說明\n"
    "來源：上市為臺灣證券交易所；上櫃為證券櫃檯買賣中心\n"
    "漲跌：加權、櫃買為交易所公布的收盤概況（同大盤概況）；台指期近月依前一筆收盤計算，換月日不計漲跌\n"
    "季線：各指數最近 60 個交易日收盤的平均（indicators/v1），以該列資料日的收盤判定\n"
    "季線位置只是背景資訊，不是買賣建議，也不影響今日名單\n"
    "點一列，下方圖表切換為該指數的日 K\n"
)
MARKET_AFTER = (
    "大盤\n大盤概況\n資料說明\n"
    "來源：上市為臺灣證券交易所；上櫃為證券櫃檯買賣中心\n"
    "「非最新」：資料日不是台股資料日\n紅色為上漲、綠色為下跌（台股慣例）\n"
)
TX_BEFORE = (
    "近月合約：每月第三個週三（到期日）起改用次月，換月不做價差調整；只含一般交易時段\n"
)
TX_AFTER = "自 2026/10/22 起收集，無更早歷史；只含一般交易時段\n"


def _market_pages(page, tx):
    return {
        "market-1280": page,
        "market-390": page,
        "market-tpex-1280": page,
        "market-tx-1280": page + tx,
    }


def test_t24_passes_on_the_market_page_after_issue_732(tmp_path):
    run = FakeRun(tmp_path, {}, _market_pages(MARKET_AFTER, TX_AFTER))
    assert "market-1280／390" in page_checks.t24(run)


def test_t24_fails_on_the_market_page_before_issue_732(tmp_path):
    run = FakeRun(tmp_path, {}, _market_pages(MARKET_BEFORE, TX_BEFORE))
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.t24(run)
    message = str(raised.value)
    for phrase in (
        "三檔指數的總表",
        "點一列",
        "換月日不計漲跌",
        "個交易日收盤的平均",
        "indicators/v1",
        "季線位置只是背景資訊",
    ):
        assert f"`{phrase}`（market-390.txt" in message
    assert "`換月不做價差調整`（market-tx-1280.txt" in message


NEWS_BEFORE = (
    "新聞\n國內、國際財經新聞與官方公告；每則標示來源與時間，AI 摘要與判讀另標「AI 推論」。\n"
    "AI 候選 · 1 檔（推論 1）\n9801 示範興櫃（興櫃） · 推論 · 模型把握低\n"
    "模型 claude-sonnet-5-5 · 提示版本 news_v4 · 核對規則 ai-candidate-source/v2。規則核實：…\n"
)
NEWS_AFTER = (
    "新聞\nAI 候選 · 1 檔（推論 1）\n9801 示範興櫃（興櫃） · 推論 · 模型把握低\n"
)
NEWS_DETAIL_BEFORE = (
    "技術資訊\n來源類型：媒體報導\n原始資料識別碼：3 · 事件識別碼：—\n"
    "模型 claude-sonnet-5-5 · 提示版本 news_v3 · 產生時間 2026/10/16 11:01 · 核對規則 ai-candidate-source/v2。"
    "規則核實：…候選不計入已核實關聯。候選標的不作為交易理由。\n"
)
NEWS_DETAIL_AFTER = "技術資訊\n來源類型：媒體報導\n產生時間 2026/10/16 11:01\n"


def _news_run(tmp_path, page, detail):
    payloads = {"news?category=domestic&limit=20": {"items": [{"id": "3"}]}}
    pages = {
        "news-1280": page,
        "news-390": page,
        "news-international-1280": page,
        "news-official-1280": page,
        "news-detail-1280": detail,
        "news-detail-390": detail,
    }
    return FakeRun(tmp_path, payloads, pages)


def test_n9_passes_on_the_news_pages_after_issue_732(tmp_path):
    summary = page_checks.n9(_news_run(tmp_path, NEWS_AFTER, NEWS_DETAIL_AFTER))
    assert "news-detail-1280／390" in summary


def test_n9_fails_on_the_news_pages_before_issue_732(tmp_path):
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.n9(_news_run(tmp_path, NEWS_BEFORE, NEWS_DETAIL_BEFORE))
    message = str(raised.value)
    for phrase in ("國內、國際財經新聞與官方公告", "提示版本", "核對規則"):
        assert f"`{phrase}`（news-390.txt" in message
    for phrase in ("原始資料識別碼", "事件識別碼", "候選標的不作為交易理由"):
        assert f"`{phrase}`（news-detail-1280.txt" in message


THEMES_BEFORE = (
    "族群\n說明\n"
    "產業與題材各自成榜，依相對報酬、廣度、量能、法人與催化劑五分項計分；只有五分項完整的族群稱為熱門族群。\n"
    "分數 0–100，依分數排名；「—」表示該項無資料。\n"
    "名稱後的兩個分項是五分項中最高與最低的一項。\n"
    "今日名單 N 檔是當日今日名單中屬於這個族群的檔數，沒有時不顯示。\n"
)
THEMES_AFTER = "族群\n說明\n分數 0–100，依分數排名；「—」表示該項無資料。\n#1\n半導體\n今日名單 2 檔\n"


def _themes_pages(page):
    return {"themes-1280": page, "themes-390": page, "themes-theme-1280": page}


def test_g10_passes_on_the_boards_after_issue_732(tmp_path):
    summary = page_checks.g10(FakeRun(tmp_path, {}, _themes_pages(THEMES_AFTER)))
    assert "themes-1280／390" in summary


def test_g10_fails_on_the_boards_before_issue_732(tmp_path):
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.g10(FakeRun(tmp_path, {}, _themes_pages(THEMES_BEFORE)))
    message = str(raised.value)
    for phrase in ("各自成榜", "名稱後的兩個分項", "檔是當日今日名單中"):
        assert f"`{phrase}`（themes-theme-1280.txt" in message


STOCKS_BEFORE = (
    "個股\n說明\n"
    "市場標的目錄：股票、ETF 與新上市標的分開標示；行動與缺資料優先級只來自已驗證官方快照。\n"
    "單位：價格為各標的報價幣別的元，指數為點。\n"
)
STOCKS_AFTER = "個股\n說明\n單位：價格為各標的報價幣別的元，指數為點。\n"


def test_s17_passes_on_the_directory_after_issue_732(tmp_path):
    pages = {"stocks-1280": STOCKS_AFTER, "stocks-390": STOCKS_AFTER}
    assert "stocks-1280／390" in page_checks.s17(FakeRun(tmp_path, {}, pages), None)


def test_s17_fails_on_the_directory_before_issue_732(tmp_path):
    pages = {"stocks-1280": STOCKS_AFTER, "stocks-390": STOCKS_BEFORE}
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.s17(FakeRun(tmp_path, {}, pages), None)
    message = str(raised.value)
    assert "stocks-390：`市場標的目錄`" in message
    assert "`缺資料優先級只來自`（stocks-390.txt" in message
    assert "stocks-1280" not in message


WATCH_BEFORE = (
    "我的追蹤\n說明\n"
    "把有興趣的候選加入追蹤，系統每天收盤後依日線模擬它的進場與出場（不是實際成交）。\n"
    "自選標的一律顯示；隱藏不刪資料，切換上方篩選即可看到。\n"
    "我的庫存\n持倉風險列在行動列表最上方\n"
    "未核實行情的本地記錄與試算，可展開每筆庫存核對。\n"
    "核對庫存原股數、本地行情與試算\n來源稽核原股數 2,000 股\n"
    "本地記錄；來源／日期待核實。記錄日期不表示交易日或原件證據已核實。\n"
    "記錄資料時間 2026-10-16 06:00:00.000000 · 記錄收集時間 2026-10-16 09:30:00.000000\n"
    "本地試算，行情來源／日期尚未核實。停牌、行情整體一致性與可交易用途尚未核對。\n"
    "市值本地試算（股數 × 本地收盤，報價幣別元） 344,040\n"
    "未實現損益本地試算（市值 − 平均成本 × 股數，報價幣別元） +44,040\n"
    "追蹤計畫\n"
    "計畫價位來自建立當日的研究條件；成交與結果是依日線規則的模擬，不是實際成交，也不統計勝率。\n"
    "版本、來源與逐日明細\n"
    "來源 今日候選 · 策略版本 1 · 公式 institutional-flow/v2-shares-per-share-volume · 追蹤規則 plan_tracking_v2\n"
    "價格為當日原始日線（報價幣別元），觸發依計畫價位換算到當日價格基準判定；成交為模擬。\n"
)
WATCH_AFTER = (
    "我的追蹤\n我的庫存\n本地行情與試算\n記錄來源 twse · 記錄日期 2026-10-16\n"
    "市值本地試算（報價幣別元） 344,040\n追蹤計畫\n來源與逐日明細\n來源 今日候選\n"
)


def _watch_pages(page):
    return {"actions-1280": page, "actions-390": page, "actions-legacy-1280": page}


def test_a19_passes_on_the_watch_page_after_issue_732(tmp_path):
    summary = page_checks.a19(FakeRun(tmp_path, {}, _watch_pages(WATCH_AFTER)))
    assert "actions-1280／390" in summary and "actions-legacy-1280" in summary


def test_a19_fails_on_the_watch_page_before_issue_732(tmp_path):
    with pytest.raises(page_checks.Fail) as raised:
        page_checks.a19(FakeRun(tmp_path, {}, _watch_pages(WATCH_BEFORE)))
    message = str(raised.value)
    for phrase in (
        "把有興趣的候選加入追蹤",
        "自選標的一律顯示",
        "持倉風險列在",
        "可展開每筆庫存核對",
        "核對庫存原股數",
        "來源稽核原股數",
        "記錄日期不表示交易日",
        "記錄資料時間",
        "可交易用途尚未核對",
        "股數 × 本地收盤",
        "平均成本 × 股數",
        "計畫價位來自建立當日",
        "版本、來源與逐日明細",
        "institutional-flow/",
        "plan_tracking_v",
        "價格為當日原始日線",
    ):
        assert f"`{phrase}`（actions-390.txt" in message


# ---- review 6884044663: news text on a page is not the page's own copy ----
# Real headlines and summaries can carry plain phrases of REMOVED_COPY; the pages that show news are matched
# against NEWS_UI_COPY only, so these pass, while the news UI's own removed words still fail.
NEWS_TEXT = (
    "存股殖利率不是越高越好 法人：留意配息穩定度\n"
    "虛構新聞：台指期每月第三個週三結算，研究結論指出點一列的價差收斂。\n"
    "AI 摘要：決策時間拉長，各自成榜的族群輪動。\n"
)


def test_news_ui_copy_is_part_of_the_removed_copy():
    assert set(page_checks.NEWS_UI_COPY) <= set(page_checks.REMOVED_COPY)
    for phrase in ("越高越好", "每月第三個週三", "研究結論", "點一列", "決策時間"):
        assert phrase in page_checks.REMOVED_COPY
        assert phrase not in page_checks.NEWS_UI_COPY


def test_n9_passes_on_news_text_with_plain_removed_phrases(tmp_path):
    run = _news_run(tmp_path, NEWS_AFTER + NEWS_TEXT, NEWS_DETAIL_AFTER + NEWS_TEXT)
    assert "沒有 9 句新聞頁自己的已拿掉文字" in page_checks.n9(run)


def test_n9_still_fails_on_the_news_ui_s_own_words(tmp_path):
    run = _news_run(
        tmp_path,
        NEWS_AFTER + NEWS_TEXT,
        NEWS_DETAIL_AFTER + "模型 m · 提示版本 news_v4\n",
    )
    with pytest.raises(page_checks.Fail, match="news-detail-1280：`提示版本`"):
        page_checks.n9(run)


def test_g10_passes_on_related_news_titles_in_the_detail(tmp_path):
    pages = _themes_pages(THEMES_AFTER)
    detail = "族群成員\n相關新聞\n" + NEWS_TEXT
    pages.update({"theme-detail-1280": detail, "theme-detail-390": detail})

    def run_on(pages):
        run = FakeRun(tmp_path, {}, pages)
        run.T = lambda: ("t1", "半導體")  # the detail shot is /themes/<T>
        return run

    assert "theme-detail-1280／390" in page_checks.g10(run_on(pages))
    pages["theme-detail-390"] = detail + "題材表版本 themes_v1:2026.10.17\n"
    with pytest.raises(page_checks.Fail, match="theme-detail-390：`題材表版本`"):
        page_checks.g10(run_on(pages))


def test_s16_passes_on_news_text_in_the_news_tab(tmp_path):
    pages = _stock_pages({"stock-news-1280": "新聞與公告\n" + NEWS_TEXT})
    summary = page_checks.s16(
        FakeRun(tmp_path, {}, pages), page_checks.Stock("TWSE", "9101")
    )
    assert "新聞與公告分頁只比新聞頁自己的字" in summary
    # The same phrase outside the news tab is still the page's own copy.
    pages["stock-chips-1280"] = "決策時間：未記錄\n"
    with pytest.raises(page_checks.Fail, match="stock-chips-1280：`決策時間`"):
        page_checks.s16(FakeRun(tmp_path, {}, pages), page_checks.Stock("TWSE", "9101"))


# ---- review 6884343680: a candidate's AI note (llm_note) is model text, not the page's own copy ----
# The prompt itself writes 「score（0–100，越高越好…」 and feeds news, so the note may repeat plain phrases.
LLM_NOTE = {
    "status": "done",
    "selection": "總分 73，越高越好；突破 20 日高點且量比 1.6。",
    "levels": "進場 389.23 元，研究結論是守 369.77 元。\n目標 420.37 元。",
    "risks": "台指期每月第三個週三結算，波動可能放大。",
}
NOTE_PAGE = (
    "AI 進出點說明\n為何入選\n總分 73，越高越好；突破 20 日高點且量比 1.6。\n"
    "進場區、停損與目標\n進場 389.23 元，研究結論是守 369.77 元。\n目標 420.37 元。\n"
    "需留意的風險\n台指期每月第三個週三結算，波動可能放大。\n"
)


def test_t23_passes_on_ai_note_text_with_plain_removed_phrases(tmp_path):
    payloads = {"candidates": {"items": [{"llm_note": LLM_NOTE}]}}
    run = FakeRun(tmp_path, payloads, _today_pages(HEAD_AFTER_729 + NOTE_PAGE))
    assert "沒有 71 句" in page_checks.t23(run)


def test_t23_still_fails_when_the_page_itself_writes_the_phrase(tmp_path):
    payloads = {"candidates": {"items": [{"llm_note": LLM_NOTE}]}}
    page = HEAD_AFTER_729 + NOTE_PAGE + "分數 0–100，越高越好\n"
    with pytest.raises(
        page_checks.Fail, match="today-1280：`越高越好`（today-1280.txt 第 "
    ):
        page_checks.t23(FakeRun(tmp_path, payloads, _today_pages(page)))


def test_s16_passes_on_ai_note_text_in_the_research_tab(tmp_path):
    payloads = {"stocks/TWSE/9101": {"candidate": {"llm_note": LLM_NOTE}}}
    pages = _stock_pages({"stock-research-1280": "研究條件\n" + NOTE_PAGE})
    stock = page_checks.Stock("TWSE", "9101")
    assert "六個分頁" in page_checks.s16(FakeRun(tmp_path, payloads, pages), stock)
    pages["stock-research-1280"] += "分數與百分位 0–100，越高越好\n"
    with pytest.raises(page_checks.Fail, match="stock-research-1280：`越高越好`"):
        page_checks.s16(FakeRun(tmp_path, payloads, pages), stock)


# ---- A6 (Issue 729 review): the same-day branch checks the panel itself ----


def _a6_run(tmp_path, page):
    payloads = {
        "dashboard": {"as_of": "2026-10-16T17:30:00+08:00"},
        "actions/TWSE/9101": {"decision_summary": {"data_cutoff": "2026-10-16"}},
    }
    run = FakeRun(tmp_path, payloads, {"action-detail-1280": page})
    run._stock = page_checks.Stock("TWSE", "9101")
    return run


def test_a6_same_day_passes_with_the_time_line(tmp_path):
    page = "9101\n研究動作\n規則最早執行日：2026/10/19\n"
    assert "有 `規則最早執行日：…`" in page_checks.a6(_a6_run(tmp_path, page))


def test_a6_same_day_fails_when_the_panel_is_not_drawn(tmp_path):
    with pytest.raises(page_checks.Fail, match="缺 `規則最早執行日：` 開頭的行"):
        page_checks.a6(_a6_run(tmp_path, "9101\n研究動作\n"))


# ---- S5 (Issue 729 review): 價位語意 only for unverified semantics ----

VERIFIED_SEMANTICS = {"version": "signal-level-semantics/v1", "kind": "rule_reference"}


def test_level_semantics_line_follows_the_semantics():
    def text(page):
        return page_checks.Text("stock-research-1280.txt", page)

    verified = {"level_semantics": VERIFIED_SEMANTICS}
    assert "已驗證" in page_checks.level_semantics_line(text("研究動作\n"), verified)
    unverified = page_checks.level_semantics_line(
        text("研究動作\n價位語意：未驗證規則參考價\n"), {"level_semantics": None}
    )
    assert "未驗證規則參考價" in unverified
    # Before Issue 729 the verified line was written with its pointer.
    with pytest.raises(page_checks.Fail, match="不應有 `價位語意：` 行"):
        page_checks.level_semantics_line(
            text("價位語意：規則參考價 · 規則與官方資料詳見「資料來源」分頁。\n"),
            verified,
        )
    with pytest.raises(page_checks.Fail, match="預期恰一行"):
        page_checks.level_semantics_line(text("研究動作\n"), {"level_semantics": None})


# ---- T26: 主流族群前 20, the today page's second list (Issue 769) ----


def _mainstream(status="computed", items=None):
    groups = [
        {"id": "g2", "name": "示範 AI 伺服器", "rank": 2},
        {"id": "g1", "name": "半導體業", "rank": 1},
    ]
    if items is None:
        items = [
            {
                "rank": 1,
                "instrument": {
                    "exchange": "TWSE",
                    "symbol": "9101",
                    "name": "示範晶圓",
                },
                "groups": [{"name": "半導體業"}, {"name": "示範 AI 伺服器"}],
                "return_w": 0.31321,
                "excess_w": 0.23077,
                "today_list": {"rank": 1},
            },
            {
                "rank": 2,
                "instrument": {
                    "exchange": "TPEx",
                    "symbol": "9202",
                    "name": "示範板卡",
                },
                "groups": [{"name": "示範 AI 伺服器"}],
                "return_w": 0.1347,
                "excess_w": -0.0001,
                "today_list": None,
            },
        ]
    return {
        "status": status,
        "trading_date": "2026-10-16",
        "window": 240,
        "group_count": 5,
        "groups": groups if status == "computed" else [],
        "items": items if status == "computed" else [],
    }


T26_DEFINITION = (
    "近 240 個交易日相對加權指數最強的 2 個族群（上限 5 個）：半導體業、示範 AI 伺服器；"
    "族群內個股依 240 日漲幅取前 20"
)
T26_ROWS = (
    "#1 9101 示範晶圓 上市 · 半導體業、示範 AI 伺服器\n近 240 日 +31.32%（較加權 +23.08%）\n"
    "今日名單 #1\n收盤（元）\n360.00\n+1.20%\n"
    "#2 9202 示範板卡 上櫃 · 示範 AI 伺服器\n近 240 日 +13.47%（較加權 -0.01%）\n"
    "收盤（元）\n50.00\n-0.40%\n"
)
T26_CARD = "9101 示範晶圓\n日K\n週K\n最近 130 根日線\n"
T26_PAGE = (
    "規則名單\n資料 2026/10/16\n今日名單\n主流族群前 20\n"
    "主流族群前 20\n2 檔\n"
    + T26_DEFINITION
    + "\n"
    + T26_ROWS
    + T26_CARD
    + "熱門族群\n#1\n"
)
T26_ROW_METRICS = [
    {
        "rank": None,
        "numsScrollWidth": 80,
        "numsClientWidth": 80,
        "covered": [],
        "clipped": [],
    }
] * 2


def _t26_run(
    tmp_path,
    page=T26_PAGE,
    payload=None,
    rows=None,
    day="2026-10-16T17:30:00+08:00",
    today_day="2026-10-16",
):
    metas = {
        "today-mainstream": {
            1280: {"width": 1280, "ready": True},
            390: {
                "width": 390,
                "ready": True,
                "candidateRows": T26_ROW_METRICS if rows is None else rows,
            },
        }
    }
    payloads = {
        "mainstream": _mainstream() if payload is None else payload,
        "dashboard": {"as_of": day},
        "candidates": {"trading_date": today_day},
    }
    return FakeRun(tmp_path, payloads, {"today-mainstream-1280": page}, metas=metas)


def test_t26_passes_on_the_lines_mainstream_json_gives(tmp_path):
    assert page_checks.t26(_t26_run(tmp_path)).startswith(
        "`主流族群前 20` 與頁面同日 2026/10/16，不另標、`2 檔`、定義行；2 列"
    )


def test_t26_signed_percent_mirrors_the_frontend():
    assert [
        page_checks.signed_percent(v) for v in (0.45671, -0.0086, -0.00004, 0, None)
    ] == [
        "+45.67%",
        "-0.86%",
        "0.00%",
        "0.00%",
        "—",
    ]


def test_t26_a_list_of_another_day_shows_its_date(tmp_path):
    page = T26_PAGE.replace(
        "主流族群前 20\n2 檔\n", "主流族群前 20\n資料 2026/10/16\n2 檔\n"
    )
    assert "資料 2026/10/16" in page_checks.t26(
        _t26_run(tmp_path, page, day="2026-10-19T17:30:00+08:00")
    )


@pytest.mark.parametrize(
    ("page", "message"),
    [
        # The today list's rows on the second list: an entry sentence, RR and the total.
        (
            T26_PAGE.replace(
                "收盤（元）\n360.00",
                "突破型\n收盤（元）\n360.00\nRR\n1.60 倍\n總分（0–100）\n72",
            ),
            "點位用詞",
        ),
        (T26_PAGE.replace("最近 130 根日線", "規則價位線：三條虛線"), "規則價位線"),
        (T26_PAGE.replace("今日名單 #1\n", ""), "第 1 列是"),
        (T26_PAGE.replace("（較加權 -0.01%）", "（較加權 -0.00%）"), "第 2 列是"),
        (
            T26_PAGE.replace(
                "半導體業、示範 AI 伺服器；", "示範 AI 伺服器、半導體業；"
            ),
            "定義行是",
        ),
        (T26_PAGE.replace("近 240 日 +31.32%", "近 120 日 +31.32%"), "第 1 列是"),
        (T26_PAGE.replace("2 檔\n", "20 檔\n"), "預期 `2 檔`"),
        (
            T26_PAGE.replace("主流族群前 20\n主流族群前 20\n", "主流族群前 20\n"),
            "缺標題",
        ),
    ],
)
def test_t26_fails(tmp_path, page, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t26(_t26_run(tmp_path, page))


def test_t26_fails_on_a_clipped_phone_row(tmp_path):
    rows = [dict(T26_ROW_METRICS[0]), {**T26_ROW_METRICS[0], "clipped": ["dd 50.00"]}]
    with pytest.raises(page_checks.Fail, match="#2 超出列邊被切：dd 50.00"):
        page_checks.t26(_t26_run(tmp_path, rows=rows))
    with pytest.raises(page_checks.Fail, match="390 量到 1 列"):
        page_checks.t26(_t26_run(tmp_path, rows=T26_ROW_METRICS[:1]))


@pytest.mark.parametrize(
    ("status", "line"), [("missing", "尚無主流族群名單"), ("zero", "當日沒有主流族群")]
)
def test_t26_empty_states(tmp_path, status, line):
    page = "今日名單\n主流族群前 20\n主流族群前 20\n" + line + "\n熱門族群\n"
    run = _t26_run(tmp_path, page, payload=_mainstream(status))
    assert page_checks.t26(run) == f"{status}：顯示 `{line}`，沒有名次列"
    with pytest.raises(page_checks.Fail, match=f"缺 `{line}`"):
        page_checks.t26(
            _t26_run(tmp_path, page.replace(line, "x"), payload=_mainstream(status))
        )


def test_t26_marks_of_another_days_today_list_carry_the_date(tmp_path):
    # Review 6893655832: the page's today list is of 2026-10-19, the mainstream list of
    # 2026-10-16, so 「今日名單 #1」 is plain text with the mainstream date.
    dated = T26_PAGE.replace("今日名單 #1\n", "2026/10/16 今日名單 #1\n")
    assert page_checks.t26(_t26_run(tmp_path, dated, today_day="2026-10-19")).endswith(
        "`今日名單 #n` 1 行 = mainstream.json；沒有點位用詞與規則價位線；390 收盤欄不被切"
    )
    with pytest.raises(page_checks.Fail, match="第 1 列是"):
        page_checks.t26(_t26_run(tmp_path, today_day="2026-10-19"))
    with pytest.raises(page_checks.Fail, match="第 1 列是"):
        page_checks.t26(_t26_run(tmp_path, dated))


# ---- T27: 接近年高前 20, the today page's third list (Issue 882) ----


def _h2(status="computed", items=None):
    if items is None:
        items = [
            {
                "rank": 1,
                "instrument": {
                    "exchange": "TWSE",
                    "symbol": "9101",
                    "name": "示範晶圓",
                },
                "high_gap_240": 0.0,
                "today_list": {"rank": 1},
            },
            {
                "rank": 2,
                "instrument": {
                    "exchange": "TPEx",
                    "symbol": "9202",
                    "name": "示範板卡",
                },
                "high_gap_240": -0.032144,
                "today_list": None,
            },
            {
                "rank": 3,
                "instrument": {
                    "exchange": "TPEx",
                    "symbol": "9204",
                    "name": "示範新上櫃",
                },
                "high_gap_240": None,
                "today_list": None,
            },
        ]
    return {
        "status": status,
        "trading_date": "2026-10-16",
        "window": 240,
        "universe_count": 1586 if status == "computed" else None,
        "items": items if status == "computed" else [],
    }


T27_DEFINITION = (
    "收盤最接近一年高點（近 240 個交易日最高價，價格還原除權息）的 20 檔；"
    "母體 1,586 檔，20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期"
)
T27_ROWS = (
    "#1 9101 示範晶圓 上市\n距一年高點 0.00%\n今日名單 #1\n收盤（元）\n360.00\n+1.20%\n"
    "#2 9202 示範板卡 上櫃\n距一年高點 -3.21%\n收盤（元）\n50.00\n-0.40%\n"
    "#3 9204 示範新上櫃 上櫃\n距一年高點 —\n收盤（元）\n20.00\n+0.50%\n"
)
T27_PAGE = (
    "規則名單\n資料 2026/10/16\n今日名單\n主流族群前 20\n接近年高前 20\n"
    "接近年高前 20\n3 檔\n"
    + T27_DEFINITION
    + "\n"
    + T27_ROWS
    + T26_CARD
    + "熱門族群\n#1\n"
)


def _t27_run(tmp_path, page=T27_PAGE, payload=None, rows=None, today_day="2026-10-16"):
    metas = {
        "today-h2": {
            1280: {"width": 1280, "ready": True},
            390: {
                "width": 390,
                "ready": True,
                "candidateRows": [T26_ROW_METRICS[0]] * 3 if rows is None else rows,
            },
        }
    }
    payloads = {
        "strategy-lists/h2": _h2() if payload is None else payload,
        "dashboard": {"as_of": "2026-10-16T17:30:00+08:00"},
        "candidates": {"trading_date": today_day},
    }
    return FakeRun(tmp_path, payloads, {"today-h2-1280": page}, metas=metas)


def test_t27_passes_on_the_lines_h2_json_gives(tmp_path):
    assert page_checks.t27(_t27_run(tmp_path)) == (
        "`接近年高前 20` 與頁面同日 2026/10/16，不另標、`3 檔`、定義行；3 列的名次、"
        "距一年高點與 `今日名單 #n` 1 行 = h2.json；沒有點位、研究用詞與規則價位線；390 收盤欄不被切"
    )


def test_t27_mirrors_the_frontend_definition():
    # h2.ts h2Definition: the universe is left out when the API has none.
    assert page_checks.h2_definition({"window": 240, "universe_count": None}) == (
        "收盤最接近一年高點（近 240 個交易日最高價，價格還原除權息）的 20 檔；"
        "20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期"
    )


@pytest.mark.parametrize(
    ("page", "message"),
    [
        # A research word or a price level on the list.
        (
            T27_PAGE.replace("收盤（元）\n360.00", "持有 60 日\n收盤（元）\n360.00"),
            "持有",
        ),
        (
            T27_PAGE.replace("收盤（元）\n50.00", "回測 t 值 3.1\n收盤（元）\n50.00"),
            "回測",
        ),
        (
            T27_PAGE.replace("收盤（元）\n360.00", "停損 300\n收盤（元）\n360.00"),
            "停損",
        ),
        (T27_PAGE.replace("最近 130 根日線", "規則價位線：三條虛線"), "規則價位線"),
        # A group part on the title, a coloured or rounded distance, a missing value as 0.
        (
            T27_PAGE.replace(
                "#1 9101 示範晶圓 上市\n", "#1 9101 示範晶圓 上市 · 半導體業\n"
            ),
            "第 1 列是",
        ),
        (T27_PAGE.replace("距一年高點 -3.21%", "距一年高點 -3.2%"), "第 2 列是"),
        (T27_PAGE.replace("距一年高點 —", "距一年高點 0.00%"), "第 3 列是"),
        (T27_PAGE.replace("今日名單 #1\n", ""), "第 1 列是"),
        (T27_PAGE.replace("母體 1,586 檔", "母體 1586 檔"), "定義行是"),
        (T27_PAGE.replace("入選後 60 個交易日", "入選後 20 個交易日"), "定義行是"),
        (T27_PAGE.replace("3 檔\n", "20 檔\n"), "預期 `3 檔`"),
        (
            T27_PAGE.replace("接近年高前 20\n接近年高前 20\n", "接近年高前 20\n"),
            "缺標題",
        ),
    ],
)
def test_t27_fails(tmp_path, page, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t27(_t27_run(tmp_path, page))


def test_t27_fails_on_a_clipped_phone_row(tmp_path):
    rows = [T26_ROW_METRICS[0]] * 2 + [{**T26_ROW_METRICS[0], "clipped": ["dd 20.00"]}]
    with pytest.raises(page_checks.Fail, match="#3 超出列邊被切：dd 20.00"):
        page_checks.t27(_t27_run(tmp_path, rows=rows))


@pytest.mark.parametrize(
    ("status", "line"),
    [("missing", "尚無接近年高名單"), ("zero", "當日沒有股票進入母體")],
)
def test_t27_empty_states(tmp_path, status, line):
    page = (
        "今日名單\n主流族群前 20\n接近年高前 20\n接近年高前 20\n"
        + line
        + "\n熱門族群\n"
    )
    run = _t27_run(tmp_path, page, payload=_h2(status))
    assert page_checks.t27(run) == f"{status}：顯示 `{line}`，沒有名次列"
    with pytest.raises(page_checks.Fail, match=f"缺 `{line}`"):
        page_checks.t27(
            _t27_run(tmp_path, page.replace(line, "x"), payload=_h2(status))
        )


def test_t27_marks_of_another_days_today_list_carry_the_date(tmp_path):
    dated = T27_PAGE.replace("今日名單 #1\n", "2026/10/16 今日名單 #1\n")
    assert "`今日名單 #n` 1 行" in page_checks.t27(
        _t27_run(tmp_path, dated, today_day="2026-10-19")
    )
    with pytest.raises(page_checks.Fail, match="第 1 列是"):
        page_checks.t27(_t27_run(tmp_path, today_day="2026-10-19"))


# ---- T28: 盈餘殖利率前 20, the today page's fourth list (#1019) ----


def _x4(status="computed", items=None, zero_reason=None):
    if items is None:
        items = [
            {
                "rank": 1,
                "instrument": {
                    "exchange": "TWSE",
                    "symbol": "9101",
                    "name": "示範晶圓",
                },
                "eps_yield_raw": 0.123449,
                "revenue_yoy": 0.251,
                "revenue_month": "2026-10",
                "quarter_eps": {
                    "quarter": "2026Q3",
                    "period_end": "2026-09-30",
                    "eps": 3.21,
                    "year_before_eps": 2.1,
                },
                "today_list": {"rank": 1},
            },
            {
                "rank": 2,
                "instrument": {
                    "exchange": "TPEx",
                    "symbol": "9202",
                    "name": "示範板卡",
                },
                "eps_yield_raw": 0.0805,
                "revenue_yoy": 0.0312,
                "revenue_month": "2026-09",
                "quarter_eps": {
                    "quarter": "2026Q3",
                    "period_end": "2026-09-30",
                    "eps": 1.06,
                    "year_before_eps": -0.5,
                },
                "today_list": None,
            },
        ]
    return {
        "status": status,
        "zero_reason": zero_reason,
        "trading_date": "2026-10-16",
        "list_size": 20,
        "universe_count": None if status == "missing" else 1586,
        "items": items if status == "computed" else [],
    }


T28_DEFINITION = (
    "月營收年增與單季 EPS 年增都為正的股票中，盈餘殖利率（最新一季 EPS × 4 ÷ 收盤）最高的 20 檔（通過的不到 20 檔時只放那幾檔）；"
    "母體 1,586 檔，20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期"
)
T28_ROWS = (
    "#1 9101 示範晶圓 上市\n"
    "盈餘殖利率 12.34% · 營收年增（10 月）+25.10% · 2026Q3 EPS 3.21（去年同季 2.10）\n"
    "今日名單 #1\n收盤（元）\n360.00\n+1.20%\n"
    "#2 9202 示範板卡 上櫃\n"
    "盈餘殖利率 8.05% · 營收年增（9 月）+3.12% · 2026Q3 EPS 1.06（去年同季 -0.50）\n"
    "收盤（元）\n50.00\n-0.40%\n"
)
T28_TABS = "規則名單\n資料 2026/10/16\n今日名單\n主流族群前 20\n接近年高前 20\n盈餘殖利率前 20\n"
T28_PAGE = (
    T28_TABS
    + "盈餘殖利率前 20\n2 檔\n前瞻觀察（未通過驗證）\n"
    + T28_DEFINITION
    + "\n"
    + T28_ROWS
    + T26_CARD
    + "熱門族群\n#1\n"
)


def _t28_run(tmp_path, page=T28_PAGE, payload=None, rows=None, today_day="2026-10-16"):
    metas = {
        "today-x4": {
            1280: {"width": 1280, "ready": True},
            390: {
                "width": 390,
                "ready": True,
                "candidateRows": [T26_ROW_METRICS[0]] * 2 if rows is None else rows,
            },
        }
    }
    payloads = {
        "strategy-lists/x4": _x4() if payload is None else payload,
        "dashboard": {"as_of": "2026-10-16T17:30:00+08:00"},
        "candidates": {"trading_date": today_day},
    }
    return FakeRun(tmp_path, payloads, {"today-x4-1280": page}, metas=metas)


def test_t28_passes_on_the_lines_x4_json_gives(tmp_path):
    assert page_checks.t28(_t28_run(tmp_path)) == (
        "`盈餘殖利率前 20` 與頁面同日 2026/10/16，不另標、`2 檔`、`前瞻觀察（未通過驗證）`、定義行；"
        "2 列的名次、盈餘殖利率、營收年增與 EPS、`今日名單 #n` 1 行 = x4.json；"
        "沒有點位、研究用詞與規則價位線；390 收盤欄不被切"
    )


def test_t28_mirrors_the_frontend_helpers():
    # x4.ts x4Definition without a universe; x4LineText with every value missing.
    assert page_checks.x4_definition({"list_size": 20, "universe_count": None}) == (
        "月營收年增與單季 EPS 年增都為正的股票中，盈餘殖利率（最新一季 EPS × 4 ÷ 收盤）最高的 20 檔（通過的不到 20 檔時只放那幾檔）；"
        "20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期"
    )
    assert page_checks.x4_figures({}) == "盈餘殖利率 — · 營收年增 — · EPS —"
    assert page_checks.x4_number(-0.004) == "0.00"


@pytest.mark.parametrize(
    ("page", "message"),
    [
        # The badge missing, moved before the count, or a research word besides it.
        (T28_PAGE.replace("前瞻觀察（未通過驗證）\n", ""), "標題列沒有"),
        (
            T28_PAGE.replace(
                "2 檔\n前瞻觀察（未通過驗證）\n", "前瞻觀察（未通過驗證）\n2 檔\n"
            ),
            "預期 `2 檔`",
        ),
        (
            T28_PAGE.replace(
                "收盤（元）\n360.00", "X4 回測 t 值 3.1\n收盤（元）\n360.00"
            ),
            "X4",
        ),
        (
            T28_PAGE.replace("收盤（元）\n50.00", "已通過驗證\n收盤（元）\n50.00"),
            "驗證",
        ),
        (
            T28_PAGE.replace("收盤（元）\n360.00", "停損 300\n收盤（元）\n360.00"),
            "停損",
        ),
        (T28_PAGE.replace("最近 130 根日線", "規則價位線：三條虛線"), "規則價位線"),
        # A figure rounded, signed or missing its month or quarter.
        (T28_PAGE.replace("盈餘殖利率 12.34%", "盈餘殖利率 +12.34%"), "第 1 列是"),
        (T28_PAGE.replace("營收年增（9 月）", "營收年增"), "第 2 列是"),
        (T28_PAGE.replace("（去年同季 -0.50）", "（去年同季 -0.5）"), "第 2 列是"),
        (T28_PAGE.replace("今日名單 #1\n", ""), "第 1 列是"),
        (T28_PAGE.replace("母體 1,586 檔", "母體 1586 檔"), "定義行是"),
        (T28_PAGE.replace("2 檔\n", "20 檔\n"), "預期 `2 檔`"),
    ],
)
def test_t28_fails(tmp_path, page, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t28(_t28_run(tmp_path, page))


def test_t28_zero_without_a_reason_reads_the_universe(tmp_path):
    # x4.ts x4State: no zero_reason and members in the universe is none_passed.
    line = "當日沒有月營收年增與 EPS 年增都為正的股票"
    page = (
        T28_TABS + "盈餘殖利率前 20\n前瞻觀察（未通過驗證）\n" + line + "\n熱門族群\n"
    )
    payload = _x4("zero")
    assert payload["zero_reason"] is None and payload["universe_count"] == 1586
    assert page_checks.t28(_t28_run(tmp_path, page, payload=payload)) == (
        f"zero：顯示 `{line}`，沒有名次列"
    )


@pytest.mark.parametrize(
    ("status", "reason", "line"),
    [
        ("missing", None, "尚無盈餘殖利率名單"),
        ("zero", "universe_empty", "當日沒有股票進入母體"),
        ("zero", "none_passed", "當日沒有月營收年增與 EPS 年增都為正的股票"),
    ],
)
def test_t28_empty_states(tmp_path, status, reason, line):
    page = (
        T28_TABS + "盈餘殖利率前 20\n前瞻觀察（未通過驗證）\n" + line + "\n熱門族群\n"
    )
    payload = _x4(status, zero_reason=reason)
    assert page_checks.t28(_t28_run(tmp_path, page, payload=payload)) == (
        f"{status}：顯示 `{line}`，沒有名次列"
    )
    with pytest.raises(page_checks.Fail, match=f"缺 `{line}`"):
        page_checks.t28(_t28_run(tmp_path, page.replace(line, "x"), payload=payload))
    with pytest.raises(page_checks.Fail, match="標題列沒有"):
        page_checks.t28(
            _t28_run(
                tmp_path, page.replace("前瞻觀察（未通過驗證）\n", ""), payload=payload
            )
        )


# ---- T29: 近 60 日入選過 (#1021) ----


def _recent(days=3, since="2026-10-14"):
    def row(symbol, name, exchange, count, first, last, rank):
        return {
            "instrument": {"exchange": exchange, "symbol": symbol, "name": name},
            "count": count,
            "first_date": first,
            "last_date": last,
            "today_rank": rank,
        }

    return {
        "sessions": 60,
        "days": days,
        "since": since,
        # Out of order: the page sorts them (recentPickRows).
        "items": [
            row("9206", "示範轉市", "TPEx", 2, "2026-10-14", "2026-10-15", None),
            row("9101", "示範晶圓", "TWSE", 3, "2026-10-14", "2026-10-16", 1),
            row("9202", "示範板卡", "TPEx", 2, "2026-10-15", "2026-10-16", 2),
        ],
    }


T29_ROWS = (
    "9101 示範晶圓 上市\n入選 3 次 · 首次 10/14 · 最近 10/16\n"
    "9202 示範板卡 上櫃\n入選 2 次 · 首次 10/15 · 最近 10/16\n"
    "9206 示範轉市 上櫃\n入選 2 次 · 首次 10/14 · 最近 10/15\n今日未入選\n"
)


def _t29_page(title, head, rows=T29_ROWS, window="近 3 個交易日（名單從 10/14 起）"):
    return (
        f"今日名單\n主流族群前 20\n接近年高前 20\n盈餘殖利率前 20\n{title}\n{head}"
        f"當天\n近 60 日入選過 3 檔\n{window}\n{rows}熱門族群\n#1\n"
    )


def _t29_run(tmp_path, h2_page=None, x4_page=None, recent=None):
    payloads = {
        "strategy-lists/h2": {**_h2(), "recent_picks": recent or _recent()},
        "strategy-lists/x4": {**_x4(), "recent_picks": recent or _recent()},
    }
    pages = {
        "today-h2-recent-1280": h2_page or _t29_page("接近年高前 20", "3 檔\n"),
        "today-x4-recent-1280": x4_page
        or _t29_page("盈餘殖利率前 20", "2 檔\n前瞻觀察（未通過驗證）\n"),
    }
    return FakeRun(tmp_path, payloads, pages)


def test_t29_passes_on_the_lines_recent_picks_gives(tmp_path):
    assert page_checks.t29(_t29_run(tmp_path)) == (
        "today-h2-recent：`近 60 日入選過 3 檔`、`近 3 個交易日（名單從 10/14 起）`、"
        "3 列入選次數與日期 = h2.json、`今日未入選` 1 行；"
        "today-x4-recent：`近 60 日入選過 3 檔`、`近 3 個交易日（名單從 10/14 起）`、"
        "3 列入選次數與日期 = x4.json、`今日未入選` 1 行"
    )


def test_t29_mirrors_the_frontend_copy():
    assert (
        page_checks.recent_window_text({"sessions": 60, "days": 60, "since": "x"})
        == "近 60 個交易日"
    )
    assert [
        r["instrument"]["symbol"] for r in page_checks.recent_order(_recent()["items"])
    ] == [
        "9101",
        "9202",
        "9206",
    ]


@pytest.mark.parametrize(
    ("h2_page", "message"),
    [
        # The rows in the API's order, not the page's.
        (
            _t29_page(
                "接近年高前 20",
                "3 檔\n",
                rows=T29_ROWS.split("9202")[0]
                + "9206 示範轉市 上櫃\n入選 2 次 · 首次 10/14 · 最近 10/15\n今日未入選\n"
                + "9202 示範板卡 上櫃\n入選 2 次 · 首次 10/15 · 最近 10/16\n",
            ),
            "列是",
        ),
        # 「今日未入選」 missing, a 60 the lists do not have, a position word, a rank.
        (
            _t29_page(
                "接近年高前 20", "3 檔\n", rows=T29_ROWS.replace("今日未入選\n", "")
            ),
            "今日未入選",
        ),
        (
            _t29_page("接近年高前 20", "3 檔\n", window="近 60 個交易日"),
            "缺 `近 3 個交易日",
        ),
        (
            _t29_page("接近年高前 20", "3 檔\n", rows=T29_ROWS + "持有中\n"),
            "持有",
        ),
        (
            _t29_page(
                "接近年高前 20", "3 檔\n", rows="#1 9101 示範晶圓 上市\n" + T29_ROWS
            ),
            "名次列",
        ),
        (
            _t29_page("接近年高前 20", "3 檔\n").replace(
                "近 60 日入選過 3 檔", "近 60 日入選過"
            ),
            "選中的膠囊",
        ),
    ],
)
def test_t29_fails(tmp_path, h2_page, message):
    with pytest.raises(page_checks.Fail, match=message):
        page_checks.t29(_t29_run(tmp_path, h2_page=h2_page))


def test_t29_without_a_list_in_the_window(tmp_path):
    page = "今日名單\n接近年高前 20\n接近年高前 20\n3 檔\n熱門族群\n"
    run = _t29_run(
        tmp_path,
        h2_page=page,
        x4_page=page.replace("接近年高前 20", "盈餘殖利率前 20"),
        recent={"sessions": 60, "days": 0, "since": None, "items": []},
    )
    assert "沒有近 60 日的名單" in page_checks.t29(run)


# ---- T30: AI 名單 (#1146; two lists, #1232) ----

AI_LEVELS = {
    "entry": {"type": "breakout", "low": 21.1, "high": 21.3},
    "stop": 20.05,
    "target_1": 22.78,
    "target_2": None,
    "risk_reward": 1.6,
    "valid_sessions": 5,
    "valid_until": "2099-12-31",
}


OVERLAP_SUMMARY = "同族群 1 組，曝險重疊"
# #1508: 20,000 of 21.30 − 20.05 (1,250 a lot) is 16 lots; the row at the block's end, opened.
SIZING = {
    "per_trade_risk": 20000,
    "text": "每筆風險額度 20,000 元，依 AI 價位換算張數",
    "basis_text": "張數＝每筆風險額度 ÷（進場上緣 − 停損）÷ 1,000 股",
}
LOTS = "依每筆風險額度換算 16 張（每張風險 1,250 元）"
RISK_ROW = f"{SIZING['text']}\n每筆風險額度（元）\n儲存\n清除\n{SIZING['basis_text']}\n"
OVERLAP = (
    "同族群：示範產業（產業）#1、#2。"
    "同族群的股票常一起漲跌，曝險重疊，不是各自獨立的機會"
)


def _ai_list(**change):
    """The hold list (/ai-list?kind=hold): 9100 is the short list's #1 too."""

    data = {
        "status": "done",
        "kind": "hold",
        "horizon_text": None,
        "session_date": "2026-10-16",
        "is_today": False,
        "finished_at": "2026-10-16T00:22:00+00:00",
        "llm_model": "claude-sonnet-5-5",
        "prompt_version": "ai_list_v1",
        "failure": {
            "session_date": "2026-10-19",
            "text": "10/19 的 AI 持有名單沒有產出：呼叫逾時",
        },
        # #1504: 9100 and 9204 in the same industry.
        "group_overlap": {"text": OVERLAP, "summary": OVERLAP_SUMMARY},
        "sizing": SIZING,
        "picks": [
            {
                "rank": 1,
                "symbol": "9100",
                "name": "示範一",
                "method_text": "突破 · 技術面＞消息 · 把握中",
                "levels": AI_LEVELS,
                "levels_text": None,
                "expired_text": None,
                "corporate_action_text": "名單日後有除權息，價位以 10/15 收盤為基準，今天的漲跌停與參考價可能不同",
                "also_in": {"kind": "short", "rank": 1, "text": "也在短線 #1"},
                "sizing": {"lots": 16, "text": LOTS},
            },
            {
                "rank": 2,
                "symbol": "9204",
                "name": "示範生技",
                "method_text": "題材發酵 · 族群 · 把握低",
                "levels": None,
                "levels_text": "價位未通過核對，未顯示",
                "expired_text": None,
                "corporate_action_text": None,
                "also_in": None,
                "sizing": None,
            },
        ],
    }
    return {**data, **change}


def _ai_short(**change):
    """The short list (/ai-list?kind=short): its own list of T, no failure."""

    data = {
        "status": "done",
        "kind": "short",
        "horizon_text": "短線到期 10/22",
        "session_date": "2026-10-16",
        "is_today": False,
        "finished_at": "2026-10-16T00:23:00+00:00",
        "llm_model": "claude-sonnet-5-5",
        "prompt_version": "ai_short_v1",
        "failure": None,
        "group_overlap": {"text": None, "summary": None},
        "sizing": SIZING,
        "picks": [
            {
                "rank": 1,
                "symbol": "9100",
                "name": "示範一",
                "method_text": "題材發酵 · 族群 · 把握中",
                "levels": AI_LEVELS,
                "levels_text": None,
                "expired_text": None,
                "corporate_action_text": None,
                "also_in": {"kind": "hold", "rank": 1, "text": "也在持有 #1"},
                # #1234: the short list's picks can be tracked too.
                "open_plan_id": 7,
                "sizing": {"lots": 16, "text": LOTS},
            },
        ],
    }
    return {**data, **change}


SHORT_NOTE = "短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示"
SHORT_BLOCK = (
    "AI 短線名單\n2026/10/16 開盤前產出（08:23）\n10/16 的名單\nAI 推論，未經驗證\n短線\n持有\n"
    f"{SHORT_NOTE}\n"
    "模型 claude-sonnet-5-5 · 提示 ai_short_v1 · AI 推論，未經驗證\n"
    "1 9100 示範一 題材發酵 · 族群 · 把握中 也在持有 #1 短線到期 10/22\n"
    "進場 站上 21.10（不追價 21.30）｜停損 20.05｜目標一 22.78｜RR 1.60 倍｜有效至 12/31\n"
    f"根據題材升溫，推論短線發酵\n已在追蹤\n{LOTS}\n{RISK_ROW}"
    "規則名單（背景計算，對答案用的基準） 2 檔\n"
)
AI_BLOCK = (
    "AI 持有名單\n2026/10/16 開盤前產出（08:22）\n10/16 的名單\nAI 推論，未經驗證\n短線\n持有\n"
    "10/19 的 AI 持有名單沒有產出：呼叫逾時\n"
    "模型 claude-sonnet-5-5 · 提示 ai_list_v1 · AI 推論，未經驗證\n"
    "大盤 偏多（把握中） · 依據：美股\n根據美股，推論偏多\n"
    f"{OVERLAP_SUMMARY}\n{OVERLAP}\n"
    "1 9100 示範一 突破 · 技術面＞消息 · 把握中 也在短線 #1\n"
    "進場 站上 21.10（不追價 21.30）｜停損 20.05｜目標一 22.78｜RR 1.60 倍｜有效至 12/31\n"
    "名單日後有除權息，價位以 10/15 收盤為基準，今天的漲跌停與參考價可能不同\n"
    f"根據收盤創新高，推論突破\n加入追蹤\n{LOTS}\n"
    "2 9204 示範生技 題材發酵 · 族群 · 把握低\n價位未通過核對，未顯示\n根據族群轉強，推論題材發酵\n"
    f"{RISK_ROW}"
    "規則名單（背景計算，對答案用的基準） 2 檔\n"
)


def _t30_run(tmp_path, block=AI_BLOCK, data=None, short_block=SHORT_BLOCK, short=None):
    """The short tab is the page (`today`), the hold tab `today-ai-hold` (#1232)."""

    def page(ai_block):
        return TODAY_CANDIDATES.replace(
            "規則名單\n資料", ai_block + "規則名單\n資料", 1
        )

    return FakeRun(
        tmp_path,
        {
            "candidates": _candidates(),
            "ai-list?kind=hold": data or _ai_list(),
            "ai-list?kind=short": short or _ai_short(),
        },
        {"today-1280": page(short_block), "today-ai-hold-1280": page(block)},
        {"candidate_run_latest_trading_date": "2026-10-16"},
    )


def test_t30_passes_and_t8_leaves_the_blocks_badge_out(tmp_path):
    run = _t30_run(tmp_path)
    result = page_checks.t30(run)
    short, hold = result.split("；hold：")
    assert short.startswith("short：`2026/10/16 開盤前產出（08:23）`")
    assert "1 檔依名次（1 檔有價位" in short and "失敗句" not in short
    # #1234: both tabs have the tracking buttons.
    assert "`加入追蹤` 0、`已在追蹤` 1" in short
    assert "`加入追蹤` 1、`已在追蹤` 0" in hold
    assert "`AI 推論，未經驗證` 1 行" in hold and "badge `10/16 的名單`" in hold
    # #1504: the hold list's 同族群 line; the short list has none.
    assert "同族群 1 行" in hold and "沒有同族群" in short
    assert (
        "2 檔依名次（1 檔有價位、1 檔寫原因；除權息警示 1 檔；`加入追蹤` 1、`已在追蹤` 0；"
        "張數 1 檔）；`每筆風險額度 20,000 元，依 AI 價位換算張數`" in result
    )
    # T8 still counts one badge per candidate note: the block's is T30's.
    assert "`AI 推論` 2 行" in page_checks.t8(run)
    # The list's rank rows are not counted again (T7).
    assert "名次列 2" in page_checks.t7(run)


@pytest.mark.parametrize(
    ("block", "message"),
    [
        (
            AI_BLOCK.replace("AI 推論，未經驗證\n短線", "短線", 1),
            "`AI 推論，未經驗證` 0 行",
        ),
        (AI_BLOCK.replace("10/16 的名單\n", "", 1), "缺 badge `10/16 的名單`"),
        (AI_BLOCK.replace("10/19 的 AI 持有名單沒有產出：呼叫逾時\n", ""), "缺失敗句"),
        (
            AI_BLOCK.replace(" · 提示 ai_list_v1", ""),
            "段內缺 `模型 claude-sonnet-5-5 · 提示",
        ),
        (AI_BLOCK.replace("（08:22）", ""), "標題 `AI 持有名單` 的下一行是"),
        (
            AI_BLOCK.replace("停損 20.05", "停損 20.00"),
            "9100 示範一 缺 `進場 站上 21.10",
        ),
        (
            AI_BLOCK.replace(
                "價位未通過核對，未顯示\n", "進場 站上 50.00｜停損 48.00\n"
            ),
            "9204 示範生技 缺 `價位未通過核對，未顯示`",
        ),
        (
            AI_BLOCK.replace(
                "價位未通過核對，未顯示\n", "價位未通過核對，未顯示\n進場 站上 50.00\n"
            ),
            "9204 示範生技 沒有通過核對或已過期卻有價位",
        ),
        (AI_BLOCK.replace("加入追蹤\n", "", 1), "9100 示範一 的追蹤按鈕是 []"),
        (
            AI_BLOCK.replace(
                "價位未通過核對，未顯示\n", "價位未通過核對，未顯示\n加入追蹤\n"
            ),
            "9204 示範生技 沒有價位卻有",
        ),
        (
            AI_BLOCK.replace(
                "名單日後有除權息，價位以 10/15 收盤為基準，今天的漲跌停與參考價可能不同\n",
                "",
            ),
            "缺除權息警示",
        ),
        (
            AI_BLOCK.replace(" 突破 · 技術面＞消息 · 把握中", " 突破"),
            "判讀方式那一行不是",
        ),
        (
            AI_BLOCK.replace(" 也在短線 #1", ""),
            "以 `突破 · 技術面＞消息 · 把握中 也在短線 #1` 結尾",
        ),
        (
            AI_BLOCK.replace("短線\n持有\n", f"短線\n持有\n{SHORT_NOTE}\n"),
            "持有分頁不該有短線標示",
        ),
        # #1504: the 同族群 line, whole, once, before the picks.
        (AI_BLOCK.replace(f"{OVERLAP}\n", ""), "段內缺同族群整行"),
        (
            AI_BLOCK.replace(f"{OVERLAP_SUMMARY}\n", ""),
            "段內缺同族群的收合摘要",
        ),
        (
            AI_BLOCK.replace("#1、#2。", "#1。"),
            "段內缺同族群整行",
        ),
        (
            AI_BLOCK.replace(f"{OVERLAP}\n", "").replace(
                "價位未通過核對，未顯示\n", f"價位未通過核對，未顯示\n{OVERLAP}\n"
            ),
            "同族群那一行在第 1 檔之後",
        ),
        (
            AI_BLOCK.replace(f"{OVERLAP}\n", f"{OVERLAP}\n族群無資料：#2\n"),
            "段內同族群的行 2 行，預期 1",
        ),
        # #1508: the 每筆風險額度 line, and each pick's lots line or none.
        (
            AI_BLOCK.replace(f"{SIZING['text']}\n", ""),
            "段內缺每筆風險額度整行",
        ),
        (
            AI_BLOCK.replace(f"{LOTS}\n", ""),
            f"9100 示範一 的張數行是 []，預期 [`{LOTS}`]",
        ),
        (
            AI_BLOCK.replace(LOTS, LOTS.replace("16 張", "17 張")),
            "9100 示範一 的張數行是 ['依每筆風險額度換算 17 張",
        ),
        (
            AI_BLOCK.replace(
                "價位未通過核對，未顯示\n",
                "價位未通過核對，未顯示\n每筆風險額度不足 1 張（每張風險 9,000 元）\n",
            ),
            "9204 示範生技 的 sizing 是 null 卻有",
        ),
    ],
)
def test_t30_fails(tmp_path, block, message):
    with pytest.raises(page_checks.Fail, match=re.escape(message)) as raised:
        page_checks.t30(_t30_run(tmp_path, block))
    assert str(raised.value).startswith("today-ai-hold（hold）：")


@pytest.mark.parametrize(
    ("block", "message"),
    [
        (SHORT_BLOCK.replace(f"{SHORT_NOTE}\n", ""), "段內缺整行短線標示"),
        (SHORT_BLOCK.replace(" 短線到期 10/22", ""), "短線到期 10/22` 結尾"),
        (SHORT_BLOCK.replace(" 也在持有 #1", ""), "也在持有 #1 短線到期 10/22` 結尾"),
        (
            SHORT_BLOCK.replace("AI 短線名單\n", "AI 持有名單\n", 1),
            "標題是 `AI 持有名單`，預期 `AI 短線名單`",
        ),
        (
            SHORT_BLOCK.replace("推論短線發酵\n已在追蹤\n", "推論短線發酵\n"),
            "9100 示範一 的追蹤按鈕是 []，預期 [`已在追蹤`]",
        ),
        (
            SHORT_BLOCK.replace("已在追蹤\n", "加入追蹤\n"),
            "9100 示範一 的追蹤按鈕是 ['加入追蹤']，預期 [`已在追蹤`]",
        ),
        # #1504: no 同族群 line when the list has none.
        (
            SHORT_BLOCK.replace("短線到期 10/22\n", f"短線到期 10/22\n{OVERLAP}\n"),
            "group_overlap.text 是 null，段內卻有",
        ),
    ],
)
def test_t30_fails_on_the_short_tab(tmp_path, block, message):
    """#1232: the short tab's line under its title, its horizon, its 「也在…」 badge;
    #1234: its tracking button."""

    with pytest.raises(page_checks.Fail, match=re.escape(message)) as raised:
        page_checks.t30(_t30_run(tmp_path, short_block=block))
    assert str(raised.value).startswith("today（short）：")


def test_t30_reads_each_kind(tmp_path):
    with pytest.raises(page_checks.Fail, match="kind 是 'hold'"):
        page_checks.t30(_t30_run(tmp_path, short=_ai_short(kind="hold")))


def test_t30_fails_without_its_end_or_its_title(tmp_path):
    with pytest.raises(page_checks.Fail, match="段落沒有終點"):
        page_checks.t30(
            _t30_run(
                tmp_path,
                AI_BLOCK.replace("規則名單（背景計算，對答案用的基準） 2 檔\n", ""),
            )
        )
    with pytest.raises(page_checks.Fail, match="缺整行 `AI 持有名單`"):
        page_checks.t30(_t30_run(tmp_path, ""))


def test_t30_checks_the_order_of_the_picks(tmp_path):
    first = "1 9100 示範一 突破 · 技術面＞消息 · 把握中 也在短線 #1\n"
    lines = AI_BLOCK.split(first)
    second_start = lines[1].index("2 9204")
    swapped = lines[0] + lines[1][second_start:].replace(
        "規則名單（", first + lines[1][:second_start] + "規則名單（"
    )
    with pytest.raises(page_checks.Fail, match="名次順序"):
        page_checks.t30(_t30_run(tmp_path, swapped))


def test_t30_without_any_list_is_one_line(tmp_path):
    data = _ai_list(status="missing", failure=None, picks=[], session_date=None)
    block = "AI 持有名單\nAI 推論，未經驗證\n短線\n持有\n尚無 AI 持有名單（每個交易日 08:21 開盤前產出）\n規則名單（背景計算，對答案用的基準） 2 檔\n"
    assert "status=missing" in page_checks.t30(_t30_run(tmp_path, block, data))
    with pytest.raises(page_checks.Fail, match="尚無 AI 持有名單"):
        page_checks.t30(
            _t30_run(
                tmp_path,
                block.replace("尚無 AI 持有名單（每個交易日 08:21 開盤前產出）\n", ""),
                data,
            )
        )


def test_t30_mirrors_the_frontends_levels_line():
    assert (
        page_checks.ai_levels_text(
            {
                "entry": {"type": "pullback", "low": 1234.5, "high": 1300},
                "stop": 1200,
                "target_1": 1400,
                "target_2": 1450.5,
                "risk_reward": 1.25,
                "valid_until": "2026-12-03",
            }
        )
        == "進場區 1,234.50～1,300.00｜停損 1,200.00｜目標一 1,400.00／二 1,450.50｜RR 1.25 倍｜有效至 12/03"
    )


# ---- Issue 1667: touch targets on phones (T31, S18, A20) ----


def _touch(checked=30, small=()):
    return {
        "width": 390,
        "checked": checked,
        "small": list(small),
        "smallCount": len(small),
    }


def _touch_metas(name, touch, ready=True, extra=None):
    metas = {
        name: {
            1280: {"width": 1280, "ready": ready, "touchTargets": _touch(0)},
            390: {"width": 390, "ready": ready, "touchTargets": touch},
        },
        f"{name}-touch": {
            360: {"width": 360, "ready": ready, "touchTargets": _touch()},
            430: {"width": 430, "ready": ready, "touchTargets": _touch()},
        },
    }
    metas.update(extra or {})
    return metas


SMALL_BRAND = {
    "tag": "a",
    "className": "navbar-brand",
    "text": "台股研究台",
    "width": 120,
    "height": 32,
}


def test_touch_checks_pass_when_every_control_is_large_enough(tmp_path):
    run = FakeRun(tmp_path, {}, {}, metas=_touch_metas("today", _touch()))
    assert (
        page_checks.t31(run)
        == "3 張手機截圖（360／390／430）量 90 個觸控區，全部 ≥ 44×44"
    )
    run = FakeRun(tmp_path, {}, {}, metas=_touch_metas("actions", _touch()))
    assert page_checks.a20(run).startswith("3 張手機截圖")


def test_touch_checks_list_each_small_control(tmp_path):
    touch = {**_touch(small=[SMALL_BRAND]), "smallCount": 3}
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t31(FakeRun(tmp_path, {}, {}, metas=_touch_metas("today", touch)))
    assert (
        "today-390 3 個小於 44×44：a.navbar-brand「台股研究台」120×32（另 2 個未列）"
        in str(error.value)
    )


def test_touch_checks_say_when_the_web_fonts_did_not_load(tmp_path):
    # Issue 1844: only the message changes; without the fonts a page whose controls are large enough still passes.
    def run(small, fonts):
        metas = _touch_metas("today", _touch(small=small))
        metas["today"][390]["fonts"] = fonts
        return FakeRun(tmp_path, {}, {}, metas=metas)

    missing = {"loaded": False, "pending": [], "failed": ["https://fonts.test/css2"]}
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t31(run([SMALL_BRAND], missing))
    assert str(error.value).endswith(
        "120×32（網頁字型沒載到，量的是替代字型：https://fonts.test/css2）"
    )
    with pytest.raises(page_checks.Fail) as error:
        page_checks.t31(run([SMALL_BRAND], {**missing, "loaded": True, "failed": []}))
    assert str(error.value).endswith("120×32")
    assert page_checks.t31(run([], missing)).startswith("3 張手機截圖")


def test_touch_checks_are_undetermined_without_a_measurement(tmp_path):
    # The probe threw (null) or the page never became ready: 無法判定, which --fixture counts as a failure.
    with pytest.raises(
        page_checks.Undetermined, match="today-390 沒有 touchTargets 量測"
    ):
        page_checks.t31(FakeRun(tmp_path, {}, {}, metas=_touch_metas("today", None)))
    with pytest.raises(page_checks.Undetermined, match="today-390 未 ready"):
        page_checks.t31(
            FakeRun(
                tmp_path, {}, {}, metas=_touch_metas("today", _touch(), ready=False)
            )
        )
    with pytest.raises(page_checks.Fail, match="today-390 沒有量到任何觸控區"):
        page_checks.t31(
            FakeRun(tmp_path, {}, {}, metas=_touch_metas("today", _touch(0)))
        )
    # Real data: a page not ready on an /api/ 5xx that a direct GET answers 200 is the
    # host, not the page (同 Run.text, #609).
    metas = _touch_metas("today", _touch(), ready=False)
    metas["today"][390]["httpErrors"] = ["503 http://web/api/dashboard"]
    run = FakeRun(tmp_path, {}, {}, metas=metas)
    run.rechecked = {"dashboard": 200}
    with pytest.raises(page_checks.Environment, match="today-390 未 ready，截圖時 API"):
        page_checks.t31(run)
    run.env_checks = False  # --fixture: no excuse
    with pytest.raises(page_checks.Undetermined) as error:
        page_checks.t31(run)
    assert not isinstance(error.value, page_checks.Environment)


def test_s18_measures_the_directory_the_search_and_the_stock_page(tmp_path):
    payloads = {
        "stocks?page=1&page_size=30": {"items": [{"instrument": {"symbol": "9101"}}]}
    }
    search = {
        width: {"width": width, "ready": True, "touchTargets": _touch()}
        for width in (360, 390, 430)
    }
    stock = page_checks.Stock("TWSE", "9101")
    metas = _touch_metas(
        "stocks", _touch(), extra={"search": search, **_touch_metas("stock", _touch())}
    )
    announced = "個股\n8 檔符合，按上下鍵選取。\n"
    run = FakeRun(tmp_path, payloads, {"search-390": announced}, metas=metas)
    assert page_checks.search_shot(run).types == (".navbar-search input=9101",)
    assert (
        page_checks.s18(run, stock)
        == "9 張手機截圖（360／390／430）量 270 個觸控區，全部 ≥ 44×44"
    )
    assert page_checks.s18(run, None).startswith("6 張手機截圖")
    # The suggestions never showed: the search was not measured.
    run = FakeRun(tmp_path, payloads, {"search-390": "個股\n"}, metas=metas)
    with pytest.raises(page_checks.Fail, match="search-390 沒有搜尋建議"):
        page_checks.s18(run, None)


def test_t22_mirrors_the_days_a_source_got_wrong(tmp_path):
    """#1888: 「（12/24 資料有誤）」 after the index, on the line and on the row."""

    bad = {"rejected_dates": ["2026-11-12"]}
    indexes = [
        _us_index("SPX", 0.005362),
        _us_index("IXIC", None, **bad),
        _us_index("DJI", 0.0),
        _us_index("SOX", None, **bad),
    ]
    line = (
        "隔夜美股 資料 2026/11/13 S&P 500 +0.54% · NASDAQ —（11/12 資料有誤） · "
        "道瓊 0.00% · 費半 —（11/12 資料有誤）"
    )
    page = US_PAGE.replace(US_LINE, line).replace(
        "費半 +2.04% 上市", "費半 —（11/12 資料有誤） 上市"
    )
    page_checks.t22(FakeRun(tmp_path, _overnight(indexes), {"today-1280": page}))
    with pytest.raises(page_checks.Fail):
        page_checks.t22(FakeRun(tmp_path, _overnight(indexes), {"today-1280": US_PAGE}))
