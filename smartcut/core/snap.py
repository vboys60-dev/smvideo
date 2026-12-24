"""切點吸附到句子邊界（T11 擁有，PLAN 3.4）。

不變式（驗收 3）：每個切點 p 都滿足「不存在 g 使 g.start_ms < p < g.end_ms」。
唯一的例外是 ``limit_ms``（影片長度）落在某句中間（字幕比影片長）時，終點只能停在影片結尾。

本模組接收 ``groups`` 的函式都假設它是 ``build_groups`` 的輸出（依起點排序、彼此不重疊也不相接）。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from operator import attrgetter
from typing import Literal

from smartcut.core.models import Cue, SentenceGroup, Span

_start = attrgetter("start_ms")
_end = attrgetter("end_ms")


def _containing(t: int, groups: Sequence[SentenceGroup]) -> SentenceGroup | None:
    """``t`` 落在中間（不含兩端）的句子組。"""
    i = bisect_left(groups, t, key=_start) - 1
    if i >= 0 and t < groups[i].end_ms:
        return groups[i]
    return None


def build_groups(cues: Sequence[Cue]) -> list[SentenceGroup]:
    """把時間重疊或相接（``next.start_ms <= cur.end_ms``）的 cue 合併成句子組，依起點排序回傳。"""
    groups: list[SentenceGroup] = []
    for cue in sorted(cues, key=lambda c: (c.start_ms, c.end_ms)):
        if groups and cue.start_ms <= groups[-1].end_ms:
            last = groups[-1]
            last.end_ms = max(last.end_ms, cue.end_ms)
            last.cue_ids.append(cue.id)
        else:
            groups.append(SentenceGroup(start_ms=cue.start_ms, end_ms=cue.end_ms, cue_ids=[cue.id]))
    return groups


def snap_start(t: int, groups: Sequence[SentenceGroup], pre_ms: int) -> int:
    """起點吸附：落在句子中間就移到該句 start；然後扣掉前緩衝，但不早於前一句的 end，也不小於 0。"""
    inside = _containing(t, groups)
    if inside is not None:
        t = inside.start_ms
    padded = t - max(pre_ms, 0)
    i = bisect_right(groups, t, key=_end) - 1  # 最後一個在 t 以前（含）結束的句子
    if i >= 0:
        padded = max(padded, groups[i].end_ms)
    return max(padded, 0)


def snap_end(t: int, groups: Sequence[SentenceGroup], post_ms: int, limit_ms: int | None = None) -> int:
    """終點吸附：落在句子中間就延到該句 end；然後加後緩衝，但不晚於下一句的 start，也不超過 ``limit_ms``（影片長度）。"""
    inside = _containing(t, groups)
    if inside is not None:
        t = inside.end_ms
    padded = t + max(post_ms, 0)
    i = bisect_left(groups, t, key=_start)  # 第一個在 t 以後（含）開始的句子
    if i < len(groups):
        padded = min(padded, groups[i].start_ms)
    if limit_ms is not None:
        padded = min(padded, limit_ms)
    return padded


def snap_span(span: Span, groups: Sequence[SentenceGroup], pre_ms: int, post_ms: int, limit_ms: int | None = None) -> Span:
    """``Span(snap_start(span.start_ms), snap_end(span.end_ms))``。緩衝永遠不會吃進相鄰句。"""
    end = snap_end(span.end_ms, groups, post_ms, limit_ms)
    start = min(snap_start(span.start_ms, groups, pre_ms), end)  # 整段超出影片長度時收成空區間
    return Span(start_ms=start, end_ms=end)


def neighbor_boundary(t: int, groups: Sequence[SentenceGroup], direction: Literal["prev", "next"]) -> int | None:
    """GUI「跳到上一句／下一句邊界」：回傳嚴格早於（prev）或嚴格晚於（next）``t`` 的最近句子邊界
    （句子的 start 或 end 都算邊界）。該方向沒有邊界時回傳 None。"""
    if direction not in ("prev", "next"):
        raise ValueError(f"direction 必須是 prev 或 next：{direction!r}")
    boundaries = [edge for g in groups for edge in (g.start_ms, g.end_ms)]
    if direction == "prev":
        i = bisect_left(boundaries, t) - 1
        return boundaries[i] if i >= 0 else None
    i = bisect_right(boundaries, t)
    return boundaries[i] if i < len(boundaries) else None


def assert_no_mid_cue(points: Sequence[int], groups: Sequence[SentenceGroup]) -> list[int]:
    """回傳落在句子中間（``g.start_ms < p < g.end_ms``）的切點清單；空清單代表全部合格。

    名稱沿用 PLAN：本函式**不丟例外**，測試端自行 ``assert not assert_no_mid_cue(...)``。
    """
    return [p for p in points if _containing(p, groups) is not None]
