"""Round 49 of the new-strategy exploration: BL1 (#1523).

docs/spec/evidence.md 第四十九輪：BL1 and 第四十九輪實作釋義: the hypothesis
was registered (commit ``31ac51d0``, #1519, decision 7630705134) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round48_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BL1 is a daily list
on K accounts, BD1's account (``round43_research.simulate_with_cash`` with
``top``, on ``portfolio_research.simulate``, an account without cash not
buying); the window of a segment and the signal dates with a fill
(``round14_research.segment_window``, ``fill_days``), T+1's fills
(``round33_research._fillable``), the population (``evidence_lib.universe``),
the loading (``explore_research.load_context`` through
``round42_research.reduction_adjusted``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), ``explore_judge``, the order (``portfolio_research.ranking_key``,
``tie_break``), the member table (``mainstream_research``: ``members_problems``,
``read_members``, ``build_context``, ``snapshot_on``, ``instrument_on``,
``group_of`` with ``REMAP_2023``), ``momentum_20`` (``round7_research``), M1's
chosen groups (``round13_research.m1_groups``), the rank correlation
(``evidence_lib.spearman``), the gate, the ledgers and the ledger's write
check are imported.  New here are only the reading of ``io_flows``,
``io_sectors`` and the io_tables manifest, the 50 groups and the sums, the
switch of the tables (two dates), ``grp_ret_20``, ``w_dn``, ``dn_ret_20``,
第 11 點's listed parts and ``--coverage-only``'s comparison and questions.

Each signal date T (after its close):

- BL1: the members of T's population with a group (the member table's codes
  on T, ``io_sector_map.json``'s sectors folded into the 50 groups);
  ``grp_ret_20(g)`` the ``m_ig``-weighted mean ``momentum_20`` of T's valued
  members of g (at least 5); ``dn_ret_20(i)`` = Σ_g m_ig Σ_{j ∉ own}
  w_dn(g→j) grp_ret_20(j) with the table of T (the largest year whose
  ``available_date`` ≤ T), the groups without a return dropped and the rest
  renormalised in each g; large first, ties by sha256(<T>:<instrument_id>);
  the first 20, 1/20 of T's account each, held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.470 (96 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of names, dates, tables and fills of the
exploration and the validation, no return at all.  No IO amount nor anything
computed from the amounts (U, w_dn, a weight, a share, a rank) is written to a
public file; ``picks.csv`` and ``trades.csv`` stay in the local output.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round7_research as r7  # noqa: E402
import round10_research as r10  # noqa: E402
import round13_research as r13  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round43_research as r43  # noqa: E402
import round48_research as r48  # noqa: E402

VERSION = 1
DESIGN = "1523"
TOOL = "round49_research"
REGISTRATION_COMMIT = "31ac51d0"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1519#issuecomment-7630705134"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 9 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS): the "
    "exploration's signal dates from the start, a later segment's from the "
    "session before its first day (a signal is in the segment of T's next "
    "session); each segment reads the bars and the member snapshots to its "
    "last day (included) only; momentum_20 of a segment's first T reads the "
    "bars before the segment"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十九輪 門檻: 1 − Φ(z) = 0.025 ÷ 96, z = 3.4698, 3.470 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.470
ROUND = 49
ROUND_SIZE = 1
# the 95 of round 48's paragraph and BL1
CUMULATIVE = 96
# Every segment reads the copy from its start, as round42_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context) and the member snapshots to the last day "
    "(mainstream_research.read_members); the io tables whole (io_flows of "
    "the edition and kinds, io_sectors, the manifest), a table used from its "
    "available_date only"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "grouped_population"
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, through round42_research.reduction_adjusted
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading changes"
)

# 「需要的資料」: the tables and their fields
FLOW_TABLE = "io_flows"
FLOW_FIELDS = ("edition", "year", "table_kind", "row_code", "col_code", "value",
               "available_date")  # fmt: skip
BASIS_FIELD = "available_basis"  # listed only, against the switch table
SECTOR_TABLE = "io_sectors"
SECTOR_FIELDS = ("axis", "code", "position", "is_total")
MANIFEST_TABLE = "ingestion_runs"
MANIFEST_TYPE = "io_tables"
MANIFEST_KEY = "io_tables:{edition}:{year}:{kind}"
MANIFEST_FIELDS = ("file_date", "file_sha256", "cells", "text_cells")
EDITION = "annual"
OLD_KIND = "transactions_purchaser"  # 2006～2015: 52 products × 63 industries
NEW_KIND = "use_purchaser"  # 2017 on: 63 × 63
OLD_LAST_YEAR = 2015
NEW_FIRST_YEAR = 2017
KIND_RULE = (
    "edition EDITION; table_kind OLD_KIND of a year ≤ OLD_LAST_YEAR or "
    "NEW_KIND of a year ≥ NEW_FIRST_YEAR; no supply table, no basic table"
)
# 「產品列對到產業」: the 63 industries (the columns, io_sector_map.json's
# sectors in order) and the 50 groups
SECTORS = ("AA", "AB", "AC", "AD", "B", "CA", "CB", "CC", "CD", "CE", "CF", "CG",
           "CH", "CI", "CJ", "CK", "CL", "CM", "CN", "CO", "CP", "CQ", "CR", "CS",
           "CT", "CU", "CV", "CW", "CX", "CY", "DA", "DB", "EA", "EB", "F", "GA",
           "GB", "HA", "HB", "HC", "HD", "HE", "IA", "IB", "JA", "JB", "JC", "KA",
           "KB", "KC", "LA", "LB", "M", "NA", "NB", "O", "P", "QA", "QB", "R",
           "SA", "SB", "SC")  # fmt: skip
MERGED = {"G": ("GA", "GB"), "H": ("HA", "HB", "HC", "HD", "HE"), "I": ("IA", "IB"),
          "K": ("KA", "KB", "KC"), "L": ("LA", "LB"), "N": ("NA", "NB"),
          "Q": ("QA", "QB"), "S": ("SA", "SB", "SC")}  # fmt: skip
# the products of the 2006～2015 tables: 2 to 1 (07, 08 → CB; 22, 23 → CP), 1
# to several sectors (the merged groups), the other 40 one to one in order
OLD_PRODUCTS = {
    "01": "AA", "02": "AB", "03": "AC", "04": "AD", "05": "B", "06": "CA",
    "07": "CB", "08": "CB",
    "09": "CC", "10": "CD", "11": "CE", "12": "CF", "13": "CG", "14": "CH",
    "15": "CI", "16": "CJ", "17": "CK", "18": "CL", "19": "CM", "20": "CN",
    "21": "CO",
    "22": "CP", "23": "CP",
    "24": "CQ", "25": "CR", "26": "CS", "27": "CT", "28": "CU", "29": "CV",
    "30": "CW", "31": "CX", "32": "CY", "33": "DA", "34": "DB", "35": "EA",
    "36": "EB", "37": "F",
    "38": "G", "39": "H", "40": "I", "41": "JA", "42": "JB", "43": "JC",
    "44": "K", "45": "L", "46": "M", "47": "N", "48": "O", "49": "P",
    "50": "Q", "51": "R", "52": "S",
}  # fmt: skip
# 2017 on: the rows 01～63 in order are the sectors AA～SC
NEW_ROWS = {f"{k:02d}": sector for k, sector in enumerate(SECTORS, start=1)}
GROUP_RULE = (
    "a sector's group is its MERGED letter or itself; U[a, b] = the sum of the "
    "block's cells whose row is a product of group a (OLD_PRODUCTS, or "
    "NEW_ROWS then the sector's group) and whose column is a sector of group "
    "b; a blank cell has no row and adds nothing (not 0 filled); the cells "
    "summed in (row_code, col_code) order"
)
# 「只取中間投入區塊」: the codes, not the positions
BLOCK_RULE = (
    "the block is the rows of OLD_PRODUCTS (or NEW_ROWS) by the columns "
    "SECTORS, taken by code; no total, primary input, final demand nor later "
    "column; io_sectors must list each block code on its axis with is_total "
    "false; position is listed only"
)
BLOCK_CELLS = {OLD_KIND: 3276, NEW_KIND: 3969}  # 52 × 63, 63 × 63
# the codes and their weights (PR #1455): its bytes are part of the definition
MAP_NAME = "io_sector_map.json"
MAP_PATH = Path(__file__).resolve().parent / MAP_NAME
MAP_SHA256 = "b242d3d904ee0119aabde55e7be12f566537104ab6705dbcf1dddd653ce760fb"
MEMBER_RULE = (
    "T's codes of an instrument: the rows of T's snapshot "
    "(mainstream_research.snapshot_on, instrument_on) whose group_of is not "
    "None, the code put back by REMAP_2023 when group_of differs from the "
    "row's group, each code once; a code's weights are io_sector_map.json's "
    "sectors summed by group (Fraction of the written decimals); m_ig = the "
    "sum over the mapped codes (in codes) ÷ their count (unmapped and "
    "not_industries codes not counted); no mapped code: no group"
)
REASON_RULE = (
    "a member of T's population without a group, once: not in T's snapshot "
    "(no snapshot, a newer listing: not_in_members); its codes all in "
    "unmapped or not_industries: unmapped when one is unmapped, else "
    "not_industries; a code in none of the three: other_code"
)
# 「換表日」(寫死; 決定 7630705134 第 3 項): (first T, year, kind); the first
# row is the table on the first T, its date its available_date
SWITCHES = (
    (date(2013, 1, 2), 2010, OLD_KIND),
    (date(2015, 2, 2), 2012, OLD_KIND),
    (date(2016, 1, 4), 2013, OLD_KIND),
    (date(2017, 1, 3), 2014, OLD_KIND),
    (date(2018, 1, 2), 2015, OLD_KIND),
    (date(2020, 2, 3), 2017, NEW_KIND),
    (date(2021, 1, 4), 2018, NEW_KIND),
    (date(2022, 1, 3), 2019, NEW_KIND),
    (date(2023, 1, 3), 2020, NEW_KIND),
    (date(2025, 2, 3), 2022, NEW_KIND),
    (date(2026, 1, 2), 2023, NEW_KIND),
)
# 「較嚴的日期」: the first session after the manifest's file_date
STRICT_SWITCHES = (
    (date(2015, 4, 21), 2010, OLD_KIND),
    (date(2016, 1, 4), 2013, OLD_KIND),
    (date(2017, 1, 3), 2014, OLD_KIND),
    (date(2018, 1, 2), 2015, OLD_KIND),
    (date(2021, 1, 4), 2018, NEW_KIND),
    (date(2022, 1, 3), 2019, NEW_KIND),
    (date(2023, 1, 3), 2020, NEW_KIND),
    (date(2025, 2, 3), 2022, NEW_KIND),
    (date(2026, 1, 2), 2023, NEW_KIND),
)
SWITCH_RULE = (
    "T's table: of the tables of KIND_RULE with available_date ≤ T, the one "
    "of the largest year; a table whose available_date is NULL is not "
    "available; the switches from the first T to the used segment's last day "
    "must be SWITCHES (and the 11 tables' available_date their dates), else "
    "every run, --coverage-only too, is refused before the bars are read"
)
STRICT_RULE = (
    "the same with a table's date the first session after its manifest "
    "file_date (research_report.market_sessions, the dates Panel.sessions is "
    "made of, within STRICT_LOOKAHEAD days; read before the bars), its "
    "available_date when file_date is empty; must be STRICT_SWITCHES"
)
STRICT_LOOKAHEAD = 31
TABLE_RULE = (
    "refused before the bars: no io_flows, io_sectors or io_tables manifest; "
    "a table of SWITCHES without rows, without its manifest row, with a "
    "block code missing or a total in io_sectors, a block of other than "
    "BLOCK_CELLS cells, or an available_date other than its switch date; a "
    "table of KIND_RULE whose rows' available_date differ; a cell twice in a "
    "table; switches other than SWITCHES or STRICT_SWITCHES; the manifest's "
    "cells and file_sha256 listed only"
)
WINDOW = 20  # momentum_20 (round7_research)
MIN_VALID = 5  # valued members of a group (round13_research.MIN_VALID's value)
GROUP_RETURN_RULE = (
    "grp_ret_20(g) = Σ m_ig·momentum_20(i) ÷ Σ m_ig over T's population "
    "members with m_ig > 0 and momentum_20 (round7_research.momentum_20) "
    "valued, at least MIN_VALID of them (else no return); a member of two "
    "groups counts in each; summed in instrument_id order"
)
DOWNSTREAM_RULE = (
    "dn_ret_20(i) = Σ_g m_ig · Σ_{j ∉ own, j with a return} U[g, j]·"
    "grp_ret_20(j) ÷ Σ_{j ∉ own, j with a return} U[g, j], own the groups "
    "with m_ig > 0; each g's own weights dropped, the groups without a return "
    "dropped and the rest renormalised in that g; a g whose rest is not > 0 "
    "makes dn_ret_20 missing (m_ig not renormalised); the other groups in "
    "the order of the groups"
)
SAME_RULE = (
    "dn_ret_20 computed once per composition (the tuple of (group, m_ig) as "
    "Fractions) on each T and given to its members: one composition, one "
    "value, the ties exact"
)
ORDER = (
    "dn_ret_20 large first (portfolio_research.ranking_key on dn_ret_20 and "
    "tie_break: sha256(<T>:<instrument_id>) small first); only the members "
    "with a value; the first 20"
)
RANK_KEY = "dn_ret_20"
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 20 is 1/20 of T's account's cash; fewer than 20 leave "
    "the rest in cash (no member without a value fills it); a name not "
    "bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20); the members without a group or a value "
    "stay in it"
)
SUBSET_RULE = (
    "listed only: the same engine (K = 20) every signal date buys all of T's "
    "population members with a dn_ret_20, 1/n each"
)
FILL_RULE = "a signal date T on which the hypothesis bought at least one name"
# 第 9 點: the first T 2013-02-01
FIRST_SIGNAL = date(2013, 2, 1)
# 第 11 點: the listed parts
ELECTRONICS = ("CR", "CS")
NOT_INDUSTRIES = ("07", "13", "80", "91")
LISTED_RULES = {
    "years": (
        "by T's year, (T, name) of the signal dates of the segment: the "
        "population, with a group, of them in CR or CS, without a group by "
        "REASON_RULE, with two codes or more, with a code put back by "
        "REMAP_2023, without momentum_20, with a weight dropped, missing for a "
        "rest of 0, with a value, listed, filled; the signal dates with a "
        "list and with a fill"
    ),
    "strict": (
        "the switch by file_date (STRICT_RULE), the same definition and "
        "simulation; the exploration from the first signal date with a "
        "table (its numbers from the next session), the signal dates before "
        "it without a table counted; the used segment not run (the same "
        "switches)"
    ),
    "m1": (
        "M1's groups on the same T (round13_research.m1_groups: "
        "mainstream_research.signal_day's rank_groups); a T without an M1 "
        "list or a BL1 list not in it (days apart); the share = BL1's names "
        "with any group_id (group_members) among M1's ÷ BL1's names; the mean "
        "by T's year"
    ),
    "own": (
        "own return = Σ_{own g with a return} m_ig·grp_ret_20(g) ÷ Σ m_ig over "
        "the same g (none: not counted); each T evidence_lib.spearman of "
        "dn_ret_20 and the own return over T's population members with both; "
        "fewer than 3 or a constant side not in the mean (days apart); the "
        "mean by T's year"
    ),
    "electronics": (
        "each day the list's names with m_ig > 0 in CR or CS, and the list's "
        "groups (the union of its names' groups with m_ig > 0): by T's year "
        "the mean, the least and the most"
    ),
    "returns": "each day the groups with a return: by T's year the least, median, most",
    "short": "the signal dates whose list has fewer than 20 names (date, names)",
    "invested": (
        "the simulation's mean invested share and the unsold positions / the "
        "bought ones; --coverage-only: each session with an equity, the "
        "names filled at T+1 of the last 20 buy sessions (itself included) "
        "÷ 20, their mean, then the mean over the sessions"
    ),
    "sample": (
        "第 9 點's table: the first session of each month whose signal date is "
        "in the segment; the population, with a group, of them in CR or CS, "
        "unmapped, not_in_members, the sectors with a member; each year's "
        "median of the months"
    ),
    "members": (
        "the snapshots read and used, the (T, name) put back by REMAP_2023 and "
        "with two codes or more, and the rows of NOT_INDUSTRIES codes in the "
        "snapshots read and in the population"
    ),
    "tables": (
        "each table of SWITCHES: edition, year, kind, the block's cells, its 0 "
        "and negative cells, the manifest's text_cells count, the block's rows "
        "and columns all 0, the table's cells, available_date, "
        "available_basis, file_date, file_sha256; counts and codes only"
    ),
}
# 範圍第 4 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1695, VALIDATION: 1153, "strict": 1156, "no_table": 539}
REGISTERED_SWITCH_COUNTS = {EXPLORATION: 4, VALIDATION: 4}
REGISTERED_YEAR_KEYS = ("population", "grouped", "electronics", "unmapped",
                        "not_in_members", "sectors")  # fmt: skip
REGISTERED_YEARS = {
    "2013": (466, 446, 243, 21, 3, 32),
    "2014": (548, 525.5, 314.5, 19.5, 2.5, 32),
    "2015": (438.5, 421.5, 239, 20, 2, 32),
    "2016": (379, 362.5, 213.5, 15, 1, 31),
    "2017": (474, 461.5, 295.5, 14, 1, 32),
    "2018": (460.5, 447.5, 262, 13.5, 1, 32),
    "2019": (423.5, 410, 254, 13.5, 1, 34),
    "2020": (548.5, 522, 299, 23, 3.5, 34),
    "2021": (656.5, 634.5, 367.5, 24, 3.5, 34),
    "2022": (524, 498.5, 265.5, 24, 2, 33.5),
    "2023": (584, 555.5, 305, 27, 2, 34),
    "2024": (646, 612.5, 346, 31.5, 3, 34),
    "2025": (547.5, 513, 299, 27, 9, 34),
    "2026": (653, 611, 379, 24, 16, 32),
}
WHOLE_YEARS = ("2014", "2015", "2016", "2017", "2018", "2019",
               "2020", "2021", "2022", "2023")  # fmt: skip
ASKED_KEYS = ("population", "grouped", "electronics")  # the others listed only
REGISTERED_BLOCK = {
    "negative": 0,
    "text_cells": 0,
    "zero_rows": [],
    "zero_columns": ["SB"],
}
REGISTERED_SHARE = 0.10  # a difference above 10 % asks
FEW_NAMES = 20  # a signal date with fewer names than N asks
# 第 9 點's 交易日 (統籌 review 必修 5): TAIEX's trading_date in the research DB,
# the registration's count; the panel's sessions are listed beside it
DAYS_RULE = "第 9 點的段內交易日數研究 DB 的 TAIEX trading_date（panel 的 index_close），日線的交易日只並列"

# The registration (docs 第四十九輪：BL1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BL1": {
        "engine": PORTFOLIO,
        "direction": "產業間的資訊擴散：下游（客戶）產業的報酬領先",
        "label": "母體中每一檔排除自己對到的組之後，以產業關聯表的客戶權重加總的各組 20 日報酬 "
        "`dn_ret_20`，大者先",
        "rule": "daily",
        "order": "dn_ret_20 high first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population",
        "window": WINDOW,
        "min_valid": MIN_VALID,
        "groups": 50,
        "top": 20,
        "hold": 20,
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
SOURCE_NOTE = "資料出處：行政院主計總處產業關聯表"
LIMITS = {
    "BL1": "① 電子兩組：電子產業碼 24～31 只落在 `CR`、`CS`，母體約一半以上是這兩組；"
    "`CR`、`CS` 若互為主要客戶（推論，沒有核對），電子股的訊號多半是「另一半電子」的報酬，"
    "接近它的 20 日動能，和 M1 的本產業強弱分不太開（看另列的重疊、名次相關與 `CR`／`CS` 檔數）；"
    "② 表落後 2～3 年，存的是現在網站上的版本，首次發布時的值是不是相同分不出來（看較嚴日期的另列）；"
    "③ 對照的粒度：50 組把批發與零售、運輸各業、金融保險各業等合在一起，舊表的部門名稱和對照表不同的用代碼、不逐一核對，"
    "`32` 其他製品及機械修配對 `CY` 其他製造業；"
    "④ 一碼多部門均分，同一組的股票訊號相同，名單集中在 1～2 組；"
    "⑤ 購買者價格的表含進口品（推論）；"
    "⑥ 定義照摘要與索引頁，未讀全文；Menzly & Ozbas 沒核實的：是不是月資料、用哪幾年的表與權重怎麼算、"
    "多空兩端各占多少、持有期與表的落後、有沒有排除金融；"
    "⑦ 做多那一端：壞消息擴散較慢，效果可能偏在做空那一端，兩端各占多少沒核實；"
    "⑧ 成員表只到 2024-09，已用段用最後一份；上市的分類回溯照 M1 第三次更正；"
    "⑨ 存活者偏差：產業關聯表沒有，成員表含之後下市的公司。"
    "反面或衰退：Hong, Lim & Stein (2000) 壞消息擴散較慢，效果偏在過去的輸家；"
    "McLean & Pontiff (2016) 樣本外低 26%、發表後低 58%",
}
# The degenerate cases as the code judges them (第四十九輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BL1": "T 日的產業碼取 `snapshot_date` ≤ T 的最新一份成員快照（`mainstream_research.snapshot_on`、`instrument_on`），"
    "上市 35～38 在 2023-07-03 以前照 `REMAP_2023` 改回舊碼，同一檔同一份快照同一個碼只算一次；"
    "碼照 `io_sector_map.json` 的 `codes` 對到部門、再併到 50 組，權重相加；幾個碼時只數對得到組的碼，各碼的組權重相加後除以碼數；"
    "沒有對得到組的碼的檔沒有組（不在 T 日快照、碼都在 `unmapped` 或 `not_industries`），排序鍵缺值、不進名單，留在母體與基準；"
    "`grp_ret_20` 是 T 日母體內、`m_ig` > 0、`momentum_20` 有值的成員以 `m_ig` 加權平均，有效成員不到 5 檔的組沒有報酬；"
    "T 日用 `available_date` ≤ T 的年表裡年度最大的那張，取中間投入區塊（代碼清單，不用位置）加總成 50 × 50；"
    "`dn_ret_20` 在每個自己對到的組 g 裡排除自己的組、剔除沒有報酬的組再正規化，任一個 g 剩下的權重不是正數時缺值、不把 `m_ig` 重新正規化；"
    '同一組成的檔每個 T 只算一次、值完全相同，同值以 `sha256("<T>:<instrument_id>")` 小者先；'
    "只在有值的檔裡大者先取前 20，每檔是那份子帳戶現金的 1／20，不足 20 檔的部分留現金、不以缺值的檔遞補；"
    "名單裡買不到的那一份留現金，不遞補；"
    "T+1 那份子帳戶沒有現金（之前的部位到期未賣）時那一天不買，另列 `no_cash`、`no_cash_days`，母體與子母體同一條",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BL1_survivor": "- 存活者偏差（BL1）：產業關聯表沒有（產業層級，不依公司）；成員表是當時的掛牌名單、含之後下市的公司。"
    "資料出處：行政院主計總處產業關聯表（只寫本機研究 DB、不散布；報告與公開檔只寫年度、表別、部門與組的代碼、日期與件數，"
    "不寫金額與由金額算出的權重、占比、名次）",
    "years": "依年（T 的年）列（T, 標的）：母體、有組、其中對到 `CR` 或 `CS`、沒有組的依原因（不在 T 日快照、`unmapped`、`not_industries`、其他碼）、"
    "有兩個以上產業碼、照 `REMAP_2023` 改回的、沒有 `momentum_20` 的、有權重被剔除的、剩下權重是 0 而缺值的、有值的、進名單、"
    "有成交（T+1 開盤買得到，不看子帳戶的現金）的件數，與有名單、有成交的訊號日數。只列出、不判定",
    "subset": "對有組的子母體的超額：每個訊號日 T+1 開盤等權買進 T 日母體內 `dn_ret_20` 有值的全部股票，同一引擎、K＝20（同 `round41_research` 的 `SUBSET`）。只列出、不判定",
    "strict": "較嚴日期（`file_date`）：換表日改用 manifest 的 `file_date` 之後的第一個交易日（`file_date` 是空的沿用 `available_date`），"
    "同一定義、同一引擎另跑一份 BL1 與母體；探索段的數字只算第一個有表的訊號日以後（淨值從下一個交易日起），之前的訊號日每一檔缺值、不選股，日數另列；"
    "已用段兩種日期的換表相同，不另列。只列出、不判定",
    "m1": "和 M1 前 5 族群的重疊：M1 的族群照 `round13_research.m1_groups`（`mainstream_research.signal_day` 在同一個 T 算），"
    "重疊比例＝名單裡任一所屬產業（`group_members` 的 `group_id`）是 M1 當天選出的族群之一的檔數 ÷ BL1 當天的名單檔數；"
    "M1 當天沒有名單、BL1 沒有名單的日子不計入，天數另列；依年平均。只列出、不判定",
    "own": "BL1 訊號和本組報酬的名次相關：本組報酬＝自己對到、有報酬的組的 `grp_ret_20` 以 `m_ig` 加權平均（自己的組都沒有報酬就不計入）；"
    "每個 T 在母體中兩個都有值的檔算 `evidence_lib.spearman`，不足 3 檔或一邊全同的 T 不計入（天數另列），再依年平均。只列出、不判定",
    "electronics": "名單裡對到 `CR` 或 `CS` 的檔數（`m_ig` 在 `CR` 或 `CS` 大於 0）與名單的組數（名單各檔 `m_ig` > 0 的組的聯集個數）："
    "每天的數，依年列平均、最少與最多；每天有報酬的組數，依年列最少、中位、最多；名單不足 20 檔的訊號日列日期與檔數。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）；BL1、母體、有組的子母體各自的子帳戶沒有現金不買的檔次與訊號日數（`no_cash`、`no_cash_days`）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 有公司代號與依產業關聯表權重排的名單：只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR（#1523 統籌開單時決定，比照 #1 決定 7573363626）；"
    "公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、`ledger-entries.json` 這類只含日期、代碼與計數的檔",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "dn_ret_20", "groups",
               "valued", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "years", "short", "returns", "electronics", "overlap",
                 "sample", "switches", "strict", "members", "fill_days", "invested",
                 "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "io": {
                "flows": [FLOW_TABLE, list(FLOW_FIELDS), BASIS_FIELD],
                "sectors": [SECTOR_TABLE, list(SECTOR_FIELDS)],
                "manifest": [
                    MANIFEST_TABLE,
                    MANIFEST_TYPE,
                    MANIFEST_KEY,
                    list(MANIFEST_FIELDS),
                ],  # fmt: skip
                "kinds": [
                    EDITION,
                    OLD_KIND,
                    NEW_KIND,
                    OLD_LAST_YEAR,
                    NEW_FIRST_YEAR,
                    KIND_RULE,
                ],  # fmt: skip
                "groups": [
                    list(SECTORS),
                    MERGED,
                    OLD_PRODUCTS,
                    NEW_ROWS,
                    GROUP_RULE,
                    list(GROUPS),
                ],  # fmt: skip
                "block": [BLOCK_RULE, BLOCK_CELLS],
                "switches": [list(SWITCHES), SWITCH_RULE],
                "strict": [list(STRICT_SWITCHES), STRICT_RULE, STRICT_LOOKAHEAD],
                "refusals": TABLE_RULE,
            },
            "members": {
                "map": [MAP_NAME, MAP_SHA256],
                "rule": MEMBER_RULE,
                "reasons": REASON_RULE,
                # the member table, its sha256 and REMAP_2023 (M1's)
                "mainstream": [
                    ms.VERSION,
                    ms.definitions_sha256(),
                    ms.MEMBERS_SHA256,
                    ms.REMAP_2023,
                    ms.REMAP_BEFORE,
                ],  # fmt: skip
            },
            "dn_ret_20": {
                "window": WINDOW,
                # momentum_20 (Y4's)
                "y4": [r7.VERSION, r7.definitions_sha256()],
                "min_valid": MIN_VALID,
                "group_return": GROUP_RETURN_RULE,
                "downstream": DOWNSTREAM_RULE,
                "same": SAME_RULE,
            },
            "account": {
                "order": [ORDER, RANK_KEY],
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                "fill": FILL_RULE,
                # BD1's account without cash (simulate_with_cash with top,
                # NO_CASH_RULE, NO_CASH_COST)
                "bd1": [r43.VERSION, r43.definitions_sha256()],
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
                # K1's segment_window and fill_days; AR2's _fillable
                "k1": [r14.VERSION, r14.definitions_sha256()],
                "ar2": [r33.VERSION, r33.definitions_sha256()],
                # the population, the loading and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "electronics": list(ELECTRONICS),
                "not_industries": list(NOT_INDUSTRIES),
                # M1's groups (U2's m1_groups on mainstream_research)
                "u2": [r13.VERSION, r13.definitions_sha256()],
                "registered": [
                    REGISTERED_DAYS,
                    REGISTERED_SWITCH_COUNTS,
                    list(REGISTERED_YEAR_KEYS),
                    REGISTERED_YEARS,
                    list(WHOLE_YEARS),
                    list(ASKED_KEYS),
                    REGISTERED_BLOCK,
                    REGISTERED_SHARE,
                ],
                "few": FEW_NAMES,
                "source": SOURCE_NOTE,
                # 名單檔只留本機 (#1523 統籌開單時決定) and picks.csv's fields
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                # the days of 第 9 點
                "days": DAYS_RULE,
                # the summaries (round10's overlap_summary, round37's reductions)
                "share": [r10.VERSION, r10.definitions_sha256()],
                "percentile": [r37.VERSION, r37.definitions_sha256()],
                # the report lines (round5's _window_facts, _row, threshold;
                # round15's _excess_line) and round48's invested_estimate
                "r5": [r5.VERSION, r5.definitions_sha256()],
                "p1": [r15.VERSION, r15.definitions_sha256()],
                "bj1": [r48.VERSION, r48.definitions_sha256()],
            },
        },
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],  # exit_research.daily_limit by the bar's date (#922)
        "segments": SEGMENTS,
        "segment_rule": SEGMENT_RULE,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": MIN_T,
        "validation_min_t": VALIDATION_MIN_T,
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "min_lots": MIN_LOTS,
        "load_from": LOAD_FROM,
        "load": LOAD_RULE,
        # evidence.md 開頭「還原」: the stops in the adjusted prices
        "adjust": {
            "capital_reduction": CAPITAL_REDUCTION,
            "rule": ADJUST_RULE,
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the io tables, their
    fields, kinds, block and groups, the switches by both dates, the
    refusals, io_sector_map.json's sha256, the member table and REMAP_2023,
    m_ig, momentum_20, grp_ret_20 and its 5, w_dn and dn_ret_20, the ties,
    the order, N, K, the weights, the benchmark, the sub-population, the
    account without cash, the start and the bar exclusions, the listed parts
    and the registration's numbers, the segments, the costs, the limits, the
    adjustment and the tools imported).  A changed tool needs a new
    exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the groups and the map -------------------------------------------------------


def group_of_sector(sector: str) -> str:
    """``GROUP_RULE``: a merged sector's letter, or the sector itself."""

    for group, members in MERGED.items():
        if sector in members:
            return group
    return sector


def groups() -> tuple[str, ...]:
    """The 50 groups in the order of SECTORS."""

    out: list[str] = []
    for sector in SECTORS:
        group = group_of_sector(sector)
        if group not in out:
            out.append(group)
    return tuple(out)


GROUPS = groups()


def row_groups(kind: str) -> dict[str, str]:
    """The block's rows and their groups (``BLOCK_RULE``)."""

    if kind == OLD_KIND:
        return {code: group_of_sector(sector) for code, sector in OLD_PRODUCTS.items()}
    return {code: group_of_sector(sector) for code, sector in NEW_ROWS.items()}


def map_problems(path: Path = MAP_PATH) -> list[str]:
    """Refused before anything is read: the map must be PR #1455's."""

    if not path.is_file():
        return [f"{path} does not exist (the io_sector_map of PR #1455)"]
    digest = ex.file_sha256(path)
    if digest != MAP_SHA256:
        return [
            f"{path} has sha256 {digest}, not {MAP_SHA256} "
            "(docs/spec/evidence.md 第四十九輪：BL1「股票對到組」)"
        ]
    return []


@dataclass(frozen=True)
class SectorMap:
    """io_sector_map.json's codes as group weights (Fractions)."""

    codes: dict[str, tuple[tuple[str, Fraction], ...]]
    unmapped: frozenset[str]
    not_industries: frozenset[str]
    sectors: dict[str, tuple[str, ...]] = field(default_factory=dict)


def read_map(path: Path = MAP_PATH) -> SectorMap:
    document = json.loads(path.read_text(encoding="utf-8"))
    codes = {}
    sectors = {}
    for code, entry in document["codes"].items():
        sectors[code] = tuple(entry["sectors"])
        weights: dict[str, Fraction] = {}
        for sector, weight in entry["sectors"].items():
            if sector not in SECTORS:
                raise ValueError(f"{MAP_NAME}: {code} has the sector {sector}")
            group = group_of_sector(sector)
            weights[group] = weights.get(group, Fraction(0)) + Fraction(str(weight))
        codes[code] = tuple(sorted(weights.items()))
    return SectorMap(
        codes,
        frozenset(document["unmapped"]),
        frozenset(document["not_industries"]),
        sectors,
    )


Composition = tuple[tuple[str, Fraction], ...]


def composition(codes: frozenset[str], sector_map: SectorMap) -> Composition | None:
    """``MEMBER_RULE``: m_ig of one instrument's codes, or None."""

    mapped = sorted(code for code in codes if code in sector_map.codes)
    if not mapped:
        return None
    weights: dict[str, Fraction] = {}
    for code in mapped:
        for group, weight in sector_map.codes[code]:
            weights[group] = weights.get(group, Fraction(0)) + weight
    count = len(mapped)
    return tuple(sorted((group, weight / count) for group, weight in weights.items()))


def reason_of(codes: frozenset[str], sector_map: SectorMap) -> str:
    """``REASON_RULE`` of an instrument in T's snapshot without a group."""

    if any(code in sector_map.unmapped for code in codes):
        return "unmapped"
    if any(code in sector_map.not_industries for code in codes):
        return "not_industries"
    return "other_code"


@dataclass(frozen=True)
class Holding:
    """One instrument in T's snapshot: its codes and its groups (group_id)."""

    codes: frozenset[str]
    group_ids: frozenset[str]
    remapped: bool


def members_on(gctx: ms.Context, day: date) -> tuple[date | None, dict[int, Holding]]:
    """``MEMBER_RULE``: T's snapshot and each instrument's codes in it, the
    same rows as ``mainstream_research.group_members`` (its group_of)."""

    snapshot = ms.snapshot_on(gctx, day)
    if snapshot is None:
        return None, {}
    codes: dict[int, set[str]] = {}
    ids: dict[int, set[str]] = {}
    moved: set[int] = set()
    for member in gctx.snapshots[snapshot]:
        instrument_id = ms.instrument_on(gctx, member, day)
        if instrument_id is None:
            continue
        group_id = ms.group_of(member, snapshot)
        if group_id is None:
            continue
        code = member.code
        if group_id != member.group_id:  # put back by REMAP_2023
            code = ms.REMAP_2023[member.symbol][1]
            moved.add(instrument_id)
        codes.setdefault(instrument_id, set()).add(code)
        ids.setdefault(instrument_id, set()).add(group_id)
    return snapshot, {
        i: Holding(frozenset(codes[i]), frozenset(ids[i]), i in moved) for i in codes
    }


# --- the io tables ----------------------------------------------------------------


TableKey = tuple[int, str]


def candidate(year: int, kind: str) -> bool:
    """``KIND_RULE``."""

    return (kind == OLD_KIND and year <= OLD_LAST_YEAR) or (
        kind == NEW_KIND and year >= NEW_FIRST_YEAR
    )


def _day(value: Any) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


@dataclass
class Table:
    """One io table of KIND_RULE: its facts (counts and codes) and U."""

    year: int
    kind: str
    cells: int = 0  # the table's rows in io_flows
    available: set = field(default_factory=set)  # its rows' available_date
    basis: set = field(default_factory=set)
    duplicates: int = 0
    block: int = 0
    zero: int = 0
    negative: int = 0
    zero_rows: list[str] = field(default_factory=list)
    zero_columns: list[str] = field(default_factory=list)
    u: dict[str, dict[str, float]] = field(default_factory=dict)
    manifest: dict[str, Any] | None = None
    sectors: dict[str, dict[str, tuple[int, bool]]] = field(default_factory=dict)

    @property
    def key(self) -> TableKey:
        return (self.year, self.kind)

    @property
    def available_date(self) -> date | None:
        return next(iter(self.available)) if len(self.available) == 1 else None

    def facts(self) -> dict[str, Any]:
        m = self.manifest or {}
        return {
            "edition": EDITION,
            "year": self.year,
            "table_kind": self.kind,
            "block_cells": self.block,
            "zero_cells": self.zero,
            "negative_cells": self.negative,
            "text_cells": m.get("text_cells"),
            "zero_rows": self.zero_rows,
            "zero_columns": self.zero_columns,
            "cells": self.cells,
            "manifest_cells": m.get("cells"),
            "available_date": self.available_date,
            "available_basis": sorted(self.basis),
            "file_date": m.get("file_date"),
            "file_sha256": m.get("file_sha256"),
            "status": m.get("status"),
            "duplicates": self.duplicates,
            "position_order": self.position_order(),
        }

    def position_order(self) -> bool | None:
        """io_sectors' positions put the block's codes in the written order
        (the rows 01～ and the columns AA～SC, so the 2017 tables' row k is
        column k); not True is asked before the exploration (``questions``),
        the block is taken by the codes either way."""

        rows = self.sectors.get("row") or {}
        columns = self.sectors.get("column") or {}
        written_rows = list(row_groups(self.kind))
        if not all(code in rows for code in written_rows) or not all(
            code in columns for code in SECTORS
        ):
            return None
        by_row = sorted(written_rows, key=lambda code: rows[code][0])
        by_column = sorted(SECTORS, key=lambda code: columns[code][0])
        return by_row == written_rows and by_column == list(SECTORS)


@dataclass
class Io:
    """The io tables of KIND_RULE, the switches by both dates and the
    problems found (all before the bars)."""

    tables: dict[TableKey, Table] = field(default_factory=dict)
    starts: dict[TableKey, date | None] = field(default_factory=dict)
    strict_starts: dict[TableKey, date | None] = field(default_factory=dict)
    schedule: tuple = ()
    strict: tuple = ()
    problems: list[str] = field(default_factory=list)
    present: dict[str, bool] = field(default_factory=dict)

    def on(self, day: date, strict: bool = False) -> Table | None:
        """``SWITCH_RULE`` (or ``STRICT_RULE``): T's table."""

        found = table_on(self.strict_starts if strict else self.starts, day)
        return None if found is None else self.tables[found]


def table_on(starts: dict[TableKey, date | None], day: date) -> TableKey | None:
    """Of the tables with a start ≤ ``day``, the one of the largest year."""

    found = [key for key, start in starts.items() if start is not None and start <= day]
    return max(found) if found else None


def schedule_of(starts: dict[TableKey, date | None], first: date, last: date) -> tuple:
    """The switches from ``first`` to ``last``: (the start, year, kind) of the
    table on ``first`` and of each later change, by the day."""

    out = []
    current = table_on(starts, first)
    if current is not None:
        out.append((starts[current], *current))
    days = sorted({d for d in starts.values() if d is not None and first < d <= last})
    for day in days:
        found = table_on(starts, day)
        if found != current:
            current = found
            out.append((day, *found))
    return tuple(out)


def _manifest(con) -> dict[TableKey, dict[str, Any]]:
    out = {}
    for key, status, metadata in con.execute(
        f"select request_key, status, sl_json(metadata_json) from {MANIFEST_TABLE} "
        "where run_type = ? and request_key like ?",
        (MANIFEST_TYPE, MANIFEST_KEY.format(edition=EDITION, year="%", kind="%")),
    ):
        parts = str(key).split(":")
        if len(parts) != 4:
            continue
        try:
            year = int(parts[2])
        except ValueError:
            continue
        data = metadata if isinstance(metadata, dict) else json.loads(metadata or "{}")
        text = data.get("text_cells")
        out[(year, parts[3])] = {
            "status": status,
            "file_date": data.get("file_date"),
            "file_sha256": data.get("file_sha256"),
            "cells": data.get("cells"),
            "text_cells": len(text) if isinstance(text, list) else text,
        }
    return out


def _next_session(con, day: date) -> date | None:
    """``STRICT_RULE``: the first session after ``day``."""

    report = lib.research_report()
    found = report.market_sessions(
        con, day + timedelta(days=1), day + timedelta(days=STRICT_LOOKAHEAD)
    )
    return found[0] if found else None


def read_io(db: Path) -> Io:
    """``TABLE_RULE``: the io tables of KIND_RULE, their block summed into U,
    the switches by both dates and the refusals; nothing of the bars but the
    sessions after each file_date."""

    out = Io()
    out.present = {
        name: has_table(db, name) for name in (FLOW_TABLE, SECTOR_TABLE, MANIFEST_TABLE)
    }
    for name in (FLOW_TABLE, SECTOR_TABLE):
        if not out.present[name]:
            out.problems.append(
                f"{db} has no {name} table (docs/spec/evidence.md 第四十九輪「需要的資料」)"
            )
    if out.problems:
        return out
    con = lib.connect_read_only(db)
    try:
        manifest = _manifest(con) if out.present[MANIFEST_TABLE] else {}
        if not manifest:
            out.problems.append(
                f"{db} has no io_tables manifest in {MANIFEST_TABLE} "
                "(docs/spec/evidence.md 第四十九輪「需要的資料」)"
            )
            return out
        seen: dict[TableKey, set] = {}
        rows_of: dict[TableKey, dict[str, str]] = {}
        cells: dict[TableKey, list] = {}
        fields = ", ".join((*FLOW_FIELDS, BASIS_FIELD))
        for edition, year, kind, row, col, value, available, basis in con.execute(
            f"select {fields} from {FLOW_TABLE} where edition = ? and table_kind in (?, ?) "
            "order by year, table_kind, row_code, col_code",
            (EDITION, OLD_KIND, NEW_KIND),
        ):
            year = int(year)
            if not candidate(year, kind):
                continue
            key = (year, kind)
            table = out.tables.get(key)
            if table is None:
                table = out.tables[key] = Table(year, kind)
                seen[key] = set()
                rows_of[key] = row_groups(kind)
                cells[key] = []
            table.cells += 1
            table.available.add(_day(available))
            table.basis.add(basis)
            if (row, col) in seen[key]:
                table.duplicates += 1
                continue
            seen[key].add((row, col))
            if row in rows_of[key] and col in SECTORS:
                cells[key].append((row, col, float(value)))
        for year, kind, axis, code, position, total in con.execute(
            f"select year, table_kind, {', '.join(SECTOR_FIELDS)} from {SECTOR_TABLE} "
            "where edition = ? and table_kind in (?, ?)",
            (EDITION, OLD_KIND, NEW_KIND),
        ):
            table = out.tables.get((int(year), kind))
            if table is not None:
                table.sectors.setdefault(axis, {})[code] = (int(position), bool(total))
        for key, table in out.tables.items():
            table.manifest = manifest.get(key)
            _block(table, cells[key], rows_of[key])
        out.starts = {key: t.available_date for key, t in out.tables.items()}
        sessions: dict[date, date | None] = {}
        for key, table in out.tables.items():
            found = _day((table.manifest or {}).get("file_date"))
            if found is None:
                out.strict_starts[key] = table.available_date
                continue
            if found not in sessions:
                sessions[found] = _next_session(con, found)
            out.strict_starts[key] = sessions[found]
    finally:
        con.close()
    out.problems += table_problems(out)
    last = SEGMENTS[USED][1]
    out.schedule = schedule_of(out.starts, FIRST_SIGNAL, last)
    out.strict = schedule_of(out.strict_starts, FIRST_SIGNAL, last)
    for label, mine, theirs in (
        ("available_date", out.schedule, SWITCHES),
        ("file_date", out.strict, STRICT_SWITCHES),
    ):
        if mine != tuple(theirs):
            out.problems.append(
                f"the switches by {label} are {_switch_text(mine)}, not "
                f"{_switch_text(theirs)} (docs/spec/evidence.md 第四十九輪「換表日」)"
            )
    return out


def _switch_text(rows) -> str:
    return "; ".join(f"{day} {year} {kind}" for day, year, kind in rows) or "none"


def _block(table: Table, cells: list, rows: dict[str, str]) -> None:
    """``BLOCK_RULE``, ``GROUP_RULE``: the block's counts and U."""

    table.block = len(cells)
    row_sums: dict[str, int] = Counter()
    col_sums: dict[str, int] = Counter()
    for row, col, value in cells:
        table.zero += value == 0
        table.negative += value < 0
        row_sums[row] += value != 0
        col_sums[col] += value != 0
        a, b = rows[row], group_of_sector(col)
        part = table.u.setdefault(a, {})
        part[b] = part.get(b, 0.0) + value
    present_rows = {row for row, _c, _v in cells}
    present_cols = {col for _r, col, _v in cells}
    table.zero_rows = sorted(r for r in present_rows if not row_sums[r])
    table.zero_columns = [c for c in SECTORS if c in present_cols and not col_sums[c]]


def table_problems(io: Io) -> list[str]:
    """``TABLE_RULE`` on the tables read (the switches apart)."""

    problems = []
    where = "docs/spec/evidence.md 第四十九輪「用哪一種表、哪一塊」「換表日」"
    for key, table in sorted(io.tables.items()):
        if len(table.available) > 1:
            dates = sorted(str(d) for d in table.available)
            problems.append(
                f"{EDITION} {table.year} {table.kind}: its rows' available_date "
                f"differ ({', '.join(dates)}) ({where})"
            )
        if table.duplicates:
            problems.append(
                f"{EDITION} {table.year} {table.kind}: {table.duplicates} cells twice ({where})"
            )
    for day, year, kind in SWITCHES:
        table = io.tables.get((year, kind))
        name = f"{EDITION} {year} {kind}"
        if table is None:
            problems.append(f"{name}: not in {FLOW_TABLE} ({where})")
            continue
        if table.manifest is None:
            problems.append(f"{name}: no manifest row in {MANIFEST_TABLE} ({where})")
        for axis, codes in (("row", list(row_groups(kind))), ("column", list(SECTORS))):
            listed = table.sectors.get(axis) or {}
            missing = [code for code in codes if code not in listed]
            totals = [code for code in codes if code in listed and listed[code][1]]
            if missing:
                problems.append(
                    f"{name}: {SECTOR_TABLE} has no {axis} {', '.join(missing)} ({where})"
                )
            if totals:
                problems.append(
                    f"{name}: {SECTOR_TABLE} marks the {axis} {', '.join(totals)} "
                    f"is_total ({where})"
                )
        if table.block != BLOCK_CELLS[kind]:
            problems.append(
                f"{name}: the block has {table.block:,} cells, not "
                f"{BLOCK_CELLS[kind]:,} ({where})"
            )
        if len(table.available) == 1 and table.available_date != day:
            problems.append(
                f"{name}: available_date {table.available_date}, not {day} ({where})"
            )
    return problems


def io_problems(db: Path) -> list[str]:
    """Every run, --coverage-only too, refused before the bars are read."""

    return read_io(db).problems


has_table = r33.has_table


# --- the context ------------------------------------------------------------------


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes and the
    turnovers), the member snapshots (``mainstream_research``'s context on
    the same market), the io tables and the map.  One panel."""

    base: ex.Context
    groups: ms.Context | None = None
    io: Io = field(default_factory=Io)
    sector_map: SectorMap | None = None
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    members_read: dict[str, Any] = field(default_factory=dict)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


reduction_adjusted = r42.reduction_adjusted


def members_read(snapshots: dict[date, list[ms.Member]]) -> dict[str, Any]:
    """The snapshots read and their rows of NOT_INDUSTRIES codes."""

    days = sorted(snapshots)
    rows = Counter(
        member.code
        for day in days
        for member in snapshots[day]
        if member.code in NOT_INDUSTRIES
    )
    return {
        "snapshots": len(days),
        "first": days[0].isoformat() if days else None,
        "last": days[-1].isoformat() if days else None,
        "not_industry_rows": dict(sorted(rows.items())),
    }


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``), the member snapshots to ``end``, the io
    tables and the map; no bar nor snapshot after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    snapshots = ms.read_members(members, end)
    groups_ = ms.build_context(base.market, snapshots)
    member_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    io = read_io(db)
    if io.problems:
        raise ValueError("; ".join(io.problems))
    return Context(
        base,
        groups_,
        io,
        read_map(),
        load_seconds={
            "panel": panel_seconds,
            "members": member_seconds,
            "io": time.monotonic() - t0,
        },
        members_read=members_read(snapshots),
    )


# --- BL1: the groups' returns and the list -----------------------------------------


momentum_20 = r7.momentum_20
segment_window = r14.segment_window
fill_days = r14.fill_days
_fillable = r33._fillable
_window_facts = r5._window_facts
simulate_with_cash = r43.simulate_with_cash
overlap_summary = r10.overlap_summary
m1_groups = r13.m1_groups


def group_returns(
    comps: dict[int, Composition], momentum: dict[int, float]
) -> dict[str, float]:
    """``GROUP_RETURN_RULE``: the groups with at least MIN_VALID valued members."""

    num: dict[str, float] = {}
    den: dict[str, float] = {}
    count: Counter = Counter()
    for instrument_id in sorted(comps):
        value = momentum.get(instrument_id)
        if value is None:
            continue
        for group, weight in comps[instrument_id]:
            w = float(weight)
            num[group] = num.get(group, 0.0) + w * value
            den[group] = den.get(group, 0.0) + w
            count[group] += 1
    return {g: num[g] / den[g] for g in num if count[g] >= MIN_VALID and den[g] > 0}


@dataclass(frozen=True)
class Downstream:
    value: float | None
    dropped: bool  # a positive or negative U[g, j] of a group without a return
    zero: bool  # a g whose rest is not > 0: missing


def downstream(
    comp: Composition, returns: dict[str, float], u: dict[str, dict[str, float]]
) -> Downstream:
    """``DOWNSTREAM_RULE`` of one composition with one table's U."""

    own = {group for group, _w in comp}
    value = 0.0
    dropped = zero = False
    for group, weight in comp:
        row = u.get(group, {})
        num = den = 0.0
        for other in GROUPS:
            if other in own:
                continue
            flow = row.get(other, 0.0)
            if other not in returns:
                dropped = dropped or flow != 0
                continue
            num += flow * returns[other]
            den += flow
        if not den > 0:
            zero = True
            continue
        value += float(weight) * num / den
    return Downstream(None if zero else value, dropped, zero)


def own_return(comp: Composition, returns: dict[str, float]) -> float | None:
    """``LISTED_RULES["own"]``: the own groups' returns weighted by m_ig."""

    num = den = 0.0
    for group, weight in comp:
        if group in returns:
            num += float(weight) * returns[group]
            den += float(weight)
    return num / den if den > 0 else None


def ranked(day: date, values: dict[int, float]) -> list[int]:
    """``ORDER``: dn_ret_20 large first, then the hash."""

    return sorted(
        values,
        key=lambda i: pr.ranking_key(
            {RANK_KEY: values[i]}, (RANK_KEY,), pr.tie_break(day, i)
        ),
    )


@dataclass
class Day:
    """One signal date's names: the population, the compositions, the
    reasons, the groups' returns and dn_ret_20 by table."""

    population: list[int]
    holdings: dict[int, Holding]
    comps: dict[int, Composition]
    reasons: dict[int, str]
    momentum: dict[int, float]
    returns: dict[str, float]
    snapshot: date | None


def signal_day(ctx: Any, at: int) -> Day:
    """T's population, codes, m_ig, momentum_20 and the groups' returns."""

    panel = ctx.panel
    day = panel.sessions[at]
    every = lib.universe(panel, day, MIN_LOTS)
    snapshot, holdings = members_on(ctx.groups, day)
    comps: dict[int, Composition] = {}
    reasons: dict[int, str] = {}
    momentum: dict[int, float] = {}
    cache: dict[frozenset, Composition | None] = {}
    population = []
    for item, k in every:
        instrument_id = item.instrument_id
        population.append(instrument_id)
        value = momentum_20(ctx, item, k)
        if value is not None:
            momentum[instrument_id] = value
        holding = holdings.get(instrument_id)
        if holding is None:
            reasons[instrument_id] = "not_in_members"
            continue
        if holding.codes not in cache:
            cache[holding.codes] = composition(holding.codes, ctx.sector_map)
        comp = cache[holding.codes]
        if comp is None:
            reasons[instrument_id] = reason_of(holding.codes, ctx.sector_map)
        else:
            comps[instrument_id] = comp
    returns = group_returns(comps, momentum)
    return Day(population, holdings, comps, reasons, momentum, returns, snapshot)


def values_of(
    d: Day, table: Table | None
) -> tuple[dict[int, float], dict[int, Downstream]]:
    """``SAME_RULE``: dn_ret_20 once per composition, given to its members."""

    if table is None:
        return {}, {}
    by_comp: dict[Composition, Downstream] = {}
    found: dict[int, Downstream] = {}
    for instrument_id, comp in d.comps.items():
        if comp not in by_comp:
            by_comp[comp] = downstream(comp, d.returns, table.u)
        found[instrument_id] = by_comp[comp]
    values = {i: f.value for i, f in found.items() if f.value is not None}
    return values, found


def _stats(values: list[float]) -> dict[str, Any]:
    return {
        "days": len(values),
        "mean": statistics.fmean(values) if values else None,
        "min": min(values) if values else None,
        "median": statistics.median(values) if values else None,
        "max": max(values) if values else None,
    }


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    strict_picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    years: dict[str, Counter] = field(default_factory=dict)
    short: list[tuple[str, int]] = field(default_factory=list)  # < FEW_NAMES
    returns: dict[str, list[int]] = field(default_factory=dict)
    electronics: dict[str, list[int]] = field(default_factory=dict)
    list_groups: dict[str, list[int]] = field(default_factory=dict)
    overlap: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: {"m1": {}, "own": {}}
    )
    apart: Counter = field(default_factory=Counter)
    samples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    tables: list[tuple[str, int, str]] = field(default_factory=list)  # (T, year, kind)
    strict_tables: list[tuple[str, int | None, str | None]] = field(
        default_factory=list
    )
    snapshots: set = field(default_factory=set)
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    filled: dict[int, int] = field(default_factory=dict)  # buy session -> names
    strict_first: int | None = None  # the first buy session with a strict table
    strict_no_table: int = 0


def _sample(d: Day, sector_map: SectorMap) -> dict[str, Any]:
    """第 9 點's columns on one sampled signal date."""

    inside = set(d.population)
    sectors: set[str] = set()
    for instrument_id in inside:
        holding = d.holdings.get(instrument_id)
        if holding is None or instrument_id not in d.comps:
            continue
        for code in holding.codes:
            sectors.update(sector_map.sectors.get(code, ()))
    return {
        "population": len(d.population),
        "grouped": len(d.comps),
        "electronics": sum(_electronic(c) for c in d.comps.values()),
        "unmapped": sum(r == "unmapped" for r in d.reasons.values()),
        "not_in_members": sum(r == "not_in_members" for r in d.reasons.values()),
        "sectors": len(sectors),
    }


def _electronic(comp: Composition) -> bool:
    return any(group in ELECTRONICS and weight > 0 for group, weight in comp)


def plan_bl1(
    ctx: Any, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True,
    strict: bool = True,
) -> Plan:  # fmt: skip
    """BL1 第 2～5 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    population's members with a dn_ret_20, the first 20; the population and
    the sub-population every signal date; the listed parts (第 11 點) and the
    list by the strict date."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = out.years.setdefault(key, Counter())
        t0 = time.perf_counter()
        d = signal_day(ctx, at)
        if d.snapshot is not None:
            out.snapshots.add(d.snapshot)
        table = ctx.io.on(day)
        out.tables.append((day.isoformat(), *(table.key if table else (None, None))))
        values, found = values_of(d, table)
        order = ranked(day, values)
        chosen = order[:top]
        ctx.seconds["names"] += time.perf_counter() - t0
        year["population"] += len(d.population)
        year["grouped"] += len(d.comps)
        year["electronics"] += sum(_electronic(c) for c in d.comps.values())
        year.update(d.reasons.values())
        for instrument_id in d.population:
            holding = d.holdings.get(instrument_id)
            if holding is not None:
                year["multi_code"] += len(holding.codes) > 1
                year["remapped"] += holding.remapped
                year["not_industry_names"] += any(
                    code in NOT_INDUSTRIES for code in holding.codes
                )
        year["no_momentum"] += sum(i not in d.momentum for i in d.comps)
        year["dropped"] += sum(f.dropped for f in found.values())
        year["zero_left"] += sum(f.zero for f in found.values())
        year["valued"] += len(values)
        year["listed"] += len(chosen)
        out.returns.setdefault(key, []).append(len(d.returns))
        if len(chosen) < FEW_NAMES:
            out.short.append((day.isoformat(), len(chosen)))
        if at == 0 or sessions[at - 1].month != day.month:
            out.samples.setdefault(key, []).append(
                {"day": day.isoformat(), **_sample(d, ctx.sector_map)}
            )
        out.population[at + 1] = d.population
        out.subset[at + 1] = order
        t0 = time.perf_counter()
        if strict:
            strict_table = ctx.io.on(day, strict=True)
            out.strict_tables.append(
                (day.isoformat(), *(strict_table.key if strict_table else (None, None)))
            )
            if strict_table is None:
                out.strict_no_table += 1
            else:
                if out.strict_first is None:
                    out.strict_first = at + 1
                same = table is not None and strict_table.key == table.key
                strict_values = values if same else values_of(d, strict_table)[0]
                out.strict_picks[at + 1] = ranked(day, strict_values)[:top]
        ctx.seconds["strict"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        _own(d, values, key, out)
        ctx.seconds["own"] += time.perf_counter() - t0
        if not chosen:
            out.apart["no_list"] += 1
            continue
        out.list_days += 1
        year["list_days"] += 1
        filled = _fillable(ctx, chosen, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        if filled:
            out.filled[at + 1] = len(filled)
        listed_groups = {g for i in chosen for g, w in d.comps[i] if w > 0}
        out.electronics.setdefault(key, []).append(
            sum(_electronic(d.comps[i]) for i in chosen)
        )
        out.list_groups.setdefault(key, []).append(len(listed_groups))
        t0 = time.perf_counter()
        m1 = m1_groups(ctx, at)
        if not m1:
            out.apart["no_m1"] += 1
        else:
            hits = sum(bool(d.holdings[i].group_ids & m1) for i in chosen)
            out.overlap["m1"].setdefault(key, []).append(hits / len(chosen))
        ctx.seconds["m1"] += time.perf_counter() - t0
        if not keep_rows:
            continue
        out.picks[at + 1] = chosen
        for place, instrument_id in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "dn_ret_20": f"{values[instrument_id]:.10f}",
                    "groups": "+".join(g for g, _w in d.comps[instrument_id]),
                    "valued": len(values),
                    "tie": pr.tie_break(day, instrument_id)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
        out.subset = {}
        out.strict_picks = {}
    out.years = {key: out.years[key] for key in sorted(out.years)}
    return out


def _own(d: Day, values: dict[int, float], key: str, out: Plan) -> None:
    """``LISTED_RULES["own"]`` on one T."""

    xs, ys = [], []
    for instrument_id in d.population:
        if instrument_id not in values:
            continue
        own = own_return(d.comps[instrument_id], d.returns)
        if own is None:
            out.apart["own_missing"] += 1
            continue
        xs.append(values[instrument_id])
        ys.append(own)
    rho = lib.spearman(xs, ys)
    if rho is None:
        out.apart["own_days_missing"] += 1
    else:
        out.overlap["own"].setdefault(key, []).append(rho)


def switches_of(tables: list[tuple]) -> list[tuple[str, int | None, str | None]]:
    """The signal dates whose table is not the previous one's (the first
    signal date not counted)."""

    return [row for previous, row in zip(tables, tables[1:]) if row[1:] != previous[1:]]


def sample_summary(samples: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """第 9 點's table: each year's median of its sampled months."""

    out = {}
    for year, rows in sorted(samples.items()):
        part: dict[str, Any] = {"months": len(rows)}
        for key in REGISTERED_YEAR_KEYS:
            values = [row[key] for row in rows if row[key] is not None]
            part[key] = statistics.median(values) if values else None
        out[year] = part
    return out


def taiex_days(ctx: Context) -> list[date]:
    """``DAYS_RULE``: TAIEX's trading dates in the research DB (the panel's
    ``index_close``, read from the copy's start to the segment's end)."""

    return sorted(ctx.panel.index_close)


def segment_days(sessions: list[date], segment: str) -> int:
    """第 9 點's 交易日: the sessions from the first signal date (the
    exploration) or the segment's first day to its last day; ``strict`` from
    the first strict switch to the exploration's end, ``no_table`` the
    exploration's before it."""

    strict_first = STRICT_SWITCHES[0][0]
    if segment == "strict":
        start, end = strict_first, SEGMENTS[EXPLORATION][1]
    elif segment == "no_table":
        return sum(FIRST_SIGNAL <= d < strict_first for d in sessions)
    else:
        first_day, end = SEGMENTS[segment]
        start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in sessions)


def _differs(mine, theirs) -> bool:
    if theirs is None or mine is None:
        return mine != theirs
    if theirs == 0:
        return mine != 0
    return abs(mine / theirs - 1) > REGISTERED_SHARE


def questions(
    result: dict[str, Any],
    segment: str,
    sessions: list[date],
    io: dict[str, Any],
    panel_sessions: list[date] | None = None,
) -> dict[str, Any]:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    days = {segment: segment_days(sessions, segment)}
    if segment == EXPLORATION:
        days["strict"] = segment_days(sessions, "strict")
        days["no_table"] = segment_days(sessions, "no_table")
    # [TAIEX's days, the registration's, differ, the panel's sessions (listed)]
    day_rows = {
        key: [
            n,
            REGISTERED_DAYS[key],
            n != REGISTERED_DAYS[key],
            None if panel_sessions is None else segment_days(panel_sessions, key),
        ]
        for key, n in days.items()
    }
    sample = result.get("sample") or {}
    years = {}
    for year in WHOLE_YEARS:
        if year not in sample:
            continue
        theirs = dict(zip(REGISTERED_YEAR_KEYS, REGISTERED_YEARS[year]))
        mine = sample[year]
        years[year] = {
            key: [
                mine.get(key),
                theirs[key],
                key in ASKED_KEYS and _differs(mine.get(key), theirs[key]),
            ]
            for key in REGISTERED_YEAR_KEYS
        }
    switches = result.get("switches") or {}
    count = len(switches.get("dates") or [])
    switch_row = [count, REGISTERED_SWITCH_COUNTS[segment],
                  count != REGISTERED_SWITCH_COUNTS[segment]]  # fmt: skip
    members = result.get("members") or {}
    not_industry = {
        "member_rows": sum((members.get("not_industry_rows") or {}).values()),
        "population": members.get("not_industry_names", 0),
    }
    used = {tuple(key) for key in switches.get("used") or []}
    block = {
        f"{t['year']} {t['table_kind']}": [t["negative_cells"], t["text_cells"]]
        for t in io.get("tables", [])
        if (t["year"], t["table_kind"]) in used
        and (t["negative_cells"] or t["text_cells"])
    }
    # 統籌 review 必修 4: the rows 01～ against the columns AA～SC by position
    order = {
        f"{t['year']} {t['table_kind']}": t["position_order"]
        for t in io.get("tables", [])
        if (t["year"], t["table_kind"]) in used and t["position_order"] is not True
    }
    out = {
        "days": day_rows,
        "switches": switch_row,
        "years": years,
        "short": list(result.get("short") or []),
        "block": block,
        "position_order": order,
        "not_industries": not_industry,
    }
    out["ask"] = bool(
        any(row[2] for row in day_rows.values())
        or switch_row[2]
        or any(cell[2] for row in years.values() for cell in row.values())
        or out["short"]
        or block
        or order
        or not_industry["member_rows"]
        or not_industry["population"]
    )
    return out


def block_comparison(io: dict[str, Any]) -> dict[str, Any]:
    """範圍第 4 項 「中間投入區塊」: each table against the registration."""

    out = {}
    for t in io.get("tables", []):
        out[f"{t['year']} {t['table_kind']}"] = {
            "negative": [t["negative_cells"], REGISTERED_BLOCK["negative"]],
            "text_cells": [t["text_cells"], REGISTERED_BLOCK["text_cells"]],
            "zero_rows": [t["zero_rows"], REGISTERED_BLOCK["zero_rows"]],
            "zero_columns": [t["zero_columns"], REGISTERED_BLOCK["zero_columns"]],
            "block_cells": [t["block_cells"], BLOCK_CELLS[t["table_kind"]]],
        }
    return out


invested_estimate = r48.invested_estimate


def io_facts(io: Io) -> dict[str, Any]:
    """The tables of SWITCHES (counts, codes, dates and hashes only) and the
    switches by both dates."""

    tables = []
    for _day_, year, kind in SWITCHES:
        table = io.tables.get((year, kind))
        if table is not None:
            tables.append(table.facts())
    return {
        "tables": tables,
        "switches": [list(row) for row in io.schedule],
        "strict": [list(row) for row in io.strict],
        "present": dict(io.present),
    }


# --- one hypothesis on one segment ------------------------------------------------


def _result(name: str, segment: str) -> dict[str, Any]:
    return {
        "hypothesis": name,
        "engine": HYPOTHESES[name]["engine"],
        "segment": segment,
        "verdict": None if segment == USED else ex.UNDECIDED,
        "reason": None,
        "window": {"days": 0},
        "prerequisites": None,
    }


def _prerequisites(
    db: Path, result: dict[str, Any], segment: str, sessions, first: int, last: int
) -> bool:
    """docs 段長下限、先決條件: False (not run) when they fail."""

    days = last - first + 1
    need = MIN_SEGMENT_DAYS[segment]
    delisted = ex.delisted_count(db, sessions[first], sessions[last])
    result["prerequisites"] = {
        "days": days,
        "min_days": need,
        "delisted": delisted,
        "ok": days >= need and delisted > 0,
    }
    if not result["prerequisites"]["ok"]:
        result["reason"] = "segment_too_short" if days < need else "no_delisted"
        return False
    return True


def engines(
    ctx: Any, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population, the sub-population): the first N,
    1/N of T's account each; the population and the sub-population every
    signal date, 1/n each; K = hold; an account without cash does not buy."""

    spec = HYPOTHESES[name]
    hold = spec["hold"]
    mine = simulate_with_cash(planned.picks, ctx.quote, first, last, hold, spec["top"])
    population = simulate_with_cash(
        planned.population, ctx.quote, first, last, hold, None
    )
    subset = simulate_with_cash(planned.subset, ctx.quote, first, last, hold, None)
    return mine, population, subset


def strict_engines(
    ctx: Any, name: str, planned: Plan, first: int, last: int
) -> dict[str, Any] | None:
    """``LISTED_RULES["strict"]``: BL1 and the population by the strict
    switch, from the first buy session with a strict table."""

    spec = HYPOTHESES[name]
    start = planned.strict_first
    if start is None:
        return None
    start = max(start, first)
    hold = spec["hold"]
    mine = simulate_with_cash(
        planned.strict_picks, ctx.quote, start, last, hold, spec["top"]
    )
    population = simulate_with_cash(
        planned.population, ctx.quote, start, last, hold, None
    )
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    sessions = ctx.panel.sessions
    return {
        "first_signal": sessions[start - 1].isoformat(),
        "first_session": sessions[start].isoformat(),
        "excess": pr.excess_metrics([a - b for a, b in zip(returns, others)]),
        "absolute": statistics.fmean(returns) if returns else None,
        "invested": statistics.fmean(mine.invested) if mine.invested else None,
        "counts": {
            k: mine.counts.get(k, 0) for k in ("bought", "no_cash", "no_cash_days")
        },
    }


def _listed(planned: Plan) -> dict[str, Any]:
    switch_dates = switches_of(planned.tables)
    strict_dates = switches_of(planned.strict_tables)
    return {
        "years": {key: dict(row) for key, row in planned.years.items()},
        "short": planned.short,
        "returns": {
            key: _stats(values) for key, values in sorted(planned.returns.items())
        },
        "electronics": {
            "names": {k: _stats(v) for k, v in sorted(planned.electronics.items())},
            "groups": {k: _stats(v) for k, v in sorted(planned.list_groups.items())},
        },
        "overlap": {
            "m1": overlap_summary(planned.overlap["m1"]),
            "own": overlap_summary(planned.overlap["own"]),
            "apart": dict(planned.apart),
        },
        "sample": sample_summary(planned.samples),
        "switches": {
            "first": list(planned.tables[0]) if planned.tables else None,
            "dates": [list(row) for row in switch_dates],
            "used": sorted(
                {
                    (r[1], r[2])
                    for r in (*planned.tables, *planned.strict_tables)
                    if r[1] is not None
                }
            ),  # fmt: skip
        },
        "strict": {
            "no_table_days": planned.strict_no_table,
            "first": next(
                (list(r) for r in planned.strict_tables if r[1] is not None), None
            ),
            "dates": [list(row) for row in strict_dates],
        },
        "members": {
            "snapshots": len(planned.snapshots),
            "first": min(planned.snapshots).isoformat() if planned.snapshots else None,
            "last": max(planned.snapshots).isoformat() if planned.snapshots else None,
            "remapped": sum(row.get("remapped", 0) for row in planned.years.values()),
            "multi_code": sum(
                row.get("multi_code", 0) for row in planned.years.values()
            ),
            "not_industry_names": sum(
                row.get("not_industry_names", 0) for row in planned.years.values()
            ),
        },
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BL1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window_ = segment_window(sessions, segment, spec)
    if window_ is None:
        result["reason"] = "no_sessions"
        return result
    first, last = window_
    days = last - first + 1
    result["window"] = _window_facts(sessions, window_)
    if segment != USED and not coverage_only:
        if not _prerequisites(db, result, segment, sessions, first, last):
            return result
    ctx.seconds.clear()
    started = time.monotonic()
    planned = plan_bl1(
        ctx, spec, first, last, keep_rows=not coverage_only, strict=segment != USED
    )
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result.update(_listed(planned))
    result["members"].update(
        {"not_industry_rows": (ctx.members_read or {}).get("not_industry_rows", {})}
    )
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = {"days": planned.fill_days}
        result["invested"] = invested_estimate(
            planned.filled, first, last, spec["hold"], spec["top"]
        )
        result["questions"] = questions(
            result, segment, taiex_days(ctx), io_facts(ctx.io), sessions
        )
        return result
    mine, population, subset = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    subs = pr.daily_returns(subset.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    differences = [a - b for a, b in zip(returns, others)]
    excess = {
        POPULATION: pr.excess_metrics(differences),
        SUBSET: pr.excess_metrics([a - b for a, b in zip(returns, subs)]),
        TAIEX: pr.excess_metrics(
            [a - b for a, b in zip(returns, taiex) if b is not None]
        ),
    }
    absolute = statistics.fmean(returns) if returns else None
    result["excess"] = excess
    result["absolute"] = {"days": len(returns), "mean": absolute}
    result["curves"] = {
        name: pr.curve_metrics(returns, mine.invested, ex._turnover(mine)),
        POPULATION: pr.curve_metrics(
            others, population.invested, ex._turnover(population)
        ),
        SUBSET: pr.curve_metrics(subs, subset.invested, ex._turnover(subset)),
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
    }
    result["win"] = ex.win_rate(mine)
    result["counts_traded"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    result["fill_days"] = {"days": fill_days(mine)}
    if segment != USED:
        result["strict"]["numbers"] = strict_engines(ctx, name, planned, first, last)
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment, days, True, excess[POPULATION], absolute, min_t
        )
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (mine.equity, population.equity, subset.equity)
    result["_positions"] = mine.positions
    result["_rows"] = planned.rows
    return result


def run_one(
    ctx: Context, db: Path, name: str, segment: str, min_t: float = MIN_T
) -> dict[str, Any]:
    return run_portfolio(ctx, db, name, segment, min_t=min_t)


# --- output -----------------------------------------------------------------------


SEGMENT_NAMES = ex.SEGMENT_NAMES
_pct = ex._pct
_t = ex._t
public = ex.public
threshold = r5.threshold
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
seconds_lines = r10.seconds_lines
_excess_line = r15._excess_line


def _threshold_line(segment: str, min_t: float) -> str:
    return (
        f"- 門檻：超額日均 > 0 且 t ≥ {threshold(min_t)}，且絕對報酬日均 > 0；"
        f"段長下限 {MIN_SEGMENT_DAYS.get(segment, '—')} 日；研究 DB 要有段內已下市公司。"
        f"探索段 t ≥ {threshold(MIN_T)}，驗證段 t ≥ {threshold(VALIDATION_MIN_T)}"
        f"（Bonferroni，本輪 {ROUND_SIZE} 個、累計 {CUMULATIVE} 個：1 − Φ(z)＝0.025 ÷ {CUMULATIVE}，寫死不重算）"
    )


def _watch_line(min_t: float) -> str:
    return (
        f"- 前瞻觀察：超額 > 0 但 t < {threshold(min_t)}（沒有 t 下限），且絕對報酬 > 0；"
        "只當紀錄，不算通過、不進產品"
    )


def _segment_line() -> str:
    return (
        f"- 段落（第 9 點，共同的分段）：探索段 {FIRST_SIGNAL}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）；"
        "訊號依 T 的下一個交易日分段，段頭第一個 T 的 `momentum_20` 讀段前的日線；"
        "漲跌幅 2015-05-29 以前 ±7%、2015-06-01 起 ±10%"
    )


def _switch_line(rows: list) -> str:
    return "、".join(f"{d}（{y} {k}）" for d, y, k in rows) or "沒有"


def years_lines(years: dict[str, Any]) -> list[str]:
    """第 11 點's counts by T's year."""

    head = ["T 的年", "母體", "有組", "其中 `CR` 或 `CS`", "不在快照", "`unmapped`",
            "`not_industries`", "其他碼", "兩個以上產業碼", "`REMAP_2023` 改回",
            "沒有 `momentum_20`", "有權重被剔除", "剩下權重 0 缺值", "有值", "進名單",
            "有成交的檔次", "有名單的訊號日", "有成交的訊號日"]  # fmt: skip
    keys = ("population", "grouped", "electronics", "not_in_members", "unmapped",
            "not_industries", "other_code", "multi_code", "remapped", "no_momentum",
            "dropped", "zero_left", "valued", "listed", "filled", "list_days",
            "fill_days")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    total: Counter = Counter()
    for year, row in sorted(years.items()):
        total.update(row)
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def stats_lines(by_year: dict[str, Any], label: str) -> list[str]:
    lines = [
        f"| T 的年（{label}） | 天數 | 平均 | 最少 | 中位 | 最多 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, part in by_year.items():
        lines.append(
            f"| {year} | {part['days']:,} | {lib.num(part['mean'], 2)} | {_cell(part['min'])} "
            f"| {_cell(part['median'])} | {_cell(part['max'])} |"
        )
    return lines


def overlap_lines(overlap: dict[str, Any]) -> list[str]:
    apart = overlap.get("apart") or {}

    def mean(key: str) -> str:
        part = overlap.get(key) or {}
        return f"{lib.num(part.get('mean'), 3)}（{part.get('days', 0):,} 天）"

    return [
        f"- 和 M1 前 5 族群的重疊比例 {mean('m1')}；不計入：BL1 沒有名單 {apart.get('no_list', 0):,} 天、"
        f"M1 當天沒有名單 {apart.get('no_m1', 0):,} 天",
        f"- BL1 訊號和本組報酬的名次相關 {mean('own')}；自己的組都沒有報酬的檔次 "
        f"{apart.get('own_missing', 0):,}、不計入的天 {apart.get('own_days_missing', 0):,}",
    ]


def short_line(short: list) -> str:
    return f"名單不足 20 檔的訊號日：{len(short):,} 天" + (
        "（" + "、".join(f"{d} {n} 檔" for d, n in short) + "）" if short else ""
    )


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 11 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    if result.get("years") is None:
        return lines
    switches = result.get("switches") or {}
    strict = result.get("strict") or {}
    members = result.get("members") or {}
    first = switches.get("first")
    lines += [
        f"## 依年的件數與覆蓋（{name} 第 11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["years"] + "。",
        "",
        *years_lines(result["years"]),
        "",
        f"## 換表（{name} 第 9 點）",
        "",
        f"第一個訊號日用 {first[1]} {first[2]}；段內換表的訊號日：{_switch_line(switches.get('dates') or [])}。"
        if first and first[1] is not None
        else f"段內換表的訊號日：{_switch_line(switches.get('dates') or [])}。",
        "",
        f"較嚴日期：沒有表的訊號日 {strict.get('no_table_days', 0):,} 天；第一個有表的訊號日 "
        f"{(strict.get('first') or ['—'])[0]}；段內換表的訊號日：{_switch_line(strict.get('dates') or [])}。",
        "",
        f"成員快照：用到 {members.get('snapshots', 0):,} 份（{members.get('first') or '—'}～{members.get('last') or '—'}）；"
        f"`REMAP_2023` 改回的檔次 {members.get('remapped', 0):,}、兩個以上產業碼的檔次 {members.get('multi_code', 0):,}；"
        f"不是產業的 07、13、80、91：成員表 {sum((members.get('not_industry_rows') or {}).values()):,} 列、"
        f"母體 {members.get('not_industry_names', 0):,} 檔次。",
        "",
        f"## 名單的 `CR`／`CS` 檔數、組數與有報酬的組數（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["electronics"] + "。",
        "",
        *stats_lines(
            (result.get("electronics") or {}).get("names") or {},
            "名單裡 `CR`／`CS` 的檔數",
        ),
        "",
        *stats_lines(
            (result.get("electronics") or {}).get("groups") or {}, "名單的組數"
        ),
        "",
        *stats_lines(result.get("returns") or {}, "有報酬的組數"),
        "",
        short_line(result.get("short") or []) + "。",
        "",
        f"## 和 M1 前 5 族群的重疊與名次相關（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["m1"] + "。",
        "",
        OVERLAP_NOTE["own"] + "。",
        "",
        *overlap_lines(result.get("overlap") or {}),
        "",
    ]
    return lines


def no_cash_line(name: str, counts: dict[str, dict[str, int]]) -> str:
    """round43_research's NO_CASH_RULE's listed counts."""

    def one(c: dict[str, int]) -> str:
        return f"{c.get('no_cash', 0):,} 檔次（{c.get('no_cash_days', 0):,} 個訊號日）"

    parts = [f"{name} {one(counts[name])}", f"母體 {one(counts[POPULATION])}"]
    if SUBSET in counts:
        parts.append(f"有組的子母體 {one(counts[SUBSET])}")
    return (
        "子帳戶沒有現金不買（第四十九輪實作釋義，不算進買進、勝率與期末未賣）："
        + "、".join(parts)
    )


def strict_line(strict: dict[str, Any] | None) -> str:
    numbers = (strict or {}).get("numbers")
    if not numbers:
        return "較嚴日期：沒有有表的訊號日，不跑"
    e = numbers["excess"]
    return (
        f"較嚴日期（訊號日 {numbers['first_signal']} 起，淨值 {numbers['first_session']} 起）："
        f"對母體的超額 {_pct(e.get('mean'), 3)}（t {_t(e.get('t'))}，{e.get('days', 0):,} 日）、"
        f"平均投入比例 {_pct(numbers.get('invested'), 1)}；沒有表的訊號日 "
        f"{(strict or {}).get('no_table_days', 0):,} 天"
    )


def _head_lines(
    result: dict[str, Any], header: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    name = result["hypothesis"]
    segment = SEGMENT_NAMES[result["segment"]]
    window_ = result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    fills = result.get("fill_days") or {}
    lines = [
        f"# {name} {segment}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE[f"{name}_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；每天 {spec['top']} 檔、"
        f"K＝{spec['hold']}（持有 {spec['hold']} 日）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 本輪 {ROUND_SIZE} 個、累計 {CUMULATIVE} 個；驗證段門檻 t ≥ {threshold(VALIDATION_MIN_T)}",
        f"- 期間：訊號日 {window_.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window_.get('first_session', '—')}～{window_.get('last_session', '—')}，共 "
        f"{window_.get('days', 0)} 個交易日",
        f"- 有成交的訊號日：{fills.get('days', '—')}（只列出，不設下限）",
        _segment_line(),
        f"- 退化：{DEGENERATE[name]}",
        f"- 限制：{LIMITS[name]}",
        f"- {SOURCE_NOTE}",
    ]
    prerequisites = result.get("prerequisites")
    if prerequisites:
        lines.append(
            f"- 先決條件：段長 {prerequisites['days']}／下限 {prerequisites['min_days']} 日；"
            f"段內已下市公司 {prerequisites['delisted']} 檔"
        )
    if result["segment"] == VALIDATION:
        lines.append(_watch_line(result.get("min_t", VALIDATION_MIN_T)))
    lines += [
        f"- 副本：最新交易日 {header['copy']['latest']}，alembic `{header['copy']['alembic']}`",
        f"- 重現：`{header['command']}`",
        "",
    ]
    return lines


def portfolio_markdown(result: dict[str, Any], header: dict[str, Any]) -> str:
    name = result["hypothesis"]
    spec = HYPOTHESES[name]
    lines = _head_lines(result, header, spec)
    if "excess" in result:
        e, a = result["excess"], result["absolute"]
        lines += [
            "## 數字",
            "",
            "| 量 | 日數 | 日均 | 年化 | t |",
            "| --- | ---: | ---: | ---: | ---: |",
            _excess_line("超額（對加權指數，只列出）", e[TAIEX]),
            _excess_line("超額（對有組的子母體，只列出）", e[SUBSET]),
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。",
            "",
            OVERLAP_NOTE["subset"] + "。",
            "",
            OVERLAP_NOTE["strict"] + "。",
            "",
            strict_line(result.get("strict")) + "。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {
            name: name,
            POPULATION: "母體（基準）",
            SUBSET: "有組的子母體",
            TAIEX: "加權指數（價格指數）",
        }
        for key in (TAIEX, name, POPULATION, SUBSET):
            c = result["curves"][key]
            held = (
                "| — | — |"
                if key == TAIEX
                else f"| {_pct(c.get('invested'), 1)} | {lib.num(c.get('turnover'), 1)} |"
            )
            lines.append(
                f"| {labels[key]} | {c['days']} | {_pct(c.get('annual'))} "
                f"| {_pct(c.get('volatility'))} | {_pct(c.get('max_drawdown'))} " + held
            )
        w = result["win"]
        counts = result["counts_traded"][name]
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            no_cash_line(name, result["counts_traded"]) + "。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
        ]
    lines += listed_lines(name, result)
    return "\n".join(lines)


def write_hypothesis(out: Path, result: dict[str, Any], header: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    name = result["hypothesis"]
    spec = HYPOTHESES[name]
    body = {
        **{
            key: header[key]
            for key in ("tool", "version", "design", "definitions_sha256")
        },
        "label": spec["label"],
        "direction": spec["direction"],
        "parameters": {
            key: value
            for key, value in spec.items()
            if key not in ("label", "direction")
        },
        **public(result),
    }
    (out / "tables.json").write_text(
        json.dumps(body, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(
        portfolio_markdown(result, header), encoding="utf-8"
    )
    if "_dates" in result:
        _write_portfolio(out, result, header)


def _write_portfolio(out: Path, result: dict[str, Any], header: dict[str, Any]) -> None:
    name = result["hypothesis"]
    panel = header["_panel"]
    mine, population, subset = result["_equity"]
    (out / "README.md").write_text(
        f"# {name} 的輸出\n\n{OVERLAP_NOTE['private']}。\n", encoding="utf-8"
    )
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, SUBSET, "taiex_close"])
        for at, day in enumerate(result["_dates"]):
            writer.writerow(
                [
                    day.isoformat(),
                    f"{mine[at]:.8f}",
                    f"{population[at]:.8f}",
                    f"{subset[at]:.8f}",
                    panel.index_close.get(day),
                ]
            )
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PICK_FIELDS))
        writer.writeheader()
        writer.writerows(result["_rows"])
    sessions = panel.sessions
    with (out / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(PORTFOLIO_TRADE_FIELDS)
        for position in result["_positions"]:
            exchange, symbol, _ = panel.symbols.get(
                position.instrument_id, ("", "", "")
            )
            writer.writerow(
                [
                    position.account,
                    exchange,
                    symbol,
                    sessions[position.bought].isoformat(),
                    sessions[position.due].isoformat()
                    if position.due < len(sessions)
                    else "",
                    sessions[position.sold].isoformat()
                    if position.sold is not None
                    else "",
                    position.how,
                    f"{position.cost:.10f}",
                    "" if position.proceeds is None else f"{position.proceeds:.10f}",
                ]
            )


def _row(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's row: the engine's excess and the listed parts."""

    row = {"engine": result["engine"], **r5._row(result)}
    excess = result.get("excess") or {}
    if SUBSET in excess:
        row["subset_excess"] = excess[SUBSET]
    for key in ("fill_days", "overlap", "short"):
        if result.get(key) is not None:
            row[key] = result[key]
    numbers = (result.get("strict") or {}).get("numbers")
    if numbers:
        row["strict"] = {
            "first_signal": numbers["first_signal"],
            "excess": numbers["excess"],
            "invested": numbers["invested"],
            "no_table_days": result["strict"].get("no_table_days", 0),
        }
    if "counts_traded" in result:
        row["no_cash"] = {
            key: {k: counts.get(k, 0) for k in ("no_cash", "no_cash_days")}
            for key, counts in result["counts_traded"].items()
        }
    if "curves" in result:
        row["invested"] = result["curves"][result["hypothesis"]].get("invested")
        row["unsold_share"] = result.get("unsold_share")
    return row


def table_lines(io: dict[str, Any]) -> list[str]:
    """The tables of SWITCHES: counts, codes, dates and hashes only."""

    lines = [
        "| 表 | 區塊格數 | 0 的格 | 負值的格 | `text_cells` | 整列 0 | 整欄 0 | 全表格數 | manifest `cells` "
        "| `available_date` | `available_basis` | `file_date` | `file_sha256` | `position` 順序 |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | --- | --- | --- | --- | --- |",
    ]
    for t in io.get("tables", []):
        order = {True: "相同", False: "不同", None: "—"}[t.get("position_order")]
        lines.append(
            f"| {t['edition']} {t['year']} `{t['table_kind']}` | {_cell(t['block_cells'])} "
            f"| {_cell(t['zero_cells'])} | {_cell(t['negative_cells'])} | {_cell(t['text_cells'])} "
            f"| {', '.join(t['zero_rows']) or '—'} | {', '.join(t['zero_columns']) or '—'} "
            f"| {_cell(t['cells'])} | {_cell(t['manifest_cells'])} | {t['available_date']} "
            f"| {', '.join(t['available_basis'])} | {t['file_date'] or '—'} "
            f"| `{(t['file_sha256'] or '—')[:16]}` | {order} |"
        )
    return lines


def overview_markdown(report: dict[str, Any], sha256: str) -> str:
    segment = report["segment"]
    stage = SEGMENT_NAMES[segment]
    lines = [
        f"explore.json 的 sha256：`{sha256}`",
        "",
        f"# 新策略探索 第 {report['round']} 輪 {stage}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE["BL1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十九輪：BL1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BL1 是每日名單＋K 份子帳戶（BD1 的帳戶，`portfolio_research.simulate`，N＝20、K＝20）；"
        "母體與基準是共同口徑（上市、上櫃都在），選股只在 `dn_ret_20` 有值的檔；日數是有淨值的交易日",
        *(f"- {name} 的限制：{text}" for name, text in LIMITS.items()),
        f"- {SOURCE_NOTE}",
        f"- {OVERLAP_NOTE['private']}",
        f"- 副本：最新交易日 {report['copy']['latest']}，alembic `{report['copy']['alembic']}`",
        f"- 讀取的資料到 {report['read_until']}（之後的日線與成員快照不讀）",
        f"- 耗時 {report.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(report.get('peak_memory_gb'), 2)} GB",
        f"- 重現：`{report['command']}`",
    ]
    if segment == EXPLORATION:
        lines.append("- 本次跑的假設：" + "、".join(report.get("selected") or []))
    if segment == VALIDATION:
        lines.append(_watch_line(report["min_t"]))
        source = report["exploration"]
        lines.append(f"- 探索段報告：{source['url']}（sha256 `{source['sha256']}`）")
    head = (
        "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |"
    )
    rule = "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    lines += ["", "## 判定", "", head, rule]
    for name, row in report["hypotheses"].items():
        lines.append(_overview_line(name, row, judged=True))
    listed = []
    for name, row in report["hypotheses"].items():
        fills = row.get("fill_days")
        if fills:
            listed.append(f"- {name} 有成交的訊號日 {fills['days']:,}")
        sub = row.get("subset_excess")
        if sub:
            listed.append(
                f"- {name} 對有組的子母體的超額 {_pct(sub.get('mean'), 3)}（t {_t(sub.get('t'))}）"
            )
        strict = row.get("strict")
        if strict:
            e = strict["excess"]
            listed.append(
                f"- {name} 較嚴日期（訊號日 {strict['first_signal']} 起）對母體的超額 "
                f"{_pct(e.get('mean'), 3)}（t {_t(e.get('t'))}，{e.get('days', 0):,} 日）、"
                f"平均投入比例 {_pct(strict.get('invested'), 1)}、沒有表的訊號日 "
                f"{strict.get('no_table_days', 0):,} 天"
            )
        no_cash = row.get("no_cash")
        if no_cash:
            listed.append("- " + no_cash_line(name, no_cash))
        if row.get("invested") is not None:
            listed.append(
                f"- {name} 的平均投入比例 {_pct(row['invested'], 1)}、期末未賣的比例 "
                f"{_pct(row.get('unsold_share'), 1)}"
            )
    if listed:
        lines += ["", "只列出、不判定：", "", *listed]
    if report.get("io"):
        lines += [
            "",
            "## 用到的產業關聯表（只有代碼、日期與件數）",
            "",
            *table_lines(report["io"]),
        ]
    if report.get("used"):
        lines += [
            "",
            "## 已用段（驗證通過的假設，只列出、不判定）",
            "",
            head,
            rule,
        ]
        for name, row in report["used"].items():
            lines.append(_overview_line(name, row, judged=False))
    lines += [
        "",
        "各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。",
        "",
    ]
    return "\n".join(lines)


def _overview_line(name: str, row: dict[str, Any], judged: bool) -> str:
    spec = HYPOTHESES[name]
    e = row.get("excess") or {}
    x = row.get("taiex_excess") or {}
    verdict = (row["verdict"] or "—") if judged else "只列出"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {spec['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} |"
    )


COVERAGE_NOTES = (
    "- 只數檔數、日期、表與成交；`momentum_20` 是訊號的輸入，照算；不跑模擬、不算持有期間的報酬；"
    "不寫產業關聯表的金額與由金額算出的值",
    f"- BL1：{DEGENERATE['BL1']}",
    "- 依年的件數與覆蓋（第 11 點）：" + OVERLAP_NOTE["years"],
    "- 較嚴日期（第 11 點）：" + OVERLAP_NOTE["strict"],
    "- 名單的 `CR`／`CS` 檔數與組數（第 11 點）：" + OVERLAP_NOTE["electronics"],
    "- 和 M1 前 5 族群的重疊（第 11 點）：" + OVERLAP_NOTE["m1"],
    "- 名次相關（第 11 點）：" + OVERLAP_NOTE["own"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬、不看子帳戶的現金",
    "- 平均投入比例是不讀價格的估計：每個有淨值的交易日，含當天在內的前 20 個訊號日（20 份子帳戶）各自 T+1 買得到的檔數 ÷ 20 的平均，"
    "再對交易日平均（不計順延與子帳戶的現金）；期末未賣的比例與 `no_cash` 由探索段、驗證段的報告列模擬的實數；"
    "對有組的子母體與較嚴日期的超額不列",
    "- 和登記段第 9 點的段落表對照：段內交易日數研究 DB 的 TAIEX `trading_date`（同登記段），從探索段的第一個訊號日 "
    "2013-02-01（驗證段從 2020-01-02、較嚴日期的探索段從 2015-04-21）數到段末，沒有表的日子從 2013-02-01 數到 "
    "2015-04-20；日線的交易日（`Panel.sessions`，名單與模擬用的）並列、不比；"
    "本工具有淨值的交易日從下一個交易日起，差 1 日是口徑差",
    "- 和登記段第 9 點「依年的檔數」對照：同一種抽樣（每月第一個交易日，取該年各月的中位），只算訊號日在段內的月份；"
    "口徑差：登記段的母體是近似（這一檔自己的日線均量、沒扣日線排除清單），產業碼沒套 `REMAP_2023`；"
    "訊號日整年在段內的年（2014～2019、2020～2023）的母體、有部門、其中 `CR` 或 `CS` 任一欄差超過 10% 時提問；"
    "`unmapped`、不在成員表、有母體成員的部門三欄只並列兩邊的數",
    "- 和登記段的換表日表對照：兩種日期的換表日在讀日線前和寫死的表比過（不同就拒絕）；段內換表次數和登記段比",
    "- 和登記段的中間投入區塊對照：格數 3,276／3,969、沒有空白格、沒有負值、`text_cells` 都是 0、整欄是 0 的只有 `SB`；"
    "負值或 `text_cells` 不是 0 時提問",
)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value) or "—"
    return str(value)


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = []
    for segment, part in segments.items():
        stage = SEGMENT_NAMES[segment]
        for name, row in part["hypotheses"].items():
            q = row.get("questions") or {}
            days = q.get("days") or {}
            years = [
                f"{year} 年 {key}"
                for year, cells in (q.get("years") or {}).items()
                for key, cell in cells.items()
                if cell[2]
            ]
            switch = q.get("switches") or [None, None, False]
            not_industry = q.get("not_industries") or {}
            lines += [
                f"- {stage} {name} 段內交易日（TAIEX 的 `trading_date`）："
                + "、".join(
                    f"{key} {_cell(cell[0])}（登記段 {_cell(cell[1])}，{'不同' if cell[2] else '相同'}；"
                    f"日線的交易日 {_cell(cell[3] if len(cell) > 3 else None)}）"
                    for key, cell in days.items()
                ),
                f"- {stage} {name} 段內換表次數 {_cell(switch[0])}（登記段 {_cell(switch[1])}）："
                + ("不同" if switch[2] else "相同"),
                f"- {stage} {name} 「依年的檔數」母體、有部門、`CR` 或 `CS` 差超過 10% 的格："
                + ("、".join(years) or "沒有"),
                f"- {stage} {name} " + short_line(q.get("short") or []),
                f"- {stage} {name} 用到的表的中間投入區塊有負值或 `text_cells` 的表："
                + (
                    "、".join(
                        f"{k}（負值 {v[0]}、`text_cells` {v[1]}）"
                        for k, v in (q.get("block") or {}).items()
                    )
                    or "沒有"
                ),  # fmt: skip
                f"- {stage} {name} 用到的表 `io_sectors` 的 `position` 和列 01～、欄 AA～SC 的寫死順序不同或對不上的表："
                + (
                    "、".join(
                        f"{k}（{'不同' if v is False else '對不上'}）"
                        for k, v in (q.get("position_order") or {}).items()
                    )
                    or "沒有"
                ),  # fmt: skip
                f"- {stage} {name} 不是產業的 07、13、80、91：成員表 {not_industry.get('member_rows', 0):,} 列、"
                f"母體 {not_industry.get('population', 0):,} 檔次",
            ]
    return lines


def sample_lines(segments: dict[str, Any]) -> list[str]:
    head = ["段", "年", "月數", "母體", "有部門", "其中 `CR` 或 `CS`", "`unmapped`", "不在成員表",
            "有母體成員的部門"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---:" for _ in head) + " |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            for year, cells in (row.get("sample") or {}).items():
                theirs = REGISTERED_YEARS.get(year)
                mine = [cells.get(key) for key in REGISTERED_YEAR_KEYS]
                text = [
                    f"{_cell(m)}（{_cell(t)}）" if theirs else _cell(m)
                    for m, t in zip(mine, theirs or (None,) * 6)
                ]
                lines.append(
                    f"| {SEGMENT_NAMES[segment]} | {year} | {cells.get('months')} | "
                    + " | ".join(text)
                    + " |"
                )
    return lines


def days_lines(segments: dict[str, Any]) -> list[str]:
    lines = [
        "| 段 | 項 | 段內交易日（TAIEX） | 登記段 | 日線的交易日 | 有淨值的交易日 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            for key, cell in ((row.get("questions") or {}).get("days") or {}).items():
                lines.append(
                    f"| {SEGMENT_NAMES[segment]} | {key} | {_cell(cell[0])} | {_cell(cell[1])} "
                    f"| {_cell(cell[3] if len(cell) > 3 else None)} "
                    f"| {_cell((row.get('window') or {}).get('days')) if key == segment else '—'} |"
                )
    return lines


def block_lines(comparison: dict[str, Any]) -> list[str]:
    lines = [
        "| 表 | 區塊格數 | 負值的格 | `text_cells` | 整列 0 | 整欄 0 |",
        "| --- | ---: | ---: | ---: | --- | --- |",
    ]
    for key, cells in comparison.items():
        lines.append(
            f"| {key} | "
            + " | ".join(
                f"{_cell(cells[k][0])}（{_cell(cells[k][1])}）"
                for k in (
                    "block_cells",
                    "negative",
                    "text_cells",
                    "zero_rows",
                    "zero_columns",
                )
            )
            + " |"
        )
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    io = body.get("io") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BL1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有'}"
            for name, present in (io.get("present") or {}).items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB；兩段各自載入（同一時間只留一份 panel）",
        f"- {SOURCE_NOTE}",
        _segment_line(),
        *COVERAGE_NOTES,
        "",
        "## 探索段前先提問的情況（#1523 範圍第 4 項）",
        "",
        *question_lines(body["segments"]),
        "",
        "## 和登記段第 9 點的段落表對照",
        "",
        *days_lines(body["segments"]),
        "",
        "## 換表日（兩種日期，讀日線前和寫死的表比過）",
        "",
        f"- `available_date`：{_switch_line(io.get('switches') or [])}",
        f"- `file_date`（較嚴）：{_switch_line(io.get('strict') or [])}",
        "",
        "## 和登記段第 9 點「依年的檔數」對照（括號裡是登記段）",
        "",
        *sample_lines(body["segments"]),
        "",
        "## 用到的產業關聯表（只數、不寫值）",
        "",
        *table_lines(io),
        "",
        "## 和登記段的中間投入區塊對照（括號裡是登記段）",
        "",
        *block_lines(body.get("block") or {}),
        "",
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        members = part.get("members_read") or {}
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、成員表 {load_seconds.get('members', 0):.1f} 秒、"
            f"產業關聯表 {load_seconds.get('io', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根；"
            f"成員快照讀到 {members.get('snapshots', 0):,} 份（{members.get('first') or '—'}～{members.get('last') or '—'}）。",
            "",
            "### 還原的減資停止買賣",
            "",
            "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
            "同 `round42_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
            "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
            "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
            "",
            *r37.reduction_lines(part.get("reductions") or {}),
            "",
            "### 耗時",
            "",
            *seconds_lines(part),
            "",
            "`names` 是母體、成員、組的報酬、`dn_ret_20` 與名單；`strict` 是較嚴日期的名單；`own` 是名次相關；`m1` 是 M1 的族群。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window_ = row["window"] or {}
            fills = row.get("fill_days") or {}
            lines += [
                f"### {name}（訊號日 {window_.get('first_signal', '—')} 起，{window_.get('days', 0)} 日）",
                "",
                f"有名單的訊號日 {window_.get('list_days', 0):,}、有成交的訊號日 {fills.get('days', 0):,}；"
                f"平均投入比例（估計）{_pct(row.get('invested'), 1)}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        "上面「探索段前先提問的情況」任一項不是 0、不是「沒有」或寫「不同」時，先在工具單提問、不跑探索段。",
        "",
    ]
    return "\n".join(lines)


# --- the runs ---------------------------------------------------------------------


def _header(db: Path, segment: str, command: str, read_until: date) -> dict[str, Any]:
    return {
        "tool": TOOL,
        "version": VERSION,
        "design": DESIGN,
        "registration_commit": REGISTRATION_COMMIT,
        "segment": segment,
        "round": ROUND,
        "round_size": ROUND_SIZE,
        "cumulative": CUMULATIVE,
        "validation_min_t": VALIDATION_MIN_T,
        "definitions_sha256": definitions_sha256(),
        "engines": {"portfolio_research": "simulate"},
        "tool_commit": ex.tool_commit(),
        "command": command,
        "copy": pr.copy_facts(db),
        "read_until": read_until.isoformat(),
    }


def _peak_memory_gb() -> float | None:
    return lib._load("backtest_research").peak_memory_gb()


def _finish(out: Path, report: dict[str, Any], started: float) -> str:
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = _peak_memory_gb()
    path = out / "explore.json"
    path.write_text(
        json.dumps(public(report), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    sha256 = ex.file_sha256(path)
    (out / "explore.md").write_text(overview_markdown(report, sha256), encoding="utf-8")
    return sha256


def run_coverage(
    db: Path,
    out: Path,
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``--coverage-only``: counts of the exploration and the validation, no
    return; each segment loaded to its own last day, one panel at a time."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    header: dict[str, Any] = {}
    segments: dict[str, Any] = {}
    io: dict[str, Any] = {}
    for segment in (EXPLORATION, VALIDATION):
        t0 = time.monotonic()
        end = SEGMENTS[segment][1]
        ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
        loaded = time.monotonic() - t0
        progress(f"{segment} loaded ({loaded:.1f}s)")
        header = header or _header(db, EXPLORATION, command, SEGMENTS[VALIDATION][1])
        io = io_facts(ctx.io)
        hypotheses = {}
        for name in HYPOTHESES:
            result = run_portfolio(ctx, db, name, segment, coverage_only=True)
            hypotheses[name] = {key: result.get(key) for key in COVERAGE_KEYS}
            progress(
                f"{name} {segment} coverage "
                f"({(result.get('seconds') or {}).get('plan', 0.0):.1f}s)"
            )
        segments[segment] = {
            "read_until": end.isoformat(),
            "hypotheses": hypotheses,
            "load_seconds": loaded,
            "load_seconds_parts": ctx.load_seconds,
            "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
            "members_read": ctx.members_read,
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    body = {
        **public(header),
        "coverage_only": True,
        "io": io,
        "block": block_comparison(io),
        "segments": segments,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
    }
    (out / "coverage.json").write_text(
        json.dumps(body, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "coverage.md").write_text(coverage_markdown(body), encoding="utf-8")
    return {"out": str(out.resolve()), "coverage_only": True}


def run_exploration(
    db: Path,
    out: Path,
    names: list[str] | tuple[str, ...],
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the exploration segment; nothing after its end read."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, EXPLORATION, command, end)
    header["_panel"] = ctx.panel
    report = {
        **header,
        "min_t": MIN_T,
        "selected": list(names),
        "io": io_facts(ctx.io),
        "hypotheses": {},
    }
    for name in names:
        t0 = time.monotonic()
        result = run_one(ctx, db, name, EXPLORATION)
        write_hypothesis(out / name, result, header)
        report["hypotheses"][name] = _row(result)
        progress(f"{name}: {result['verdict']} ({time.monotonic() - t0:.1f}s)")
    sha256 = _finish(out, report, started)
    # Only a finished run with its report written counts as the one run (#721).
    commit, finished = ex.tool_commit(), ex._now()
    mine = [
        {
            "hypothesis": name,
            "tool": TOOL,
            "round": ROUND,
            "segment": EXPLORATION,
            "version": VERSION,
            "status": "finished",
            "finished_at": finished,
            "report_sha256": sha256,
            "tool_commit": commit,
            "definitions_sha256": report["definitions_sha256"],
            "verdict": report["hypotheses"][name]["verdict"],
        }
        for name in names
    ]
    ledger = ex.ledger_path(db)
    ex.write_ledger(ledger, ex.read_ledger(ledger) + mine)
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": EXPLORATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def run_validation(
    db: Path,
    out: Path,
    names: list[str],
    source: dict[str, str],
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the validation segment, once: the ledger first, then the data."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    commit = ex.tool_commit()
    ledger = ex.ledger_path(db)
    entries = ex.read_ledger(ledger)
    for name in names:
        entries.append(
            {
                "hypothesis": name,
                "tool": TOOL,
                "round": ROUND,
                "segment": VALIDATION,
                "version": VERSION,
                "status": "started",
                "started_at": ex._now(),
                "report_sha256": source["sha256"],
                "url": source["url"],
                "tool_commit": commit,
                "definitions_sha256": definitions_sha256(),
            }
        )
    ex.write_ledger(ledger, entries)  # before any validation data is read
    end = SEGMENTS[VALIDATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, VALIDATION, command, end)
    header["_panel"] = ctx.panel
    min_t = VALIDATION_MIN_T
    report = {
        **header,
        "min_t": min_t,
        "exploration": source,
        "io": io_facts(ctx.io),
        "hypotheses": {},
    }
    result: dict[str, Any] = {}
    for name in names:
        result = run_one(ctx, db, name, VALIDATION, min_t=min_t)
        write_hypothesis(out / name, result, header)
        report["hypotheses"][name] = _row(result)
        progress(f"{name}: {result['verdict']}")
    for entry in entries:
        if (
            entry.get("tool") == TOOL
            and entry["status"] == "started"
            and entry["hypothesis"] in report["hypotheses"]
        ):
            entry["status"] = "finished"
            entry["finished_at"] = ex._now()
            entry["verdict"] = report["hypotheses"][entry["hypothesis"]]["verdict"]
    ex.write_ledger(ledger, entries)
    passed = [
        name for name in names if report["hypotheses"][name]["verdict"] == ex.PASSED
    ]
    if passed:  # the used segment only for the passed ones
        # Let the validation's panel go before the used one is loaded, so only
        # one panel is held at a time (PR #905 review 7053124013).
        header.pop("_panel", None)
        report.pop("_panel", None)
        del ctx, result
        gc.collect()
        used_ctx = load(db, members, LOAD_FROM, SEGMENTS[USED][1], out / RAW_DIR_NAME)
        used_header = {**header, "_panel": used_ctx.panel}
        report["used"] = {}
        for name in passed:
            result = run_one(used_ctx, db, name, USED)
            write_hypothesis(out / name / USED, result, used_header)
            report["used"][name] = _row(result)
    sha256 = _finish(out, report, started)
    mine = [
        entry
        for entry in entries
        if entry.get("tool") == TOOL
        and entry["hypothesis"] in names
        and entry.get("segment") == VALIDATION
    ]
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": VALIDATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def data_problems(db: Path, members: Path) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table
    (``mainstream_research.members_problems``), the map (``map_problems``)
    and the io tables (``read_io``)."""

    problems = [*ms.members_problems(members), *map_problems()]
    return problems or io_problems(db)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument(
        "--members",
        help="the #779 member table (default: research/industry_members/ beside the DB)",
    )
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: counts of names, dates, tables and fills of the "
        "exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BL1; each runs "
        "once per tool version",
    )
    parser.add_argument(
        "--exploration-report", help="validation: the exploration explore.json"
    )
    parser.add_argument(
        "--exploration-sha256",
        help="validation: the sha256 quoted in the public comment",
    )
    parser.add_argument(
        "--exploration-url", help="validation: the public comment or pr-assets link"
    )
    return parser


def _refuse(problems: list[str]) -> int:
    print(json.dumps({"refused": problems}, ensure_ascii=False))
    return 2


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    args = parser.parse_args(argv)
    gate = (args.exploration_report, args.exploration_sha256, args.exploration_url)
    if args.segment == EXPLORATION and any(gate):
        parser.error("--exploration-* go with --segment validation only")
    if args.segment == VALIDATION and args.coverage_only:
        parser.error("--coverage-only goes with --segment exploration only")
    if args.hypotheses is not None and (
        args.segment == VALIDATION or args.coverage_only
    ):
        parser.error(
            "--hypotheses goes with --segment exploration only, not --coverage-only"
        )
    db = Path(args.db)
    members = Path(args.members) if args.members else ms.members_path(db)
    problems = list(er.refusals(db, args.min_free_gb))
    names: list[str] = []
    if args.segment == EXPLORATION and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems = [*problems, *chosen]
    if problems:
        return _refuse(problems)
    command = f"python tools/research/{TOOL}.py " + " ".join(argv)
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    if args.segment == EXPLORATION:
        problems = data_problems(db, members)
        if problems:
            return _refuse(problems)
        if args.coverage_only:
            line = run_coverage(db, Path(args.out), members, command, progress=progress)
        else:
            line = run_exploration(
                db, Path(args.out), names, members, command, progress=progress
            )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
        if not problems:
            problems = data_problems(db, members)
        if problems:
            return _refuse(problems)
        line = run_validation(
            db,
            Path(args.out),
            names,
            {
                "sha256": args.exploration_sha256.strip().lower(),
                "url": args.exploration_url,
            },
            members,
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
