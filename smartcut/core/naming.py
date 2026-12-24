"""檔名淨化與預設檔名（T13 擁有，PLAN 3.11、需求 7.6）。"""

from __future__ import annotations

from smartcut.core.models import OutlineTree

MAX_NAME_BYTES = 180
"""檔名主幹的 UTF-8 長度上限（預留 ``.逐字.srt`` 等後綴的空間）。"""

SUBDIR_UNITS = "單元"
SUBDIR_AXES = "主軸"
SPEECH_SRT_SUFFIX = ".逐字.srt"
TITLE_SRT_SUFFIX = ".標題.srt"
ASS_SUFFIX = ".ass"


def sanitize(name: str) -> str:
    """淨化成安全的檔名主幹。

    NFC 正規化；保留 Unicode L*、N* 與空格、``_``、``-``、``.``；分隔類符號（``：｜／/\\:``、``、``）換成 ``_``；
    括號、引號與其他符號刪除；連續的 ``_`` 或空格合併；去掉頭尾的 ``._ ``；截到 ``MAX_NAME_BYTES``（不切斷字元）。
    例：``第一單元：法師正統法服與東南亞小法發展現況`` → ``第一單元_法師正統法服與東南亞小法發展現況``。
    結果為空字串時回傳 ``"untitled"``。
    """
    raise NotImplementedError("T13: sanitize")


def default_filename(spec_key: str, outline: OutlineTree, video_stem: str, use_subdirs: bool = True) -> tuple[str, str]:
    """回傳 ``(subdir, stem)``（不含副檔名）。

    - ``unit:U01`` → ``("單元", "01_第一單元_法師正統法服與東南亞小法發展現況")``
    - ``axis:A01`` → ``("主軸", "主軸01_法服與派別規範")``
    - ``condensed`` → ``("", "<影片名>_精簡版")``；``highlights`` → ``("", "<影片名>_重點精華")``
    - ``:student`` 後綴 → subdir 改為 ``學生版/<原 subdir>``（或 ``學生版``），stem 加 ``_學生版``
    ``use_subdirs=False`` 時 subdir 一律為 ``""``（學生版仍為 ``學生版``）。同資料夾重名由呼叫端加 ``_2``。
    """
    raise NotImplementedError("T13: default_filename")


def dedupe(stems: list[str]) -> list[str]:
    """同一資料夾內重名時依序加 ``_2``、``_3``…（保留第一個）。"""
    raise NotImplementedError("T13: dedupe")
