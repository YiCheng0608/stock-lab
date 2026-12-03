"""``worker.price_mentions`` (#1202): 量比 with a word between, price words."""

import pytest

from worker.price_mentions import price_mentions

# (text, the price wordings): #1058 c54's read-back (12/01, 12/02) and the
# wordings that stay as they were.
RATIO_EXAMPLES = [
    ("根據昨日漲停但量比僅0.38、外資連續賣超", []),
    ("5日漲41%但量比僅0.48，推論追價風險偏高", []),
    ("一字鎖漲停、量比僅0.25，推論流動性偏薄", []),
    ("量比只有 0.48、量比約 1.20、量比高達2.35", []),
    ("量比 1.85", []),
    ("量比1.85", []),
    ("量比後股價 85.30", ["85.30"]),
    ("量比，85.30", ["85.30"]),
]


@pytest.mark.parametrize("text,want", RATIO_EXAMPLES)
def test_a_volume_ratio_with_a_word_between_is_no_price(text, want):
    assert price_mentions(text) == want


# (text, the price wordings): #1202 提問 7365289500 §2, as decided (7365406986).
WORD_EXAMPLES = [
    ("漲停收146.5，盤中振幅大；無隔夜新聞。", ["146.5"]),
    ("若價格站上前收226.5且量能高於前日", ["226.5"]),
    ("逼近60日高819，且量比1.4", ["819"]),
    ("觀察是否突破 60 日高 819", ["819"]),
    ("收在 1,050 附近", ["1,050"]),
    ("支撐 85～88", ["85", "88"]),
    ("若價格回到250.5～253.5區間", ["250.5", "253.5"]),
    ("收盤 818元貼近240日高點", ["818元"]),
    ("收盤 85.30 站上 20 日線", ["85.30"]),
    ("收盤 818 創 20 日高", ["818"]),
    ("收 3 根紅 K", []),
    ("站上 5 日線", []),
    ("跌破 20MA", []),
    ("根據收盤站上 ma5、ma10", []),
    ("收 2 連紅", []),
    ("漲停 2 天", []),
    ("收紅 3 天", []),
    ("根據收盤創20日新高", []),
    ("收盤前 30 分鐘", []),
    ("或報酬風險比低於1.2時暫緩", []),
    ("勒索並威脅公開55GB資料", []),
    ("台指期夜盤資料收集於 08:15", []),
    ("營收 12，年增", []),
    ("加權27日收39,308點", []),
    ("距240日高點約1%至3%", []),
]


@pytest.mark.parametrize("text,want", WORD_EXAMPLES)
def test_a_number_right_after_a_price_word_is_a_price(text, want):
    assert price_mentions(text) == want
