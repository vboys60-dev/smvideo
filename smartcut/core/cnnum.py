"""中文數字轉整數（T10 擁有，PLAN 3.2）。

另外寬鬆接受（真實樣本未到前的假設）：大寫數字（壹貳參…拾佰）、簡體「两」、
逐位寫法（``一〇五`` → 105、``二〇`` → 20）、口語「一百五」（→ 150）。
"""

from __future__ import annotations

import re
import unicodedata

_DIGITS = {
    "〇": 0, "零": 0, "○": 0,
    "一": 1, "壹": 1,
    "二": 2, "兩": 2, "两": 2, "貳": 2, "贰": 2,
    "三": 3, "參": 3, "叁": 3,
    "四": 4, "肆": 4,
    "五": 5, "伍": 5,
    "六": 6, "陸": 6,
    "七": 7, "柒": 7,
    "八": 8, "捌": 8,
    "九": 9, "玖": 9,
}  # fmt: skip
_TEN = {"十", "拾"}
_HUNDRED = {"百", "佰"}
_TENS_SHORT = {"廿": 20, "卅": 30}
_ZERO = {"〇", "零", "○"}
_ARABIC_RE = re.compile(r"[0-9]+")


def _parse_units(s: str) -> int | None:
    """解析含「十／百」等位名的寫法；不合文法時回傳 None。"""
    pos = 0
    n = len(s)
    total = 0
    has_hundred = False

    def digit_at(p: int) -> int | None:
        if p < n and s[p] in _DIGITS and s[p] not in _ZERO:
            return _DIGITS[s[p]]
        return None

    # 百位
    d = digit_at(pos)
    if d is not None and pos + 1 < n and s[pos + 1] in _HUNDRED:
        total += d * 100
        pos += 2
        has_hundred = True
    elif pos < n and s[pos] in _HUNDRED:
        total += 100
        pos += 1
        has_hundred = True

    # 「一百零五」的零：後面必須直接接個位數
    if has_hundred and pos < n and s[pos] in _ZERO:
        pos += 1
        d = digit_at(pos)
        if d is None or pos + 1 != n:
            return None
        return total + d

    # 十位
    has_tens = False
    d = digit_at(pos)
    if d is not None and pos + 1 < n and s[pos + 1] in _TEN:
        total += d * 10
        pos += 2
        has_tens = True
    elif pos < n and s[pos] in _TEN:
        total += 10
        pos += 1
        has_tens = True
    elif pos < n and s[pos] in _TENS_SHORT:
        total += _TENS_SHORT[s[pos]]
        pos += 1
        has_tens = True

    # 個位
    d = digit_at(pos)
    if d is not None:
        if has_hundred and not has_tens:
            total += d * 10  # 口語「一百五」= 150
        else:
            total += d
        pos += 1

    if pos != n or not (has_hundred or has_tens):
        return None
    return total


def cn_to_int(s: str) -> int | None:
    """中文數字、阿拉伯數字或全形數字 → 整數（0–999），無法解析回傳 None。

    支援 〇零一二兩三四五六七八九十百、廿（20）、卅（30）：
    ``十→10``、``十一→11``、``二十→20``、``二十三→23``、``廿一→21``、``一百零五→105``、``０７→7``。
    前後空白忽略；混入其他字元時回傳 None。
    """
    if not isinstance(s, str):
        return None
    t = unicodedata.normalize("NFKC", s).strip()
    if not t:
        return None
    if _ARABIC_RE.fullmatch(t):
        v = int(t)
        return v if v <= 999 else None
    if all(ch in _DIGITS for ch in t):
        if len(t) > 3:
            return None
        return int("".join(str(_DIGITS[ch]) for ch in t))
    v = _parse_units(t)
    if v is None or v > 999:
        return None
    return v
