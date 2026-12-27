"""Ex-rights days announced ahead (#1942): app.announced_actions, its table's parser
(worker.sources.announced_action_dates), and the page and the 08:45 message with an
action only announced. The intraday ones are in test_intraday.py, the collect's in
test_daily_schedule.py. The rows are the official shapes with made-up codes and values:
MONDAY (2026-09-07) is the session, FRIDAY the list date.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

import pytest
from test_ai_list_view import (  # noqa: F401 - the db fixture
    DISPLAY,
    FRIDAY,
    MONDAY,
    THURSDAY,
    TUESDAY,
    _reading,
    db,
)

from app import ai_list, announced_actions
from app.announced_actions import AnnouncedActions, basis_changed
from app.models import (
    AiListPick,
    CorporateAction,
    Instrument,
    MarketBar,
    RawPayload,
)
from app.tracking_plans import PlanRequestError, create_plan_from_pick
from worker import notify, sources


def roc(day: date) -> str:
    return f"{day.year - 1911}{day:%m%d}"


def twse_row(code, day):
    return {"Code": code, "Date": roc(day), "Exdividend": "息", "CashDividend": "1.0"}


def tpex_row(code, day):
    return {
        "ExRrightsExDividendDate": roc(day),
        "SecuritiesCompanyCode": code,
        "ExRrightsExDividend": "除息",
        "CashDividend": "1.00000000",
    }


ROW = {"TWSE": twse_row, "TPEx": tpex_row}


def capture(
    db,  # noqa: F811
    folder,
    exchange,
    rows,
    *,
    at=datetime(2026, 9, 4, 13, 30),
):
    """A stored capture of EXCHANGE's announcement table; ROWS bytes are kept as is."""

    source, endpoint, *_ = sources.ANNOUNCED_ACTION_FEEDS[exchange]
    number = db.query(RawPayload).count()
    path = folder / f"{exchange}-{number}.json"
    path.write_bytes(rows if isinstance(rows, bytes) else json.dumps(rows).encode())
    row = RawPayload(
        source=source, endpoint=endpoint, payload_path=str(path), collected_at=at
    )
    db.add(row)
    db.commit()
    return row


@pytest.fixture(params=["TWSE", "TPEx"])
def stock(request, db):  # noqa: F811
    row = Instrument(
        exchange=request.param,
        symbol="8888",
        name="範例",
        instrument_type="stock",
        status="active",
    )
    db.add(row)
    db.commit()
    return row


def changed(db, stock, *, after=FRIDAY, through=MONDAY, as_of=None):  # noqa: F811
    return basis_changed(db, stock.id, after, through, AnnouncedActions(db, as_of))


@pytest.mark.parametrize(
    "day, expected",
    [(MONDAY, True), (TUESDAY, False), (FRIDAY, False), (THURSDAY, False)],
)
def test_only_a_day_after_the_list_date_up_to_today_counts(
    db,  # noqa: F811
    tmp_path,
    stock,
    day,
    expected,
):
    capture(db, tmp_path, stock.exchange, [ROW[stock.exchange](stock.symbol, day)])
    assert changed(db, stock) is expected
    assert not ai_list.corporate_action_after(db, stock.id, FRIDAY, MONDAY)


def test_another_code_or_the_other_exchange_does_not_count(db, tmp_path, stock):  # noqa: F811
    other = "TPEx" if stock.exchange == "TWSE" else "TWSE"
    capture(db, tmp_path, stock.exchange, [ROW[stock.exchange]("7777", MONDAY)])
    capture(db, tmp_path, other, [ROW[other](stock.symbol, MONDAY)])
    assert changed(db, stock) is False


def test_a_day_gone_from_the_latest_capture_does_not_count(db, tmp_path, stock):  # noqa: F811
    row = ROW[stock.exchange]
    capture(
        db,
        tmp_path,
        stock.exchange,
        [row(stock.symbol, MONDAY)],
        at=datetime(2026, 9, 3, 13, 30),
    )
    capture(db, tmp_path, stock.exchange, [row(stock.symbol, date(2026, 9, 14))])
    assert changed(db, stock) is False
    # A replay reads what was collected by its time.
    assert changed(db, stock, as_of=datetime(2026, 9, 4, 0, 0)) is True


def test_an_empty_latest_capture_is_no_announcement(db, tmp_path, stock):  # noqa: F811
    capture(db, tmp_path, stock.exchange, [ROW[stock.exchange](stock.symbol, MONDAY)])
    capture(db, tmp_path, stock.exchange, [])
    assert changed(db, stock) is False


def test_an_older_capture_answers_when_the_last_daily_got_none(db, tmp_path, stock):  # noqa: F811
    """Decision 8119443537: the last daily has other captures but not this one; the
    capture of two days before is the latest and still flags today's day."""

    capture(
        db,
        tmp_path,
        stock.exchange,
        [ROW[stock.exchange](stock.symbol, MONDAY)],
        at=datetime(2026, 9, 2, 13, 30),
    )
    for source in ("twse", "tpex"):
        db.add(
            RawPayload(
                source=source,
                endpoint="https://example.invalid/another-feed",
                payload_path="another.json",
                collected_at=datetime(2026, 9, 4, 13, 30),
            )
        )
    db.commit()
    assert changed(db, stock) is True


@pytest.mark.parametrize(
    "content",
    [
        None,
        b"",
        b"<html>",
        b'{"stat": "error"}',
        b'[{"Renamed": "8888", "Day": "1150907"}]',
    ],
    ids=["no-file", "empty-file", "not-json", "not-a-list", "unknown-fields"],
)
def test_an_unreadable_capture_leaves_the_stored_rows(
    db,  # noqa: F811
    tmp_path,
    stock,
    content,
    caplog,
    monkeypatch,
):
    # A migration run earlier in the process disables the loggers loaded by then
    # (alembic/env.py fileConfig).
    monkeypatch.setattr(announced_actions.LOGGER, "disabled", False)
    row = capture(db, tmp_path, stock.exchange, content or b"")
    if content is None:
        row.payload_path = str(tmp_path / "gone.json")
        db.commit()
    with caplog.at_level(logging.WARNING, logger=announced_actions.__name__):
        assert changed(db, stock) is False
    assert "announced ex-rights unreadable" in caplog.text
    _store(db, stock, MONDAY)
    assert changed(db, stock) is True


def test_without_any_capture_only_the_stored_rows_answer(db, stock):  # noqa: F811
    assert changed(db, stock) is False
    _store(db, stock, MONDAY)
    assert changed(db, stock) is True


def _store(db, stock, day):  # noqa: F811
    db.add(
        CorporateAction(
            instrument_id=stock.id,
            action_date=day,
            action_type="dividend",
            details_json={},
            source="fixture",
        )
    )
    db.commit()


def test_a_file_is_read_once_for_all_the_stocks(db, tmp_path, stock, monkeypatch):  # noqa: F811
    capture(db, tmp_path, stock.exchange, [ROW[stock.exchange](stock.symbol, TUESDAY)])
    reads = []
    real = announced_actions.read_raw_bytes
    monkeypatch.setattr(
        announced_actions,
        "read_raw_bytes",
        lambda path: reads.append(path) or real(path),
    )
    announced = AnnouncedActions(db)
    for offset in range(5):
        basis_changed(db, stock.id, FRIDAY, MONDAY + timedelta(days=offset), announced)
    assert len(reads) == 1


def test_a_row_without_a_date_is_skipped():
    rows = [twse_row("1111", MONDAY), {"Code": "2222", "Date": ""}]
    assert sources.announced_action_dates(rows, "TWSE") == {"1111": {MONDAY}}


# --- the page and the 08:45 message with an action only announced -----------------------


def test_the_page_notes_an_ex_rights_day_only_announced(db, tmp_path):  # noqa: F811
    _reading(db)
    capture(db, tmp_path, "TWSE", [twse_row("1477", MONDAY), twse_row("2618", TUESDAY)])
    first, second, _third = ai_list.view(db, today=MONDAY)["picks"]
    assert first["corporate_action_on_session"] is True
    assert first["levels"] == DISPLAY
    assert first["corporate_action_text"] == (
        "名單日後有除權息，價位以 09/04 收盤為基準，今天的漲跌停與參考價可能不同"
    )
    assert second["corporate_action_on_session"] is False
    assert second["corporate_action_text"] is None


def test_the_message_notes_an_ex_rights_day_only_announced(db, tmp_path):  # noqa: F811
    _reading(db)
    capture(db, tmp_path, "TWSE", [twse_row("1477", MONDAY)])
    _short, hold = notify.read(db, MONDAY)
    lines = [
        line for line in notify.text(hold).splitlines() if "（除權息，價位以" in line
    ]
    assert len(lines) == 1 and lines[0].endswith("（除權息，價位以 09/04 為基準）")


def test_adding_to_the_tracking_reads_the_stored_rows_only(db, tmp_path):  # noqa: F811
    """What stays as it was (#1942): a plan of a pick whose ex-rights day is only
    announced is made; a stored one refuses it."""

    _reading(db)
    capture(db, tmp_path, "TWSE", [twse_row("1477", MONDAY), twse_row("2618", MONDAY)])
    picks = {row.symbol: row for row in db.query(AiListPick)}
    for symbol in ("1477", "2618"):
        # The plan date is the latest bar's: Monday, the ex-rights day.
        db.add(
            MarketBar(
                instrument_id=picks[symbol].instrument_id,
                trading_date=MONDAY,
                open=1.0,
                high=1.0,
                low=1.0,
                close=1.0,
                adj_close=1.0,
                volume=1,
                source="fixture",
            )
        )
    db.commit()
    plan, created = create_plan_from_pick(db, picks["1477"].id)
    assert created and plan.plan_date == MONDAY

    _store(db, db.get(Instrument, picks["2618"].instrument_id), MONDAY)
    with pytest.raises(PlanRequestError, match="corporate_action_since_list"):
        create_plan_from_pick(db, picks["2618"].id)
