"""中文數字（T10，PLAN 3.2）：0–99 全部、常見寫法與反例。"""

from __future__ import annotations

import pytest

from smartcut.core.cnnum import cn_to_int

_D = "零一二三四五六七八九"


def canonical(n: int) -> str:
    """0–99 的標準寫法（和測試對象分開實作）。"""
    if n < 10:
        return _D[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else _D[tens]) + "十" + (_D[ones] if ones else "")


@pytest.mark.parametrize("n", range(100))
def test_zero_to_ninety_nine(n):
    assert cn_to_int(canonical(n)) == n
    assert cn_to_int(str(n)) == n
    assert cn_to_int(str(n).translate(str.maketrans("0123456789", "０１２３４５６７８９"))) == n


@pytest.mark.parametrize(
    "text, expected",
    [
        ("十", 10), ("十一", 11), ("二十", 20), ("二十三", 23), ("廿一", 21), ("廿", 20), ("卅", 30),
        ("卅五", 35), ("一十", 10), ("一十五", 15), ("兩", 2), ("两", 2), ("〇", 0), ("零", 0),
        ("一百", 100), ("百", 100), ("一百零五", 105), ("一百一十", 110), ("一百十", 110),
        ("一百五", 150), ("一百五十", 150), ("兩百", 200), ("九百九十九", 999), ("一〇五", 105),
        ("二〇", 20), ("０７", 7), ("07", 7), ("  九  ", 9), ("拾", 10), ("貳拾參", 23), ("999", 999),
    ],
)  # fmt: skip
def test_known_forms(text, expected):
    assert cn_to_int(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "", "   ", "十十", "廿十", "一二三四", "1000", "一千", "十a", "第三", "三單元", "百百", "一百零",
        "一百零十", "零十", "3.5", "-1", "１２３４", "二十三四",
    ],
)  # fmt: skip
def test_invalid(text):
    assert cn_to_int(text) is None


def test_non_string():
    assert cn_to_int(None) is None  # type: ignore[arg-type]
