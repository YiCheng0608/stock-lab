"""Price wordings in a text (Issues #1058, #1202; docs/spec/premarket_ai.md 核對).

3a: a stock without usable rule levels gets no price in the pre-market AI's
reasons.  ``price_mentions`` is the one test of "this text writes a price",
shared by ``worker.premarket_reading.check`` and ``worker.ai_list_reading``
(``checks_json.price_mentions``).  It only uses the standard library.

First the parts that are no price are taken out, then what is left is searched:

- **a price**: a number with two decimals (「收盤 85.30」「1,234.50」), a
  number before 元 (「85 元附近」「85元」「85.5 元」), or an integer or a
  one-decimal number right after one of PRICE_WORDS (#1202: 「漲停收146.5」
  「前收226.5」「60日高819」「收在 1,050」; both numbers of 「支撐 85～88」).
  Between the word and the number only spaces and at most one of _LINKS
  (在／於／至／到／為／約／近／回到／落在／鎖於); 收／收盤／收在 after
  營／吸／接… is no price word, and a bare 開／高／低 is none (「公開55GB」
  「風險比低於1.2」).  A number followed by a count or a length (_COUNTS:
  日／天／根／連／線／MA／冒號…) is none: 「收 3 根紅 K」「站上 5 日線」
  「收集於 08:15」; the number is a whole one (「收盤 1,050 週線」 is none, not
  「1」) and a range counts whole or not at all (「站上 5～10 日線」 is none).
- **no price**: a quoted news title (the whole text, or the inside of 「」『』“”
  with a character that is no digit is part of one of TITLES), a stock's
  「<代號> <名稱>」 of NAMES (「8069 元太」), a date (2026-11-26, 2026/11/26,
  2026.11.26, 114/11/26, 11/26, 11 月 26 日; not inside a number:
  「85.30/86.00」 is two prices), a per-share figure (EPS／每股盈餘／每股純益／
  每股淨值／股利／配息／配股／除息 at most 6 characters before the number, none
  of them 價 or a punctuation mark: 「EPS 3.25 元」「除息 2.5 元」), a percent
  (3.25%, 3.25 ％, 0.50 個百分點, 2.35 百分點), a ratio (1.85 倍, 量比 1.85;
  1 or 2 characters between, none of them 價, a digit or a punctuation mark:
  「量比僅0.38」「量比只有 0.48」, #1202; a number before 元 stays a price:
  「量比放大85.30元」), an amount or a count (12.34 億, 12.34 百萬元, 3.5 萬張, 1,234 張, 1,000 股; a
  unit that starts another word is none: 「85.30 萬一」「85.30 股價」) and index
  points (23,456.78 點).  A bare 「11.26」 cannot be told from a price and counts
  as one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_NUM = r"[0-9][0-9,]*(?:\.[0-9]+)?"
_RANGE = rf"{_NUM}(?:\s*[～~]\s*{_NUM})?"
_QUOTE = re.compile(r"「([^「」]*)」|『([^『』]*)』|“([^“”]*)”")
# A quote of digits alone (「85.30」) is no title quote even when a title has it.
_WORDY = re.compile(r"[^\s0-9.,%％～~+\-/]")
# Dates: not inside a number either side (「85.30/86.00」 is two prices, #1060 review 2).
_DATES = re.compile(
    r"(?<![0-9.,])(?:[0-9]{4}[-/.][0-9]{1,2}[-/.][0-9]{1,2}"
    r"|[0-9]{2,3}/[0-9]{1,2}/[0-9]{1,2}"
    r"|[0-9]{1,2}/[0-9]{1,2}"
    r"|[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日)(?![0-9]|[.,][0-9])"
)
PER_SHARE_WORDS = (
    "EPS",
    "每股盈餘",
    "每股純益",
    "每股淨值",
    "股利",
    "配息",
    "配股",
    "除息",
)
PER_SHARE_LOOKBEHIND = 6
# At most 6 characters between the word and the number, none of them 價 or a
# punctuation mark: 「配息後股價 85.30 元」 is a price (#1060 review suggestion 1).
_PER_SHARE = re.compile(
    rf"(?:{'|'.join(PER_SHARE_WORDS)})[^0-9價，、；。,;]{{0,{PER_SHARE_LOOKBEHIND}}}?"
    rf"{_RANGE}(?:\s*元)?",
    re.IGNORECASE,
)
# 量比 as the input's volume_ratio_20d, written without 倍; at most 2 characters
# between, none of them 價, a digit or a punctuation mark: 「量比僅0.38」 (#1202).
# A number before 元 stays a price: 「量比放大85.30元」.
_RATIO_WORD = re.compile(
    rf"量比(?:\s*[^0-9價\s，、；。,;:：]{{1,2}})?\s*{_RANGE}(?![0-9]|[.,][0-9]|\s*元)"
)
# A unit is no unit when it starts another word: 「85.30 萬一跌破」「85.30 股價」
# (#1060 review suggestion 2).
_UNITS = r"兆|億|百萬|千萬(?=\s*(?:元|張|股))|萬(?!一)|千(?!萬)|仟"
_NOT_PRICE = re.compile(
    rf"[+-]?{_RANGE}\s*(?:%|％|個?百分點|倍|點"
    rf"|(?:{_UNITS})\s*(?:元|張|股(?!價))?|張|股(?!價))"
)
# A price word right before an integer or a one-decimal number (#1202):
# 「漲停收146.5」「收盤 818」「前收226.5」「60日高819」「站上 65.5」.
PRICE_WORDS = (
    "收盤",
    "收在",
    "收",
    "開盤",
    "開在",
    "最高",
    "最低",
    "高點",
    "低點",
    "前高",
    "前低",
    "日高",
    "日低",
    "漲停",
    "跌停",
    "站上",
    "站回",
    "跌破",
    "失守",
    "突破",
    "回測",
    "守住",
    "壓力",
    "支撐",
    "價格",
    "股價",
    "價位",
)
# 收 of 營收／吸收／接收… is no 收盤.
_NOT_CLOSE = "營吸接徵稅簽驗沒採豐秋"
_LINKS = r"(?:在|於|至|到|為|約|近|回到|落在|鎖於)"
# Not a count or a length: 「收 3 根紅 K」「站上 5 日線」「漲停 2 天」「08:15」.
_COUNTS = (
    r"日|天|週|周|月|年|季|根|檔|次|成|家|名|個|條|筆|連|線|分|秒|[Kk]|MA|ma|GB|[:：]"
)
# Whole numbers only (#1203 review 1): 「1,050 週線」 is no 「1」, 「818,」 is 「818」.
_WORD_NUM = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9])?"
_WORD_END = rf"(?![0-9]|[.,][0-9]|\s*(?:{_COUNTS}))"
# 收盤／收在 take 收's exclusions too (#1203 review 2): 「營收在 50」.
_WORDS = "|".join(
    [rf"(?<![{_NOT_CLOSE}])收(?:盤|在)?"]
    + [word for word in PRICE_WORDS if not word.startswith("收")]
)
# A range counts whole or not at all: 「站上 5～10 日線」 is none.
_WORD_PRICE = re.compile(
    rf"(?:{_WORDS})\s*(?:{_LINKS}\s*)?(?<![0-9.,])({_WORD_NUM}){_WORD_END}"
    rf"(?:\s*[～~]\s*({_WORD_NUM}){_WORD_END})?(?!\s*[～~]\s*[0-9])"
)
_PRICE = re.compile(
    r"(?<![0-9.,])(?:[0-9][0-9,]*\.[0-9]{2}(?![0-9])(?:\s*元)?"
    rf"|{_NUM}\s*元)"
)


def _no_titles(text: str, titles: list[str]) -> str:
    def quoted(match: re.Match[str]) -> str:
        inside = next(group for group in match.groups() if group is not None).strip()
        if _WORDY.search(inside) and any(inside in title for title in titles):
            return " "
        return match.group(0)

    return _QUOTE.sub(quoted, text)


def _no_names(text: str, names: list[tuple[str, str]]) -> str:
    """Take out 「<代號> <名稱>」: 「8069 元太」 is no 「8069 元」 (#1060 review 1)."""

    for symbol, name in names:
        if symbol and name:
            text = re.sub(
                rf"(?<![0-9A-Za-z]){re.escape(symbol)}\s*{re.escape(name)}", " ", text
            )
    return text


def price_mentions(
    text: str,
    titles: Iterable[str] = (),
    names: Iterable[tuple[str, str]] = (),
) -> list[str]:
    """The price wordings of TEXT in order (「85.30」「85 元」); [] when it has none.

    TITLES are the news titles that may be quoted (the ones the reasons cite);
    NAMES the (symbol, name) pairs of the stocks the text may name."""

    titles = [title for title in titles if title]
    if text.strip() in titles:
        return []
    text = _no_titles(text, titles)
    text = _no_names(text, [(s or "", n or "") for s, n in names])
    for pattern in (_DATES, _PER_SHARE, _RATIO_WORD, _NOT_PRICE):
        text = pattern.sub(" ", text)
    found = [(m.start(), m.end(), m.group(0)) for m in _PRICE.finditer(text)]
    for match in _WORD_PRICE.finditer(text):
        for group in (1, 2):
            start, end = match.span(group)
            if start >= 0 and not any(a < end and start < b for a, b, _ in found):
                found.append((start, end, match.group(group)))
    return [mention for _, _, mention in sorted(found)]
