"""The 「盤前資金流向」 section as the message's text and a card draft (Issue #1605).

Only the preview (``worker.cli notify --preview-flow``) prints it, beside the day's real
messages (``notify.read``, unchanged): nothing here is sent. The text is the message's
Telegram HTML (``notify.esc``, ``notify.bold``); the card draft is a page in the card's
dark layout (``notify_card.STYLE``) drawn by the same Chromium. Every figure's block names
its source and its data date (docs/spec/briefing_flow.md「樣張」).
"""

from __future__ import annotations

import argparse
import html
import shutil
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import briefing_flow as flow
from .notify import MINUS, bold, day_label, esc, us_lines, us_view

TITLE = "盤前資金流向"
DRAFT = "樣張，未上線"
SOURCE_MARKET = "臺灣證券交易所、證券櫃檯買賣中心（大盤統計）"
SOURCE_BARS = "證交所／櫃買日成交資料（market_bars）"
STATUS_ORDER = (
    flow.SELECTED,
    flow.RANKED,
    flow.CAPPED,
    flow.OUTSIDE,
    flow.RISK,
    flow.LEVELS,
    flow.NO_DATA,
)


def short_day(value: str | None) -> str:
    return date.fromisoformat(value).strftime("%m/%d") if value else "—"


def pct(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "無資料"
    number = round(value * 100, digits)
    if number > 0:
        return f"+{number:.{digits}f}%"
    if number < 0:
        return f"{MINUS}{-number:.{digits}f}%"
    return f"{0:.{digits}f}%"


def share(value: float | None) -> str:
    return "無資料" if value is None else f"{value * 100:.2f}%"


def points(value: float | None) -> str:
    if value is None:
        return "無資料"
    number = round(value, 2)
    if number > 0:
        return f"+{number:.2f}pp"
    if number < 0:
        return f"{MINUS}{-number:.2f}pp"
    return "0.00pp"


def yi(value: float | int | None) -> str:
    """Yuan as 億 with one decimal."""

    return "無資料" if value is None else f"{value / 1e8:,.1f} 億"


def _count(value: Any) -> str:
    return "—" if value is None else f"{value:,}"


# --- the text ---------------------------------------------------------------------------


def market_lines(section: dict[str, Any]) -> list[str]:
    t = section.get("data_date")
    lines = [bold("市場環境") + f"（資料日 {short_day(t)} 收盤）"]
    for exchange in section.get("market") or []:
        if exchange.get("status") != "available":
            name = "加權指數" if exchange.get("exchange") == "TWSE" else "櫃買指數"
            lines.append(f"{name}：無資料（{esc(exchange.get('reason'))}）")
            continue
        index = exchange["index"]
        turnover = exchange.get("turnover") or {}
        breadth = exchange["breadth"]
        close = index.get("close")
        lines.append(
            f"{esc(index['name'])} "
            + ("無資料" if close is None else f"{close:,.2f}")
            + f" {pct(index.get('change_pct'))}"
            + f"｜上漲 {_count(breadth.get('advancers'))}"
            + f" 下跌 {_count(breadth.get('decliners'))}"
            + f" 平盤 {_count(breadth.get('unchanged'))}"
            + f"｜成交金額 {yi(turnover.get('value'))}"
            + (
                f"（{esc(turnover['scope_label'])}）"
                if turnover.get("scope_label")
                else ""
            )
        )
    lines.append(f"來源 {SOURCE_MARKET}・資料日 {short_day(t)}")
    lines += us_lines(us_view(section.get("us") or []))
    return lines


def _flow_line(group: dict[str, Any]) -> str:
    breadth = group["breadth"]
    return (
        f"占比 {share(group['share'])}（前 5 日均 {share(group['prior_share'])}，"
        f"{points(group['share_change_pp'])}）｜相對強度 1 日 {pct(group['rs_1d'])}、"
        f"5 日 {pct(group['rs_5d'])}｜漲 {breadth['up']} 跌 {breadth['down']}"
        f" 平 {breadth['flat']}"
    )


def _rank_note(group: dict[str, Any], prior_day: str | None) -> str:
    prior = group.get("prior_rank")
    when = f"5 日前 {short_day(prior_day)} " if prior_day else "5 日前"
    return f"{when}第 {prior} 名" if prior is not None else f"{when}無名次"


def _prior(section: dict[str, Any]) -> str | None:
    """T−5, the first of the sessions (the date the prior ranks are read on)."""

    sessions = section.get("sessions") or []
    return sessions[0] if sessions else None


def board_lines(section: dict[str, Any], board: str) -> list[str]:
    data = section["boards"].get(board) or {}
    t = section.get("data_date")
    lines = [bold(f"{data.get('label', board)}資金流")]
    if data.get("empty_reason"):
        lines.append(f"熱門族群：無資料（{esc(data['empty_reason'])}）")
    for group in data.get("hot") or []:
        trend = flow.TREND_LABELS[group["trend"]]
        lines.append(
            f"{group['rank']}. {bold(esc(group['name']))}・{trend}"
            f"（{_rank_note(group, _prior(section))}）"
        )
        lines.append(f"{flow_indent()}{_flow_line(group)}")
        reps = [
            f"{esc(stock['symbol'])} {esc(stock['name'])}"
            for stock in group["representatives"]
        ]
        lines.append(
            f"{flow_indent()}代表股 " + ("、".join(reps) if reps else "無資料")
        )
    movers = []
    if data.get("inflow"):
        movers.append(
            "流入 "
            + "、".join(
                f"{esc(g['name'])} {points(g['share_change_pp'])}"
                for g in data["inflow"]
            )
        )
    if data.get("outflow"):
        movers.append(
            "流出 "
            + "、".join(
                f"{esc(g['name'])} {points(g['share_change_pp'])}"
                for g in data["outflow"]
            )
        )
    if movers:
        lines.append("占比變化最大：" + "；".join(movers))
    lines.append(
        f"來源 {SOURCE_BARS}；名次 {data.get('rank_source')}・資料日 {short_day(t)}"
    )
    return lines


def flow_indent() -> str:
    return "　"


def stocks_of(section: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every representative once (board order, then rank), with its group's name."""

    seen: set[int] = set()
    out = []
    for board in flow.BOARDS:
        for group in (section["boards"].get(board) or {}).get("hot") or []:
            for stock in group["representatives"]:
                if stock["instrument_id"] in seen:
                    continue
                seen.add(stock["instrument_id"])
                out.append((group["name"], stock))
    return out


def state_text(brief: dict[str, Any] | None) -> str:
    """The list's state on the day (#1603 ``app.ai_list.briefing``)."""

    if not brief:
        return "狀態無資料"
    text = esc(brief["text"])
    if brief.get("generated_text"):
        text += f"・生成 {esc(brief['generated_text'])}"
    return text


def list_head(section: dict[str, Any], kind: str) -> str:
    data = section["lists"][kind]
    label = flow.KIND_LABELS[kind]
    name = "AI 短線名單" if kind == flow.SHORT else "AI 持有名單"
    pool = flow.POOL_LABELS[kind]
    state = state_text(data.get("briefing"))
    return (
        f"{bold(f'熱門股在{label}名單')}（{name} {short_day(section['session_date'])}、"
        f"{pool} {short_day(data.get('list_date'))}；{state}）"
    )


def status_lines(section: dict[str, Any], kind: str) -> list[str]:
    lines = [list_head(section, kind)]
    stocks = stocks_of(section)
    if not stocks:
        return [*lines, "無熱門族群代表股"]
    for _group, stock in sorted(
        stocks,
        key=lambda pair: STATUS_ORDER.index(pair[1]["status"][kind]["code"]),
    ):
        status = stock["status"][kind]
        detail = f"（{esc(status['detail'])}）" if status["detail"] else ""
        lines.append(
            f"{esc(stock['symbol'])} {esc(stock['name'])}：{esc(status['label'])}{detail}"
        )
    return lines


def text(section: dict[str, Any]) -> str:
    day = section["session_date"]
    lines = [
        f"📊 {bold(f'{TITLE} {day_label(day)}')}・{DRAFT}",
        f"資料日 {short_day(section.get('data_date'))} 收盤・{flow.VERSION}・不是買賣訊號",
    ]
    if section.get("empty_reason"):
        return "\n".join([*lines, f"無資料（{esc(section['empty_reason'])}）"])
    lines += ["", *market_lines(section)]
    for board in flow.BOARDS:
        lines += ["", *board_lines(section, board)]
    for kind in flow.KINDS:
        lines += ["", *status_lines(section, kind)]
    return "\n".join(lines)


# --- the card draft ---------------------------------------------------------------------

LINE_H = 26
TITLE_H = 36
CARD_STYLE = f"""
.flow .line {{ height: {LINE_H}px; line-height: {LINE_H}px; font-size: 14px;
  padding: 0 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.flow .sub {{ padding-left: 28px; color: var(--color-text-muted); }}
.flow .src {{ font-size: 12px; color: var(--color-text-subtle); }}
.flow b {{ font-weight: 700; }}
.flow .up {{ color: var(--color-up); }} .flow .down {{ color: var(--color-down); }}
"""


def _strip(line: str) -> str:
    """The text line without its Telegram tags (the card writes its own)."""

    return html.unescape(line.replace("<b>", "").replace("</b>", ""))


TONES = {"🔴": "up", "🟢": "down"}
TONE_MARK = "\x00"


def _card_lines(lines: list[str]) -> list[str]:
    """The text's lines for the card: without the emoji marks (the card's font has
    none), a group's figures one part per line and the movers' 流入／流出 apart, so
    no line is cut at the card's width."""

    out: list[str] = []
    for line in lines:
        stripped = _strip(line)
        tone = next((css for mark, css in TONES.items() if mark in stripped), "")
        plain = "".join(ch for ch in stripped if ord(ch) <= 0xFFFF).lstrip(" ")
        if tone:  # a US index's 🔴／🟢: its line in the card's up／down colour
            out.append(TONE_MARK + tone + TONE_MARK + plain)
            continue
        if plain.startswith("占比變化最大：") and "；" in plain:
            head, rest = plain.split("：", 1)
            out += [head] + [flow_indent() + part for part in rest.split("；")]
        elif "｜" in plain:
            first, *parts = plain.strip().split("｜")
            lead = flow_indent() if plain.startswith(flow_indent()) else ""
            out += [lead + first] + [flow_indent() + part for part in parts]
        else:
            out.append(plain)
    return out


def _section_html(title: str, lines: list[str]) -> tuple[str, int]:
    from .notify_card import esc as card_esc

    lines = _card_lines(lines)
    rows = []
    for line in lines:
        tone = ""
        if line.startswith(TONE_MARK):
            _, tone, line = line.split(TONE_MARK, 2)
        plain = line
        sub = plain.startswith(flow_indent())
        css = "line sub" if sub else "line"
        if tone:
            css += f" {tone}"
        if plain.startswith("來源"):
            css += " src"
        rows.append(f'<div class="{css}">{card_esc(plain.strip())}</div>')
    body = (
        f'<section class="flow"><h2>{card_esc(title)}</h2>'
        + "".join(rows)
        + "</section>"
    )
    return body, 16 + TITLE_H + 2 + LINE_H * len(lines)


def _list_block(section: dict[str, Any], kind: str) -> tuple[str, list[str]]:
    """A list's card section: the head's title alone (a long one would wrap over the
    first row), its note (list, pool, state) as the first line."""

    lines = status_lines(section, kind)
    title, _, note = _strip(lines[0]).partition("（")
    return title, ([note.removesuffix("）")] if note else []) + lines[1:]


def _blocks(section: dict[str, Any]) -> list[list[tuple[str, list[str]]]]:
    """The pages' sections: the market and the industries, the themes, the lists."""

    return [
        [
            ("市場環境", market_lines(section)[1:]),
            (
                section["boards"][flow.INDUSTRY]["label"] + "資金流",
                board_lines(section, flow.INDUSTRY)[1:],
            ),
        ],
        [
            (
                section["boards"][flow.THEME]["label"] + "資金流",
                board_lines(section, flow.THEME)[1:],
            )
        ],
        [_list_block(section, kind) for kind in flow.KINDS],
    ]


def card_pages(section: dict[str, Any]) -> list[tuple[str, int]]:
    """The draft's pages, each (HTML, height in CSS px): the overview with the market
    and the industries, the themes, then the two lists' statuses."""

    from .notify_card import PAD, _document

    head_lines = text(section).splitlines()[:2]
    head = (
        '<header><div class="title"><h1>'
        + html.escape(_strip(head_lines[0]).replace("📊 ", ""))
        + '</h1></div><div class="sub muted">'
        + html.escape(_strip(head_lines[1]))
        + "</div></header>"
    )
    head_h = 40 + 24
    blocks: list[list[tuple[str, list[str]]]]
    if section.get("empty_reason"):  # as the text: one page that says why
        blocks = [[(TITLE, [f"無資料（{section['empty_reason']}）"])]]
    else:
        blocks = _blocks(section)
    pages = []
    for page in blocks:
        parts = [head]
        height = 2 * PAD + head_h
        for title, lines in page:
            part, h = _section_html(title, lines)
            parts.append(part)
            height += h
        document = _document("".join(parts)).replace(
            "</style>", CARD_STYLE + "</style>", 1
        )
        pages.append((document, height))
    return pages


def draw(section: dict[str, Any], target: Path, out) -> int:
    """Draw the draft's pages as ``<target>-flow-<n>.png`` (or into the directory)."""

    from .notify_card import (
        RENDER_TIMEOUT_SECONDS,
        CardPage,
        _draw_page,
        find_browser,
        png_size,
    )

    browser = find_browser()
    if not browser:
        print("flow_image=failed reason=no_browser", file=out)
        return 1
    work = Path(tempfile.mkdtemp(prefix="stock-flow-card-"))
    code = 0
    try:
        pages = card_pages(section)
        for number, (document, height) in enumerate(pages, start=1):
            deadline = time.monotonic() + RENDER_TIMEOUT_SECONDS
            png, reason = _draw_page(
                browser, work, f"flow-{number}", CardPage(document, height), deadline
            )
            if target.is_dir():
                path = target / f"flow-{number}.png"
            else:
                path = target.with_name(f"{target.stem}-flow-{number}.png")
            if png is None:
                print(f"flow_image=failed page={number} reason={reason}", file=out)
                code = 1
                continue
            path.write_bytes(png)
            width, h = png_size(png) or (None, None)
            print(f"flow_image={path} page={number}/{len(pages)} {width}x{h}", file=out)
            html_path = path.with_suffix(".html")
            html_path.write_text(document, encoding="utf-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return code


# --- the preview ------------------------------------------------------------------------


ACTUAL_TODAY = "當天實際推薦：現行 08:45 通知的內容，未改動"
ACTUAL_REPLAY = "現行程式重算（不是當天送出的原文；原文看 scheduler 的 notify 日誌）"


def actual_label(day: date, today: date | None = None) -> str:
    """The ``===== actual`` heading: a past DAY is recomputed by today's code from
    today's database (its US closes and lists may differ from what was sent: #1626),
    never the message that went out."""

    from . import notify

    today = today or datetime.now(notify.job.TAIPEI).date()
    return ACTUAL_REPLAY if day < today else ACTUAL_TODAY


def preview(args: argparse.Namespace, out=None) -> int:
    """``notify --preview-flow``: the section, then the day's real messages as the 08:45
    run reads them (``notify.read`` and ``notify.text``, unchanged). Sends nothing and
    writes no log."""

    import json

    from . import notify

    out = out or sys.stdout
    today = notify._today(args)
    as_of = notify._clock(args) if getattr(args, "now", None) else None
    with notify._session() as db:
        section = flow.compute(db, today, notify._utc_naive(as_of) if as_of else None)
        cards = notify.read(
            db, today, notify.day_gaps(notify._log_dir(args), today), as_of
        )
    print(f"===== flow session_date={today.isoformat()} {DRAFT}", file=out)
    print(text(section), file=out)
    code = 0
    if getattr(args, "image_out", None):
        code = draw(section, Path(args.image_out), out)
    if getattr(args, "json_out", None):
        Path(args.json_out).write_text(
            json.dumps(section, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8",
        )
        print(f"flow_json={args.json_out}", file=out)
    print(f"===== actual（{actual_label(today)}）", file=out)
    for card in cards:
        print(f"message kind={card.ai.kind}", file=out)
        print(notify.text(card), file=out)
    print("===== end", file=out, flush=True)
    return code
