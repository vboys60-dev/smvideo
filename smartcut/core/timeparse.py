"""大綱時間的寬鬆解析（T10 擁有，PLAN 3.1）。

比對一律在 NFKC 正規化後的文字上進行，但 ``TimeRange.raw`` 與警告的 ``raw`` 取自**原文**
（例如全形冒號 ``00：08：11--00：09：05`` 會原樣保留）。正規化與原文位置的對照由
``NormText`` 負責，``outline_parser`` 也共用它。

假設（拿到真實樣本前的寬鬆規則）：

- 兩段式 ``M:SS`` 一律視為「分:秒」，分鐘可到 3 位數（``125:30``）；三段式是 ``H:MM:SS``。
- 小數秒用 ``.`` 或 ``,``，1–3 位，不足 3 位向右補零（``.5`` = 500 ms）。
- 秒 ≥ 60、或三段式的分 ≥ 60 視為無法解讀，記 ``TIME_UNPARSED``。
- 兩個時間之間只有區間分隔符號（可帶空白）才配成一對；左邊先配（``A-B-C`` → ``A-B`` 與單獨的 ``C``）。
- 多段分隔符號不影響配對，只是常見寫法；兩個區間之間出現其他文字也照樣接受。
- 不支援「1 分 20 秒」這類中文寫法。
"""

from __future__ import annotations

import re
import unicodedata

from smartcut.core.models import ParseWarning, ParseWarningCode, TimeRange
from smartcut.core.timecode import format_hms

# 時間 token：H:MM:SS 或 M:SS，可帶小數秒。前後不能緊鄰數字或冒號（避免從 1:23:45:67 之類截出一段）。
_TOKEN_RE = re.compile(
    r"(?<![\d:])"
    r"(?:(?P<h>\d{1,2}):(?P<m3>\d{1,2}):(?P<s3>\d{2})|(?P<m2>\d{1,3}):(?P<s2>\d{2}))"
    r"(?:[.,](?P<frac>\d{1,3}))?"
    r"(?![\d:])"
)

# 區間分隔：-- - – — ~ 〜 ～ 至 到（NFKC 後 ～ → ~、－ → -）。另外接受幾種常見的破折號變體。
RANGE_SEP = r"(?:[-‐‑‒–—―−~〜]+|至|到)"
_RANGE_SEP_ONLY_RE = re.compile(rf"\s*{RANGE_SEP}\s*")

# 多段分隔（只作文件與 outline_parser 參考用；配對不依賴它）。
MULTI_SEP = r"(?:[、；;，,／/]|及|和)"


class NormText:
    """NFKC 正規化後的文字，並記住每個字元在原文中的位置。

    逐字元做 NFKC，所以一個原文字元展開成多個字元（例如 ``㈠`` → ``(一)``）時，
    這些字元都對應回同一個原文字元。``orig(a, b)`` 取出正規化文字 ``[a, b)`` 對應的原文片段。
    """

    __slots__ = ("_ends", "_starts", "original", "text")

    def __init__(self, original: str) -> None:
        self.original = original
        parts: list[str] = []
        starts: list[int] = []
        ends: list[int] = []
        for i, ch in enumerate(original):
            n = unicodedata.normalize("NFKC", ch)
            for c in n:
                parts.append(c)
                starts.append(i)
                ends.append(i + 1)
        self.text = "".join(parts)
        self._starts = starts
        self._ends = ends

    def orig_index(self, a: int) -> int:
        """正規化位置 a 對應的原文起點（a 可以等於長度）。"""
        if a >= len(self._starts):
            return len(self.original)
        return self._starts[a]

    def orig(self, a: int, b: int) -> str:
        """正規化文字 ``[a, b)`` 對應的原文片段。"""
        if b <= a:
            return ""
        return self.original[self._starts[a] : self._ends[b - 1]]


def _token_ms(m: re.Match[str]) -> int | None:
    """把 token 換成毫秒；秒或分超出範圍時回傳 None。"""
    if m.group("h") is not None:
        h, mi, s = int(m.group("h")), int(m.group("m3")), int(m.group("s3"))
        if mi >= 60:
            return None
    else:
        h, mi, s = 0, int(m.group("m2")), int(m.group("s2"))
    if s >= 60:
        return None
    frac = m.group("frac")
    milli = int(frac.ljust(3, "0")) if frac else 0
    return ((h * 60 + mi) * 60 + s) * 1000 + milli


def find_time_tokens(text: str) -> list[tuple[int, int, int | None]]:
    """在**已正規化**的文字中找時間 token，回傳 ``(start, end, ms|None)``（None = 格式像時間但數值不合理）。"""
    return [(m.start(), m.end(), _token_ms(m)) for m in _TOKEN_RE.finditer(text)]


def has_time_token(text: str) -> bool:
    """文字（會先 NFKC）裡是否有像時間的 token。"""
    return _TOKEN_RE.search(unicodedata.normalize("NFKC", text)) is not None


def parse_time_ranges(text: str, video_duration_ms: int | None = None) -> tuple[list[TimeRange], list[ParseWarning]]:
    """從一段文字中找出所有時間區間。

    1. 先 ``unicodedata.normalize("NFKC")``（全形數字／冒號／括號 → 半形）。
    2. 時間 token：``HH:MM:SS``、``H:MM:SS``、``MM:SS``，可帶小數秒。
    3. 區間分隔：``--``、``-``、``–``、``—``、``~``、``〜``、``～``、``至``、``到``，前後允許任意空白。
    4. 多段分隔：``、``、``；``、``;``、``，``、``,``、``／``、``/``、``及``、``和``。
    5. 回傳依原文順序的 TimeRange（``raw`` = 該區間的原文片段）與警告：
       沒有配對到的單獨時間 → ``LONE_TIME_TOKEN``；起點 > 終點 → ``RANGE_INVERTED``（不建 TimeRange）；
       ``video_duration_ms`` 有值且終點超出 → ``RANGE_OUT_OF_VIDEO``（仍保留 TimeRange）。

    範例：``"00:00:00--00:00:37、00:02:20--00:03:02"`` → 兩個 TimeRange。
    """
    nt = NormText(text)
    norm = nt.text
    ranges: list[TimeRange] = []
    warnings: list[ParseWarning] = []

    tokens = []
    for start, end, ms in find_time_tokens(norm):
        if ms is None:
            raw = nt.orig(start, end)
            warnings.append(
                ParseWarning(code=ParseWarningCode.TIME_UNPARSED, message=f"無法解讀的時間「{raw}」", raw=raw)
            )
            continue
        tokens.append((start, end, ms))

    i = 0
    while i < len(tokens):
        a_start, a_end, a_ms = tokens[i]
        if i + 1 < len(tokens):
            b_start, b_end, b_ms = tokens[i + 1]
            if _RANGE_SEP_ONLY_RE.fullmatch(norm, a_end, b_start):
                raw = nt.orig(a_start, b_end)
                if a_ms > b_ms:
                    warnings.append(
                        ParseWarning(
                            code=ParseWarningCode.RANGE_INVERTED,
                            message=f"起點晚於終點「{raw}」，已略過",
                            raw=raw,
                        )
                    )
                else:
                    ranges.append(TimeRange(start_ms=a_ms, end_ms=b_ms, raw=raw))
                    if video_duration_ms is not None and b_ms > video_duration_ms:
                        warnings.append(
                            ParseWarning(
                                code=ParseWarningCode.RANGE_OUT_OF_VIDEO,
                                message=f"時間「{raw}」超出影片長度 {format_hms(video_duration_ms)}",
                                raw=raw,
                            )
                        )
                i += 2
                continue
        raw = nt.orig(a_start, a_end)
        warnings.append(
            ParseWarning(code=ParseWarningCode.LONE_TIME_TOKEN, message=f"單獨的時間「{raw}」沒有配對成區間", raw=raw)
        )
        i += 1

    return ranges, warnings
