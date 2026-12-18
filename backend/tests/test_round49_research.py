"""tools/research/round49_research.py: the registered BL1 (#1523).

The registered numbers (N, K, the window, the start, the segments, the
thresholds, the 50 groups, the switches) are asserted as written in
docs/spec/evidence.md 第四十九輪：BL1.  The member codes, m_ig, the io tables
and U, the switches, grp_ret_20, w_dn, dn_ret_20, the order, the account and
the listed parts are checked on hand-made bars, members and tables (made-up
numbers, never the research DB's; the expected ones worked out in the test);
the gate ("each once"), the refusals and the reports run on a synthetic copy
on a compressed calendar (``compressed``): the segments, the floors and the
switch tables are moved into the fixture's sessions, everything else is the
registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import re
import shutil
import sqlite3
import sys
import weakref
from array import array
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    IngestionRun,
    Instrument,
    IoFlow,
    IoSector,
    MarketBar,
    RawPayload,
)
from app.strategies import levels

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1523#issuecomment-1"


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("exit_research")
ex = _tool("explore_research")
im = _tool("industry_members")
ms = _tool("mainstream_research")
r7 = _tool("round7_research")
r10 = _tool("round10_research")
r13 = _tool("round13_research")
r14 = _tool("round14_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r43 = _tool("round43_research")
tool = _tool("round49_research")
NAMES = ("BL1",)
OLD, NEW = "transactions_purchaser", "use_purchaser"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), 46, 47, 48)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bl1 = h["BL1"]
    assert bl1["engine"] == "portfolio" and bl1["rule"] == "daily"
    assert (bl1["top"], bl1["hold"], bl1["window"], bl1["min_valid"]) == (20, 20, 20, 5)
    assert bl1["groups"] == 50
    assert bl1["start"] == ("date", date(2013, 2, 1))
    assert bl1["short"] == "cash, not filled" and bl1["weight"] == "1/N"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        49,
        1,
        96,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.470
    assert round(ex.validation_min_t(96), 3) == 3.470
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "31ac51d0" and tool.DESIGN == "1523"
    assert tool.DECISION.endswith("issues/1519#issuecomment-7630705134")
    assert tool.FIRST_SIGNAL == date(2013, 2, 1)
    assert tool.MIN_LOTS == 1000.0 and tool.WINDOW == 20
    assert tool.MIN_VALID == r13.MIN_VALID == 5
    assert tool.CAPITAL_REDUCTION is True
    assert tool.BLOCK_CELLS == {OLD: 52 * 63, NEW: 63 * 63}
    assert tool.MAP_SHA256 == ex.file_sha256(tool.MAP_PATH)
    assert tool.REGISTERED_DAYS == {"exploration": 1695, "validation": 1153,
                                    "strict": 1156, "no_table": 539}  # fmt: skip
    assert tool.REGISTERED_SWITCH_COUNTS == {"exploration": 4, "validation": 4}
    assert tool.REGISTERED_YEARS["2014"] == (548, 525.5, 314.5, 19.5, 2.5, 32)
    assert tool.WHOLE_YEARS == (
        *map(str, range(2014, 2020)),
        *map(str, range(2020, 2024)),
    )
    assert tool.REGISTERED_BLOCK["zero_columns"] == ["SB"]
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    columns = set(IoFlow.__table__.columns.keys())
    assert {*tool.FLOW_FIELDS, tool.BASIS_FIELD} <= columns
    assert set(tool.SECTOR_FIELDS) <= set(IoSector.__table__.columns.keys())
    assert {"run_type", "request_key", "metadata_json", "status"} <= set(
        IngestionRun.__table__.columns.keys()
    )
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.fill_days is r14.fill_days
    assert tool._fillable is r33._fillable
    assert tool.simulate_with_cash is r43.simulate_with_cash
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.momentum_20 is r7.momentum_20
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.m1_groups is r13.m1_groups
    assert "universe" in tool.signal_day.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert {"read_members", "build_context"} <= set(tool.load.__code__.co_names)
    assert {"snapshot_on", "instrument_on", "group_of", "REMAP_2023"} <= set(
        tool.members_on.__code__.co_names
    )
    assert {"members_problems", "map_problems", "io_problems"} <= set(
        tool.data_problems.__code__.co_names
    )
    assert "simulate_with_cash" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    ranked = inspect.getsource(tool.ranked)
    assert "pr.ranking_key(" in ranked and "pr.tie_break(" in ranked
    assert "spearman" in tool._own.__code__.co_names


def test_the_50_groups_as_registered():
    """「產品列對到產業」: 52 products and 63 sectors fold into the same 50."""

    groups = tool.GROUPS
    assert len(tool.SECTORS) == 63 and len(groups) == 50
    assert tool.SECTORS == tuple(
        json.loads(tool.MAP_PATH.read_text(encoding="utf-8"))["sectors"]
    )
    old = tool.row_groups(OLD)
    new = tool.row_groups(NEW)
    assert list(old) == [f"{k:02d}" for k in range(1, 53)]
    assert list(new) == [f"{k:02d}" for k in range(1, 64)]
    assert set(old.values()) == set(new.values()) == set(groups)
    assert old["07"] == old["08"] == "CB" and old["22"] == old["23"] == "CP"
    assert (old["38"], old["39"], old["40"], old["44"], old["45"]) == (
        "G",
        "H",
        "I",
        "K",
        "L",
    )
    assert (old["47"], old["50"], old["52"]) == ("N", "Q", "S")
    assert (old["25"], old["26"], old["32"], old["37"]) == ("CR", "CS", "CY", "F")
    assert (old["01"], old["06"], old["09"], old["21"], old["24"]) == (
        "AA",
        "CA",
        "CC",
        "CO",
        "CQ",
    )
    assert (old["41"], old["43"], old["46"], old["48"], old["49"], old["51"]) == (
        "JA", "JC", "M", "O", "P", "R",
    )  # fmt: skip
    assert (new["01"], new["39"], new["63"]) == ("AA", "H", "S")
    assert {tool.group_of_sector(s) for s in ("HA", "HE")} == {"H"}
    assert tool.group_of_sector("CB") == "CB" and tool.group_of_sector("SB") == "S"


def _swap(key: str, value):
    return {"BL1": {**tool.HYPOTHESES["BL1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1523 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    products = {**tool.OLD_PRODUCTS, "32": "CX"}
    switches = (*tool.SWITCHES[:-1], (date(2026, 1, 5), 2023, NEW))
    strict = (*tool.STRICT_SWITCHES[:-1], (date(2026, 1, 5), 2023, NEW))
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.467),
        # the tables, their fields, the manifest, the kinds
        (tool, "FLOW_TABLE", "io_flow"),
        (tool, "FLOW_FIELDS", tool.FLOW_FIELDS[:-1]),
        (tool, "BASIS_FIELD", "basis"),
        (tool, "SECTOR_TABLE", "io_sector"),
        (tool, "SECTOR_FIELDS", tool.SECTOR_FIELDS[:-1]),
        (tool, "MANIFEST_TABLE", "runs"),
        (tool, "MANIFEST_TYPE", "io"),
        (tool, "MANIFEST_KEY", "io:{edition}:{year}:{kind}"),
        (tool, "MANIFEST_FIELDS", ("file_date",)),
        (tool, "EDITION", "basic"),
        (tool, "OLD_KIND", "supply"),
        (tool, "NEW_KIND", "supply"),
        (tool, "OLD_LAST_YEAR", 2016),
        (tool, "NEW_FIRST_YEAR", 2016),
        (tool, "KIND_RULE", "supply too"),
        # the 50 groups, the block, its cells
        (tool, "SECTORS", tool.SECTORS[:-1]),
        (tool, "MERGED", {**tool.MERGED, "S": ("SA", "SB")}),
        (tool, "OLD_PRODUCTS", products),
        (tool, "NEW_ROWS", {**tool.NEW_ROWS, "63": "SB"}),
        (tool, "GROUP_RULE", "by position"),
        (tool, "GROUPS", tool.GROUPS[::-1]),
        (tool, "BLOCK_RULE", "by position"),
        (tool, "BLOCK_CELLS", {OLD: 3275, NEW: 3969}),
        # the switches by both dates, the refusals
        (tool, "SWITCHES", switches),
        (tool, "SWITCH_RULE", "data_as_of"),
        (tool, "STRICT_SWITCHES", strict),
        (tool, "STRICT_RULE", "file_date itself"),
        (tool, "STRICT_LOOKAHEAD", 10),
        (tool, "TABLE_RULE", "blanks filled"),
        # the map, the members, the codes, REMAP_2023 and the member table
        (tool, "MAP_NAME", "map.json"),
        (tool, "MAP_SHA256", "0" * 64),
        (tool, "MEMBER_RULE", "every code"),
        (tool, "REASON_RULE", "one reason"),
        (ms, "MEMBERS_SHA256", "0" * 64),
        (ms, "REMAP_2023", {**ms.REMAP_2023, "8454": ("36", "30")}),
        (ms, "REMAP_BEFORE", "2023-07-04"),
        (ms, "VERSION", 2),
        # momentum_20, grp_ret_20, w_dn, dn_ret_20, the ties
        (tool, "WINDOW", 19),
        (r7, "VERSION", 2),
        (tool, "MIN_VALID", 4),
        (tool, "GROUP_RETURN_RULE", "equal weights"),
        (tool, "DOWNSTREAM_RULE", "own groups kept"),
        (tool, "SAME_RULE", "float ties"),
        # the order, N, K, 1/N, the benchmark, the sub-population
        (tool, "ORDER", "small first"),
        (tool, "RANK_KEY", "up_ret_20"),
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("window", 19)),
        (tool, "HYPOTHESES", _swap("min_valid", 4)),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the grouped"),
        (tool, "SUBSET", "subset"),
        (tool, "SUBSET_RULE", "the first 40"),
        (tool, "FILL_RULE", "a fill of the population"),
        # the tools imported
        (r43, "VERSION", 2),
        (r43, "NO_CASH_COST", 0.0),
        (r43, "NO_CASH_RULE", "a buy of cost 0 counts"),
        (r42, "VERSION", 3),
        (r14, "VERSION", 2),
        (r33, "VERSION", 2),
        (ex, "VERSION", 3),
        (r13, "VERSION", 2),
        (r10, "VERSION", 2),
        (r37, "VERSION", 4),
        # 第 9 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2013, 1, 2)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2013, 1, 2)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by T's segment"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "m1": "another"}),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "strict": "another"}),
        (tool, "ELECTRONICS", ("CR",)),
        (tool, "NOT_INDUSTRIES", ("07", "13")),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "strict": 1155}),
        (tool, "REGISTERED_SWITCH_COUNTS", {"exploration": 5, "validation": 4}),
        (tool, "REGISTERED_YEARS", {**tool.REGISTERED_YEARS, "2018": (460, 447.5, 262, 13.5, 1, 32)}),
        (tool, "REGISTERED_YEAR_KEYS", tool.REGISTERED_YEAR_KEYS[:-1]),
        (tool, "WHOLE_YEARS", ("2018", "2019")),
        (tool, "ASKED_KEYS", ("population",)),
        (tool, "REGISTERED_BLOCK", {**tool.REGISTERED_BLOCK, "zero_columns": []}),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "可以公開"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (tool, "DAYS_RULE", "the panel's sessions"),
        (tool.r5, "VERSION", 2),
        (tool.r15, "VERSION", 2),
        (tool.r48, "VERSION", 2),
        (tool, "SOURCE_NOTE", "另一個出處"),
        # common
        (tool, "MIN_LOTS", 500),
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "from 2007"),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "MIN_T", 1.96),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 97),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # evidence.md 開頭「還原」
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the raw prices"),
        (pr, "REDUCTION_FIELDS", (("停止買賣前收盤價格",), ("恢復買賣參考價",))),
        (pr, "REDUCTION_RULE", "the close before ÷ the reference"),
        (pr, "REDUCTION_REASONS", ("capital_reduction",)),
        (pr, "REDUCTION_TABLE", "halts"),
    ):  # fmt: skip
        if name == "EXCLUSIONS_PATH":
            other_exclusions.write_bytes(research.EXCLUSIONS_PATH.read_bytes() + b"\n")
        try:
            with monkeypatch.context() as m:
                m.setattr(module, name, value)
                assert tool.definitions_sha256() != before, (module.__name__, name)
        finally:
            other_exclusions.unlink(missing_ok=True)
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members", "--min-free-gb",
        "--coverage-only", "--hypotheses", "--exploration-report", "--exploration-sha256",
        "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master 510e4565 (#1523's start): test_round48_research's
# FROZEN and round48_research 第 1 版 as merged (PR #1508).  forward_watch's
# F2, P2 and A1 rows read round10, round15 and round17; BL1 reads round43
# (simulate_with_cash), round42 (reduction_adjusted), round14
# (segment_window, fill_days), round33 (_fillable), round7 (momentum_20),
# round13 (m1_groups), mainstream_research (the members), round10
# (overlap_summary), round37 (reduction_summary) and explore_research (the
# loading, the population).
FROZEN = {
    "explore_research": (2, "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"),
    "trade_research": (1, "80329d4669123683783a2153a132931fe90eecfbbe8fbfa382cfed345d8cfbfb"),
    "mainstream_research": (1, "5e776480b0fa7d023c9f217671c856ac81ea8d4115d7ff94aac7446a263371f2"),
    "round4_research": (1, "2fa7f1826fc1b1b962eb63b45b6a238122d74fd4912e0a14c8eed0a0cf63aa56"),
    "round5_research": (1, "a3409f1b9dd24a8e32c04148f5d1e36a5e8282e96df975bd0b36a21101993d75"),
    "round6_research": (1, "b8e1eb89a20b9ea97db4d6ba38a1461d5ff5bf05b26eb9619c353db7020ac51e"),
    "round7_research": (1, "180c21a4307b5cfd16db0b246478f5da3406a9779b0956dfc13cb32dc0cd47d7"),
    "round8_research": (1, "cd00cd2d201893370ec706168af5a30cb8e1e684c47ba30fc91356447876d757"),
    "round9_research": (1, "1a79970f76ed6e92884000623ab38e61eae3f201ff10a457d5dead96b5858680"),
    "round10_research": (1, "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9"),
    "round11_research": (1, "5c326147823f78ca203db3b127b6369a63305e3b62839479bf39f2ac161b67bb"),
    "round12_research": (1, "12f24befd44c279118ade14460c722f968849a00c48a27b4def7690ca3f0954f"),
    "round13_research": (1, "cb2415931db08b31d37318b164056bd30c35c9ff53b6d01627c54c7bab88bc21"),
    "round14_research": (1, "3c8cf489dd99778e71d29215b1bd7e8b8d63607c902500c9e9ac122bbe0a0044"),
    "round15_research": (1, "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e"),
    "round16_research": (1, "28c4651b1574b8ecc3cd60757c067322532c3ddf62d27291c6e5579ac4016edc"),
    "round17_research": (1, "505666ec2537fdb6b77086ce6b633bd6b58b4a61de8b7aa5f6213ef18d4c95df"),
    "round18_research": (1, "5e840aa8361f40ae87e783caa907b86ea5daafbd02c741e5aeb50df8a25adc73"),
    "round19_research": (1, "f54483a3ad84d6a3d97215bdfb64834c8b94d175effab458795a49ff3def233e"),
    "round20_research": (1, "c0274f4166204624fe02a090adaf95d81688c869049bc362620cfca04436f854"),
    "round21_research": (1, "2c8d393563383ff5bc4376e0fdb7ebbc4df435074c4cf4c7b9fadf48a5984220"),
    "round22_research": (1, "c678bfcb6acb7f1b72470ffeea3f14afe9b254359db508357346180d0fdfdb47"),
    "round23_research": (1, "0aa26f8290aded954b67122053228285d0b8cb9ea5ebb321211d44caadf835c2"),
    "round24_research": (1, "c14a6fdbbde1674ec23b7ad7a0a3a0066bbd30a1405225f927d6d94887f04b64"),
    "round25_research": (1, "c3ce6509ee7f35c3173a8b112373b13697a2cea5ddac893bcab2a2d9d58c8f6b"),
    "round26_research": (1, "8501bf1b8127c7ab6eaf8fecb977f62fd2ca069ffbd59dd2ac2f47b2c11d3319"),
    "round28_al1_research": (1, "a34ed3093b2572b2923531d92c27eb743a1a20ed855517b4ab4232828fa3190c"),
    "round28_al2_research": (1, "70bad8634aaaa307abf022b3ffed0e3c4db825f995ee40d3115183f4b5209e80"),
    "round29_research": (1, "20c7b0062e703caf16de672fc8a294419e5164e0ac263defcca54d0c8a2ccb75"),
    "round30_research": (1, "fd3833bfcd1104e2dda9c60197c78b510b0ac3eff7e671a6b3875df20b664140"),
    "round32_research": (1, "cf612911b4ffde1fbe3d93473af640989cf946a4007ed479a0a1a20f98c37eef"),
    "round33_research": (1, "465a197ea5921642d667c9040f4bf3f38ae06fb2a6ab94ca44839859db9bd644"),
    "round34_research": (1, "737845ea9d23531bc11c7e72caf45e717fb8a766c4d37af2c637522764cab90c"),
    "round37_research": (3, "c9a76aa0268158bb8aa27a1efcb995976893e74927b8c5ec601ff6dbd3a2c1d2"),
    "round39_research": (1, "e8220349c0ef41c074ce6e6acb32e94a6d0bd7c1edf53b7aaefe85bdf6b66f79"),
    "round40_research": (1, "820f57e4a3538a2e29e84d8bcaad16df48c5e046dd8925491fc9c83d11e7de79"),
    "round41_research": (1, "8a47f430aca0c639ef21edfbc013245e7e7813bb813d7b5249fa5b9cb8ed639d"),
    "round42_research": (2, "c777acde6906ff02f85db4f172e244a5bf5ce93710f0329e6482556c1055b51b"),
    "round43_research": (1, "5249d5942578ba68afc2dd12fd76ef37236500616e2c6cc014a3e7fcc8739d19"),
    "round46_research": (1, "88248b235dc7d608e6c4c313c30088196244c6d9ad3237eddc6015ba54e30385"),
    "round47_research": (1, "3236614c5f4c5cbf2445d0fdbd9b4e546463a1d3f832f77ab9e35cdee81f7b26"),
    "round48_research": (1, "66dcd53d930bd2ffb24632dcc9ab8dc855c31f7771da19183fc3d1839b50646a"),
    "model_research": (1, "8491925d223f5c1f5fcf997c07b6605964033fdebb97b7ce22c75417264270b2"),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


def unfrozen(folder: Path, frozen, own: str, own_round: int) -> list[str]:
    """The research entries in ``folder`` that break FROZEN: a frozen one
    gone, or one not frozen whose ``ROUND`` is not above ``own_round``
    (#1264 決定 7412127167)."""

    entries = {
        path.stem: path.read_text(encoding="utf-8")
        for path in folder.glob("*_research.py")
        if "def definitions_sha256" in path.read_text(encoding="utf-8")
    }
    found = set(entries) - {own}
    problems = [f"{name} is gone" for name in sorted(set(frozen) - found)]
    for name in sorted(found - set(frozen)):
        match = re.search(r"^ROUND = (\d+)", entries[name], re.MULTILINE)
        if match is None or int(match.group(1)) <= own_round:
            problems.append(f"{name} is not frozen")
    return problems


def test_every_other_research_tool_is_frozen():
    folder = ROOT / "tools" / "research"
    assert unfrozen(folder, FROZEN, "round49_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "mainstream_research", "round7_research", "round13_research",
     "round14_research", "round33_research", "round42_research", "round43_research"],
)  # fmt: skip
def test_the_tools_bl1_reads_are_the_ledgers(name):
    """AC-1: the hashes BL1 reads are the ones in the public ledger."""

    entries = json.loads(
        (ROOT / "tools" / "research" / "explore_ledger.json").read_text(
            encoding="utf-8"
        )
    )["entries"]
    module = sys.modules.get(name) or _tool(name)
    found = {
        e["definitions_sha256"]
        for e in entries
        if e.get("tool", "explore_research") == name
        and e.get("version") == module.VERSION
    }
    assert found == {module.definitions_sha256()}


RANKING_KEY_SHA256 = "65054614e007a2baa499baa6253d01e411b9b6f7b24d2acc0d50107d000291e0"


def test_the_ranking_key_is_unchanged():
    import ast

    path = ROOT / "tools" / "research" / "portfolio_research.py"
    source_text = path.read_text(encoding="utf-8")
    node = next(
        n
        for n in ast.parse(source_text).body
        if isinstance(n, ast.FunctionDef) and n.name == "ranking_key"
    )
    source = ast.get_source_segment(source_text, node)
    assert hashlib.sha256(source.encode("utf-8")).hexdigest() == RANKING_KEY_SHA256


def test_the_docs_tool_section_says_what_the_code_judges():
    """The degenerate cases, notes and limits in the tool section are the
    code's own strings, and coverage.md／summary.md print the same (PR #913
    review)."""

    doc = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    section = doc.split("**第四十九輪 BL1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[7:]):
        assert note[2:] in section, note
    assert tool.SOURCE_NOTE in section
    assert f"`VALIDATION_MIN_T`＝{r5_threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.470 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round49_research.py" in section
    assert "本輪 1 個、累計 96 個" in section
    rules = doc.split("#### 第四十九輪實作釋義", 1)[1].split("## 隔夜美股條件研究", 1)[
        0
    ]
    assert "**換表看 `available_date`**" in rules and "**一檔屬於幾個組**" in rules


def r5_threshold(value: float) -> str:
    return tool.threshold(value)


# --- hand-made bars, members and tables --------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2018, 1, 1), 60)  # 2018-01-01 is a Monday
T = 30  # a signal date's index (bars from 0, more than 20 before it)
D = SESSIONS


def series(iid, closes, sessions=SESSIONS, suspended=(), volume=2_000_000.0):
    """One instrument's bars on ``sessions`` (None: no bar that session)."""

    item = lib.Series(iid)
    item.suspended.append(0)
    stopped = 0
    for k, close in enumerate(closes):
        if close is None:
            continue
        day = sessions[k]
        item.position[day] = len(item.dates)
        item.dates.append(day)
        item.session.append(k)
        for name in ("open", "high", "low", "close"):
            getattr(item, name).append(close)
        item.volume.append(volume)
        item.scale.append(1.0)
        stopped += k in suspended
        item.suspended.append(stopped)
    return item


def moving(iid, r, at=T, count=60, **kw):
    """Bars whose momentum_20 on ``at`` is ``r`` (10 before ``at − 19``,
    10·(1 + r) from it)."""

    closes = [10.0 if k < at - 19 else 10.0 * (1 + r) for k in range(count)]
    return series(iid, closes, **kw)


def member(i: int, code: str, exchange: str = "TWSE", day: date = D[0], symbol=None):
    label = im.GROUP_LABELS[exchange][code]
    return ms.Member(exchange, code, label, im.group_id(label), symbol or f"S{i}",
                     im.retroactive(exchange, code, day.isoformat()))  # fmt: skip


def table_of(u, year=2015, kind=OLD) -> object:
    table = tool.Table(year, kind)
    table.u = u
    return table


def hand_ctx(items, rows, u, sessions=SESSIONS, snapshots=None, starts=None,
             strict_starts=None, tables=None, quote=None, symbols=None):  # fmt: skip
    """A context of hand-made series, member rows [(id, code)] on the first
    session and one table's U."""

    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    symbols = symbols or {i: ("TWSE", f"S{i}", "") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    if snapshots is None:
        snapshots = {sessions[0]: [member(i, code) for i, code in rows]}
    groups = ms.build_context(SimpleNamespace(panel=panel), snapshots)
    tables = tables or {(2015, OLD): table_of(u)}
    io = tool.Io(
        tables=tables,
        starts=starts or {key: sessions[0] for key in tables},
        strict_starts=strict_starts or {key: sessions[0] for key in tables},
    )
    return SimpleNamespace(
        panel=panel, groups=groups, io=io, sector_map=tool.read_map(), seconds=Counter(),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        members_read={},
    )  # fmt: skip


def plan(ctx, first, last=None, **kw):
    """BL1 on the signal dates ``first − 1`` .. ``last − 1``."""

    return tool.plan_bl1(ctx, tool.HYPOTHESES["BL1"], first, last or first, **kw)


def comp(*pairs):
    return tuple(sorted((g, Fraction(w)) for g, w in pairs))


def test_the_codes_fold_into_the_groups_by_hand():
    """「股票對到組」「一檔屬於幾個組」: the sectors summed by group; two codes
    of one snapshot averaged; an unmapped code not counted; a code twice
    once."""

    m = tool.read_map()
    assert tool.composition(frozenset({"15"}), m) == comp(("H", 1))
    assert tool.composition(frozenset({"17"}), m) == comp(("K", 1))
    assert tool.composition(frozenset({"14"}), m) == comp(("F", "1/2"), ("L", "1/2"))
    assert tool.composition(frozenset({"26"}), m) == comp(("CR", "1/2"), ("CS", "1/2"))
    # 24 CR 1 and 25 CS 1: each 1/2
    assert tool.composition(frozenset({"24", "25"}), m) == comp(
        ("CR", "1/2"), ("CS", "1/2")
    )
    # 24 and 26: CR (1 + 1/2) / 2, CS 1/4
    assert tool.composition(frozenset({"24", "26"}), m) == comp(
        ("CR", "3/4"), ("CS", "1/4")
    )
    # an unmapped code (20) is not counted: 15 alone
    assert tool.composition(frozenset({"15", "20"}), m) == comp(("H", 1))
    assert tool.composition(frozenset({"15", "07"}), m) == comp(("H", 1))
    assert tool.composition(frozenset({"20"}), m) is None
    assert tool.reason_of(frozenset({"20"}), m) == "unmapped"
    assert tool.reason_of(frozenset({"20", "80"}), m) == "unmapped"
    assert tool.reason_of(frozenset({"80"}), m) == "not_industries"
    assert tool.reason_of(frozenset({"99"}), m) == "other_code"
    # the weights sum to 1 exactly
    for code in m.codes:
        assert sum(w for _g, w in m.codes[code]) == 1, code
    # a code twice in one snapshot is one code
    items = [moving(1, 0.1)]
    ctx = hand_ctx(items, [(1, "15"), (1, "15"), (1, "24")], {})
    _snapshot, holdings = tool.members_on(ctx.groups, D[T])
    assert holdings[1].codes == frozenset({"15", "24"})
    d = tool.signal_day(ctx, T)
    assert d.comps[1] == comp(("H", "1/2"), ("CR", "1/2"))


def test_remap_2023_puts_the_code_back_and_matches_group_members():
    """M1 第三次更正: a TWSE 36 row before 2023-07-03 is its old 18 (G), after
    it 36 (JC); the members are group_members' own."""

    days = weekdays(date(2023, 6, 1), 60)
    before, after = date(2023, 6, 1), date(2023, 7, 31)
    snapshots = {
        before: [
            member(1, "36", day=before, symbol="8454"),
            member(2, "24", day=before),
        ],
        after: [member(1, "36", day=after, symbol="8454"), member(2, "24", day=after)],
    }
    items = [series(i, [10.0] * 60, sessions=days) for i in (1, 2)]
    symbols = {1: ("TWSE", "8454", ""), 2: ("TWSE", "S2", "")}
    ctx = hand_ctx(items, [], {}, sessions=days, snapshots=snapshots, symbols=symbols)
    m = ctx.sector_map
    for day, code, groups in ((days[15], "18", comp(("G", 1))),
                              (days[45], "36", comp(("JC", 1)))):  # fmt: skip
        assert (day < date(2023, 7, 3)) == (code == "18")
        _s, holdings = tool.members_on(ctx.groups, day)
        assert holdings[1].codes == frozenset({code})
        assert holdings[1].remapped == (code == "18")
        assert tool.composition(holdings[1].codes, m) == groups
        found, _retro, _remapped = ms.group_members(ctx.groups, day)
        owners: dict[int, set] = {}
        for group_id, ids in found.items():
            for i in ids:
                owners.setdefault(i, set()).add(group_id)
        assert {i: set(h.group_ids) for i, h in holdings.items()} == owners


def u_example():
    """U of the groups CR, CS, CA, CO, K (made-up numbers)."""

    return {
        "CR": {"CR": 50.0, "CS": 30.0, "CA": 10.0, "CO": 7.0},
        "CS": {"CR": 40.0, "CS": 11.0, "CA": 20.0, "K": 5.0},
        "CA": {"CA": 9.0, "CR": 3.0, "CS": 6.0, "CO": 2.0},
        "CO": {"CA": 0.0, "CO": 4.0},
    }


# ids: 1..4 code 24 (CR), 5 code 26 (CR ½ CS ½), 6..9 code 25 (CS), 10..13 code
# 01 (CO, 4 members), 14..18 code 02 (CA), 19 code 17 (K, 1 member), 20 code
# 20 (unmapped), 21 not in the snapshot
CODES = {**{i: "24" for i in range(1, 5)}, 5: "26", **{i: "25" for i in range(6, 10)},
         **{i: "01" for i in range(10, 14)}, **{i: "02" for i in range(14, 19)},
         19: "17", 20: "20"}  # fmt: skip
RETURNS = {i: round(0.01 * i - 0.05, 2) for i in range(1, 22)}


def example_ctx(**kw):
    items = [moving(i, RETURNS[i]) for i in range(1, 22)]
    return hand_ctx(items, sorted(CODES.items()), u_example(), **kw)


def expected_returns():
    r = RETURNS
    cr = (r[1] + r[2] + r[3] + r[4] + 0.5 * r[5]) / 4.5
    cs = (r[6] + r[7] + r[8] + r[9] + 0.5 * r[5]) / 4.5
    ca = sum(r[i] for i in range(14, 19)) / 5
    return {"CR": cr, "CS": cs, "CA": ca}


def test_grp_ret_20_by_hand():
    """第 2 點: m_ig-weighted; 5 is in CR and CS; CO has 4 valued members and
    no return, CA 5 and one; K 1."""

    ctx = example_ctx()
    d = tool.signal_day(ctx, T)
    expected = expected_returns()
    assert set(d.returns) == set(expected)
    for g, value in expected.items():
        assert d.returns[g] == pytest.approx(value), g
    assert d.momentum[1] == pytest.approx(RETURNS[1])
    assert d.reasons == {20: "unmapped", 21: "not_in_members"}
    assert set(d.population) == set(range(1, 22))


def test_w_dn_and_dn_ret_20_by_hand():
    """第 3、4 點: the own groups excluded (5's CR and CS both, not in the
    denominator); a group without a return dropped and the rest
    renormalised; a g whose rest is 0 makes it missing."""

    ctx = example_ctx()
    d = tool.signal_day(ctx, T)
    e = expected_returns()
    values, found = tool.values_of(d, ctx.io.on(D[T]))
    # 1 (CR): CS 30, CA 10, CO 7 dropped (no return)
    assert values[1] == pytest.approx((30 * e["CS"] + 10 * e["CA"]) / 40)
    assert found[1].dropped and not found[1].zero
    # 5 (CR ½, CS ½): CR's row without CR, CS: CA 10 (CO dropped); CS's row
    # without CR, CS: CA 20 (K dropped): ½·CA + ½·CA
    assert values[5] == pytest.approx(e["CA"])
    # 6 (CS): CR 40, CA 20 (K dropped)
    assert values[6] == pytest.approx((40 * e["CR"] + 20 * e["CA"]) / 60)
    # 14 (CA): CR 3, CS 6 (CO dropped)
    assert values[14] == pytest.approx((3 * e["CR"] + 6 * e["CS"]) / 9)
    # 10 (CO): CA 0 is the rest: missing; 19 (K): no row: missing
    assert 10 not in values and found[10].zero and 19 not in values and found[19].zero
    assert 20 not in values and 21 not in values  # no group
    # one composition, one value, exactly
    assert values[1] == values[2] == values[3] == values[4]
    assert values[6] == values[7] == values[8] == values[9]
    w = tool.downstream(comp(("CR", 1)), e, u_example())
    assert w.value == pytest.approx(values[1])


def test_a_g_whose_rest_is_0_leaves_the_name_missing_not_renormalised():
    """統籌開單時決定 (第 4 點): one own g of two with a rest of 0 makes
    dn_ret_20 missing; m_ig is not renormalised onto the other g."""

    u = {"CR": {"CA": 5.0}, "CO": {"CR": 0.0}}
    returns = {"CA": 0.1, "CR": 0.2}
    found = tool.downstream(comp(("CR", "1/2"), ("CO", "1/2")), returns, u)
    assert found.value is None and found.zero
    found = tool.downstream(comp(("CR", 1)), returns, u)
    assert found.value == pytest.approx(0.1)


def test_the_list_by_hand_large_first_and_ties_by_the_hash():
    """第 5 點: dn_ret_20 large first, the members of one composition tied
    and ordered by sha256(<T>:<id>); the missing ones not in the list."""

    ctx = example_ctx()
    on = plan(ctx, T + 1)
    e = expected_returns()
    by = {1: (30 * e["CS"] + 10 * e["CA"]) / 40, 5: e["CA"],
          6: (40 * e["CR"] + 20 * e["CA"]) / 60, 14: (3 * e["CR"] + 6 * e["CS"]) / 9}  # fmt: skip
    groups = {1: [1, 2, 3, 4], 5: [5], 6: [6, 7, 8, 9], 14: list(range(14, 19))}
    order = sorted(by, key=lambda k: -by[k])
    expected = []
    for k in order:
        expected += sorted(groups[k], key=lambda i: pr.tie_break(D[T], i))
    assert on.picks == {T + 1: expected}
    assert on.subset == {T + 1: expected}
    assert on.population[T + 1] == list(range(1, 22))
    year = on.years["2018"]
    assert (year["valued"], year["listed"], year["grouped"]) == (14, 14, 19)
    assert (year["unmapped"], year["not_in_members"], year["zero_left"]) == (1, 1, 5)
    assert year["electronics"] == 9 and year["dropped"] == 19 - 5  # CO 4 and K 1 not
    assert on.short == [(D[T].isoformat(), 14)]
    assert on.rows[0]["valued"] == 14
    assert on.rows[0]["dn_ret_20"] == f"{by[order[0]]:.10f}"


def flat_group(ids, code, r=0.05):
    return [moving(i, r + 0.001 * i) for i in ids], [(i, code) for i in ids]


def test_25_valued_names_take_the_first_20_and_15_leave_5_in_cash():
    """第 5 點, 實作釋義「退化情況」: of 25 valued names the first 20; of 15
    the 15 (the account buys 15 of 20 shares, 5/20 cash), no missing name
    fills it."""

    a, rows_a = flat_group(range(1, 26), "24")  # CR, 25 valued
    b, rows_b = flat_group(range(26, 31), "25")  # CS, the CR names' customers
    c, rows_c = flat_group(range(31, 36), "02")  # CA
    u = {"CR": {"CS": 1.0}, "CS": {"CR": 1.0}, "CA": {"CO": 1.0}}
    ctx = hand_ctx(a + b + c, rows_a + rows_b + rows_c, u)
    on = plan(ctx, T + 1)
    assert len(on.picks[T + 1]) == 20 and set(on.picks[T + 1]) <= set(range(1, 26))
    assert len(on.subset[T + 1]) == 30  # CA's names are missing (CO, no return)
    few = hand_ctx(a[:10] + b + c, rows_a[:10] + rows_b + rows_c, u)
    short = plan(few, T + 1)
    assert len(short.picks[T + 1]) == 15
    assert not set(short.picks[T + 1]) & set(range(31, 36))
    mine = tool.simulate_with_cash(short.picks, few.quote, T + 1, T + 1, 20, 20)
    assert len(mine.positions) == 15
    assert all(p.cost == pytest.approx(1 / 20 / 20) for p in mine.positions)
    assert mine.invested[0] == pytest.approx(15 / 20 / 20, rel=1e-2)


def quote_of(prices, locked=(), suspended=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0],
            found[1],
            (instrument_id, s) not in suspended,
            locked_up=(instrument_id, s) in locked,
        )

    return quote


def test_the_account_by_hand():
    """第 1 點: each name 1/20 of T's account (the account 1/20 of the
    equity); one not bought (no bar, suspended, locked up) is cash, not
    replaced; held 20 sessions; the 21st signal date is the first one's
    account; the population 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in range(1, 30) for s in range(1, 80)}
    del prices[(3, 21)]  # no bar on T+1
    planned = SimpleNamespace(
        picks={1: list(range(1, 21)), 21: list(range(1, 21))},
        population={1: [1, 2, 3, 4]}, subset={1: [1, 2]},
    )  # fmt: skip
    mine, population, subset = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(4, 21)}, suspended={(5, 21)})),
        "BL1",
        planned,
        1,
        79,
    )
    first = [p for p in mine.positions if p.bought == 1]
    assert len(first) == 20 and all(p.cost == pytest.approx(1 / 20 / 20) for p in first)
    assert (first[0].bought, first[0].due, first[0].sold, first[0].how) == (
        1, 20, 20, "close",
    )  # fmt: skip
    later = [p for p in mine.positions if p.bought == 21]
    assert len(later) == 17 and {p.account for p in first} == {
        p.account for p in later
    } == {0}
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 2
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)
    assert subset.positions[0].cost == pytest.approx(1 / 20 / 2)
    assert "no_cash" not in mine.counts


def test_the_limits_by_date():
    """#922, 實作釋義「漲跌幅依日期」: ±7 % to 2015-05-29, ±10 % from
    2015-06-01; the engine's quote reads exit_research's table."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)
    assert er.daily_limit(date(2013, 2, 1)) == Fraction(7, 100)
    assert {"LIMIT_BEFORE_WIDENING", "LIMIT_WIDENED_ON", "LIMIT"} <= set(
        tool.definitions.__code__.co_names
    )


def limit_market(day: date) -> tuple[object, int]:
    """Two names at 100 the session before ``day``, both at 107 (open, high,
    low and close) on ``day``: the session index of ``day`` and a Market
    reading the real limit (raw = adjusted, no actions)."""

    sessions = [
        date(2015, 5, 28),
        date(2015, 5, 29),
        date(2015, 6, 1),
        date(2015, 6, 2),
    ]
    at = sessions.index(day)
    items = {}
    for i in (1, 2):
        closes = [100.0 if k < at else 107.0 for k in range(len(sessions))]
        items[i] = series(i, closes, sessions=sessions)
    listed = {d: [1, 2] for d in sessions}
    symbols = {i: ("TWSE", f"S{i}", "") for i in items}
    panel = lib.Panel(sessions, items, listed, {}, symbols)
    zero = array("d", [0.0] * len(sessions))
    raw = {i: (item.low, item.high, item.close, zero) for i, item in items.items()}
    return pr.Market(panel, raw, {1: "stock", 2: "stock"}, levels), at


@pytest.mark.parametrize(
    "day, locked", [(date(2015, 5, 29), True), (date(2015, 6, 1), False)]
)
def test_a_name_locked_up_at_its_dates_limit_is_cash(day, locked):
    """實作釋義「漲跌幅依日期」, one example each: 107 over 100 is locked up
    at ±7 % on 2015-05-29 and not at ±10 % on 2015-06-01; BL1's share of a
    locked-up name stays cash."""

    market, at = limit_market(day)
    assert market.quote(1, at).locked_up is locked
    planned = SimpleNamespace(
        picks={at: [1, 2]}, population={at: [1, 2]}, subset={at: [1, 2]}
    )
    mine, _population, _subset = tool.engines(market, "BL1", planned, at, at)
    bought = [p for p in mine.positions if p.bought == at]
    assert len(bought) == (0 if locked else 2)
    assert mine.counts["limit_up"] == (2 if locked else 0)
    assert all(p.cost == pytest.approx(1 / 20 / 20) for p in bought)


def no_cash_case(monkeypatch):
    """Session 1's account buys 20 names (all its cash) that have no bar on
    their 20th session (20) nor on 21, sold at 22's open; session 21 is the
    same account, its cash is 0 when it would buy name 21 (and the
    population and the sub-population names 21 and 22)."""

    sessions = weekdays(date(2018, 1, 1), 200)
    names = list(range(1, 21))
    prices = {
        (i, s): (10.0, 10.0 + 0.01 * s) for i in range(1, 23) for s in range(0, 200)
    }
    for i in names:
        del prices[(i, 20)], prices[(i, 21)]
    planned = tool.Plan(
        picks={1: names, 21: [21], 60: [21]},
        population={1: names, 21: [21, 22], 60: [21, 22]},
        subset={1: names, 21: [21, 22], 60: [21, 22]},
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bl1", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), members_read={},
    )  # fmt: skip
    return ctx, planned


def test_an_account_without_cash_does_not_buy(monkeypatch):
    """第四十九輪實作釋義 (as #1411): T's account with no cash buys nothing
    that day; listed as no_cash, not in the buys, the win rate or the
    unsold share; BL1, the population and the sub-population each."""

    ctx, planned = no_cash_case(monkeypatch)
    old = pr.simulate(planned.picks, ctx.quote, 1, 199, 20, 20)
    costs = [p.cost for p in old.positions if p.bought == 21]
    assert len(costs) == 1 and abs(costs[0]) < r43.NO_CASH_COST
    result = tool.run_portfolio(ctx, Path("unused"), "BL1", "exploration")
    mine = result["counts_traded"]["BL1"]
    assert (mine["bought"], mine["no_cash"], mine["no_cash_days"]) == (21, 1, 1)
    for key in (tool.POPULATION, tool.SUBSET):
        other = result["counts_traded"][key]
        assert (other["bought"], other["no_cash"], other["no_cash_days"]) == (22, 2, 1)
    assert [p.bought for p in result["_positions"]].count(21) == 0
    assert result["win"]["bought"] == 21
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    line = "：BL1 1 檔次（1 個訊號日）、母體 2 檔次（1 個訊號日）、有組的子母體 2 檔次（1 個訊號日）"
    head = "子帳戶沒有現金不買（第四十九輪實作釋義，不算進買進、勝率與期末未賣）"
    assert f"{head}{line}。" in summary


def test_the_first_t_is_2013_02_01():
    """第 9 點: no list before 2013-02-01; momentum_20 reads the bars before."""

    days = weekdays(date(2012, 12, 3), 60)
    first, _last = tool.segment_window(days, "exploration", tool.HYPOTHESES["BL1"])
    assert days[first - 1] == date(2013, 2, 1)


def test_the_exploration_does_not_see_after_its_end():
    """改了 2019-12-31 以後的日線，探索段的結果不變: the last signal date
    is 2019-12-30 and nothing after T is read."""

    days = weekdays(date(2019, 10, 1), 80, skip={date(2020, 1, 1)})
    _f, last = tool.segment_window(days, "exploration", tool.HYPOTHESES["BL1"])
    assert days[last - 1] == date(2019, 12, 30) and days[last] == date(2019, 12, 31)
    at = last - 1

    def items(after):
        out = []
        for i in range(1, 11):
            closes = [10.0 if k < at - 19 else 10.0 + 0.1 * i for k in range(80)]
            closes = [c if k <= at else after * i for k, c in enumerate(closes)]
            out.append(series(i, closes, sessions=days))
        return out

    rows = [(i, "24" if i <= 5 else "25") for i in range(1, 11)]
    u = {"CR": {"CS": 1.0}, "CS": {"CR": 1.0}}
    one = plan(hand_ctx(items(1.0), rows, u, sessions=days), last, last)
    two = plan(hand_ctx(items(7.0), rows, u, sessions=days), last, last)
    assert one.picks == two.picks and one.rows == two.rows and one.picks


def test_the_validation_starts_the_session_before_2020_01_02():
    """實作釋義「段頭的窗口」: the first T is 2019-12-31, momentum_20 reads
    the bars of 2019-12 before the segment; the validation's first month
    uses the 2015 table."""

    days = weekdays(date(2019, 10, 1), 80, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(days, "validation", tool.HYPOTHESES["BL1"])
    assert days[first - 1] == date(2019, 12, 31)
    at = first - 1
    items = [moving(i, 0.01 * i, at=at, count=80, sessions=days) for i in range(1, 11)]
    rows = [(i, "24" if i <= 5 else "25") for i in range(1, 11)]
    t15 = table_of({"CR": {"CS": 1.0}, "CS": {"CR": 1.0}})
    t17 = table_of({"CR": {"CS": 1.0}, "CS": {"CA": 1.0}}, 2017, NEW)
    tables = {(2015, OLD): t15, (2017, NEW): t17}
    starts = {(2015, OLD): date(2018, 1, 2), (2017, NEW): date(2020, 2, 3)}
    ctx = hand_ctx(items, rows, {}, sessions=days, tables=tables, starts=starts,
                   strict_starts=starts)  # fmt: skip
    on = plan(ctx, first)
    assert on.tables == [(date(2019, 12, 31).isoformat(), 2015, OLD)]
    d = tool.signal_day(ctx, at)
    assert d.momentum[3] == pytest.approx(0.03)
    assert len(on.picks[first]) == 10


# --- the io tables ----------------------------------------------------------------


def test_the_switch_takes_the_largest_year_available():
    """實作釋義「換表看 available_date」: of the tables with available_date ≤ T
    the largest year; on the switch day the new one, the day before the old;
    a table whose available_date is NULL is never taken."""

    starts = {(2010, OLD): date(2013, 1, 2), (2011, OLD): date(2015, 2, 2),
              (2012, OLD): date(2015, 2, 2), (2024, NEW): None}  # fmt: skip
    assert tool.table_on(starts, date(2015, 1, 30)) == (2010, OLD)
    assert tool.table_on(starts, date(2015, 2, 2)) == (2012, OLD)
    assert tool.table_on(starts, date(2030, 1, 1)) == (2012, OLD)
    assert tool.table_on(starts, date(2012, 12, 31)) is None
    rows = tool.schedule_of(starts, date(2013, 2, 1), date(2026, 11, 13))
    assert rows == ((date(2013, 1, 2), 2010, OLD), (date(2015, 2, 2), 2012, OLD))


def test_the_registered_switches_and_the_strict_ones():
    """「換表日」: the registered tables give SWITCHES; the strict dates give
    STRICT_SWITCHES (2017 is never used: 2018's day)."""

    starts = {(year, kind): day for day, year, kind in tool.SWITCHES}
    starts[(2011, OLD)] = date(2015, 2, 2)
    starts[(2024, NEW)] = date(2027, 1, 4)
    assert (
        tool.schedule_of(starts, tool.FIRST_SIGNAL, date(2026, 11, 13)) == tool.SWITCHES
    )
    strict = {(y, k): d for d, y, k in tool.SWITCHES}
    for year in (2006, 2007, 2008, 2009, 2010):
        strict[(year, OLD)] = date(2015, 4, 21)
    for year in (2011, 2012, 2013):
        strict[(year, OLD)] = date(2016, 1, 4)
    strict[(2017, NEW)] = date(2021, 1, 4)
    assert tool.schedule_of(strict, tool.FIRST_SIGNAL, date(2026, 11, 13)) == (
        tool.STRICT_SWITCHES
    )
    assert len(tool.SWITCHES) == 11
    explore_end, (v_first, v_last) = (
        tool.SEGMENTS["exploration"][1],
        tool.SEGMENTS["validation"],
    )
    inside = [d for d, _y, _k in tool.SWITCHES]
    assert sum(tool.FIRST_SIGNAL < d <= explore_end for d in inside) == 4
    assert sum(v_first < d <= v_last for d in inside) == 4


def io_db(path: Path, tables, shuffle=False, extra=()) -> Path:
    """A DB with io_flows, io_sectors and the manifest of ``tables``:
    {(year, kind): (available_date, file_date, values)}, ``values(row, col)``
    the block's cell (None: blank); totals, final demand and primary inputs
    added with other numbers."""

    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    collected = datetime(2026, 12, 11)
    with Session(engine) as db:
        run = IngestionRun(
            run_type="collect", source="test", run_date=date(2026, 12, 11)
        )
        db.add(run)
        db.flush()
        payload = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(payload)
        db.flush()
        flows, sectors = [], []
        for (year, kind), (available, file_date, values) in tables.items():
            rows = list(tool.row_groups(kind))
            total_row, total_col = ("01-52" if kind == OLD else "01-63"), "AA-SC"
            demand, primary = ("53", "53") if kind == OLD else ("C1", "P1s")
            row_codes = [*rows, total_row, primary]
            col_codes = [*tool.SECTORS, total_col, demand]
            common = {"edition": "annual", "year": year, "table_kind": kind, "unit": "百萬",
                      "available_date": available, "available_basis": "file_date",
                      "source": "test", "data_as_of": available or date(2026, 1, 1),
                      "raw_payload_id": payload.id, "collected_at": collected}  # fmt: skip
            for r in row_codes:
                for c in col_codes:
                    block = r in rows and c in tool.SECTORS
                    value = values(r, c) if block else 777777.5
                    if value is None:
                        continue
                    flows.append(
                        {**common, "row_code": r, "col_code": c, "value": value}
                    )
            for axis, codes in (("row", row_codes), ("column", col_codes)):
                order = list(codes)
                if shuffle:
                    order = order[::-1]
                for position, code in enumerate(order, start=1):
                    sectors.append(
                        {"edition": "annual", "year": year, "table_kind": kind, "axis": axis,
                         "code": code, "name": code, "position": position,
                         "is_total": "-" in code, "source": "test",
                         "data_as_of": date(2026, 1, 1), "raw_payload_id": payload.id}
                    )  # fmt: skip
            db.add(
                IngestionRun(
                    run_type="io_tables",
                    source="dgbas",
                    run_date=date(year, 12, 31),
                    status="success",
                    request_key=f"io_tables:annual:{year}:{kind}",
                    metadata_json={
                        "file_date": file_date,
                        "file_sha256": f"{year}{kind}" * 2,
                        "cells": len(row_codes) * len(col_codes),
                        "text_cells": [],
                    },
                )  # fmt: skip
            )
        db.execute(insert(IoFlow), flows)
        db.execute(insert(IoSector), sectors)
        for row in extra:
            db.execute(insert(MarketBar), row)
        db.commit()
    engine.dispose()
    return path


def cell_value(r: str, c: str) -> float:
    return 3.0 + (int(r) * 7 + tool.SECTORS.index(c) * 3) % 11


def test_u_is_the_block_summed_into_50_groups_by_code(tmp_path):
    """「只取中間投入區塊」: the 52 products' and the 63 rows' block sums into
    50 × 50 (07, 08 → CB; 39 → H); totals, primary inputs and final demand
    not taken; positions shuffled, U the same."""

    tables = {(2015, OLD): (date(2018, 1, 2), None, cell_value),
              (2017, NEW): (date(2020, 2, 3), None, cell_value)}  # fmt: skip
    one = tool.read_io(io_db(tmp_path / "a.db", tables))
    two = tool.read_io(io_db(tmp_path / "b.db", tables, shuffle=True))
    old, new = one.tables[(2015, OLD)], one.tables[(2017, NEW)]
    assert old.u == two.tables[(2015, OLD)].u and new.u == two.tables[(2017, NEW)].u
    assert (old.block, new.block) == (3276, 3969)
    assert one.tables[(2015, OLD)].position_order() is True
    assert two.tables[(2015, OLD)].position_order() is False  # listed only
    # CB's products 07 and 08 by the sector CA
    ca = tool.SECTORS.index("CA")
    assert old.u["CB"]["CA"] == cell_value("07", "CA") + cell_value("08", "CA")
    assert ca == 5
    # H's columns HA..HE on the product 01 (AA)
    assert old.u["AA"]["H"] == sum(
        cell_value("01", s) for s in ("HA", "HB", "HC", "HD", "HE")
    )
    # the 2017 table: row 38 (HA) .. 42 (HE) are H's rows
    assert new.u["H"]["CB"] == sum(
        cell_value(r, "CB") for r in ("38", "39", "40", "41", "42")
    )
    assert set(old.u) == set(new.u) == set(tool.GROUPS)
    assert all(777777.5 not in row.values() for row in old.u.values())
    total = sum(v for row in old.u.values() for v in row.values())
    assert total == sum(
        cell_value(r, c) for r in tool.OLD_PRODUCTS for c in tool.SECTORS
    )


def sessions_rows(days, payload=1):
    return [
        {"instrument_id": 1, "trading_date": d, "open": 10.0, "high": 10.0, "low": 10.0,
         "close": 10.0, "adj_close": 10.0, "volume": 1, "turnover": 10.0,
         "turnover_status": "available", "source": "test", "is_suspended": False}
        for d in days
    ]  # fmt: skip


def test_the_strict_date_is_the_session_after_file_date(tmp_path):
    """較嚴日期: the first session after file_date; an empty file_date takes
    available_date."""

    days = weekdays(date(2015, 4, 1), 30)
    tables = {(2010, OLD): (date(2013, 1, 2), "2015-04-17", cell_value),  # a Friday
              (2012, OLD): (date(2015, 2, 2), None, cell_value)}  # fmt: skip
    path = tmp_path / "s.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.execute(insert(Instrument), [{"id": 1, "exchange": "TWSE", "symbol": "1",
                                         "name": "x", "instrument_type": "stock",
                                         "status": "active"}])  # fmt: skip
        db.commit()
    engine.dispose()
    io_db(path, tables, extra=[sessions_rows(days)])
    found = tool.read_io(path)
    assert found.strict_starts[(2010, OLD)] == date(2015, 4, 20)  # the Monday
    assert found.strict_starts[(2012, OLD)] == date(2015, 2, 2)


# --- the listed parts by hand ------------------------------------------------------


def test_the_strict_list_and_the_days_without_a_table():
    """較嚴日期沒有表的日子: before the strict table every name is missing and
    nothing is picked (counted); from it the same definition."""

    ctx = example_ctx(strict_starts={(2015, OLD): D[T + 1]})
    on = plan(ctx, T + 1, T + 2)
    assert on.strict_no_table == 1 and on.strict_first == T + 2
    assert T + 1 not in on.strict_picks
    assert on.strict_picks[T + 2] == on.picks[T + 2]
    assert on.strict_tables[0][1:] == (None, None)


def test_the_m1_overlap_by_hand(monkeypatch):
    """第 11 點 (統籌開單時決定第 9 點): the share's denominator is BL1's
    names; a name counts when any of its groups (group_members' group_id) is
    one of M1's, not only its smallest one; a T without an M1 list is not in
    it (days apart)."""

    gid = {code: im.group_id(im.GROUP_LABELS["TWSE"][code]) for code in ("24", "25")}
    m1 = max(gid.values())  # the second group_id of the name with both codes
    rows = sorted(CODES.items()) + [(5, "24"), (5, "25")]  # 5: codes 26, 24 and 25
    items = [moving(i, RETURNS[i]) for i in range(1, 22)]
    ctx = hand_ctx(items, rows, u_example())
    _snapshot, holdings = tool.members_on(ctx.groups, D[T])
    assert set(holdings[5].group_ids) >= {gid["24"], gid["25"]}
    assert min(holdings[5].group_ids) != m1
    days = iter([{m1}, set()])
    monkeypatch.setattr(tool, "m1_groups", lambda c, at: next(days))
    on = plan(ctx, T + 1, T + 2)
    chosen = on.picks[T + 1]
    m1_code = "24" if gid["24"] == m1 else "25"
    hits = [i for i in chosen if CODES[i] == m1_code or i == 5]
    assert 5 in chosen and len(chosen) == 14
    # the four names of m1's code and 5 (by its second group_id): 5 of 14
    assert len(hits) == 5
    assert on.overlap["m1"] == {"2018": [5 / 14]}
    assert on.apart["no_m1"] == 1


def test_the_own_return_rank_correlation_by_hand():
    """第 11 點: own return = the own groups' returns by m_ig (5: ½ CR ½ CS);
    spearman over T's names with both; CO's and K's names have no value."""

    ctx = example_ctx()
    d = tool.signal_day(ctx, T)
    e = expected_returns()
    assert tool.own_return(d.comps[5], d.returns) == pytest.approx(
        (e["CR"] + e["CS"]) / 2
    )
    assert tool.own_return(d.comps[10], d.returns) is None
    on = plan(ctx, T + 1)
    values, _ = tool.values_of(d, ctx.io.on(D[T]))
    xs = [values[i] for i in d.population if i in values]
    ys = [tool.own_return(d.comps[i], d.returns) for i in d.population if i in values]
    assert on.overlap["own"] == {"2018": [pytest.approx(lib.spearman(xs, ys))]}


def test_the_electronics_and_the_list_groups_by_hand():
    """第 11 點: the list's names in CR or CS and the list's groups."""

    ctx = example_ctx()
    on = plan(ctx, T + 1)
    assert on.electronics == {"2018": [9]}  # 1..9 (5 in both)
    assert on.list_groups == {"2018": [3]}  # CR, CS, CA
    assert on.returns == {"2018": [3]}
    listed = tool._listed(on)
    assert listed["electronics"]["names"]["2018"]["mean"] == 9
    assert listed["returns"]["2018"]["median"] == 3
    assert listed["switches"]["first"] == [D[T].isoformat(), 2015, OLD]
    assert listed["switches"]["used"] == [(2015, OLD)]


def test_the_sample_by_hand():
    """第 9 點「依年的檔數」: the first session of each month, the year's
    median of its months, the six columns.  Sampled: 2018-02-01, 03-01,
    04-02 and 05-01 (by the signal date T); a second snapshot on 03-26 moves
    20 from the unmapped 20 to 24, and 22 (24) has bars from 03-12, in the
    population from its 20th bar (05-01)."""

    days = weekdays(date(2018, 1, 1), 110)
    items = [moving(i, RETURNS[i], count=110, sessions=days) for i in range(1, 22)]
    items.append(series(22, [None] * 50 + [10.0] * 60, sessions=days))
    first = [member(i, code) for i, code in sorted(CODES.items())]
    later = days[60]
    second = [
        member(i, "24" if i == 20 else code, day=later)
        for i, code in sorted(CODES.items())
    ]
    second.append(member(22, "24", day=later))
    ctx = hand_ctx(items, [], u_example(), sessions=days,
                   snapshots={days[0]: first, later: second})  # fmt: skip
    months = [date(2018, 2, 1), date(2018, 3, 1), date(2018, 4, 2), date(2018, 5, 1)]
    ats = [days.index(d) for d in months]
    assert later == date(2018, 3, 26) and days[50] == date(2018, 3, 12)
    on = plan(ctx, ats[0] + 1, ats[-1] + 1)
    rows = on.samples["2018"]
    assert [row["day"] for row in rows] == [d.isoformat() for d in months]
    # population, grouped, CR or CS, unmapped, not in members, sectors (the
    # codes 24, 26, 25, 01, 02, 17: CR, CS, CO, CA, KA, KB, KC)
    expected = [(21, 19, 9, 1, 1, 7), (21, 19, 9, 1, 1, 7),
                (21, 20, 10, 0, 1, 7), (22, 21, 11, 0, 1, 7)]  # fmt: skip
    assert [
        tuple(row[k] for k in tool.REGISTERED_YEAR_KEYS) for row in rows
    ] == expected
    summary = tool.sample_summary(on.samples)
    assert summary == {"2018": {"months": 4, "population": 21, "grouped": 19.5,
                                "electronics": 9.5, "unmapped": 0.5,
                                "not_in_members": 1, "sectors": 7}}  # fmt: skip


def registered_sessions() -> list[date]:
    """A calendar of the registration's days: 539 before 2015-04-21 and
    1,156 from it to 2019-12-31 (1,695 from 2013-02-01)."""

    return weekdays(date(2013, 2, 1), 539) + weekdays(date(2015, 4, 21), 1156)


def registered_result(year="2018"):
    return {"sample": {year: dict(zip(tool.REGISTERED_YEAR_KEYS,
                                      tool.REGISTERED_YEARS[year]))},
            "short": [], "switches": {"dates": [1, 2, 3, 4], "used": [(2015, OLD)]},
            "members": {}}  # fmt: skip


def table_facts(**kw):
    return {"year": 2015, "table_kind": OLD, "negative_cells": 0, "text_cells": 0,
            "position_order": True, **kw}  # fmt: skip


def test_the_questions_by_hand():
    """範圍第 4 項 「探索段前先提問」: each case asks once (the days, the
    switch count, a year's asked column, a short list, a negative cell or a
    text cell, the rows against the columns by position, a not-industry
    code); the unasked columns and the unused tables do not."""

    sessions = registered_sessions()
    assert (
        sessions[538]
        < date(2015, 4, 21)
        <= sessions[539]
        <= sessions[-1]
        <= date(2019, 12, 31)
    )
    io = {"tables": [table_facts()]}
    q = tool.questions(registered_result(), "exploration", sessions, io, sessions)
    assert q["days"] == {"exploration": [1695, 1695, False, 1695],
                         "strict": [1156, 1156, False, 1156],
                         "no_table": [539, 539, False, 539]}  # fmt: skip
    assert not q["years"]["2018"]["population"][2] and q["switches"][2] is False
    assert (q["block"], q["position_order"], q["short"]) == ({}, {}, [])
    assert q["ask"] is False
    cases = []
    result = registered_result()
    result["sample"]["2018"]["population"] = 400  # 460.5: −13 %
    cases.append((result, io, lambda q: q["years"]["2018"]["population"][2]))
    result = registered_result()
    result["short"] = [("2018-03-01", 12)]
    cases.append((result, io, lambda q: q["short"] == [("2018-03-01", 12)]))
    for key in ("negative_cells", "text_cells"):
        found = {"tables": [table_facts(**{key: 2})]}
        cases.append((registered_result(), found,
                      lambda q, k=key: q["block"] == {f"2015 {OLD}": [2, 0] if k == "negative_cells" else [0, 2]}))  # fmt: skip
    for value in (False, None):
        found = {"tables": [table_facts(position_order=value)]}
        cases.append((registered_result(), found,
                      lambda q, v=value: q["position_order"] == {f"2015 {OLD}": v}))  # fmt: skip
    for key in ("not_industry_rows", "not_industry_names"):
        result = registered_result()
        result["members"] = {key: {"2018-01-31": 3} if key.endswith("rows") else 3}
        cases.append((result, io, lambda q: sum(q["not_industries"].values()) == 3))
    result = registered_result()
    result["switches"]["dates"] = [1, 2, 3]
    cases.append((result, io, lambda q: q["switches"] == [3, 4, True]))
    for result, found, check in cases:
        q = tool.questions(result, "exploration", sessions, found)
        assert check(q) and q["ask"] is True
    # listed only: an unasked column, a table not used
    result = registered_result()
    result["sample"]["2018"]["unmapped"] = 100
    unused = {
        "tables": [table_facts(year=2012, negative_cells=5, position_order=False)]
    }
    q = tool.questions(result, "exploration", sessions, unused)
    assert q["years"]["2018"]["unmapped"][2] is False and q["ask"] is False


def test_the_days_count_taiex_not_the_bars():
    """統籌 review 必修 5: 第 9 點's days are TAIEX's trading_date; a session
    with stock bars and no TAIEX bar is not counted, the panel's are listed."""

    taiex = registered_sessions()
    bars = sorted({*taiex, date(2013, 2, 2)})  # a Saturday with stock bars only
    q = tool.questions(registered_result(), "exploration", taiex, {"tables": []}, bars)
    assert q["days"]["exploration"] == [1695, 1695, False, 1696]
    assert q["days"]["no_table"] == [539, 539, False, 540] and q["ask"] is False
    ctx = SimpleNamespace(
        panel=SimpleNamespace(index_close={taiex[1]: 1.0, taiex[0]: 2.0})
    )
    assert tool.taiex_days(ctx) == taiex[:2]
    assert "taiex_days(ctx)" in inspect.getsource(tool.run_portfolio)


def test_the_coverage_estimates_by_hand():
    """--coverage-only: the invested share without prices (20 accounts, 20
    names each)."""

    filled = {1: 20, 2: 10}
    # s=1: 1/20; s=2..20: 1.5/20; s=21: 0.5/20; s=22..30: 0
    expected = (1 / 20 + 19 * 1.5 / 20 + 0.5 / 20) / 30
    assert tool.invested_estimate(filled, 1, 30, 20, 20) == pytest.approx(expected)


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.467, "前瞻觀察"), (3.469, "前瞻觀察"),
     (3.470, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_470(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 500
DELISTED = {46: 300, 47: 400}  # the last bar's index, one in each segment
INDEX_ID = 90
# 1..6 24 (CR), 7..12 25 (CS), 13..18 01 (CO), 19..24 02 (CA), 25..30 17 (K),
# 31..36 15 (H), 37..39 26 (CR ½ CS ½), 40, 41 14 (F ½ L ½), 42, 43 20
# (unmapped), 44, 45 not in the members, 46 24 and 47 25 delisted
STOCK_CODES = {
    **{i: "24" for i in range(1, 7)}, **{i: "25" for i in range(7, 13)},
    **{i: "01" for i in range(13, 19)}, **{i: "02" for i in range(19, 25)},
    **{i: "17" for i in range(25, 31)}, **{i: "15" for i in range(31, 37)},
    **{i: "26" for i in range(37, 40)}, 40: "14", 41: "14", 42: "20", 43: "20",
    46: "24", 47: "25",
}  # fmt: skip
STOCKS = range(1, 48)


def trading_days() -> list[date]:
    return weekdays(date(2012, 6, 4), N_SESSIONS)


DAYS = trading_days()
FIRST = DAYS.index(date(2013, 2, 1))


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(N_SESSIONS):
        close = round(previous * (1 + 0.002 + 0.02 * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def fixture_value(year: int):
    def value(r: str, c: str) -> float:
        if c == "SB":
            return 0.0
        return (
            1000.0
            + 13.0 * ((int(r) * 31 + tool.SECTORS.index(c) * 17 + year) % 89)
            + 0.4375
        )

    return value


# the compressed switch tables: (available_date, file_date) by table
IO_TABLES = {
    (2010, OLD): (DAYS[60], DAYS[199]),
    (2011, OLD): (DAYS[200], DAYS[249]),
    (2012, OLD): (DAYS[200], DAYS[249]),
    (2015, OLD): (DAYS[300], None),
    (2017, NEW): (DAYS[380], DAYS[454]),
    (2018, NEW): (DAYS[455], DAYS[454]),
    (2024, NEW): (None, None),
}
SWITCHES = ((DAYS[60], 2010, OLD), (DAYS[200], 2012, OLD), (DAYS[300], 2015, OLD),
            (DAYS[380], 2017, NEW), (DAYS[455], 2018, NEW))  # fmt: skip
STRICT = ((DAYS[200], 2010, OLD), (DAYS[250], 2012, OLD), (DAYS[300], 2015, OLD),
          (DAYS[455], 2018, NEW))  # fmt: skip


def member_rows() -> list[list]:
    rows = []
    for day in (DAYS[0], DAYS[250]):
        for i, code in STOCK_CODES.items():
            label = im.GROUP_LABELS["TWSE"][code]
            rows.append(
                [day.isoformat(), "TWSE", code, "", label, im.group_id(label), f"{i}",
                 f"N{i}", im.retroactive("TWSE", code, day.isoformat())]
            )  # fmt: skip
    rows.sort()
    return rows


def write_members(folder: Path) -> Path:
    target = folder.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(member_rows(), "2012-06", "2013-06"))
    return target


def build(path_: Path) -> Path:
    days = trading_days()
    tables = {
        key: (available, None if file_date is None else file_date.isoformat(),
              fixture_value(key[0]))
        for key, (available, file_date) in IO_TABLES.items()
    }  # fmt: skip
    io_db(path_, tables)
    engine = create_engine(f"sqlite:///{path_}")
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": "TWSE", "symbol": f"{i}", "name": f"N{i}",
                 "instrument_type": "stock",
                 "status": "delisted" if i in DELISTED else "active"}
                for i in STOCKS
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
        for i in STOCKS:
            prices = path(i)
            for t, day in enumerate(days):
                if t > DELISTED.get(i, N_SESSIONS):
                    break
                open_, high, low, close = prices[t]
                volume = 2_000_000 + 10_000 * i + 5_000 * (t % 7)
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
        for t, day in enumerate(days):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.commit()
    engine.dispose()
    write_members(path_.parent)
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round49") / "stock.db")


APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def one_process(run):
    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    """The exploration's first T 2013-02-01 is DAYS[FIRST]; the segments end
    at DAYS[349], DAYS[429] and DAYS[499]; the switch tables in the
    fixture's sessions."""

    segments = {
        "exploration": (None, DAYS[349]),
        "validation": (DAYS[350], DAYS[429]),
        "used": (DAYS[430], DAYS[499]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(r14, "SEGMENTS", segments)  # segment_window's
    floors = {"exploration": 30, "validation": 10}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(tool, "SWITCHES", SWITCHES)
    monkeypatch.setattr(tool, "STRICT_SWITCHES", STRICT)
    monkeypatch.setattr(ms, "MEMBERS_SHA256", ex.file_sha256(ms.members_path(db)))
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)


def copy_of(db: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "copy"
    folder.mkdir()
    (folder / "research-db.json").write_text(
        '{"purpose": "research_history", "issue": 692}\n', encoding="utf-8"
    )
    shutil.copytree(db.parent / ms.MEMBERS_DIR[0], folder / ms.MEMBERS_DIR[0])
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BL1") -> int:
    chosen = [] if hypotheses is None else ["--hypotheses", hypotheses]
    return one_process(
        lambda: tool.main(
            [
                "--db",
                str(db),
                "--out",
                str(out),
                "--segment",
                "exploration",
                "--min-free-gb",
                "0",
                *chosen,
                *extra,
            ]
        )  # fmt: skip
    )


def validate(db: Path, out: Path, report: Path | None, sha: str | None = None, url=URL):
    argv = ["--db", str(db), "--out", str(out), "--segment", "validation",
            "--min-free-gb", "0"]  # fmt: skip
    if report is not None:
        sha = sha if sha is not None else ex.file_sha256(report)
        argv += ["--exploration-report", str(report), "--exploration-sha256", sha]
        argv += ["--exploration-url", url]
    return one_process(lambda: tool.main(argv))


def read_json(path_: Path) -> dict:
    return json.loads(path_.read_text(encoding="utf-8"))


def refused(capsys) -> list[str]:
    return json.loads(capsys.readouterr().out)["refused"]


@pytest.fixture
def copied(fixture_db, tmp_path, monkeypatch) -> Path:
    db = copy_of(fixture_db, tmp_path)
    compressed(monkeypatch, tmp_path, db)
    return db


@pytest.fixture(scope="module")
def explored_once(fixture_db, tmp_path_factory):
    """One exploration on the compressed copy, for the tests that start after
    it (each gets its own copy of the folder and the report)."""

    base = tmp_path_factory.mktemp("explored")
    with pytest.MonkeyPatch.context() as m:
        db = copy_of(fixture_db, base)
        compressed(m, base, db)
        out = base / "exploration"
        assert explore(db, out) == 0
    return db, out


@pytest.fixture
def explored(explored_once, tmp_path, monkeypatch):
    db, out = explored_once
    folder = Path(shutil.copytree(db.parent, tmp_path / "copy"))
    copied_out = Path(shutil.copytree(out, tmp_path / "exploration"))
    compressed(monkeypatch, tmp_path, folder / db.name)
    return folder / db.name, copied_out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["BL1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def execute(db: Path, *sql: str) -> None:
    con = sqlite3.connect(db)
    for line in sql:
        con.execute(line)
    con.commit()
    con.close()


def test_the_synthetic_copy_reads_the_registered_switches(fixture_db, copied):
    found = tool.read_io(copied)
    assert found.problems == []
    assert found.schedule == SWITCHES and found.strict == STRICT
    assert DAYS[FIRST] == date(2013, 2, 1) and FIRST < 200


PUBLIC = ("explore.md", "explore.json", "BL1/summary.md", "BL1/tables.json",
          "BL1/equity.csv", "ledger-entries.json")  # fmt: skip
# What the run measures about itself: timings and memory take any digits, so one
# can hold a w_dn's six decimals by chance (master 5c255a49, run 50221701000:
# '0.019148' inside coverage.json).  They come from the clock, not from IO.
RUNTIME_KEYS = frozenset({"seconds", "elapsed_seconds", "peak_memory_gb"})


def without_runtime(value: object) -> object:
    """``value`` without the RUNTIME_KEYS at any depth."""

    if isinstance(value, dict):
        return {
            k: without_runtime(v) for k, v in value.items() if k not in RUNTIME_KEYS
        }
    if isinstance(value, list):
        return [without_runtime(v) for v in value]
    return value


def io_strings(db: Path) -> list[str]:
    """The fixture's IO amounts, U's sums and a few w_dn, as they would print."""

    found = tool.read_io(db)
    out = set()
    for key, table in found.tables.items():
        value = fixture_value(key[0])
        for r, c in (("01", "AA"), ("25", "CR"), ("26", "CS")):
            out.add(f"{value(r, c)}")
        for a in ("CR", "CS", "CA"):
            row = table.u[a]
            out.add(f"{row['CS']}")
            rest = sum(v for g, v in row.items() if g != a)
            for b in ("CR", "CS", "K"):
                if b != a:
                    out.update({f"{row[b] / rest:.6f}", f"{row[b] / rest}"})
    return sorted(out)


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round49_research", "1523", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (49, 1, 96)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.47)
    assert report["read_until"] == DAYS[349].isoformat()
    row_ = report["hypotheses"]["BL1"]
    assert row_["engine"] == "portfolio" and row_["fill_days"]["days"] > 0
    assert 0 < row_["invested"] <= 1
    assert row_["subset_excess"]["mean"] is not None
    # 較嚴日期: from the first strict table (DAYS[200]), the days before counted
    assert row_["strict"]["first_signal"] == DAYS[200].isoformat()
    assert row_["strict"]["no_table_days"] == 200 - FIRST
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 96 個" in text_ and "驗證段 t ≥ 3.47" in text_
    assert tool.SOURCE_NOTE in text_
    for key in ("summary_only", "BL1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BL1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BL1", "round49_research", 49, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BL1" / file).is_file(), file
    readme = (out / "BL1" / "README.md").read_text(encoding="utf-8")
    assert tool.OVERLAP_NOTE["private"] in readme
    summary = (out / "BL1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BL1_survivor"]
    assert tool.DEGENERATE["BL1"] in summary and tool.LIMITS["BL1"] in summary
    for key in ("years", "subset", "strict", "m1", "own", "electronics", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "BL1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    assert picks[1].split(",")[0] == "2013-02-01"
    tables = read_json(out / "BL1" / "tables.json")
    years = tables["years"]
    assert sum(row.get("valued", 0) for row in years.values()) > 0
    assert sum(row.get("unmapped", 0) for row in years.values()) > 0
    assert sum(row.get("not_in_members", 0) for row in years.values()) > 0
    assert tables["switches"]["dates"] == [
        [DAYS[200].isoformat(), 2012, OLD],
        [DAYS[300].isoformat(), 2015, OLD],
    ]
    assert tables["strict"]["no_table_days"] == 200 - FIRST
    assert tables["overlap"]["own"]["days"] > 0


def test_no_io_amount_nor_weight_in_the_public_files(explored, tmp_path):
    """「IO 衍生值不寫」: the fixture's amounts, U and w_dn are in no public
    file of the exploration and --coverage-only; picks.csv and trades.csv
    have a README beside them."""

    db, out = explored
    coverage = tmp_path / "coverage"
    assert explore(db, coverage, "--coverage-only", hypotheses=None) == 0
    strings = io_strings(db)
    assert len(strings) > 10
    for name in (*PUBLIC, "../coverage/coverage.md", "../coverage/coverage.json"):
        text_ = (out / name).read_text(encoding="utf-8")
        if name.endswith(".json"):
            text_ = json.dumps(without_runtime(json.loads(text_)), ensure_ascii=False)
        for value in strings:
            assert value not in text_, (name, value)
    assert (out / "BL1" / "README.md").is_file()


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BL1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_validation_needs_a_published_exploration_report(
    explored, tmp_path, capsys
):
    db, out = explored
    capsys.readouterr()
    assert validate(db, tmp_path / "v1", None) == 2
    assert any("needs --exploration-report" in line for line in refused(capsys))
    report = out / "explore.json"
    assert validate(db, tmp_path / "v2", report, sha="0" * 64) == 2
    assert any("not the published one" in line for line in refused(capsys))
    assert validate(db, tmp_path / "v3", report, url="https://example.com/x") == 2
    assert any("--exploration-url" in line for line in refused(capsys))
    for name in ("v1", "v2", "v3"):
        assert not (tmp_path / name).exists()


def test_the_validation_runs_once_with_3_470(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BL1", "round49_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.47
    assert validation["read_until"] == DAYS[429].isoformat()
    row_ = validation["hypotheses"]["BL1"]
    assert row_["strict"]["first_signal"] == DAYS[349].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.47（沒有 t 下限）" in text_
    capsys.readouterr()
    assert validate(db, tmp_path / "validation-2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))
    assert not (tmp_path / "validation-2").exists()


def test_a_passed_validation_lets_its_panel_go_before_the_used_segment(
    explored, tmp_path, monkeypatch
):
    """Only one panel at a time (PR #905 review 7053124013)."""

    db, out = explored
    real_judge, real_load = ex.explore_judge, tool.load

    def judge(stage, *args, **kwargs):
        verdict = real_judge(stage, *args, **kwargs)
        return ex.PASSED if stage == "validation" else verdict

    loads: list[tuple] = []

    def spy(db, members, start, end, raw_dir):
        alive = [ref() is not None for _s, _e, ref, _a in loads]
        ctx = real_load(db, members, start, end, raw_dir)
        loads.append((start, end, weakref.ref(ctx.panel), alive))
        return ctx

    monkeypatch.setattr(ex, "explore_judge", judge)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, DAYS[429]),
        (tool.LOAD_FROM, DAYS[499]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["used"]) == ["BL1"]
    assert (tmp_path / "validation" / "BL1" / "used" / "README.md").is_file()


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real_load = tool.load
    ends = []

    def spy(db, members, start, end, raw_dir):
        ends.append(end)
        return real_load(db, members, start, end, raw_dir)

    monkeypatch.setattr(ex, "explore_judge", lambda stage, *a, **k: ex.FORWARD_WATCH)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert ends == [DAYS[429]]
    assert "used" not in read_json(tmp_path / "validation" / "explore.json")


def test_the_exploration_loads_nothing_after_its_end(copied, monkeypatch, tmp_path):
    ends = []

    def spy(db, members, start, end, raw_dir):
        ends.append((start, end))
        raise RuntimeError("stop")

    monkeypatch.setattr(tool, "load", spy)
    members = ms.members_path(copied)
    for run in (lambda: tool.run_exploration(copied, tmp_path / "e", ["BL1"], members),
                lambda: tool.run_coverage(copied, tmp_path / "c", members)):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, DAYS[349])] * 2


def test_the_panel_is_adjusted_and_the_members_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True``; the member snapshots to the end."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(
                copied,
                ms.members_path(copied),
                tool.LOAD_FROM,
                DAYS[200],
                tmp_path / "raw",
            )  # fmt: skip
        )
    finally:
        pr.load_market = original
    assert calls == [True]
    assert ctx.groups.market is ctx.base.market
    assert ctx.groups.snapshot_days == [DAYS[0]]  # DAYS[250] is after the end
    assert set(ctx.load_seconds) == {"panel", "members", "io"}
    assert ctx.members_read["snapshots"] == 1


def test_coverage_only_computes_no_return_and_the_same_counts(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", '"curves"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    assert body["io"]["present"] == {"io_flows": True, "io_sectors": True,
                                     "ingestion_runs": True}  # fmt: skip
    assert [t["year"] for t in body["io"]["tables"]] == [2010, 2012, 2015, 2017, 2018]
    first = body["io"]["tables"][0]
    assert (first["block_cells"], first["negative_cells"], first["zero_columns"]) == (
        3276, 0, ["SB"],
    )  # fmt: skip
    row_ = body["segments"]["exploration"]["hypotheses"]["BL1"]
    assert set(row_["seconds"]) >= {"plan", "names", "strict", "own"}
    assert 0 < row_["invested"] <= 1
    q = row_["questions"]
    assert set(q) == {
        "days",
        "switches",
        "years",
        "short",
        "block",
        "position_order",
        "not_industries",
        "ask",
    }
    assert set(q["days"]) == {"exploration", "strict", "no_table"}
    assert q["switches"][0] == 2 and q["switches"][2] is True  # the fixture's 2
    assert q["not_industries"] == {"member_rows": 0, "population": 0}
    assert row_["strict"]["no_table_days"] == 200 - FIRST
    validation = body["segments"]["validation"]["hypotheses"]["BL1"]
    assert set(validation["questions"]["days"]) == {"validation"}
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BL1" / "tables.json")
    for key in (
        "years",
        "short",
        "returns",
        "electronics",
        "overlap",
        "sample",
        "switches",
    ):
        assert row_[key] == tables[key], key
    assert row_["strict"]["dates"] == tables["strict"]["dates"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段第 9 點的段落表對照" in md and "用到的產業關聯表" in md
    assert tool.DEGENERATE["BL1"] in md and tool.SOURCE_NOTE in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BL1"])  # fmt: skip


# --- the refusals before the bars ------------------------------------------------

REFUSALS = {
    "no io_flows": (["drop table io_flows"], "no io_flows table"),
    "no io_sectors": (["drop table io_sectors"], "no io_sectors table"),
    "no manifest": (["delete from ingestion_runs where run_type = 'io_tables'"],
                    "no io_tables manifest"),
    "a table gone": (["delete from io_flows where year = 2012"],
                     "annual 2012 transactions_purchaser: not in io_flows"),
    "no manifest row": (
        ["delete from ingestion_runs where request_key = 'io_tables:annual:2015:transactions_purchaser'"],
        "annual 2015 transactions_purchaser: no manifest row"),
    "a blank cell": (
        ["delete from io_flows where year = 2015 and row_code = '05' and col_code = 'CR'"],
        "annual 2015 transactions_purchaser: the block has 3,275 cells, not 3,276"),
    "another available_date": (
        [f"update io_flows set available_date = '{DAYS[301].isoformat()}' where year = 2015"],
        f"annual 2015 transactions_purchaser: available_date {DAYS[301].isoformat()}, not"),
    "rows of two dates": (
        [f"update io_flows set available_date = '{DAYS[301].isoformat()}' "
         "where year = 2017 and row_code = '01' and col_code = 'AA'"],
        "annual 2017 use_purchaser: its rows' available_date differ"),
    "a total in the block": (
        ["update io_sectors set is_total = 1 where year = 2018 and axis = 'column' "
         "and code = 'CR'"],
        "annual 2018 use_purchaser: io_sectors marks the column CR is_total"),
    "a code not in io_sectors": (
        ["delete from io_sectors where year = 2010 and axis = 'row' and code = '07'"],
        "annual 2010 transactions_purchaser: io_sectors has no row 07"),
    "another file_date": (
        [f"update ingestion_runs set metadata_json = json_set(metadata_json, '$.file_date', "
         f"'{DAYS[260].isoformat()}') where request_key like 'io_tables:annual:2012:%'"],
        "the switches by file_date are"),
    "the switches by available_date": (
        [f"update io_flows set available_date = '{DAYS[150].isoformat()}' where year = 2011"],
        "the switches by available_date are"),
}  # fmt: skip


def duplicate(db: Path) -> None:
    """A cell twice, in a fixture table without the unique constraint."""

    execute(
        db,
        "create table io_flows_copy as select * from io_flows",
        "drop table io_flows",
        "alter table io_flows_copy rename to io_flows",
        "insert into io_flows select * from io_flows where year = 2018 and row_code = '02' "
        "and col_code = 'CS'",
    )


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
@pytest.mark.parametrize("case", [*REFUSALS, "a cell twice"])
def test_the_io_tables_refuse_every_run_before_the_bars(
    explored, tmp_path, monkeypatch, capsys, mode, case
):
    """登記段「工具」第 3 點, 實作釋義「換表看 available_date」「同一檔同一個
    T 只算一次」: the exploration, the validation and --coverage-only refuse
    before loading, naming the table and the item."""

    db, out = explored
    report = passed_report(out, tmp_path)
    ledger = db.parent / ex.LEDGER_NAME
    ex.write_ledger(ledger, [])  # the exploration once more, refused anyway
    if case == "a cell twice":
        duplicate(db)
        expected = "annual 2018 use_purchaser: 1 cells twice"
    else:
        sql, expected = REFUSALS[case]
        execute(db, *sql)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    run = {
        "exploration": lambda: explore(db, tmp_path / "x"),
        "validation": lambda: validate(db, tmp_path / "x", report),
        "coverage": lambda: explore(
            db, tmp_path / "x", "--coverage-only", hypotheses=None
        ),
    }[mode]
    capsys.readouterr()
    assert run() == 2
    lines = refused(capsys)
    assert any(expected in line for line in lines), lines
    assert loads == [] and not (tmp_path / "x").exists()
    assert not [e for e in ex.read_ledger(ledger) if e["segment"] == "validation"]


@pytest.mark.parametrize("mode", ["exploration", "coverage"])
def test_the_member_table_and_the_map_refuse(
    copied, tmp_path, monkeypatch, capsys, mode
):
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    run = {
        "exploration": lambda: explore(copied, tmp_path / "x"),
        "coverage": lambda: explore(
            copied, tmp_path / "x", "--coverage-only", hypotheses=None
        ),
    }[mode]
    with monkeypatch.context() as m:
        m.setattr(ms, "MEMBERS_SHA256", "0" * 64)
        capsys.readouterr()
        assert run() == 2
        assert any("not the member table's" in line for line in refused(capsys))
    with monkeypatch.context() as m:
        m.setattr(tool, "MAP_SHA256", "0" * 64)
        capsys.readouterr()
        assert run() == 2
        assert any("io_sector_map.json has sha256" in line for line in refused(capsys))
    members = ms.members_path(copied)
    members.unlink()
    capsys.readouterr()
    assert run() == 2
    assert any("does not exist" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


def test_the_validation_refuses_a_changed_member_table(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    monkeypatch.setattr(tool, "MAP_SHA256", tool.MAP_SHA256)  # unchanged: hash the same
    members = ms.members_path(db)
    members.write_bytes(members.read_bytes() + b" ")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert any("not the member table's" in line for line in refused(capsys))
    assert not (tmp_path / "v").exists()


# --- the ledger must be writable (#899) -------------------------------------------

READ_ONLY = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="a read-only directory needs a non-root POSIX user (CI's runner)",
)


def no_reads(monkeypatch) -> list:
    opened: list = []

    def connect(*args, **kwargs):
        opened.append(args)
        raise AssertionError(f"the DB was opened: {args}")

    monkeypatch.setattr(sqlite3, "connect", connect)
    return opened


def unwritable(problems: list[str], db: Path) -> bool:
    return len(problems) == 1 and all(
        str(db.parent / ex.LEDGER_NAME) in line
        and "not writable" in line
        and ":ro" in line
        and "第 2 步的工具" in line
        for line in problems
    )


def test_an_unwritable_ledger_refuses_the_exploration_before_anything_is_read(
    copied, tmp_path, monkeypatch, capsys
):
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    assert explore(copied, tmp_path / "out") == 2
    assert refused(capsys) == [problem]
    assert opened == [] and not (tmp_path / "out").exists()


def test_an_unwritable_ledger_refuses_the_validation_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert refused(capsys) == [problem]
    assert opened == [] and not (tmp_path / "v").exists()


@READ_ONLY
def test_a_read_only_ledger_folder_refuses_the_exploration_before_anything_is_read(
    copied, tmp_path, monkeypatch, capsys
):
    opened = no_reads(monkeypatch)
    out = tmp_path / "out"
    copied.parent.chmod(0o555)
    try:
        assert explore(copied, out) == 2
    finally:
        copied.parent.chmod(0o755)
    assert unwritable(refused(capsys), copied)
    assert opened == [] and not out.exists()


@READ_ONLY
def test_a_read_only_ledger_refuses_the_validation_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    ledger = db.parent / ex.LEDGER_NAME
    before = ledger.read_bytes()
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    db.parent.chmod(0o555)
    ledger.chmod(0o444)
    try:
        assert validate(db, tmp_path / "v", report) == 2
    finally:
        ledger.chmod(0o644)
        db.parent.chmod(0o755)
    assert unwritable(refused(capsys), db)
    assert opened == [] and not (tmp_path / "v").exists()
    assert ledger.read_bytes() == before


@READ_ONLY
def test_coverage_only_runs_on_a_read_only_ledger_folder(copied, tmp_path):
    out = tmp_path / "coverage"
    copied.parent.chmod(0o555)
    try:
        assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    finally:
        copied.parent.chmod(0o755)
    assert (out / "coverage.json").is_file()
