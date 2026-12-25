"""The daily Telegram message: ``python -m worker.cli notify`` (#728).

Each trading day at 08:45 Taipei, serve runs ``notify --send``. It sends two messages to
the user's own chat, one for each AI list (#1232, #1223 決定 7386772231 Q12 A), in the
order of ``KINDS``: the short list first, then the hold list. Each is a picture card (#754,
the user's choice) in pages of a phone screen's shape, as one album with the Bot API
``sendMediaGroup`` (#1178, #1 decision 7285234794; one page alone with ``sendPhoto``), and
the text card of #742 with ``sendMessage`` when the pictures cannot be drawn or sent.
Each message has its own first line, its own 4096 characters, its own cut and its own
fallback; a list that cannot be read does not keep the other from going. The overnight
US block is in the first message only, the rule list's line in the hold list's.
All come from one read of the database (``read`` gives a ``Content`` for each message), so
the picture and the text have the same picks, levels and US lines, word for word:

- AI 名單 (#1146): ``app.ai_list.view(kind=)`` for today, the champion of the list
  (``GET /api/ai-list?date=D&kind=short|hold``): the title 「AI 短線名單 2026/11/27（五）
  開盤前 · AI 推論，未經驗證」 (「AI 持有名單 …」), the short list's line 「短線：預期 1～5
  個交易日，波動大。AI 推論，未經驗證，不是下單指示」 under it (#1223 Q13 A), the model and
  the prompt version (the short list with 「短線到期 MM/DD」), 大盤 (stance, confidence, its
  first reason), 族群 (the first five with their direction), then each pick in rank order: its
  code and name with 判讀方式 and 把握, its levels (「進場 站上 233.00（不追 236.50）｜停損
  226.00｜目標 243.50／254.50｜RR 1.50」, a pullback's 「進場區 X～Y」) and its first reason.
  The day's state (#1603, ``app.ai_list.briefing``) is one line: under the title (and
  the short list's line) for today's own list, 「AI 短線名單 今日新單・生成 08:23・基準日
  12/16」 (今日無推薦 with no pick, 補跑 for a list by hand or done after 08:45); first,
  before the old list's title, when the list is not today's: 「AI 短線名單 今日失敗：呼叫出錯；
  以下是舊單，非今日訊號（12/14）」 (今日未產出 without a row). Under it 「⚠️ 缺漏：…」, the
  items 08:20's check found wanting (``worker.preopen.day_gaps``).
  A pick whose levels failed a check reads 「價位未通過核對，未顯示」, one past its validity
  「價位已過有效期（…）」; one with a corporate action after the list date keeps its levels
  with 「（除權息，價位以 MM/DD 為基準）」. Today without a list of its own (failed,
  rejected, no row): the state line above, before the latest list of that kind before it
  (#1142 1/4 Q1-5 A); a view without its ``briefing`` falls back to #1146's line 「今天的
  AI 短線名單沒有產出（<reason>）；以下是 MM/DD 的名單」 (``_failure``). None at all is 「尚無
  AI 短線名單」. An empty list reads 「今天 AI 沒有列股票：<reason>」. A reading that cannot
  be read or shaped (an exception in ``view`` or ``ai_list``) is the line 「AI 短線名單無法
  讀取」 and a ``--- ai_list unreadable kind=<kind> error=<type>`` log line; its message
  (and the US block) still goes. notify neither waits for the lists nor takes their locks. The pre-market reading ``premarket_v1`` is recorded only, not sent
  (#1142 1/4 Q1-6 A).
- 規則名單 (#1142 3/4 Q3-5 A), in the hold list's message: one line with the count of the
  background rule list of D - 1 (``app.candidate_view.candidate_list``), 「（規則名單 N 檔見今日名單頁）」, or
  「（規則名單：無資料）」.
- 隔夜美股, in the first message: ``app.market_overview.foreign_indices`` for today, the
  four indexes of the today
  page's line (``overnight_us``, #681), each up, down or flat in the Taiwan colours, with
  its freshness (美股休市, 非最新, 美股尚未更新), the close date and the source's name.

The picture (``worker.notify_card``): HTML pages in the dark terminal layout of
docs/DESIGN_SYSTEM.md, the AI list with the 「AI 推論」 badge and the US block (red up,
green down), each page at most 1080x2160 px (Telegram keeps it whole): the whole card on
one page when it fits, else the overview first and the picks from page 2, each later page
with the list's date, the mark and 「第 k／n 頁」. They are drawn to PNGs by the image's
Chromium in a temporary directory that is removed afterwards, killed past their time
limit. The caption is one line, 「AI 短線名單 11/27（五）・3 檔・AI 推論，未經驗證」, on
the first photo only.

The text: ``parse_mode=HTML`` for the bold title and pick names, the US indexes 🔴 up, 🟢
down or ⚪ flat. The 4096 characters are counted with the tags; past them the picks'
reasons are cut first, from the last pick up, then the picks from the last one, with 「另 N
檔見今日名單頁」 (#1142 3/4). The caption and the picture's page escape the data's text too
(``html.escape``: names, reasons, sources).

The token and the chat id come from ``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_CHAT_ID``, which
reach the scheduler container through compose's ``env_file`` (docs/ops/SETUP.md). Without
them the run records ``not_configured`` and is no failure. The chat id must be a positive
integer, a private chat: the US index figures go to the user's own chat only (their
licences, #1 decision 6717084453); a group or channel id is refused. The token never reaches
a log line, an error or the output: the URL that holds it is built here and never printed,
and every line is masked first.

The send record (#1603) is ``notify_sends``, one row a message of each ``--send`` run,
append only (``send_row``, ``write_send``; none in maintenance mode, a failure to write
only logged). The run's record is also the day's log ``<logs>/notify-YYYYMMDD.log`` (the
target day): a
``===== start`` line; for each message its text, caption and picture's size and one
``--- sent kind=<kind> …`` or ``--- failed kind=<kind> …`` line; then one ``--- result
status=…`` line and a ``===== end exit=N`` line. A message is ``sent mode=album
pages=<n>`` (with Telegram's largest kept size of each photo, ``photos=<w>x<h>,…``),
``sent mode=photo`` for one page (``photo=<w>x<h>``), ``sent mode=text reason=<why>`` (the
picture's ``render_failed:<reason>``, or ``album_failed:``/``photo_failed:<each attempt's
reason>`` for a send refused with a 4xx or failing after its retry), or ``failed`` (the
text failed too: its reasons, then ``photo=<why>``). The result is ``sent
kinds=<kind>,…`` when every message went, ``failed reason=<kind>:<reasons>,… sent=<kinds>``
when one did not (exit 1), ``not_configured``, or ``skipped`` with a reason. A run that
finds ``status=sent`` in the day's log skips (``already_sent``), and a run after a failed
one sends only the messages without a ``--- sent kind=`` line of the day, so a restarted
scheduler never sends a message twice; the lock ``<data>/locks/notify.lock`` keeps two
runs apart and is no other job's. A scheduled run (``--trigger scheduler``) sends only
between 08:45 and 13:30 Taipei and records ``skipped reason=too_late`` otherwise, whatever
APScheduler does with a missed trigger. A network failure, a timeout, a 5xx or a 429 is
tried once more (``_post``), for the album, the photo and the text alike; another 4xx is
not (a 400
``can't parse entities`` is ``parse_error``). A failure is ``failed`` with exit 1, which the
watchdog reports (``notify_failed``; ``notify_missing`` when the day has no end line;
``notify_missed`` when a trading day has only ``too_late``). ``--dry-run`` prints each
message's caption, text and ``--- state`` line (after a ``message kind=<kind>`` line
when there are two; with ``--now``, the message as it was then: only the lists finished
by then) and sends nothing; ``--image-out <path>`` draws the pictures there too, each message's apart
(#1232): ``<stem>-short.png`` and ``<stem>-hold.png`` beside the path for one page each,
``<stem>-short-1.png``… for more, or ``card-short-1.png``… and ``card-hold-1.png``… in a
directory; with each page's size.

The time (``TIME_LIMIT_MINUTES``): the run's budget is shared by the messages in order,
each with a deadline that leaves the messages after it ``MESSAGE_RESERVE_SECONDS`` (one
drawing and one text attempt); an attempt, a retry's pause or a drawing that would end
past the message's deadline is not started (``no_time``: no picture, or the attempt's
reason).

Not through ``worker.job`` (#728 decision 6881879639): the run only reads the database and
sends its messages, so it needs neither the memory threshold nor the git check, and it runs
in maintenance mode too.

Only the standard library at the top: serve imports the log reading here
(``worker.notify_card`` is imported when the card is drawn).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import job

TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
CHAT_ENV = "TELEGRAM_CHAT_ID"
API_BASE = "https://api.telegram.org"
LOCK = "notify"
LOG_PREFIX = "notify"
# serve's trigger (Monday to Friday) and the end of its catch-up: a message after the close
# is of no use for the day.
# app.ai_list.SEND_CUTOFF (a list done after it is 補跑, #1603) is this time;
# test_briefing locks the two together.
SEND_TIME = (8, 45)
CATCH_UP_END = (13, 30)
TIMEOUT_SECONDS = 20.0
# The PNG is a few hundred KB (#754 AC-1): more room for the upload.
PHOTO_TIMEOUT_SECONDS = 30.0
# An album (#1178): ALBUM_PAGE_SECONDS more a photo after the first, at most
# ALBUM_TIMEOUT_MAX_SECONDS (10 picks are 3 pages, a page of the 11/30 card about 200 KB).
ALBUM_PAGE_SECONDS = 5.0
ALBUM_TIMEOUT_MAX_SECONDS = 45.0
RETRY_DELAY_SECONDS = 30.0
ATTEMPTS = 2
# A 429 asking to wait longer is not waited for (the run records failed).
RETRY_AFTER_MAX_SECONDS = 60.0
# serve's backstop adds its own 5 minutes. The worst run (#754, #1178): drawing every page
# within 30 s (RENDER_TIMEOUT_SECONDS, all pages together), two album attempts of at most
# 45 s (ALBUM_TIMEOUT_MAX_SECONDS) with a pause of up to 60 s (a 429's retry_after), then
# two text attempts of 20 s with the same pause: 30 + 45 + 60 + 45 + 20 + 60 + 20 = 280 s,
# inside 5 minutes (one page: 30 s photo attempts instead, 250 s).
TIME_LIMIT_MINUTES = 5.0
# The two messages share those minutes (#1232): the run's budget leaves serve some
# seconds, and each message's deadline leaves each later one a drawing
# (CARD_SECONDS, notify_card.RENDER_TIMEOUT_SECONDS) and one text attempt.
TIME_MARGIN_SECONDS = 20.0
CARD_SECONDS = 30.0
MESSAGE_RESERVE_SECONDS = CARD_SECONDS + TIMEOUT_SECONDS
NO_TIME = "no_time"
# Telegram's limit for one message's text.
MAX_CHARS = 4096
LOG_RETENTION_DAYS = 90
SENT = "sent"
NOT_CONFIGURED = "not_configured"
FAILED = "failed"
SKIPPED = "skipped"
# The outcomes after which the day needs no run any more (serve's catch-up).
# not_configured is not one (#728 review 6882303076): a token set before 13:30 is caught up
# the same day.
DONE_RESULTS = (SENT, "skipped reason=non_trading_day")
RESULT_LINE = re.compile(r"^--- result status=(\S+)(?: reason=(\S+))?")
SENT_LINE = re.compile(r"^--- sent kind=(\S+)")
TOKEN_SHAPE = re.compile(r"\d{3,}:[A-Za-z0-9_-]{20,}")
WEEKDAYS = "一二三四五六日"
# The today page's short names (frontend candidates.ts OVERNIGHT_US_LABELS).
US_LABELS = {"SPX": "S&P 500", "IXIC": "NASDAQ", "DJI": "道瓊", "SOX": "費半"}
US_FRESH = ("latest", "us_market_closed")
US_REASONS = {"not_collected": "未取得", "fetch_failed": "抓取失敗"}
# The card (#742): the indent (U+3000, a full-width space), the minus sign (U+2212) and
# the US marks.
INDENT = "　"
MINUS = "−"
US_MARKS = {"up": "🔴", "down": "🟢", "flat": "⚪"}
PARSE_MODE = "HTML"
# The two lists (#1232, #1223 Q12 A), in the order their messages go: the short list
# first. The words (#1146; app.ai_list, UI_COPY_SPEC §10 AI 名單).
SHORT = "short"
HOLD = "hold"
KINDS = (SHORT, HOLD)
AI_LIST_TITLES = {SHORT: "AI 短線名單", HOLD: "AI 持有名單"}
AI_LIST_MARK = "AI 推論，未經驗證"
# The short list's line under its title (app.ai_list.SHORT_NOTE, #1223 Q13 A).
SHORT_NOTE = "短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示"
AI_LIST_MISSING = {kind: f"尚無 {title}" for kind, title in AI_LIST_TITLES.items()}
LEVELS_FAILED = "價位未通過核對，未顯示"
# The list could not be read or shaped (as #1042 review 7198038610, 1): its message (and
# the US block) still goes.
AI_UNREADABLE = {kind: f"{title}無法讀取" for kind, title in AI_LIST_TITLES.items()}
AI_ERROR = "error"
RULE_LIST_MISSING = "（規則名單：無資料）"
AI_MAX_SECTORS = 5
GAPS_HEAD = "缺漏："
# The send record waits this long for another writer (#1603), not the engine's 30 s.
RECORD_BUSY_TIMEOUT_MS = 5000
# Telegram's 400 for a text its HTML parser refuses.
PARSE_ERROR_TEXT = "can't parse entities"


# --- the record --------------------------------------------------------------------


def log_path(log_dir: Path, day: date) -> Path:
    return log_dir / f"{LOG_PREFIX}-{day:%Y%m%d}.log"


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


def day_sent_kinds(log_dir: Path, day: date) -> set[str]:
    """The lists whose message the day's log has as sent (``--- sent kind=``)."""

    try:
        text = log_path(log_dir, day).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {
        match.group(1) for line in text.splitlines() if (match := SENT_LINE.match(line))
    }


def day_done(log_dir: Path, day: date) -> bool:
    """Whether the day's message needs no run any more (serve's catch-up reads it)."""

    return any(result in DONE_RESULTS for result in day_results(log_dir, day))


def mask(text: str, token: str | None) -> str:
    """TEXT with the token, and anything shaped like a bot token, replaced."""

    if token:
        text = text.replace(token, "<token>")
    return TOKEN_SHAPE.sub("<token>", text)


# --- the message --------------------------------------------------------------------


def esc(value: Any) -> str:
    """Data text for Telegram's HTML (``&``, ``<``, ``>``; quotes need none outside tags)."""

    return html.escape(str(value), quote=False)


def bold(text: str) -> str:
    return f"<b>{text}</b>"


def day_label(day: date | str) -> str:
    """「11/16（一）」: the card's date."""

    if isinstance(day, str):
        day = date.fromisoformat(day)
    return f"{day:%m/%d}（{WEEKDAYS[day.weekday()]}）"


def price(value: Any) -> str:
    return f"{value:,.2f}"


def _is_price(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value
        and value > 0
    )


def level_parts(levels: dict[str, Any]) -> tuple[str, str, str] | None:
    """The rule's entry, stop and target (the today page's rules, frontend entryPlan.ts),
    a pullback's entry 「X～Y」; None when they are incomplete."""

    stop, target = levels.get("invalid_price"), levels.get("target_1")
    if _is_price(stop) and _is_price(target):
        if levels.get("entry_type") == "breakout":
            entry = levels.get("entry")
            if entry is None:
                entry = (levels.get("entry_zone") or {}).get("low")
            if _is_price(entry) and stop < entry < target:
                return price(entry), price(stop), price(target)
        elif levels.get("entry_type") == "pullback":
            zone = levels.get("entry_zone") or {}
            low, high = zone.get("low"), zone.get("high")
            if _is_price(low) and _is_price(high) and low <= high and stop < target:
                return f"{price(low)}～{price(high)}", price(stop), price(target)
    return None


@dataclass(frozen=True)
class UsRow:
    """One US index: its close, change and tone, or no close and the reason in NOTE."""

    label: str
    close: str | None
    change: str = ""
    tone: str | None = None  # up, down, flat; None when the change is unknown
    note: str = (
        ""  # 「（09/03 收盤） 非最新」, or 「無資料（抓取失敗）」 without a close
    )
    # 「（12/24 資料有誤）」 (#1888), after NOTE; the card's own line.
    wrong: str = ""


@dataclass(frozen=True)
class UsView:
    missing: str | None  # 「無資料（美股尚未更新）」 when no index has a close
    status: str = ""  # 美股休市, 美股尚未更新
    closed: str = ""  # 「（09/04 收盤）」 when the indexes share one close date
    rows: tuple[UsRow, ...] = ()
    source: str | None = None


@dataclass(frozen=True)
class Pick:
    """One pick of the AI list as the text and the card show it (raw text: each
    escapes): 「1. 1477 聚陽」, 「突破｜把握中」, its levels line (or the sentence in
    their place), the corporate-action note and its first reason."""

    rank: int
    name: str
    method: str
    levels: str
    shown: bool = True  # False: the levels failed a check or are past their validity
    note: str | None = None
    reason: str | None = None

    @property
    def head(self) -> str:
        return f"{self.rank}. {self.name}"

    @property
    def level_lines(self) -> tuple[str, ...]:
        """The card's levels on two lines (PR #1153 review 1: one line is cut at 448 px):
        the entry, then 「停損 …｜目標 …｜RR …」; the sentence in their place on one."""

        if not self.shown:
            return (self.levels,)
        entry, _, rest = self.levels.partition("｜")
        return (entry, rest) if rest else (entry,)


@dataclass(frozen=True)
class AiList:
    """The day's AI list as the message shows it (#1146, ``app.ai_list.view``)."""

    status: str  # done, missing, error
    session_date: date | None = None
    kind: str = HOLD  # short, hold (#1232)
    # The day's state line (#1603, ``headline``): before the title when the list is not
    # the day's, 「AI 持有名單 今日失敗：呼叫逾時；以下是舊單，非今日訊號（11/27）」; without a
    # briefing, #1146's 「今天的 AI 名單沒有產出（呼叫逾時）；以下是 11/27 的名單」.
    failure: str | None = None
    line: str | None = None  # missing, error: the one line instead of the list
    error: str | None = None  # error: the exception's type, for the log
    meta: str = ""  # 「模型 claude-sonnet-5-5・提示 ai_short_v1・短線到期 09/11」
    market: str | None = None  # 「中性（把握低）」
    market_reason: str | None = None
    sectors: str | None = None  # 「PCB 可能正向、金融 可能負向」
    sector_items: tuple[str, ...] = ()  # each 「PCB 可能正向」: the card's lines
    picks: tuple[Pick, ...] = ()
    empty: str | None = None  # 「今天 AI 沒有列股票：…」
    # The day's state (#1603, app.ai_list.briefing): 今日新單, 今日無推薦, 補跑,
    # 今日失敗, 今日未產出; None from a reading without it.
    state: str | None = None
    # 「舊單，非今日訊號（12/14）」 when the list shown is not today's.
    stale: str | None = None
    # What the send record keeps of the list (``record_fields``).
    record: dict[str, Any] | None = None

    @property
    def done(self) -> bool:
        return self.status == "done"

    @property
    def name(self) -> str:
        """「AI 短線名單」, 「AI 持有名單」."""

        return AI_LIST_TITLES.get(self.kind, AI_LIST_TITLES[HOLD])

    @property
    def note(self) -> str | None:
        """The short list's line under its title (#1223 Q13 A); None for the hold list."""

        return SHORT_NOTE if self.kind == SHORT and self.done else None

    @property
    def title(self) -> str:
        """「AI 短線名單 2026/11/27（五）開盤前」 (raw)."""

        if self.session_date is None:
            return self.name
        day = self.session_date
        return f"{self.name} {day:%Y/%m/%d}（{WEEKDAYS[day.weekday()]}）開盤前"


def _first(reasons: Any) -> str | None:
    for reason in reasons or []:
        text = (reason.get("text") or "").strip()
        if text:
            return text
    return None


def _num(value: Any) -> str:
    return price(value) if _is_price(value) else "—"


def pick_levels(levels: dict[str, Any]) -> str:
    """「進場 站上 233.00（不追 236.50）｜停損 226.00｜目標 243.50／254.50｜RR 1.50」;
    a pullback's 「進場區 44.40～46.05」 (the page's words, UI_COPY_SPEC §10 AI 名單)."""

    entry = levels.get("entry") or {}
    low, high = entry.get("low"), entry.get("high")
    if entry.get("type") == "breakout":
        head = f"進場 站上 {_num(low)}"
        if _is_price(high) and high != low:
            head += f"（不追 {_num(high)}）"
    else:
        head = f"進場區 {_num(low)}～{_num(high)}"
    target = _num(levels.get("target_1"))
    if _is_price(levels.get("target_2")):
        target += f"／{_num(levels['target_2'])}"
    parts = [head, f"停損 {_num(levels.get('stop'))}", f"目標 {target}"]
    ratio = levels.get("risk_reward")
    if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
        parts.append(f"RR {ratio:.2f}")
    return "｜".join(parts)


def _pick(pick: dict[str, Any], list_date: date) -> Pick:
    name = f"{pick.get('symbol', '')} {pick.get('name') or ''}".strip()
    method = "｜".join(
        part for part in (pick.get("setup_text"), pick.get("confidence_text")) if part
    )
    levels = pick.get("levels")
    if levels:
        line, shown = pick_levels(levels), True
    else:
        line = pick.get("expired_text") or pick.get("levels_text") or LEVELS_FAILED
        shown = False
    note = None
    if shown and pick.get("corporate_action_on_session"):
        note = f"（除權息，價位以 {list_date:%m/%d} 為基準）"
    return Pick(
        rank=int(pick.get("rank") or 0),
        name=name,
        method=method,
        levels=line,
        shown=shown,
        note=note,
        reason=_first(pick.get("reasons")),
    )


def ai_list(reading: dict[str, Any] | None, kind: str = HOLD) -> AiList:
    """The message's KIND list from ``app.ai_list.view``. Never raises: a reading of
    another shape is the one line 「AI 短線名單無法讀取」, and the message still goes
    (as #1042 review 7198038610, 1)."""

    if kind not in AI_LIST_TITLES:
        kind = HOLD
    try:
        return _ai_list(reading, kind)
    except Exception as exc:
        return AiList(
            AI_ERROR, kind=kind, line=AI_UNREADABLE[kind], error=type(exc).__name__
        )


def _failure(
    failure: dict[str, Any] | None, shown: date | None, today: date, kind: str = HOLD
) -> str | None:
    if not failure:
        return None
    day = date.fromisoformat(failure["session_date"])
    who = "今天" if day == today else f"{day:%m/%d} "
    why = failure.get("reason_text") or "其他原因"
    head = f"{who}的 {AI_LIST_TITLES[kind]}沒有產出（{why}）"
    return f"{head}；以下是 {shown:%m/%d} 的名單" if shown else head


def headline(brief: dict[str, Any], kind: str = HOLD) -> str:
    """The message's first line from the day's state (#1603, ``app.ai_list.briefing``):
    「AI 短線名單 今日新單・生成 08:23・基準日 12/16」, 「AI 短線名單 今日失敗：呼叫出錯；以下是舊單，
    非今日訊號（12/14）」."""

    parts = [f"{AI_LIST_TITLES[kind]} {brief.get('text') or brief.get('state_text')}"]
    if brief.get("generated_text"):
        parts.append(f"生成 {brief['generated_text']}")
    if brief.get("list_date"):
        parts.append(f"基準日 {date.fromisoformat(brief['list_date']):%m/%d}")
    line = "・".join(parts)
    stale = brief.get("stale") or {}
    if stale.get("text"):
        line += f"；以下是{stale['text']}"
    return line


def _reason_texts(reasons: Any) -> list[str]:
    return [
        text
        for reason in reasons or []
        if isinstance(reason, dict) and (text := (reason.get("text") or "").strip())
    ]


def record_fields(reading: dict[str, Any]) -> dict[str, Any]:
    """What the send record keeps of a list (#1603): the reading shown and the day's
    own, its prompt version, model and input snapshot, each pick's reasons."""

    brief = reading.get("briefing") or {}
    stale = brief.get("stale") or {}
    reading_id = reading.get("reading_id")
    return {
        "briefing_state": brief.get("state"),
        "stale_date": stale.get("session_date"),
        "reading_id": reading_id,
        "day_reading_id": brief.get("reading_id"),
        "prompt_version": reading.get("prompt_version") if reading_id else None,
        "llm_model": reading.get("llm_model"),
        "input_hash": reading.get("input_hash"),
        "input_location": f"ai_list_readings:{reading_id}.input_json"
        if reading_id
        else None,
        "picks": [
            {
                "rank": pick.get("rank"),
                "symbol": pick.get("symbol"),
                "name": pick.get("name"),
                "reasons": _reason_texts(pick.get("reasons")),
            }
            for pick in reading.get("picks") or []
        ],
    }


def _ai_list(reading: dict[str, Any] | None, kind: str = HOLD) -> AiList:
    if reading is None:
        return AiList("missing", kind=kind, line=AI_LIST_MISSING[kind])
    status = reading.get("status")
    if status == AI_ERROR:
        return AiList(
            AI_ERROR, kind=kind, line=AI_UNREADABLE[kind], error=reading.get("error")
        )
    today = date.fromisoformat(reading["today"])
    brief = reading.get("briefing")
    state = brief.get("state_text") if brief else None
    stale = ((brief or {}).get("stale") or {}).get("text")
    record = record_fields(reading)
    if status != "done":
        failure = (
            headline(brief, kind)
            if brief
            else _failure(reading.get("failure"), None, today, kind)
        )
        return AiList(
            "missing",
            kind=kind,
            failure=failure,
            line=None if failure else AI_LIST_MISSING[kind],
            state=state,
            record=record,
        )
    session = date.fromisoformat(reading["session_date"])
    list_date = date.fromisoformat(reading["list_date"])
    meta = f"模型 {reading.get('llm_model') or '未記錄'}・提示 {reading.get('prompt_version')}"
    if kind == SHORT and reading.get("horizon_text"):
        meta += f"・{reading['horizon_text']}"
    market = reading.get("market") or {}
    stance = market.get("stance_text") or "—"
    confidence = market.get("confidence_text")
    items = tuple(
        f"{sector.get('name') or ''} {sector.get('direction_text') or ''}".strip()
        for sector in (reading.get("sectors") or [])[:AI_MAX_SECTORS]
    )
    sectors = "、".join(items)
    return AiList(
        "done",
        session_date=session,
        kind=kind,
        failure=headline(brief, kind)
        if brief
        else _failure(reading.get("failure"), session, today, kind),
        meta=meta,
        market=f"{stance}（{confidence}）" if confidence else stance,
        market_reason=_first(market.get("reasons")),
        sectors=sectors or None,
        sector_items=items,
        picks=tuple(_pick(pick, list_date) for pick in reading.get("picks") or []),
        empty=reading.get("empty_text"),
        state=state,
        stale=stale,
        record=record,
    )


def pick_lines(pick: Pick, reason: bool = True) -> list[str]:
    """The text's lines of one pick: the bold head and its method, the levels (with
    the corporate-action note), the first reason when REASON."""

    head = bold(esc(pick.head)) + (f"｜{esc(pick.method)}" if pick.method else "")
    lines = [head, f"{INDENT}{esc(pick.levels)}{esc(pick.note or '')}"]
    if reason and pick.reason:
        lines.append(f"{INDENT}{esc(pick.reason)}")
    return lines


def ai_list_lines(
    ai: AiList, shown: int, reasons: int, gaps: str | None = None
) -> list[str]:
    """The text's AI list: its title with the date and the mark, the model line, 大盤
    and 族群, then the first SHOWN picks, the first REASONS of them with a reason.
    The day's state line (#1603) is under the title (and the short list's line) for
    today's own list, and first
    (before the old list's title) when the list is not today's; GAPS, the 缺漏 line,
    right under it."""

    lines = []
    head = [esc(ai.failure)] if ai.failure else []
    if gaps:
        head.append(f"⚠️ {esc(gaps)}")
    if not ai.done or ai.stale or not ai.state:
        lines += head
        head = []
    if not ai.done:
        if ai.line:
            lines.append(esc(ai.line))
        return lines
    lines.append(f"📋 {bold(esc(ai.title))} · {AI_LIST_MARK}")
    if ai.note:
        # The short list's second line (#1223 Q13 A).
        lines.append(esc(ai.note))
    lines += head
    lines.append(esc(ai.meta))
    market = f"{bold('大盤')} {esc(ai.market)}"
    if ai.market_reason:
        market += f"：{esc(ai.market_reason)}"
    lines.append(market)
    if ai.sectors:
        lines.append(f"{bold('族群')}：{esc(ai.sectors)}")
    if ai.empty:
        lines.append(esc(ai.empty))
    for index, pick in enumerate(ai.picks[:shown]):
        lines += pick_lines(pick, reason=index < reasons)
    if shown < len(ai.picks):
        lines.append(f"另 {len(ai.picks) - shown} 檔見今日名單頁")
    return lines


@dataclass(frozen=True)
class Content:
    """One of the day's messages, read once (#754): the text and the card are drawn
    from it. US is the overnight block of the first message (None in the others);
    SHOW_RULE puts the rule list's line in (the hold list's message, #1232)."""

    today: date
    ai: AiList
    us: UsView | None
    # The background rule list of D - 1 (#1142 3/4 Q3-5 A): one line of its count;
    # None when it was not computed.
    rule_count: int | None = None
    show_rule: bool = True
    # The morning's gaps (#1603, ``worker.preopen.day_gaps``): the model and the
    # sources 08:20 found wanting, each one item of the 缺漏 line.
    gaps: tuple[str, ...] = ()

    @property
    def gaps_line(self) -> str | None:
        """「缺漏：模型 未登入；日 K 12/15（應為 12/16）」; None without gaps."""

        return f"{GAPS_HEAD}{'；'.join(self.gaps)}" if self.gaps else None

    @property
    def rule_line(self) -> str:
        if self.rule_count is None:
            return RULE_LIST_MISSING
        return f"（規則名單 {self.rule_count} 檔見今日名單頁）"


def _change(index: dict[str, Any]) -> tuple[str, str | None]:
    """The change and its tone: up, down, flat (the Taiwan colours); none when it is
    unknown."""

    value = index.get("change_pct")
    if not isinstance(value, (int, float)) or value != value:
        return "—", None
    pct = round(value * 100, 2)
    if pct > 0:
        return f"+{pct:.2f}%", "up"
    if pct < 0:
        return f"{MINUS}{-pct:.2f}%", "down"
    return "0.00%", "flat"


def _close_label(day: date | str) -> str:
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return f"（{day:%m/%d} 收盤）"


def _rejected_note(index: dict[str, Any]) -> str:
    """「（12/24 資料有誤）」: the days whose row was left out (#1888), else nothing."""

    days = [date.fromisoformat(day) for day in index.get("rejected_dates") or []]
    return f"（{'、'.join(f'{day:%m/%d}' for day in days)} 資料有誤）" if days else ""


def _source(indexes: list[dict[str, Any]]) -> str | None:
    """「FinMind」: each source's name once (the label's first word, no series)."""

    names: list[str] = []
    for index in indexes:
        label = ((index.get("source") or {}).get("label") or "").strip()
        name = label.split()[0] if label else ""
        if name and name not in names:
            names.append(name)
    return "；".join(names) or None


def us_view(indexes: list[dict[str, Any]]) -> UsView:
    """The 隔夜美股 block, by the today page's rules (frontend overnightUsView)."""

    available = [
        index
        for index in indexes
        if index.get("status") == "available" and _is_price(index.get("close"))
    ]
    fresh = [index for index in available if index.get("freshness") in US_FRESH]
    if not available:
        return UsView(missing="無資料（美股尚未更新）")
    days = sorted({index["trading_date"] for index in available})
    status = ""
    if not fresh:
        status = "美股尚未更新"
    elif all(index.get("freshness") == "us_market_closed" for index in fresh):
        status = "美股休市"
    rows = []
    for index in indexes:
        label = US_LABELS.get(index.get("symbol"), index.get("name") or "")
        if index not in available:
            reason = US_REASONS.get(index.get("reason"), "未取得")
            rows.append(UsRow(label, None, note=f"無資料（{reason}）"))
            continue
        change, tone = _change(index)
        note = _close_label(index["trading_date"]) if len(days) > 1 else ""
        if fresh and index.get("freshness") == "stale":
            note += " 非最新"
        rows.append(
            UsRow(
                label,
                price(index["close"]),
                change,
                tone,
                note,
                _rejected_note(index),
            )
        )
    return UsView(
        missing=None,
        status=status,
        closed=_close_label(days[0]) if len(days) == 1 else "",
        rows=tuple(rows),
        source=_source(available),
    )


def us_lines(view: UsView) -> list[str]:
    """The text's 隔夜美股 block."""

    title = f"🌎 {bold('隔夜美股')}"
    if view.missing:
        return [f"{title}：{view.missing}"]
    head = title + (f" {view.status}" if view.status else "") + view.closed
    lines = [head]
    for row in view.rows:
        label = esc(row.label)
        if row.close is None:
            lines.append(f"{label}{INDENT}{row.note}")
            continue
        note = esc(row.note + row.wrong)
        line = f"{label}{INDENT}{row.close}{INDENT}{row.change}{note}"
        mark = US_MARKS.get(row.tone or "")
        lines.append(f"{mark} {line}" if mark else line)
    if view.source:
        lines.append(f"來源 {esc(view.source)}")
    return lines


def length(text: str) -> int:
    """TEXT's length as Telegram counts it at most: UTF-16 code units (an emoji is two),
    the tags and entities included."""

    return len(text.encode("utf-16-le")) // 2


def _rule_count(rule_listing: dict[str, Any] | None) -> int | None:
    rule_count = None
    if rule_listing is not None and rule_listing.get("status") != "not_computed":
        count = rule_listing.get("candidate_count")
        rule_count = (
            count if isinstance(count, int) and not isinstance(count, bool) else 0
        )
    return rule_count


def content(
    today: date,
    reading: dict[str, Any] | None,
    indexes: list[dict[str, Any]],
    rule_listing: dict[str, Any] | None = None,
    *,
    kind: str = HOLD,
    us: bool = True,
    show_rule: bool = True,
    gaps: tuple[str, ...] = (),
) -> Content:
    """One message from the API's shapes (``app.ai_list.view`` of KIND,
    ``foreign_indices`` when US, ``candidate_list`` for the rule list's count) and
    the morning's GAPS."""

    return Content(
        today=today,
        ai=ai_list(reading, kind),
        us=us_view(indexes) if us else None,
        rule_count=_rule_count(rule_listing),
        show_rule=show_rule,
        gaps=tuple(gaps),
    )


def contents(
    today: date,
    readings: dict[str, dict[str, Any] | None],
    indexes: list[dict[str, Any]],
    rule_listing: dict[str, Any] | None = None,
    gaps: tuple[str, ...] = (),
) -> tuple[Content, ...]:
    """The day's messages in the order of KINDS (#1232): the US block in the first,
    the rule list's line in the hold list's, the gaps in each."""

    return tuple(
        content(
            today,
            readings.get(kind),
            indexes,
            rule_listing,
            kind=kind,
            us=index == 0,
            show_rule=kind == HOLD,
            gaps=gaps,
        )
        for index, kind in enumerate(KINDS)
    )


def text(card: Content) -> str:
    """The text message (Telegram HTML), at most MAX_CHARS with its tags (3/4): the
    picks' reasons go first, from the last pick up, then the picks from the last,
    with 「另 N 檔見今日名單頁」."""

    shown = reasons = len(card.ai.picks)
    bottom = [card.rule_line] if card.show_rule else []
    if card.us is not None:
        bottom += ["", *us_lines(card.us)]
    while True:
        lines = ai_list_lines(card.ai, shown, reasons, card.gaps_line)
        message_text = "\n".join([*lines, *bottom])
        if length(message_text) <= MAX_CHARS or shown == 0:
            return message_text[:MAX_CHARS]
        if reasons > 0:
            reasons -= 1
        else:
            shown -= 1


def caption(card: Content) -> str:
    """The photo's one line (Telegram HTML): 「AI 短線名單 11/27（五）・3 檔・AI 推論，未經驗證」."""

    ai = card.ai
    if ai.state:
        # The day's state first (#1603): today's date, never the old list's.
        title = bold(f"{ai.name} {day_label(card.today)}")
        parts = [title, esc(ai.state)]
        if ai.stale:
            parts.append(esc(ai.stale))
        if ai.done:
            parts += [f"{len(ai.picks)} 檔", AI_LIST_MARK]
        return "・".join(parts)
    day = ai.session_date or card.today
    title = bold(f"{ai.name} {day_label(day)}")
    if not ai.done:
        return f"{title}・{esc(ai.failure or ai.line or AI_LIST_MISSING[ai.kind])}"
    parts = [title]
    if ai.session_date != card.today:
        parts.append(f"{ai.session_date:%m/%d} 的名單")
    parts += [f"{len(ai.picks)} 檔", AI_LIST_MARK]
    return "・".join(parts)


def compose(
    today: date,
    reading: dict[str, Any] | None,
    indexes: list[dict[str, Any]],
    rule_listing: dict[str, Any] | None = None,
) -> str:
    """The text message of the API's shapes (``content`` then ``text``): the hold
    list's, with the US block."""

    return text(content(today, reading, indexes, rule_listing))


# --- the database reads --------------------------------------------------------------


def _closed(db, day: date) -> bool:
    from sqlalchemy import select

    from app.models import TradingCalendarDay
    from app.trading_calendar import CALENDAR_EXCHANGE

    kind = db.scalar(
        select(TradingCalendarDay.kind).where(
            TradingCalendarDay.exchange == CALENDAR_EXCHANGE,
            TradingCalendarDay.calendar_date == day,
        )
    )
    return kind == "closed"


def is_trading_day(db, day: date) -> bool:
    """A weekday the stored calendar does not mark closed (unknown or missing: trading)."""

    return day.weekday() < 5 and not _closed(db, day)


def previous_session(db, day: date) -> date:
    """The weekday before DAY that the stored calendar does not mark closed."""

    cursor = day - timedelta(days=1)
    for _ in range(31):
        if is_trading_day(db, cursor):
            return cursor
        cursor -= timedelta(days=1)
    return cursor


def read(
    db, today: date, gaps: tuple[str, ...] = (), as_of: datetime | None = None
) -> tuple[Content, ...]:
    """Today's messages from the database (each AI list of today, or the list of
    that kind before it with the reason today has none, the overnight US indexes and
    the count of the rule list of D - 1), read once for the cards and the texts, with
    the morning's GAPS. A list that cannot be read is its message's one line; the
    others are read. AS_OF (an aware time: the dry run's --now, a replay #1603)
    reads only the lists finished by then."""

    from app.ai_list import view as ai_list_view
    from app.candidate_view import candidate_list
    from app.market_overview import foreign_indices

    try:
        listing = candidate_list(db, previous_session(db, today), limit=1)
    except Exception:
        # Only its count is sent (PR #1153 review, suggestion 1): 「（規則名單：無資料）」.
        db.rollback()
        listing = None
    indexes = foreign_indices(db, today.isoformat())
    readings: dict[str, dict[str, Any] | None] = {}
    for kind in KINDS:
        try:
            readings[kind] = ai_list_view(
                db,
                session_date=today,
                today=today,
                kind=kind,
                as_of=_utc_naive(as_of) if as_of else None,
            )
        except Exception as exc:
            # The other list and the US indexes go without it (as #1042 review
            # 7198038610, 1).
            db.rollback()
            readings[kind] = {"status": AI_ERROR, "error": type(exc).__name__}
    return contents(today, readings, indexes, listing, gaps)


def _utc_naive(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def day_gaps(log_dir: Path, day: date) -> tuple[str, ...]:
    """The 缺漏 line's items from 08:20's check of DAY (``worker.preopen.day_gaps``)."""

    from .preopen import day_gaps as preopen_gaps

    return preopen_gaps(log_dir, day)


def messages(db, today: date) -> list[str]:
    """Today's text messages from the database, in the order they go."""

    return [text(card) for card in read(db, today)]


# --- sending -------------------------------------------------------------------------


def configured(environ=os.environ) -> bool:
    return bool(
        environ.get(TOKEN_ENV, "").strip() and environ.get(CHAT_ENV, "").strip()
    )


def private_chat_id(value: str) -> int | None:
    """The chat id when it is a private chat's (a positive integer), else None."""

    value = value.strip()
    return int(value) if value.isdigit() and int(value) > 0 else None


def _attempt(token: str, chat_id: int, text: str) -> tuple[bool, str, float | None]:
    """One sendMessage (``_post``)."""

    body = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": PARSE_MODE,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    return _post(token, "sendMessage", body, "application/json", TIMEOUT_SECONDS)


def multipart(
    fields: dict[str, str], files: dict[str, tuple[str, str, bytes]]
) -> tuple[bytes, str]:
    """A multipart/form-data body and its Content-Type: FIELDS as text, FILES as
    (file name, content type, bytes)."""

    boundary = f"stock-lab-{uuid.uuid4().hex}"
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            + value.encode("utf-8")
            + b"\r\n"
        )
    for name, (filename, kind, data) in files.items():
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}";'
                f' filename="{filename}"\r\nContent-Type: {kind}\r\n\r\n'
            ).encode()
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _attempt_photo(
    token: str, chat_id: int, photo: bytes, caption_text: str
) -> tuple[bool, str, float | None]:
    """One sendPhoto (``_post``): the PNG as ``photo`` with its one-line caption."""

    body, kind = multipart(
        {"chat_id": str(chat_id), "caption": caption_text, "parse_mode": PARSE_MODE},
        {"photo": ("card.png", "image/png", photo)},
    )
    return _post(token, "sendPhoto", body, kind, PHOTO_TIMEOUT_SECONDS)


def album_timeout(count: int) -> float:
    """The upload's time for an album of COUNT photos (#1178): see TIME_LIMIT_MINUTES."""

    return min(
        PHOTO_TIMEOUT_SECONDS + ALBUM_PAGE_SECONDS * max(count - 1, 0),
        ALBUM_TIMEOUT_MAX_SECONDS,
    )


def album_media(count: int, caption_text: str) -> str:
    """sendMediaGroup's ``media`` (#1178): a JSON array of COUNT photos, each the part
    ``attach://page<k>``; the caption and its parse mode on the first only (Telegram
    shows the first's as the album's)."""

    media: list[dict[str, Any]] = []
    for number in range(1, count + 1):
        item: dict[str, Any] = {"type": "photo", "media": f"attach://page{number}"}
        if number == 1:
            item.update(caption=caption_text, parse_mode=PARSE_MODE)
        media.append(item)
    return json.dumps(media, ensure_ascii=False)


def _attempt_album(
    token: str, chat_id: int, photos: list[bytes], caption_text: str
) -> tuple[bool, str, float | None]:
    """One sendMediaGroup (``_post``): the PNGs as ``page1``… with the caption on the
    first."""

    body, kind = multipart(
        {"chat_id": str(chat_id), "media": album_media(len(photos), caption_text)},
        {
            f"page{number}": (f"card-{number}.png", "image/png", photo)
            for number, photo in enumerate(photos, start=1)
        },
    )
    return _post(token, "sendMediaGroup", body, kind, album_timeout(len(photos)))


def _photo_size(result: dict[str, Any]) -> str:
    """「1280x2370」: the largest size Telegram keeps of a sent photo (#754)."""

    photo = result.get("photo")
    # Any other shape: the photo was sent all the same, only its size is unknown.
    sizes = [
        size
        for size in (photo if isinstance(photo, list) else [])
        if isinstance(size, dict)
        and isinstance(size.get("width"), int)
        and isinstance(size.get("height"), int)
    ]
    if not sizes:
        return ""
    largest = max(sizes, key=lambda size: size["width"] * size["height"])
    return f"{largest['width']}x{largest['height']}"


def _post(
    token: str, method: str, data: bytes, kind: str, timeout: float
) -> tuple[bool, str, float | None]:
    """One Bot API request: (ok, message id or reason, seconds before a retry or None).
    A sent photo's id is followed by ``photo=<width>x<height>``, the largest size kept; an
    album's ids (``11,12,13``) by ``photos=<w>x<h>,…``, each photo's.

    Retried (#728 review 6882303076): a connection or read failure, a timeout, a 5xx, and
    a 429 within RETRY_AFTER_MAX_SECONDS of its ``retry_after``. A timeout or a cut
    connection after the request went out may have been delivered already, so the retry
    can send the message twice; the coordinator prefers a duplicate to a missing one.
    Not retried: any other 4xx (a wrong token or chat id stays wrong; a 400 ``can't parse
    entities`` is ``parse_error``, #742) and a 200 whose body does not say ok (the request
    was answered). Nothing here holds the URL.
    """

    request = urllib.request.Request(
        f"{API_BASE}/bot{token}/{method}",
        data=data,
        headers={"Content-Type": kind},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        answer: dict[str, Any] = {}
        try:
            loaded = json.loads(exc.read().decode("utf-8"))
            answer = loaded if isinstance(loaded, dict) else {}
        except Exception:  # the status alone is the reason then
            pass
        description = str(answer.get("description") or "")
        reason = f"http_{exc.code} {description}".strip()
        if exc.code == 400 and PARSE_ERROR_TEXT in description.lower():
            # The text, not the network (#742): the same text is refused again.
            return False, f"parse_error {reason}", None
        if exc.code >= 500:
            return False, reason, RETRY_DELAY_SECONDS
        if exc.code == 429:
            wait = (answer.get("parameters") or {}).get("retry_after")
            wait = (
                float(wait) if isinstance(wait, (int, float)) else RETRY_DELAY_SECONDS
            )
            if wait <= RETRY_AFTER_MAX_SECONDS:
                return False, reason, max(wait, 0.0)
            return False, f"{reason} retry_after={wait:g}", None
        return False, reason, None
    except urllib.error.URLError as exc:
        cause = exc.reason
        name = type(cause).__name__ if isinstance(cause, BaseException) else "URLError"
        return False, f"network:{name}", RETRY_DELAY_SECONDS
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        return False, f"network:{type(exc).__name__}", RETRY_DELAY_SECONDS
    except ValueError as exc:
        return False, f"bad_response:{type(exc).__name__}", None
    if not isinstance(body, dict) or body.get("ok") is not True:
        description = body.get("description") if isinstance(body, dict) else None
        return False, f"not_ok {description or ''}".strip(), None
    result = body.get("result") or {}
    if isinstance(result, list):
        # sendMediaGroup (#1178): one message a photo; each one's largest kept size.
        messages = [item for item in result if isinstance(item, dict)]
        ids = ",".join(str(item.get("message_id", "")) for item in messages)
        sizes = [_photo_size(item) or "unknown" for item in messages]
        if not any(size != "unknown" for size in sizes):
            return True, ids, None
        return True, f"{ids} photos={','.join(sizes)}", None
    if not isinstance(result, dict):
        return True, "", None
    detail = str(result.get("message_id", ""))
    size = _photo_size(result)
    return True, f"{detail} photo={size}" if size else detail, None


def send(
    token: str,
    chat_id: int,
    text: str,
    *,
    sleep: Callable[[float], None] | None = None,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Send TEXT; a retryable failure (``_attempt``) is tried once more."""

    return _retried(
        lambda: _attempt(token, chat_id, text),
        token,
        sleep,
        timeout=TIMEOUT_SECONDS,
        deadline=deadline,
    )


def send_photo(
    token: str,
    chat_id: int,
    photo: bytes,
    caption_text: str,
    *,
    sleep: Callable[[float], None] | None = None,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Send the PNG with its caption; retried as ``send`` is."""

    return _retried(
        lambda: _attempt_photo(token, chat_id, photo, caption_text),
        token,
        sleep,
        timeout=PHOTO_TIMEOUT_SECONDS,
        deadline=deadline,
    )


def send_album(
    token: str,
    chat_id: int,
    photos: list[bytes],
    caption_text: str,
    *,
    sleep: Callable[[float], None] | None = None,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Send the PNGs as one album with the caption on the first (#1178); retried as
    ``send`` is."""

    return _retried(
        lambda: _attempt_album(token, chat_id, photos, caption_text),
        token,
        sleep,
        timeout=album_timeout(len(photos)),
        deadline=deadline,
    )


def seconds() -> float:
    """The run's clock for the deadlines (monotonic)."""

    return time.monotonic()


def _retried(
    call: Callable[[], tuple[bool, str, float | None]],
    token: str,
    sleep: Callable[[float], None] | None,
    *,
    timeout: float = 0.0,
    deadline: float | None = None,
) -> dict[str, Any]:
    """CALL, once more after a retryable failure. With DEADLINE (``seconds``), an
    attempt that could end past it (TIMEOUT) is not started, nor a retry's pause:
    ``no_time`` is the reason then."""

    reasons = []
    attempts = 0
    wait: float | None = 0.0
    for attempt in range(1, ATTEMPTS + 1):
        if deadline is not None and seconds() + (wait or 0.0) + timeout > deadline:
            reasons.append(NO_TIME)
            break
        if wait:
            (sleep or time.sleep)(wait)
        attempts = attempt
        ok, detail, wait = call()
        if ok:
            return {"status": SENT, "attempts": attempt, "message_id": detail}
        reasons.append(mask(detail, token))
        if wait is None or attempt == ATTEMPTS:
            break
    return {"status": FAILED, "attempts": attempts, "reasons": reasons}


# --- the command ---------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run", action="store_true", help="只印出這天會送的內容，不送、不寫日誌"
    )
    mode.add_argument(
        "--send", action="store_true", help="送出（鎖、同一天不重送、日誌同排程）"
    )
    mode.add_argument(
        "--preview-flow",
        action="store_true",
        help=(
            "只印出「盤前資金流向」樣張（#1605，docs/spec/briefing_flow.md）與這天現行"
            "通知的內容並列；不送、不寫日誌，08:45 的發送不讀它"
        ),
    )
    parser.add_argument("--date", help="台北日 YYYY-MM-DD（預設 --now 的台北日）")
    parser.add_argument(
        "--now",
        help="時間注入（serve 的 --now）：ISO 8601，沒有時區時為台北時間；預設現在",
    )
    parser.add_argument(
        "--trigger",
        choices=job.TRIGGERS,
        default="manual",
        help=(
            "scheduler 只在台北 08:45～13:30 送，其他時刻記 skipped reason=too_late"
            "（預設 manual，任何時刻都送）"
        ),
    )
    parser.add_argument("--log-dir", help="日誌目錄；預設 <資料目錄>/logs")
    parser.add_argument(
        "--image-out",
        help=(
            "配 --dry-run：把兩則的圖片卡片各畫成 PNG（不送）；一頁寫成這個路徑旁邊的"
            " <檔名>-short.png、<檔名>-hold.png，多頁寫成 <檔名>-short-1.png…；"
            "給目錄時寫成目錄裡的 card-short-1.png…、card-hold-1.png…。"
            "配 --preview-flow：畫樣張的卡片草稿，寫成 <檔名>-flow-<n>.png 與同名 .html；"
            "給目錄時寫成目錄裡的 flow-<n>.png"
        ),
    )
    parser.add_argument(
        "--json-out",
        help="只配 --preview-flow：把樣張的計算結果寫成 JSON（欄位見 docs/spec/briefing_flow.md）",
    )


def argument_problem(args: argparse.Namespace) -> str | None:
    preview = getattr(args, "preview_flow", False)
    if getattr(args, "image_out", None) and not (args.dry_run or preview):
        return "--image-out goes with --dry-run or --preview-flow only"
    if getattr(args, "json_out", None) and not preview:
        return "--json-out goes with --preview-flow only"
    if args.date:
        try:
            date.fromisoformat(args.date)
        except ValueError:
            return f"--date must be YYYY-MM-DD, got {args.date!r}"
    if args.now:
        try:
            datetime.fromisoformat(args.now)
        except ValueError:
            return f"--now must be an ISO 8601 time, got {args.now!r}"
    return None


def _clock(args: argparse.Namespace) -> datetime:
    """The Taipei time of the run: --now, else the real clock."""

    if not getattr(args, "now", None):
        return datetime.now(job.TAIPEI)
    moment = datetime.fromisoformat(args.now)
    return (moment if moment.tzinfo else moment.replace(tzinfo=job.TAIPEI)).astimezone(
        job.TAIPEI
    )


def _today(args: argparse.Namespace) -> date:
    return date.fromisoformat(args.date) if args.date else _clock(args).date()


def in_send_window(moment: datetime) -> bool:
    """Between SEND_TIME and CATCH_UP_END Taipei: when a scheduled run may send."""

    return SEND_TIME <= (moment.hour, moment.minute) < CATCH_UP_END


def _session():
    from app.db import SessionLocal

    return SessionLocal()


def _codes(outcome: dict[str, Any]) -> str:
    """Every attempt's reason, in order (#728 review 6882303076): http_401,network:… ."""

    return ",".join(item.split(" ", 1)[0] for item in outcome["reasons"]) or "unknown"


def draw(card: Content) -> tuple[Any | None, str | None]:
    """The card drawn (``notify_card.Drawing`` with a PNG for each page) and None, or None
    and the reason. Never raises (#754 review 6888784128): an import or any other error
    here is ``error:<type>``, and the text goes instead."""

    try:
        from .notify_card import render

        drawn = render(card)
    except Exception as exc:
        return None, f"error:{type(exc).__name__}"
    if drawn.reason is not None or not drawn.pages:
        return None, drawn.reason or "empty_png"
    return drawn, None


def image_paths(target: Path, count: int, kind: str | None = None) -> list[Path]:
    """Where ``--image-out`` writes COUNT pages: a directory gets ``card-1.png``…; a file
    path gets the one page, or ``<stem>-1<suffix>``… beside it. KIND's pages
    (#1232) are ``card-<kind>-1.png``… in a directory, ``<stem>-<kind><suffix>``
    (and ``-1``…) beside a file path."""

    if target.is_dir():
        stem = f"card-{kind}" if kind else "card"
        return [target / f"{stem}-{number}.png" for number in range(1, count + 1)]
    if kind:
        target = target.with_name(f"{target.stem}-{kind}{target.suffix or '.png'}")
    if count == 1:
        return [target]
    suffix = target.suffix or ".png"
    return [
        target.with_name(f"{target.stem}-{number}{suffix}")
        for number in range(1, count + 1)
    ]


def dry_run(args: argparse.Namespace, out=None) -> int:
    """Print the caption and the text; with --image-out, draw the card there too. Exit 1
    when the card was asked for and could not be drawn."""

    out = out or sys.stdout
    today = _today(args)
    gaps = day_gaps(_log_dir(args), today)
    # --now replays the message as it was then (#1603): the lists finished by then.
    as_of = _clock(args) if getattr(args, "now", None) else None
    with _session() as db:
        trading = is_trading_day(db, today)
        cards = read(db, today, gaps, as_of)
    print(f"configured={'yes' if configured() else 'no'}", file=out)
    if not trading:
        print(f"non_trading_day={today.isoformat()}（排程這天不送）", file=out)
    code = 0
    for card in cards:
        code = max(code, _dry_card(args, card, len(cards) > 1, out))
    return code


def _dry_card(args: argparse.Namespace, card: Content, named: bool, out) -> int:
    """One message of the dry run: ``message kind=<kind>`` when there are more (NAMED),
    the pages with --image-out, the caption and the text."""

    code = 0
    kind = card.ai.kind if named else None
    if kind:
        print(f"message kind={kind}", file=out)
    if getattr(args, "image_out", None):
        drawn, why = draw(card)
        if drawn is None:
            print(f"image=failed reason={why}", file=out)
            code = 1
        else:
            count = len(drawn.pages)
            paths = image_paths(Path(args.image_out), count, kind)
            for number, (page, path) in enumerate(zip(drawn.pages, paths), start=1):
                path.write_bytes(page.png)
                print(
                    f"image={path}"
                    + (f" page={number}/{count}" if count > 1 else "")
                    + f" width={page.width} height={page.height}"
                    f" bytes={len(page.png)}"
                    + (f" seconds={page.seconds}" if count == 1 else ""),
                    file=out,
                )
            if count > 1:
                print(f"images={count} seconds={drawn.seconds}", file=out)
    print(f"caption={caption(card)}", file=out)
    print(text(card), file=out)
    print(state_line(card), file=out, flush=True)
    return code


def _log_dir(args: argparse.Namespace) -> Path:
    return Path(
        os.path.abspath(
            getattr(args, "log_dir", None) or job.resolve_data_dir(None) / "logs"
        )
    )


def state_line(card: Content) -> str:
    """「--- state kind=short state=failed stale=2026-12-14 reading_id=41
    day_reading_id=45 picks=4 gaps=1」: what the message showed, for the log and the
    dry run (#1603)."""

    record = card.ai.record or {}
    fields = {
        "kind": card.ai.kind,
        "state": record.get("briefing_state") or card.ai.status,
        "stale": record.get("stale_date"),
        "reading_id": record.get("reading_id"),
        "day_reading_id": record.get("day_reading_id"),
        "prompt": record.get("prompt_version"),
        "input_hash": (record.get("input_hash") or "")[:12] or None,
        "picks": len(card.ai.picks),
        "gaps": len(card.gaps),
    }
    return "--- state " + " ".join(
        f"{key}={'none' if value is None else value}" for key, value in fields.items()
    )


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def card_digest(pages: list[bytes]) -> str | None:
    """The card's hash (#1603): each page's sha256 joined by commas, hashed again;
    None without a page."""

    if not pages:
        return None
    return digest(",".join(digest(page) for page in pages).encode("ascii"))


def send_row(
    run_id: str,
    card: Content,
    trigger: str,
    sent_at: datetime,
    *,
    ok: bool,
    summary: str,
    body: str,
    line: str,
    pages: list[bytes],
) -> dict[str, Any]:
    """The ``notify_sends`` row of one message (#1603)."""

    record = card.ai.record or {}
    mode = re.search(r"\bmode=(\S+)", summary) if ok else None
    stale = record.get("stale_date")
    return {
        "run_id": run_id,
        "session_date": card.today,
        "kind": card.ai.kind,
        "trigger": trigger,
        "outcome": SENT if ok else FAILED,
        "mode": mode.group(1) if mode else None,
        "detail": summary,
        "sent_at": sent_at,
        "message_text": body,
        "text_sha256": digest(body.encode("utf-8")),
        "caption": line,
        "card_sha256": card_digest(pages),
        "card_pages": len(pages),
        "briefing_state": record.get("briefing_state") or card.ai.status,
        "stale_date": date.fromisoformat(stale) if stale else None,
        "reading_id": record.get("reading_id"),
        "day_reading_id": record.get("day_reading_id"),
        "prompt_version": record.get("prompt_version"),
        "llm_model": record.get("llm_model"),
        "input_hash": record.get("input_hash"),
        "input_location": record.get("input_location"),
        "picks_json": record.get("picks") or [],
        "gaps_json": list(card.gaps),
    }


def write_send(db, row: dict[str, Any]) -> int:
    """Add one ``notify_sends`` row (never an update) and commit; its id."""

    from app.models import NotifySend

    record = NotifySend(**row)
    db.add(record)
    db.commit()
    return record.id


class _Run:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.today = _today(args)
        self.data_dir = job.resolve_data_dir(None)
        self.log_dir = Path(os.path.abspath(args.log_dir or self.data_dir / "logs"))
        self.run_id = uuid.uuid4().hex
        # The text, caption and card pages of the message being sent
        # (``_send_card``), for its record.
        self.body, self.line = "", ""
        self.pages: list[bytes] = []
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_path(self.log_dir, self.today)
        self.token = os.environ.get(TOKEN_ENV, "").strip()

    def log(self, text: str) -> None:
        with open(self.path, "a", encoding="utf-8", newline="") as log:
            log.write(mask(text, self.token) + "\n")

    def run(self) -> int:
        started = datetime.now(job.TAIPEI)
        lock = job.FileLock(job.lock_path(self.data_dir, LOCK))
        locked = lock.acquire()
        try:
            already = day_results(self.log_dir, self.today)
            self.log(
                f"===== {started.isoformat()} start job=notify trigger={self.args.trigger}"
                f" date={self.today.isoformat()} configured={'yes' if configured() else 'no'}"
            )
            try:
                code, result = self._run(locked, already)
            except Exception as exc:  # logged as the day's failure
                code, result = 1, f"status={FAILED} reason=error:{type(exc).__name__}"
            self.log(f"--- result {result}")
            finished = datetime.now(job.TAIPEI)
            self.log(
                f"===== {finished.isoformat()} end exit={code}"
                f" seconds={round((finished - started).total_seconds())}"
            )
        finally:
            lock.release()
            self._remove_old_logs()
        print(
            mask(f"notify {result} exit={code} log={self.path}", self.token), flush=True
        )
        return code

    def _run(self, locked: bool, already: list[str]) -> tuple[int, str]:
        if not locked:
            return 0, f"status={SKIPPED} reason=already_running"
        if SENT in already:
            return 0, f"status={SKIPPED} reason=already_sent"
        with _session() as db:
            if not is_trading_day(db, self.today):
                return 0, f"status={SKIPPED} reason=non_trading_day"
            if self.args.trigger == "scheduler":
                # The job's own rule, whatever APScheduler does with a missed 08:45 (a
                # host asleep at 08:45 runs it as it wakes, #728 review 6882303076): no
                # message of the morning after the close. After the trading-day check, so
                # that too_late marks a missed trading day only, which the watchdog
                # reports (notify_missed, review 6882535482).
                moment = _clock(self.args)
                if not in_send_window(moment):
                    return 0, (
                        f"status={SKIPPED} reason=too_late"
                        f" at={moment.strftime('%H:%M')}"
                    )
            if not configured():
                missing = [
                    name
                    for name in (TOKEN_ENV, CHAT_ENV)
                    if not os.environ.get(name, "").strip()
                ]
                return 0, f"status={NOT_CONFIGURED} missing={','.join(missing)}"
            chat_id = private_chat_id(os.environ[CHAT_ENV])
            if chat_id is None:
                return 1, f"status={FAILED} reason=chat_not_private"
            cards = read(db, self.today, day_gaps(self.log_dir, self.today))
        already_kinds = day_sent_kinds(self.log_dir, self.today)
        start = seconds()
        budget = TIME_LIMIT_MINUTES * 60 - TIME_MARGIN_SECONDS
        sent: list[str] = []
        failed: list[str] = []
        for index, card in enumerate(cards):
            kind = card.ai.kind
            if kind in already_kinds:
                # Sent by an earlier run of the day that failed on another message.
                self.log(f"--- skipped kind={kind} reason=already_sent")
                continue
            later = len(cards) - index - 1
            deadline = start + budget - later * MESSAGE_RESERVE_SECONDS
            ok, summary, codes = self._send_card(card, chat_id, deadline)
            self.log(f"--- {SENT if ok else FAILED} kind={kind} {summary}")
            self._record(card, ok, summary)
            (sent if ok else failed).append(kind if ok else f"{kind}:{codes}")
        if failed:
            return 1, (
                f"status={FAILED} reason={','.join(failed)}"
                f" sent={','.join(sent) or 'none'}"
            )
        result = f"status={SENT} kinds={','.join(sent) or 'none'}"
        skipped = [card.ai.kind for card in cards if card.ai.kind in already_kinds]
        if skipped:
            result += f" already={','.join(skipped)}"
        return 0, result

    def _send_card(
        self, card: Content, chat_id: int, deadline: float
    ) -> tuple[bool, str, str]:
        """One message (the card, else the text) by DEADLINE: whether it went, the
        summary for its log line and, when it did not, its reasons' codes."""

        kind = card.ai.kind
        body, line = text(card), caption(card)
        self.body, self.line, self.pages = body, line, []
        self.log(state_line(card))
        if card.ai.status == AI_ERROR:
            self.log(f"--- ai_list unreadable kind={kind} error={card.ai.error}")
        self.log(
            f"--- message kind={kind} chars={len(body)}\n{body}\n--- message end\n"
            f"--- caption {line}"
        )
        # The card first (#754); the text when it cannot be drawn or sent. No card
        # when its drawing and the text could not both end by the deadline.
        if seconds() + MESSAGE_RESERVE_SECONDS > deadline:
            drawn, why = None, NO_TIME
        else:
            drawn, why = draw(card)
        if drawn is not None:
            self.pages = [page.png for page in drawn.pages]
        if drawn is None:
            fallback = f"render_failed:{why}"
        elif len(drawn.pages) == 1:
            page = drawn.pages[0]
            self.log(
                f"--- card kind={kind} width={page.width} height={page.height}"
                f" bytes={len(page.png)} seconds={drawn.seconds}"
            )
            photo = send_photo(
                self.token, chat_id, page.png, line, deadline=deadline - TIMEOUT_SECONDS
            )
            if photo["status"] == SENT:
                return (
                    True,
                    f"mode=photo attempts={photo['attempts']}"
                    f" message_id={photo['message_id']}",
                    "",
                )
            fallback = f"photo_failed:{_codes(photo)}"
            self.log(f"--- photo failed kind={kind} {' | '.join(photo['reasons'])}")
        else:
            # Pages (#1178): one album, the caption on the first photo.
            count = len(drawn.pages)
            self.log(f"--- card kind={kind} pages={count} seconds={drawn.seconds}")
            for number, page in enumerate(drawn.pages, start=1):
                self.log(
                    f"--- card kind={kind} page={number}/{count} width={page.width}"
                    f" height={page.height} bytes={len(page.png)}"
                )
            album = send_album(
                self.token,
                chat_id,
                [page.png for page in drawn.pages],
                line,
                deadline=deadline - TIMEOUT_SECONDS,
            )
            if album["status"] == SENT:
                return (
                    True,
                    f"mode=album pages={count} attempts={album['attempts']}"
                    f" message_id={album['message_id']}",
                    "",
                )
            fallback = f"album_failed:{_codes(album)}"
            self.log(f"--- album failed kind={kind} {' | '.join(album['reasons'])}")
        outcome = send(self.token, chat_id, body, deadline=deadline)
        if outcome["status"] == SENT:
            return (
                True,
                f"mode=text reason={fallback} attempts={outcome['attempts']}"
                f" message_id={outcome['message_id']}",
                "",
            )
        detail = " | ".join(outcome["reasons"])
        codes = _codes(outcome)
        return (
            False,
            f"reason={codes} attempts={outcome['attempts']} photo={fallback}"
            f" detail={detail}",
            codes,
        )

    def _record(self, card: Content, ok: bool, summary: str) -> None:
        """The message's ``notify_sends`` row (#1603), never in the way of the next
        message: any failure (shaping the row, reading the maintenance mark, writing)
        is one ``--- record failed`` line; maintenance mode writes no row (``--- record
        skipped``), as serve writes no database then.  The write waits at most
        RECORD_BUSY_TIMEOUT_MS for another writer, not the engine's 30 s, so a busy
        database costs the run's 280 s budget little."""

        kind = card.ai.kind
        try:
            row = send_row(
                self.run_id,
                card,
                self.args.trigger,
                datetime.now(timezone.utc).replace(tzinfo=None),
                ok=ok,
                summary=summary,
                body=self.body,
                line=self.line,
                pages=self.pages,
            )
            if job.maintenance_state(self.data_dir):
                self.log(
                    f"--- record skipped kind={kind} reason=maintenance"
                    f" text_sha256={row['text_sha256']} card_sha256={row['card_sha256']}"
                )
                return
            from sqlalchemy import text

            from app.db import SQLITE_BUSY_TIMEOUT_MS

            with _session() as db:
                db.execute(text(f"PRAGMA busy_timeout={RECORD_BUSY_TIMEOUT_MS}"))
                try:
                    record_id = write_send(db, row)
                except Exception:
                    # A failed flush leaves the session wanting a rollback: without it
                    # the PRAGMA below would raise over the write's own error and the
                    # connection would go back to the pool waiting 5 s (review 7818849106).
                    db.rollback()
                    raise
                finally:
                    db.execute(text(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}"))
        except Exception as exc:  # noqa: BLE001 - the message went all the same
            self.log(f"--- record failed kind={kind} error={type(exc).__name__}")
            return
        self.log(
            f"--- record kind={kind} id={record_id} run_id={self.run_id}"
            f" text_sha256={row['text_sha256']} card_sha256={row['card_sha256']}"
        )

    def _remove_old_logs(self) -> None:
        cutoff = time.time() - LOG_RETENTION_DAYS * 86400
        for path in self.log_dir.glob(f"{LOG_PREFIX}-*.log"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass


def run(args: argparse.Namespace) -> int:
    """``worker.cli notify``."""

    if args.dry_run:
        return dry_run(args)
    if getattr(args, "preview_flow", False):
        # The sample of #1605 only: it reads, prints and sends nothing.
        from .briefing_flow_text import preview

        return preview(args)
    problem = job.platform_problem("worker.notify")
    if problem:
        print(problem, file=sys.stderr)
        return job.PLATFORM_EXIT
    return _Run(args).run()
