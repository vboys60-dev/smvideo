"""切點吸附到句子邊界（T11 擁有，PLAN 3.4）。

不變式（驗收 3）：每個切點 p 都滿足「不存在 g 使 g.start_ms < p < g.end_ms」。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from smartcut.core.models import Cue, SentenceGroup, Span


def build_groups(cues: Sequence[Cue]) -> list[SentenceGroup]:
    """把時間重疊或相接（``next.start_ms <= cur.end_ms``）的 cue 合併成句子組，依起點排序回傳。"""
    raise NotImplementedError("T11: build_groups")


def snap_start(t: int, groups: Sequence[SentenceGroup], pre_ms: int) -> int:
    """起點吸附：落在句子中間就移到該句 start；然後扣掉前緩衝，但不早於前一句的 end，也不小於 0。"""
    raise NotImplementedError("T11: snap_start")


def snap_end(t: int, groups: Sequence[SentenceGroup], post_ms: int, limit_ms: int | None = None) -> int:
    """終點吸附：落在句子中間就延到該句 end；然後加後緩衝，但不晚於下一句的 start，也不超過 ``limit_ms``（影片長度）。"""
    raise NotImplementedError("T11: snap_end")


def snap_span(span: Span, groups: Sequence[SentenceGroup], pre_ms: int, post_ms: int, limit_ms: int | None = None) -> Span:
    """``Span(snap_start(span.start_ms), snap_end(span.end_ms))``。緩衝永遠不會吃進相鄰句。"""
    raise NotImplementedError("T11: snap_span")


def neighbor_boundary(t: int, groups: Sequence[SentenceGroup], direction: Literal["prev", "next"]) -> int | None:
    """GUI「跳到上一句／下一句邊界」：回傳嚴格早於（prev）或嚴格晚於（next）``t`` 的最近句子邊界
    （句子的 start 或 end 都算邊界）。該方向沒有邊界時回傳 None。"""
    raise NotImplementedError("T11: neighbor_boundary")


def assert_no_mid_cue(points: Sequence[int], groups: Sequence[SentenceGroup]) -> list[int]:
    """回傳落在句子中間（``g.start_ms < p < g.end_ms``）的切點清單；空清單代表全部合格。

    名稱沿用 PLAN：本函式**不丟例外**，測試端自行 ``assert not assert_no_mid_cue(...)``。
    """
    raise NotImplementedError("T11: assert_no_mid_cue")
