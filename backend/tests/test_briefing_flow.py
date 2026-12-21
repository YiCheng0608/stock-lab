"""早報資訊區「盤前資金流向」（backend/worker/briefing_flow.py，#1605）。

An in-memory database of 8 stocks over the 6 TAIEX sessions before D: two industries
and one theme across them, with hand-computed shares, relative strength and breadth,
and the two AI lists of D with one example of each status.
"""

from __future__ import annotations

import argparse
import io
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, enable_sqlite_foreign_keys
from app.domain import US_INDEX_EXCHANGE
from app.models import (
    AiListPick,
    AiListReading,
    CandidatePoolItem,
    CandidatePoolRun,
    GroupDailyScore,
    GroupMembership,
    Instrument,
    MarketBar,
    MarketSummary,
    ThemeGroup,
    ThemeHeatRun,
    ThemeHeatScore,
)
from worker import briefing_flow as flow
from worker import briefing_flow_text as flow_text
from worker import notify

D = date(2026, 12, 17)
SESSIONS = [
    date(2026, 12, 9),
    date(2026, 12, 10),
    date(2026, 12, 11),
    date(2026, 12, 14),
    date(2026, 12, 15),
    date(2026, 12, 16),
]
T = SESSIONS[-1]
# symbol: (prior closes, T's close, prior turnover, T's turnover)
STOCKS = {
    "A1": (10.0, 11.0, 100.0, 200.0),
    "A2": (10.0, 11.0, 100.0, 200.0),
    "A3": (10.0, 11.0, 100.0, 200.0),
    "B1": (10.0, 9.0, 100.0, 50.0),
    "B2": (10.0, 9.0, 100.0, 50.0),
    "B3": (10.0, 9.0, 100.0, 50.0),
    "X1": (10.0, 10.0, 100.0, 100.0),
    "O1": (10.0, 10.0, 100.0, 150.0),
}
GROUPS = {
    "ind_a": ("official_industry", "甲產業", ("A1", "A2", "A3")),
    "ind_b": ("official_industry", "乙產業", ("B1", "B2", "B3")),
    "th_x": ("theme", "跨業題材", ("A1", "B1", "X1")),
}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _bar(db, instrument_id, day, close, turnover=None, status="available"):
    db.add(
        MarketBar(
            instrument_id=instrument_id,
            trading_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            adj_close=close,
            volume=1000,
            turnover=turnover or 0,
            turnover_status=status,
            source="fixture",
        )
    )


def _market(db) -> dict[str, int]:
    taiex = Instrument(
        exchange="TWSE", symbol="TAIEX", name="加權指數", instrument_type="index"
    )
    db.add(taiex)
    db.flush()
    for day in SESSIONS:
        _bar(db, taiex.id, day, 101.0 if day == T else 100.0, status="unknown")
    ids = {}
    for symbol, (prior, last, prior_turnover, last_turnover) in STOCKS.items():
        stock = Instrument(
            exchange="TWSE", symbol=symbol, name=f"{symbol}名", instrument_type="stock"
        )
        db.add(stock)
        db.flush()
        ids[symbol] = stock.id
        for day in SESSIONS:
            last_day = day == T
            _bar(
                db,
                stock.id,
                day,
                last if last_day else prior,
                last_turnover if last_day else prior_turnover,
            )
    for group_id, (group_type, name, members) in GROUPS.items():
        db.add(ThemeGroup(id=group_id, name=name, group_type=group_type))
        db.flush()
        for symbol in members:
            db.add(
                GroupMembership(
                    group_id=group_id,
                    instrument_id=ids[symbol],
                    valid_from=date(2026, 1, 1),
                )
            )
    db.add(GroupDailyScore(group_id="ind_a", trading_date=T, rank=1))
    db.add(GroupDailyScore(group_id="ind_b", trading_date=T, rank=2))
    db.add(GroupDailyScore(group_id="ind_a", trading_date=SESSIONS[0], rank=2))
    run = ThemeHeatRun(
        trading_date=T, version="theme_heat_v1", status="computed", news_status="x"
    )
    db.add(run)
    db.flush()
    db.add(
        ThemeHeatScore(
            run_id=run.id,
            trading_date=T,
            group_id="th_x",
            version="theme_heat_v1",
            rank=1,
            heat=0.9,
            quality="complete",
        )
    )
    db.add(
        MarketSummary(
            exchange="TWSE",
            trading_date=T,
            index_name="發行量加權股價指數",
            index_close=101.0,
            index_change=1.0,
            index_change_pct=0.01,
            change_pct_method="official",
            turnover=400_000_000_000,
            turnover_scope="twse_all_securities",
            advancers=500,
            decliners=400,
            unchanged=100,
            breadth_scope="fixture",
            source="twse_mi_index",
        )
    )
    db.commit()
    return ids


def _reading(db, kind, status="done", reason=None, payload=None) -> AiListReading:
    moment = datetime(2026, 12, 17, 0, 15)
    reading = AiListReading(
        session_date=D,
        list_date=T,
        role="champion",
        list_kind=kind,
        sequence=1,
        trigger="scheduler",
        prompt_version="ai_hold_v1" if kind == "hold" else "ai_short_v1",
        prompt_sha256="0" * 64,
        schema_sha256="0" * 64,
        model_alias="opus",
        pool_phase="evening",
        cutoff_at=moment,
        input_hash="0" * 64,
        input_json=payload or {},
        status=status,
        reason=reason,
        attempts=1,
        duration_ms=1,
        started_at=moment,
        finished_at=moment,
    )
    db.add(reading)
    db.flush()
    return reading


def _pool(db, version, items, computed_at=None) -> CandidatePoolRun:
    run = CandidatePoolRun(
        trading_date=T, version=version, phase="evening", status="computed", cap=40
    )
    if computed_at is not None:
        run.computed_at = computed_at
    db.add(run)
    db.flush()
    for instrument_id, selected, reason, rank in items:
        db.add(
            CandidatePoolItem(
                run_id=run.id,
                trading_date=T,
                version=version,
                phase="evening",
                instrument_id=instrument_id,
                rank=rank,
                tier=3,
                selected=selected,
                reject_reason=reason,
                source_count=1,
            )
        )
    db.flush()
    return run


def _pick(db, reading, rank, instrument_id, symbol, problems=()):
    ok = not problems
    db.add(
        AiListPick(
            reading_id=reading.id,
            session_date=D,
            prompt_version=reading.prompt_version,
            role="champion",
            list_kind=reading.list_kind,
            rank=rank,
            instrument_id=instrument_id,
            symbol=symbol,
            on_rule_list=False,
            setup="breakout",
            basis_primary="price",
            confidence="medium",
            levels_json={},
            levels_check_json={
                "status": "pass" if ok else "fail",
                "problems": [{"check": check} for check in problems],
            },
            display_levels_json={"stop": 1.0} if ok else None,
            valid_sessions=5,
        )
    )


def _lists(db, ids):
    """The hold list: one stock of each status. The short list failed."""

    run = _pool(
        db,
        "candidate_pool_v2",
        [
            (ids["A1"], True, None, 1),
            (ids["A2"], True, None, 2),
            (ids["A3"], True, None, 3),
            (ids["B1"], True, None, 4),
            (ids["B2"], False, "theme_cap", None),
            (ids["X1"], False, None, None),
        ],
    )
    # Another pool of the same day (the short pool) names B3: not the hold list's.
    _pool(db, "short_pool_v1", [(ids["B3"], True, None, 1)])
    candidates = [
        {"exchange": "TWSE", "symbol": symbol} for symbol in ("A1", "A2", "A3", "B1")
    ]
    hold = _reading(
        db,
        "hold",
        payload={"candidates": candidates, "pool": {"evening_run_id": run.id}},
    )
    _pick(db, hold, 1, ids["A1"], "A1")
    _pick(db, hold, 2, ids["A2"], "A2", ("risk_reward_below_min",))
    _pick(db, hold, 3, ids["A3"], "A3", ("order",))
    _reading(db, "short", status="failed", reason="rate_limited")
    db.commit()


def _board(section, board):
    return {group["group_id"]: group for group in section["boards"][board]["hot"]}


def test_industries_and_themes_are_two_boards_with_hand_computed_figures(db):
    _market(db)
    section = flow.compute(db, D)
    assert section["data_date"] == T.isoformat()
    industries = _board(section, flow.INDUSTRY)
    themes = _board(section, flow.THEME)
    assert list(industries) == ["ind_a", "ind_b"]
    assert list(themes) == ["th_x"]
    a = industries["ind_a"]
    # Prior days: 300 of 800 (37.5 %); T: 600 of 1,000 (60 %).
    assert a["prior_share"] == pytest.approx(0.375)
    assert a["share"] == pytest.approx(0.6)
    assert a["share_change_pp"] == pytest.approx(22.5)
    # Members +10 % over 1 and 5 sessions, TAIEX +1 %.
    assert a["rs_1d"] == pytest.approx(0.09)
    assert a["rs_5d"] == pytest.approx(0.09)
    assert a["breadth"] == {"up": 3, "down": 0, "flat": 0}
    assert a["trend"] == flow.WARMING
    assert (a["rank"], a["prior_rank"]) == (1, 2)
    b = industries["ind_b"]
    assert b["share"] == pytest.approx(0.15)
    assert b["share_change_pp"] == pytest.approx(-22.5)
    assert b["rs_5d"] == pytest.approx(-0.11)
    assert b["breadth"] == {"up": 0, "down": 3, "flat": 0}
    assert b["trend"] == flow.COOLING
    assert b["prior_rank"] is None
    x = themes["th_x"]
    # A1 200 + B1 50 + X1 100 = 350 of 1,000; before 300 of 800.
    assert x["share"] == pytest.approx(0.35)
    assert x["share_change_pp"] == pytest.approx(-2.5)
    assert x["return_1d"] == pytest.approx(0.0)
    assert x["rs_1d"] == pytest.approx(-0.01)
    assert x["breadth"] == {"up": 1, "down": 1, "flat": 1}
    # Representatives: the largest turnover of T first.
    assert [s["symbol"] for s in x["representatives"]] == ["A1", "X1", "B1"]
    boards = section["boards"]
    assert [g["group_id"] for g in boards[flow.INDUSTRY]["inflow"]] == ["ind_a"]
    assert [g["group_id"] for g in boards[flow.INDUSTRY]["outflow"]] == ["ind_b"]
    assert [g["group_id"] for g in boards[flow.THEME]["outflow"]] == ["th_x"]
    twse = section["market"][0]
    assert twse["breadth"]["advancers"] == 500
    assert section["market"][1]["status"] == "unavailable"


def _statuses(section, kind):
    return {
        stock["symbol"]: (
            stock["status"][kind]["code"],
            stock["status"][kind]["detail"],
        )
        for board in flow.BOARDS
        for group in section["boards"][board]["hot"]
        for stock in group["representatives"]
    }


def test_each_reason_is_read_from_the_stored_rows(db):
    ids = _market(db)
    _lists(db, ids)
    section = flow.compute(db, D)
    hold = _statuses(section, "hold")
    assert hold["A1"] == (flow.SELECTED, "第 1 名")
    assert hold["A2"][0] == flow.RISK
    assert hold["A3"][0] == flow.LEVELS
    assert hold["B1"] == (flow.RANKED, "池內第 4 名，AI 未挑")
    assert hold["B2"] == (flow.CAPPED, "theme_cap")
    # B3 is only in the short pool of the day: outside the candidate pool.
    assert hold["B3"][0] == flow.OUTSIDE
    # Left out without a reason stored: no data, no guess.
    assert hold["X1"] == (flow.NO_DATA, "沒入選但沒有記原因")
    # The short list failed: every stock is 無資料 with the reason.
    short = _statuses(section, "short")
    assert set(short.values()) == {(flow.NO_DATA, "今天名單未產出（訂閱用量已達上限）")}


def test_a_day_without_lists_or_pools_says_no_data(db):
    ids = _market(db)
    reading = _reading(db, "hold", payload={"candidates": []})
    db.commit()
    hold = flow.list_context(db, D, "hold")
    assert hold.pool is None
    status = flow.status_of(hold, ids["B3"], "TWSE", "B3")
    assert status.code == flow.NO_DATA
    assert "沒有候選池紀錄" in status.detail
    short = flow.list_context(db, D, "short")
    assert flow.status_of(short, ids["B3"], "TWSE", "B3") == flow.Status(
        flow.NO_DATA, "今天名單未產出（no_reading）"
    )
    assert reading.id == hold.reading_id


def test_a_cap_and_an_unread_input_and_unreadable_reading():
    context = flow.ListContext(
        kind="hold",
        status="done",
        pool={
            1: [flow.PoolItem("evening", False, "cap", None)],
            2: [flow.PoolItem("evening", True, None, 3)],
        },
        input_symbols=None,
    )
    assert flow.status_of(context, 1, "TWSE", "1").label == "限額"
    assert flow.status_of(context, 2, "TWSE", "2") == flow.Status(
        flow.NO_DATA, "讀不到判讀的輸入"
    )
    # In the evening but capped, selected in the morning: the morning counts.
    context.input_symbols = {("TWSE", "3")}
    context.pool[3] = [
        flow.PoolItem("evening", False, "cap", None),
        flow.PoolItem("morning", True, None, 1),
    ]
    assert flow.status_of(context, 3, "TWSE", "3").code == flow.RANKED


def test_the_trend_needs_both_figures():
    assert flow.trend(1.0, 0.01) == flow.WARMING
    assert flow.trend(-1.0, -0.01) == flow.COOLING
    assert flow.trend(1.0, -0.01) == flow.MIXED
    assert flow.trend(None, 0.01) == flow.NO_DATA


def test_the_text_names_sources_and_dates_and_splits_short_from_hold(db):
    ids = _market(db)
    _lists(db, ids)
    body = flow_text.text(flow.compute(db, D))
    lines = body.splitlines()
    assert lines[0] == "📊 <b>盤前資金流向 12/17（四）</b>・樣張，未上線"
    assert "來源 臺灣證券交易所、證券櫃檯買賣中心（大盤統計）・資料日 12/16" in lines
    assert any(
        "成交金額" in x and "（集中市場總計（含 ETF、權證等））" in x for x in lines
    )
    assert any("甲產業" in x and "（5 日前 12/09 第 2 名）" in x for x in lines)
    assert any("乙產業" in x and "（5 日前 12/09 無名次）" in x for x in lines)
    assert any(
        line.startswith("來源 證交所／櫃買日成交資料") and "hot_group_v1" in line
        for line in lines
    )
    assert any("theme_heat_v1" in line and "資料日 12/16" in line for line in lines)
    short = lines.index(next(x for x in lines if x.startswith("<b>熱門股在短線名單")))
    hold = lines.index(next(x for x in lines if x.startswith("<b>熱門股在波段名單")))
    assert short < hold
    # The list's state is #1603's (app.ai_list.briefing), with its generated time.
    assert "今日新單・生成 08:15" in lines[hold]
    assert "今日失敗：" in lines[short]
    assert "待接" not in body
    assert "A1 A1名：入選（第 1 名）" in lines[hold:]
    assert "B2 B2名：限額（theme_cap）" in lines[hold:]
    assert "A1 A1名：無資料（今天名單未產出（訂閱用量已達上限））" in lines[short:hold]


def test_the_preview_prints_the_section_beside_the_unchanged_messages(
    db, monkeypatch, tmp_path
):
    import contextlib

    ids = _market(db)
    _lists(db, ids)

    @contextlib.contextmanager
    def session():
        yield db

    monkeypatch.setattr(notify, "_session", session)
    # The 缺漏 line comes from 08:20's check, as --dry-run reads it.
    monkeypatch.setattr(notify, "day_gaps", lambda log_dir, day: ("08:20 缺漏",))
    sent = []
    monkeypatch.setattr(notify, "_post", lambda *a, **k: sent.append(a))
    parser = argparse.ArgumentParser()
    notify.add_arguments(parser)
    args = parser.parse_args(
        [
            "--preview-flow",
            "--date",
            D.isoformat(),
            "--log-dir",
            str(tmp_path / "logs"),
            "--json-out",
            str(tmp_path / "flow.json"),
        ]
    )
    assert notify.argument_problem(args) is None
    out = io.StringIO()
    assert flow_text.preview(args, out) == 0
    printed = out.getvalue()
    section, actual = printed.split("===== actual", 1)
    assert "盤前資金流向" in section
    # D is past: the messages are today's code on today's database, not the sent text.
    assert actual.startswith(f"（{flow_text.ACTUAL_REPLAY}）")
    assert flow_text.actual_label(D, D) == flow_text.ACTUAL_TODAY
    expected = [notify.text(card) for card in notify.read(db, D, ("08:20 缺漏",))]
    for message in expected:
        assert message in actual
    assert sent == []
    assert not (tmp_path / "logs").exists()
    assert (tmp_path / "flow.json").exists()


def test_the_new_options_go_with_the_preview_only():
    parser = argparse.ArgumentParser()
    notify.add_arguments(parser)
    args = parser.parse_args(["--dry-run", "--json-out", "x.json"])
    assert notify.argument_problem(args) == "--json-out goes with --preview-flow only"
    args = parser.parse_args(["--send", "--image-out", "x.png"])
    assert notify.argument_problem(args) is not None
    with pytest.raises(SystemExit):
        parser.parse_args(["--send", "--preview-flow"])


def test_the_card_draft_has_a_page_for_each_part(db):
    ids = _market(db)
    _lists(db, ids)
    pages = flow_text.card_pages(flow.compute(db, D))
    assert len(pages) == 3
    assert all("盤前資金流向" in document for document, _height in pages)
    assert "甲產業" in pages[0][0] and "跨業題材" in pages[1][0]
    assert "熱門股在短線名單" in pages[2][0] and "熱門股在波段名單" in pages[2][0]


def test_a_replayed_day_shows_no_us_close_after_its_morning(db):
    # D is Thursday 12/17: its 08:45 reads Wednesday 12/16's US close. The copy taken
    # later also has Thursday's; the section must not show it (foreign_indices reads
    # the latest bar).
    index = Instrument(
        exchange=US_INDEX_EXCHANGE,
        symbol="SOX",
        name="費城半導體指數",
        instrument_type="index",
        status="active",
    )
    db.add(index)
    db.flush()
    for day, close in (
        (date(2026, 12, 15), 100.0),
        (date(2026, 12, 16), 110.0),
        (date(2026, 12, 17), 200.0),
    ):
        db.add(
            MarketBar(
                instrument_id=index.id,
                trading_date=day,
                open=close,
                high=close,
                low=close,
                close=close,
                adj_close=close,
                source="finmind_us_index",
            )
        )
    db.commit()
    sox = next(i for i in flow.us_indexes(db, D) if i["symbol"] == "SOX")
    assert sox["trading_date"] == "2026-12-16"
    assert sox["close"] == 110.0
    assert sox["change_pct"] == pytest.approx(0.1)
    assert sox["freshness"] == "latest"
    assert sox["source"]["data_as_of"] == "2026-12-16"
    # The day after reads Thursday's close as it is.
    later = next(
        i for i in flow.us_indexes(db, date(2026, 12, 18)) if i["symbol"] == "SOX"
    )
    assert later["close"] == 200.0
    assert "capped_at" not in later


def test_the_section_passes_the_outbound_quote_check(db):
    # The sample is pasted into PRs: its official 成交金額 must not read as a Fugle
    # trade price (tools/ops/quote_guard.py, the outbound check).
    import sys
    from pathlib import Path

    ops = Path(__file__).resolve().parents[2] / "tools" / "ops"
    sys.path.insert(0, str(ops))
    try:
        import quote_guard
    finally:
        sys.path.remove(str(ops))
    ids = _market(db)
    _lists(db, ids)
    body = flow_text.text(flow.compute(db, D))
    assert "成交金額" in body
    assert quote_guard.hits(body) == []


def test_a_pool_computed_after_the_reading_is_not_read(db):
    # The input names no run: the list date's pool is read only when it was computed
    # by the reading's cutoff (00:15 UTC); a later rerun is one the AI never saw.
    ids = _market(db)
    _pool(
        db,
        "candidate_pool_v2",
        [(ids["B2"], False, "cap", None)],
        computed_at=datetime(2026, 12, 17, 3, 0),
    )
    _reading(db, "hold", payload={"candidates": []})
    db.commit()
    hold = flow.list_context(db, D, "hold")
    assert hold.pool is None
    status = flow.status_of(hold, ids["B2"], "TWSE", "B2")
    assert status.code == flow.NO_DATA
    assert "池是之後才算的" in status.detail
    # Computed before the cutoff: read.
    run = db.get(CandidatePoolRun, hold_run_id(db))
    run.computed_at = datetime(2026, 12, 16, 12, 0)
    db.commit()
    hold = flow.list_context(db, D, "hold")
    assert flow.status_of(hold, ids["B2"], "TWSE", "B2").code == flow.CAPPED


def hold_run_id(db) -> int:
    from sqlalchemy import select

    return db.scalar(
        select(CandidatePoolRun.id).where(
            CandidatePoolRun.version == "candidate_pool_v2"
        )
    )


def test_a_failed_list_still_reads_outside_and_capped_from_its_pool(db):
    ids = _market(db)
    run = _pool(
        db,
        "candidate_pool_v2",
        [
            (ids["A1"], True, None, 1),
            (ids["B2"], False, "theme_cap", None),
        ],
    )
    _reading(
        db,
        "hold",
        status="failed",
        reason="rate_limited",
        payload={"candidates": [], "pool": {"evening_run_id": run.id}},
    )
    db.commit()
    hold = flow.list_context(db, D, "hold")
    hold.reason_text = "訂閱用量已達上限"
    assert flow.status_of(hold, ids["X1"], "TWSE", "X1").code == flow.OUTSIDE
    assert flow.status_of(hold, ids["B2"], "TWSE", "B2").code == flow.CAPPED
    # In the pool: whether the AI would have picked it is unknown.
    assert flow.status_of(hold, ids["A1"], "TWSE", "A1") == flow.Status(
        flow.NO_DATA, "今天名單未產出（訂閱用量已達上限）"
    )


def test_a_group_without_turnover_on_t_is_no_data_and_not_outflow(db):
    """ind_b's members have T's close but no available turnover on T (#1734): the
    share is no data, not 0, so ind_b is in neither inflow nor outflow (with 0 it was
    outflow's first, −37.5 pp) and its hot row says 無資料. th_x keeps A1 and X1."""

    ids = _market(db)
    for symbol in ("B1", "B2", "B3"):
        for bar in db.query(MarketBar).filter(
            MarketBar.instrument_id == ids[symbol], MarketBar.trading_date == T
        ):
            bar.turnover_status = "unknown"
    db.commit()
    section = flow.compute(db, D)
    assert section["version"] == "briefing_flow_v2"
    industry = section["boards"][flow.INDUSTRY]
    assert [g["group_id"] for g in industry["outflow"]] == []
    assert [g["group_id"] for g in industry["inflow"]] == ["ind_a"]
    b = _board(section, flow.INDUSTRY)["ind_b"]
    assert (b["share"], b["share_change_pp"], b["trend"]) == (None, None, flow.NO_DATA)
    assert b["prior_share"] == pytest.approx(0.375)
    assert b["turnover_missing"] == 3
    # Some members missing: the others count (A1 200 + X1 100 of T's 850).
    x = _board(section, flow.THEME)["th_x"]
    assert x["share"] == pytest.approx(300 / 850)
    assert x["turnover_missing"] == 1
    assert flow_text._flow_line(b).startswith("占比 無資料（前 5 日均 37.50%，無資料）")


def test_a_member_halted_on_t_is_not_a_missing_turnover():
    # H has closes before T but none on T (halted): not counted; M has T's close and
    # no available turnover: counted.
    figures = flow.group_flow(
        "g",
        flow.INDUSTRY,
        "g",
        [1, 2, 3, 4],
        {
            1: [10.0] * 6,
            2: [10.0] * 6,
            3: [10.0] * 5 + [None],
            4: [10.0] * 6,
        },
        {1: [1.0] * 6, 2: [1.0] * 6, 3: [1.0] * 5 + [None], 4: [1.0] * 5 + [None]},
        [10.0] * 6,
        [100.0] * 6,
    )
    assert figures.turnover_missing == 1


def test_a_card_of_a_day_without_history_says_why(db):
    section = flow.compute(db, D)
    assert section["empty_reason"] == "taiex_history_short"
    pages = flow_text.card_pages(section)
    assert len(pages) == 1
    assert "無資料（taiex_history_short）" in pages[0][0]
