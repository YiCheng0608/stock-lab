"""The daily Telegram message as pictures (#754, #1178): ``notify.Content`` drawn as PNG
pages, sent as one album.

The card is an HTML page of its own, drawn by the image's Chromium (``SCREENSHOT_BROWSER``,
``/usr/bin/chromium`` in backend/Dockerfile, with ``fonts-noto-cjk``) through its command
line ``--headless --screenshot``. Why the command line and not the DevTools protocol of
tools/ops/screenshot.cjs: Python's standard library has no WebSocket, and the card needs
no wait for data. The command line captures the window only, so the page has a known
height: every block has a fixed height here (``card_height``) and the same one in the CSS,
each line one row that does not wrap (a long name ends with an ellipsis).

The page:
- links nothing (``Content-Security-Policy: default-src 'none'``): the styles are in the
  file and the fonts are the image's own, named in ``font-family``.
- ``html.escape``s every text from the data (names, reasons, labels, sources).
- one card for each message (#1232): the list's name 「AI 短線名單」 or 「AI 持有名單」.
- the AI list as the text has it (#1146): the head with the list's name and date, a
  warning 「舊單」 when it is not the day's (#1603; 「MM/DD 的名單」 without a state), its count and 「AI 推論，未經驗證」, the
  short list's line 「短線：預期 1～5 個交易日…」 (#1223 Q13 A, two lines at most), the
  day's state line (#1603: 「AI 短線名單 今日新單・生成 08:23・基準日 12/16」, or today's
  failure and 「以下是舊單，非今日訊號（MM/DD）」 with the badge 「舊單」), the 缺漏 line of
  08:20's check; then one section with the accent bar
  and the badge of DESIGN_SYSTEM §7: the model and the prompt version, 大盤 and its first
  reason, 族群 one a line, and each pick's head (rank, code, name, 判讀方式 and 把握), its
  levels on two lines (the entry, then the stop, targets and RR; PR #1153 review 1) or the
  sentence in their place, its corporate-action note in ``--color-warning`` and
  its first reason (at most two lines, ``AI_REASON_H``; longer ones end with an ellipsis,
  the page has them whole). Then the rule list's count line (the hold list's card) and
  the US block (the first message's card).

The pages (#1178, #1 decision 7285234794): Telegram keeps a photo at 2560 px on its longest
side, so the one long card of 10 picks (1080x5720 on 2026-11-30) was cut down to 483 px
wide. Each page is at most ``PAGE_HEIGHT`` CSS px (a PNG of at most 1080x2160, a phone
screen's shape), at the card's width, type and colours (``pages``):
- the whole card on one page when it fits (no list, a failed one, a few picks);
- else page 1 is the overview (the head, the AI section's model line, 大盤 and 族群, the
  rule list's line and the US block) and the picks follow from page 2 in rank order, as
  many as fit a page; a pick (its head, levels, note and reason) is never split, and
  「另 N 檔」 goes last. Each page after the first has a short head (the list's date,
  「AI 推論，未經驗證」 and 「第 k／n 頁」), and the overview's sub line says 「第 1／n 頁」.
  A block of the overview that does not fit goes to the next page the same way; nothing
  is made smaller. A block taller than a page by itself is ``too_tall`` (the text goes).
The heights stay fixed (the blocks' sums, nothing is measured on the page): they decide
where a page ends.

The drawing (``render``) runs in a new temporary directory under the system's (not beside
any output, #750): the pages, the browser profile and the PNGs live there, and the
directory is removed when the drawing ends, whatever its outcome. Each page is one run of
the browser, one after the other, all within ``RENDER_TIMEOUT_SECONDS``; any page that fails
fails the drawing (the text goes instead). The browser runs in its own process
group with ``HOME`` in that directory and only the environment it needs
(``browser_environment``: no token, no credential), dies with the run (``PR_SET_PDEATHSIG``),
is killed with its group when the drawing's time is up, and any outcome but a PNG for each
page is a reason (``no_browser``, ``too_tall``, ``exit_<code>``, ``timeout``,
``empty_png``, ``error:<type>``),
never an exception (``_Run`` also treats an exception here as ``error:<type>``).

Only the standard library: serve imports worker.notify, which imports this module when it
draws.
"""

from __future__ import annotations

import html
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:  # notify imports this module, not the other way at run time
    from .notify import Content, Pick, UsRow

BROWSER_ENV = "SCREENSHOT_BROWSER"
DEFAULT_BROWSERS = ("/usr/bin/chromium",)
# Drawing a card in the scheduler image took about 0.5 to 0.8 s (#754 AC-3; 1.53 s at
# 08:45 on 2026-11-16); all the pages of a drawing share this time, and a stuck one is
# killed well before serve's five minutes.
RENDER_TIMEOUT_SECONDS = 30.0
# CSS pixels; the PNG is SCALE times that (1080 px wide).
WIDTH = 540
SCALE = 2
# A page's height at most (#1178): a PNG of at most 1080x2160, which Telegram keeps whole.
PAGE_HEIGHT = 1080
# Telegram's sendMediaGroup takes 2 to 10 photos.
MAX_PAGES = 10
# The picks shown: the AI list's cap (ai_list_reading.MAX_PICKS), as the text's.
MAX_ROWS = 10
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TEMP_PREFIX = "stock-notify-card-"
# The only variables the browser gets from the run's environment.
BROWSER_ENV_KEEP = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "FONTCONFIG_PATH",
    "FONTCONFIG_FILE",
)

# Fixed heights (CSS px), the same in STYLE: card_height adds them up.
PAD = 24
HEAD_TITLE_H = 40
HEAD_LINE_H = 24
STALE_BADGE = "舊單"
HEAD_NOTE_H = 44  # a line of up to two lines (the failure line, the short list's line)
GAP = 16
US_TITLE_H = 36
US_ROW_H = 36
US_NOTE_H = 24  # a second line for 「（11/11 收盤） 非最新」
SOURCE_H = 28
# The AI list (#1146): its title, the model line, a head (大盤, 族群), a pick's head, its
# levels lines (entry, then stop／target／RR), its corporate-action note, a reason (two lines at most) and 「另 N 檔」/the
# rule list's line.
AI_TITLE_H = 36
AI_META_H = 24
AI_HEAD_H = 30
AI_LINE_H = 28
AI_LEVELS_H = 26
AI_NOTE_H = 22
AI_REASON_H = 42
MORE_H = 32
# The short head of a page after the first (#1178): the date, the mark, 「第 k／n 頁」.
PAGE_HEAD_H = 32

# docs/DESIGN_SYSTEM.md tokens (the frontend's tokens.css): the dark terminal layout.
STYLE = f"""
:root {{
  --color-bg: #0b0f1a; --color-bg-alt: #111827; --color-bg-card: #1f2937;
  --color-bg-elevated: #374151; --color-border: rgba(255, 255, 255, 0.10);
  --color-text: #f9fafb; --color-text-muted: #9ca3af; --color-text-subtle: #6b7280;
  --color-primary: #3b82f6; --color-warning: #f59e0b; --color-accent: #8b5cf6;
  --color-up: #ef4444; --color-down: #22c55e; --color-flat: #9ca3af;
  --font-body: "Inter", "Noto Sans CJK TC", "Noto Sans TC", sans-serif;
  --font-mono: "JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono CJK TC", monospace;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: {WIDTH}px; background: var(--color-bg); overflow: hidden; }}
body {{ font-family: var(--font-body); color: var(--color-text); padding: {PAD}px; }}
.num {{ font-family: var(--font-mono); font-variant-numeric: tabular-nums;
  text-align: right; white-space: nowrap; }}
.muted {{ color: var(--color-text-muted); }}
.line {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
header .title {{ height: {HEAD_TITLE_H}px; display: flex; align-items: baseline; gap: 12px; }}
header h1 {{ font-size: 23px; font-weight: 700; }}
header .date {{ font-size: 20px; font-weight: 600; }}
header .count {{ margin-left: auto; font-size: 20px; font-weight: 700; }}
header .sub {{ height: {HEAD_LINE_H}px; line-height: {HEAD_LINE_H}px; font-size: 15px; }}
header .stale {{ font-size: 15px; font-weight: 600; color: var(--color-warning);
  border: 1px solid var(--color-warning); border-radius: 50px; padding: 0 8px; }}
header .note, header .shortnote {{ height: {HEAD_NOTE_H}px; line-height: 22px;
  font-size: 15px; color: var(--color-warning); overflow: hidden; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; }}
header .shortnote {{ color: var(--color-text-muted); }}
section {{ margin-top: {GAP}px; background: var(--color-bg-card);
  border: 1px solid var(--color-border); border-radius: 12px; overflow: hidden; }}
section h2 {{ height: {US_TITLE_H}px; line-height: {US_TITLE_H}px; padding: 0 14px;
  font-size: 17px; font-weight: 700; background: var(--color-bg-alt);
  border-left: 3px solid var(--color-primary); }}
.grid {{ display: grid; column-gap: 8px; align-items: center; padding: 0 14px; }}
.row {{ border-top: 1px solid var(--color-border); font-size: 17px; }}
.more {{ margin-top: {GAP}px; height: {MORE_H}px; line-height: {MORE_H}px; font-size: 15px;
  padding: 0 2px; }}
.us h2 .status {{ color: var(--color-warning); font-weight: 600; margin-left: 8px; }}
.us h2 .closed {{ color: var(--color-text-muted); font-weight: 400; font-size: 15px;
  margin-left: 8px; }}
.us .grid {{ grid-template-columns: 112px 150px 110px minmax(0, 1fr); }}
.us .row {{ height: {US_ROW_H}px; }}
.us .noted {{ height: {US_ROW_H + US_NOTE_H}px;
  grid-template-rows: {US_ROW_H - 4}px {US_NOTE_H}px; }}
.us .note {{ grid-column: 2 / 4; grid-row: 2; font-size: 14px; text-align: right;
  line-height: {US_NOTE_H - 4}px; align-self: start; }}
.us .twice {{ height: {US_ROW_H + 2 * US_NOTE_H}px;
  grid-template-rows: {US_ROW_H - 4}px {US_NOTE_H}px {US_NOTE_H}px; }}
.us .wrong {{ grid-column: 1 / 4; white-space: nowrap; }}
.us .second {{ grid-row: 3; }}
.us .nodata {{ grid-column: 2 / 5; text-align: right; font-size: 15px; }}
.up {{ color: var(--color-up); }} .down {{ color: var(--color-down); }}
.flat {{ color: var(--color-flat); }}
.up, .down, .flat {{ font-weight: 600; }}
.ai {{ border-left: 2px solid var(--color-accent); }}
.ai h2 {{ height: {AI_TITLE_H}px; line-height: {AI_TITLE_H}px; border-left: none;
  display: flex; align-items: center; gap: 10px; }}
.ai .badge {{ height: 24px; line-height: 22px; padding: 0 10px; font-size: 13px;
  font-weight: 600; border: 1px solid var(--color-accent); border-radius: 50px; }}
.ai .meta {{ height: {AI_META_H}px; line-height: {AI_META_H}px; font-size: 13px;
  padding: 0 14px; }}
.ai .head {{ height: {AI_HEAD_H}px; line-height: {AI_HEAD_H}px; font-size: 15px;
  font-weight: 700; padding: 0 14px; border-top: 1px solid var(--color-border); }}
.ai .head .v {{ font-weight: 600; margin-left: 8px; }}
.ai .pick {{ height: {AI_LINE_H}px; line-height: {AI_LINE_H}px; font-size: 16px;
  padding: 0 14px; display: flex; gap: 10px; border-top: 1px solid var(--color-border); }}
.ai > .pick:first-child {{ border-top: none; }}
.ai .pick .name {{ font-weight: 700; flex: 0 0 auto; max-width: 60%; }}
.ai .pick .method {{ flex: 1 1 auto; text-align: right; }}
.ai .levels {{ height: {AI_LEVELS_H}px; line-height: {AI_LEVELS_H}px; font-size: 14px;
  padding: 0 14px 0 28px; font-family: var(--font-mono); font-variant-numeric: tabular-nums; }}
.ai .levels.hidden {{ font-family: var(--font-body); }}
.ai .sector {{ height: {AI_LINE_H}px; line-height: {AI_LINE_H}px; font-size: 15px;
  padding: 0 14px 0 28px; }}
.ai .corp {{ height: {AI_NOTE_H}px; line-height: {AI_NOTE_H}px; font-size: 13px;
  padding: 0 14px 0 28px; color: var(--color-warning); }}
.ai .reason {{ height: {AI_REASON_H}px; line-height: 20px; font-size: 14px;
  padding: 0 14px 0 28px; overflow: hidden; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; }}
.ai .more {{ margin: 0; height: {MORE_H}px; line-height: {MORE_H}px;
  padding: 0 14px; border-top: 1px solid var(--color-border); }}
.pagehead {{ height: {PAGE_HEAD_H}px; display: flex; align-items: center; gap: 12px;
  font-size: 15px; white-space: nowrap; }}
.pagehead .date {{ font-size: 17px; font-weight: 700; }}
.pagehead .no {{ margin-left: auto; font-weight: 600; }}
.source {{ height: {SOURCE_H}px; line-height: {SOURCE_H}px; font-size: 13px;
  padding: 0 14px; border-top: 1px solid var(--color-border); }}
"""

CSP = "default-src 'none'; style-src 'unsafe-inline'"


def esc(value: object) -> str:
    """Data text for the page (quotes too: nothing of the data goes in an attribute, but
    escaping them costs nothing)."""

    return html.escape(str(value), quote=True)


def shown_picks(content: Content) -> tuple[Pick, ...]:
    return content.ai.picks[:MAX_ROWS]


def more_count(content: Content) -> int:
    """「另 N 檔」: the picks the card leaves out."""

    return len(content.ai.picks) - len(shown_picks(content))


def head_height(content: Content) -> int:
    """The head's height: its title, its sub line, the failure line, the one line."""

    ai = content.ai
    height = HEAD_TITLE_H + HEAD_LINE_H
    if ai.note:
        height += HEAD_NOTE_H
    if ai.failure:
        height += HEAD_NOTE_H
    if content.gaps_line:
        height += HEAD_NOTE_H
    if ai.line:
        height += HEAD_LINE_H
    return height


RULE_H = GAP + MORE_H  # the rule list's line


def rule_height(content: Content) -> int:
    """The rule list's line: the hold list's card only (#1232)."""

    return RULE_H if content.show_rule else 0


def _us_notes(row: UsRow) -> list[tuple[str, str]]:
    """The class and text of each line under a US row's close: its date and 非最新,
    then the days the source got wrong (#1888) on a line of their own, so that no
    note is wider than its cell."""

    if row.close is None:
        return []
    lines = (("note", row.note.strip()), ("note wrong", row.wrong))
    return [(kind, text) for kind, text in lines if text]


def us_height(content: Content) -> int:
    """The US block: the first message's card only (#1232)."""

    us = content.us
    if us is None:
        return 0
    height = GAP + 2 + US_TITLE_H
    if us.rows:
        height += len(us.rows) * US_ROW_H
        height += sum(US_NOTE_H * len(_us_notes(row)) for row in us.rows)
    if us.source:
        height += SOURCE_H
    return height


def card_height(content: Content) -> int:
    """The whole card's height on one page in CSS px: the fixed heights in the order the
    page has them."""

    return (
        2 * PAD
        + head_height(content)
        + ai_height(content)
        + rule_height(content)
        + us_height(content)
    )


def ai_top_height(content: Content) -> int:
    """The AI section without its picks: the title, the model line, 大盤 and its reason,
    族群, the empty list's sentence (0 without a done list)."""

    ai = content.ai
    if not ai.done:
        return 0
    height = GAP + 2 + AI_TITLE_H + AI_META_H + AI_HEAD_H
    if ai.market_reason:
        height += AI_REASON_H
    if ai.sector_items:
        height += AI_HEAD_H + len(ai.sector_items) * AI_LINE_H
    if ai.empty:
        height += AI_REASON_H
    return height


def pick_height(pick: Pick) -> int:
    """One pick: its head, its levels lines, its corporate-action note, its reason."""

    height = AI_LINE_H + len(pick.level_lines) * AI_LEVELS_H
    height += AI_NOTE_H if pick.note else 0
    height += AI_REASON_H if pick.reason else 0
    return height


def ai_height(content: Content) -> int:
    """The AI list's section height with its picks (0 without a done list)."""

    if not content.ai.done:
        return 0
    height = ai_top_height(content)
    height += sum(pick_height(pick) for pick in shown_picks(content))
    if more_count(content):
        height += MORE_H
    return height


def _us_html(content: Content) -> str:
    us = content.us
    if us is None:
        return ""
    title = "<h2>隔夜美股"
    if us.missing:
        title += f'<span class="status">{esc(us.missing)}</span>'
    if us.status:
        title += f'<span class="status">{esc(us.status)}</span>'
    if us.closed:
        title += f'<span class="closed">{esc(us.closed)}</span>'
    parts = [f'<section class="us">{title}</h2>']
    for index in us.rows:
        label = f'<span class="line">{esc(index.label)}</span>'
        kind = "row grid"
        if index.close is None:
            cells = f'{label}<span class="nodata muted">{esc(index.note)}</span>'
        else:
            tone = f' class="num {index.tone}"' if index.tone else ' class="num"'
            cells = (
                f'{label}<span class="num">{esc(index.close)}</span>'
                f"<span{tone}>{esc(index.change)}</span>"
            )
            # Their own lines under the close and the change, not cut.
            notes = _us_notes(index)
            if notes:
                kind += " noted" if len(notes) == 1 else " noted twice"
            for number, (name, text) in enumerate(notes):
                name += " second" if number else ""
                cells += f'<span class="{name} muted">{esc(text)}</span>'
        parts.append(f'<div class="{kind}">{cells}</div>')
    if us.source:
        parts.append(f'<div class="source muted line">來源 {esc(us.source)}</div>')
    parts.append("</section>")
    return "".join(parts)


def _pick_html(pick: Pick) -> str:
    parts = [
        f'<div class="pick"><span class="name line">{esc(pick.head)}</span>'
        f'<span class="method muted line">{esc(pick.method)}</span></div>',
        *(
            f'<div class="levels line{"" if pick.shown else " hidden muted"}">'
            f"{esc(line)}</div>"
            for line in pick.level_lines
        ),
    ]
    if pick.note:
        parts.append(f'<div class="corp line">{esc(pick.note)}</div>')
    if pick.reason:
        parts.append(f'<div class="reason muted">{esc(pick.reason)}</div>')
    return "".join(parts)


def _more_html(more: int) -> str:
    return f'<div class="more muted">另 {more} 檔見今日名單頁</div>'


def _ai_top_html(content: Content) -> str:
    """The AI section's opening and the blocks above its picks (no closing tag)."""

    from .notify import AI_LIST_MARK

    ai = content.ai
    market = f'<div class="head line">大盤<span class="v">{esc(ai.market)}</span></div>'
    parts = [
        f'<section class="ai"><h2>{esc(ai.name)}'
        f'<span class="badge">{esc(AI_LIST_MARK)}</span></h2>',
        f'<div class="meta muted line">{esc(ai.meta)}</div>',
        market,
    ]
    if ai.market_reason:
        parts.append(f'<div class="reason muted">{esc(ai.market_reason)}</div>')
    if ai.sector_items:
        # One line each (PR #1153 review 1: five on one line are cut).
        parts.append('<div class="head line">族群</div>')
        parts += [
            f'<div class="sector line">{esc(item)}</div>' for item in ai.sector_items
        ]
    if ai.empty:
        parts.append(f'<div class="reason">{esc(ai.empty)}</div>')
    return "".join(parts)


def _ai_html(content: Content, picks: bool = True) -> str:
    """The AI section; without PICKS only its top (the overview page)."""

    if not content.ai.done:
        return ""
    parts = [_ai_top_html(content)]
    if picks:
        parts += [_pick_html(pick) for pick in shown_picks(content)]
        more = more_count(content)
        if more:
            parts.append(_more_html(more))
    parts.append("</section>")
    return "".join(parts)


def _head_html(content: Content, page: str = "") -> str:
    """The head: the list's date, its 「舊單」 mark when it is not the day's (#1603), its
    count, the sub line (with 「第 1／n 頁」 as PAGE), the failure line, the one line."""

    from .notify import AI_LIST_MARK, day_label

    ai = content.ai
    day = ai.session_date or content.today
    head = [
        f'<header><div class="title"><h1>{esc(ai.name)}</h1>',
        f'<span class="date">{esc(day_label(day))}</span>',
    ]
    if ai.done and ai.session_date != content.today:
        # 「舊單」 (#1603): the state line under the head says 「舊單，非今日訊號（MM/DD）」.
        stale = STALE_BADGE if ai.state else f"{day:%m/%d} 的名單"
        head.append(f'<span class="stale">{esc(stale)}</span>')
    if ai.done:
        head.append(f'<span class="count">{len(ai.picks)} 檔</span>')
    sub = f"開盤前產出 · {AI_LIST_MARK}" if ai.done else AI_LIST_MARK
    if page:
        sub += f" · {page}"
    head.append(f'</div><div class="sub muted line">{esc(sub)}</div>')
    if ai.note:
        head.append(f'<div class="shortnote">{esc(ai.note)}</div>')
    if ai.failure:
        head.append(f'<div class="note">{esc(ai.failure)}</div>')
    if content.gaps_line:
        head.append(f'<div class="note">{esc(content.gaps_line)}</div>')
    if ai.line:
        head.append(f'<div class="sub muted line">{esc(ai.line)}</div>')
    head.append("</header>")
    return "".join(head)


def _rule_html(content: Content) -> str:
    if not content.show_rule:
        return ""
    return f'<div class="more muted">{esc(content.rule_line)}</div>'


def _page_head_html(content: Content, number: int, total: int) -> str:
    """A later page's short head (#1178): the list's date, the mark, 「第 k／n 頁」."""

    from .notify import AI_LIST_MARK, day_label

    day = content.ai.session_date or content.today
    return (
        f'<header class="pagehead"><span class="date">'
        f"{esc(f'{content.ai.name} {day_label(day)}')}</span>"
        f'<span class="muted">{esc(AI_LIST_MARK)}</span>'
        f'<span class="no">{esc(page_label(number, total))}</span></header>'
    )


def page_label(number: int, total: int) -> str:
    return f"第 {number}／{total} 頁"


def _document(body: str) -> str:
    return (
        '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        f"<style>{STYLE}</style></head><body>{body}</body></html>"
    )


def card_html(content: Content) -> str:
    """The whole card on one page: the head, the AI list, the rule list's line, then the
    US block."""

    body = [
        _head_html(content),
        _ai_html(content),
        _rule_html(content),
        _us_html(content),
    ]
    return _document("".join(body))


@dataclass(frozen=True)
class CardPage:
    """One page to draw: its HTML and its height in CSS px."""

    html: str
    height: int


# A block of a page: its height, and its HTML given the page's number and count.
_Block = tuple[int, Callable[[int, int], str]]


def _fill(
    blocks: list[_Block], room: int, first_room: int | None = None
) -> list[list[_Block]]:
    """BLOCKS in order on pages of ROOM px each (FIRST_ROOM on the first); a block is
    never split, one taller than its page goes alone on a page."""

    pages: list[list[_Block]] = []
    used = 0
    for block in blocks:
        limit = first_room if first_room is not None and len(pages) == 1 else room
        if pages and used + block[0] <= limit:
            pages[-1].append(block)
            used += block[0]
        else:
            pages.append([block])
            used = block[0]
    return pages


def pages(content: Content) -> tuple[CardPage, ...]:
    """The card's pages (#1178): the whole card when it fits one page; else the overview,
    then the picks from page 2 in rank order, a pick never split, 「另 N 檔」 last."""

    whole = card_height(content)
    if whole <= PAGE_HEIGHT:
        return (CardPage(card_html(content), whole),)
    later_room = PAGE_HEIGHT - 2 * PAD - PAGE_HEAD_H
    # The overview: the head first on page 1, which has no short head.
    overview = _fill(
        [
            (
                head_height(content),
                lambda n, total: _head_html(content, page_label(n, total)),
            ),
            (ai_top_height(content), lambda _n, _t: _ai_html(content, picks=False)),
            (rule_height(content), lambda _n, _t: _rule_html(content)),
            (us_height(content), lambda _n, _t: _us_html(content)),
        ],
        later_room,
        PAGE_HEIGHT - 2 * PAD,
    )
    # The picks: one AI section a page (its border and gap once).
    section = GAP + 2
    items: list[_Block] = [
        (pick_height(pick), lambda _n, _t, pick=pick: _pick_html(pick))
        for pick in shown_picks(content)
    ]
    more = more_count(content)
    if more:
        items.append((MORE_H, lambda _n, _t: _more_html(more)))
    pick_pages = _fill(items, later_room - section) if items else []
    total = len(overview) + len(pick_pages)
    drawn: list[CardPage] = []
    for number, blocks in enumerate(overview, start=1):
        body = "".join(make(number, total) for _height, make in blocks)
        height = sum(height for height, _make in blocks)
        if number > 1:
            body = _page_head_html(content, number, total) + body
            height += PAGE_HEAD_H
        drawn.append(CardPage(_document(body), 2 * PAD + height))
    for number, blocks in enumerate(pick_pages, start=len(overview) + 1):
        body = (
            _page_head_html(content, number, total)
            + '<section class="ai">'
            + "".join(make(number, total) for _height, make in blocks)
            + "</section>"
        )
        height = PAGE_HEAD_H + section + sum(height for height, _make in blocks)
        drawn.append(CardPage(_document(body), 2 * PAD + height))
    return tuple(drawn)


@dataclass(frozen=True)
class Rendered:
    """One page drawn: its PNG and its size in px."""

    png: bytes | None
    reason: str | None
    seconds: float
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class Drawing:
    """The card drawn (#1178): every page's PNG in order, or none and the reason."""

    pages: tuple[Rendered, ...]
    reason: str | None
    seconds: float


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR; None when DATA is no PNG."""

    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def find_browser(environ=os.environ) -> str | None:
    configured = environ.get(BROWSER_ENV, "").strip()
    if configured:
        return configured if os.access(configured, os.X_OK) else None
    return next((path for path in DEFAULT_BROWSERS if os.access(path, os.X_OK)), None)


def browser_command(
    browser: str, work: Path, height: int, name: str = "card"
) -> list[str]:
    """The browser's command line: draw ``<work>/<name>.html`` to ``<name>.png``."""

    return [
        browser,
        "--headless=new",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-crash-reporter",
        "--disable-breakpad",
        "--mute-audio",
        f"--user-data-dir={work / 'profile'}",
        f"--force-device-scale-factor={SCALE}",
        f"--window-size={WIDTH},{height}",
        f"--screenshot={work / f'{name}.png'}",
        (work / f"{name}.html").as_uri(),
    ]


def browser_environment(work: Path, environ=os.environ) -> dict[str, str]:
    """The browser's environment: what it needs to run and draw, nothing else (no token,
    no credential of the env file, #754 review 6888784128)."""

    kept = {name: environ[name] for name in BROWSER_ENV_KEEP if name in environ}
    return {
        **kept,
        "HOME": str(work),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "TMPDIR": str(work),
    }


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError):
        process.kill()
    process.wait()


def render(
    content: Content,
    *,
    browser: str | None = None,
    timeout: float | None = None,
) -> Drawing:
    """CONTENT's pages as PNGs (``pages``), or the reason there are none: one browser run
    a page, all within TIMEOUT (``RENDER_TIMEOUT_SECONDS``); any page that fails fails
    the drawing."""

    started = time.monotonic()
    deadline = started + (RENDER_TIMEOUT_SECONDS if timeout is None else timeout)

    def done(drawn: tuple[Rendered, ...], reason: str | None) -> Drawing:
        return Drawing(
            drawn if reason is None else (),
            reason,
            round(time.monotonic() - started, 2),
        )

    browser = browser or find_browser()
    if not browser:
        return done((), "no_browser")
    work: Path | None = None
    try:
        laid_out = pages(content)
        # A block taller than a page, or more pages than an album takes: Telegram
        # would shrink it, so the text goes instead.
        if len(laid_out) > MAX_PAGES or any(
            page.height > PAGE_HEIGHT for page in laid_out
        ):
            return done((), "too_tall")
        work = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        drawn: list[Rendered] = []
        for number, page in enumerate(laid_out, start=1):
            name = "card" if len(laid_out) == 1 else f"card-{number}"
            page_started = time.monotonic()
            png, reason = _draw_page(browser, work, name, page, deadline)
            if reason:
                return done((), reason)
            width, height = png_size(png)
            drawn.append(
                Rendered(
                    png,
                    None,
                    round(time.monotonic() - page_started, 2),
                    width,
                    height,
                )
            )
        return done(tuple(drawn), None)
    except Exception as exc:  # the text goes instead (notify._Run)
        return done((), f"error:{type(exc).__name__}")
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)


def _draw_page(
    browser: str, work: Path, name: str, page: CardPage, deadline: float
) -> tuple[bytes, None] | tuple[None, str]:
    """One page: ``<name>.html`` drawn to ``<name>.png`` in WORK before DEADLINE."""

    (work / f"{name}.html").write_text(page.html, encoding="utf-8")
    extra = {}
    if sys.platform.startswith("linux"):
        # Killed with notify (serve's backstop, the OOM killer): its own session
        # keeps it out of notify's group, so the group kill would not reach it.
        from .job import _die_with_parent

        extra["preexec_fn"] = _die_with_parent(os.getpid())
    left = deadline - time.monotonic()
    if left <= 0:
        return None, "timeout"
    process = subprocess.Popen(
        browser_command(browser, work, page.height, name),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=work,
        env=browser_environment(work),
        start_new_session=True,
        **extra,
    )
    try:
        code = process.wait(timeout=left)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        return None, "timeout"
    # The browser's helpers (zygote, crashpad) share its group: none outlives it.
    _kill_group(process)
    if code != 0:
        return None, f"exit_{code}"
    try:
        png = (work / f"{name}.png").read_bytes()
    except FileNotFoundError:
        return None, "empty_png"
    if not png_size(png):
        return None, "empty_png"
    return png, None
