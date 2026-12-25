"""The daily Telegram card (backend/worker/notify_card.py, #754).

The page tests read the HTML the card draws; the drawing tests run fake browsers (shell
scripts, Linux: the process group is killed) and, where the image's Chromium is there
(the CI docker job, tools/ci/docker_suite.json), draw a real card.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zlib
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import pytest

from test_notify import CARD_US, MONDAY, US, _us
from worker import notify, notify_card

ON_LINUX = sys.platform.startswith("linux")
linux_only = pytest.mark.skipif(not ON_LINUX, reason="process groups: Linux only")
TAGS = {
    "html",
    "head",
    "meta",
    "style",
    "body",
    "header",
    "section",
    "div",
    "span",
    "h1",
    "h2",
}


class Page(HTMLParser):
    """The card's tags, and the text of each table row (``div.row``) as its cells."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: set[str] = set()
        self.rows: list[list[str]] = []
        self.text: list[str] = []
        self._depth = 0  # inside a row: the open div/span count
        self._cell: list[str] | None = None
        self._cell_depth = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div" and "row" in classes:
            self.rows.append([])
            self._depth = 1
            return
        if self._depth:
            self._depth += 1
            if self._depth == 2:  # a cell of the row
                self._cell = []
                self._cell_depth = 2

    def handle_endtag(self, tag):
        if not self._depth:
            return
        if self._depth == self._cell_depth and self._cell is not None:
            self.rows[-1].append("".join(self._cell))
            self._cell = None
        self._depth -= 1

    def handle_data(self, data):
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)


LEVELS = {
    "entry": {"type": "breakout", "low": 233.0, "high": 236.5},
    "stop": 226.0,
    "target_1": 243.5,
    "target_2": 254.5,
    "risk_reward": 1.5,
}
RULES = {"status": "success", "candidate_count": 3, "items": []}


def _pick(rank, symbol="1477", name="聚陽", levels=LEVELS, **extra):
    return {
        "rank": rank,
        "symbol": symbol,
        "name": name,
        "setup_text": "突破",
        "confidence_text": "把握中",
        "levels": levels,
        "levels_text": None if levels else "價位未通過核對，未顯示",
        "corporate_action_on_session": False,
        "reasons": [{"text": "根據收盤創 20 日新高，推論突破格局成形", "refs": []}],
        **extra,
    }


def _view(picks=None, session="2026-09-07", failure=None, status="done"):
    return {
        "status": status,
        "today": MONDAY.isoformat(),
        "session_date": session if status == "done" else None,
        "list_date": "2026-09-04",
        "prompt_version": "ai_list_v1",
        "llm_model": "claude-sonnet-5-5",
        "failure": failure,
        "market": {
            "stance_text": "中性",
            "confidence_text": "把握低",
            "reasons": [{"text": "根據台指期夜盤持平，推論開盤缺乏方向", "refs": []}],
        },
        "sectors": [{"name": "PCB", "direction_text": "可能正向"}],
        "picks": [_pick(1), _pick(2, "9999", "範例", None)] if picks is None else picks,
        "empty_text": None,
    }


def _short_view():
    """A short list (#1232): 5 picks, its horizon."""

    return {
        **_view(TEN[:5]),
        "prompt_version": "ai_short_v1",
        "horizon_end": "2026-09-11",
        "horizon_text": "短線到期 09/11",
    }


def _card(view=None, indexes=US, rules=RULES):
    return notify.content(MONDAY, _view() if view is None else view, indexes, rules)


FAILURE = {"session_date": "2026-09-07", "reason_text": "呼叫逾時"}
TEN = [_pick(n, f"{1000 + n}", f"名{n}") for n in range(1, 11)]


def test_the_card_shows_the_texts_picks_in_its_words():
    """AC-1 (#754, #1146): one Content; the card's picks are the text's, in its words."""

    card = _card(
        _view(
            [_pick(1, corporate_action_on_session=True), _pick(2, "9999", "範例", None)]
        )
    )
    html = notify_card.card_html(card)
    text = notify.text(card)
    for pick in card.ai.picks:
        assert f'<span class="name line">{pick.head}</span>' in html
        assert f"<b>{pick.head}</b>｜{pick.method}" in text
        assert pick.levels in text
        assert all(
            f">{notify_card.esc(line)}</div>" in html for line in pick.level_lines
        )
    assert '<div class="corp line">（除權息，價位以 09/04 為基準）</div>' in html
    page = Page(html)
    page_text = "".join(page.text)
    for word in (
        "AI 持有名單",
        "AI 推論，未經驗證",
        "（規則名單 3 檔見今日名單頁）",
        "來源 FinMind",
    ):
        assert word in page_text and word in text
    # The US rows: the label, close, change and note of the text's lines.
    lines = text.splitlines()
    for row, cells in zip(card.us.rows, page.rows, strict=True):
        label, close, change, *note = cells
        line = f"{notify.esc(label)}{notify.INDENT}{close}{notify.INDENT}{change}"
        mark = notify.US_MARKS.get(row.tone or "")
        assert (f"{mark} {line}" if mark else line) in lines


def test_the_run_reads_once_for_the_card_and_the_text(monkeypatch):
    """The text and the card of a send come from one ``read`` (``_Run._run``)."""

    source = Path(notify.__file__).read_text(encoding="utf-8")
    run = source[
        source.index("    def _run(") : source.index("    def _remove_old_logs")
    ]
    assert run.count("read(db, self.today") == 1
    assert "message(db" not in run
    assert "text(card)" in run and "caption(card)" in run and "draw(card)" in run


def test_the_data_texts_are_escaped_on_the_card():
    """AC-1 (#754): no text of the data makes a tag of the page."""

    evil = "<script>alert(1)</script>&<b>"
    indexes = [
        {**_us("SPX", 7561.67, -0.004), "source": {"label": f"{evil} x"}},
        {
            "symbol": "<i>",
            "name": evil,
            "status": "unavailable",
            "reason": "fetch_failed",
        },
    ]
    view = _view([_pick(1, "1234", evil, reasons=[{"text": evil, "refs": []}])])
    view["sectors"] = [{"name": evil, "direction_text": "可能正向"}]
    pages = [
        notify_card.card_html(_card(view, indexes)),
        notify_card.card_html(
            _card(_view(status="missing", failure={**FAILURE, "reason_text": evil}))
        ),
    ]
    for html in pages:
        page = Page(html)
        assert page.tags <= TAGS, page.tags - TAGS
        assert evil in "".join(page.text)
        assert "<script>" not in html and "&lt;script&gt;" in html
    # Nothing outside the file: no URL, the policy forbids any fetch.
    assert "http" not in pages[0].replace("http-equiv", "")
    assert "default-src 'none'" in pages[0]
    text = notify.text(_card(view, indexes))
    assert "<script>" not in text and "&lt;script&gt;" in text


def test_the_caption_says_the_date_count_and_mark():
    assert notify.caption(_card()) == (
        "<b>AI 持有名單 09/07（一）</b>・2 檔・AI 推論，未經驗證"
    )
    before = _card(_view(session="2026-09-04", failure=FAILURE))
    assert notify.caption(before) == (
        "<b>AI 持有名單 09/04（五）</b>・09/04 的名單・2 檔・AI 推論，未經驗證"
    )
    none = _card(_view(status="missing", failure=FAILURE))
    assert notify.caption(none) == (
        "<b>AI 持有名單 09/07（一）</b>・今天的 AI 持有名單沒有產出（呼叫逾時）"
    )
    assert notify.caption(_card(_view(status="missing"))) == (
        f"<b>AI 持有名單 09/07（一）</b>・{notify.AI_LIST_MISSING['hold']}"
    )
    # No count on a list that is not there (not 「0 檔」).
    assert 'class="count"' not in notify_card.card_html(none)


def test_the_cards_height_follows_its_blocks():
    p = notify_card
    none = _card(_view(status="missing"))
    base = (
        2 * p.PAD
        + p.HEAD_TITLE_H
        + p.HEAD_LINE_H
        + p.HEAD_LINE_H  # 尚無 AI 持有名單
        + p.GAP
        + p.MORE_H  # the rule list's line
        + p.GAP
        + 2
        + p.US_TITLE_H
        + 4 * p.US_ROW_H
        + p.SOURCE_H
    )
    assert p.card_height(none) == base
    pick = p.AI_LINE_H + 2 * p.AI_LEVELS_H + p.AI_REASON_H
    section = (
        p.GAP
        + 2
        + p.AI_TITLE_H
        + p.AI_META_H
        + p.AI_HEAD_H
        + p.AI_REASON_H
        + p.AI_HEAD_H
        + p.AI_LINE_H  # one sector
    )
    done = _card(_view([_pick(1)]))
    assert p.card_height(done) == base - p.HEAD_LINE_H + section + pick
    corp = _card(_view([_pick(1, corporate_action_on_session=True)]))
    assert p.card_height(corp) == p.card_height(done) + p.AI_NOTE_H
    failed = _card(_view([_pick(1)], session="2026-09-04", failure=FAILURE))
    assert p.card_height(failed) == p.card_height(done) + p.HEAD_NOTE_H
    ten = _card(_view(TEN))
    assert p.card_height(ten) == p.card_height(done) + 9 * pick
    # A US row with a note has a second line.
    behind = _card(
        _view([_pick(1)]), [*US[:3], _us("SOX", 1.0, 0.01, "2026-09-03", "stale")]
    )
    assert p.card_height(behind) == p.card_height(done) + 4 * p.US_NOTE_H
    # The days a source got wrong are a line of their own (#1888).
    assert p.card_height(_card(_view([_pick(1)]), _wrong(1))) == (
        p.card_height(done) + 5 * p.US_NOTE_H
    )
    same_day = [*US[:3], {**US[3], "rejected_dates": ["2026-09-03"]}]
    assert p.card_height(_card(_view([_pick(1)]), same_day)) == (
        p.card_height(done) + p.US_NOTE_H
    )


def _wrong(days):
    """Four closes of two dates; SOX's last DAYS sessions had a wrong row (#1888)."""

    dates = ["2026-08-31", "2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"]
    sox = _us("SOX", 10000.0, 0.01, "2026-08-28", "stale")
    return [*US[:3], {**sox, "rejected_dates": dates[-days:]}]


def test_the_days_a_source_got_wrong_are_the_rows_last_line():
    page = Page(notify_card.card_html(_card(indexes=_wrong(2))))
    row = next(cells for cells in page.rows if cells[0] == "費半")
    assert row[-2:] == ["（08/28 收盤） 非最新", "（09/03、09/04 資料有誤）"]


# --- pages (#1178) ---------------------------------------------------------------------


LONG_REASON = (
    "根據收盤創 20 日新高且成交量放大到五日均量的兩倍，外資連三日買超，推論突破格局成形，"
    "留意前高壓力與量能是否延續"
)
# Every pick at its tallest: a corporate-action note and a reason of two lines.
FULL = [
    _pick(
        n,
        f"{2000 + n}",
        f"長名{n}",
        corporate_action_on_session=True,
        reasons=[{"text": LONG_REASON, "refs": []}],
    )
    for n in range(1, 11)
]
LONG_SECTORS = [
    {"name": name, "direction_text": "正負互見，留意權值股與外資期貨部位"}
    for name in ("半導體業", "電腦及週邊設備業", "光電業", "電子零組件業", "其他電子業")
]


def _page_text(html: str) -> str:
    """The page's text (its body: not the styles)."""

    return "".join(Page(html[html.index("<body>") :]).text)


def _classed(html: str, name: str) -> list[str]:
    """The texts of the page's ``div.<name>`` (one line each), unescaped."""

    pattern = rf'<div class="{name}(?: [^"]*)?">(.*?)</div>'
    return [unescape(text) for text in re.findall(pattern, html)]


def _paged(case: str):
    view = {
        "empty": _view([]),
        "failed": _view(status="missing", failure=FAILURE),
        "one": _view(FULL[:1]),
        "five": _view(FULL[:5]),
        "ten": _view(FULL),
        "sectors": _view(FULL, session="2026-09-04", failure=FAILURE),
    }[case]
    if case == "empty":
        view["empty_text"] = "今天 AI 沒有列股票：候選池沒有符合條件的股票"
    if case == "sectors":
        view["sectors"] = LONG_SECTORS
    return _card(view, CARD_US)


@pytest.mark.parametrize(
    "case, count",
    [
        ("empty", 1),
        ("failed", 1),
        ("one", 1),
        ("five", 2),
        ("ten", 3),
        ("sectors", 3),
    ],
)
def test_the_card_is_paged_to_a_phone_screen_without_splitting_a_pick(case, count):
    """AC-1 (#1178): the page count, each page at most PAGE_HEIGHT, no pick split, the
    picks from page 2, a short head on each later page; the pages together have the
    text's picks, levels and US lines, item for item."""

    card = _paged(case)
    pages = notify_card.pages(card)
    assert len(pages) == count
    assert all(page.height <= notify_card.PAGE_HEIGHT for page in pages)
    texts = [_page_text(page.html) for page in pages]
    if count == 1:
        assert pages[0].html == notify_card.card_html(card)
        assert pages[0].height == notify_card.card_height(card)
        assert "第 1／" not in texts[0]
    else:
        # The overview: the head, the model line, 大盤, 族群, the rule list, the US.
        overview = texts[0]
        assert f"第 1／{count} 頁" in overview
        for word in (card.ai.meta, "大盤", *card.ai.sector_items, card.rule_line):
            assert word in overview
        assert "隔夜美股" in overview
        assert not any(pick.head in overview for pick in card.ai.picks)
        day = notify.day_label(card.ai.session_date)
        for number, page_text in enumerate(texts[1:], start=2):
            assert page_text.startswith(
                f"AI 持有名單 {day}{notify.AI_LIST_MARK}第 {number}／{count} 頁"
            )
    # Each pick whole on one page (its head, both levels lines, its note and its
    # reason together), in rank order.
    order = []
    for pick in card.ai.picks:
        holders = [n for n, page_text in enumerate(texts) if pick.head in page_text]
        assert len(holders) == 1, pick.head
        whole = notify_card._pick_html(pick)
        assert whole in pages[holders[0]].html
        assert len(pick.level_lines) == 2 and pick.note and pick.reason
        assert "｜".join(pick.level_lines) == pick.levels
        order.append(holders[0])
    assert order == sorted(order)
    # The levels lines of the pages, in order, are the text's levels.
    levels = [line for page in pages for line in _classed(page.html, "levels")]
    assert levels == [line for pick in card.ai.picks for line in pick.level_lines]
    # The pages together and the text: the same picks, levels and US lines.
    text = notify.text(card)
    heads = [
        head
        for page in pages
        for head in re.findall(r'<span class="name line">(.*?)</span>', page.html)
    ]
    assert heads == [pick.head for pick in card.ai.picks]
    for pick in card.ai.picks:
        assert f"<b>{pick.head}</b>｜{pick.method}" in text
        assert f"{notify.INDENT}{pick.levels}{pick.note}" in text
        assert f"{notify.INDENT}{pick.reason}" in text
    lines = text.splitlines()
    rows = [row for page in pages for row in Page(page.html).rows]
    assert len(rows) == len(card.us.rows) == 4
    for row, cells in zip(card.us.rows, rows, strict=True):
        if row.close is None:  # 「無資料（抓取失敗）」
            assert cells == [row.label, row.note]
            assert f"{row.label}{notify.INDENT}{row.note}" in lines
            continue
        label, close, change, *_note = cells
        line = f"{notify.esc(label)}{notify.INDENT}{close}{notify.INDENT}{change}"
        mark = notify.US_MARKS.get(row.tone or "")
        assert (f"{mark} {line}" if mark else line) in lines
    if card.ai.failure:
        assert card.ai.failure in texts[0] and card.ai.failure in text


def test_an_overview_too_tall_for_one_page_goes_on_to_the_next():
    """#1178: a block of the overview that does not fit moves to the next page whole,
    with the short head; the picks still start on a page of their own."""

    many = [_us("SPX", 7561.67 + n, 0.004, f"2026-09-0{1 + n % 3}") for n in range(14)]
    card = _card(_view(FULL), many)
    assert notify_card.us_height(card) > (
        notify_card.PAGE_HEIGHT
        - 2 * notify_card.PAD
        - notify_card.head_height(card)
        - notify_card.ai_top_height(card)
        - notify_card.RULE_H
    )
    pages = notify_card.pages(card)
    texts = [_page_text(page.html) for page in pages]
    assert len(pages) == 4
    assert all(page.height <= notify_card.PAGE_HEIGHT for page in pages)
    assert "隔夜美股" not in texts[0] and card.rule_line in texts[0]
    assert "第 2／4 頁" in texts[1] and "隔夜美股" in texts[1]
    assert not any(pick.head in texts[1] for pick in card.ai.picks)
    # Same rows, same order (the text's lines).
    assert len(Page(pages[1].html).rows) == 14


def test_a_page_filled_to_its_last_px_is_one_page(monkeypatch):
    """#1178: a card exactly PAGE_HEIGHT tall is one page; one px more is paged."""

    card = _card(_view(FULL), CARD_US)
    whole = notify_card.card_height(card)
    # The default layout: its second page holds six picks.
    second = notify_card.pages(card)[1].height
    monkeypatch.setattr(notify_card, "PAGE_HEIGHT", whole)
    assert len(notify_card.pages(card)) == 1
    monkeypatch.setattr(notify_card, "PAGE_HEIGHT", whole - 1)
    assert len(notify_card.pages(card)) > 1
    # A pick page filled to its last px keeps the pick; one px less moves it on.
    monkeypatch.setattr(notify_card, "PAGE_HEIGHT", second)
    picks = [page.html.count('class="pick"') for page in notify_card.pages(card)]
    monkeypatch.setattr(notify_card, "PAGE_HEIGHT", second - 1)
    fewer = [page.html.count('class="pick"') for page in notify_card.pages(card)]
    assert picks[1] == 6 and fewer[1] == 5


def test_a_block_taller_than_a_page_is_no_drawing(tmp_path, monkeypatch):
    """#1178: Telegram would shrink it, so the text goes (``too_tall``), and no browser
    runs."""

    many = [_us("SPX", 7561.67 + n, 0.004, f"2026-09-0{1 + n % 3}") for n in range(30)]
    card = _card(_view(FULL), many)
    assert max(page.height for page in notify_card.pages(card)) > 1080
    drawn = notify_card.render(card, browser=_fake_browser(tmp_path, "exit 9"))
    assert drawn.pages == () and drawn.reason == "too_tall"


# --- drawing ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def private_temp(monkeypatch):
    """Each test its own system temp directory (#754 review 6888784128): the backend job
    runs the suite in parallel, and another worker's drawing must not count here."""

    # A short path in the real temp directory, not tmp_path: Chromium's profile holds a
    # Unix socket, whose path has a limit of about 108 bytes (abort, exit -6).
    temp = Path(tempfile.mkdtemp(prefix="nc-"))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    yield temp
    shutil.rmtree(temp, ignore_errors=True)


def _fake_browser(tmp_path, script: str) -> str:
    path = tmp_path / "browser"
    path.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def test_no_browser_is_a_reason(monkeypatch):
    monkeypatch.setenv(notify_card.BROWSER_ENV, "/nonexistent/chromium")
    drawn = notify_card.render(_card())
    assert drawn.pages == () and drawn.reason == "no_browser"


def test_a_temp_dir_that_cannot_be_made_is_a_reason_not_an_exception(
    tmp_path, monkeypatch
):
    """Review 6888784128 必修 1: a full disk or no write access; the text goes instead."""

    def refused(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tempfile, "mkdtemp", refused)
    drawn = notify_card.render(_card(), browser=_fake_browser(tmp_path, "exit 0"))
    assert drawn.pages == () and drawn.reason == "error:OSError"


def test_the_browser_gets_no_token_or_credential(tmp_path):
    environ = {
        "PATH": "/usr/bin",
        "LANG": "C.UTF-8",
        "TELEGRAM_BOT_TOKEN": "123:x",
        "TELEGRAM_CHAT_ID": "1",
        "GH_TOKEN": "g",
        "CLAUDE_CODE_OAUTH_TOKEN": "c",
    }
    env = notify_card.browser_environment(tmp_path, environ)
    assert env == {
        "PATH": "/usr/bin",
        "LANG": "C.UTF-8",
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "TMPDIR": str(tmp_path),
    }


@linux_only
@pytest.mark.parametrize(
    "script, reason",
    [
        ("exit 3", "exit_3"),
        ("exit 0", "empty_png"),
        # A file that is no PNG.
        (
            'for a; do case "$a" in --screenshot=*) echo x > "${a#--screenshot=}";;'
            " esac; done",
            "empty_png",
        ),
    ],
)
def test_a_browser_that_fails_is_a_reason_and_leaves_nothing(
    tmp_path, private_temp, script, reason
):
    drawn = notify_card.render(_card(), browser=_fake_browser(tmp_path, script))
    assert drawn.pages == () and drawn.reason == reason
    assert os.listdir(private_temp) == []


@linux_only
def test_a_browser_past_the_time_limit_is_killed_with_its_children(
    tmp_path, private_temp
):
    pid_file = tmp_path / "child.pid"
    browser = _fake_browser(tmp_path, f"sleep 60 & echo $! > {pid_file}; wait")
    drawn = notify_card.render(_card(), browser=browser, timeout=1.0)
    assert drawn.pages == () and drawn.reason == "timeout"
    assert drawn.seconds < 10
    child = int(pid_file.read_text())
    # The child of the group is gone too (killed, then reaped by its parent's death or
    # tini; at most a zombie). Right after the kill a loaded runner can still show it
    # as R while it dies (CI 2026-11-17 and 2026-11-22), so poll briefly; a child the
    # kill missed sleeps (S) and never gets there.
    deadline = time.monotonic() + 10
    while True:
        try:
            state = Path(f"/proc/{child}/stat").read_text().split()[2]
        except FileNotFoundError:
            state = "gone"
        if state in ("gone", "Z") or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert state in ("gone", "Z")
    assert os.listdir(private_temp) == []


@linux_only
def test_the_browser_gets_the_page_the_size_and_a_profile_in_the_temp_dir(
    tmp_path, private_temp, monkeypatch
):
    """A fake browser that copies its page and environment and writes a tiny PNG."""

    monkeypatch.setenv(
        "TELEGRAM_BOT_TOKEN", "123456789:AAFakeTokenForTestsOnly_abcdefghijk"
    )
    seen = tmp_path / "seen"
    png = notify_card.PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" + (8).to_bytes(4, "big") * 2
    (tmp_path / "tiny.png").write_bytes(png)
    script = (
        f'echo "$@" > {seen}/args; echo "$HOME" > {seen}/home; env > {seen}/env\n'
        'for a; do case "$a" in\n'
        f'  --screenshot=*) cp {tmp_path}/tiny.png "${{a#--screenshot=}}";;\n'
        f'  file://*) cp "${{a#file://}}" {seen}/card.html;;\n'
        "esac; done"
    )
    seen.mkdir()
    drawn = notify_card.render(_card(), browser=_fake_browser(tmp_path, script))
    assert drawn.reason is None and [page.png for page in drawn.pages] == [png]
    assert (drawn.pages[0].width, drawn.pages[0].height) == (8, 8)
    args = (seen / "args").read_text()
    assert (
        f"--window-size={notify_card.WIDTH},{notify_card.card_height(_card())}" in args
    )
    assert f"--user-data-dir={private_temp}/stock-notify-card-" in args
    assert (seen / "home").read_text().startswith(f"{private_temp}/stock-notify-card-")
    assert "TELEGRAM" not in (seen / "env").read_text()
    assert (seen / "card.html").read_text(encoding="utf-8") == notify_card.card_html(
        _card()
    )
    assert os.listdir(private_temp) == []


@linux_only
def test_each_page_is_drawn_by_its_own_browser_run(tmp_path, private_temp):
    """#1178: one browser run a page, in order, each with its page's height and file;
    a page that fails fails the drawing, and nothing is left."""

    seen = tmp_path / "seen"
    seen.mkdir()
    png = notify_card.PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" + (8).to_bytes(4, "big") * 2
    (tmp_path / "tiny.png").write_bytes(png)
    script = (
        f'echo "$@" >> {seen}/calls\n'
        'for a; do case "$a" in\n'
        f'  --screenshot=*) cp {tmp_path}/tiny.png "${{a#--screenshot=}}";;\n'
        "esac; done"
    )
    card = _card(_view(FULL), CARD_US)
    pages = notify_card.pages(card)
    drawn = notify_card.render(card, browser=_fake_browser(tmp_path, script))
    assert drawn.reason is None and len(drawn.pages) == len(pages) == 3
    calls = (seen / "calls").read_text().splitlines()
    assert len(calls) == 3
    for number, (call, page) in enumerate(zip(calls, pages, strict=True), start=1):
        assert f"--window-size={notify_card.WIDTH},{page.height}" in call
        assert f"/card-{number}.png" in call and call.endswith(f"/card-{number}.html")
    assert os.listdir(private_temp) == []
    # The second page fails: no drawing at all.
    failing = (
        'case "$*" in *card-2.html*) exit 4;; esac\n'
        'for a; do case "$a" in\n'
        f'  --screenshot=*) cp {tmp_path}/tiny.png "${{a#--screenshot=}}";;\n'
        "esac; done"
    )
    drawn = notify_card.render(card, browser=_fake_browser(tmp_path, failing))
    assert drawn.pages == () and drawn.reason == "exit_4"
    assert os.listdir(private_temp) == []


@linux_only
def test_all_the_pages_share_the_drawings_time(tmp_path, private_temp):
    """#1178: RENDER_TIMEOUT_SECONDS is for all the pages together (the worst run's
    sum in notify.TIME_LIMIT_MINUTES): three pages of 0.6 s each within 1 s is a
    timeout, well before 1.8 s, and nothing is left."""

    png = notify_card.PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" + (8).to_bytes(4, "big") * 2
    (tmp_path / "tiny.png").write_bytes(png)
    script = (
        "sleep 0.6\n"
        'for a; do case "$a" in\n'
        f'  --screenshot=*) cp {tmp_path}/tiny.png "${{a#--screenshot=}}";;\n'
        "esac; done"
    )
    card = _card(_view(FULL), CARD_US)
    assert len(notify_card.pages(card)) == 3
    drawn = notify_card.render(
        card, browser=_fake_browser(tmp_path, script), timeout=1.0
    )
    assert drawn.pages == () and drawn.reason == "timeout"
    assert drawn.seconds < 1.8
    assert os.listdir(private_temp) == []


def _pixels(png: bytes) -> tuple[int, int, list[bytes]]:
    """(width, channels, rows of pixel bytes) of an 8-bit RGB or RGBA PNG."""

    width, height = notify_card.png_size(png)
    at, data = 8, b""
    depth = kind = None
    while at < len(png):
        size = int.from_bytes(png[at : at + 4], "big")
        name, body = png[at + 4 : at + 8], png[at + 8 : at + 8 + size]
        if name == b"IHDR":
            depth, kind = body[8], body[9]
        elif name == b"IDAT":
            data += body
        at += 12 + size
    assert depth == 8 and kind in (2, 6)
    channels = 3 if kind == 2 else 4
    raw = zlib.decompress(data)
    stride = width * channels
    rows, previous = [], bytes(stride)
    for y in range(height):
        kind_of_filter = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up = previous[x]
            corner = previous[x - channels] if x >= channels else 0
            if kind_of_filter == 1:
                line[x] = (line[x] + left) & 255
            elif kind_of_filter == 2:
                line[x] = (line[x] + up) & 255
            elif kind_of_filter == 3:
                line[x] = (line[x] + (left + up) // 2) & 255
            elif kind_of_filter == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                guess = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                line[x] = (line[x] + guess) & 255
        rows.append(bytes(line))
        previous = rows[-1]
    return width, channels, rows


def _blank(row: bytes, channels: int) -> bool:
    background = bytes.fromhex("0b0f1a")
    return all(row[x : x + 3] == background for x in range(0, len(row), channels))


BROWSER = notify_card.find_browser()
# The runner has /usr/bin/chromium too, so this test runs in the backend job beside the
# docker job's image. There it shares 4 cores with the other xdist workers: 91 green runs
# took about 15 s at the median, 25 at p95 and up to 33 per case, and three runs on
# 2026-11-16 were cut at 30 s (#824). The test checks the drawing, not the speed; notify
# still uses RENDER_TIMEOUT_SECONDS (1.53 s at 08:45 on 2026-11-16).
RUNNER_RENDER_TIMEOUT_SECONDS = 120.0


@pytest.mark.skipif(
    BROWSER is None, reason="no Chromium (the image has it: docker job)"
)
@pytest.mark.parametrize(
    "case", ["two", "ten", "full", "failed", "missing", "short", "hold-second"]
)
def test_the_images_chromium_draws_the_card(private_temp, monkeypatch, case):
    """AC-2 (#754), AC-3 (#1178): the real drawing, in the backend image, of each page.
    Each window is drawn EXTRA px taller than its page's height: below that height there
    is only the page's background, and the last block's bottom edge sits PAD above it
    (the heights are neither short nor long, review 6888784128 建議 4). Without EXTRA a
    page is at most 1080x2160 px."""

    view = {
        "two": _view(
            [_pick(1, corporate_action_on_session=True), _pick(2, "9999", "範例", None)]
        ),
        "ten": _view(TEN),
        "full": _view(FULL, session="2026-09-04", failure=FAILURE),
        "failed": _view([_pick(1)], session="2026-09-04", failure=FAILURE),
        "missing": _view(status="missing", failure=FAILURE),
        "short": _short_view(),
        "hold-second": _view(TEN[:5]),
    }[case]
    # #1232 (review 7395347741 建議 2): the short list's card, the first message, has
    # its line under the title and no rule line; the hold list's, the second, no US.
    card = {
        "short": lambda: notify.content(
            MONDAY, view, CARD_US, RULES, kind="short", show_rule=False
        ),
        "hold-second": lambda: notify.content(MONDAY, view, CARD_US, RULES, us=False),
    }.get(case, lambda: _card(view, CARD_US))()
    laid_out = notify_card.pages(card)
    assert len(laid_out) == {"two": 1, "ten": 3, "full": 3, "short": 2}.get(case, 1)
    html = laid_out[0].html
    assert ('class="shortnote"' in html) == (case == "short")
    assert ('<section class="us">' in html) == (case != "hold-second")
    assert ("規則名單" in _page_text(html)) == (case != "short")
    extra = 40
    limit = notify_card.PAGE_HEIGHT
    monkeypatch.setattr(notify_card, "PAGE_HEIGHT", limit + extra)
    monkeypatch.setattr(
        notify_card,
        "pages",
        lambda _card: tuple(
            notify_card.CardPage(page.html, page.height + extra) for page in laid_out
        ),
    )
    drawn = notify_card.render(card, timeout=RUNNER_RENDER_TIMEOUT_SECONDS)
    assert drawn.reason is None, drawn.reason
    assert len(drawn.pages) == len(laid_out)
    scale = notify_card.SCALE
    for page, png in zip(laid_out, drawn.pages, strict=True):
        height = page.height
        assert height * scale <= limit * scale == 2160
        assert (png.width, png.height) == (
            notify_card.WIDTH * scale,
            (height + extra) * scale,
        )
        _width, channels, rows = _pixels(png.png)
        assert all(_blank(row, channels) for row in rows[height * scale :])
        edge = (height - notify_card.PAD) * scale
        # The last block's bottom: a section's border, or the rule line's text (no
        # border: the second message ends with it, #1232) within its own height.
        band = notify_card.MORE_H * scale if case == "hold-second" else 4
        assert not all(_blank(row, channels) for row in rows[edge - band : edge])
        assert all(_blank(row, channels) for row in rows[edge + 2 : height * scale])
    assert os.listdir(private_temp) == []


WIDE = {
    "entry": {"type": "breakout", "low": 1233.0, "high": 1286.5},
    "stop": 1186.0,
    "target_1": 1343.5,
    "target_2": 1454.5,
    "risk_reward": 2.33,
}
OVERFLOW_SCRIPT = (
    "<script>document.body.setAttribute('data-overflow', String("
    "Array.from(document.querySelectorAll('header, div, span, h1, h2'))"
    ".filter((e) => e.scrollWidth > e.clientWidth + 1).length));</script>"
)


@pytest.mark.skipif(
    BROWSER is None, reason="no Chromium (the image has it: docker job)"
)
def test_the_images_chromium_cuts_no_levels_or_sector_line(private_temp):
    """PR #1153 review 1: four-digit prices with a second target and five sectors fit
    the card's width (no element wider than its box). The page's own policy forbids
    scripts, so the test page drops it and counts the overflowing elements itself."""

    view = _view(
        [
            _pick(1, "2330", "台積電", WIDE, corporate_action_on_session=True),
            _pick(
                2,
                "3008",
                "大立光",
                {**WIDE, "entry": {"type": "pullback", "low": 1233.0, "high": 1286.5}},
            ),
        ]
    )
    view["sectors"] = [
        {"name": name, "direction_text": "正負互見"}
        for name in (
            "半導體業",
            "電腦及週邊設備業",
            "光電業",
            "電子零組件業",
            "其他電子業",
        )
    ]
    card = _card(view, CARD_US)
    # And the pages of ten such picks (#1178): the short heads too.
    ten = dict(
        view,
        picks=[{**view["picks"][n % 2], "rank": n + 1} for n in range(10)],
        session_date="2026-09-04",
        failure=FAILURE,
    )
    paged = notify_card.pages(_card(ten, CARD_US))
    assert len(paged) == 3
    whole = notify_card.CardPage(
        notify_card.card_html(card), notify_card.card_height(card)
    )
    for page in (whole, *paged):
        dom = _overflow_dom(page.html, page.height)
        assert 'data-overflow="0"' in dom, dom[:500]


@pytest.mark.skipif(
    BROWSER is None, reason="no Chromium (the image has it: docker job)"
)
@pytest.mark.parametrize("days", [1, 2, 5])
def test_the_images_chromium_fits_the_days_a_source_got_wrong(private_temp, days):
    """#1888: each note is one line high and inside its cell, in the image's fonts."""

    card = _card(indexes=_wrong(days))
    script = (
        "<script>document.body.setAttribute('data-notes', "
        "Array.from(document.querySelectorAll('.us .note')).map((e) => "
        "e.scrollWidth <= e.clientWidth && e.getBoundingClientRect().height <= "
        f"{notify_card.US_NOTE_H} ? 'ok' : 'cut').join(' '));</script>"
    )
    html = notify_card.card_html(card).replace("</body>", script + "</body>")
    dom = _overflow_dom(html, notify_card.card_height(card))
    assert 'data-overflow="0"' in dom, dom[:500]
    assert 'data-notes="ok ok ok ok ok"' in dom, dom[:500]


def _overflow_dom(html: str, height: int) -> str:
    """The page drawn without its policy and with OVERFLOW_SCRIPT, as the browser's DOM."""

    html = html.replace(
        f'<meta http-equiv="Content-Security-Policy" content="{notify_card.CSP}">', ""
    ).replace("</body>", OVERFLOW_SCRIPT + "</body>")
    work = Path(tempfile.mkdtemp(prefix="ov-"))
    try:
        (work / "card.html").write_text(html, encoding="utf-8")
        command = [
            arg
            for arg in notify_card.browser_command(BROWSER, work, height)
            if not arg.startswith("--screenshot")
        ]
        command.insert(-1, "--dump-dom")
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=RUNNER_RENDER_TIMEOUT_SECONDS,
            env=notify_card.browser_environment(work),
            cwd=work,
        ).stdout
    finally:
        shutil.rmtree(work, ignore_errors=True)
