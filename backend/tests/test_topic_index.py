"""tools/research/topic_index.py: the index of research topics and its checks (#1876).

fixtures/topic_index/cases.json has the replays of #1830, #1852, #1862 and #1875 with the exit
each must give on the committed index; next_*.json are saved GitHub answers for ``next``.
The two 符合重開 cases are made-up evidence: they test the program, no such evidence exists.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).with_name("fixtures") / "topic_index"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))

_spec = importlib.util.spec_from_file_location(
    "topic_index", ROOT / "tools/research/topic_index.py"
)
ti = importlib.util.module_from_spec(_spec)
sys.modules["topic_index"] = ti
_spec.loader.exec_module(ti)

LEXICON = ti.load(ti.LEXICON)
DECISION = "https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-1"


@pytest.fixture
def entries():
    return copy.deepcopy(ti.load(ti.INDEX))


def judge(topic, entries, hits=()):
    return ti.judge(topic, entries, LEXICON, lambda words: list(hits))


def explained(topic, entries):
    """The topic with a reason for every 疑似, as a person would write them."""
    found = ti.matches(topic, ti.comparable(topic["kind"], entries), LEXICON)
    why = [
        {"id": m["entry"]["id"], "why": "測試：看過原單，不同"}
        for m in found
        if m["verdict"] == ti.SUSPECT
    ]
    return {**topic, "not_same": why}


def by_id(entries, id_):
    return next(e for e in entries if e["id"] == id_)


# --- check ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_the_replayed_topics_get_the_exit_written_down_first(name, entries):
    case = CASES[name]
    topic = case["topic"]
    if "符合重開" in name:
        topic = explained(topic, entries)
    code, lines = judge(topic, entries)
    assert code == case["exit"], "\n".join(lines)
    if case["original"]:
        e = by_id(entries, case["original"])
        text = "\n".join(lines)
        assert case["original"] in text
        assert all(f"#{n}" in text for n in e["issues"])
        for c in e["reopen"] or []:
            assert c["text"] in text


def test_what_is_short_of_a_condition_is_named(entries):
    _, lines = judge(CASES["1862 證據不足"]["topic"], entries)
    assert any("要 ≥ 50，你給 39.6" in x for x in lines)
    _, lines = judge(CASES["1852 證據不足"]["topic"], entries)
    assert any("這個憑據 #1852 檢查過" in x for x in lines)


def test_what_lets_a_topic_through_is_named(entries):
    for name in ("1852 符合重開", "1862 符合重開"):
        _, lines = judge(explained(CASES[name]["topic"], entries), entries)
        assert any("放行：符合重開條件，第" in x and "憑" in x for x in lines), name


def test_a_condition_without_evidence_or_with_a_wrong_number_stays_shut(entries):
    topic = copy.deepcopy(CASES["1862 符合重開"]["topic"])
    for change in ({"evidence": ""}, {"n": 7}, {"measured": {}}, {"measured": None}):
        claim = {**topic["reopen"][0], **change}
        assert judge({**topic, "reopen": [claim]}, entries)[0] == ti.REPEAT, change


def test_a_reason_clears_a_suspect_but_never_a_repeat(entries):
    study = CASES["1875 診斷"]["topic"]
    assert judge(explained(study, entries), entries)[0] == ti.NEW
    one = explained(study, entries)["not_same"][1:]
    assert judge({**study, "not_same": one}, entries)[0] == ti.SUSPECT
    again = {**CASES["1830 改名"]["topic"], "not_same": [{"id": "CK1", "why": "不同"}]}
    assert judge(again, entries)[0] == ti.REPEAT


def test_a_blank_reason_is_no_reason(entries):
    study = explained(CASES["1875 診斷"]["topic"], entries)
    study["not_same"][0]["why"] = " "
    assert judge(study, entries)[0] == ti.SUSPECT


def test_a_repeat_with_no_condition_needs_the_link_of_a_decision(entries):
    topic = CASES["1830 調參"]["topic"]
    code, lines = judge({**topic, "decision": DECISION}, entries)
    assert code == ti.NEW
    assert any("CK1" in x for x in lines) and any(DECISION in x for x in lines)
    for link in (
        "統籌說可以",
        "#1314",
        "https://github.com/a/b/issues/1#issuecomment-1",
    ):
        assert judge({**topic, "decision": link}, entries)[0] == ti.REPEAT, link


def test_a_decision_does_not_stand_in_for_a_written_condition(entries):
    topic = {
        **explained(CASES["1852 沒有新證據"]["topic"], entries),
        "decision": DECISION,
    }
    assert judge(topic, entries)[0] == ti.REPEAT


def ck1_next(segment="探索段"):
    topic = CASES["1830 調參"]["topic"]
    return {**topic, "continues": {"id": "CK1", "segment": segment}}


def test_the_next_segment_of_a_registered_hypothesis_is_no_repeat(entries):
    ck1 = by_id(entries, "CK1")
    ck1.update(state="已登記，還沒有結果", segments=None)
    code, lines = judge(ck1_next(), entries)
    assert code == ti.NEW and "CK1" in lines[-1]
    assert judge(ck1_next("驗證段"), entries)[0] == ti.REPEAT
    ck1["segments"] = {"exploration": "探索通過"}
    assert judge(ck1_next("驗證段"), entries)[0] == ti.NEW
    assert judge(ck1_next(), entries)[0] == ti.REPEAT


def test_a_hypothesis_that_failed_is_not_run_again(entries):
    assert judge(ck1_next(), entries)[0] == ti.REPEAT
    assert judge(ck1_next("驗證段"), entries)[0] == ti.REPEAT


def test_another_topic_cannot_pass_as_the_next_segment(entries):
    by_id(entries, "CK1").update(state="已登記，還沒有結果", segments=None)
    topic = {**ck1_next(), "mechanism": "買進前 120 日動能大的"}
    assert judge(topic, entries)[0] == ti.REPEAT


def test_a_tool_repeats_an_earlier_tool(entries):
    row = {**by_id(entries, "#1314 第 129 項"), "data": "工具"}
    row.update(id="#1314 第 900 項", mechanism="簡單動能的比較基準", issues=[9000])
    topic = CASES["1875 診斷"]["topic"]
    assert judge(topic, [*entries, row])[0] == ti.REPEAT
    assert judge(topic, entries)[0] == ti.SUSPECT


def test_an_unknown_mechanism_the_documents_mention_is_not_waved_through(entries):
    topic = CASES["新題"]["topic"]
    code, lines = judge(topic, entries, ["「星期」1 處：docs/spec/evidence.md:9"])
    assert code == ti.SUSPECT and any("evidence.md:9" in x for x in lines)


def test_a_mention_in_the_documents_counts_next_to_other_suspects(entries):
    study = explained(CASES["1875 診斷"]["topic"], entries)
    hits = ["「動能」1 處：docs/spec/evidence.md:9"]
    assert judge(study, entries, hits)[0] == ti.SUSPECT
    study["not_same"].append({"id": "文件", "why": "測試：講的是別的事"})
    assert judge(study, entries, hits)[0] == ti.NEW


def test_the_documents_are_searched_for_every_keyword():
    found = ti.mentions(["淨流動資產價值", "絕不會出現的詞彙"])
    assert len(found) == 1 and "docs/spec/evidence.md:" in found[0]


def test_too_little_to_judge_is_not_a_pass(entries):
    topic = CASES["新題"]["topic"]
    for name in ("title", "mechanism", "data", "keywords", "kind"):
        short = {k: v for k, v in topic.items() if k != name}
        assert judge(short, entries)[0] == ti.UNJUDGED, name
    assert judge([], entries)[0] == ti.UNJUDGED


def test_the_same_paper_is_a_suspect(entries):
    topic = {**CASES["新題"]["topic"], "literature": ["Huang (2015), RFS"]}
    code, lines = judge(topic, entries)
    assert code == ti.SUSPECT and "同一篇文獻：Huang 2015" in "\n".join(lines)


def test_the_closest_original_is_printed_first(entries):
    _, lines = judge(CASES["1875 診斷"]["topic"], entries)
    assert lines[0].startswith(("疑似：X1", "疑似：X2"))


# --- next -------------------------------------------------------------------------------


def next_step(name, entries, change=None):
    doc = json.loads((FIXTURES / f"next_{name}.json").read_text(encoding="utf-8"))
    if change:
        change(doc["data"])
    code, lines = ti.next_step(doc, entries)
    return code, "\n".join(lines)


def test_no_candidate_prints_the_five_places_in_order_and_the_stop(entries):
    code, text = next_step("exhausted", entries)
    assert code == 0 and "停手提示：第 67、68 輪" in text
    at = [text.index(place) for place in ti.PLACES]
    assert at == sorted(at) and len(at) == 5


def test_a_product_issue_goes_first(entries):
    code, text = next_step("product", entries)
    assert code == ti.YIELD and "#2002" in text
    assert "#1875" not in text and "#2001" not in text  # research; still waiting


def test_two_open_research_issues_stop_it(entries):
    code, text = next_step("full", entries)
    assert code == ti.FULL and "#1874" in text and "第 135 項" not in text


def test_two_barren_rounds_hold_back_a_new_round_but_not_data(entries):
    code, text = next_step("candidates", entries)
    assert code == ti.STOP
    assert "被停手提示擋住：第 134 項" in text
    assert "不受停手限制的下一項：第 135 項" in text


def test_a_round_that_passed_lifts_the_stop(entries):
    entries.append({**by_id(entries, "CK1"), "round": 69, "state": "通過 → H9"})
    code, text = next_step("candidates", entries)
    assert code == 0 and "停手" not in text and "下一項：第 134 項" in text


def test_one_barren_round_is_not_two_and_a_waiting_round_does_not_count():
    def round_(n, state):
        return {"round": n, "state": state}

    done = [round_(1, "通過 → H2"), round_(2, "前瞻觀察")]
    assert ti.barren([*done, round_(3, "已登記，還沒有結果")]) == [2]
    assert ti.barren([*done, round_(3, "不登記")]) == [3, 2]


def test_a_partial_answer_is_not_judged(entries):
    doc = json.loads((FIXTURES / "next_exhausted.json").read_text(encoding="utf-8"))
    with pytest.raises(ti.SourceError):
        ti.next_step({**doc, "errors": [{}]}, entries)


# --- the index --------------------------------------------------------------------------


@pytest.fixture
def copied(tmp_path):
    names = [ti.EVIDENCE, ti.SOURCES]
    names += [
        f"tools/research/{n}"
        for n in (ti.INDEX, ti.GITHUB, ti.NOTES, ti.LEXICON, ti.LEDGER)
    ]
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def edit(root, name, old, new):
    path = root / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


ANCHOR = "### 同池比較：原 AI、純量化、量化加 AI 複核（#1608）"
ROUND = """### 第六十九輪：CQ1

| 代號 | 方向 | 定義 | N／K | 需要的資料 | 起日 |
| --- | --- | --- | --- | --- | --- |
| CQ1 | 事件 | 買進商標多的（見下） | 20／20 | 日線 | 2014-06-30 |

- **CQ2 不登記**（同 CQ1，每月換倉）：同一個機制。

"""


def test_a_new_round_the_index_lacks_fails(copied):
    edit(copied, ti.EVIDENCE, ANCHOR, ROUND + ANCHOR)
    errors = ti.index_errors(copied)
    assert len(errors) == 1 and "CQ1" in errors[0] and "CQ2" in errors[0]
    built = {e["id"]: e for e in ti.build(copied)}
    assert built["CQ1"]["state"] == "已登記，還沒有結果"
    assert "商標" in ti.concepts(built["CQ2"]["mechanism"], LEXICON)


def test_a_round_nobody_can_read_or_a_mechanism_without_words_fails(copied):
    edit(
        copied,
        ti.EVIDENCE,
        ANCHOR,
        "### 第六十九輪：沒有登記\n\n這輪的內文。\n\n" + ANCHOR,
    )
    assert any("第 69 輪沒有一筆讀得出來" in x for x in ti.index_errors(copied))
    edit(
        copied,
        ti.EVIDENCE,
        "這輪的內文。",
        ROUND.split("\n\n", 1)[1].replace("商標", "某物"),
    )
    assert any("CQ1（第 69 輪）讀不出機制" in x for x in ti.index_errors(copied))


def test_a_changed_status_or_a_new_data_verdict_fails(copied):
    edit(
        copied,
        ti.EVIDENCE,
        "| CK1 | 66 | 沒有通過（探索段） |",
        "| CK1 | 66 | 通過 → H3 |",
    )
    assert any("CK1" in x for x in ti.index_errors(copied))
    edit(
        copied,
        ti.SOURCES,
        "- **細產業（上中下游）**",
        "- **某資料**：查無。\n- **細產業（上中下游）**",
    )
    assert any("某資料" in x for x in ti.index_errors(copied))


def test_a_written_reopening_condition_must_be_in_the_notes(copied):
    notes = copied / "tools/research" / ti.NOTES
    doc = json.loads(notes.read_text(encoding="utf-8"))
    del doc["reopen"]["第 63 輪（CG）"]
    notes.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert any("第 63 輪寫了重開的條件" in x for x in ti.index_errors(copied))


def test_an_absent_value_is_null(entries):
    x5 = by_id(entries, "X5")
    assert x5["reopen"] is None and x5["no_reopen"] is None
    waiting = [e for e in entries if e["kind"] == ti.ROW and not e["issues"]]
    assert all(e["hours"] is None and e["date"] is None for e in waiting)


def test_a_row_that_only_compares_itself_is_not_the_original(entries):
    assert by_id(entries, "M1")["issues"] == [773, 866]
    assert by_id(entries, "CK1")["issues"] == [1815, 1822, 1830]


def test_a_live_row_the_snapshot_lacks_is_compared_and_reported(entries):
    body = "| 900 | 新一輪：依漂流瓶數選股 | 新一輪 | 測試 | 候選 |\n"
    live = ti.list_rows(body)
    merged, stale = ti.with_live_rows(entries, live)
    assert stale == [900]
    assert [e["id"] for e in merged if e["kind"] == ti.ROW] == ["#1314 第 900 項"]


def test_a_week_counts_an_issue_once():
    stamp = {"created": "2026-12-20T14:00:00Z", "closed": "2026-12-20T16:30:00Z"}
    row = {"type": "工具", "conclusion": None}
    snapshot = {
        "rows": [{**row, "issues": [5]}, {**row, "issues": [5, 6]}],
        "issues": {"5": stamp, "6": {**stamp, "closed": None}},
    }
    # 16:30 UTC on Sunday is Monday in Taipei, the next ISO week
    assert ti.weeks(snapshot) == ["2026-W52：1 張，開單到關單（含等待）共 2.5 小時"]
