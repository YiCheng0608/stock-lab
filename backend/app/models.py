from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    Connection,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect,
    text,
    update,
)
from sqlalchemy.orm import (
    Mapped,
    ORMExecuteState,
    Session,
    mapped_column,
)

from .clock import utcnow
from .db import Base
from .packed_json import PackedJSON


class Instrument(Base):
    __tablename__ = "instruments"
    # A ticker is only unique within an exchange.  TWSE and TPEx can publish
    # the same symbol, so using the broader market as the key would merge two
    # independent instruments during an official refresh.
    __table_args__ = (
        UniqueConstraint("exchange", "symbol", name="uq_instrument_exchange_symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    market: Mapped[str] = mapped_column(String(20), default="TW")
    exchange: Mapped[str] = mapped_column(
        String(20), default="TWSE", server_default="TWSE"
    )
    symbol: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(120))
    instrument_type: Mapped[str] = mapped_column(
        String(20), default="stock", index=True
    )
    etf_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    listing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_watchlisted: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ThemeGroup(Base):
    __tablename__ = "theme_groups"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    # official_industry | etf | instrument_theme (legacy ETF theme) |
    # daily_hot_group (new listings) | theme (theme table) |
    # theme_candidate (inactive suggestion awaiting review; never scored).
    group_type: Mapped[str] = mapped_column(String(30), default="official_industry")
    definition_version: Mapped[str] = mapped_column(String(30), default="v1")
    source: Mapped[str | None] = mapped_column(String(500), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Product-facing labels are deliberately separate from the source-defined
    # ``name``.  Unknown source codes remain explicit instead of being given a
    # guessed theme name, while the exchange provenance stays on memberships.
    display_name_zh: Mapped[str | None] = mapped_column(String(120), nullable=True)
    display_description_zh: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name_source: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # pending (name not mapped) | official / verified / approved (displayable,
    # see app.news.is_verified_theme) | pending_verification (theme candidate).
    name_status: Mapped[str] = mapped_column(
        String(30), default="pending", server_default="pending"
    )


class GroupMembership(Base):
    __tablename__ = "group_memberships"
    __table_args__ = (
        UniqueConstraint(
            "group_id", "instrument_id", "valid_from", name="uq_group_membership_period"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("theme_groups.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    # member | candidate (member of a theme_candidate group, unverified).
    role: Mapped[str] = mapped_column(String(20), default="member")
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str | None] = mapped_column(String(500), nullable=True)


class MarketBar(Base):
    __tablename__ = "market_bars"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trading_date", name="uq_market_bar_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    # Open/high/low and volume are nullable since 0029 (Issue #552): an index
    # day whose source gave no open/high/low keeps them empty with
    # ``price_reason`` instead of the close, and a day without the volume
    # report keeps volume empty.  Stock rows still always carry them.
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    close: Mapped[float] = mapped_column(Float)
    adj_close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(Integer, default=0, nullable=True)
    turnover: Mapped[float] = mapped_column(Float, default=0)
    turnover_status: Mapped[str] = mapped_column(
        String(20), default="unknown", server_default="unknown"
    )
    turnover_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(120), default="unknown")
    data_as_of: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    is_suspended: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    # Why open/high/low are empty (``source_missing_ohlc``); null otherwise.
    price_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # The capture of the volume and turnover when they came from a different
    # report than the prices (index bars: FMTQIK / tradingIndex, Issue #552);
    # null when ``raw_payload_id`` holds both.
    volume_raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    # Futures only (Issue #552): the contract month the row is, its open
    # interest (contracts) and its settlement price.  Null on other rows.
    contract_month: Mapped[str | None] = mapped_column(String(10), nullable=True)
    open_interest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    settlement_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The exchange's official trade count (成交筆數) of the same quote-table row
    # as the bar (Issue #1094), so it shares the bar's provenance.  Null when
    # the row had none and on index, futures and US index bars.
    trade_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class FuturesNightBar(Base):
    """The TX near-month after-hours (夜盤) bar of one TAIFEX trading date (Issue #1040).

    The website download ``futDataDown`` rows with ``交易時段=盤後``
    (``worker.futures_history``): the evening session from 15:00 of the
    trading day before to 05:00, which TAIFEX files under the next trading
    date, ``trading_date`` here.  Kept apart from ``market_bars``, so the
    regular-session TX bars, their indicators and backtests never see it.
    ``change`` is TAIFEX's 漲跌價, against the regular-session settlement
    price of the day before; open/high/low are empty with ``price_reason``
    when the source gave none.  No settlement or open interest is published
    for the session.
    """

    __tablename__ = "futures_night_bars"
    __table_args__ = (
        UniqueConstraint("symbol", "trading_date", name="uq_futures_night_bar_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    contract_month: Mapped[str] = mapped_column(String(10))
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    close: Mapped[float] = mapped_column(Float)
    change: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[int] = mapped_column(Integer)
    price_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(120))
    data_as_of: Mapped[datetime] = mapped_column(DateTime)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )


class ChipSnapshot(Base):
    __tablename__ = "chip_snapshots"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trading_date", name="uq_chip_snapshot_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    foreign_buy: Mapped[float | None] = mapped_column(Float, nullable=True)
    trust_buy: Mapped[float | None] = mapped_column(Float, nullable=True)
    dealer_buy: Mapped[float | None] = mapped_column(Float, nullable=True)
    margin_balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    margin_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    short_balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    borrowed_sell: Mapped[float | None] = mapped_column(Float, nullable=True)
    day_trade_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    # A summary of the two groups below (app.chip_provenance.summarize): the
    # group sources joined by "+", institutional first; the institutional
    # group's raw payload and data date, else the margin group's; the later
    # group collection time.
    source: Mapped[str] = mapped_column(String(120), default="unknown")
    data_as_of: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    # Where each value group came from (Issue #395): foreign/trust/dealer from
    # the official institutional file, margin from the official margin file.
    # All four columns of a group are null when the row has no such file.
    institutional_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    institutional_raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True
    )
    institutional_data_as_of: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    institutional_collected_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    margin_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    margin_raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True
    )
    margin_data_as_of: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    margin_collected_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )


class MarketSummary(Base):
    """One exchange's official market summary for a session (Issue #275).

    Written by collect from the same MI_INDEX capture as the TAIEX bar (TWSE)
    and from ``tpex_mainborad_highlight`` (TPEx); a missing value stays null.
    """

    __tablename__ = "market_summaries"
    __table_args__ = (
        UniqueConstraint("exchange", "trading_date", name="uq_market_summary_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(20))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    index_name: Mapped[str] = mapped_column(String(60))
    index_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    index_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    # A ratio (-0.0181 is -1.81%); official from TWSE, derived for TPEx.
    index_change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_pct_method: Mapped[str] = mapped_column(String(20))
    # Yuan, an integer; the scope says which securities it counts.
    turnover: Mapped[int | None] = mapped_column(Integer, nullable=True)
    turnover_scope: Mapped[str] = mapped_column(String(40))
    advancers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decliners: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unchanged: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limit_up: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limit_down: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unmatched: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # TWSE 無比價; TPEx does not publish it.
    not_comparable: Mapped[int | None] = mapped_column(Integer, nullable=True)
    breadth_scope: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(120))
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # The capture time of the raw payload the values came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )


class EmergingIssuer(Base):
    """A company of the TPEx emerging-market roster (興櫃, Issue #512).

    Written by collect from ``mopsfin_t187ap03_R``; one row per code, moved to
    the newest roster that lists it (``as_of_date`` is the roster's 資料日期).
    A code missing from the newest roster keeps its older ``as_of_date``, and
    readers only take the newest roster's codes.  Names only: never a universe,
    quote, candidate, group or strategy input, and not an ``instruments`` row.
    """

    __tablename__ = "emerging_issuers"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    market: Mapped[str] = mapped_column(String(20), default="emerging")
    as_of_date: Mapped[date] = mapped_column(Date, index=True)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )


class TradingCalendarDay(Base):
    """One row of TWSE's yearly official holiday schedule (Issue #294).

    Written by ``worker.trading_calendar``; every row of a year points at the
    capture that brought the year's current content.  A year with rows is a
    published year; a weekday it does not list as closed is a session.
    """

    __tablename__ = "trading_calendar_days"
    __table_args__ = (
        UniqueConstraint("exchange", "calendar_date", name="uq_trading_calendar_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(20))
    calendar_date: Mapped[date] = mapped_column(Date)
    year: Mapped[int] = mapped_column(Integer, index=True)
    # closed, trading (a notice such as the first session after New Year) or
    # unknown (neither marker; app.trading_calendar.classify).
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(1000), default="")
    source: Mapped[str] = mapped_column(String(120))
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )


class MarginList(Base):
    """One exchange's official margin-trading list of one session (Issue #392).

    The securities in that day's official margin balance report (TWSE
    MI_MARGN 融資融券彙總、TPEx 上櫃股票融資融券餘額) are the session's
    credit-trading securities; a code absent from a stored list is not a
    margin-financing security that day.  A session without a row has no
    known list.  Written by ``worker.margin_lists`` from stored raw only.
    """

    __tablename__ = "margin_lists"
    __table_args__ = (
        UniqueConstraint("exchange", "trading_date", name="uq_margin_list_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(20))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    source: Mapped[str] = mapped_column(String(120))
    endpoint: Mapped[str] = mapped_column(String(500))
    data_as_of: Mapped[str] = mapped_column(String(40))
    # The capture time of the raw payload the list came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    member_count: Mapped[int] = mapped_column(Integer)
    # code -> the report's note (註記／備註, stripped; "" when blank).
    members_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)


class NoTradeDay(Base):
    """An official no-trade day of one security (Issue #454).

    The session's official daily quote table (TWSE MI_INDEX 每日收盤行情, TPEx
    上櫃股票行情) lists the security with its open, high, low and close all
    blank: it had no regular-session trade.  The row is source evidence that
    the day has no price, never a price; coverage counts it apart from missing
    data and every price reader keeps ignoring it.  A day with a bar has no
    row.  Written by ``worker.no_trade_days`` from stored raw only.
    """

    __tablename__ = "no_trade_days"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trading_date", name="uq_no_trade_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    source: Mapped[str] = mapped_column(String(40))
    endpoint: Mapped[str] = mapped_column(String(500))
    data_as_of: Mapped[str] = mapped_column(String(40))
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )


class TradingHalt(Base):
    """An official stop of trading of one security, as an interval (Issue #582).

    The exchanges' capital reduction tables (TWSE 股票減資恢復買賣參考價格
    ``TWTAUU``, TPEx 減資恢復買賣 ``revivt``) name the resumption day and the
    last trading day or the first stopped day of the old shares.  The stopped
    sessions are those from ``halt_start`` up to, not including,
    ``resume_date``; ``halt_start`` is the TPEx 停止買賣日期 or the calendar day
    after the TWSE last trading day.  The row explains why the official quote
    tables have no row for the security on those sessions; it is never a
    price, and a session with a bar outranks it.  Written by
    ``worker.trading_halts`` (collect and ``worker.cli trading-halts``).
    """

    __tablename__ = "trading_halts"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "source", "resume_date", name="uq_trading_halt"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    exchange: Mapped[str] = mapped_column(String(20))
    halt_start: Mapped[date] = mapped_column(Date, index=True)
    resume_date: Mapped[date] = mapped_column(Date, index=True)
    # TWSE TWTAUU's 最後交易日; TPEx states the first stopped day instead, and
    # a TWSE par value change stop (TWTB8U) takes it from the last bar before
    # the stop or leaves it empty (#1349).
    last_trade_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # ``capital_reduction`` or ``par_value_change`` (#1349) and the source's
    # 減資原因 or 「變更面額…」.
    reason: Mapped[str] = mapped_column(String(40))
    reason_detail: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    endpoint: Mapped[str] = mapped_column(String(500))
    data_as_of: Mapped[str] = mapped_column(String(40))
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    # The official row as published.
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class CapitalReductionTerm(Base):
    """The terms of the capital reduction behind one ``trading_halts`` row (Issue #1322).

    One row a stop (``trading_halt_id``, one to one): new shares issued per
    thousand old ones, cash refunded per old share, and (TWSE) the cash dividend
    paid together with it and the cash capital increase done with it.  TWSE
    rows come from one ``TWTAVUDetail`` answer each
    (``source=twse_twtavudetail``, asked with the stop's 詳細資料); TPEx rows
    from the 詳細資料 HTML ``revivt`` already gave (``source=tpex_revivt``, the
    stop's own capture).  A value the source does not give, or gives as NA, is
    NULL, never 0; ``listed`` is False when the answer has no row for the stop.
    Only the research database is written (``worker.capital_reduction_terms``);
    the production one has the empty table.  The terms are known from the
    stop's ``halt_start`` at the latest.
    """

    __tablename__ = "capital_reduction_terms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_halt_id: Mapped[int] = mapped_column(
        ForeignKey("trading_halts.id", ondelete="CASCADE"), unique=True
    )
    source: Mapped[str] = mapped_column(String(40))
    listed: Mapped[bool] = mapped_column(Boolean)
    # 每壹仟股換發新股票 (shares).
    new_shares_per_thousand: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 每股退還股款 (TWD a share).
    refund_per_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TWSE 原股每股配發現金股利 (TWD a share); TPEx gives none.
    cash_dividend_per_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TWSE 減資並(有償)現金增資 / TPEx 現金增資總股數 (shares).
    capital_increase_shares: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TWSE 每股認購金額 / TPEx 現金增資認購價 (TWD a share).
    subscription_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    endpoint: Mapped[str] = mapped_column(String(500))
    data_as_of: Mapped[str] = mapped_column(String(40))
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    # The source's fields as given (labels without the trailing colon).
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class TradingAttention(Base):
    """One official 公布注意有價證券 notice of one security and day (Issue #1090).

    TWSE ``announcement/notice`` and TPEx ``bulletin/attention``, every row the
    exchange printed, warrants and ETFs too: ``instrument_id`` is NULL when the
    code is no stock, ``ipo`` or ETF of the database, ``symbol`` is kept.  The
    notice is published after the close of ``attention_date``.  Only the research
    database is written (``worker.trading_notices``); the production one has the
    empty table.
    """

    __tablename__ = "trading_attentions"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "symbol",
            "attention_date",
            "source",
            name="uq_trading_attentions",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    exchange: Mapped[str] = mapped_column(String(20))
    symbol: Mapped[str] = mapped_column(String(30))
    # The name the answer prints: the name of the time, not today's.
    security_name: Mapped[str] = mapped_column(String(120))
    attention_date: Mapped[date] = mapped_column(Date, index=True)
    # 款次 as "1,9" (第一款, 第九款), ascending; NULL when the text names none
    # (TPEx before 2009 prints the criteria in words only).
    clauses: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # 注意交易資訊 without the HTML.
    detail: Mapped[str] = mapped_column(Text)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TPEx 累計 only; the TWSE one counts within the query period and is not kept.
    cumulative_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class TradingDisposal(Base):
    """One official 處置 period of one security (Issue #1090).

    TWSE ``announcement/punish`` and TPEx ``bulletin/disposal``, every row as
    ``TradingAttention``.  The period starts after ``announced_date`` (the next
    session as a rule); ``end_date`` is the last version the exchange shows, which
    may have been moved after the announcement.  ``match_interval_minutes`` and
    ``prepayment`` are read from ``detail`` (處置內容) only and are NULL when it does
    not say (TWSE before 2014 prints no 處置內容).  Only the research database
    is written.
    """

    __tablename__ = "trading_disposals"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "symbol",
            "announced_date",
            "start_date",
            "source",
            name="uq_trading_disposals",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    exchange: Mapped[str] = mapped_column(String(20))
    symbol: Mapped[str] = mapped_column(String(30))
    security_name: Mapped[str] = mapped_column(String(120))
    announced_date: Mapped[date] = mapped_column(Date, index=True)
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date)
    # 處置措施 as printed (第一次處置, 再次處置, 收足五成款券, ...).
    measure: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # TWSE 處置條件 / TPEx 處置原因.
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prepayment: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 處置內容 without the HTML; NULL when blank.
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    # TPEx 累計 only, as TradingAttention.
    cumulative_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class ValuationDaily(Base):
    """One security's official P/B, P/E and yield of one session (Issue #1075).

    TWSE ``BWIBBU_d`` and TPEx ``peQryDate`` (個股日本益比、殖利率及股價淨值比), as
    published that day: the exchanges compute them with the latest statement filed
    then and do not recompute them later.  A value the source leaves blank, ``-`` or
    ``N/A`` is NULL, never 0.  The research database is written by
    ``worker.valuation_backfill``, the production one by collect's
    ``worker.valuation_sbl_collect`` each session (Issue #1616).
    """

    __tablename__ = "valuation_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "trading_date", "source", name="uq_valuation_daily"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    pb_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    pe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 殖利率(%), as the source prints it (3.21 is 3.21%).
    dividend_yield: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 財報年/季 as ``2018Q1``: TWSE from 2017-04-12, TPEx since its newer layout;
    # NULL before.
    report_period: Mapped[str | None] = mapped_column(String(10), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class SharesOutstandingDaily(Base):
    """One security's official number of issued shares of one session (Issue #1075).

    TWSE ``MI_QFIIS`` 發行股數 and the TPEx daily quote table's 發行股數, in shares.
    Market value is the close times this, computed by the research tools, never
    stored.  A blank or 0 is NULL.  Only the research database is written.
    """

    __tablename__ = "shares_outstanding_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "trading_date",
            "source",
            name="uq_shares_outstanding_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    shares_issued: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class SecuritiesLendingDaily(Base):
    """One security's 借券賣出 of one session (Issue #1089).

    TWSE ``TWT93U`` and TPEx ``margin/sbl`` (信用額度總量管制餘額表), in shares.  A
    code the table does not list has no row (no data, never 0); a blank or ``-``
    cell is NULL.  The research database is written by
    ``worker.sbl_daytrade_backfill``, the production one by collect's
    ``worker.valuation_sbl_collect`` each session (Issue #1616).
    """

    __tablename__ = "securities_lending_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "trading_date",
            "source",
            name="uq_securities_lending_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    # 當日賣出 (TWSE before 2012-03-19: 賣出, the same column).
    sbl_sell_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 當日還券; NULL in the TWSE layout before 2012-03-19 (only 庫存異動 there).
    sbl_return_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 當日餘額 (今日餘額); TWSE changed its formula on 2012-03-19, the balances
    # before and after do not join.
    sbl_balance_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 備註 as published (X, Z, ! ...), stripped; NULL when blank.
    note: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    # The capture time of the raw payload the row came from.
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class DayTradeDaily(Base):
    """One security's 當日沖銷交易 of one session (Issue #1089).

    TWSE ``TWTB4U`` and TPEx ``intraday/stat`` (當日沖銷交易標的及成交量值): shares
    and values (元).  Only that day's day-trade securities are listed; any other
    code has no row (no data, never 0).  The exchanges revise a day until T+2; a
    backfill reads the final values; collect's ``worker.valuation_sbl_collect``
    writes the production database each session and asks T-1 and T-2 again
    (Issue #1616).
    """

    __tablename__ = "day_trade_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "trading_date", "source", name="uq_day_trade_daily"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    day_trade_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day_trade_buy_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    day_trade_sell_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 暫停現股賣出後現款買進當沖註記 as published, stripped; NULL when blank and in
    # the TPEx layout of 2014 (no such column).
    sell_first_suspended: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class SecuritiesLendingTrade(Base):
    """One trade of the TWSE securities lending system (Issue #1328).

    TWSE ``t13sa710`` (歷史借券成交明細, from 2004-11-22): 定價, 競價 and 議借
    trades of listed and OTC securities; 券商 and 證金 lending are not in it.
    ``instrument_id`` is NULL when no instrument matches the code on the trade
    date; ``symbol`` and ``name`` are as published.  ``fee_rate`` is the rate
    when the answer was captured: ``fee_changed`` (``**``) marks a 議借 rate
    changed after the trade, whose earlier rates are in
    ``securities_lending_fee_changes`` (from 2014-06-30).  A blank cell is NULL;
    the 0 days of the first trades stay 0.  Rows have no natural key (two trades
    can read the same): one row per row of the answer (``raw_payload_id``,
    ``row_number``).  Only the research database is written
    (``worker.securities_lending_trades``); the production one has the empty
    table.  A day T knows the trades made before T.
    """

    __tablename__ = "securities_lending_trades"
    __table_args__ = (
        UniqueConstraint(
            "raw_payload_id", "row_number", name="uq_securities_lending_trades"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # fixed (定價), auction (競價) or negotiated (議借).
    trade_type: Mapped[str] = mapped_column(String(20))
    # 成交數量 in trading units (交易單位), as published.
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 成交費率, percent a year.
    fee_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fee_changed: Mapped[bool] = mapped_column(Boolean)
    # 1-based position in the raw answer.
    row_number: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40))
    # The trade date.
    data_as_of: Mapped[date] = mapped_column(Date)
    # Looked up through uq_securities_lending_trades (raw_payload_id first).
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class SecuritiesLendingFeeChange(Base):
    """One declared change of a 議借 fee rate (Issue #1328).

    TWSE ``TWTBCU`` (議借費率異動申報明細, from 2014-06-30), asked by trade
    month: the trade date, the date the new rate applies from (``change_date``),
    the security and the rates after and before, in percent.  A trade can change
    many times, and two rows can read the same.  A day T knows the changes with
    ``change_date`` before T.  Only the research database is written.
    """

    __tablename__ = "securities_lending_fee_changes"
    __table_args__ = (
        UniqueConstraint(
            "raw_payload_id", "row_number", name="uq_securities_lending_fee_changes"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    change_date: Mapped[date] = mapped_column(Date, index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    rate_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    rate_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    row_number: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40))
    # The change date.
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class BlockTrade(Base):
    """One block trade of one listed security on one session (Issue #1436).

    TWSE ``BFIAUU`` (鉅額交易日成交資訊, 單一證券, from 2005-04-04), one request
    a session: the code and name as published (``instrument_id`` NULL when no
    TWSE instrument has a bar that day: 受益證券, TDR...), 交易別 (``trade_kind``,
    配對交易／逐筆交易, as written) and 交割期別 (``settlement``, ``T+2日交割``…,
    as written), each NULL where the session's layout has no such column, the
    price, shares and amount (NT$; a foreign-currency ETF's price is in its
    currency).  No buyer, seller or declarer.  Rows have no natural key (two
    trades can read the same): one row per row of the answer (``raw_payload_id``,
    ``row_number``); the answer's 總計 row is not stored.  The daily bars'
    volume already includes these shares.  A day T knows the trades made
    before T.  Only the research database is written (``worker.block_trades``);
    the production one has the empty table.
    """

    __tablename__ = "block_trades"
    __table_args__ = (
        UniqueConstraint("raw_payload_id", "row_number", name="uq_block_trades"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    trade_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    settlement: Mapped[str | None] = mapped_column(String(20), nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 1-based position in the raw answer.
    row_number: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40))
    # The trade date.
    data_as_of: Mapped[date] = mapped_column(Date)
    # Looked up through uq_block_trades (raw_payload_id first).
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class Warrant(Base):
    """One TPEx warrant from the first to the last session it is listed (Issue #1443).

    Read from the stored TPEx ``dailyQuotes`` captures (2016-07-01 on): a code on
    a session that was not on the session before starts a new warrant, so a
    reused code is two rows (``symbol``, ``first_date``).  ``listed_before``: it
    was already listed before the range, ``first_date`` is the range's first
    session.  Name, kind (call／put／bull／bear) and units issued are the first
    session's.  The underlying is inferred from the name (``rule_version``,
    ``match_method``); a name of before 2016-07 names none.  Not found,
    ``instrument_id`` is NULL and ``unmatched_reason`` says why.
    No strike, expiry, issuer or holder history.  Only the research database is
    written (``worker.tpex_warrants``); the production one has the empty table.
    """

    __tablename__ = "warrants"
    __table_args__ = (
        UniqueConstraint("exchange", "symbol", "first_date", name="uq_warrants"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(20))
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    first_date: Mapped[date] = mapped_column(Date)
    last_date: Mapped[date] = mapped_column(Date, index=True)
    listed_before: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str | None] = mapped_column(String(10), nullable=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    # The underlying's code and the short name the name gave.
    underlying_symbol: Mapped[str | None] = mapped_column(String(20), nullable=True)
    underlying_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    match_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    unmatched_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rule_version: Mapped[str] = mapped_column(String(40))
    # 發行股數 of the first session (units).
    issued_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    # The first session's capture.
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class WarrantUnderlyingDaily(Base):
    """One underlying's TPEx call and put warrants on one session (Issue #1443).

    From that session's ``dailyQuotes`` warrant rows whose warrant
    (``warrants``) has this underlying: per side, the warrants listed, units
    traded (成交股數), amount (NT$), the warrants first listed that session and
    the units issued (發行股數); a sum is NULL when a row does not give its value.
    Bull and bear warrants are not counted.  No buyer or seller side.  A session's figures are known after its close.  Only
    the research database is written; the production one has the empty table.
    """

    __tablename__ = "warrant_underlying_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "trade_date",
            "source",
            name="uq_warrant_underlying_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    call_count: Mapped[int] = mapped_column(Integer)
    call_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    call_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    call_new: Mapped[int] = mapped_column(Integer)
    call_issued_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    put_count: Mapped[int] = mapped_column(Integer)
    put_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    put_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    put_new: Mapped[int] = mapped_column(Integer)
    put_issued_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    rule_version: Mapped[str] = mapped_column(String(40))
    # The session.
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class GovernanceEvaluation(Base):
    """One company's corporate governance evaluation in one edition (Issue #1447).

    公司治理評鑑 of the TWSE 公司治理中心 (``cgc.twse.com.tw``), from the result
    PDF of 第 ``edition`` 屆 (受評年 ``eval_year``): a row a company, group and
    market.  ``group_name`` ``market`` is the 上市 (``sii``) or 上櫃 (``otc``)
    list; the industry and market-value groups (第 5 屆 on: ``financial``,
    ``cap100_electronics``, ``cap100_non_electronics``, ``cap50_100``,
    ``cap_under50``) mix both markets, their ``market`` the one of the code in
    the 上市／上櫃 lists (NULL when in neither).  ``status`` ``rated`` has the band
    as (``pct_from``, ``pct_to``] (前 5% is 0..5); ``excluded`` (不列入受評) has none.
    No score is published, only bands.  ``published_to_pct`` is how far the
    edition published the group (第 1 屆 20, 第 2 屆 50, then 100): a company below
    has no row, never a lowest band.  ``data_as_of`` is the later of the PDF's
    cover date and its ``/static/`` path date; a study uses a row from
    ``available_date``, the first TWSE session after it.  ``instrument_id`` is
    NULL when no instrument of the code has a bar from the 受評年 to then.  Only
    the research database is written (``worker.governance_evaluations``); the
    production one has the empty table.
    """

    __tablename__ = "governance_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "edition",
            "group_name",
            "market",
            "symbol",
            name="uq_governance_evaluations",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 屆, 1 = 受評年 2014.
    edition: Mapped[int] = mapped_column(Integer)
    eval_year: Mapped[int] = mapped_column(Integer)
    group_name: Mapped[str] = mapped_column(String(30))
    # sii, otc; NULL for a group row whose code is in neither market list.
    market: Mapped[str | None] = mapped_column(String(10), nullable=True)
    symbol: Mapped[str] = mapped_column(String(20))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    name_in_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # rated, excluded.
    status: Mapped[str] = mapped_column(String(20))
    pct_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pct_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_to_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cover_date: Mapped[date] = mapped_column(Date)
    path_date: Mapped[date] = mapped_column(Date)
    available_date: Mapped[date] = mapped_column(Date, index=True)
    source: Mapped[str] = mapped_column(String(40))
    # The later of cover_date and path_date.
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class IoFlow(Base):
    """One cell of one DGBAS input-output table (Issue #1453).

    產業關聯表 of 行政院主計總處: ``edition`` ``annual`` (年表) of ``year`` (AD)
    and ``table_kind`` (``supply`` 供給表, ``use_purchaser`` 購買者價格使用表,
    ``transactions_purchaser`` 購買者交易表).  ``row_code`` and ``col_code`` are
    the source's own codes of the row and the column, totals and final demand
    included (``io_sectors`` names them); no code is translated between tables
    (95～104 are 52 products by 63 industries, 106 on 63 by 63).  A blank cell
    has no row.  ``data_as_of`` is the date the table is taken as published
    (``available_basis`` ``file_date``: its file's date; ``conservative``: 12-31
    of the year + 2); a study uses it from ``available_date``, the first TWSE
    session after, NULL while that session is not known.  Only the research
    database is written (``worker.io_tables``); the production one has the
    empty table.
    """

    __tablename__ = "io_flows"
    __table_args__ = (
        UniqueConstraint(
            "edition",
            "year",
            "table_kind",
            "row_code",
            "col_code",
            name="uq_io_flows",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    edition: Mapped[str] = mapped_column(String(10))
    year: Mapped[int] = mapped_column(Integer)
    table_kind: Mapped[str] = mapped_column(String(40))
    row_code: Mapped[str] = mapped_column(String(20))
    col_code: Mapped[str] = mapped_column(String(20))
    value: Mapped[float] = mapped_column(Float)
    # The source's 單位 (新台幣百萬元).
    unit: Mapped[str] = mapped_column(String(40))
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # file_date, conservative.
    available_basis: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class IoSector(Base):
    """A row or column code of one DGBAS input-output table (Issue #1453).

    ``axis`` ``row`` or ``column`` of the table (``edition``, ``year``,
    ``table_kind``) of ``io_flows``, its ``code`` and ``name`` as the source
    prints them and its ``position`` (1 on).  ``is_total`` marks a range code
    (``01-63``, ``AA-SC``, ``S1=AA-SC``): the sum of the codes it names.
    """

    __tablename__ = "io_sectors"
    __table_args__ = (
        UniqueConstraint(
            "edition",
            "year",
            "table_kind",
            "axis",
            "code",
            name="uq_io_sectors",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    edition: Mapped[str] = mapped_column(String(10))
    year: Mapped[int] = mapped_column(Integer)
    table_kind: Mapped[str] = mapped_column(String(40))
    axis: Mapped[str] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer)
    is_total: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class OccupationEmployment(Base):
    """One occupation of one industry group of 勞動部's 職類別薪資調查 (#1487).

    July of ``survey_year`` (民國, ``data_month`` its ``YYYY-07``): the
    employees and pay of an occupation (``occupation_level`` ``total``,
    ``major`` or ``detail``, under ``occupation_major``) in an industry group
    of tables 4～20 (``table_no``; ``industry_level`` ``major`` for the 大行業's
    own 總計 group, its letter as ``industry_code``, else ``group``: the
    中類 code of the group, a range of several, or a 中類 with a letter for the
    survey's own part of one; the name as printed in ``industry_name``).  The
    wages are the averages a person: 99～110 ``total_wage``, ``regular_wage``,
    ``irregular_wage`` a month (元); 111 ``regular_wage`` and ``annual_wage``
    (總薪資 of the twelve months to July), 112 on ``regular_wage`` and
    ``annual_wage`` (薪資所得 of the calendar year before), ``annual_wage`` in 元
    (the tables' 萬元 × 10,000) and ``annual_wage_period`` what it covers.  A
    cell with no number (``…``／``---`` unknown, ``—``／``-`` none, 109～111
    unknown_or_none) is NULL, never 0: ``cell_status`` has every value cell's
    status, ``value_status`` is theirs when they agree, else ``mixed``.  No
    code is translated between years; the source prints no occupation code
    (``occupation_code`` NULL).  ``available_date``: the last TWSE session of
    June the year after (known after its close), NULL until known.  Only the
    research database is written (``worker.occupation_survey``); the production
    one has the empty table.
    """

    __tablename__ = "occupation_employment"
    __table_args__ = (
        UniqueConstraint(
            "survey_year",
            "industry_code",
            "occupation_major",
            "occupation_name",
            name="uq_occupation_employment",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    survey_year: Mapped[int] = mapped_column(Integer)
    data_month: Mapped[str] = mapped_column(String(7))
    table_no: Mapped[int] = mapped_column(Integer)
    industry_rev: Mapped[int] = mapped_column(Integer)
    industry_level: Mapped[str] = mapped_column(String(10))
    industry_code: Mapped[str] = mapped_column(String(20))
    industry_name: Mapped[str] = mapped_column(String(80))
    occupation_rev: Mapped[int] = mapped_column(Integer)
    occupation_level: Mapped[str] = mapped_column(String(10))
    occupation_major: Mapped[str] = mapped_column(String(80))
    occupation_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    occupation_name: Mapped[str] = mapped_column(String(120))
    # The row's order in its table, 1 on.
    position: Mapped[int] = mapped_column(Integer)
    employees: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_wage: Mapped[float | None] = mapped_column(Float, nullable=True)
    regular_wage: Mapped[float | None] = mapped_column(Float, nullable=True)
    irregular_wage: Mapped[float | None] = mapped_column(Float, nullable=True)
    annual_wage: Mapped[float | None] = mapped_column(Float, nullable=True)
    annual_wage_period: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # value, unknown, none, unknown_or_none or mixed.
    value_status: Mapped[str] = mapped_column(String(16))
    cell_status: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    full_time_only: Mapped[bool] = mapped_column(Boolean)
    basis_note: Mapped[str | None] = mapped_column(String(80), nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # after_close_last_june_session.
    available_rule: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class PatentGrant(Base):
    """One applicant of one granted patent of one 專利公報 issue (Issue #1522).

    智慧局's 專利公告公報 ``patent.xml`` (卷 ``volume``, 期 ``issue``), only the
    grants with an applicant of country ``TW``; every applicant of such a grant
    is a row (``applicant_seq`` its order, ``applicant_count`` how many).
    ``kind`` B 發明、U 新型、S 設計 (the 27 issues of 2013-01-01～2013-09-21 write
    B1, U1, S1, from 2013-10-01 B, U, S; research reads the first letter,
    #1574); ``announce_date`` the 公告日 (``data_as_of``);
    ``ipc_main`` the main IPC (a design has none); ``patent_citations`` and
    ``other_citations`` how many ``refs/ref`` and ``orefs/oref`` the grant
    cites, NULL when the grant has no such list.  A value the file lacks is
    NULL, never 0.

    ``instrument_id`` is the listed company the applicant's name is, by the
    name map (``match_method`` ``exact``: an official full name of the company
    valid that day; ``manual``: a hand entry); a subsidiary of one has
    ``instrument_id`` NULL and ``parent_instrument_id`` the parent (no foreign
    key; never counted as the parent's).  ``available_date`` the second TWSE
    session after the 公告日, NULL until known.  Only the research database is
    written (``worker.patent_gazette``); the production one has the empty table.
    """

    __tablename__ = "patent_grants"
    __table_args__ = (
        UniqueConstraint(
            "volume",
            "issue",
            "certificate_number",
            "applicant_seq",
            name="uq_patent_grants",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    volume: Mapped[int] = mapped_column(Integer)
    issue: Mapped[int] = mapped_column(Integer)
    announce_date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str | None] = mapped_column(String(4), nullable=True)
    certificate_number: Mapped[str] = mapped_column(String(20))
    application_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    application_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ipc_main: Mapped[str | None] = mapped_column(String(40), nullable=True)
    patent_citations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    other_citations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applicant_count: Mapped[int] = mapped_column(Integer)
    applicant_seq: Mapped[int] = mapped_column(Integer)
    applicant_name_zh: Mapped[str | None] = mapped_column(String(400), nullable=True)
    applicant_name_en: Mapped[str | None] = mapped_column(String(400), nullable=True)
    applicant_country: Mapped[str | None] = mapped_column(String(10), nullable=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    parent_instrument_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    # exact or manual; NULL when the name is not in the map.
    match_method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # Where the map has the name from (listing, xbrl, investees,
    # mainland_investees, manual).
    match_basis: Mapped[str | None] = mapped_column(String(40), nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # second_session_after_announce.
    available_rule: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    data_as_of: Mapped[date] = mapped_column(Date)
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class TrademarkRegistration(Base):
    """One owner of one registered trademark of one 商標公報 issue (Issue #1748).

    智慧局's 商標註冊案公報 ``RegContent.xml`` (卷 ``volume``, 期 ``issue``), only the
    registrations with an owner at a Taiwan address; every company among the
    owners of such a registration is a row (``owner_seq`` its place in the file,
    ``owner_count`` how many owners the file has, so a gap is an owner with no
    row).  ``announce_date`` the issue's 公告日 (``data_as_of``);
    ``mark_type`` 0 商標、1 團體商標、2 證明標章、3 團體標章; ``classes`` the Nice
    classes in the file's order (``009,035``), ``class_count`` how many;
    ``owner_region`` the county or city, or the country.  A value the file lacks
    is NULL, never 0.

    An owner whose name does not end as a company's (a person, a school, an
    association) has no row, only a count in the issue's ``ingestion_runs`` row:
    the 註冊號 would lead to the person.

    ``instrument_id``, ``parent_instrument_id``, ``match_method`` and
    ``match_basis`` as in ``PatentGrant`` (the same name map);
    ``available_date`` the second TWSE session after the 公告日, NULL until
    known.  Only the research database is written
    (``worker.trademark_gazette``); the production one has the empty table.
    """

    __tablename__ = "trademark_registrations"
    __table_args__ = (
        UniqueConstraint(
            "volume",
            "issue",
            "register_number",
            "owner_seq",
            name="uq_trademark_registrations",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    volume: Mapped[int] = mapped_column(Integer)
    issue: Mapped[int] = mapped_column(Integer)
    announce_date: Mapped[date] = mapped_column(Date, index=True)
    register_number: Mapped[str] = mapped_column(String(20))
    application_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    mark_type: Mapped[str | None] = mapped_column(String(4), nullable=True)
    service_mark: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    class_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    classes: Mapped[str | None] = mapped_column(String(200), nullable=True)
    owner_count: Mapped[int] = mapped_column(Integer)
    owner_seq: Mapped[int] = mapped_column(Integer)
    owner_name_zh: Mapped[str | None] = mapped_column(String(400), nullable=True)
    owner_name_en: Mapped[str | None] = mapped_column(String(400), nullable=True)
    owner_region: Mapped[str | None] = mapped_column(String(20), nullable=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    parent_instrument_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    match_method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    match_basis: Mapped[str | None] = mapped_column(String(40), nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # second_session_after_announce.
    available_rule: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    data_as_of: Mapped[date] = mapped_column(Date)
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class UsPatent(Base):
    """One granted US patent of PatentsView's final release (Issue #1747).

    Only the patents with an assignee of country ``TW`` or one the US name map
    gives a listed company (or its subsidiary); 1976 to 2024-12-31, withdrawn
    ones left out.  ``patent_type`` as the file says it (utility, design,
    reissue, plant ...).  ``available_date`` is the second TWSE session after
    ``patent_date`` (``available_rule`` ``second_session_after_grant``); NULL
    with ``before_first_session`` for a patent granted before the database's
    first session, which is public on every day a study can ask about.  So the
    patents known on day T are ``available_date <= T`` OR ``available_rule =
    'before_first_session'``: the date alone leaves the old ones out.
    ``data_as_of`` is the release's date.  Never merged with ``patent_grants`` (智慧局's).
    Only the research database is written (``worker.us_patents``); the
    production one has the four empty tables.
    """

    __tablename__ = "us_patents"

    patent_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patent_date: Mapped[date] = mapped_column(Date, index=True)
    patent_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    available_rule: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    data_as_of: Mapped[date] = mapped_column(Date)


class UsPatentAssignee(Base):
    """One assignee of one patent of ``us_patents`` (Issue #1747).

    Every assignee of such a patent, foreign co-assignees too.
    ``assignee_id``, ``organization`` and ``country`` are the release's
    disambiguated values: as of 2024-12, not of the grant date.  An assignee
    who is a person has ``organization`` NULL: no person's name is stored.
    ``instrument_id`` and ``parent_instrument_id`` as in ``patent_grants``.
    """

    __tablename__ = "us_patent_assignees"

    patent_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    assignee_sequence: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False
    )
    assignee_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(400), nullable=True)
    country: Mapped[str | None] = mapped_column(String(10), nullable=True)
    assignee_type: Mapped[str | None] = mapped_column(String(10), nullable=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    parent_instrument_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    match_method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # patent_grants (the bridge of 智慧局's English names) or manual.
    match_basis: Mapped[str | None] = mapped_column(String(40), nullable=True)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class UsPatentClass(Base):
    """One CPC subclass of one patent of ``us_patents`` or one it cites (#1747).

    ``scheme`` ``cpc_current``: today's classification (2024-12), which
    reclassifies old patents.  ``sequence`` is the smallest ``cpc_sequence`` of
    the subclass.  A patent without a class has no row (unknown, not 0).
    """

    __tablename__ = "us_patent_classes"
    __table_args__ = {"sqlite_with_rowid": False}

    patent_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    scheme: Mapped[str] = mapped_column(String(20), primary_key=True)
    class_code: Mapped[str] = mapped_column(String(20), primary_key=True)
    sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class UsPatentCitation(Base):
    """One US patent citing another, either of them in ``us_patents`` (#1747).

    ``patent_id`` cites ``cited_patent_id``; ``citing_date`` is the grant date
    of ``patent_id``, so the citations a patent had by a day are the rows with
    ``citing_date`` up to the last grant date visible that day (the latest
    ``patent_date`` of the ``us_patents`` known that day, see ``UsPatent``).
    """

    __tablename__ = "us_patent_citations"
    __table_args__ = (
        Index("ix_us_patent_citations_cited", "cited_patent_id", "citing_date"),
        {"sqlite_with_rowid": False},
    )

    patent_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    cited_patent_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    citation_category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    citing_date: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))


class CommodityPrice(Base):
    """One value of one commodity price series' period as known from one day (#1559).

    ``source`` ``eia_spot`` (EIA's daily spot prices, ``series_code`` the
    file's Sourcekey: ``RWTC``, ``RBRTE``, ``RNGWHHD``; ``frequency`` D,
    ``period`` YYYY-MM-DD) or ``dgbas_import_price`` (主計總處's 進口物價指數 by
    HS, monthly: ``series_code`` the currency and the item, ``TWD:原油``;
    ``frequency`` M, ``period`` YYYY-MM); the two are never merged.  ``value``
    as the file prints it, a negative price kept; a cell with no number is
    NULL with ``value_status`` ``blank``, never 0.  ``vintage`` is the Taipei
    date the file was collected: a value that has not changed adds no row, a
    changed one adds a row of its day.  The first run's vintage is its own day
    for the whole history, which is therefore not point-in-time.
    ``available_date`` (known after that TWSE session's close) by
    ``available_rule``; NULL until known.  Only the research database is
    written (``worker.commodity_prices``); the production one has the empty
    table.
    """

    __tablename__ = "commodity_prices"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "series_code",
            "period",
            "vintage",
            name="uq_commodity_prices",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    series_code: Mapped[str] = mapped_column(String(80))
    series_name: Mapped[str] = mapped_column(String(160))
    unit: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3))
    frequency: Mapped[str] = mapped_column(String(1))
    period: Mapped[str] = mapped_column(String(10))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    # value or blank.
    value_status: Mapped[str] = mapped_column(String(16))
    vintage: Mapped[date] = mapped_column(Date)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # eia_wednesday_release, dgbas_after_10th_next_month or after_revision.
    available_rule: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class IndustryMacroMonthly(Base):
    """One value of one monthly industry series as known from one day (#1776).

    ``source`` ``moea_export_orders`` (經濟部統計處's 外銷訂單 and 海外生產比),
    ``moea_industrial_production`` (工業生產指數 by industry code) or
    ``mof_trade`` (財政部統計處's 進出口 by goods and HS section), never merged.
    ``period`` YYYY-MM; ``value`` in ``unit`` as the file prints it; a cell with
    no number is NULL with ``value_status`` ``blank``, never 0.  ``vintage`` is
    the Taipei date the file was fetched: the files carry only the latest,
    revised values, so the history before the first vintage is not
    point-in-time.  A study on day T reads only the rows with
    ``available_date`` <= T (``worker.industry_macro.visible_macro``), by
    ``available_rule``; NULL until the session is known.  Only the research
    database is written; the production one has the empty table.
    """

    __tablename__ = "industry_macro_monthly"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "series_code",
            "period",
            "vintage",
            name="uq_industry_macro_monthly",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    series_code: Mapped[str] = mapped_column(String(80))
    series_name: Mapped[str] = mapped_column(String(160))
    unit: Mapped[str] = mapped_column(String(40))
    period: Mapped[str] = mapped_column(String(7))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    # value or blank.
    value_status: Mapped[str] = mapped_column(String(16))
    vintage: Mapped[date] = mapped_column(Date)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # worker.industry_macro's *_RULE.
    available_rule: Mapped[str] = mapped_column(String(40))
    # The file's key and path; the full URL is the raw payload's.
    endpoint: Mapped[str] = mapped_column(String(80))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class CountryEtfDaily(Base):
    """One US session of one US-listed country ETF (FinMind ``USStockPrice``, #1776).

    Apart from ``instruments`` and ``market_bars`` on purpose: no page, briefing,
    list or scheduled job reads this table.  ``trading_date`` is the US session;
    ``adj_close`` carries the splits and dividends, so a return is a ratio of two
    ``adj_close`` of one fetch; a later fetch rewrites the whole history of it.
    ``available_date`` is the first TWSE session after ``trading_date`` (the US
    close is early that morning, Taipei).  Only the research database is written
    (``worker.industry_macro``); the production one has the empty table.
    """

    __tablename__ = "country_etf_daily"
    __table_args__ = (
        UniqueConstraint("symbol", "trading_date", name="uq_country_etf_daily"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(10))
    trading_date: Mapped[date] = mapped_column(Date)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    adj_close: Mapped[float] = mapped_column(Float)
    # NULL: the source gives 0, no published volume.
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    available_rule: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class UsAdrDaily(Base):
    """One US session of one Taiwan stock's ADR (FinMind ``USStockPrice``, #1792).

    Apart from ``instruments`` and ``market_bars``: only the AI lists' last
    challengers read it (``worker.ai_list_input.with_adr``), no page, strategy or
    pre-market reading.  Prices are US dollars; ``adj_close`` carries the splits and
    dividends as the latest answer gave them.  ``volume`` is provisional and not
    given to the AI (NULL: the source gave 0).  ``first_seen_at`` is the capture that
    first had the row and is never rewritten; ``collected_at`` is the one its values
    are from.  Written by ``worker.us_adr_bars`` in the production database.
    """

    __tablename__ = "us_adr_daily"
    __table_args__ = (
        UniqueConstraint("symbol", "trading_date", name="uq_us_adr_daily"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(10))
    trading_date: Mapped[date] = mapped_column(Date)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    adj_close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)


class ForeignHoldingsDaily(Base):
    """One security's official foreign holding of one session (Issue #1121).

    TWSE ``MI_QFIIS`` (外資及陸資投資持股統計, read from the raw ``twse-shares``
    stored) and TPEx ``insti/qfii`` (僑外資及陸資持股比例排行表), in shares and %.
    ``shares_issued`` is the table's own denominator, never the one of
    ``shares_outstanding_daily``.  0 shares held is 0; a value the source leaves
    blank (or the TWSE limit of 2004-02-11..07-23, 0.00 on every row) is NULL.
    Only the research database is written; the production one has the empty table.
    """

    __tablename__ = "foreign_holdings_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "trading_date",
            "source",
            name="uq_foreign_holdings_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    # 發行股數 of the table; 0 or blank is NULL.
    shares_issued: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 全體外資（及陸資）持有股數.
    foreign_shares_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 持股比率 in % (54.47 is 54.47%), cut to 2 decimals by the source.
    foreign_held_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 尚可投資股數.
    foreign_available_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 法令投資上限比率 (%).
    foreign_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TWSE 陸資法令投資上限比率 (%), from 2009-05-04; NULL before and on TPEx.
    mainland_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    # TWSE 與前日異動原因 without its HTML (``2``, ``2 4``); blank is NULL.
    change_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # TWSE 最近一次上市公司申報外資持股異動日期; ``0`` is NULL.
    last_filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # TPEx 備註 (已達上限, 禁止投資); blank is NULL.
    note: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class FinmindInstitutionalDaily(Base):
    """One TPEx stock's institutional net buys of one session before 2014-12-01 (#1755).

    FinMind ``TaiwanStockInstitutionalInvestorsBuySell``, 2007-04-23..2014-11-28,
    the years before the official ``insti/dailyTrade`` starts.  Apart from
    ``chip_snapshots`` on purpose: no page, list, scheduled job or registered study
    reads this table, and FinMind's values are never merged with official ones.
    Net shares (buy less sell), the unit of ``chip_snapshots.foreign_buy``,
    ``trust_buy`` and ``dealer_buy``.  The foreign figures were compared with the
    official foreign holdings on a sample; **the investment trust and dealer ones
    were never checked against an official source** (docs/DATA_SOURCES.md).  A
    group FinMind has no row for is NULL; a day it has no row for has no row here,
    which can be a day without a trade or a hole in FinMind, never a known 0.
    Only the research database is written (``worker.finmind_insti``); the
    production one has the empty table.
    """

    __tablename__ = "finmind_institutional_daily"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "trading_date", name="uq_finmind_institutional_daily"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    # 外資 (with 外資自營商 where FinMind lists it).
    foreign_net_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 投信; not checked against an official source.
    trust_net_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 自營商, one total (no 自行買賣／避險 split); not checked either.
    dealer_net_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The first day a study may use the row, after that day's close: the session
    # itself, as the official table (docs/spec/backtest_data.md chips_tpex).
    available_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    # When FinMind was asked (UTC), not when the exchange published.
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class InsiderHoldingsMonthly(Base):
    """One company's insider holdings of one month (Issue #1133).

    siis ``IRB110`` (董事、監察人、經理人及百分之十以上大股東股權異動彙總表), in
    shares and %: the directors and supervisors together (no one person), the
    managers' and the 10% holders' shares held.  A 0 of the answer is 0, a blank
    is NULL.  ``period_month`` is the first day of the report's 資料年月;
    ``data_as_of`` its 資料日期 (the day the file was made, 18..30 of the next
    month), so a signal day T uses only ``data_as_of < T``.  ``market`` is the
    report's (``sii``/``otc``): a company that moved board that month is in the
    new one's.  Only the research database is written; production has the empty
    table.
    """

    __tablename__ = "insider_holdings_monthly"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_month",
            "source",
            name="uq_insider_holdings_monthly",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_month: Mapped[date] = mapped_column(Date, index=True)
    # 實際發行股票總額.
    shares_issued: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 董事、監察人本月份 增加股數, 減少股數, 實際持有股數, 佔股份總額 %.
    director_increase: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_decrease: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_held_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 經理人本月份實際持有股數, 百分之十以上大股東本月份實際持有股數.
    manager_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    major_holder_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    market: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class InsiderPledgesMonthly(Base):
    """One company's insider pledges of one month (Issue #1133).

    siis ``IRB130`` (董事、監察人、經理人及百分之十以上大股東質權設定彙總表):
    the directors' and supervisors' shares held (the same number as IRB110's,
    kept as the report has it), pledged and released this month, pledged in all
    and its % of their holding; the managers' and 10% holders' shares held and
    pledged in all.  0 is 0, blank is NULL; ``period_month``, ``data_as_of`` and
    ``market`` as ``insider_holdings_monthly``.  Research database only.
    """

    __tablename__ = "insider_pledges_monthly"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_month",
            "source",
            name="uq_insider_pledges_monthly",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_month: Mapped[date] = mapped_column(Date, index=True)
    director_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_pledge_set: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_pledge_released: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_pledged: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_pledged_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    manager_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    major_holder_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 經理人及百分之十以上大股東已設定股數 and its 佔持股比例 %.
    manager_major_pledged: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manager_major_pledged_pct: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    market: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class DirectorShortfallMonthly(Base):
    """One company of one siis shortfall report of one month (Issue #1330).

    ``source`` ``siis_irb100`` (董事、監察人持股不足法定成數彙總表): shares issued;
    for the directors (no independent ones) and the supervisors each, the
    required shares (應持有, the report's, by the rules of its time), held by
    themselves, 法人代表人分戶集保, 保留運用決定權信託 and the shortfall (不足);
    ``notified`` as published (``O.K``/``未通知``).  ``siis_irb210``
    (持股不足法定成數連續達 3 個月以上彙總表): only the company and its column,
    ``consecutive_months`` 3..12 or ``consecutive_over_year`` (逾1年以上);
    ``consecutive_3m`` is true on its rows and NULL on IRB100's.  A 0 of the
    answer is 0, a blank is NULL.  ``instrument_id`` is NULL when no instrument
    with a bar in the month matches; ``symbol`` and ``name`` are as published.
    ``period_month`` is the first day of 資料年月; ``data_as_of`` its 資料日期
    (the next month), so a day T uses only ``data_as_of < T``.  ``market`` is the
    report's (``sii``/``otc``).  Only the research database is written; the
    production one has the empty table.
    """

    __tablename__ = "director_shortfall_monthly"
    __table_args__ = (
        UniqueConstraint(
            "period_month",
            "source",
            "market",
            "symbol",
            name="uq_director_shortfall_monthly",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period_month: Mapped[date] = mapped_column(Date)
    market: Mapped[str] = mapped_column(String(10))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # 已發行股份總額.
    shares_issued: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 全體董事（不含獨立董事）: 應持有股數, 本人實際持有股數, 法人代表人分戶集保股數,
    # 保留運用決定權信託股數, 不足股數.
    director_required: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_representative_custody: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    director_trust: Mapped[int | None] = mapped_column(Integer, nullable=True)
    director_shortfall: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 全體監察人, the same five.
    supervisor_required: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supervisor_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supervisor_representative_custody: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    supervisor_trust: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supervisor_shortfall: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 持股不足已通知其董監, as published.
    notified: Mapped[str | None] = mapped_column(String(20), nullable=True)
    consecutive_3m: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consecutive_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consecutive_over_year: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class StockFuturesDaily(Base):
    """One stock (or ETF) futures contract of one session (Issue #1333).

    TAIFEX ``futDataDown`` (期貨每日交易行情: a year file, or a month of the
    current year), the regular session only (``交易時段=一般``; the after-hours
    rows stay in the raw).  ``contract`` is the TAIFEX code as published
    (``CDF``; an adjusted contract like ``CD1`` is a row of its own); the
    underlying is ``taifex_contracts``' and ``instrument_id`` the instrument of
    that code on ``trade_date`` (NULL when it does not match).  ``near_month``
    is the earliest single-month contract listed that day (a spread or a weekly
    contract never is; on its last trading day the expiring month still is) and
    the prices are its row's; ``volume`` and ``open_interest`` add up the
    single-month and weekly rows of every month (``-`` adds nothing; NULL when
    no row has one).  A price ``-`` or 0 is NULL.  D's row may be used from D+1's
    open.  Only the research database is written; the production one has the
    empty table.
    """

    __tablename__ = "stock_futures_daily"
    __table_args__ = (
        UniqueConstraint(
            "trade_date", "contract", "source", name="uq_stock_futures_daily"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date)
    contract: Mapped[str] = mapped_column(String(10), index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    # 到期月份 of the near-month row, YYYYMM.
    near_month: Mapped[str] = mapped_column(String(10))
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    close: Mapped[float | None] = mapped_column(Float, nullable=True)
    settlement_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Contracts, all months together.
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    open_interest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class OptionDailySummary(Base):
    """One TAIFEX option product of one session, calls and puts summed (Issue #1333).

    TAIFEX ``optDataDown`` (選擇權每日交易行情), the regular session only: the
    volume and open interest of every strike and month (weekly ones too) of
    ``product`` (``TXO``, a stock option code like ``CDO``, or another index
    option), calls and puts apart.  ``-`` adds nothing; NULL when no row has one.
    The strikes stay in the raw (#1315 decision 7452077903 point 3).
    ``instrument_id`` is a stock or ETF option's underlying on ``trade_date``
    (``taifex_contracts``), NULL otherwise.  D's row may be used from D+1's open.
    Only the research database is written; the production one has the empty table.
    """

    __tablename__ = "option_daily_summary"
    __table_args__ = (
        UniqueConstraint(
            "trade_date", "product", "source", name="uq_option_daily_summary"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date)
    product: Mapped[str] = mapped_column(String(10), index=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    call_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    put_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    call_open_interest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    put_open_interest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class TaifexContract(Base):
    """A TAIFEX futures or option code and its underlying (Issue #1333).

    One row per ``kind`` (``futures``/``options``) and ``contract`` stored in
    ``stock_futures_daily`` or ``option_daily_summary``; ``first_date`` and
    ``last_date`` are the first and last session stored.  ``category`` is
    ``stock`` (a stock or ETF contract: its first two letters are the
    underlying's ``underlying_code``, shared by futures and options) or
    ``index`` (any other product).  ``basis`` says how ``symbol`` was found:
    ``ssf_list``/``sso_list`` (the TAIFEX OpenAPI lists of today),
    ``large_trader_name`` (the name of the same two letters in the 大額交易人
    files over the sessions of every code with those letters, matched to one
    instrument's name), ``index``, or
    ``unmatched``/``ambiguous`` (``symbol`` NULL; never guessed).
    ``instrument_id`` is ``symbol``'s instrument on ``last_date`` (the rows of
    the daily tables match theirs by date).  Rebuilt from the stored raw on
    every ``taifex-daily backfill``.  Only the research database is written.
    """

    __tablename__ = "taifex_contracts"
    __table_args__ = (UniqueConstraint("kind", "contract", name="uq_taifex_contracts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    contract: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(10))
    underlying_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # The name the basis gave (the list's StockName or the 大額交易人 name).
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    basis: Mapped[str] = mapped_column(String(30))
    first_date: Mapped[date] = mapped_column(Date)
    last_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    # The raw that gave ``symbol`` or ``name``; NULL for index/unmatched.
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class LargeTraderPosition(Base):
    """One 大額交易人 open-interest row of one session (Issue #1336).

    TAIFEX ``dlLargeTraderFutDown``/``dlLargeTraderOptDown`` (期貨／選擇權大額
    交易人未沖銷部位), read from the raw ``taifex-daily backfill`` stored (no
    request).  ``kind`` is ``futures`` or ``options``; ``call_put`` is ``call`` or
    ``put`` for an option and empty for a futures row.  ``product`` is the code as
    published: a stock's two letters (``CD``, shared by its futures and options)
    or an index product (``TX``, ``TXO``, ``XIF``); ``name`` is the published
    name (``寶來證期貨 -已下市`` too).  Only the all-months row (``expiry``
    ``999999``, ``expiry_kind`` ``all``) and the weekly row (``666666``, or one
    week ``YYYYMMWn`` before 2022-11-09; ``expiry_kind`` ``week``) are kept; the
    near-month rows stay in the raw (#1315 decision 7452077903 point 4).
    ``trader_type`` 0 is every large trader, 1 the specific institutions among
    them.  The five numbers are as published (``-`` is NULL); from 2008-12-17 a
    final settlement day's leaves out the expiring month.  ``instrument_id`` is a
    stock product's underlying on ``trade_date`` through ``taifex_contracts``
    (NULL for an index product or when it does not match).  D's row may be used
    from D+1's open.  Only the research database is written; the production one
    has the empty table.
    """

    __tablename__ = "large_trader_positions"
    __table_args__ = (
        UniqueConstraint(
            "trade_date",
            "kind",
            "product",
            "call_put",
            "expiry",
            "trader_type",
            "source",
            name="uq_large_trader_positions",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(10))
    product: Mapped[str] = mapped_column(String(10), index=True)
    name: Mapped[str] = mapped_column(String(120))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    call_put: Mapped[str] = mapped_column(String(4))
    expiry: Mapped[str] = mapped_column(String(10))
    expiry_kind: Mapped[str] = mapped_column(String(10))
    trader_type: Mapped[int] = mapped_column(Integer)
    top5_buy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top5_sell: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top10_buy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top10_sell: Mapped[int | None] = mapped_column(Integer, nullable=True)
    market_open_interest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class MarginRatioAdjustment(Base):
    """One adjustment of a security's margin ratio (Issue #1374).

    ``source`` ``twse_bfib9u``: one adjustment of TWSE ``BFIB9U``
    (調整融資融券成數股票資訊), a (code, reason, 起日) of a reason row with an
    起日; ``entry_key`` hashes the three (not the 恢復日, values, 編號 or name),
    so its listings in several quarters, several 編號 of one answer or two
    spellings of the name are this one row.  A 編號 is only the answer's count,
    a listing of the stock's state when one adjustment started or ended (a row
    per reason and a last ``累計：`` row).  ``reasons_json`` is the one reason;
    ``financing_cut``/``short_margin_raise`` (降低融資比率, 提高融券保證金成數, 成;
    NULL when blank) the values of that reason row on the earliest 編號 listing
    it (where it started), not the 累計 row; ``resume_date`` the 恢復日 the
    latest listing giving one published (quarter, then 編號), two different
    ones both kept in ``detail_json.resume_conflict``.  ``detail_json.seen``
    keeps every listing by quarter (編號, its two values, 恢復日, the 累計
    row's two).  A 編號 with no date at all (some of 2011) is a row of its own
    keyed by the code and its content, ``start_date`` NULL, its values the
    累計 row's and its rows in ``detail_json`` (``undated``).

    ``source`` ``tpex_margin_note``: one run of the same adjustment in the TPEx
    margin balance report's 備註 (``margin_lists.members_json``, 0 requests):
    the note of D tells D+1's state, so ``start_date`` is the list date after
    the first one showing it and ``resume_date`` the list date after the first
    one without it (NULL while it lasts or when that list is not stored).
    ``financing_cut`` is the note's digit (2011-01-14 on), ``short_margin_raise``
    its second digit (2014-04-18 on); a ``$`` note (2007-06-01..2011-01-13) has
    both NULL.  A note of no known layout is a run with ``readable`` False and
    nothing read but the note itself (``detail_json``).

    ``instrument_id`` is NULL when no instrument of the exchange has the code.
    The production database has the empty table; only the research one is
    written (``worker.margin_ratio``).
    """

    __tablename__ = "margin_ratio_adjustments"
    __table_args__ = (
        UniqueConstraint("source", "entry_key", name="uq_margin_ratio_adjustment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(10))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    resume_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    financing_cut: Mapped[int | None] = mapped_column(Integer, nullable=True)
    short_margin_raise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reasons_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    readable: Mapped[bool] = mapped_column(Boolean, default=True)
    entry_key: Mapped[str] = mapped_column(String(80))
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class InsiderTransferDeclaration(Base):
    """One insider's declaration before transferring shares (Issue #1133).

    MOPS ``t56sb21`` (內部人持股轉讓事前申報彙總表), one row of the answer each:
    no natural key (one person may file several methods a day), so the key is
    the raw and the row's place in it; a month asked again replaces the month
    (Issue #1176: one request a market and month).  A change (``change_note``)
    is a row of its own, the first one stays.
    ``role_raw`` is the 申報人身分 as written; ``insider_type``, ``relation``
    and ``via_trustee`` split it, NULL when it does not split.  The share counts
    of a row filed before 2003-05-01 whose share cells are all 0 or blank (the
    site's placeholder of 2002-08..2003-04) are NULL.  The names are the official
    public filing's; they stay in the research database (never in Git, a page,
    an Issue or a PR).  A signal day T uses only ``filed_date < T``.
    """

    __tablename__ = "insider_transfer_declarations"
    __table_args__ = (
        UniqueConstraint(
            "raw_payload_id", "row_no", name="uq_insider_transfer_declarations"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    filed_date: Mapped[date] = mapped_column(Date, index=True)
    role_raw: Mapped[str] = mapped_column(String(80))
    # director, supervisor, manager, major_holder, specific_person, with
    # ``subsidiary_`` before when 子公司; NULL when the role does not split.
    insider_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # self, spouse, minor_child, nominee (利用他人名義持有者), representative
    # (法人…代表人本人), representative_spouse, representative_minor_child,
    # representative_nominee.
    relation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # 1 when the role ends in 及由受託人持有者, else 0.
    via_trustee: Mapped[int] = mapped_column(Integer)
    person_name: Mapped[str] = mapped_column(String(200))
    transferee: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # 預定轉讓方式 and its 轉讓股數, as written (several, space separated).
    method_raw: Mapped[str] = mapped_column(String(200))
    method_shares_raw: Mapped[str | None] = mapped_column(String(200), nullable=True)
    intraday_max_shares: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 目前持有股數, 預定轉讓總股數, 預定轉讓後持股: 自有持股 and 保留運用決定權信託股數.
    held_own: Mapped[int | None] = mapped_column(Integer, nullable=True)
    held_trust: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_own: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_trust: Mapped[int | None] = mapped_column(Integer, nullable=True)
    after_own: Mapped[int | None] = mapped_column(Integer, nullable=True)
    after_trust: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 有效轉讓期間.
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    # 是否申報持股未完成轉讓: 是 is 1, blank NULL.
    unfinished_declared: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 異動情形 (本單為變更 107/06/28之申報, 已於107/10/30 申報變更); blank NULL.
    change_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    market: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    row_no: Mapped[int] = mapped_column(Integer)
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class IndexConstituentDaily(Base):
    """One code of an index's official constituent list of one session (Issue #1134).

    TPEx ``indexInfo/r50`` (富櫃50指數成分股資訊): the whole list of the day, not the
    changes; additions and removals are the difference of two adjacent sessions,
    computed by the research tools.  ``instrument_id`` is NULL when the research
    database has no TPEx instrument with a bar of that code that day.  No
    announcement date or reason is published.  Only the research database is
    written; the production one has the empty table.
    """

    __tablename__ = "index_constituents_daily"
    __table_args__ = (
        UniqueConstraint(
            "index_code",
            "trading_date",
            "symbol",
            name="uq_index_constituents_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # TPEX50.
    index_code: Mapped[str] = mapped_column(String(20))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    symbol: Mapped[str] = mapped_column(String(30))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    # The name as the source writes it that day (``精華``).
    name_in_source: Mapped[str] = mapped_column(String(80))
    source: Mapped[str] = mapped_column(String(40))
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class IndexConstituentChange(Base):
    """One addition, deletion or reserve of 臺灣50 or 臺灣中型100 (Issue #1149).

    As a Taiwan Index Plus technical notice (技術通知) writes it, a periodic review or
    an ad hoc change: no whole constituent list is published, only the changes.
    ``announced_date`` is the date in the text, ``site_file_date`` the one the site
    lists (a day later for some); the research tools use a notice from the session
    after the later of the two.  ``effective_date`` is as written (a holiday is kept;
    NULL when deferred).  ``instrument_id`` is NULL when the research database has
    no TWSE instrument with a bar of that code.  Only the research database is
    written; the production one has the empty table.
    """

    __tablename__ = "index_constituent_changes"
    __table_args__ = (
        UniqueConstraint(
            "index_code",
            "symbol",
            "action",
            "announced_date",
            "source_doc_id",
            name="uq_index_constituent_changes",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # TW50 / TWMC100.
    index_code: Mapped[str] = mapped_column(String(20))
    symbol: Mapped[str] = mapped_column(String(30))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    name_in_source: Mapped[str] = mapped_column(String(80))
    # add / delete / reserve.
    action: Mapped[str] = mapped_column(String(10))
    # periodic / ad_hoc.
    review_kind: Mapped[str] = mapped_column(String(10))
    announced_date: Mapped[date] = mapped_column(Date, index=True)
    site_file_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Not published: NULL.
    announced_time: Mapped[str | None] = mapped_column(String(8), nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    free_float_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    # The TechnicalNotices id of the file.
    source_doc_id: Mapped[str] = mapped_column(String(20), index=True)
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class CorporateDecision(Base):
    """One board decision on a dividend or a capital reduction (Issue #1273).

    One announcement of the stored MOPS ``t05st02`` lists a row
    (``source=mops_t05st02``): 發言日期, 發言時間, 序號 and 主旨 as listed, and
    the ``kind`` the subject rules of ``rule_version`` give (dividend,
    no_dividend, capital_reduction_cash, capital_reduction_loss,
    capital_reduction_other, treasury_cancel, rsa_cancel, amendment; a
    correction is a row of its own, the row it amends stays).
    ``market_kind_at_query`` is the market the list gave on the day of the query
    (a delisted company's old row says ``pub``), never the market of the
    announcement.  ``instrument_id`` is NULL when no instrument's bars hold the
    date (or the date is in a code_reuse range).  Only the research database is
    written (``worker.board_decisions``); the production one has the empty table.
    A signal day T uses only announcements made before T's close at the earliest
    (``announced_date`` < T).
    """

    __tablename__ = "corporate_decisions"
    __table_args__ = (
        UniqueConstraint(
            "symbol",
            "announced_date",
            "announced_time",
            "serial_number",
            name="uq_corporate_decisions",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    symbol: Mapped[str] = mapped_column(String(30))
    announced_date: Mapped[date] = mapped_column(Date, index=True)
    # HH:MM:SS, Taipei.
    announced_time: Mapped[str] = mapped_column(String(8))
    serial_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(Text)
    market_kind_at_query: Mapped[str] = mapped_column(String(10))
    query_date: Mapped[date] = mapped_column(Date, index=True)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    source: Mapped[str] = mapped_column(String(40))
    rule_version: Mapped[str] = mapped_column(String(40))


class ManagementChange(Base):
    """One officer of one material-information subject that names a change (#1324, #1355).

    The subject rules of ``rule_version`` (``worker.management_changes``;
    ``management_change_v2``, #1355) read the 主旨 of an ``events`` row
    (``source=mops_material_information``) and give one row an officer it
    names with a change word (總經理, 執行長, 財務主管, 會計主管, 發言人, 代理發言人,
    稽核主管, 研發主管, 董事長; 財會主管 and 財務及會計主管 are two rows, 財務主管
    and 會計主管).  ``title`` is the 主旨 as the event keeps it (without the
    same-day disambiguation suffix); ``change_hint`` is the subject's own
    辭任／辭職／請辭／解任／退休／新任／離職／卸任 words, NULL when it has none;
    ``amendment`` marks a subject with 補充, 更正 or 簡歷.  ``announced_date`` is the event's 發言日期 and ``announced_time`` its
    發言時間 (NULL when the event has none).  Only the research database is
    written; the production one has the empty table.  A signal day T uses only
    announcements made before T (``announced_date`` < T).
    """

    __tablename__ = "management_changes"
    __table_args__ = (
        UniqueConstraint("event_id", "role", name="uq_management_changes"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Looked up through uq_management_changes (event_id first).
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    announced_date: Mapped[date] = mapped_column(Date, index=True)
    # HH:MM:SS, Taipei.
    announced_time: Mapped[str | None] = mapped_column(String(8), nullable=True)
    role: Mapped[str] = mapped_column(String(20), index=True)
    change_hint: Mapped[str | None] = mapped_column(String(40), nullable=True)
    amendment: Mapped[bool] = mapped_column(Boolean)
    title: Mapped[str] = mapped_column(Text)
    rule_version: Mapped[str] = mapped_column(String(40))


class FundHolding(Base):
    """One holding of a domestic fund in SITCA's 基金投資明細 (Issue #1312).

    ``disclosure`` is ``top10_monthly`` (IN2629, each fund's top ten; ``rank``) or
    ``over1pct_quarterly`` (IN2630, each holding over 1% of the fund's net
    assets; ``rank`` NULL).  ``period`` is the month-end the data is of
    (``YYYY-MM``).  The source's strings are kept as written: the fund has no
    code, so a renamed fund is not followed across periods; ``line_no`` is the
    row's place under its fund.  ``amount`` is in NT$ (market value; no share
    count is published) and ``nav_pct`` the % of the fund's net assets.
    ``instrument_id`` is set for a Taiwan code whose instrument's bars hold the
    period's last day, else NULL (preferred shares, foreign codes).  A signal day
    T uses a period only when ``available_date`` < T (the close of M+1's last
    session, ``available_rule``); ``first_seen_at`` is when a run first saw the
    period on the site (UTC), the arrival for the daily's collect.  Written by
    ``worker.fund_holdings`` in both databases; no page or API reads it.
    """

    __tablename__ = "fund_holdings"
    __table_args__ = (
        UniqueConstraint(
            "period",
            "disclosure",
            "fund_type",
            "fund_name",
            "line_no",
            name="uq_fund_holdings",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[str] = mapped_column(String(7))
    disclosure: Mapped[str] = mapped_column(String(24))
    fund_type: Mapped[str] = mapped_column(String(10))
    fund_name: Mapped[str] = mapped_column(String(400))
    line_no: Mapped[int] = mapped_column(Integer)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asset_kind: Mapped[str] = mapped_column(String(60))
    security_code: Mapped[str] = mapped_column(String(60), index=True)
    security_name: Mapped[str] = mapped_column(String(200))
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True, index=True
    )
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    nav_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    available_rule: Mapped[str] = mapped_column(String(40))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    source: Mapped[str] = mapped_column(String(40))


class FundFlowMonthly(Base):
    """One share class of a domestic fund in SITCA's 基金資料彙總表 (Issue #1422).

    IN2201 明細（月）by type (``fund_type``, AA1 國內投資股票型): the class's
    month-end size, NAV, units and holders, and the month's subscriptions and
    redemptions.  ``period`` is the month (``YYYY-MM``); ``fund_id`` the source's
    統編 with its class letters, ``fund_base_id`` without them (the fund).  The
    source's values as written: a 0 is kept (an empty class), a blank is NULL;
    the ``_orig`` columns (the class's own currency) are NULL before 2013-12 (the
    source has none), the ``_twd`` ones in NT$.  ``share_class_note`` is the 類型
    column (2022-08 on), NULL before.  A signal day T uses a period only when
    ``available_date`` < T (``available_rule``, as ``fund_holdings``);
    ``first_seen_at`` is when a run first saw the period on the site (UTC).
    The production database has the empty table; only the research one is
    written (``worker.fund_flows``).
    """

    __tablename__ = "fund_flows_monthly"
    __table_args__ = (
        UniqueConstraint("period", "fund_id", name="uq_fund_flows_monthly"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[str] = mapped_column(String(7))
    fund_type: Mapped[str] = mapped_column(String(10))
    fund_id: Mapped[str] = mapped_column(String(20))
    fund_base_id: Mapped[str] = mapped_column(String(20), index=True)
    fund_name: Mapped[str] = mapped_column(String(400))
    share_class_note: Mapped[str | None] = mapped_column(String(60), nullable=True)
    currency: Mapped[str] = mapped_column(String(10))
    aum_twd: Mapped[float | None] = mapped_column(Float, nullable=True)
    aum_orig: Mapped[float | None] = mapped_column(Float, nullable=True)
    nav_twd: Mapped[float | None] = mapped_column(Float, nullable=True)
    nav_orig: Mapped[float | None] = mapped_column(Float, nullable=True)
    units: Mapped[float | None] = mapped_column(Float, nullable=True)
    holders_natural: Mapped[int | None] = mapped_column(Integer, nullable=True)
    holders_legal: Mapped[int | None] = mapped_column(Integer, nullable=True)
    holders_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subscription_twd: Mapped[float | None] = mapped_column(Float, nullable=True)
    subscription_orig: Mapped[float | None] = mapped_column(Float, nullable=True)
    redemption_twd: Mapped[float | None] = mapped_column(Float, nullable=True)
    redemption_orig: Mapped[float | None] = mapped_column(Float, nullable=True)
    available_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    available_rule: Mapped[str] = mapped_column(String(40))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    source: Mapped[str] = mapped_column(String(40))


class FundEvent(Base):
    """One event of a fund in SITCA's IN2104 (Issue #1422).

    基金成立、更名、改型、合併、被併、分割、被分、追加發行、移轉、清算、基金級別消滅
    of every company's funds, as written: ``fund_id`` the 統編 with its class
    letters, ``fund_base_id`` without them, ``event_date`` the 基準日, ``event``
    the 事件 (``基金清算``…), ``description`` the 說明 (a rename's old and new
    names are in it).  ``entry_key`` hashes the four, so one event is one row.
    The production database has the empty table; only the research one is
    written (``worker.fund_flows``).
    """

    __tablename__ = "fund_events"
    __table_args__ = (UniqueConstraint("source", "entry_key", name="uq_fund_events"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fund_id: Mapped[str] = mapped_column(String(20))
    fund_base_id: Mapped[str] = mapped_column(String(20), index=True)
    company_name: Mapped[str] = mapped_column(String(120))
    fund_name: Mapped[str] = mapped_column(String(400))
    event_date: Mapped[date] = mapped_column(Date, index=True)
    event: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    entry_key: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(40))
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )


class TechnicalFeature(Base):
    __tablename__ = "technical_features"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "trading_date", name="uq_technical_feature_day"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    features_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(2), default=dict)
    source: Mapped[str] = mapped_column(String(120), default="derived")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TechnicalIndicator(Base):
    """One row of scalar daily indicators per instrument, date and formula version.

    Formulas live in app.indicators; a null field has its reason in null_reasons.
    """

    __tablename__ = "technical_indicators"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "trading_date",
            "formula_version",
            name="uq_technical_indicator_day",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    formula_version: Mapped[str] = mapped_column(String(40))
    price_basis: Mapped[str] = mapped_column(String(40))
    bar_count: Mapped[int] = mapped_column(Integer)
    ma5: Mapped[float | None] = mapped_column(Float, nullable=True)
    ma10: Mapped[float | None] = mapped_column(Float, nullable=True)
    ma20: Mapped[float | None] = mapped_column(Float, nullable=True)
    ma60: Mapped[float | None] = mapped_column(Float, nullable=True)
    ma120: Mapped[float | None] = mapped_column(Float, nullable=True)
    macd_dif: Mapped[float | None] = mapped_column(Float, nullable=True)
    macd_signal: Mapped[float | None] = mapped_column(Float, nullable=True)
    macd_hist: Mapped[float | None] = mapped_column(Float, nullable=True)
    rsi6: Mapped[float | None] = mapped_column(Float, nullable=True)
    rsi12: Mapped[float | None] = mapped_column(Float, nullable=True)
    kd_k: Mapped[float | None] = mapped_column(Float, nullable=True)
    kd_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    boll_mid: Mapped[float | None] = mapped_column(Float, nullable=True)
    boll_upper: Mapped[float | None] = mapped_column(Float, nullable=True)
    boll_lower: Mapped[float | None] = mapped_column(Float, nullable=True)
    vol_ma5: Mapped[float | None] = mapped_column(Float, nullable=True)
    vol_ma20: Mapped[float | None] = mapped_column(Float, nullable=True)
    null_reasons: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(120), default="derived:market_bars")
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GroupDailyScore(Base):
    __tablename__ = "group_daily_scores"
    __table_args__ = (
        UniqueConstraint("group_id", "trading_date", name="uq_group_score_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("theme_groups.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    relative_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_5d: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    breadth: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_strength: Mapped[float | None] = mapped_column(Float, nullable=True)
    institutional_flow: Mapped[float | None] = mapped_column(Float, nullable=True)
    catalyst: Mapped[float | None] = mapped_column(Float, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eligible_members: Mapped[int] = mapped_column(Integer, default=0)
    data_quality: Mapped[str] = mapped_column(String(30), default="complete")
    details_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(1), default=dict)


class GroupDailyScoreArchive(Base):
    """A ``group_daily_scores`` row as it was before a newer hot_group version overwrote it.

    The score table keeps one row per (group, date), so the old version's
    result is copied here verbatim in the same transaction; it is never read
    by the API.  ``hot_group_version`` is the version that wrote the copy.
    """

    __tablename__ = "group_daily_score_archive"
    __table_args__ = (
        UniqueConstraint(
            "group_id",
            "trading_date",
            "hot_group_version",
            name="uq_group_score_archive_day_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    score_id: Mapped[int] = mapped_column(Integer, index=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("theme_groups.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    relative_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_5d: Mapped[float | None] = mapped_column(Float, nullable=True)
    relative_return_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    breadth: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_strength: Mapped[float | None] = mapped_column(Float, nullable=True)
    institutional_flow: Mapped[float | None] = mapped_column(Float, nullable=True)
    catalyst: Mapped[float | None] = mapped_column(Float, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eligible_members: Mapped[int] = mapped_column(Integer)
    data_quality: Mapped[str] = mapped_column(String(30))
    details_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(1))
    hot_group_version: Mapped[str] = mapped_column(String(30))
    archive_reason: Mapped[str] = mapped_column(String(80))
    archived_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"
    # A formula sub-version keeps ``version`` unchanged (docs/spec/README.md 策略版本識別), so it is part
    # of the identity: signals written before a formula change keep pointing at
    # their untouched row and snapshot.  ``unclassified/<reason>`` rows are never
    # reused by the worker; the default marks a row nobody classified.
    __table_args__ = (
        UniqueConstraint(
            "name", "version", "formula_version", name="uq_strategy_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    version: Mapped[str] = mapped_column(String(30))
    formula_version: Mapped[str] = mapped_column(
        String(80), server_default="unclassified/unspecified"
    )
    kind: Mapped[str] = mapped_column(String(30))
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    canonical_config_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Signal(Base):
    __tablename__ = "signals"
    # One instrument-day's rows: the pages read a superseded strategy's signal
    # only when that day has no registered one (app.signal_versions, #392).
    __table_args__ = (
        Index("ix_signals_instrument_date", "instrument_id", "signal_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    signal_date: Mapped[date] = mapped_column(Date, index=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    strategy_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategy_versions.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(40), default="observation", index=True)
    entry_type: Mapped[str] = mapped_column(String(30), default="conditional")
    reference_entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    pullback_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    pullback_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    breakout_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalid_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_2: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_cutoff: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_report: Mapped[str | None] = mapped_column(String(500), nullable=True)
    earliest_execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_quality: Mapped[str] = mapped_column(
        String(30), default="complete", server_default="complete"
    )
    rule_evidence_json: Mapped[dict[str, Any]] = mapped_column(
        PackedJSON(2), default=dict
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SignalEvaluation(Base):
    __tablename__ = "signal_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "signal_id", "session_date", name="uq_signal_evaluation_session"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signals.id"))
    session_date: Mapped[date] = mapped_column(Date, index=True)
    session_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ohlc_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    volume_ratio_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    pullback_price_trigger: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    breakout_price_trigger: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    target_price_trigger: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    invalid_price_trigger: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    institutional_confirmation: Mapped[str | None] = mapped_column(Text, nullable=True)
    leverage_confirmation: Mapped[str | None] = mapped_column(Text, nullable=True)
    subgroup_confirmation: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_confirmation: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="未觸發")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(500), nullable=True)
    data_time: Mapped[str | None] = mapped_column(String(80), nullable=True)
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    adjusted_ohlc_json: Mapped[dict[str, Any] | None] = mapped_column(
        PackedJSON(2), nullable=True
    )
    corporate_action_applied: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True
    )
    suspended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    comparable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    trigger_order: Mapped[str | None] = mapped_column(String(40), nullable=True)
    data_quality: Mapped[str] = mapped_column(
        String(30), default="complete", server_default="complete"
    )


class SignalSettlement(Base):
    __tablename__ = "signal_settlements"
    __table_args__ = (
        UniqueConstraint("signal_id", "horizon", name="uq_signal_settlement_horizon"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signals.id"))
    horizon: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    settlement_date: Mapped[date] = mapped_column(Date, index=True)
    final_status: Mapped[str | None] = mapped_column(String(80), nullable=True)
    first_trigger: Mapped[str | None] = mapped_column(String(120), nullable=True)
    return_or_risk: Mapped[float | None] = mapped_column(Float, nullable=True)
    incomparable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(500), nullable=True)
    data_time: Mapped[str | None] = mapped_column(String(80), nullable=True)
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    comparable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    data_quality: Mapped[str] = mapped_column(
        String(30), default="complete", server_default="complete"
    )
    # The app.tracking rule version the result was computed with (0023, #444);
    # rows from before 0023 are tracking_v1.  The worker always writes it.
    tracking_rules: Mapped[str] = mapped_column(
        String(20), server_default="tracking_v1"
    )


class PortfolioPosition(Base):
    __tablename__ = "portfolio_positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id"), unique=True
    )
    shares: Mapped[float] = mapped_column(Float, default=0)
    shares_integer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    average_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UserSetting(Base):
    """One setting of the user (#1508): ``key`` from app.api's whitelist, its value
    as JSON.  Only ``per_trade_risk`` (每筆風險額度, a positive whole number of
    yuan) so far; not portfolio_positions.risk_budget, a held position's own."""

    __tablename__ = "user_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    # metadata_json is stored before updated_at and is large, so an unindexed
    # ORDER BY updated_at walks every run's metadata (0024, #462): the latest
    # official run (app.decision.latest_official_run) and the run list order.
    __table_args__ = (
        Index("ix_ingestion_runs_latest", "run_type", "source", "status", "updated_at"),
        Index("ix_ingestion_runs_updated_at", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_type: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(120))
    run_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(30), default="running")
    records: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_key: Mapped[str | None] = mapped_column(
        String(180), nullable=True, unique=True, index=True
    )
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Jobs build this up while they run and assign it again; every assignment is
    # written (#1752). A change in place without assigning it is still not seen.
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        PackedJSON(1, always_write=True), default=dict
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class RawPayload(Base):
    __tablename__ = "raw_payloads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(120))
    endpoint: Mapped[str] = mapped_column(String(500))
    payload_path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CorporateAction(Base):
    __tablename__ = "corporate_actions"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "action_date",
            "action_type",
            name="uq_corporate_action_day_type",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    action_date: Mapped[date] = mapped_column(Date, index=True)
    action_type: Mapped[str] = mapped_column(String(40))
    cash_dividend: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock_dividend_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    split_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    reference_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(120), default="unknown")
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FundamentalSnapshot(Base):
    __tablename__ = "fundamental_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "period_end", "fiscal_period", name="uq_fundamental_period"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_end: Mapped[date] = mapped_column(Date, index=True)
    fiscal_period: Mapped[str] = mapped_column(String(30), default="unknown")
    announcement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    revenue: Mapped[float | None] = mapped_column(Float, nullable=True)
    eps: Mapped[float | None] = mapped_column(Float, nullable=True)
    roe: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(2), default=dict)
    source: Mapped[str] = mapped_column(String(120), default="unknown")
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class QuarterlyStatement(Base):
    """One company's balance sheet and cash flow items of one quarter (Issue #1083).

    Read from the MOPS quarterly XBRL archive (``source=mops_tifrs_zip``) by
    ``worker.quarterly_statements``.  Amounts are thousand NTD, as
    ``fundamental_snapshots.revenue``.  The balance sheet items are the quarter-end
    values; ``*_ytd`` are year to date as filed (capital expenditure is negative,
    an outflow), a single quarter is the research tools' difference.  A value the
    company did not file, or one its report format has no line for, is NULL, never
    0; ``data_json.not_applicable`` names the latter (a bank's, a holding's and an
    insurer's current investments and debts, #1140).  Revenue and EPS stay in
    ``fundamental_snapshots``.  ``announcement_date`` is the statutory deadline as
    for the archive's EPS.

    The production database gets the latest quarter's headline lines every day
    from the OpenAPI summaries (``worker.quarterly_statements_collect``,
    ``source=twse_t187ap06_07``/``tpex_t187ap06_07``, ``announcement_date`` the
    first-seen release date) and, from the statements job
    (``worker.quarterly_statements_season``, Issue #1643), the cash flow columns
    with ``data_json.cash_flow`` and the late filers' rows
    (``source=mops_t164sb03_04``, ``announcement_date`` the day first read).  Its
    other detail columns stay NULL, named in ``data_json.not_read``.
    """

    __tablename__ = "quarterly_statements"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_end",
            "fiscal_period",
            name="uq_quarterly_statements_period",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_end: Mapped[date] = mapped_column(Date, index=True)
    fiscal_period: Mapped[str] = mapped_column(String(10))
    announcement_date: Mapped[date] = mapped_column(Date)
    total_assets: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_liabilities: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Equity attributable to owners of the parent; an individual report's Equity.
    equity_parent: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_assets: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_liabilities: Mapped[float | None] = mapped_column(Float, nullable=True)
    cash: Mapped[float | None] = mapped_column(Float, nullable=True)
    receivables: Mapped[float | None] = mapped_column(Float, nullable=True)
    inventories: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Ordinary shares, for per-share figures.
    share_capital_common: Mapped[float | None] = mapped_column(Float, nullable=True)
    # All share capital (the summary page t163sb05's 股本).
    share_capital_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    cfo_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    capex_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_profit_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    operating_income_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 0050 (#1140): current investments, one line each (IFRS 9 three, IAS 39 four),
    # a reference line, the interest-bearing debt, leases and the net income.
    st_inv_fvtpl: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_fvoci: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_amortised: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_afs: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_htm: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_no_active_market: Mapped[float | None] = mapped_column(Float, nullable=True)
    st_inv_at_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Time deposits over three months before 2018, restricted deposits: no sum.
    other_current_financial_assets: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    short_term_borrowings: Mapped[float | None] = mapped_column(Float, nullable=True)
    short_term_bills_payable: Mapped[float | None] = mapped_column(Float, nullable=True)
    long_term_current_portion: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    bonds_payable_noncurrent: Mapped[float | None] = mapped_column(Float, nullable=True)
    long_term_borrowings: Mapped[float | None] = mapped_column(Float, nullable=True)
    lease_liabilities_current: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    lease_liabilities_noncurrent: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    # With non-controlling interests; the parent's is an individual report's ProfitLoss.
    net_income_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_income_parent_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 0056 (#1257): operating expenses by function (2018 on with IFRS 9's impairment),
    # their total, and the cash flow statement's depreciation and amortisation.
    rd_expense_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    selling_expense_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    admin_expense_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    ecl_operating_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    operating_expense_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    depreciation_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    amortisation_ytd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 0066 (#1381): working capital lines at the quarter end (no current line for a
    # bank, holding or insurer).
    current_tax_liabilities: Mapped[float | None] = mapped_column(Float, nullable=True)
    accounts_payable: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes_payable: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes_receivable: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 0073 (#1456): customer advances at the quarter end, kept apart: the contract
    # liabilities (2018 on) and the advance receipts (AdvanceReceipts to 2017 and
    # for an insurer, CurrentAdvances from 2018; none for a bank or holding).
    contract_liabilities_current: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    contract_liabilities_noncurrent: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    advance_receipts: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 0074 (#1463): real estate holdings at the quarter end, the totals of the
    # balance sheet: property, plant and equipment, and investment property.
    ppe: Mapped[float | None] = mapped_column(Float, nullable=True)
    investment_property: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    data_as_of: Mapped[date] = mapped_column(Date)
    collected_at: Mapped[datetime] = mapped_column(DateTime)
    data_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(2), default=dict)


class _XbrlNoteRow:
    """The columns every row of the three XBRL note tables has (Issue #1466).

    One company's quarter, read from the MOPS quarterly archive
    (``source=mops_tifrs_zip``, ``raw_payload_id`` the zip) by ``worker.xbrl_notes``;
    ``report_kind`` (``cr``, ``ir``, ``er``) and ``industry_code`` (``ci``, ``bd``,
    ``basi``, ``fh``, ``ins``, ``mim``) name the member read.  ``announcement_date``
    is the first session after the day the quarter's Chinese statements were
    uploaded (``announcement_basis`` ``filing_upload``, ``financial_report_filings``)
    or after the statutory deadline (``statutory_deadline``).  Only the research
    database is written; the production one has the empty tables.
    """

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_end: Mapped[date] = mapped_column(Date, index=True)
    fiscal_period: Mapped[str] = mapped_column(String(10))
    announcement_date: Mapped[date] = mapped_column(Date)
    announcement_basis: Mapped[str] = mapped_column(String(20))
    report_kind: Mapped[str] = mapped_column(String(4))
    industry_code: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(40))
    # raw_payload_id (the zip) is declared in each table: the raw-file audit test
    # counts one raw_payloads foreign key in this file per referencing column.
    data_as_of: Mapped[date] = mapped_column(Date)
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class XbrlInvestee(_XbrlNoteRow, Base):
    """One investee of a company's investee table (Issue #1466).

    ``table_kind`` ``general`` is ``NamesLocationsAndRelatedInformationOfInvestees…``
    (every format), ``bank`` the banks' and holdings' ``InformationOnInvesteeCompanies``
    (no original investment, shares nor investee income); ``row_order`` its place in
    the instance, from 1.  ``location_code`` and ``location_name`` are as filed;
    ``location_tax_haven`` comes from ``worker/xbrl_location_codes.json``, NULL for a
    code the file lacks.  Amounts thousand NTD; ``ownership`` the filed ratio (1.0
    is 100%); ``shares`` as filed.  A cell not filed is NULL, never 0.
    """

    __tablename__ = "xbrl_investees"
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_end",
            "fiscal_period",
            "table_kind",
            "row_order",
            name="uq_xbrl_investees",
        ),
    )

    table_kind: Mapped[str] = mapped_column(String(10))
    row_order: Mapped[int] = mapped_column(Integer)
    investor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    investee_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    location_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location_tax_haven: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    main_business: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_investment_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_investment_begin: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    shares: Mapped[float | None] = mapped_column(Float, nullable=True)
    ownership: Mapped[float | None] = mapped_column(Float, nullable=True)
    book_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    investee_net_income: Mapped[float | None] = mapped_column(Float, nullable=True)
    investment_income: Mapped[float | None] = mapped_column(Float, nullable=True)


class XbrlMainlandInvestee(_XbrlNoteRow, Base):
    """A row of a company's mainland China investment notes (Issue #1466).

    ``row_kind`` (decision 7596071899): ``investee`` one mainland investee of
    ``InformationOfInvestmentInMainlandChina`` (name, business, paid-in capital,
    method, the accumulated outflow at the start and end, the period's outflow and
    inflow, the investee's income, ownership, recognised income, book value and the
    repatriated earnings); ``limit`` one Taiwan investor company of
    ``LimitOnInvestmentInMainlandChina`` (``name``, and the ``limit_*`` amounts);
    ``guarantee`` one endorsement or guarantee to a company in mainland China
    (``investor_name`` the guarantor, ``name`` the guaranteed company,
    ``guarantee_*``).  A column another kind fills is NULL.  ``row_order`` counts
    within the kind, from 1.  Amounts thousand NTD, ``ownership`` the filed ratio.
    """

    __tablename__ = "xbrl_mainland_investees"
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_end",
            "fiscal_period",
            "row_kind",
            "row_order",
            name="uq_xbrl_mainland_investees",
        ),
    )

    row_kind: Mapped[str] = mapped_column(String(10))
    row_order: Mapped[int] = mapped_column(Integer)
    investor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    main_business: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_in_capital: Mapped[float | None] = mapped_column(Float, nullable=True)
    investment_method: Mapped[str | None] = mapped_column(Text, nullable=True)
    outflow_begin: Mapped[float | None] = mapped_column(Float, nullable=True)
    outflow: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow: Mapped[float | None] = mapped_column(Float, nullable=True)
    outflow_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    investee_net_income: Mapped[float | None] = mapped_column(Float, nullable=True)
    ownership: Mapped[float | None] = mapped_column(Float, nullable=True)
    investment_income: Mapped[float | None] = mapped_column(Float, nullable=True)
    book_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    repatriated_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_accumulated: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_authorized: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_upper: Mapped[float | None] = mapped_column(Float, nullable=True)
    guarantee_balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    guarantee_used: Mapped[float | None] = mapped_column(Float, nullable=True)


class XbrlTextBlock(_XbrlNoteRow, Base):
    """The fingerprint of one text block of a company's quarter (Issue #1466).

    Every company read has one row for each of ``worker.xbrl_notes.TEXT_ELEMENTS``:
    ``present`` false when the block is not there (or blank); no row at all when the
    company was not read.  ``sha256`` is of the block's pieces, each with whitespace
    runs as one space, joined by a newline; ``chars`` their characters; ``pieces``
    how many facts were joined.  The text itself stays in the archive.
    """

    __tablename__ = "xbrl_text_blocks"
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_end",
            "fiscal_period",
            "element",
            name="uq_xbrl_text_blocks",
        ),
    )

    element: Mapped[str] = mapped_column(String(120))
    present: Mapped[bool] = mapped_column(Boolean)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pieces: Mapped[int] = mapped_column(Integer)


class FinancialReportFiling(Base):
    """One file of a quarterly report on the TWSE e-book page (Issue #1100).

    ``t57sb01`` lists every file a company uploaded for a year's quarters: the
    consolidated, individual and English versions and re-uploads after a
    correction, one row each.  ``uploaded_at`` is the page's 上傳日期 in Taipei
    time.  ``worker.report_filings.filing_date`` is the rule for the quarter's
    actual filing day.  Only the research database is written
    (``worker.report_filings``); the production one has the empty table.
    """

    __tablename__ = "financial_report_filings"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "file_name", name="uq_financial_report_filings"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    period_end: Mapped[date] = mapped_column(Date, index=True)
    # Q1..Q4, as fundamental_snapshots.
    fiscal_period: Mapped[str] = mapped_column(String(30))
    # 資料細節說明 as printed: IFRSs合併財報, IFRSs個體財報, IFRSs英文版-合併財報, ...
    report_kind: Mapped[str] = mapped_column(String(120))
    # 上傳日期, Taipei, naive.
    uploaded_at: Mapped[datetime] = mapped_column(DateTime)
    file_name: Mapped[str] = mapped_column(String(120))
    file_size: Mapped[int] = mapped_column(Integer)
    # 財務報告更(補)正: 「無」, or the 詳細資料 link (t56sb31_q1) of the company's
    # latest correction; the page shows no earlier one.
    correction: Mapped[str] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(40))
    # The Taipei day the page was fetched: the correction cell is as of then.
    data_as_of: Mapped[date] = mapped_column(Date)
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime)


class MonthlyRevenue(Base):
    """One company's revenue for one month (Issue #530).

    Amounts are NT$ thousands as the source reports them; ``yoy`` is the
    source's 去年同月增減(%) (the snapshot's full precision, the MOPS page's two
    truncated decimals), never recomputed.  ``revenue_month`` is the month's
    first day.  ``announcement_date`` is the availability date: the snapshot's
    first 出表日期, or the statutory deadline (the 10th of the next month,
    rolled to a session) of a backfilled month; ``data_json.announcement_basis``
    names which.  collect writes the snapshot month, ``worker.monthly_revenue``
    the backfill.  No signal strategy or score reads it; the X4 list does
    (``app.x4_list``, #1016).
    """

    __tablename__ = "monthly_revenues"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id", "revenue_month", name="uq_monthly_revenue_month"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    revenue_month: Mapped[date] = mapped_column(Date, index=True)
    revenue: Mapped[float | None] = mapped_column(Float, nullable=True)
    prior_year_revenue: Mapped[float | None] = mapped_column(Float, nullable=True)
    yoy: Mapped[float | None] = mapped_column(Float, nullable=True)
    cumulative_revenue: Mapped[float | None] = mapped_column(Float, nullable=True)
    announcement_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(40))
    raw_payload_id: Mapped[int] = mapped_column(
        ForeignKey("raw_payloads.id"), index=True
    )
    data_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(2), default=dict)
    data_as_of: Mapped[str] = mapped_column(String(40))
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "event_date",
            "event_type",
            "title",
            name="uq_event_identity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id"), nullable=True
    )
    event_date: Mapped[date] = mapped_column(Date, index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Not always_write (#1752): an event stored again unchanged must not move updated_at.
    details_json: Mapped[dict[str, Any]] = mapped_column(PackedJSON(2), default=dict)
    source: Mapped[str] = mapped_column(String(120), default="unknown")
    endpoint: Mapped[str | None] = mapped_column(String(500), nullable=True)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    data_as_of: Mapped[str | None] = mapped_column(String(80), nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # Moves on every ORM write that changes the row, so the news projection's
    # fingerprint sees a corrected event whose collected_at did not move (#476).
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, default=utcnow, onupdate=utcnow
    )


class NewsProjectionState(Base):
    """The fingerprint the official-event news projection last ran against (#476).

    One row (``key`` = ``official_events``).  ``app.news.project_news`` writes
    it after a full projection; the news GETs compare its cheap parts and
    project again only when they differ or an Event was corrected since (the
    dashboard and home GETs never project, #1665).
    """

    __tablename__ = "news_projection_state"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    basis_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    projected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


NEWS_PROJECTION_STATE_KEY = "official_events"
# A fingerprint no digest equals: a stored Event was corrected since.
NEWS_PROJECTION_STALE = "stale"


# Here and not in app.news: whoever can write an Event has imported this module,
# so no writer can leave the mark out (#1869).
def _mark_news_projection_stale(connection: Connection) -> None:
    connection.execute(
        update(NewsProjectionState)
        .where(NewsProjectionState.key == NEWS_PROJECTION_STATE_KEY)
        .values(fingerprint=NEWS_PROJECTION_STALE)
    )


@event.listens_for(Session, "after_flush")
def _events_corrected(session: Session, _context: Any) -> None:
    """An ORM correction marks the news projection stale in its own transaction.

    Once a flush, however many Events it corrected.
    """

    events = (row for row in session.dirty if isinstance(row, Event))
    if any(session.is_modified(row) for row in events):
        _mark_news_projection_stale(session.connection())


@event.listens_for(Session, "do_orm_execute")
def _events_corrected_by_statement(state: ORMExecuteState) -> None:
    """So does a session's ``update(Event)`` statement."""

    if state.is_update and state.statement.table.name == Event.__tablename__:
        _mark_news_projection_stale(state.session.connection())


class NewsItem(Base):
    """Auditable product news: official-event projections and feed items.

    Official events are projected by app.news; registered media and overseas
    official feeds are written by worker.news_batch (title, summary, time and
    item link only, never article bodies).  ``symbols_json`` and
    ``theme_ids_json`` are compact read-side relations; the originating Event
    or raw payload remains linked for auditability.
    """

    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint("canonical_key", name="uq_news_canonical_key"),
        Index("ix_news_collected_id", "collected_at", "id"),
        Index("ix_news_published", "published_at"),
        Index("ix_news_display_id", "display_time", "id"),
        Index("ix_news_category", "category"),
        Index("ix_news_source_kind", "source_kind"),
        Index("ix_news_event", "event_id"),
        # The theme filter's items without an event; app.news_theme_filter carries
        # the same two terms, else SQLite does not use it (#1869).
        Index(
            "ix_news_feed_themes",
            "event_id",
            "theme_ids_json",
            sqlite_where=text("event_id IS NULL AND theme_ids_json != '[]'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    canonical_key: Mapped[str] = mapped_column(String(300), nullable=False)
    dedupe_cluster_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    category: Mapped[str] = mapped_column(
        String(30), default="taiwan", server_default="taiwan"
    )
    source_kind: Mapped[str] = mapped_column(
        String(40), default="official_disclosure", server_default="official_disclosure"
    )
    source_name: Mapped[str] = mapped_column(String(120))
    source_url: Mapped[str | None] = mapped_column(String(800), nullable=True)
    source_url_kind: Mapped[str] = mapped_column(
        String(20), default="none", server_default="none"
    )
    source_item_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str] = mapped_column(
        String(20), default="zh-Hant", server_default="zh-Hant"
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    event_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # ``event_date`` is deliberately separate from an event timestamp.  A
    # source that only publishes a date must not be presented as if it supplied
    # an exact publication time.
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    time_basis: Mapped[str] = mapped_column(
        String(20), default="unverified", server_default="unverified"
    )
    time_precision: Mapped[str] = mapped_column(
        String(20), default="none", server_default="none"
    )
    time_consistency: Mapped[str] = mapped_column(
        String(20), default="verified", server_default="verified", index=True
    )
    display_time: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    symbols_json: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )
    theme_ids_json: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )
    impact_scope: Mapped[str] = mapped_column(
        String(30), default="instrument", server_default="instrument"
    )
    impact_direction: Mapped[str] = mapped_column(
        String(30), default="unknown", server_default="unknown"
    )
    impact_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    impact_method: Mapped[str] = mapped_column(
        String(120), default="default_unknown", server_default="default_unknown"
    )
    confidence: Mapped[str] = mapped_column(
        String(20), default="unknown", server_default="unknown"
    )
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True, index=True
    )
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), default="active", server_default="active", index=True
    )
    supersedes_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_items.id"), nullable=True
    )


class NewsListEntry(Base):
    """One kept item of a stored news list, in the list's order (``app.news_list``, #1978)."""

    __tablename__ = "news_list_entries"
    __table_args__ = {"sqlite_with_rowid": False}

    scope: Mapped[str] = mapped_column(String(80), primary_key=True)
    # The key of app.news_theme_filter._sort_columns; the time as SQLite stores it.
    sort_time: Mapped[str] = mapped_column(String(26), primary_key=True)
    sort_basis: Mapped[int] = mapped_column(Integer, primary_key=True)
    sort_precision: Mapped[int] = mapped_column(Integer, primary_key=True)
    canonical_key: Mapped[str] = mapped_column(String(300), primary_key=True)
    # No foreign key: the rows are derived, and are old until the next update.
    news_id: Mapped[int] = mapped_column(Integer, primary_key=True)


class NewsListTotal(Base):
    """How many items a stored news list keeps (#1978)."""

    __tablename__ = "news_list_totals"
    __table_args__ = {"sqlite_with_rowid": False}

    scope: Mapped[str] = mapped_column(String(80), primary_key=True)
    total: Mapped[int] = mapped_column(Integer)


class NewsItemSymbol(Base):
    """A code of an item's ``symbols_json``, with what the news of a stock is listed by (#1978).

    Everything the filter, the deduplication and the order read, next to each other for one
    code: 5,509 rows of ``news_items`` for one stock were 79 MB to read, all over the file.
    """

    __tablename__ = "news_item_symbols"
    __table_args__ = {"sqlite_with_rowid": False}

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    news_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 1 for an active item without conflicting times: only those are listed.
    listed: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(30))
    source_kind: Mapped[str] = mapped_column(String(40))
    canonical_key: Mapped[str] = mapped_column(String(300))
    dedupe_cluster_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The times as SQLite stores them.
    display_time: Mapped[str | None] = mapped_column(String(26), nullable=True)
    sort_time: Mapped[str] = mapped_column(String(26))
    sort_basis: Mapped[int] = mapped_column(Integer)
    sort_precision: Mapped[int] = mapped_column(Integer)


class NewsListState(Base):
    """One row: whether the stored news lists are current (``app.news_list``, #1978)."""

    __tablename__ = "news_list_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Raised by NEWS_LIST_MARKS with every write that can change a list.
    version: Mapped[int] = mapped_column(Integer)
    # The version the lists were made from; current when the two are equal.
    built_version: Mapped[int] = mapped_column(Integer)
    # The app.news_list.NEWS_LIST_RULES they were made by; any other is old as well.
    rules: Mapped[int] = mapped_column(Integer)
    # How often they were stored: tells one update of another one's.
    builds: Mapped[int] = mapped_column(Integer)


# Every column app.news_list reads of an item: one it starts to read must be added here
# (backend/tests/test_news_list.py).  The summary, the impact and the other columns are
# not here, so that writing them leaves the lists current.
NEWS_LIST_COLUMNS = (
    "id",
    "canonical_key",
    "dedupe_cluster_id",
    "content_hash",
    "category",
    "source_kind",
    "status",
    "time_consistency",
    "symbols_json",
    "display_time",
    "time_basis",
    "time_precision",
    "published_at",
    "event_at",
    "event_date",
    "event_id",
    "collected_at",
)


def _news_list_mark(name: str, when: str, columns: tuple[str, ...] = ()) -> str:
    changed = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
    return (
        f"CREATE TRIGGER IF NOT EXISTS news_list_mark_{name} AFTER {when}"
        + (f" WHEN {changed}" if changed else "")
        + " BEGIN UPDATE news_list_state SET version = version + 1 WHERE id = 1; END"
    )


# On create_all and in migration 0090 alike.  In the database, so that no way of writing
# goes round them, and in the writer's transaction.  An item without a time of its own is
# listed at its event's date.
NEWS_LIST_MARKS = (
    _news_list_mark("insert", "INSERT ON news_items"),
    _news_list_mark("delete", "DELETE ON news_items"),
    _news_list_mark(
        "update",
        f"UPDATE OF {', '.join(NEWS_LIST_COLUMNS)} ON news_items",
        NEWS_LIST_COLUMNS,
    ),
    _news_list_mark("event_date", "UPDATE OF event_date ON events", ("event_date",)),
    _news_list_mark("event_delete", "DELETE ON events"),
)
NEWS_LIST_FIRST_STATE = (
    "INSERT OR IGNORE INTO news_list_state (id, version, built_version, rules, builds)"
    " VALUES (1, 1, 0, 0, 0)"
)


@event.listens_for(Base.metadata, "after_create")
def _news_list_marks(_metadata: Any, connection: Connection, **_kw: Any) -> None:
    """After every table, as the triggers name three; none for a part of the schema."""

    if connection.dialect.name != "sqlite":
        return
    found = inspect(connection)
    if not {"news_items", "events", "news_list_state"} <= set(found.get_table_names()):
        return
    # An old news_items that a later migration step completes gets them in 0090.
    columns = {column["name"] for column in found.get_columns("news_items")}
    if columns >= set(NEWS_LIST_COLUMNS):
        for statement in (NEWS_LIST_FIRST_STATE, *NEWS_LIST_MARKS):
            connection.exec_driver_sql(statement)


class DataQuality(Base):
    __tablename__ = "data_quality"
    __table_args__ = (
        UniqueConstraint(
            "entity_type", "entity_key", "as_of_date", name="uq_data_quality_entity_day"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_key: Mapped[str] = mapped_column(String(160), index=True)
    as_of_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(30), default="complete")
    missing_fields_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    checks_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ScheduleRun(Base):
    """One invocation of a scheduled job such as ``worker.cli daily``.

    Every invocation writes a row, including reruns that find the target date
    already complete; data idempotency is owned by the steps themselves.
    """

    __tablename__ = "schedule_runs"
    __table_args__ = (Index("ix_schedule_run_job_date", "job", "target_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(40), default="daily")
    target_date: Mapped[date] = mapped_column(Date, index=True)
    trigger: Mapped[str] = mapped_column(String(30), default="manual")
    status: Mapped[str] = mapped_column(String(30), default="running", index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    records: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # The process that owns a running row, so a later trigger on the same
    # host can tell a live run from one whose process was killed.
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ScheduleRunStep(Base):
    __tablename__ = "schedule_run_steps"
    __table_args__ = (
        UniqueConstraint("schedule_run_id", "step", name="uq_schedule_run_step"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_run_id: Mapped[int] = mapped_column(ForeignKey("schedule_runs.id"))
    step: Mapped[str] = mapped_column(String(40))
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(30), default="running")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    records: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class NewsLlmResult(Base):
    """LLM inference for one news item under one prompt version (worker.news_llm).

    Kept apart from NewsItem so rule relations (``symbols_json``) and the
    source summary are never overwritten; a new prompt version adds rows and
    older rows stay.  ``llm_status`` is ``done``, ``pending`` (retried later),
    ``skipped_stale`` (too old, not sent) or ``rejected`` (failed the summary
    check, or left out or wrong in MAX_ITEM_ATTEMPTS answers; not sent again).
    """

    __tablename__ = "news_llm_results"
    __table_args__ = (
        UniqueConstraint(
            "news_item_id", "prompt_version", name="uq_news_llm_item_prompt"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    news_item_id: Mapped[int] = mapped_column(ForeignKey("news_items.id"))
    prompt_version: Mapped[str] = mapped_column(String(40))
    llm_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    llm_input_hash: Mapped[str] = mapped_column(String(64))
    llm_run_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    llm_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    llm_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_symbol_candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list
    )
    ai_theme_candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list
    )
    ai_impact_direction: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ai_impact_scope: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ai_impact_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_unsupported: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True
    )


class CandidateRun(Base):
    """One computed daily candidate list per trading date and score version.

    A day with zero candidates still has a row so the reason is queryable.
    Rows are written once; a rerun of the same date and version reuses them.
    """

    __tablename__ = "candidate_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "score_version", name="uq_candidate_run_day_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    score_version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="success")
    evaluated_signals: Mapped[int] = mapped_column(Integer, default=0)
    pool_count: Mapped[int] = mapped_column(Integer, default=0)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    zero_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    exclusions_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DailyCandidate(Base):
    """A ranked candidate of one candidate run (docs/spec/candidate_score.md candidate_score_v1)."""

    __tablename__ = "daily_candidates"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "instrument_id",
            "score_version",
            name="uq_daily_candidate_day_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_run_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_runs.id"), index=True
    )
    trading_date: Mapped[date] = mapped_column(Date)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signals.id"))
    strategy: Mapped[str] = mapped_column(String(60))
    score_version: Mapped[str] = mapped_column(String(40))
    total_score: Mapped[float] = mapped_column(Float)
    weight_coverage: Mapped[float] = mapped_column(Float)
    rank: Mapped[int] = mapped_column(Integer)
    components_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    reasons_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    groups_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    data_as_of: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PreopenNewsCheck(Base):
    """The pre-open check of one candidate of a list (Issue #755, ``worker.preopen``).

    Each trading day at 08:20 Taipei the job looks again at the list of the session
    before (``list_date``): the news ``daily`` had not seen, those collected after
    the list's ``candidate_runs.computed_at`` (``window_start``) and published from
    the list date's 00:00 Taipei to ``checked_at``, linked to the candidate by the
    stock page's rule relation (``news_items.symbols_json``).  One row per candidate,
    also with no news, so a checked list tells 0 news from not checked.  The counts
    and ``news_json`` (``[{news_id, direction}]``) keep the AI direction as it was at
    the check (``None``: not judged yet).  Display only: no score, rank or list
    condition reads it.
    """

    __tablename__ = "preopen_news_checks"
    __table_args__ = (
        UniqueConstraint("list_date", "instrument_id", name="uq_preopen_news_check"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    list_date: Mapped[date] = mapped_column(Date)
    candidate_run_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_runs.id"), index=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    # UTC-naive like candidate_runs.computed_at, which it copies.
    window_start: Mapped[datetime] = mapped_column(DateTime)
    checked_at: Mapped[datetime] = mapped_column(DateTime)
    news_count: Mapped[int] = mapped_column(Integer, default=0)
    positive: Mapped[int] = mapped_column(Integer, default=0)
    negative: Mapped[int] = mapped_column(Integer, default=0)
    mixed: Mapped[int] = mapped_column(Integer, default=0)
    unknown: Mapped[int] = mapped_column(Integer, default=0)
    unscored: Mapped[int] = mapped_column(Integer, default=0)
    news_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    prompt_version: Mapped[str] = mapped_column(String(40))


class CandidateLlmNote(Base):
    """LLM explanation of one daily candidate under one prompt version (worker.candidate_notes).

    Inference kept apart from the rule-based row: it never changes the score,
    rank or selection.  ``llm_status`` is ``done`` or ``pending`` (retried by
    a later run); a done row is never rewritten for the same prompt version.
    """

    __tablename__ = "candidate_llm_notes"
    __table_args__ = (
        UniqueConstraint(
            "daily_candidate_id", "prompt_version", name="uq_candidate_llm_note_prompt"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    daily_candidate_id: Mapped[int] = mapped_column(ForeignKey("daily_candidates.id"))
    candidate_run_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_runs.id"), index=True
    )
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    llm_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    llm_input_hash: Mapped[str] = mapped_column(String(64))
    llm_run_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    llm_status: Mapped[str] = mapped_column(String(20), default="pending")
    llm_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_selection: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_levels: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_risks: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id"), nullable=True
    )


class TrackingPlan(Base):
    """A user's tracking plan copied from one conditional signal, or from one
    AI list pick's checked levels (docs/spec/tracking.md 使用者追蹤計畫).

    Strategy, version and levels are a snapshot taken at creation, so a later
    rewrite of the signal never changes the plan.  ``worker.plan_tracking``
    updates the simulated fill and outcome every daily run; nothing here is a
    real trade or a portfolio position.  At most one plan per signal, and one
    per AI list pick (``source_kind=ai_list``, ``signal_id`` null; 0054,
    #1148), is not cancelled at a time.
    """

    __tablename__ = "tracking_plans"
    __table_args__ = (
        Index(
            "uq_tracking_plan_open_signal",
            "signal_id",
            unique=True,
            sqlite_where=text("cancelled_at IS NULL"),
        ),
        Index(
            "uq_tracking_plan_open_ai_pick",
            "ai_list_pick_id",
            unique=True,
            sqlite_where=text("cancelled_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    signal_id: Mapped[int | None] = mapped_column(
        ForeignKey("signals.id"), index=True, nullable=True
    )
    daily_candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("daily_candidates.id"), nullable=True
    )
    source_kind: Mapped[str] = mapped_column(String(20))
    strategy: Mapped[str] = mapped_column(String(60))
    strategy_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategy_versions.id"), nullable=True
    )
    formula_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    score_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    tracking_version: Mapped[str] = mapped_column(String(40))
    plan_date: Mapped[date] = mapped_column(Date, index=True)
    earliest_execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entry_type: Mapped[str] = mapped_column(String(30))
    reference_entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    pullback_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    pullback_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    breakout_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalid_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_2: Mapped[float | None] = mapped_column(Float, nullable=True)
    window_sessions: Mapped[int] = mapped_column(Integer, default=20)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sessions_observed: Mapped[int] = mapped_column(Integer, default=0)
    last_session_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    execution_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    outcome_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    result_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    result_comparable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    incomparable_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_quality: Mapped[str] = mapped_column(String(30), default="complete")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 0054 (#1148): the AI list pick an ``ai_list`` plan copies; null otherwise.
    # Last, where the migration's rebuild adds it.
    ai_list_pick_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_list_picks.id"), index=True, nullable=True
    )


class TrackingPlanSession(Base):
    """One tracked session of a plan, kept for the look-back history."""

    __tablename__ = "tracking_plan_sessions"
    __table_args__ = (
        UniqueConstraint("plan_id", "session_date", name="uq_tracking_plan_session"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("tracking_plans.id"))
    session_date: Mapped[date] = mapped_column(Date)
    session_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    ohlc_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    adjusted_ohlc_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    entry_trigger: Mapped[bool] = mapped_column(Boolean, default=False)
    target_trigger: Mapped[bool] = mapped_column(Boolean, default=False)
    invalid_trigger: Mapped[bool] = mapped_column(Boolean, default=False)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    comparable: Mapped[bool] = mapped_column(Boolean, default=True)
    execution_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str | None] = mapped_column(String(500), nullable=True)
    data_time: Mapped[str | None] = mapped_column(String(80), nullable=True)


class StrategyLevel(Base):
    """Observation price levels of one signal (docs/spec/strategy_levels.md).

    Written by ``worker.strategy_levels`` after analyze: from T's data, the
    close and volume the next session needs for the signal's strategy to pass,
    with reference stop and targets.  Never a passed signal's levels: the
    decision summary, candidate scoring and the tracking plans do not read
    it, and ``signals`` is never changed.  A candidate's entry plan shows its
    condition list's signal-day judgement (``app.entry_plan``, #491), display
    only.  One row per signal and levels version;
    a new formula version adds rows and keeps the old ones.
    """

    __tablename__ = "strategy_levels"
    __table_args__ = (
        UniqueConstraint(
            "signal_id", "levels_version", name="uq_strategy_level_signal_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signals.id"))
    levels_version: Mapped[str] = mapped_column(String(40))
    availability: Mapped[str] = mapped_column(String(30))
    next_session_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reference_entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalid_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_2: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_reward: Mapped[float | None] = mapped_column(Float, nullable=True)
    reachable_next_session: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    conditions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        PackedJSON(2), default=list
    )
    missing_inputs_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    price_basis: Mapped[str] = mapped_column(String(40))
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ActionTierSnapshot(Base):
    """The daily-data part of one trading day's action tiers (Issue #476).

    Written by ``worker.action_tiers`` after the daily's strategy_levels step
    (and ``worker.cli action-tiers``): per instrument, the tier action_tier_v1
    gives it before holdings are applied, with the candidate, group-rank and
    nearness fields.  Holdings, the watchlist and instrument names are read at
    request time.  ``basis_json`` and ``fingerprint`` are the inputs it was
    computed from; a GET whose live fingerprint differs computes the tiers
    itself (``app.action_tier_store``).
    """

    __tablename__ = "action_tier_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "store_version", name="uq_action_tier_snapshot_day"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    store_version: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64))
    basis_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rows_json: Mapped[list[list[Any]]] = mapped_column(JSON, default=list)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MainstreamRun(Base):
    """One trading day's 主流族群前 20 list of a definition version (Issue #768).

    Written by the daily's ``mainstream`` step (``app.mainstream``), after the
    today list; a rerun of the same date and version replaces the run and its
    items.  ``status`` is ``computed`` or ``zero`` (no group had enough members
    with a value); ``groups_json`` keeps the chosen groups in rank order
    (``group_id``, ``group_type``, ``strength``, ``rank``, ``member_count``,
    ``top_count``).  No price levels: the list is not a signal.
    """

    __tablename__ = "mainstream_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "version", name="uq_mainstream_run_day_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    window: Mapped[int] = mapped_column(Integer)
    group_count: Mapped[int] = mapped_column(Integer)
    universe_count: Mapped[int] = mapped_column(Integer, default=0)
    ranked_group_count: Mapped[int] = mapped_column(Integer, default=0)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    index_return: Mapped[float] = mapped_column(Float)
    groups_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MainstreamItem(Base):
    """A ranked stock of one mainstream run (Issue #768)."""

    __tablename__ = "mainstream_items"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "instrument_id",
            "version",
            name="uq_mainstream_item_day_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mainstream_run_id: Mapped[int] = mapped_column(
        ForeignKey("mainstream_runs.id"), index=True
    )
    trading_date: Mapped[date] = mapped_column(Date)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    version: Mapped[str] = mapped_column(String(40))
    rank: Mapped[int] = mapped_column(Integer)
    # The W-session return on the adjusted close, and it minus TAIEX's.
    return_w: Mapped[float] = mapped_column(Float)
    excess_w: Mapped[float] = mapped_column(Float)
    # The chosen groups the stock is a member of, in group rank order.
    group_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)


class StrategyListRun(Base):
    """One trading day's list of a strategy and definition version (Issue #1014).

    The common store of the strategy lists (``app.strategy_lists``): H2
    (``strategy='h2'``, ``app.h2_list``, moved here from ``h2_runs`` by
    migration 0035) and the lists added after it.  Written by the daily; a
    rerun of the same date, strategy and version replaces the run and its
    items.  ``status`` is ``computed`` or ``zero`` (an empty universe).
    ``definitions_sha256`` is the definition's hash the list was written
    against; ``config_json`` its parameters.  No price levels: a list is not a
    signal.
    """

    __tablename__ = "strategy_list_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "strategy",
            "version",
            name="uq_strategy_list_run_day_strategy_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    strategy: Mapped[str] = mapped_column(String(40))
    version: Mapped[str] = mapped_column(String(40))
    definitions_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    universe_count: Mapped[int] = mapped_column(Integer, default=0)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StrategyListItem(Base):
    """A ranked stock of one strategy list run (Issue #1014)."""

    __tablename__ = "strategy_list_items"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "instrument_id",
            "strategy",
            "version",
            name="uq_strategy_list_item_day_strategy_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("strategy_list_runs.id"), index=True)
    trading_date: Mapped[date] = mapped_column(Date)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    strategy: Mapped[str] = mapped_column(String(40))
    version: Mapped[str] = mapped_column(String(40))
    rank: Mapped[int] = mapped_column(Integer)
    # The raw close of T.
    close: Mapped[float] = mapped_column(Float)
    # The strategy's own values of the stock, by name; H2's is
    # {"high_gap_240": <float or null>} (app.h2_list).
    values_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ThemeHeatRun(Base):
    """One trading day's 題材熱度 of a version (Issue #1017).

    Written by the daily's ``theme_heat`` step and ``worker.cli theme-heat``
    (``app.theme_heat``); a rerun of the same date and version replaces the
    run and its scores.  ``status`` is ``computed`` or ``zero`` (no theme had
    enough members with a value, or none was valid on the day).
    ``news_status`` is ``available``, ``no_news_run`` or ``history_short``;
    only ``available`` days have a news component.  ``news_through_id`` is the
    largest news item id read.  Not a signal (docs/spec/theme_heat.md).
    """

    __tablename__ = "theme_heat_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "version", name="uq_theme_heat_run_day_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    theme_count: Mapped[int] = mapped_column(Integer, default=0)
    ranked_count: Mapped[int] = mapped_column(Integer, default=0)
    news_status: Mapped[str] = mapped_column(String(20))
    news_through_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ThemeHeatScore(Base):
    """One theme of a theme heat run (Issue #1017).

    ``rank`` and ``heat`` are null when fewer than 3 members have a 20-session
    return (``quality`` ``insufficient_data``).  ``components_json`` keeps the
    six components' ``raw`` value and same-board ``percentile`` (null when
    missing, never 0); ``details_json`` the members with five flow days and
    the news item counts of the two windows.
    """

    __tablename__ = "theme_heat_scores"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "group_id", "version", name="uq_theme_heat_day_group"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("theme_heat_runs.id"), index=True)
    trading_date: Mapped[date] = mapped_column(Date)
    group_id: Mapped[str] = mapped_column(ForeignKey("theme_groups.id"), index=True)
    version: Mapped[str] = mapped_column(String(40))
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heat: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(30))
    member_count: Mapped[int] = mapped_column(Integer, default=0)
    eligible_members: Mapped[int] = mapped_column(Integer, default=0)
    available_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    components_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ThemeClusterRun(Base):
    """One trading day's price-volume clusters of a version (Issue #1018).

    The nightly 量價共振分群 (``app.theme_clusters``): the screened stocks,
    clustered by the correlation of their daily excess returns.  Written by
    the daily's ``theme_discovery`` step and ``worker.cli theme-discovery``;
    a rerun of the same date and version replaces the run and its members.
    ``config_json`` keeps the thresholds the run used; ``status`` is
    ``computed`` or ``zero`` (no stock passed the screen).
    """

    __tablename__ = "theme_cluster_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "version", name="uq_theme_cluster_run_day_version"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    screened_count: Mapped[int] = mapped_column(Integer, default=0)
    cluster_count: Mapped[int] = mapped_column(Integer, default=0)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ThemeClusterMember(Base):
    """A member of one cluster of a theme cluster run (Issue #1018)."""

    __tablename__ = "theme_cluster_members"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "instrument_id",
            "version",
            name="uq_theme_cluster_member_day_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    theme_cluster_run_id: Mapped[int] = mapped_column(
        ForeignKey("theme_cluster_runs.id"), index=True
    )
    trading_date: Mapped[date] = mapped_column(Date)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    version: Mapped[str] = mapped_column(String(40))
    # 1 is the largest cluster of the run.
    cluster_no: Mapped[int] = mapped_column(Integer)
    cluster_size: Mapped[int] = mapped_column(Integer)
    # Mean pairwise correlation of the cluster's members.
    cluster_mean_corr: Mapped[float] = mapped_column(Float)
    # Mean correlation of this member with the cluster's other members.
    member_mean_corr: Mapped[float] = mapped_column(Float)
    # The screen's values on the trading date.
    excess_return_20d: Mapped[float] = mapped_column(Float)
    amount_ratio_5_20: Mapped[float] = mapped_column(Float)
    average_lots_20d: Mapped[float] = mapped_column(Float)


class CandidatePoolRun(Base):
    """One phase of one trading day's 候選池 of a version (Issue #1020).

    ``app.candidate_pool``: ``phase`` is ``evening`` (the daily's
    ``candidate_pool`` step) or ``morning`` (the 08:20 ``preopen`` job: the
    stocks named by the news collected after the evening's ``computed_at``).
    Written once: a rerun of the same date, version and phase returns the
    stored run.  ``status`` is ``computed`` or ``zero`` (no source named a
    stock).  ``source_counts_json`` is the union's stocks per source;
    ``summary_json`` the overlap, the selected composition, the rejections and
    which inputs were missing; ``base_run_id`` the evening run a morning run
    adds to.  Not a signal (docs/spec/candidate_pool.md).
    """

    __tablename__ = "candidate_pool_runs"
    __table_args__ = (
        UniqueConstraint(
            "trading_date",
            "version",
            "phase",
            name="uq_candidate_pool_run_day_version_phase",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String(40))
    phase: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    cap: Mapped[int] = mapped_column(Integer)
    union_count: Mapped[int] = mapped_column(Integer, default=0)
    selected_count: Mapped[int] = mapped_column(Integer, default=0)
    source_counts_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    base_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("candidate_pool_runs.id"), nullable=True
    )
    # UTC-naive, taken before any input is read; the morning window starts here.
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CandidatePoolItem(Base):
    """One stock of a candidate pool run, selected or left out (Issue #1020).

    ``rank`` is the place among the run's selected stocks (null when left
    out); ``reject_reason`` ``cap`` or ``theme_cap`` when left out.
    ``sources_json`` has one entry per source: ``source``, ``value`` (the
    trigger values), ``data_date`` and ``source_ids`` (``<table>:<id>``).
    """

    __tablename__ = "candidate_pool_items"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "instrument_id", name="uq_candidate_pool_item_run_instrument"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("candidate_pool_runs.id"))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    version: Mapped[str] = mapped_column(String(40))
    phase: Mapped[str] = mapped_column(String(20))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tier: Mapped[int] = mapped_column(Integer)
    selected: Mapped[bool] = mapped_column(Boolean)
    reject_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source_count: Mapped[int] = mapped_column(Integer)
    sources_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    themes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    features_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class PremarketAiReading(Base):
    """One pre-market AI reading of a trading day (Issue #1041, docs/spec/premarket_ai.md).

    ``worker.premarket_ai`` writes a row once its calls are over, with the
    whole input snapshot sent to the model, the output and the check result;
    a row is never changed or deleted.  ``sequence`` counts the runs of one
    ``session_date``, ``prompt_version`` and ``role``: a run after a ``done``
    one is skipped, a run after a ``failed`` or ``rejected`` one adds the next
    sequence.  ``role`` is ``champion`` (the version 08:45 shows) or
    ``shadow`` (a new version read on the same input, recorded only).
    """

    __tablename__ = "premarket_ai_readings"
    __table_args__ = (
        UniqueConstraint(
            "session_date",
            "prompt_version",
            "role",
            "sequence",
            name="uq_premarket_ai_reading_run",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_date: Mapped[date] = mapped_column(Date)
    list_date: Mapped[date] = mapped_column(Date)
    role: Mapped[str] = mapped_column(String(20))
    sequence: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(40))
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    schema_sha256: Mapped[str] = mapped_column(String(64))
    model_alias: Mapped[str] = mapped_column(String(40))
    # The model the CLI reported (``modelUsage``); null when no call answered.
    llm_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # morning / evening (candidate_pool_v1's rounds read) or interim (the
    # stand-in pool: no evening round of the list date).
    pool_phase: Mapped[str] = mapped_column(String(20))
    # UTC-naive: D 08:15 Taipei.
    cutoff_at: Mapped[datetime] = mapped_column(DateTime)
    input_hash: Mapped[str] = mapped_column(String(64))
    input_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    # done | failed | rejected
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    checks_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(Integer)
    attempts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    duration_ms: Mapped[int] = mapped_column(Integer)
    usage_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime)


class PremarketAiStock(Base):
    """One stock of a ``done`` pre-market AI reading (Issue #1041).

    Unpacked from ``output_json`` with the stock's pool sources and, for a
    today-list stock only, the rule levels as the input had them.  Written
    with its reading, never changed.
    """

    __tablename__ = "premarket_ai_stocks"
    __table_args__ = (
        UniqueConstraint(
            "reading_id", "instrument_id", name="uq_premarket_ai_stock_reading"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("premarket_ai_readings.id"))
    session_date: Mapped[date] = mapped_column(Date, index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(20))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(30))
    # The stock's place in the input's candidates, from 1.
    position: Mapped[int] = mapped_column(Integer)
    on_today_list: Mapped[bool] = mapped_column(Boolean)
    daily_candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("daily_candidates.id"), nullable=True
    )
    # candidate_pool_items.id when the pool was candidate_pool_v1.
    pool_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pool_sources_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    levels_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # keep | reprice | defer
    action: Mapped[str] = mapped_column(String(20))
    reprice_rule_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    reasons_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class PremarketAiScore(Base):
    """One scored outcome of a pre-market AI reading (Issue #1041; computed by #1043).

    ``scope`` is ``market``, ``stock`` or ``overall``; ``subject`` is
    ``market``, ``overall`` or the stock's symbol.  Append only: a new
    ``score_version`` adds rows.
    """

    __tablename__ = "premarket_ai_scores"
    __table_args__ = (
        UniqueConstraint(
            "reading_id",
            "scope",
            "subject",
            "horizon",
            "score_version",
            name="uq_premarket_ai_score",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("premarket_ai_readings.id"))
    stock_id: Mapped[int | None] = mapped_column(
        ForeignKey("premarket_ai_stocks.id"), nullable=True
    )
    session_date: Mapped[date] = mapped_column(Date, index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(20))
    scope: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(40))
    horizon: Mapped[str] = mapped_column(String(20))
    score_version: Mapped[str] = mapped_column(String(40))
    outcome_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class AiListReading(Base):
    """One run of the AI list of a trading day (Issue #1145, docs/spec/ai_list.md).

    ``worker.ai_list`` writes a row once its calls are over, with the whole input
    sent to the model, the output and the checks; a row is never changed or
    deleted.  ``sequence`` counts the runs of one ``session_date``,
    ``prompt_version`` and ``role``: a run after a ``done`` one is skipped, a run
    after a ``failed`` or ``rejected`` one adds the next sequence.  Its own table,
    not ``premarket_ai_readings``: ``premarket_score_v1`` scores every done row
    there (#1142 3/4 Q3-1).
    """

    __tablename__ = "ai_list_readings"
    __table_args__ = (
        UniqueConstraint(
            "session_date",
            "prompt_version",
            "role",
            "sequence",
            name="uq_ai_list_reading_run",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_date: Mapped[date] = mapped_column(Date)
    list_date: Mapped[date] = mapped_column(Date)
    role: Mapped[str] = mapped_column(String(20))
    # short | hold (0055, #1230): which of the day's two AI lists.  ai_list_v1
    # and ai_hold_v1 are hold.  The writer sets it; the model has no default.
    list_kind: Mapped[str] = mapped_column(String(10))
    sequence: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(40))
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    schema_sha256: Mapped[str] = mapped_column(String(64))
    model_alias: Mapped[str] = mapped_column(String(40))
    # The model the CLI reported (``modelUsage``); null when no call answered.
    llm_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # morning / evening / interim, as premarket_ai_readings; none for a short
    # list (ai_short_v1, #1231) of a day without a short pool (failed
    # no_short_pool, never done).
    pool_phase: Mapped[str] = mapped_column(String(20))
    # UTC-naive: D 08:15 Taipei.
    cutoff_at: Mapped[datetime] = mapped_column(DateTime)
    input_hash: Mapped[str] = mapped_column(String(64))
    input_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    # done | failed | rejected | done_after_open (role=quant_review, #1686)
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # The market's method.basis in order (null without an answer).
    market_method_json: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    checks_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(Integer)
    attempts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    duration_ms: Mapped[int] = mapped_column(Integer)
    usage_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime)


class AiListPick(Base):
    """One pick of a ``done`` AI list reading (Issue #1145).

    The AI's rank, method, reasons and levels as answered, the program's check
    of the levels (rounding to the tick, the limits, the order, the reward to
    risk), and the levels shown only when every check passed.  Written with its
    reading, never changed.
    """

    __tablename__ = "ai_list_picks"
    __table_args__ = (
        UniqueConstraint("reading_id", "rank", name="uq_ai_list_pick_rank"),
        UniqueConstraint("reading_id", "instrument_id", name="uq_ai_list_pick_stock"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("ai_list_readings.id"))
    session_date: Mapped[date] = mapped_column(Date, index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(20))
    # Its reading's list_kind (0055, #1230).
    list_kind: Mapped[str] = mapped_column(String(10))
    rank: Mapped[int] = mapped_column(Integer)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(30))
    # candidate_pool_items.id when the pool was candidate_pool_v1.
    pool_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pool_sources_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # On the background rule list (the today list of the list date).
    on_rule_list: Mapped[bool] = mapped_column(Boolean)
    setup: Mapped[str] = mapped_column(String(40))
    basis_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    basis_primary: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[str] = mapped_column(String(20))
    levels_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    levels_check_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # The rounded levels when every level check passed, else null.
    display_levels_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    risk_reward: Mapped[float | None] = mapped_column(Float, nullable=True)
    valid_sessions: Mapped[int] = mapped_column(Integer)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_conditions_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    reasons_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # The stock's rule levels of the list date as the input had them (null off the
    # rule list or without levels).
    rule_levels_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class AiListScore(Base):
    """One scored outcome of an AI list reading (Issue #1147, ``ai_list_score_v1``).

    ``scope`` is ``market``, ``stock`` or ``overall``; ``subject`` is
    ``market``, ``overall`` or the pick's symbol (``pick_id`` set).  Append
    only, as ``premarket_ai_scores``: a new ``score_version`` adds rows.
    """

    __tablename__ = "ai_list_scores"
    __table_args__ = (
        UniqueConstraint(
            "reading_id",
            "scope",
            "subject",
            "horizon",
            "score_version",
            name="uq_ai_list_score",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("ai_list_readings.id"))
    pick_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_list_picks.id"), nullable=True
    )
    session_date: Mapped[date] = mapped_column(Date, index=True)
    prompt_version: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(20))
    scope: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(40))
    horizon: Mapped[str] = mapped_column(String(20))
    score_version: Mapped[str] = mapped_column(String(40))
    outcome_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class AiListOpenCheck(Base):
    """The evening's 今日不適用 check of one AI list pick on one session (#1148).

    ``worker.ai_list_open_check`` (the daily step ``ai_list_open_check``) judges
    the picks of both lists the page shows that day, short and hold (#1234), by
    the day's official bar,
    with ``app.ai_list_score.open_check`` (the one the scoring calls).  Append
    only: a stored check is never rewritten (docs/spec/ai_list.md 開盤後檢查).
    """

    __tablename__ = "ai_list_open_checks"
    __table_args__ = (
        UniqueConstraint(
            "pick_id", "check_date", "check_version", name="uq_ai_list_open_check"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reading_id: Mapped[int] = mapped_column(
        ForeignKey("ai_list_readings.id"), index=True
    )
    pick_id: Mapped[int] = mapped_column(ForeignKey("ai_list_picks.id"))
    check_date: Mapped[date] = mapped_column(Date, index=True)
    list_date: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(20))
    check_version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))
    applicable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    conditions_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # The official open on the list date's basis (``open_check``'s ``open``).
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    bar_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    corporate_action: Mapped[bool] = mapped_column(Boolean, default=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NotifySend(Base):
    """One message of one ``notify --send`` run (Issue #1603, docs/ops/SETUP.md
    每日 Telegram 通知): what went (or failed) to the chat, with the AI list it
    showed, that list's prompt version and input snapshot, each pick's reasons and
    the morning's gaps, so the message can be read again as sent.

    Append only: a row is never changed or deleted (``NOTIFY_SEND_GUARDS``, the
    table's triggers, refuse an UPDATE or a DELETE); a run sending again the same
    day adds rows, with its own ``run_id``.
    """

    __tablename__ = "notify_sends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # One uuid4 hex a run: its messages share it.
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    session_date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(10))
    trigger: Mapped[str] = mapped_column(String(20))
    # sent | failed
    outcome: Mapped[str] = mapped_column(String(20))
    # album | photo | text; null when nothing went
    mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # The log line's summary: attempts, Telegram's message ids or the reasons.
    detail: Mapped[str] = mapped_column(Text)
    # UTC-naive: when the message went (or the run gave up on it).
    sent_at: Mapped[datetime] = mapped_column(DateTime)
    message_text: Mapped[str] = mapped_column(Text)
    text_sha256: Mapped[str] = mapped_column(String(64))
    caption: Mapped[str] = mapped_column(Text)
    # sha256 of the card's PNG pages in order (each page's digest joined by
    # commas, hashed again); null when no card was drawn.
    card_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    card_pages: Mapped[int] = mapped_column(Integer, default=0)
    # The day's state (app.ai_list.briefing: new, empty, rerun, failed,
    # missing) and the date of the list shown when it is not the day's.
    briefing_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    stale_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The list the message showed (null: none) and the day's own row.
    reading_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_list_readings.id"), nullable=True
    )
    day_reading_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_list_readings.id"), nullable=True
    )
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # The input snapshot: ai_list_readings.input_hash and where it is
    # (「ai_list_readings:<id>.input_json」).
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_location: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Each pick shown: rank, symbol, name, its reasons' texts.
    picks_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # The 缺漏 line's items (preopen's model and source checks).
    gaps_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# The append-only guard of notify_sends (#1603): on create_all and in migration
# 0080 alike.
NOTIFY_SEND_GUARDS = (
    "CREATE TRIGGER IF NOT EXISTS notify_sends_no_update BEFORE UPDATE ON notify_sends"
    " BEGIN SELECT RAISE(ABORT, 'notify_sends is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS notify_sends_no_delete BEFORE DELETE ON notify_sends"
    " BEGIN SELECT RAISE(ABORT, 'notify_sends is append-only'); END",
)
for _guard in NOTIFY_SEND_GUARDS:
    event.listen(
        NotifySend.__table__, "after_create", DDL(_guard).execute_if(dialect="sqlite")
    )


class GroupRankSnapshot(Base):
    """One board's ranking of one trading day as known before the next session's open
    (Issue #1848, docs/ops/SCHEDULING.md 當晚名次的存檔).

    ``group_daily_scores`` and ``theme_heat_scores`` are overwritten by a recompute;
    this row may be replaced only before ``freeze_at`` and is never deleted
    (``RANK_SNAPSHOT_GUARDS``, the table's triggers).  Written by the daily's
    ``rank_snapshot`` step and ``worker.cli rank-snapshot`` (``app.rank_snapshot``).
    No foreign key: the group ids are a snapshot of that evening.
    """

    __tablename__ = "group_rank_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "trading_date", "board", name="uq_group_rank_snapshot_day_board"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    # industry | theme (app.group_flow.BOARDS)
    board: Mapped[str] = mapped_column(String(20))
    # The version of what was read: hot_group, theme_heat or workbench_flow.
    source_version: Mapped[str] = mapped_column(String(80))
    # Every group, the unranked too: group_id, rank, score (heat on the theme board),
    # excess_20d, member_count, eligible_members, members (instrument ids; null on a
    # backfilled row); null where the source has none.
    groups_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    # daily, or a backfill's evidence: workbench_flows | theme_heat_runs | event_ids
    basis: Mapped[str] = mapped_column(String(20))
    # UTC-naive, as the two below; the industry board's is the daily's latest
    # successful analyze of the day (its rows have no time), null without one.
    source_computed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The next session's 09:00 in Taipei (app.rank_snapshot.ranking_cutoff).
    freeze_at: Mapped[datetime] = mapped_column(DateTime)
    captured_at: Mapped[datetime] = mapped_column(DateTime)
    code_head: Mapped[str | None] = mapped_column(String(64), nullable=True)


# On create_all and in migration 0088 alike.  The clock is the database host's.  The
# INSERT guard looks at the id too: an INSERT OR REPLACE fires no DELETE trigger.
RANK_SNAPSHOT_GUARDS = (
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_no_delete"
    " BEFORE DELETE ON group_rank_snapshots"
    " BEGIN SELECT RAISE(ABORT, 'group_rank_snapshots rows are never deleted'); END",
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_frozen"
    " BEFORE UPDATE ON group_rank_snapshots"
    " WHEN datetime('now') >= substr(OLD.freeze_at, 1, 19)"
    " OR NEW.freeze_at > OLD.freeze_at"
    " OR NEW.id <> OLD.id"
    " OR NEW.trading_date <> OLD.trading_date"
    " OR NEW.board <> OLD.board"
    " BEGIN SELECT RAISE(ABORT, 'group_rank_snapshots row is frozen'); END",
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_no_replace"
    " BEFORE INSERT ON group_rank_snapshots"
    " WHEN EXISTS (SELECT 1 FROM group_rank_snapshots WHERE id = NEW.id"
    " OR (trading_date = NEW.trading_date AND board = NEW.board))"
    " OR (NEW.basis = 'daily'"
    " AND datetime('now') >= substr(NEW.freeze_at, 1, 19))"
    " BEGIN SELECT RAISE(ABORT,"
    " 'group_rank_snapshots row exists or its cutoff has passed'); END",
)
for _guard in RANK_SNAPSHOT_GUARDS:
    event.listen(
        GroupRankSnapshot.__table__,
        "after_create",
        DDL(_guard).execute_if(dialect="sqlite"),
    )


class PerfRollup(Base):
    """One day's natural-traffic timing of one route under one program version and one
    schedule overlap (Issue #1668, docs/ops/PERF_TIMING.md 效能趨勢).

    Written only by the scheduler's perf-rollup job (``app.perf_trend.rollup_day``), from the
    api's ``<data>/logs/perf/api-YYYYMMDD.jsonl``: a day's rows are replaced as a whole, so a
    rerun writes the same rows. Holds no path value, query, account or holding: the route is
    its template. Kept ``app.perf_trend.ROLLUP_KEEP_DAYS``; the admin page reads it.
    """

    __tablename__ = "perf_rollups"
    __table_args__ = (
        UniqueConstraint(
            "day", "version", "method", "route", "overlap", name="uq_perf_rollup"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The Taipei day of the lines (their ts, UTC, moved to Taipei).
    day: Mapped[date] = mapped_column(Date)
    # app.perf_timing.program_version: release tag, else head, else dev.
    version: Mapped[str] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(10))
    route: Mapped[str] = mapped_column(String(200))
    # normal | daily | news: inside a daily (schedule_runs) or a news / news_llm
    # (ingestion_runs) run's start and end; daily wins when both.
    overlap: Mapped[str] = mapped_column(String(10))
    samples: Mapped[int] = mapped_column(Integer)
    ok: Mapped[int] = mapped_column(Integer)
    errors: Mapped[int] = mapped_column(Integer)
    cancelled: Mapped[int] = mapped_column(Integer)
    # Lines whose cache field is set, and those of them that hit.
    cache_known: Mapped[int] = mapped_column(Integer)
    cache_hits: Mapped[int] = mapped_column(Integer)
    # Of the ok lines (ms); the P95 columns are null below 30 ok lines (樣本不足).
    total_median_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_p95_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttfb_median_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttfb_p95_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    sql_count_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    # UTC-naive; set by the job (no column default).
    computed_at: Mapped[datetime] = mapped_column(DateTime)


class WorkbenchFlow(Base):
    """One trading day's 選股工作台族群資金流 (``GET /api/workbench/flow``) of one version,
    stored whole (Issue #1717, docs/spec/workbench.md 存表).

    ``payload_json`` is ``app.group_flow.workbench_flow`` of the day as computed, with
    ``requested_date`` the day itself; the endpoint returns it with the request's
    ``requested_date`` and ``source=stored``. Written only by the daily's
    ``workbench_flow`` step and ``worker.cli workbench-flow`` (a rerun of the same day
    and version replaces the row); GET requests only read it. No foreign key: the
    groups and instruments in the payload are a snapshot of that evening.
    """

    __tablename__ = "workbench_flows"
    __table_args__ = (
        UniqueConstraint("trading_date", "version", name="uq_workbench_flow_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # T, the payload's data_date.
    trading_date: Mapped[date] = mapped_column(Date)
    # app.group_flow.WORKBENCH_VERSION; the endpoint reads only the current one.
    version: Mapped[str] = mapped_column(String(40))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    # UTC-naive; set by the writer (no column default).
    computed_at: Mapped[datetime] = mapped_column(DateTime)
    # STOCK_GIT_HEAD of the writer, for the audit; null without one.
    code_head: Mapped[str | None] = mapped_column(String(64), nullable=True)
