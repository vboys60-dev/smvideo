"""毫秒與各種時間字串之間的轉換（T00 實作）。

所有內部時間一律是整數毫秒（非負）。這裡只處理「單一時間點」的格式；
大綱裡的時間區間（``00:00:00--00:05:40`` 這類）由 ``timeparse.parse_time_ranges`` 處理。

格式一覽（以 1 小時 2 分 3.456 秒 = 3_723_456 ms 為例）：

=====================  ======================  =========================================
函式                   輸出                    用途
=====================  ======================  =========================================
``format_srt``         ``01:02:03,456``        SRT 時間碼
``format_vtt``         ``01:02:03.456``        WebVTT／一般顯示（毫秒）
``format_hms``         ``01:02:03``            大綱時間（無條件捨去到秒）
``format_clock``       ``01:02:03.4``          GUI 切點顯示（預設 1 位小數，捨去）
``format_duration``    ``1:02:03`` / ``5:40``  長度顯示（捨去到秒）
``format_ass``         ``1:02:03.45``          ASS（百分之一秒，捨去）
``format_youtube``     ``1:02:03`` / ``02:03`` YouTube 章節（捨去到秒）
``format_seconds``     ``3723.456``            ffmpeg ``-ss``／``-t`` 參數
=====================  ======================  =========================================

捨入原則：顯示用的格式一律**無條件捨去**（floor），所以格式化後再解析不會比原值大；
``seconds_to_ms`` 則四捨五入到最接近的毫秒。
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

__all__ = [
    "TimecodeError",
    "format_srt",
    "format_vtt",
    "format_hms",
    "format_clock",
    "format_duration",
    "format_ass",
    "format_youtube",
    "now_iso",
    "format_seconds",
    "parse_srt_time",
    "parse_timecode",
    "ms_to_seconds",
    "seconds_to_ms",
]


class TimecodeError(ValueError):
    """時間字串無法解析，或毫秒值不合法（負數、非整數）。"""


def _check_ms(ms: int) -> int:
    if isinstance(ms, bool) or not isinstance(ms, int):
        raise TimecodeError(f"毫秒必須是整數：{ms!r}")
    if ms < 0:
        raise TimecodeError(f"毫秒不可為負數：{ms}")
    return ms


def _split(ms: int) -> tuple[int, int, int, int]:
    """ms -> (時, 分, 秒, 毫秒)。"""
    _check_ms(ms)
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return h, m, s, milli


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------


def format_srt(ms: int) -> str:
    """``HH:MM:SS,mmm``。小時超過 99 時照實輸出更多位數。"""
    h, m, s, milli = _split(ms)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def format_vtt(ms: int) -> str:
    """``HH:MM:SS.mmm``。"""
    h, m, s, milli = _split(ms)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def format_hms(ms: int) -> str:
    """``HH:MM:SS``（捨去毫秒），和大綱的寫法一致。"""
    h, m, s, _ = _split(ms)
    return f"{h:02d}:{m:02d}:{s:02d}"


def format_clock(ms: int, digits: int = 1) -> str:
    """``HH:MM:SS.f``，小數位數 0–3（捨去）。``digits=0`` 等同 ``format_hms``。"""
    if not 0 <= digits <= 3:
        raise TimecodeError(f"digits 必須介於 0 到 3：{digits}")
    h, m, s, milli = _split(ms)
    base = f"{h:02d}:{m:02d}:{s:02d}"
    if digits == 0:
        return base
    frac = milli // (10 ** (3 - digits))
    return f"{base}.{frac:0{digits}d}"


def format_duration(ms: int) -> str:
    """長度顯示：未滿 1 小時 ``M:SS``（例如 ``5:40``、``0:37``），否則 ``H:MM:SS``。捨去毫秒。"""
    h, m, s, _ = _split(ms)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_ass(ms: int) -> str:
    """ASS 時間 ``H:MM:SS.cc``（百分之一秒，捨去）。"""
    h, m, s, milli = _split(ms)
    return f"{h}:{m:02d}:{s:02d}.{milli // 10:02d}"


def format_youtube(ms: int, force_hours: bool = False) -> str:
    """YouTube 章節時間：``MM:SS``，滿 1 小時（或 ``force_hours``）時 ``H:MM:SS``。

    同一份章節清單應該統一格式：影片總長 ≥ 1 小時就對所有時間傳 ``force_hours=True``。
    """
    h, m, s, _ = _split(ms)
    if h or force_hours:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_seconds(ms: int) -> str:
    """ffmpeg 秒數參數，例如 ``3723.456``、``0.3``、``12``（去掉多餘的 0，不用科學記號）。"""
    _check_ms(ms)
    sec, milli = divmod(ms, 1000)
    if milli == 0:
        return str(sec)
    return f"{sec}.{milli:03d}".rstrip("0")


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

_SRT_RE = re.compile(r"^\s*(\d+):([0-5]?\d):([0-5]?\d)(?:[,.](\d{1,3}))?\s*$")

# [[H:]M:]S[.frac]，冒號可以是全形「：」，小數點可以是 , 或 .
_TC_RE = re.compile(
    r"""^\s*
    (?:(?:(?P<h>\d+)\s*[:：]\s*)?(?P<m>\d+)\s*[:：]\s*)?
    (?P<s>\d+)
    (?:[.,](?P<f>\d+))?
    \s*$""",
    re.VERBOSE,
)


def _frac_to_ms(frac: str | None) -> int:
    """小數部分轉毫秒：``"5"`` → 500、``"45"`` → 450、``"4567"`` → 456（超過 3 位捨去）。"""
    if not frac:
        return 0
    return int((frac + "000")[:3])


def parse_srt_time(text: str) -> int:
    """解析 SRT 時間碼 ``HH:MM:SS,mmm``。容忍 ``.`` 當小數點、1–3 位毫秒、前後空白。

    毫秒不足 3 位時視為小數（``00:00:01,5`` = 1500 ms），和多數播放器的行為一致。
    """
    m = _SRT_RE.match(text)
    if not m:
        raise TimecodeError(f"無法解析 SRT 時間碼：{text!r}")
    h, mi, s, f = m.groups()
    return int(h) * 3_600_000 + int(mi) * 60_000 + int(s) * 1000 + _frac_to_ms(f)


def parse_timecode(text: str) -> int:
    """寬鬆解析單一時間點，回傳毫秒。

    接受：``01:02:03``、``1:02:03.456``、``02:03``（分:秒）、``1:02.5``（Excel 常見的分:秒.小數）、
    ``00:00:01,500``（SRT）、``62.5`` 或 ``62``（純秒數）、全形數字與全形冒號。
    兩段式一律視為「分:秒」。分、秒欄位在有上一層單位時必須 < 60。
    """
    if not isinstance(text, str):
        raise TimecodeError(f"時間必須是字串：{text!r}")
    norm = unicodedata.normalize("NFKC", text)
    m = _TC_RE.match(norm)
    if not m:
        raise TimecodeError(f"無法解析時間：{text!r}")
    h = int(m.group("h")) if m.group("h") is not None else 0
    mi = int(m.group("m")) if m.group("m") is not None else 0
    s = int(m.group("s"))
    if m.group("m") is not None and s >= 60:
        raise TimecodeError(f"秒數超過 59：{text!r}")
    if m.group("h") is not None and mi >= 60:
        raise TimecodeError(f"分鐘超過 59：{text!r}")
    return h * 3_600_000 + mi * 60_000 + s * 1000 + _frac_to_ms(m.group("f"))


def ms_to_seconds(ms: int) -> float:
    """毫秒 → 秒（float）。"""
    return _check_ms(ms) / 1000.0


def seconds_to_ms(seconds: float) -> int:
    """秒（float，例如 ffprobe 的 ``12.345000``）→ 毫秒，以十進位四捨五入（.5 進位）。負數或非有限值丟出 TimecodeError。"""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds):
        raise TimecodeError(f"秒數不合法：{seconds!r}")
    if seconds < 0:
        raise TimecodeError(f"秒數不可為負數：{seconds}")
    # 以十進位計算，避免 2.0005 * 1000 = 2000.4999… 這類二進位誤差
    return int((Decimal(repr(float(seconds))) * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def now_iso() -> str:
    """目前時間的 ISO 8601 字串（含時區，精度到秒）；``*_at`` 欄位用。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")
