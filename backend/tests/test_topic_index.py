"""tools/research/topic_index.py: the index of research topics and its checks (#1876).

fixtures/topic_index/cases.json has the replays of #1830, #1852, #1862 and #1875 with the exit
each must give on index.json, the entries of 2026-12-25 they are compared with; next_*.json are
saved GitHub answers for ``next``; comments.json has comments of #1314 (#1970). The index itself is built from a small round 99 (``SMALL``),
so registering the next real round turns nothing here red: that the committed index is current
is asked by checks.py repository. The two 符合重開 cases are made-up evidence: they test the program, no such evidence exists.
"""

from __future__ import annotations

import copy
import importlib.util
import json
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
FROZEN = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
DECISION = "https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-1"


@pytest.fixture
def entries():
    return copy.deepcopy(FROZEN)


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
    for change in ({"evidence": ""}, {"n": 7}, {"measured": {}}):
        claim = {**topic["reopen"][0], **change}
        assert judge({**topic, "reopen": [claim]}, entries)[0] == ti.REPEAT, change


@pytest.mark.parametrize(
    "proof",
    [
        "#1862",
        "https://github.com/YiCheng0608/stock-lab/issues/1862#issuecomment-1",
        "https://github.com/a/b/issues/9002",
        "看 issues/9002",
        "#9002 #1862",
    ],
)
def test_the_original_itself_or_another_repo_is_no_new_evidence(entries, proof):
    topic = copy.deepcopy(CASES["1862 符合重開"]["topic"])
    topic["reopen"][0]["evidence"] = proof
    assert judge(topic, entries)[0] == ti.REPEAT


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_measure_that_is_no_number_does_not_pass(entries, value):
    topic = copy.deepcopy(CASES["1862 符合重開"]["topic"])
    topic["reopen"][0]["measured"] = {"探索段每季最低有值比例（%）": value}
    assert judge(topic, entries)[0] == ti.REPEAT


def test_an_original_without_a_noted_condition_sends_the_reader_to_it(entries):
    _, lines = judge(CASES["1830 改名"]["topic"], entries)
    assert any("索引沒有記，請看原單" in x for x in lines)
    assert not any("原單沒有寫" in x for x in lines)


def test_the_conditions_the_rounds_state_are_in_the_notes():
    noted = ti.load(ti.NOTES)["reopen"]
    assert {"U4", "AB3", "AU2", "AK1", "AW1", "BA3"} <= set(noted)


@pytest.mark.parametrize(
    ("text", "concept"),
    [
        ("Decoding Momentum Spillover Effects", "關聯公司領先"),
        ("intraday returns of peers", "隔夜與日間"),
        ("ex-ante crash risk", "崩跌風險"),
        ("左尾風險小者先", "崩跌風險"),
        ("左尾風險小者先", "低波動"),
        ("left-tail risk", "低波動"),
        ("volatility-managed portfolios", "部位大小"),
        ("改成隔天收盤的集合競價", "買賣時點"),
        ("closing auction execution", "買賣時點"),
        ("以隨機森林預測報酬", "機器學習"),
        ("machine learning stock selection", "機器學習"),
        ("近一個月最大單日漲幅小者先", "偏態與彩券"),
        ("the MAX effect", "偏態與彩券"),
        ("收在當日高點附近的先", "收盤位置"),
        ("大漲而且留長上影線的回吐", "收盤位置"),
        ("volume and return autocorrelation", "量價交互"),
    ],
)
def test_the_words_of_the_gap_literature_are_read(text, concept):
    assert concept in ti.concepts(text, LEXICON)


@pytest.mark.parametrize(
    ("mechanism", "done"),
    [
        (
            "處置期間改分盤集合競價，流動性下降，期間的報酬",
            {"AF5", "AW3", "BD5"},
        ),
        (
            "隔夜報酬一直偏高的股票，散戶在開盤集合競價推高價格，之後回落",
            {"Z4", "P3"},
        ),
    ],
)
def test_other_call_auctions_do_not_hide_a_repeat(mechanism, done):
    """#1908 review: only the closing auction is a choice of when to trade."""
    index = ti.load(ti.INDEX)
    topic = {**CASES["新題"]["topic"], "mechanism": mechanism}
    code, lines = judge(topic, index)
    assert code == ti.REPEAT
    text = "\n".join(x for x in lines if x.startswith("重複"))
    assert all(f"：{id_}［" in text for id_ in done)


def test_a_learned_model_is_no_repeat_of_the_linear_composites():
    """#1906: trees and networks were not run; ridge and equal ranks were."""
    done = ti.entry(
        id="AV2",
        kind=ti.HYPOTHESIS,
        mechanism="以模型組合特徵：依名次的 ridge",
        state="沒有通過（探索段）",
    )
    topic = {
        "title": "非線性模型選股",
        "kind": "假設",
        "mechanism": "以隨機森林或梯度提升組合現有特徵",
        "data": "現有特徵",
        "keywords": ["隨機森林"],
    }
    assert judge(topic, [done])[0] != ti.REPEAT


def test_peers_intraday_returns_point_to_the_linked_firms_already_run():
    """#1895: the intraday part of the peers' return reads as the mechanism of CE1."""
    done = ti.entry(
        id="CE1",
        kind=ti.HYPOTHESIS,
        mechanism="公司間的資訊擴散：技術相近公司的報酬領先",
        state="沒有通過（探索段）",
    )
    topic = {
        "title": "關聯公司的盤中報酬",
        "kind": "假設",
        "mechanism": "momentum spillover：關聯公司上個月盤中報酬高者先",
        "data": "日線、專利",
        "keywords": ["momentum spillover", "關聯公司"],
    }
    code, lines = judge(topic, [done])
    assert code == ti.SUSPECT and "CE1" in "\n".join(lines)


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


def test_a_mechanism_nobody_can_read_is_no_next_segment(entries):
    by_id(entries, "CK1").update(state="已登記，還沒有結果", segments=None)
    topic = {**ck1_next(), "mechanism": "董事會星期幾開會"}
    code, lines = judge(topic, entries)
    assert not any("放行，同一個假設的下一段" in x for x in lines)
    assert any("讀不出新題的機制" in x for x in lines)
    assert code == ti.REPEAT


def test_a_new_name_for_the_loss_attribution_finds_it(entries):
    """歷史推薦失敗 was 新題 on 2026-12-30: the words of row 130 were in no concept."""
    row = {**by_id(entries, "CK1"), "id": "#1314 第 130 項", "kind": ti.ROW}
    row["mechanism"] = (
        "歷史名單的失敗與漏選歸因：買進後賠錢的拆成大盤、產業、個股、進場跳空、成本"
    )
    topic = {
        "title": "歷史推薦失敗分析",
        "kind": "診斷",
        "mechanism": "把過去推薦名單裡失敗的個股拿來分析，找出共同的原因",
        "data": "重建的名單",
        "keywords": ["歷史推薦失敗", "failed picks"],
    }
    code, lines = judge(topic, [row])
    assert code == ti.REPEAT and "第 130 項" in "\n".join(lines)
    # a capital reduction that covers losses is another subject
    capital = {**topic, "title": "減資", "keywords": ["減資", "capital reduction"]}
    capital["mechanism"] = "彌補虧損的減資恢復買賣之後先買"
    assert judge(capital, [row])[0] == ti.NEW


WORDS = {  # what the original is about, in words the lexicon does not have
    "CK1": "前一年送件上市的新品多的公司先買",
    "資料 #1862：財報的兌換損益（季，累計）": "進口成本占比高的公司，在本國貨幣走強時先買",
}


def named(id_, **claim):
    return {**CASES["新題"]["topic"], "mechanism": WORDS[id_], **claim}


def test_an_original_the_topic_names_is_a_repeat_in_any_words(entries):
    fx = "資料 #1862：財報的兌換損益（季，累計）"
    assert not ti.matches(named("CK1"), entries, LEXICON)
    assert not ti.matches(named(fx), entries, LEXICON)
    segment = {"continues": {"id": "CK1", "segment": "驗證段"}}
    code, lines = judge(named("CK1", **segment), entries)
    assert code == ti.REPEAT and "#1830" in "\n".join(lines)
    assert judge(named("CK1", **segment, decision=DECISION), entries)[0] == ti.NEW
    share = "探索段每季最低有值比例（%）"
    claim = {"id": fx, "n": 1, "measured": {share: 39.6}, "evidence": "#1862"}
    code, lines = judge(named(fx, reopen=[claim]), entries)
    assert code == ti.REPEAT and any("要 ≥ 50，你給 39.6" in x for x in lines)
    claim = {**claim, "measured": {share: 55}, "evidence": "#9002"}
    assert judge(named(fx, reopen=[claim]), entries)[0] == ti.NEW


def test_a_named_original_is_not_explained_away(entries):
    """A 疑似 the topic itself claims to reopen is no longer for not_same to clear."""
    study = explained(CASES["1875 診斷"]["topic"], entries)
    study["reopen"] = [{"id": "X1", "n": 1, "evidence": "#9002"}]
    assert judge(study, entries)[0] == ti.REPEAT


@pytest.mark.parametrize(
    "claim",
    [
        {"continues": {"id": "CK9", "segment": "探索段"}},
        {"reopen": [{"id": "CK9", "n": 1, "evidence": "#9002"}]},
    ],
    ids=["continues", "reopen"],
)
def test_an_original_the_index_does_not_have_is_not_judged(entries, claim):
    code, lines = judge(named("CK1", **claim), entries)
    assert code == ti.UNJUDGED and "CK9" in lines[0]


def test_a_decision_counts_next_to_a_claim_with_no_condition_to_claim(entries):
    topic = CASES["1830 調參"]["topic"]
    topic = {**topic, "reopen": [{"id": "CK1", "n": 1, "evidence": "#9002"}]}
    assert judge(topic, entries)[0] == ti.REPEAT
    assert judge({**topic, "decision": DECISION}, entries)[0] == ti.NEW


@pytest.mark.parametrize(
    ("id_", "seen"),
    [
        ("AK1", (1139, 1157)),
        ("AU2", (1295, 1304)),
        ("AQ3", (1266, 1304)),
        ("AB3", (1290, 1296)),
    ],
)
def test_evidence_a_later_round_already_looked_at_does_not_count_again(id_, seen):
    original = {"reopen": ti.load(ti.NOTES)["reopen"][id_]["conditions"], "issues": []}
    for n in seen:
        ok, why = ti.reopened({"id": id_, "n": 1, "evidence": f"#{n}"}, original)
        assert not ok and "檢查過" in why, n
    assert ti.reopened({"id": id_, "n": 1, "evidence": "#9002"}, original)[0]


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


def test_the_documents_are_searched_for_every_keyword(small):
    found = ti.mentions(["漂流瓶", "絕不會出現的詞彙"], small)
    assert ["漂流瓶" in x for x in found] == [True, True]
    assert "docs/spec/evidence.md:" in found[0] and "DATA_SOURCES.md:" in found[1]


def test_too_little_to_judge_is_not_a_pass(entries):
    topic = CASES["新題"]["topic"]
    for name in ("title", "mechanism", "data", "keywords", "kind"):
        short = {k: v for k, v in topic.items() if k != name}
        assert judge(short, entries)[0] == ti.UNJUDGED, name
    assert judge([], entries)[0] == ti.UNJUDGED


@pytest.mark.parametrize(
    "wrong",
    [
        {"literature": "Hsu (2022)"},
        {"literature": [2022]},
        {"keywords": "商標"},
        {"keywords": ["商標", 5]},
        {"row": "131"},
        {"params": 5},
        {"continues": "CK1"},
        {"continues": {"id": "CK1"}},
        {"continues": {"id": "CK1", "segment": "下一段"}},
        {"reopen": {"id": "CK1"}},
        {"reopen": [{"id": "CK1", "n": "1"}]},
        {"reopen": [{"id": "CK1", "n": 1, "measured": None}]},
        {"not_same": ["CK1"]},
        {"not_same": [{"id": "CK1", "why": 1}]},
        {"decision": 1},
        {"kind": ["假設"]},
        {"literatures": ["Hsu (2022)"]},
    ],
    ids=str,
)
def test_a_field_of_the_wrong_type_is_not_judged(entries, wrong):
    topic = {**CASES["新題"]["topic"], **wrong}
    assert judge(topic, entries)[0] == ti.UNJUDGED


def test_the_command_never_leaves_with_repeat_when_it_could_not_judge(
    tmp_path, capsys, monkeypatch
):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(CASES["新題"]["topic"]), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    (tmp_path / "bytes.json").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    for name in ("none.json", "bad.json", "bytes.json", "list.json", "."):
        assert ti.main(["check", str(tmp_path / name), "--offline"]) == ti.UNJUDGED, (
            name
        )
    for name in ("none.json", "bad.json", "list.json"):
        asked = ["check", str(good), "--input", str(tmp_path / name)]
        assert ti.main(asked) == ti.UNJUDGED, name
    monkeypatch.setattr(ti, "load", lambda *a: 1 / 0)
    assert ti.main(["check", str(good), "--offline"]) == ti.UNJUDGED
    assert "ZeroDivisionError" in capsys.readouterr().err


OTHER = {**CASES["新題"]["topic"], "mechanism": "董事會星期幾開會"}


@pytest.mark.parametrize(
    ("paper", "original"),
    [
        ("Hsu et al. (2022)", "ZZ1"),
        ("Tuzel 2010", "ZZ2"),
        ("Lazy (1999)", "第 99 輪 B"),
    ],
)
def test_the_paper_of_an_original_is_a_suspect(small, paper, original):
    """A registered hypothesis has its papers in the text of its round, not in the table."""
    code, lines = judge({**OTHER, "literature": [paper]}, ti.build(small))
    assert code == ti.SUSPECT
    assert original in "\n".join(lines) and "同一篇文獻" in "\n".join(lines)


def test_a_paper_of_another_topic_is_not_put_on_a_hypothesis(small):
    built = {e["id"]: e for e in ti.build(small)}
    assert built["ZZ1"]["papers"] == ["Hsu 2022"]
    assert built["ZZ2"]["papers"] == ["Tuzel 2010"]


def test_a_paper_that_cannot_be_read_is_not_judged(entries):
    code, lines = judge({**OTHER, "literature": ["Hsu (2022)", "hsu 2022"]}, entries)
    assert code == ti.UNJUDGED and "讀得出作者與年" in lines[0]


def test_the_closest_original_is_printed_first(entries):
    _, lines = judge(CASES["1875 診斷"]["topic"], entries)
    assert lines[0].startswith(("疑似：X1", "疑似：X2"))


# --- check: the comments of #1314 (#1970) -------------------------------------------------

# Three comments word for word, and the topics of 2026-12-29 that one of them had refused.
SAID = json.loads((FIXTURES / "comments.json").read_text(encoding="utf-8"))
MARK = "<!-- stock-lab:coordinator -->"


def page_of(nodes, total, after=None):
    """One answer of GitHub; after is the cursor of the next page."""
    info = {"hasNextPage": after is not None, "endCursor": after}
    found = {"totalCount": total, "pageInfo": info, "nodes": nodes}
    return {"data": {"repository": {"list": {"comments": found}}}}


def comment(id_, text, mark=MARK):
    stamp = "2026-12-28T17:00:00Z"  # the 29th in Taipei
    return {"databaseId": id_, "createdAt": stamp, "body": f"{text}\n\n{mark}"}


def told(*nodes):
    return ti.coordinators([page_of(list(nodes), len(nodes))])[0]


def about(*keywords, **more):
    return {**CASES["新題"]["topic"], "keywords": list(keywords), **more}


def judge_told(topic, entries, comments):
    code, lines = ti.judge(topic, entries, LEXICON, lambda words: [], comments)
    return code, "\n".join(lines)


@pytest.mark.parametrize("name", SAID["topics"])
def test_a_topic_a_comment_refused_points_to_it(name, entries):
    case = SAID["topics"][name]
    comments, total = ti.coordinators([SAID["page"]])
    assert total == len(comments) == 3
    assert case["comment"] not in "\n".join(judge(case["topic"], entries)[1])
    code, text = judge_told(case["topic"], entries, comments)
    assert code == ti.SUSPECT and f"留言 {case['comment']}（2026-12-2" in text
    assert "結果：新題" not in text
    cleared = explained(case["topic"], entries)
    assert judge_told(cleared, entries, comments)[0] == ti.SUSPECT
    why = {"id": case["comment"], "why": "測試：看過留言，不同"}
    cleared["not_same"].append(why)
    code, text = judge_told(cleared, entries, comments)
    assert code == ti.NEW and "已說明不同：測試：看過留言，不同" in text
    cleared["not_same"][-1] = {**why, "why": " "}
    assert judge_told(cleared, entries, comments)[0] == ti.SUSPECT


def test_the_line_with_the_word_is_printed_around_it(entries):
    long = f"{'前' * 300}漂流瓶{'後' * 300}"
    _, text = judge_told(about("漂流瓶", "無關"), entries, told(comment(7, long)))
    line = next(x for x in text.splitlines() if "漂流瓶" in x and "前" in x)
    assert len(line) < 200 and "（2026-12-29）" in text


def test_only_the_coordinators_comments_count(entries):
    other = told(comment(7, "漂流瓶", mark="工程師"))
    assert judge_told(about("漂流瓶", "無關"), entries, other)[0] == ti.NEW


def test_a_paper_is_found_after_another_name_in_the_line(entries):
    topic = about("甲乙", "丙丁", literature=["Green & Jame (2013)"])
    said = told(comment(7, "Orca 讀到 Green & Jame 2013"), comment(8, "Green 2014"))
    code, text = judge_told(topic, entries, said)
    assert code == ti.SUSPECT and "留言 7" in text and "留言 8" not in text


def test_a_comment_is_never_a_repeat_and_does_not_hide_one(entries):
    topic = {**CASES["1830 改名"]["topic"], "keywords": ["漂流瓶", "無關"]}
    code, text = judge_told(topic, entries, told(comment(7, "漂流瓶")))
    assert code == ti.REPEAT and "疑似：#1314 留言 7" in text


def test_five_comments_are_listed_and_the_rest_counted(entries):
    """The rest still hold the topic back: nothing passes that nobody was shown."""
    said = told(
        *(comment(n, "漂流瓶") for n in range(1, 8)), comment(9, "漂流瓶、海報")
    )
    topic = about("漂流瓶", "海報")

    def shown(text):
        listed = [x for x in text.splitlines() if x.startswith("疑似：#1314 留言")]
        return [x.split("留言 ")[1].split("（")[0] for x in listed]

    code, text = judge_told({**topic, "keywords": ["海報", "漂流瓶"]}, entries, said)
    assert code == ti.SUSPECT and shown(text) == ["9", "7", "6", "5", "4"]
    assert "另有 3 則沒列" in text and "漂流瓶 8 則" in text and "疑似 8 筆" in text
    topic["not_same"] = [{"id": i, "why": "不同"} for i in shown(text)]
    code, text = judge_told(topic, entries, said)
    assert code == ti.SUSPECT and shown(text) == ["3", "2", "1"]
    assert "沒列" not in text


@pytest.fixture
def github(monkeypatch):
    """GitHub as a list of the comment pages it gives; the calls it got."""
    calls = []

    def ask(pages, first="exhausted"):
        doc = json.loads((FIXTURES / f"next_{first}.json").read_text(encoding="utf-8"))
        left = list(pages)

        def graphql(text, **fields):
            calls.append((text, fields))
            if "comments(" not in text:
                return doc
            page = left.pop(0)
            if isinstance(page, Exception):
                raise page
            return page

        monkeypatch.setattr(ti, "graphql", graphql)
        return calls

    return ask


def topic_file(tmp_path, topic):
    path = tmp_path / "topic.json"
    path.write_text(json.dumps(topic), encoding="utf-8")
    return str(path)


def test_the_second_page_is_read(github, tmp_path, capsys):
    first, last = comment(1, "別的事"), comment(2, "漂流瓶")
    calls = github([page_of([first], 2, "abc"), page_of([last], 2)])
    path = topic_file(tmp_path, about("漂流瓶", "絕不會出現的詞彙"))
    assert ti.main(["check", path]) == ti.SUSPECT
    out = capsys.readouterr().out
    assert "疑似：#1314 留言 2（" in out and "的留言 2 則都讀了" in out
    assert [fields.get("after") for _, fields in calls[1:]] == [None, "abc"]


ONE = comment(1, "別的事")
CUT_SHORT = {
    "a page fails": [page_of([ONE], 2, "abc"), ti.SourceError("GitHub 沒讀到")],
    "fewer than the total": [page_of([ONE], 2)],
    "more than the total": [page_of([ONE, comment(2, "別的事")], 1)],
    "the same page twice": [page_of([ONE], 2, "abc"), page_of([ONE], 2)],
    "the cursor stands still": [page_of([ONE], 2, "abc"), page_of([ONE], 2, "abc")],
    "no cursor": [page_of([ONE], 2, "")],
    "errors next to data": [{**page_of([ONE], 1), "errors": [{}]}],
    "a null comment": [page_of([ONE, None], 2)],
    "no body": [page_of([{**ONE, "body": None}], 1)],
    "no Issue": [{"data": {"repository": {"list": None}}}],
}


@pytest.mark.parametrize("name", CUT_SHORT)
def test_comments_not_read_to_the_end_are_not_judged(name, github, tmp_path, capsys):
    github(CUT_SHORT[name])
    path = topic_file(tmp_path, about("絕不會出現的詞彙", "也不會出現的詞彙"))
    assert ti.main(["check", path]) == ti.UNJUDGED
    out, err = capsys.readouterr()
    assert "新題" not in out and err and "Traceback" not in err


def test_a_replay_says_whether_it_had_the_comments(tmp_path, capsys):
    path = topic_file(tmp_path, about("絕不會出現的詞彙", "也不會出現的詞彙"))
    doc = json.loads((FIXTURES / "next_exhausted.json").read_text(encoding="utf-8"))
    saved = tmp_path / "saved.json"

    def replay(**more):
        saved.write_text(json.dumps({**doc, **more}), encoding="utf-8")
        code = ti.main(["check", path, "--input", str(saved)])
        return code, capsys.readouterr().out

    code, out = replay()
    assert code == ti.NEW and "沒查 #1314 的留言" in out
    code, out = replay(comments=[SAID["page"]])
    assert code == ti.NEW and "的留言 3 則都讀了" in out and "沒查" not in out
    for short in ([], None, [page_of([ONE], 2, "abc")], [page_of([ONE], 1, "abc")]):
        code, out = replay(comments=short)
        assert code == ti.UNJUDGED and "新題" not in out
    assert ti.main(["check", path, "--offline"]) == ti.NEW
    assert "沒查 #1314 的留言" in capsys.readouterr().out


def test_next_asks_github_once_and_no_comment(github):
    calls = github([])
    ti.main(["next"])
    assert len(calls) == 1 and "comments(" not in calls[0][0]


# --- next -------------------------------------------------------------------------------


def round_(n, state="沒有通過（探索段）", **more):
    known = {"id": f"ZY{n}", "kind": ti.HYPOTHESIS, "round": n, "state": state}
    return ti.entry(**{**known, **more})


BARREN = [round_(96, "通過 → H9"), round_(97), round_(98, "前瞻觀察")]
WAITING = round_(99, "已登記，還沒有結果", id="ZZ1")


def next_step(name, entries=BARREN):
    doc = json.loads((FIXTURES / f"next_{name}.json").read_text(encoding="utf-8"))
    code, lines = ti.next_step(doc, list(entries))
    return code, "\n".join(lines)


def test_no_candidate_prints_the_places_in_order_and_the_stop():
    code, text = next_step("exhausted")
    assert code == 0 and "停手提示：第 97、98 輪" in text
    at = [text.index(place) for place in ti.PLACES]
    assert at == sorted(at) and len(at) == 6
    assert "6. 從績效缺口找外部文獻" in text and "停搜條件" in text


def test_a_product_issue_goes_first():
    code, text = next_step("product")
    assert code == ti.YIELD and "#2002" in text
    assert "#1875" not in text and "#2001" not in text  # research; still waiting


def test_two_open_research_issues_stop_it():
    code, text = next_step("full")
    assert code == ti.FULL and "#1874" in text and "第 135 項" not in text


def test_two_barren_rounds_hold_back_a_new_round_but_not_data():
    code, text = next_step("candidates")
    assert code == ti.STOP
    assert "被停手提示擋住：第 134 項" in text
    assert "不受停手限制的下一項：第 135 項" in text


def test_a_round_that_passed_lifts_the_stop():
    code, text = next_step("candidates", [*BARREN, round_(99, "通過 → H10")])
    assert code == 0 and "停手" not in text and "下一項：第 134 項" in text


@pytest.mark.parametrize(
    "registered",
    [
        WAITING,
        {**WAITING, "state": "登記", "segments": {"exploration": "探索通過"}},
    ],
    ids=["no result yet", "exploration passed"],
)
def test_the_stop_does_not_hold_back_a_round_already_registered(registered):
    """The new round before it only compares itself with ZZ1, and stays held back."""
    code, text = next_step("ongoing", [*BARREN, registered])
    assert code == ti.STOP and "被停手提示擋住：第 134 項" in text
    assert "不受停手限制的下一項：第 136 項" in text


def test_a_registered_round_that_failed_is_held_back_again():
    _, text = next_step("ongoing", [*BARREN, {**WAITING, **round_(99, id="ZZ1")}])
    assert "不受停手限制的下一項：第 135 項" in text


@pytest.mark.parametrize("item", ["第九十九輪的探索段", "ZZ1 的探索段", "第 99 輪 ZZ1"])
def test_the_ways_a_row_names_a_registered_round(item):
    assert ti.ongoing({"item": item}, [WAITING])
    assert not ti.ongoing({"item": f"新一輪：對照{item}"}, [WAITING])


def test_one_barren_round_is_not_two_and_a_waiting_round_does_not_count():
    done = [round_(1, "通過 → H2"), round_(2, "前瞻觀察")]
    assert ti.barren([*done, round_(3, "已登記，還沒有結果")]) == [2]
    assert ti.barren([*done, round_(3, "不登記", kind=ti.CANDIDATE)]) == [3, 2]


def test_a_partial_answer_is_not_judged(entries):
    doc = json.loads((FIXTURES / "next_exhausted.json").read_text(encoding="utf-8"))
    with pytest.raises(ti.SourceError):
        ti.next_step({**doc, "errors": [{}]}, entries)


# --- the index --------------------------------------------------------------------------

EVIDENCE = """# 研究
### 狀態紀錄

| 代號 | 輪 | 狀態 | 日期 | 對母體 t（探索／驗證） | 報告 |
| --- | --- | --- | --- | --- | --- |
| ZZ1 | 99 | 沒有通過（探索段） | 2027-01-02 | 0.10 | [#9010](https://x/9010) |

### 第九十九輪：ZZ1、ZZ2

- 加入本段的 PR（#9001）合併那天是登記日。
- ZZ1 照 Hsu, Li & Tseng (2022) 的做法。
- ZZ2：Tuzel (2010)。
- **ZZ3 不登記**（買進商標變多的，Solo 2001）：同一張表。
- **B 不登記**（商標件數的分母用季底市值，Lazy 1999）：離原文較遠。
- 提問時另外考慮過、沒列的：
  - 漂流瓶（Other 1988），和 ZZ1 不同。

| 代號 | 方向 | 定義 | N／K | 需要的資料 | 起日 |
| --- | --- | --- | --- | --- | --- |
| ZZ1 | 事件 | 新註冊商標多的（見下） | 20／20 | 日線 | 2014-06-30 |
| ZZ2 | 事件 | 不動產占比高的 | 20／20 | 日線 | 2014-06-30 |

**考慮過、不登記的**（不計入累計）
- **ZZ4**（專利的類別數，Late 1977）：多一個選擇。
- ZZ1 每月換倉、近 12 個月：有前視。
- 第 4、5 個：寫不出不同的機制，不湊數。

- 這一條不在清單裡。

## 之後
"""
SOURCES = """# 來源
### 評估過暫不收的來源

[#9020](https://x/9020) 評估過：

| 資料 | 端點 | 為什麼暫不收 |
| --- | --- | --- |
| 漂流瓶的月數列 | 某處 | 停更 |

到達的時間：

| 資料 | 17:30 | 21:12 |
| --- | --- | --- |
| 三大法人 | 有 | 沒有量 |

### 評估過沒有免費來源的資料

[#9021](https://x/9021) 查過：

- **海報的張數**：查無。

## 之後
"""
SMALL = {
    ti.EVIDENCE: EVIDENCE,
    ti.SOURCES: SOURCES,
    "docs/ops/RESEARCH_DB.md": "",
    f"tools/research/{ti.NOTES}": '{"entries": [], "mechanism": {}, "reopen": {}}',
    f"tools/research/{ti.LEDGER}": '{"entries": []}',
}
STAMP = {"created": "2027-01-01T00:00:00Z", "closed": "2027-01-01T02:30:00Z"}


def listed_row(n, item, issues, state="完成", conclusion=None):
    return {
        "row": n,
        "item": item,
        "type": "新一輪",
        "basis": "",
        "state": state,
        "issues": issues,
        "conclusion": conclusion,
    }


@pytest.fixture
def small(tmp_path):
    rows = [
        listed_row(1, "第九十九輪 ZZ1 的探索段", [9010]),
        listed_row(2, "另一題（登記時寫明和 ZZ1 的相關）", [9011]),
        listed_row(3, "還沒開的題目", [], state="候選"),
    ]
    github = {"rows": rows, "issues": {"9001": STAMP, "9010": STAMP, "9011": STAMP}}
    files = {
        **SMALL,
        f"tools/research/{ti.GITHUB}": json.dumps(github, ensure_ascii=False),
        f"tools/research/{ti.LEXICON}": json.dumps(LEXICON, ensure_ascii=False),
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "tools/research" / ti.INDEX).write_text(
        ti.dump(ti.build(tmp_path)), encoding="utf-8"
    )
    return tmp_path


def edit(root, name, old, new):
    path = root / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def errors_after(root, name, old, new):
    edit(root, name, old, new)
    return "\n".join(ti.index_errors(root))


def test_the_index_just_built_is_current(small):
    assert ti.index_errors(small) == []


def test_every_form_of_a_refused_topic_is_read(small):
    built = {e["id"]: e for e in ti.build(small) if e["kind"] == ti.CANDIDATE}
    assert list(built) == ["ZZ3", "第 99 輪 B", "ZZ4", "第 99 輪考慮過 2"]
    # said by the hypothesis it is a variant of
    assert "商標" in ti.concepts(built["第 99 輪考慮過 2"]["mechanism"], LEXICON)


@pytest.mark.parametrize(
    "line",
    [
        "- **ZZ3 之二 不登記**：理由。",
        "- **ZZ5～ZZ7 不登記**（三個）：理由。",
        "ZZ5 不登記：理由。",
        "- **ZZ5** 這一輪不登記：理由。",
    ],
)
def test_a_refused_topic_in_a_form_nobody_reads_fails(small, line):
    after = "- 提問時另外考慮過"
    errors = errors_after(small, ti.EVIDENCE, after, f"{line}\n{after}")
    assert "第 99 輪有讀不出來的不登記" in errors


def test_a_list_of_refused_topics_with_no_item_to_read_fails(small):
    old = "**考慮過、不登記的**（不計入累計）\n"
    errors = errors_after(small, ti.EVIDENCE, old, f"{old}\n1. 專利：理由。\n\n")
    assert "第 99 輪有讀不出來的不登記" in errors


def test_a_list_headed_refused_alone_is_read_too(small):
    old = "**考慮過、不登記的**（不計入累計）"
    assert errors_after(small, ti.EVIDENCE, old, "**不登記的**") == ""


def test_a_code_read_twice_says_how_to_write_it(small):
    new = "- **ZZ4**（專利的類別數）：再提一次。\n- ZZ1 每月換倉"
    errors = errors_after(small, ti.EVIDENCE, "- ZZ1 每月換倉", new)
    assert "ZZ4 重複" in errors and "同 ZZ4：" in errors


def test_a_topic_the_index_lacks_fails(small):
    new = "- **ZZ6 不登記**（買進商標多的）：同一個機制。\n- **B 不登記**"
    assert "ZZ6" in errors_after(small, ti.EVIDENCE, "- **B 不登記**", new)


def test_a_new_round_the_index_lacks_fails(small):
    new = "### 第一輪：ZY1\n\n| 代號 | 方向 | 定義 |\n| --- | --- | --- |\n"
    new += "| ZY1 | 事件 | 買進商標多的 |\n\n## 之後"
    assert "ZY1" in errors_after(small, ti.EVIDENCE, "## 之後", new)
    built = {e["id"]: e for e in ti.build(small)}
    assert built["ZY1"]["state"] == "已登記，還沒有結果"


def test_a_round_nobody_can_read_or_a_mechanism_without_words_fails(small):
    new = "### 第一輪：沒有登記\n\n文字。\n\n## 之後"
    assert "第 1 輪沒有一筆讀得出來" in errors_after(small, ti.EVIDENCE, "## 之後", new)
    errors = errors_after(small, ti.EVIDENCE, "新註冊商標多的", "某物多的")
    assert "ZZ1（第 99 輪）讀不出機制" in errors


def test_a_changed_status_or_a_new_data_verdict_fails(small):
    errors = errors_after(small, ti.EVIDENCE, "| 沒有通過（探索段） |", "| 通過 → H3 |")
    assert "ZZ1" in errors
    new = "- **某資料**：查無。\n- **海報"
    assert "某資料" in errors_after(small, ti.SOURCES, "- **海報", new)


def test_a_table_of_something_else_is_no_verdict(small):
    data = [e for e in ti.build(small) if e["kind"] == ti.DATA]
    assert [e["mechanism"] for e in data] == ["漂流瓶的月數列", "海報的張數"]
    assert [e["conclusion"] for e in data] == ["停更", "查無。"]


def test_a_written_reopening_condition_must_be_in_the_notes(small):
    new = "- **重開的條件**：有新資料。\n- **B 不登記**"
    errors = errors_after(small, ti.EVIDENCE, "- **B 不登記**", new)
    assert "第 99 輪寫了重開的條件" in errors


# no_reopen of 「#1314 第 168 項」 before (3ea95055) and after (cb2bd7f0) the review of
# PR #1998: the first says 「區間含 0」 and gives no number.
ROW_168 = (
    "停在：照事先寫死的表落在不做。限制後的最大回撤淺約 2.8 點、每日標準差低 15.02%、"
    "13.71%，但每日報酬差探索段 −0.034 個百分點（20、60 日區塊的 95% 區間都整段小於 0）、"
    "已用段 −0.024（{}），界線是 −0.017。兩段都是看過的樣本。改成最多 2 份或 3 份、"
    "換 K 或池、只挑回撤淺的窗，或反過來替重複入選的加碼，不重開"
)
BEFORE_168 = ROW_168.format("區間含 0")
AFTER_168 = ROW_168.format(
    "95% 區間 20 日區塊 −0.087～+0.038、60 日區塊 −0.104～+0.055，都含 0，單獨看分不出來"
)


def noted(root, text):
    """The errors once the notes of ZZ1 say this; the index is built again when they may."""
    path = root / "tools/research" / ti.NOTES
    notes = json.loads(path.read_text(encoding="utf-8"))
    notes["reopen"]["ZZ1"] = {
        "conditions": [{"n": 1, "text": "有新資料"}],
        "no_reopen": text,
    }
    path.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
    try:
        built = ti.dump(ti.build(root))
    except ti.SourceError:
        return ti.index_errors(root)
    (root / "tools/research" / ti.INDEX).write_text(built, encoding="utf-8")
    return ti.index_errors(root)


@pytest.mark.parametrize(
    ("text", "sentence"),
    [
        (BEFORE_168, "已用段 −0.024（區間含 0）"),
        ("差是 −0.1，分不出來。區間是 −0.3～+0.1", "差是 −0.1，分不出來"),
        ("區間是 −0.3～+0.1；差是 −0.1，分不出來", "差是 −0.1，分不出來"),
        ("2026-11-24～2026-12-17 分不出來", "2026-11-24～2026-12-17 分不出來"),
    ],
    ids=["168-before", "next-sentence", "previous-clause", "dates"],
)
def test_a_note_that_cannot_tell_without_its_interval_fails(small, text, sentence):
    (error,) = noted(small, text)
    assert "ZZ1" in error and sentence in error and "研究規則第 8 條" in error


@pytest.mark.parametrize(
    "text",
    [
        AFTER_168,
        "探索段分不出來（−0.3～+0.1），已用段的區間也含 0（-0.68%～+0.16%）",
        "兩段都分得出來。改 K 不重開；換池不重開",
    ],
    ids=["168-after", "two-with-intervals", "not-mentioned"],
)
def test_a_note_with_its_interval_or_without_the_words_passes(small, text):
    assert noted(small, text) == []


def test_the_interval_is_asked_of_every_text_in_the_notes(small):
    old, new = '"mechanism": {}', '"mechanism": {"ZZ1": "商標，分不出來"}'
    path = f"tools/research/{ti.NOTES}"
    assert "ZZ1 寫了" in errors_after(small, path, old, new)
    condition = '{"conditions": [{"n": 1, "text": "區間含 0"}]}'
    new = f'"reopen": {{"ZZ3": {condition}}}'
    assert "ZZ3 寫了" in errors_after(small, path, '"reopen": {}', new)


def test_an_absent_value_is_null(small):
    built = {e["id"]: e for e in ti.build(small)}
    assert built["ZZ1"]["reopen"] is None and built["ZZ1"]["no_reopen"] is None
    waiting = built["#1314 第 3 項"]
    assert waiting["hours"] is None and waiting["date"] is None


def test_a_row_that_only_compares_itself_is_not_the_original(small):
    built = {e["id"]: e for e in ti.build(small)}
    assert built["ZZ1"]["issues"] == [9001, 9010] and built["ZZ1"]["hours"] == 5.0


@pytest.mark.parametrize(
    "row", ["| 7 | 少一欄 | 新一輪 | 候選 |", "|8| 多 | 一 | 欄 | 的 | 列 |"]
)
def test_a_row_of_the_wrong_shape_is_named(row):
    good = "| 1 | 題目 | 新一輪 | 依據 | 候選 |\n"
    with pytest.raises(ti.SourceError, match=f"第 {row.strip('| ')[0]} 項"):
        ti.list_rows(good + row)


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


def test_the_replay_compares_a_topic_with_earlier_ones_only(entries, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools/research"))
    import topic_replay

    results = {r["id"]: r for r in topic_replay.replay(entries, LEXICON)}
    assert "X1" not in results  # round 1 has nothing before it
    assert (
        results["BZ3"]["verdict"] == "重複" and "CC3" not in results["BZ3"]["closest"]
    )
    table = topic_replay.table(list(results.values()))
    assert any(x.startswith("| 當時登記的 |") for x in table)


def test_screen_role_changes_the_decision(entries):
    case = CASES["1830 調參"]["topic"]
    topic = dict(case, kind="初篩")
    one = ti.load(ti.INDEX)
    assert judge(topic, one)[0] == ti.UNJUDGED
    assert judge(dict(topic, role="排序"), one)[0] == ti.REPEAT
    other = dict(topic, role="排除")
    assert judge(other, one)[0] == ti.SUSPECT
    assert judge(explained(other, one), one)[0] == ti.NEW
    row = dict(
        next(e for e in one if e["id"] == "CK1"),
        kind=ti.ROW,
        data="初篩",
        mechanism="【排除】" + case["mechanism"],
    )
    assert judge(other, [row])[0] == ti.REPEAT
    assert judge(case, [row])[0] == ti.REPEAT
    assert judge(dict(other, role="補席"), [row])[0] == ti.SUSPECT


def test_screen_requires_frozen_whole_batch_and_never_returns_a_verdict(tmp_path):
    batch = dict(
        batch="batch1",
        decision="https://github.com/YiCheng0608/stock-lab/issues/2004#issuecomment-123",
        base="A",
        size=20,
        days=60,
        validation_seen=True,
        seed=9,
        control="同日同數隨機替換，取整批最大差",
        definitions=[dict(id=x, role="排除", signal=x, direction="低") for x in "ab"],
    )
    row = dict(
        score=2,
        first_delta=1,
        second_delta=2,
        mean_delta=1.5,
        win_rate=0.5,
        drawdown=0.1,
        turnover=0.1,
        coverage=1,
        beat_20d=None,
    )
    results = dict(
        batch="batch1",
        segment="探索段",
        sha256=ti.definition_hash(batch),
        best_random_p95=1,
        results={"a": row, "b": dict(row, first_delta=-1)},
    )
    with pytest.raises(FileNotFoundError):
        ti.screen(tmp_path, "results", results)
    for bad in (
        [],
        batch["definitions"] * 5,
        [dict(batch["definitions"][0], role="其他")],
    ):
        with pytest.raises(ti.SourceError):
            ti.screen(tmp_path, "freeze", dict(batch, definitions=bad))
    assert ti.screen(tmp_path, "freeze", batch)["count"] == 2
    with pytest.raises(FileExistsError):
        ti.screen(tmp_path, "freeze", dict(batch, seed=10))
    for patch in (
        dict(results={"a": row}),
        dict(segment="驗證段"),
        dict(sha256="other"),
        dict(verdict="有效"),
        dict(results={"a": row, "b": dict(row, verdict="通過")}),
    ):
        with pytest.raises(ti.SourceError):
            ti.screen(tmp_path, "results", {**results, **patch})
    saved = ti.screen(tmp_path, "results", results)
    assert saved["nominee"] == "a" and saved["forward_only"]
    assert (
        json.loads((tmp_path / "results.json").read_text())["results"]
        == results["results"]
    )
    with pytest.raises(FileExistsError):
        ti.screen(tmp_path, "results", results)


def test_screen_inventory_and_role_handoff(tmp_path):
    rows = [dict(item="凍結 H2、X4、F2", state="完成", row=160)]
    assert "輪流" in next(iter(ti.directions(rows).values()))
    rows.append(
        dict(item="第一批初篩 H2、X4、F2 輪流取榜與排除", state="進行中", row=170)
    )
    rows[-1]["issues"] = [2004]
    assert len(ti.directions(rows)) == 7
    rows.append(dict(item="【排序】H2/X4/F2", state="等", row=171))
    assert len(ti.directions(rows)) == 6
    for n, folder in enumerate(
        ("864/exploration/X2", "867/explore-x/X4", "944/exploration/F2")
    ):
        path = tmp_path / folder / "picks.csv"
        path.parent.mkdir(parents=True)
        path.write_text(
            "signal_date,rank,exchange,symbol\n"
            + "".join(f"2018-01-01,{i},TWSE,{n}{i}\n" for i in range(1, 21))
        )
    out = ti.coverage(tmp_path)
    assert out["paired_days"] == 1 and out["changed_seats"] == 13
    path.write_text("signal_date,rank,exchange,symbol\n2020-01-02,1,TWSE,001\n")
    with pytest.raises(ti.SourceError):
        ti.coverage(tmp_path)


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"score": 1}, None),
        ({"first_delta": 0}, None),
        ({"second_delta": 0}, None),
        ({"score": 2}, "b"),
        ({"score": float("nan")}, "error"),
        ({"score": True}, "error"),
    ],
)
def test_screen_score_boundary(tmp_path, change, expected):
    batch = dict(
        batch="b",
        decision=DECISION,
        base="H2",
        size=20,
        days=60,
        seed=1,
        control="配對",
        validation_seen=False,
        definitions=[
            dict(id=x, role="排除", signal=x, direction="低", control_only=x == "c")
            for x in "abc"
        ],
    )
    saved = ti.screen(tmp_path, "freeze", batch)
    row = dict(
        score=2,
        mean_delta=3,
        first_delta=1,
        second_delta=1,
        win_rate=0.5,
        drawdown=0.2,
        turnover=0.1,
        coverage=1,
        beat_20d=None,
    )
    payload = dict(
        batch="b",
        segment="探索段",
        sha256=saved["sha256"],
        best_random_p95=1,
        results={
            "a": {**row, **change},
            "b": {**row, **change},
            "c": dict(row, mean_delta=9),
        },
    )
    if expected == "error":
        with pytest.raises(ti.SourceError):
            ti.screen(tmp_path, "results", payload)
    else:
        result = ti.screen(tmp_path, "results", payload)
        assert result["nominee"] == expected and result["forward_only"] is False


@pytest.mark.parametrize("code", ["CP1～CP4", "S3", "C4"])
def test_screen_exit_roles_in_full_index(code):
    entries = ti.load(ti.INDEX)
    original = next(e for e in entries if e["id"] == code)
    topic = about("持有期間", "換股條件", kind="初篩", mechanism=original["mechanism"])
    for role, verdict in (("進出場", ti.REPEAT), ("排序", ti.SUSPECT)):
        found = ti.matches(
            dict(topic, role=role), ti.comparable("初篩", entries), LEXICON
        )
        match = next(m for m in found if m["entry"]["id"] == code)
        assert match["verdict"] == verdict
