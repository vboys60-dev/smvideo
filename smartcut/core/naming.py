"""檔名淨化與預設檔名（T13 擁有，PLAN 3.11、需求 7.6）。"""

from __future__ import annotations

import re
import unicodedata

from smartcut.core.models import Axis, OutlineTree, Unit

MAX_NAME_BYTES = 180
"""檔名主幹的 UTF-8 長度上限（預留 ``.逐字.srt`` 等後綴的空間）。"""

SUBDIR_UNITS = "單元"
SUBDIR_AXES = "主軸"
SPEECH_SRT_SUFFIX = ".逐字.srt"
TITLE_SRT_SUFFIX = ".標題.srt"
ASS_SUFFIX = ".ass"

SUBDIR_STUDENT = "學生版"

_STUDENT_KEY_SUFFIX = ":student"
_STUDENT_STEM_SUFFIX = "_學生版"
_VIDEO_STEM_SUFFIXES = {"condensed": "_精簡版", "highlights": "_重點精華"}

_SEPARATORS = frozenset("：:｜|／/＼\\、﹕︰∕")
_RUNS = re.compile(r"[ _]+")
_EDGE_CHARS = "._ "
# 截短時要保留的主幹結尾（成品類別、學生版）
_KEEP_TAIL = re.compile(r"(?:_精簡版|_重點精華)?(?:_學生版)?$")
_CN_DIGITS = "零一二三四五六七八九"


def cn_number(n: int) -> str:
    """0–99 轉中文數字（``1`` → ``一``、``21`` → ``二十一``）；超出範圍時回傳阿拉伯數字。"""
    if not 0 <= n <= 99:
        return str(n)
    tens, ones = divmod(n, 10)
    if tens == 0:
        return _CN_DIGITS[ones]
    head = "十" if tens == 1 else _CN_DIGITS[tens] + "十"
    return head + (_CN_DIGITS[ones] if ones else "")


def one_line(text: str) -> str:
    """把換行與連續空白收成一個空格。"""
    return " ".join(text.split())


def unit_label(unit: Unit) -> str:
    """``第一單元：法師正統法服與東南亞小法發展現況``。"""
    head = f"第{cn_number(unit.no)}單元"
    title = one_line(unit.title)
    return f"{head}：{title}" if title else head


def axis_label(axis: Axis) -> str:
    """``01 法服與派別規範``。"""
    return f"{axis.no:02d} {one_line(axis.title)}".rstrip()


def _truncate(text: str, max_bytes: int) -> str:
    """截到 UTF-8 長度不超過 ``max_bytes``，不切斷字元。"""
    return text.encode("utf-8")[: max(max_bytes, 0)].decode("utf-8", errors="ignore")


def sanitize(name: str) -> str:
    """淨化成安全的檔名主幹。

    NFC 正規化；保留 Unicode L*、N* 與空格、``_``、``-``、``.``；分隔類符號（``：｜／/\\:``、``、``）換成 ``_``；
    括號、引號與其他符號刪除；連續的 ``_`` 或空格合併；去掉頭尾的 ``._ ``；截到 ``MAX_NAME_BYTES``（不切斷字元）。
    例：``第一單元：法師正統法服與東南亞小法發展現況`` → ``第一單元_法師正統法服與東南亞小法發展現況``。
    結果為空字串時回傳 ``"untitled"``。
    """
    kept: list[str] = []
    for ch in unicodedata.normalize("NFC", name):
        if ch in _SEPARATORS:
            kept.append("_")
        elif ch.isspace():
            kept.append(" ")
        elif ch in "_-." or unicodedata.category(ch)[0] in "LN":
            kept.append(ch)
    # 刪掉符號後，原本分開的字元可能可以組合，所以再正規化一次
    text = unicodedata.normalize("NFC", "".join(kept))
    # 一串空格與底線的混合（例如 "A ： B"）只要含底線就收成一個底線
    text = _RUNS.sub(lambda m: "_" if "_" in m.group() else " ", text)
    text = text.strip(_EDGE_CHARS)
    text = _truncate(text, MAX_NAME_BYTES).rstrip(_EDGE_CHARS)
    return text or "untitled"


def _with_suffix(base: str, suffix: str) -> str:
    """淨化 ``base`` 後接上固定後綴；超長時截短 ``base``，後綴一定保留。"""
    stem = sanitize(base)
    room = MAX_NAME_BYTES - len(suffix.encode("utf-8"))
    return _truncate(stem, room).rstrip(_EDGE_CHARS) + suffix


def default_filename(spec_key: str, outline: OutlineTree, video_stem: str, use_subdirs: bool = True) -> tuple[str, str]:
    """回傳 ``(subdir, stem)``（不含副檔名）。

    - ``unit:U01`` → ``("單元", "01_第一單元_法師正統法服與東南亞小法發展現況")``
    - ``axis:A01`` → ``("主軸", "主軸01_法服與派別規範")``
    - ``condensed`` → ``("", "<影片名>_精簡版")``；``highlights`` → ``("", "<影片名>_重點精華")``
    - ``:student`` 後綴 → subdir 改為 ``學生版/<原 subdir>``（或 ``學生版``），stem 加 ``_學生版``
    ``use_subdirs=False`` 時 subdir 一律為 ``""``（學生版仍為 ``學生版``）。同資料夾重名由呼叫端加 ``_2``。

    ``spec_key`` 格式不對，或大綱裡沒有對應的單元／主軸時丟出 ``ValueError``。
    """
    key = spec_key.removesuffix(_STUDENT_KEY_SUFFIX)
    student = key != spec_key
    tail = _STUDENT_STEM_SUFFIX if student else ""
    kind, _, node_id = key.partition(":")

    if kind == "unit" and node_id:
        unit = next((u for u in outline.units if u.id == node_id), None)
        if unit is None:
            raise ValueError(f"大綱中找不到單元 {node_id}")
        subdir, stem = SUBDIR_UNITS, _with_suffix(f"{unit.no:02d}_{unit_label(unit)}", tail)
    elif kind == "axis" and node_id:
        axis = next((a for a in outline.axes if a.id == node_id), None)
        if axis is None:
            raise ValueError(f"大綱中找不到主軸 {node_id}")
        subdir, stem = SUBDIR_AXES, _with_suffix(f"主軸{axis.no:02d}_{one_line(axis.title)}", tail)
    elif key in _VIDEO_STEM_SUFFIXES:
        subdir, stem = "", _with_suffix(video_stem, _VIDEO_STEM_SUFFIXES[key] + tail)
    else:
        raise ValueError(f"無法辨識的輸出代號：{spec_key!r}")

    if not use_subdirs:
        subdir = ""
    if student:
        subdir = f"{SUBDIR_STUDENT}/{subdir}" if subdir else SUBDIR_STUDENT
    return subdir, stem


def _numbered(stem: str, number: int) -> str:
    """``stem_2``；超長時截短主幹前段，保留 ``_精簡版``／``_學生版`` 等結尾。"""
    match = _KEEP_TAIL.search(stem)
    head, keep = stem[: match.start()], match.group()
    keep += f"_{number}"
    room = MAX_NAME_BYTES - len(keep.encode("utf-8"))
    if len(head.encode("utf-8")) > room:
        head = _truncate(head, room).rstrip(_EDGE_CHARS)
    return head + keep


def dedupe(stems: list[str]) -> list[str]:
    """同一資料夾內重名時依序加 ``_2``、``_3``…（保留第一個）。

    比較時不分大小寫（macOS 預設的檔案系統不分大小寫）。回傳順序與輸入相同，結果保證兩兩不同。
    """
    used: set[str] = set()
    result: list[str] = []
    for stem in stems:
        candidate, number = stem, 2
        while unicodedata.normalize("NFC", candidate).casefold() in used:
            candidate = _numbered(stem, number)
            number += 1
        used.add(unicodedata.normalize("NFC", candidate).casefold())
        result.append(candidate)
    return result
