"""The intraday alerts: ``python -m worker.cli intraday`` (#801).

Each trading day serve starts ``intraday --send --trigger scheduler`` at 08:59 Taipei. It
reads its stocks once, then from 09:00 to 13:30 asks Fugle for each stock's intraday quote
once a minute (``worker.fugle``) and sends a Telegram message to the user's own chat
(``worker.notify.send``) when a stock touches a level of the page. It ends after the
13:30 round, by 13:31.

- **Stocks** (read once, read-only, at the start): the today list, which is both AI
  lists the page shows, short then hold (#1234; ``app.ai_list.shown_reading`` of each
  kind: today's done list, else the latest done one before it; #1142 3/4 Q3-6 A, #1148),
  their picks in rank order whose levels passed the checks and are valid today
  (``valid_until``), a short list not after its ``horizon_end``; and my tracking's open
  plans (``pending``, ``triggered``, not cancelled) created before 09:00. The background
  rule list is not watched. A stock on both lists is a track of each, told on its own;
  Fugle is asked once a minute for it. A plan of a listed pick (``ai_list_pick_id``) with
  the very same levels is one track, both sources on its messages; with other levels
  each is a track of its own. An AI track's messages begin with its list, 「【短線】」 or
  「【持有】」 (a plan's, its pick's list). A list that cannot be read (any error) is
  logged ``--- list kind=<kind> unreadable error=<type>`` and left out; the other list
  and the plans are watched as before. At most ``fugle.MAX_SYMBOLS`` stocks a minute:
  the lists by rank first, then the plans by creation; the others are logged and told
  once a day.
- **Levels**: an AI pick's checked levels (``display_levels_json``: a breakout's
  ``entry.low``, its no-chase ``entry.high``, a pullback's ``entry.low``～``entry.high``,
  ``stop``, ``target_1``, ``target_2``), its messages marked 「AI 推論，未經驗證」; a plan's
  own copy (an ``ai_list`` plan's messages marked the same). Not ``strategy_levels``.
- **Corporate actions** (#1148 Q2 A): the levels are on the list date's basis (a plan's,
  ``plan_date``), Fugle's prices on today's. An AI pick or ``ai_list`` plan with a
  corporate action after that date and on or before today, stored or announced by the
  exchange (``app.announced_actions``: today's own is stored only this evening, #1942),
  is not watched: one message says so (``corporate_action``). The rule signals' plans
  are watched as before.
- **The open check** (今日不適用, #1142 2/4 Q2-7 A): a listed pick's first quote with an
  open (not a trial) is checked with ``app.ai_list_score.open_check`` on Fugle's open: at
  or below the stop, at or above target one, or (a breakout) above the no-chase price, it
  is not applicable today: one message (``not_applicable``, the reason only, no value of
  Fugle) and nothing more that day. Nothing is written to the database; the page's mark is
  the evening's ``ai_list_open_check`` on the official bar.
- **Rules** (``judge``, a pure function): see its docstring. Each event of a track is sent
  once a day.
- **Record**: the day's log ``<logs>/intraday-YYYYMMDD.log`` (``===== start``, the stocks,
  one ``--- poll`` line a round with the time, the stocks, the successes, the HTTP codes,
  the milliseconds and the lag of ``lastUpdated``, each event, one ``--- result`` line and
  ``===== end``), and the day's events ``<logs>/intraday-YYYYMMDD.jsonl``, one JSON line
  each, which a restarted run reads first so that it never sends one twice, and one
  ``levels`` line a round (each judged track's high, low and last trade and the levels
  it was judged by; no key, no event), which it reads as its first round's ``before``
  (#808 AC-3); a track without one, or with one of other levels (a plan changed), takes
  the high and low since the open and is counted in ``--- levels_restored``. The lock
  ``<data>/locks/intraday.lock`` is no other job's. Logs are kept 90 days. No database
  writes, no migration; maintenance mode does not stop it.
- **Failures** (Fugle): ``worker.fugle``'s outcomes. Five failed rounds in a row (no answer
  of any stock) slow the rounds to one every 5 minutes with one message; the first answer
  after that ends it with another (each once a day). A 401, 403 or 429 stops the day's
  reading with a message. A 404 or a malformed quote drops that stock for the day.
- **Without a key**: no ``FUGLE_API_KEY`` (or, with ``--send``, no Telegram token or chat)
  records ``not_configured`` and ends.

``--dry-run`` (#801 AC-6) asks Fugle the same way but sends nothing and writes no file: the
log lines and the messages go to stdout; ``--minutes`` ends it early. It takes no lock, so
it must not run beside the scheduled run (both would count against the key's 60 a minute).

- **Masked** (#833): Fugle's terms forbid passing its quotes on, and the repo is public.
  What the terminal and the log show has none of Fugle's values: a message as shown
  (a dry run's ``--- message`` line) has ``<價>`` for the trade's price, the open, the bid
  and the ask, and ``<時間>`` for the trade's time (``message(masked=True)``); the log has
  no message text and no ``levels`` line. The rule levels, our minute polled and the
  ``--- poll`` numbers stay. The values are only in the day's jsonl (the messages as sent
  and the ``levels`` lines), and in a dry run only in ``--raw-file <path>`` when given
  (the same lines, appended; not empty, outside any git checkout, and no log or jsonl
  of intraday nor in the logs, which the scheduled run would read as its own). The
  Telegram text is the message unmasked, as before.

Only the standard library at the top: serve imports the log reading here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple

from . import fugle, job, notify

LOCK = "intraday"
LOG_PREFIX = "intraday"
# serve's trigger, the first and the last round, and the end (#801 scope 6).
START_TIME = (8, 59)
FIRST_POLL = (9, 0)
LAST_POLL = (13, 30)
END_TIME = (13, 31)
# 08:59 to 13:31 and a few minutes for a slow last round; serve's backstop adds 5.
TIME_LIMIT_MINUTES = 280.0
# The rounds of a full day: 09:00 to 13:30, one a minute.
POLLS_PER_DAY = 271
FAILED_ROUNDS_BEFORE_SLOW = 5
SLOW_MINUTES = 5
FETCH_WORKERS = 10
LOG_RETENTION_DAYS = 90
LIST = "今日名單"
TRACKING = "我的追蹤"
# Results.
FINISHED = "finished"
STOPPED = "stopped"
NOT_CONFIGURED = "not_configured"
FAILED = "failed"
SKIPPED = "skipped"
# The results after which the day needs no run any more (serve's catch-up). As notify's,
# not_configured is not one: a key set later the same morning is caught up.
DONE_RESULTS = (
    FINISHED,
    STOPPED,
    "skipped reason=non_trading_day",
    "skipped reason=no_targets",
)
RESULT_LINE = re.compile(r"^--- result status=(\S+)(?: reason=(\S+))?")

# --- events ---------------------------------------------------------------------------

ENTRY = "entry"
STOP = "stop"
TARGET_1 = "target_1"
TARGET_2 = "target_2"
STOP_BEFORE_ENTRY = "stop_before_entry"
GAP_ABOVE_TARGET = "gap_above_target"
GAP_BELOW_INVALID = "gap_below_invalid"
STOP_AND_TARGET = "stop_and_target_1"
ENTRY_AND_STOP = "entry_and_stop"
# An AI pick's open check (#1148): not applicable today; and a pick or plan on another
# price basis than today's (a corporate action since its date), not watched.
NOT_APPLICABLE = "not_applicable"
CORPORATE_ACTION = "corporate_action"
# Events after which the track is not judged again that day.
FINAL = {
    STOP,
    TARGET_2,
    STOP_BEFORE_ENTRY,
    GAP_ABOVE_TARGET,
    GAP_BELOW_INVALID,
    STOP_AND_TARGET,
    ENTRY_AND_STOP,
    NOT_APPLICABLE,
    CORPORATE_ACTION,
}
# An AI track's templates are TEMPLATES[AI + event] (「AI 推論，未經驗證」).
AI = "ai:"
AI_MARK = "AI 推論，未經驗證"
# The two AI lists (#1223 S6, #1234): an AI track's first line begins with its list's
# name, 「【短線】」 or 「【持有】」. app.ai_list.KIND_TEXT, here as intraday imports no
# app module at the top.
LIST_KIND_TEXT = {"short": "短線", "hold": "持有"}
# app.ai_list.OPEN_CHECK_TEXT, here as intraday imports no app module at the top.
OPEN_CHECK_WHY = {
    "open_at_or_below_stop": "開盤在停損以下",
    "open_at_or_above_target": "開盤在目標一以上",
    "gap_above_entry_high": "開盤高於不追價上限",
}
# The run's own notices (key OPS in the jsonl), each once a day.
OPS = "ops"
PAUSED = "paused"
RESUMED = "resumed"
STOPPED_DAY = "stopped"
CAPPED = "capped"
# The jsonl's line of a round's high, low and last trade by track (#808 AC-3): no key and
# no event, so ``sent_events`` never reads it as one.
LEVELS = "levels"

# Every message's words (#801 scope 5): only the rule's levels, never an order
# (「買進」「賣出」「出場」; ROADMAP 價位陳述規則價位、不寫成下單指示). The test scans them all.
TEMPLATES = {
    ENTRY + ":breakout": "{head} 觸及規則進場價 {entry}（{when}）",
    ENTRY + ":pullback": "{head} 觸及規則進場區 {entry}（{when}）",
    STOP: "{head} 觸及停損 {stop}（{when}）",
    TARGET_1: "{head} 觸及目標一 {target_1}（{when}）",
    TARGET_2: "{head} 觸及目標二 {target_2}（{when}）",
    STOP_BEFORE_ENTRY: "{head} 跌破停損 {stop}，進場條件不再成立（{when}）",
    GAP_ABOVE_TARGET: (
        "{head} 觸及規則進場{entry_word} {entry}，但開盤 {open} 已在目標一 {target_1} 以上，"
        "依規則不算進場，今天這檔不再通知（{when}）"
    ),
    GAP_BELOW_INVALID: (
        "{head} 觸及規則進場{entry_word} {entry}，但開盤 {open} 已在停損 {stop} 以下，"
        "依規則不算進場，今天這檔不再通知（{when}）"
    ),
    STOP_AND_TARGET: "{head} 同一分鐘內觸及停損 {stop} 與目標一 {target_1}，先後不明（{when}）",
    ENTRY_AND_STOP: (
        "{head} 同一分鐘內觸及規則進場{entry_word} {entry} 與停損 {stop}，先後不明，"
        "今天這檔不再通知（{when}）"
    ),
    # An AI pick's or ai_list plan's levels (#1148; AC-2): 「AI 推論，未經驗證」.
    AI
    + ENTRY
    + ":breakout": "{head} 觸及 AI 進場價 {entry}（AI 推論，未經驗證；{when}）",
    AI
    + ENTRY
    + ":pullback": "{head} 觸及 AI 進場區 {entry}（AI 推論，未經驗證；{when}）",
    AI + STOP: "{head} 觸及 AI 停損 {stop}（AI 推論，未經驗證；{when}）",
    AI + TARGET_1: "{head} 觸及 AI 目標一 {target_1}（AI 推論，未經驗證；{when}）",
    AI + TARGET_2: "{head} 觸及 AI 目標二 {target_2}（AI 推論，未經驗證；{when}）",
    AI + STOP_BEFORE_ENTRY: (
        "{head} 跌破 AI 停損 {stop}，進場條件不再成立（AI 推論，未經驗證；{when}）"
    ),
    AI + GAP_ABOVE_TARGET: (
        "{head} 觸及 AI 進場{entry_word} {entry}，但開盤 {open} 已在 AI 目標一 {target_1} 以上，"
        "不算進場，今天這檔不再通知（AI 推論，未經驗證；{when}）"
    ),
    AI + GAP_BELOW_INVALID: (
        "{head} 觸及 AI 進場{entry_word} {entry}，但開盤 {open} 已在 AI 停損 {stop} 以下，"
        "不算進場，今天這檔不再通知（AI 推論，未經驗證；{when}）"
    ),
    AI + STOP_AND_TARGET: (
        "{head} 同一分鐘內觸及 AI 停損 {stop} 與 AI 目標一 {target_1}，先後不明"
        "（AI 推論，未經驗證；{when}）"
    ),
    AI + ENTRY_AND_STOP: (
        "{head} 同一分鐘內觸及 AI 進場{entry_word} {entry} 與 AI 停損 {stop}，先後不明，"
        "今天這檔不再通知（AI 推論，未經驗證；{when}）"
    ),
    # The open check (#1142 4/4 第 23 列): the reason only, never Fugle's open.
    NOT_APPLICABLE: "開盤後檢查：{head} 今日不適用（{why}）（AI 推論，未經驗證）",
    CORPORATE_ACTION: (
        "開盤後檢查：{head} 名單日後有除權息，價位基準不同，今天不通知（AI 推論，未經驗證）"
    ),
    "when": "{minute} 前後；{trade}",
    "trade": "{time} 成交 {price}",
    "no_trade": "成交價取不到",
    "sources": "來源：{sources}",
    "locked_up": "漲停鎖住（{bid}，{ask}）",
    "locked_down": "跌停鎖住（{bid}，{ask}）",
    "bid": "委買 {price}",
    "ask": "委賣 {price}",
    "bid_none": "委買取不到",
    "ask_none": "委賣取不到",
    "unavailable": "取不到",
    PAUSED: "盤中報價暫停（來源回應失敗），{minute} 起；改為每 {slow} 分鐘讀一次",
    RESUMED: "盤中報價恢復，{minute} 起",
    STOPPED_DAY: "盤中報價今天停止讀取（富果回應 {code}：{why}），{minute} 起",
    CAPPED: (
        "盤中通知今天有 {total} 檔，超過每分鐘 {limit} 檔的上限，"
        "略過 {skipped_count} 檔：{skipped}"
    ),
}
# What the terminal and the log show for a value of Fugle's answer (#833): Fugle's terms
# forbid passing its quotes on, and a dry run's output or a log is pasted to the public
# repo's Issues. The values themselves are only in the day's jsonl (and a dry run's
# --raw-file), local files outside the repo.
MASKED_PRICE = "<價>"
MASKED_TIME = "<時間>"
STOP_WHY = {
    "key_invalid": "API key 無效",
    "plan_not_allowed": "方案不支援",
    "rate_limited": "超過呼叫上限",
}


@dataclass(frozen=True)
class Track:
    """One stock's levels to watch, from the list's signal or a plan (or both)."""

    key: str  # signal:<id> or plan:<id>: the jsonl's key of its events
    symbol: str
    name: str
    sources: tuple[str, ...]
    entry_type: str
    breakout: float | None
    zone_low: float | None
    zone_high: float | None
    invalid: float
    target_1: float
    target_2: float | None
    # A triggered plan has entered already: its stop and target count from the start.
    entered: bool = False
    # An AI pick's or ai_list plan's levels (#1148): the AI templates; a listed pick's
    # breakout keeps its no-chase price for the open check.
    ai: bool = False
    no_chase: float | None = None
    # A corporate action since the levels' date: not watched today.
    corporate: bool = False
    # The AI list of its pick (``short``, ``hold``; #1234), also for a plan from it: its
    # messages' first line begins with 「【短線】」 or 「【持有】」. None: a rule plan's.
    list_kind: str | None = None

    @property
    def head(self) -> str:
        return f"{self.symbol} {self.name}".strip()

    @property
    def label(self) -> str:
        """「【短線】」, 「【持有】」, or nothing (a rule plan's track)."""

        text = LIST_KIND_TEXT.get(self.list_kind or "")
        return f"【{text}】" if text else ""


@dataclass
class State:
    """What a track has done today; HIGH and LOW are the last round's."""

    entered: bool = False
    done: bool = False
    target_1: bool = False
    high: float | None = None
    low: float | None = None
    last: float | None = None  # the last round's trade price
    checked: bool = False  # a listed AI pick's open check is made


def _price(value: float | None) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def track(
    key: str,
    symbol: str,
    name: str,
    sources: tuple[str, ...],
    levels: Any,
    *,
    entered: bool = False,
    ai: bool = False,
    no_chase: float | None = None,
    corporate: bool = False,
    list_kind: str | None = None,
) -> Track | None:
    """A track of LEVELS (a ``signals`` or ``tracking_plans`` row: entry_type,
    breakout_price, pullback_low, pullback_high, invalid_price, target_1, target_2), or
    None when they are incomplete by the page's rules (notify.level_parts)."""

    kind = getattr(levels, "entry_type", None)
    stop, target = (
        getattr(levels, "invalid_price", None),
        getattr(levels, "target_1", None),
    )
    if not (_price(stop) and _price(target)):
        return None
    breakout = getattr(levels, "breakout_price", None)
    low, high = (
        getattr(levels, "pullback_low", None),
        getattr(levels, "pullback_high", None),
    )
    if kind == "breakout":
        if not (_price(breakout) and stop < breakout < target):
            return None
        low = high = None
    elif kind == "pullback":
        if not (_price(low) and _price(high) and low <= high and stop < target):
            return None
        breakout = None
    else:
        return None
    target_2 = getattr(levels, "target_2", None)
    return Track(
        key=key,
        symbol=symbol,
        name=name,
        sources=sources,
        entry_type=kind,
        breakout=breakout,
        zone_low=low,
        zone_high=high,
        invalid=stop,
        target_1=target,
        target_2=target_2 if _price(target_2) else None,
        entered=entered,
        ai=ai,
        no_chase=no_chase if kind == "breakout" and _price(no_chase) else None,
        corporate=corporate,
        list_kind=list_kind,
    )


# --- the rules ------------------------------------------------------------------------


def _up(level: float | None, high: float, before: float | None) -> bool:
    """The new high reaches LEVEL: this round's and not the last one's."""

    return level is not None and high >= level and (before is None or before < level)


def _down(level: float, low: float, before: float | None) -> bool:
    return low <= level and (before is None or before > level)


def _meets_zone(track: Track, low: float | None, high: float | None) -> bool:
    if low is None or high is None:
        return False
    return low <= track.zone_high and high >= track.zone_low


def _entry_hit(track: Track, state: State, high: float, low: float) -> bool:
    if track.entry_type == "breakout":
        return _up(track.breakout, high, state.high)
    return _meets_zone(track, low, high) and not _meets_zone(
        track, state.low, state.high
    )


def _entry_first(track: Track, state: State, quote: fugle.Quote) -> bool:
    """Whether the entry came before the stop within one round: the round starts at the
    open (the first round) or the last round's trade, and from there the price meets the
    entry first when it is in it already, or, for a pullback, above the zone (it passes
    the zone on its way down to the stop)."""

    start = quote.open if state.high is None else state.last
    if not _price(start):
        return False
    if track.entry_type == "breakout":
        return start >= track.breakout
    return start >= track.zone_low


def judge(track: Track, state: State, quote: fugle.Quote) -> tuple[list[str], State]:
    """The events of one round and the state after it (#801 scope 4).

    - A trial quote (``isTrial``) or one without a high and a low is not judged.
    - Touching is by the high and the low: a level counts when this round's high (low)
      reaches it and the last round's did not; the first round of a track takes the high
      and low since the open.
    - Entry: a breakout's high ≥ the entry; a pullback's [low, high] meets the zone.
    - Gaps (``plan_tracking_v2``): on the entry round, an open at or above target one is
      ``gap_above_target``, at or below the stop ``gap_below_invalid``: no entry, the
      stock ends for the day.
    - Before the entry, a low at or below the stop is ``stop_before_entry`` (the entry no
      longer stands), and the stock ends for the day. Both on one round: the entry and
      then the stop when the entry came first (``_entry_first``: the open of a pullback
      already in the zone, as 3162 on 11/16), else ``entry_and_stop`` (the order is
      unknown) and the stock ends.
    - After the entry (a ``triggered`` plan from the start): the stop, target one and
      then target two. The stop and target one new on one round is ``incomparable`` as
      the tracking has it (``stop_and_target_1``). The stop or target two ends the stock;
      after target one only target two is watched. Targets new on the entry round count.
    """

    if quote.is_trial or quote.high is None or quote.low is None or state.done:
        return [], state
    high, low = quote.high, quote.low
    after = replace(state, high=high, low=low, last=quote.last_price)
    events: list[str] = []
    if not state.entered:
        if not _entry_hit(track, state, high, low):
            if _down(track.invalid, low, state.low):
                after.done = True
                return [STOP_BEFORE_ENTRY], after
            return [], after
        if quote.open is not None and quote.open >= track.target_1:
            after.done = True
            return [GAP_ABOVE_TARGET], after
        if quote.open is not None and quote.open <= track.invalid:
            after.done = True
            return [GAP_BELOW_INVALID], after
        if _down(track.invalid, low, state.low) and not _entry_first(
            track, state, quote
        ):
            after.done = True
            return [ENTRY_AND_STOP], after
        events.append(ENTRY)
        after.entered = True
    stop = not state.target_1 and _down(track.invalid, low, state.low)
    target_1 = not state.target_1 and _up(track.target_1, high, state.high)
    if stop and target_1:
        after.done = True
        return [*events, STOP_AND_TARGET], after
    if stop:
        after.done = True
        return [*events, STOP], after
    if target_1:
        events.append(TARGET_1)
        after.target_1 = True
    if after.target_1 and _up(track.target_2, high, state.high):
        events.append(TARGET_2)
        after.done = True
    if after.target_1 and track.target_2 is None:
        after.done = True
    return events, after


def needs_open_check(track: Track, state: State) -> bool:
    """A listed AI pick not yet checked today and not entered: a plan from it that is
    already ``triggered`` (merged into one track) is told its stop, not 今日不適用."""

    return (
        track.ai and LIST in track.sources and not state.checked and not state.entered
    )


def open_check(track: Track, quote: fugle.Quote) -> str | None:
    """The reason a listed AI pick is not applicable today by Fugle's open (#1142 2/4
    Q2-7 A), or None: applicable, or no open yet (a trial quote or no trade). The rules
    are ``app.ai_list_score.open_check``'s (the one the page's evening mark calls), on
    the open as it is: a pick with a corporate action since its list date, stored or
    announced, is not watched."""

    if quote.is_trial or not _price(quote.open):
        return None
    from app.ai_list_score import open_check as check

    low = track.breakout if track.entry_type == "breakout" else track.zone_low
    high = track.no_chase if track.entry_type == "breakout" else track.zone_high
    levels = {
        "entry": {"type": track.entry_type, "low": low, "high": high or low},
        "stop": track.invalid,
        "target_1": track.target_1,
    }
    if track.entry_type == "breakout" and track.no_chase is None:
        # No no-chase price kept: only the stop and target one rules.
        levels["entry"]["high"] = float("inf")
    return check(levels, quote.open)["reason"]


class Saved(NamedTuple):
    """A track's last round recorded in the day's jsonl (``day_levels``, #808 AC-3): its
    high, low and last trade, and the levels it was judged by (``rule_levels``)."""

    high: float
    low: float
    last: float | None
    levels: tuple


def rule_levels(track: Track) -> tuple:
    """The levels TRACK is judged by, as the jsonl's ``levels`` lines keep them."""

    return (
        track.entry_type,
        track.breakout,
        track.zone_low,
        track.zone_high,
        track.invalid,
        track.target_1,
        track.target_2,
    )


def resumed(track: Track, sent: Iterable[str], saved: Saved | None = None) -> State:
    """The state of TRACK after the events SENT today (a restarted run). SAVED, its last
    round recorded (``day_levels``), gives the high, low and last trade the first round
    after the restart compares with, when it was judged by the same levels (a plan's
    levels can be changed during the day, its key not); without it that round takes the
    high and low since the open, as a first round does (#808 AC-3)."""

    state = State(entered=track.entered)
    if saved is not None and saved.levels == rule_levels(track):
        state.high, state.low, state.last = saved.high, saved.low, saved.last
    for event in sent:
        if event == ENTRY:
            state.entered = True
        elif event == TARGET_1:
            state.entered = state.target_1 = True
        if event in FINAL:
            state.done = True
    if state.target_1 and track.target_2 is None:
        state.done = True
    return state


# --- the messages ---------------------------------------------------------------------


def _fmt(value: float | None) -> str:
    return notify.price(value) if _price(value) else TEMPLATES["unavailable"]


def _taipei(moment: datetime) -> datetime:
    return moment.astimezone(job.TAIPEI)


def _quoted(value: float | None, masked: bool) -> str:
    """A price of Fugle's answer: MASKED_PRICE in what is shown (#833), else as _fmt."""

    return MASKED_PRICE if masked and _price(value) else _fmt(value)


def _when(polled: datetime, quote: fugle.Quote, masked: bool = False) -> str:
    if _price(quote.last_price) and quote.last_time is not None:
        trade = TEMPLATES["trade"].format(
            time=MASKED_TIME if masked else f"{_taipei(quote.last_time):%H:%M:%S}",
            price=_quoted(quote.last_price, masked),
        )
    else:
        trade = TEMPLATES["no_trade"]
    return TEMPLATES["when"].format(minute=f"{_taipei(polled):%H:%M}", trade=trade)


def _entry(track: Track) -> str:
    if track.entry_type == "breakout":
        return _fmt(track.breakout)
    return f"{_fmt(track.zone_low)}～{_fmt(track.zone_high)}"


def message(
    track: Track,
    event: str,
    quote: fugle.Quote,
    polled: datetime,
    *,
    masked: bool = False,
) -> str:
    """The Telegram text of EVENT (parse_mode HTML: the name is escaped). MASKED: the
    same text with Fugle's values (the trade's time and price, the open, the bid and
    the ask) as MASKED_TIME and MASKED_PRICE, as the terminal and the log show it
    (#833); the rule levels and the minute polled are ours and stay."""

    key = f"{ENTRY}:{track.entry_type}" if event == ENTRY else event
    if track.ai and AI + key in TEMPLATES:
        key = AI + key
    template = TEMPLATES[key]
    line = track.label + template.format(
        head=notify.esc(track.head),
        entry=_entry(track),
        entry_word="價" if track.entry_type == "breakout" else "區",
        stop=_fmt(track.invalid),
        target_1=_fmt(track.target_1),
        target_2=_fmt(track.target_2),
        open=_quoted(quote.open, masked),
        when=_when(polled, quote, masked),
        why="",
    )
    lines = [line]
    if quote.locked_up or quote.locked_down:
        # What the quote has, as it is: no price is inferred for a missing side.
        sides = {
            side: TEMPLATES[side].format(price=_quoted(value, masked))
            if _price(value)
            else TEMPLATES[f"{side}_none"]
            for side, value in (("bid", quote.bid), ("ask", quote.ask))
        }
        lines.append(
            TEMPLATES["locked_up" if quote.locked_up else "locked_down"].format(**sides)
        )
    lines.append(TEMPLATES["sources"].format(sources="、".join(track.sources)))
    return "\n".join(lines)


def pick_notice(track: Track, event: str, reason: str | None = None) -> str:
    """The open check's message of TRACK (``not_applicable`` with its reason, or
    ``corporate_action``): our levels' words only, no value of Fugle."""

    return track.label + TEMPLATES[event].format(
        head=notify.esc(track.head), why=OPEN_CHECK_WHY.get(reason or "", "其他原因")
    )


def notice(kind: str, polled: datetime, **fields: Any) -> str:
    return TEMPLATES[kind].format(
        minute=f"{_taipei(polled):%H:%M}", slow=SLOW_MINUTES, **fields
    )


# --- the stocks -----------------------------------------------------------------------


LEVEL_FIELDS = (
    "entry_type",
    "breakout_price",
    "pullback_low",
    "pullback_high",
    "invalid_price",
    "target_1",
    "target_2",
)


def _levels(row: Any) -> tuple:
    return tuple(getattr(row, name, None) for name in LEVEL_FIELDS)


class _Levels(NamedTuple):
    """An AI pick's checked levels in the fields ``track`` reads."""

    entry_type: str | None
    breakout_price: float | None
    pullback_low: float | None
    pullback_high: float | None
    invalid_price: float | None
    target_1: float | None
    target_2: float | None


def pick_levels(display: Any) -> _Levels | None:
    """The levels of an AI pick's ``display_levels_json`` (None when it has none)."""

    if not isinstance(display, dict) or not isinstance(display.get("entry"), dict):
        return None
    entry = display["entry"]
    kind = entry.get("type")
    breakout = kind == "breakout"
    return _Levels(
        kind,
        entry.get("low") if breakout else None,
        None if breakout else entry.get("low"),
        None if breakout else entry.get("high"),
        display.get("stop"),
        display.get("target_1"),
        display.get("target_2"),
    )


def _list_tracks(
    db, today: date, kind: str, plan_picks: dict, instrument, announced
) -> tuple[list[Track], set[int]]:
    """KIND's tracks (the list the page shows today, by rank) and the ids of its picks a
    plan with the same levels joins; none for a short list past its ``horizon_end``.
    ANNOUNCED: the run's ``app.announced_actions.AnnouncedActions``."""

    from sqlalchemy import select

    from app.ai_list import SHORT, _horizon_end, shown_reading
    from app.ai_list_score import levels_passed
    from app.announced_actions import basis_changed
    from app.models import AiListPick

    tracks: list[Track] = []
    listed: set[int] = set()
    reading = shown_reading(db, today, kind)
    if reading is None or reading.session_date > today:
        return tracks, listed
    if kind == SHORT:
        # A short list's last session (the 5th; #1223 Q14 A): not watched after it.
        end = _horizon_end(reading)
        if end is not None and end < today:
            return tracks, listed
    picks = db.scalars(
        select(AiListPick)
        .where(AiListPick.reading_id == reading.id)
        .order_by(AiListPick.rank)
    ).all()
    for pick in picks:
        display = pick.display_levels_json
        if not levels_passed(display):
            continue
        if pick.valid_until is not None and pick.valid_until < today:
            continue
        levels = pick_levels(display)
        symbol, name = instrument(pick.instrument_id)
        plan = plan_picks.get(pick.id)
        same = plan is not None and _levels(plan) == tuple(levels)
        made = track(
            f"pick:{pick.id}",
            symbol,
            name,
            (LIST, TRACKING) if same else (LIST,),
            levels,
            entered=same and plan.status == "triggered",
            ai=True,
            no_chase=display["entry"].get("high"),
            corporate=basis_changed(
                db, pick.instrument_id, reading.list_date, today, announced
            ),
            list_kind=kind,
        )
        if same:
            listed.add(pick.id)
        if made is not None:
            tracks.append(made)
    return tracks, listed


def read_tracks(
    db,
    today: date,
    before: datetime,
    unreadable: list[tuple[str, str]] | None = None,
) -> list[Track]:
    """The day's tracks in priority order: the short list by rank, the hold list by
    rank (#1234), then the open plans created before BEFORE (aware) by creation. A
    short list past its ``horizon_end`` is not watched. A stock on both lists is a track
    of each (its own levels, its own messages). A plan of a listed pick with the same
    levels joins that pick's track; with other levels it is a track of its own. A track
    with ``corporate`` set is not watched (its notice only).

    A list that cannot be read (any exception) is left out and added to UNREADABLE as
    ``(kind, error type)``: the other list and the plans are watched as before (#1234
    review 7397880695 必修 1, as the page and the 08:45 message do since #1232)."""

    from sqlalchemy import select

    from app.ai_list import KINDS
    from app.announced_actions import AnnouncedActions, basis_changed
    from app.domain import PLAN_OPEN_STATUSES
    from app.models import AiListPick, Instrument, TrackingPlan

    names: dict[int, tuple[str, str]] = {}

    def instrument(instrument_id: int) -> tuple[str, str]:
        if instrument_id not in names:
            row = db.get(Instrument, instrument_id)
            names[instrument_id] = (row.symbol, row.name) if row else ("", "")
        return names[instrument_id]

    cutoff = before.astimezone(timezone.utc).replace(tzinfo=None)
    plans = db.scalars(
        select(TrackingPlan)
        .where(
            TrackingPlan.status.in_(sorted(PLAN_OPEN_STATUSES)),
            TrackingPlan.cancelled_at.is_(None),
            TrackingPlan.created_at < cutoff,
        )
        .order_by(TrackingPlan.created_at, TrackingPlan.id)
    ).all()
    # A plan joins its listed pick's track only with the very same levels: a plan keeps
    # its own copy (#801 scope 3).
    plan_picks = {
        plan.ai_list_pick_id: plan for plan in plans if plan.ai_list_pick_id is not None
    }
    announced = AnnouncedActions(db)
    tracks: list[Track] = []
    listed: set[int] = set()
    for kind in KINDS:
        try:
            made, joined = _list_tracks(
                db, today, kind, plan_picks, instrument, announced
            )
        except Exception as error:  # noqa: BLE001 - one list, not the day
            db.rollback()
            if unreadable is not None:
                unreadable.append((kind, type(error).__name__))
            continue
        tracks.extend(made)
        listed |= joined
    # The list of each AI plan's pick (``ai_list_picks.list_kind``): its messages' mark.
    pick_ids = [
        plan.ai_list_pick_id
        for plan in plans
        if plan.ai_list_pick_id is not None and plan.ai_list_pick_id not in listed
    ]
    kinds = (
        dict(
            db.execute(
                select(AiListPick.id, AiListPick.list_kind).where(
                    AiListPick.id.in_(pick_ids)
                )
            ).all()
        )
        if pick_ids
        else {}
    )
    for plan in plans:
        if plan.ai_list_pick_id is not None and plan.ai_list_pick_id in listed:
            continue
        if plan.earliest_execution_date and plan.earliest_execution_date > today:
            continue
        symbol, name = instrument(plan.instrument_id)
        ai = plan.source_kind == "ai_list"
        made = track(
            f"plan:{plan.id}",
            symbol,
            name,
            (TRACKING,),
            plan,
            entered=plan.status == "triggered",
            ai=ai,
            # Only an ai_list plan's basis is checked; a rule signal's plan as before.
            corporate=ai
            and basis_changed(db, plan.instrument_id, plan.plan_date, today, announced),
            list_kind=kinds.get(plan.ai_list_pick_id) if ai else None,
        )
        if made is not None:
            tracks.append(made)
    return tracks


def symbols_of(tracks: Iterable[Track]) -> list[str]:
    """The stocks of TRACKS, once each, in their order."""

    return list(dict.fromkeys(track.symbol for track in tracks))


# --- the record -----------------------------------------------------------------------


def log_path(log_dir: Path, day: date) -> Path:
    return log_dir / f"{LOG_PREFIX}-{day:%Y%m%d}.log"


def events_path(log_dir: Path, day: date) -> Path:
    return log_dir / f"{LOG_PREFIX}-{day:%Y%m%d}.jsonl"


def day_results(log_dir: Path, day: date) -> list[str]:
    """The day's ``--- result`` lines as ``status`` or ``skipped reason=<reason>``."""

    try:
        text = log_path(log_dir, day).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    results = []
    for line in text.splitlines():
        match = RESULT_LINE.match(line)
        if match:
            status, reason = match.groups()
            results.append(f"{status} reason={reason}" if status == SKIPPED else status)
    return results


def day_done(log_dir: Path, day: date) -> bool:
    """Whether the day needs no run any more (serve's catch-up reads it)."""

    return any(result in DONE_RESULTS for result in day_results(log_dir, day))


def _records(path: Path) -> list[dict]:
    """The JSON objects of the day's jsonl (unreadable lines are skipped)."""

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def _sent_of(records: Iterable[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for record in records:
        if record.get("key") and record.get("event"):
            out.setdefault(str(record["key"]), []).append(str(record["event"]))
    return out


def sent_events(path: Path) -> dict[str, list[str]]:
    """The events of the day's jsonl by key: the lines with a key and an event (the
    ``levels`` lines have neither)."""

    return _sent_of(_records(path))


def _number(value: Any) -> float | None:
    return value if _price(value) else None


def _levels_of(records: Iterable[dict]) -> dict[str, Saved]:
    out: dict[str, Saved] = {}
    for record in records:
        levels = record.get(LEVELS)
        if not isinstance(levels, dict):
            continue
        for key, values in levels.items():
            if not isinstance(values, dict):
                continue
            high, low = _number(values.get("high")), _number(values.get("low"))
            rules = values.get("levels")
            if high is not None and low is not None and isinstance(rules, list):
                out[str(key)] = Saved(
                    high, low, _number(values.get("last")), tuple(rules)
                )
    return out


def day_levels(path: Path) -> dict[str, Saved]:
    """Each track's last round in the day's jsonl: of the ``levels`` lines that have it,
    the latest (a round it was not judged on, a timeout, has none of it; #808 AC-3). A
    track without a high, a low or its levels is left out."""

    return _levels_of(_records(path))


def _append(path: Path, line: str) -> None:
    """LINE at the end of PATH, on a line of its own even when the last one was cut off
    (a run killed while writing): else the two would be one unreadable line."""

    with open(path, "a+b") as handle:
        if handle.seek(0, os.SEEK_END) > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                handle.write(b"\n")
        handle.write(line.encode("utf-8") + b"\n")


def in_run_window(moment: datetime) -> bool:
    """Between START_TIME and LAST_POLL Taipei: when a run still has rounds to do."""

    return START_TIME <= (moment.hour, moment.minute) < LAST_POLL


# --- the run --------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "照常讀富果、判斷，但不送 Telegram、不寫日誌與 jsonl（印到 stdout，富果的值"
            "遮成 <價>／<時間>；原始值要看時加 --raw-file）、不取鎖"
        ),
    )
    mode.add_argument(
        "--send", action="store_true", help="送出（鎖、日誌、jsonl 同排程）"
    )
    parser.add_argument(
        "--now",
        help="時間注入（serve 的 --now）：ISO 8601，沒有時區時為台北時間；時鐘從這裡往前走",
    )
    parser.add_argument(
        "--trigger",
        choices=job.TRIGGERS,
        default="manual",
        help="scheduler 在台北 13:30 以後啟動時記 skipped reason=too_late（預設 manual）",
    )
    parser.add_argument("--log-dir", help="日誌目錄；預設 <資料目錄>/logs")
    parser.add_argument(
        "--minutes", type=int, help="只配 --dry-run：跑幾分鐘就結束（AC-6 實測用）"
    )
    parser.add_argument(
        "--raw-file",
        help=(
            "只配 --dry-run：訊息與每輪 levels 的原始值（含富果報價）以 jsonl 追加到這個"
            "本機檔，不印到終端；不能空、不能在 git checkout 裡，也不能是 intraday 的日誌或 jsonl、不能在 logs 目錄下（#833）"
        ),
    )


def _in_checkout(path: Path) -> bool:
    """Whether PATH is inside a git checkout (a directory above it has ``.git``)."""

    return any((parent / ".git").exists() for parent in path.resolve().parents)


def _own_file(path: Path, args: argparse.Namespace) -> bool:
    """Whether PATH is a file of the run's record: named as the day's log or jsonl, or
    under the logs directory (this run's --log-dir, or the scheduled run's default).
    A dry run's lines there would be read by the scheduled run as its own (#842 review:
    a ``dry_run`` event taken as sent, a dry run's high and low as the last round)."""

    if re.fullmatch(rf"{LOG_PREFIX}-.*\.(?:jsonl|log)", path.name):
        return True
    resolved = path.resolve()
    dirs = {Path(os.path.abspath(job.resolve_data_dir(None) / "logs"))}
    if args.log_dir:
        dirs.add(Path(os.path.abspath(args.log_dir)))
    return any(resolved.is_relative_to(folder.resolve()) for folder in dirs)


def raw_path(args: argparse.Namespace) -> Path | None:
    """Where a dry run writes Fugle's values (--raw-file), or None: nowhere."""

    return Path(args.raw_file) if args.dry_run and args.raw_file else None


def argument_problem(args: argparse.Namespace) -> str | None:
    if args.minutes is not None and not args.dry_run:
        return "--minutes goes with --dry-run only"
    if args.raw_file is not None:
        if not args.dry_run:
            return (
                "--raw-file goes with --dry-run only (--send keeps them in the jsonl)"
            )
        if not args.raw_file.strip():
            # An unset shell variable: the run would write nothing and say nothing.
            return "--raw-file must not be empty"
        path = Path(args.raw_file)
        if _in_checkout(path):
            # The repo is public: Fugle's values must not land where they can be committed.
            return "--raw-file must be outside a git checkout"
        if _own_file(path, args):
            return "--raw-file must not be a log or jsonl of intraday, nor in the logs"
    if args.minutes is not None and args.minutes <= 0:
        return "--minutes must be positive"
    if args.now:
        try:
            datetime.fromisoformat(args.now)
        except ValueError:
            return f"--now must be an ISO 8601 time, got {args.now!r}"
    return None


def _injected(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return (moment if moment.tzinfo else moment.replace(tzinfo=job.TAIPEI)).astimezone(
        job.TAIPEI
    )


def _read_only_session():
    """A session on the database opened read-only (``mode=ro``)."""

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.config import DB_PATH

    # SQLAlchemy hands sqlite3 ``file:<path>?mode=ro`` as a URI with uri=true.
    path = Path(DB_PATH).resolve().as_posix()
    engine = create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")
    return _ClosingSession(Session(engine), engine)


class _ClosingSession:
    def __init__(self, session, engine) -> None:
        self.session, self.engine = session, engine

    def __enter__(self):
        return self.session

    def __exit__(self, *_exc) -> None:
        self.session.close()
        self.engine.dispose()


def _session():
    return _read_only_session()


def _minute(moment: datetime, hm: tuple[int, int]) -> datetime:
    return moment.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)


def _median(values: list[float]) -> str:
    return f"{statistics.median(values):.0f}" if values else "-"


@dataclass
class _Round:
    polled: datetime
    fetched: list[fugle.Fetched] = field(default_factory=list)

    @property
    def answered(self) -> bool:
        return any(item.code == "200" for item in self.fetched)

    @property
    def ok(self) -> int:
        return sum(1 for item in self.fetched if item.outcome == fugle.OK)


class Run:
    """One day's run. CLOCK, SLEEP, FETCH and SEND are injected by the tests."""

    def __init__(
        self,
        args: argparse.Namespace,
        *,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        fetch: Callable[[str], fugle.Fetched] | None = None,
        send: Callable[[str], dict[str, Any]] | None = None,
        environ=os.environ,
        out=None,
        workers: int = FETCH_WORKERS,
    ) -> None:
        self.args = args
        injected = _injected(args.now)
        offset = injected - datetime.now(job.TAIPEI) if injected else timedelta(0)
        self.clock = clock or (lambda: datetime.now(job.TAIPEI) + offset)
        self.sleep = sleep
        self.environ = environ
        self.key = environ.get(fugle.KEY_ENV, "").strip()
        self.fetch = fetch or (lambda symbol: fugle.fetch(symbol, self.key))
        self.send_text = send
        self.out = out or sys.stdout
        self.workers = workers
        self.today = self.clock().date()
        self.data_dir = job.resolve_data_dir(None)
        self.log_dir = Path(os.path.abspath(args.log_dir or self.data_dir / "logs"))
        self.path = log_path(self.log_dir, self.today)
        self.events = events_path(self.log_dir, self.today)
        self.raw = raw_path(args)
        self.sent: dict[str, list[str]] = {}
        self.telegram_token = environ.get(notify.TOKEN_ENV, "").strip()

    # The record.

    def mask(self, text: str) -> str:
        text = notify.mask(text, self.telegram_token)
        return text.replace(self.key, "<key>") if self.key else text

    def log(self, text: str) -> None:
        text = self.mask(text)
        if self.args.dry_run:
            print(text, file=self.out, flush=True)
            return
        with open(self.path, "a", encoding="utf-8", newline="") as log:
            log.write(text + "\n")

    def _raw(self, line: str) -> None:
        """LINE, which has Fugle's values, to the local file they may be in: the day's
        jsonl, or a dry run's --raw-file (none: nowhere). Never the terminal (#833)."""

        path = self.events if not self.args.dry_run else self.raw
        if path is not None:
            _append(path, self.mask(line))

    def record(
        self,
        key: str,
        symbol: str,
        event: str,
        text: str,
        status: str,
        shown: str | None = None,
    ) -> None:
        """The jsonl's line of an event, with TEXT as sent; a dry run prints it as a
        ``--- message`` line with SHOWN, the text masked (#833), instead."""

        self.sent.setdefault(key, []).append(event)
        fields = {
            "at": self.clock().isoformat(timespec="seconds"),
            "key": key,
            "symbol": symbol,
            "event": event,
            "status": status,
            "text": text,
        }
        self._raw(json.dumps(fields, ensure_ascii=False))
        if self.args.dry_run:
            fields["text"] = text if shown is None else shown
            line = json.dumps(fields, ensure_ascii=False)
            print(self.mask(f"--- message {line}"), file=self.out, flush=True)

    def deliver(
        self, key: str, symbol: str, event: str, text: str, shown: str | None = None
    ) -> None:
        """Send TEXT once a day per (KEY, EVENT); log and record it. SHOWN is TEXT
        masked (``message(masked=True)``) when TEXT has Fugle's values; the run's own
        notices have none."""

        if event in self.sent.get(key, []):
            return
        if self.args.dry_run:
            status = "dry_run"
        else:
            outcome = self.send_text(text) if self.send_text else {"status": "failed"}
            status = outcome.get("status", FAILED)
            if status != notify.SENT:
                self.log(
                    f"--- send_failed key={key} event={event}"
                    f" reasons={'|'.join(outcome.get('reasons') or []) or '-'}"
                )
        self.log(f"--- event key={key} symbol={symbol} event={event} status={status}")
        self.record(key, symbol, event, text, status, shown)

    # The steps.

    def run(self) -> int:
        if not self.args.dry_run:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        started = self.clock()
        lock = job.FileLock(job.lock_path(self.data_dir, LOCK))
        locked = True if self.args.dry_run else lock.acquire()
        try:
            self.log(
                f"===== {started.isoformat()} start job=intraday trigger={self.args.trigger}"
                f" date={self.today.isoformat()}"
                f" configured={'yes' if self.key else 'no'}"
                f" dry_run={'yes' if self.args.dry_run else 'no'}"
            )
            try:
                code, result = self._run(locked)
            except Exception as exc:  # logged as the day's failure
                code, result = 1, f"status={FAILED} reason=error:{type(exc).__name__}"
            self.log(f"--- result {result}")
            finished = self.clock()
            self.log(
                f"===== {finished.isoformat()} end exit={code}"
                f" seconds={round((finished - started).total_seconds())}"
            )
        finally:
            if locked and not self.args.dry_run:
                lock.release()
                self._remove_old_logs()
        raw = f" raw={self.raw}" if self.raw is not None else ""
        print(
            self.mask(f"intraday {result} exit={code} log={self.path}{raw}"),
            file=self.out,
            flush=True,
        )
        return code

    def _missing(self) -> list[str]:
        missing = [] if self.key else [fugle.KEY_ENV]
        if not self.args.dry_run:
            missing += [
                name
                for name in (notify.TOKEN_ENV, notify.CHAT_ENV)
                if not self.environ.get(name, "").strip()
            ]
        return missing

    def _run(self, locked: bool) -> tuple[int, str]:
        if not locked:
            return 0, f"status={SKIPPED} reason=already_running"
        if self.raw is not None:
            # In the try of run(): a directory it may not make ends as a result line.
            self.raw.parent.mkdir(parents=True, exist_ok=True)
        with _session() as db:
            if not notify.is_trading_day(db, self.today):
                return 0, f"status={SKIPPED} reason=non_trading_day"
            now = self.clock()
            if self.args.trigger == "scheduler" and not in_run_window(now):
                return 0, f"status={SKIPPED} reason=too_late at={now:%H:%M}"
            missing = self._missing()
            if missing:
                return 0, f"status={NOT_CONFIGURED} missing={','.join(missing)}"
            if not self.args.dry_run:
                chat_id = notify.private_chat_id(self.environ[notify.CHAT_ENV])
                if chat_id is None:
                    return 1, f"status={FAILED} reason=chat_not_private"
                if self.send_text is None:
                    token = self.telegram_token
                    self.send_text = lambda text: notify.send(token, chat_id, text)
            unreadable: list[tuple[str, str]] = []
            tracks = read_tracks(db, self.today, _minute(now, FIRST_POLL), unreadable)
        for kind, error in unreadable:
            # The other list and my tracking go on (#1234 review 7397880695 必修 1).
            self.log(f"--- list kind={kind} unreadable error={error}")
        return self._watch(tracks)

    def _watch(self, tracks: list[Track]) -> tuple[int, str]:
        listed = sum(1 for item in tracks if LIST in item.sources)
        self.log(
            f"--- targets tracks={len(tracks)} list={listed}"
            f" tracking={sum(1 for item in tracks if TRACKING in item.sources)}"
            f" both={sum(1 for item in tracks if len(item.sources) > 1)}"
            f" symbols={len(symbols_of(tracks))}"
        )
        for item in tracks:
            self.log(
                f"--- target key={item.key} symbol={item.symbol}"
                f" sources={'+'.join(item.sources)} type={item.entry_type}"
                f" entry={_entry(item)} stop={item.invalid} target_1={item.target_1}"
                f" target_2={item.target_2} entered={'yes' if item.entered else 'no'}"
                + (f" ai=yes no_chase={item.no_chase}" if item.ai else "")
                + (f" list={item.list_kind}" if item.list_kind else "")
            )
        if not tracks:
            return 0, f"status={SKIPPED} reason=no_targets"
        saved: dict[str, Saved] = {}
        if not self.args.dry_run:
            records = _records(self.events)
            self.sent, saved = _sent_of(records), _levels_of(records)
        # A corporate action since the levels' date (#1148 Q2 A): one notice, not watched.
        for item in [item for item in tracks if item.corporate]:
            self.log(
                f"--- skipped key={item.key} symbol={item.symbol} reason=corporate_action"
            )
            self.deliver(
                item.key,
                item.symbol,
                CORPORATE_ACTION,
                pick_notice(item, CORPORATE_ACTION),
            )
        tracks = [item for item in tracks if not item.corporate]
        if not tracks:
            return 0, f"status={SKIPPED} reason=no_targets"
        states = {
            item.key: resumed(item, self.sent.get(item.key, []), saved.get(item.key))
            for item in tracks
        }
        symbols, skipped = fugle.cap(symbols_of(tracks))
        if not self.args.dry_run and self.events.exists():
            # A restarted run (#808 AC-3), of the tracks it will ask and still watches:
            # those that go on from their last round recorded, and the others (none
            # recorded, or recorded by other levels), whose first round takes the high
            # and low since the open.
            watched = [
                item
                for item in tracks
                if item.symbol in symbols and not states[item.key].done
            ]
            missing = [item.key for item in watched if states[item.key].high is None]
            self.log(
                f"--- levels_restored restored={len(watched) - len(missing)}"
                f" missing={','.join(missing) or '-'}"
            )
        if skipped:
            self.log(f"--- capped kept={len(symbols)} skipped={','.join(skipped)}")
            self.deliver(
                OPS,
                "",
                CAPPED,
                notice(
                    CAPPED,
                    self.clock(),
                    total=len(symbols) + len(skipped),
                    limit=fugle.MAX_SYMBOLS,
                    skipped_count=len(skipped),
                    skipped="、".join(skipped),
                ),
            )
        by_symbol: dict[str, list[Track]] = {}
        for item in tracks:
            by_symbol.setdefault(item.symbol, []).append(item)
        start = self.clock()
        deadline = (
            start + timedelta(minutes=self.args.minutes)
            if self.args.dry_run and self.args.minutes
            else None
        )
        due = max(_minute(start, FIRST_POLL), start.replace(second=0, microsecond=0))
        if due < start:
            due += timedelta(minutes=1)
        last = _minute(start, LAST_POLL)
        polls = ok_polls = failed_in_row = 0
        slow = False
        stale: set[str] = set()
        while due <= last and symbols and (deadline is None or due <= deadline):
            self._sleep_until(due)
            woken = self._woken(due, last)
            if woken is None:
                break
            due = woken
            current = _Round(self.clock())
            current.fetched = self._fetch_all(symbols)
            polls += 1
            ok_polls += 1 if current.ok else 0
            self._log_round(current, len(symbols))
            stop = next(
                (item for item in current.fetched if item.outcome == fugle.STOP_DAY),
                None,
            )
            judged: list[Track] = []
            for item in current.fetched:
                if item.outcome == fugle.DROP:
                    reason = item.reason or f"http_{item.code}"
                    self.log(f"--- dropped symbol={item.symbol} reason={reason}")
                    symbols = [symbol for symbol in symbols if symbol != item.symbol]
                elif item.outcome == fugle.OK:
                    if item.quote.day != self.today.isoformat():
                        # Another day's quote (a session called off by a typhoon, which
                        # the stored calendar does not have): its high and low are not
                        # today's, so nothing is judged (#802 review item 3).
                        if item.symbol not in stale:
                            stale.add(item.symbol)
                            self.log(
                                f"--- stale_quote symbol={item.symbol}"
                                f" date={item.quote.day or '-'}"
                            )
                        continue
                    for watched in by_symbol.get(item.symbol, []):
                        self._judge(watched, states, item.quote, current.polled)
                        judged.append(watched)
            self._record_levels(judged, states)
            if stop is not None:
                why = stop.reason or f"http_{stop.code}"
                self.log(
                    f"--- stopped symbol={stop.symbol} code={stop.code} reason={why}"
                )
                self.deliver(
                    OPS,
                    "",
                    STOPPED_DAY,
                    notice(
                        STOPPED_DAY,
                        current.polled,
                        code=stop.code,
                        why=STOP_WHY.get(why, why),
                    ),
                )
                return 0, (
                    f"status={STOPPED} reason={why} code={stop.code}"
                    f" polls={polls} ok_polls={ok_polls}"
                )
            if current.answered:
                failed_in_row = 0
                if slow:
                    slow = False
                    self.log(f"--- resumed at={current.polled:%H:%M:%S}")
                    self.deliver(OPS, "", RESUMED, notice(RESUMED, current.polled))
            else:
                failed_in_row += 1
                if failed_in_row >= FAILED_ROUNDS_BEFORE_SLOW and not slow:
                    slow = True
                    self.log(
                        f"--- paused at={current.polled:%H:%M:%S}"
                        f" failed_rounds={failed_in_row}"
                    )
                    self.deliver(OPS, "", PAUSED, notice(PAUSED, current.polled))
            due = self._next_due(due, SLOW_MINUTES if slow else 1, last)
        events = sum(len(items) for key, items in self.sent.items() if key != OPS)
        return 0, (
            f"status={FINISHED} polls={polls} ok_polls={ok_polls} events={events}"
            f" symbols={len(symbols)}"
        )

    def _next_due(self, due: datetime, minutes: int, last: datetime) -> datetime:
        """The round after DUE: MINUTES later, or, when the run is behind (a host asleep,
        a slow send, many timeouts), the next whole minute still ahead. The minutes
        passed meanwhile are skipped, not caught up: a stock is asked at most once a
        minute (#802 review 6910820856 item 1), and they are no poll of the day."""

        planned = due + timedelta(minutes=minutes)
        now = self.clock()
        if now < planned:
            return planned
        ahead = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        self._skipped(planned, min(ahead - timedelta(minutes=1), last))
        return ahead

    def _skipped(self, first: datetime, to: datetime) -> None:
        if first <= to:
            self.log(
                f"--- skipped_rounds from={first:%H:%M} to={to:%H:%M}"
                f" minutes={round((to - first).total_seconds() / 60) + 1}"
            )

    def _woken(self, due: datetime, last: datetime) -> datetime | None:
        """The round's minute after the sleep: DUE, or the minute the run woke in when it
        slept past DUE (a host asleep); the minutes between are skipped. None past LAST."""

        minute = self.clock().replace(second=0, microsecond=0)
        if minute <= due:
            return due
        self._skipped(due, min(minute - timedelta(minutes=1), last))
        return minute if minute <= last else None

    def _judge(
        self, watched: Track, states: dict[str, State], quote, polled: datetime
    ) -> None:
        state = states[watched.key]
        if needs_open_check(watched, state):
            if not state.done and not quote.is_trial and _price(quote.open):
                state.checked = True
                reason = open_check(watched, quote)
                if reason is not None:
                    # 今日不適用: one message with the reason, nothing more today.
                    state.done = True
                    self.log(
                        f"--- open_check key={watched.key} symbol={watched.symbol}"
                        f" applicable=no reason={reason}"
                    )
                    self.deliver(
                        watched.key,
                        watched.symbol,
                        NOT_APPLICABLE,
                        pick_notice(watched, NOT_APPLICABLE, reason),
                    )
                    return
        events, states[watched.key] = judge(watched, state, quote)
        for event in events:
            self.deliver(
                watched.key,
                watched.symbol,
                event,
                message(watched, event, quote, polled),
                # Shown only by a dry run (the log has no message text).
                message(watched, event, quote, polled, masked=True)
                if self.args.dry_run
                else None,
            )

    def _record_levels(self, judged: list[Track], states: dict[str, State]) -> None:
        """One jsonl line of the round: the high, low and last trade of each track
        JUDGED on it and still watched, with the levels it was judged by, which a
        restarted run reads back (``day_levels``, #808 AC-3). The high, low and last are
        Fugle's: the line goes to the jsonl, or a dry run's --raw-file, and never to the
        terminal or the log (#833)."""

        if self.args.dry_run and self.raw is None:
            return
        levels = {
            item.key: {
                "high": state.high,
                "low": state.low,
                "last": state.last,
                "levels": list(rule_levels(item)),
            }
            for item in judged
            if (state := states[item.key]).high is not None and not state.done
        }
        if not levels:
            return
        line = json.dumps(
            {"at": self.clock().isoformat(timespec="seconds"), LEVELS: levels},
            ensure_ascii=False,
        )
        self._raw(line)

    def _sleep_until(self, due: datetime) -> None:
        while True:
            left = (due - self.clock()).total_seconds()
            if left <= 0:
                return
            self.sleep(min(left, 30.0))

    def _fetch_all(self, symbols: list[str]) -> list[fugle.Fetched]:
        if self.workers <= 1 or len(symbols) <= 1:
            return [self.fetch(symbol) for symbol in symbols]
        with ThreadPoolExecutor(max_workers=min(self.workers, len(symbols))) as pool:
            return list(pool.map(self.fetch, symbols))

    def _log_round(self, current: _Round, asked: int) -> None:
        codes: dict[str, int] = {}
        for item in current.fetched:
            codes[item.code] = codes.get(item.code, 0) + 1
        ms = [item.ms for item in current.fetched]
        received = current.polled
        lags = [
            (received - item.quote.last_updated).total_seconds()
            for item in current.fetched
            if item.quote is not None and item.quote.last_updated is not None
        ]
        self.log(
            f"--- poll at={current.polled:%H:%M:%S} symbols={asked} ok={current.ok}"
            f" codes={','.join(f'{code}:{count}' for code, count in sorted(codes.items()))}"
            f" ms_median={_median(ms)} ms_max={max(ms) if ms else '-'}"
            f" lag_median={_median(lags)} lag_max={f'{max(lags):.0f}' if lags else '-'}"
        )

    def _remove_old_logs(self) -> None:
        cutoff = time.time() - LOG_RETENTION_DAYS * 86400
        for pattern in (f"{LOG_PREFIX}-*.log", f"{LOG_PREFIX}-*.jsonl"):
            for path in self.log_dir.glob(pattern):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink()
                except OSError:
                    pass


def run(args: argparse.Namespace) -> int:
    """``worker.cli intraday``."""

    problem = job.platform_problem("worker.intraday")
    if problem and not args.dry_run:
        print(problem, file=sys.stderr)
        return job.PLATFORM_EXIT
    return Run(args).run()
