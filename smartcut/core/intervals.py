"""區間運算（T11 擁有）。所有區間都是半開區間 ``[start_ms, end_ms)``；長度為 0 的區間在結果中丟棄。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from smartcut.core.models import Span


def union(spans: Iterable[Span]) -> list[Span]:
    """聯集：排序後合併重疊或相接的區間。"""
    raise NotImplementedError("T11: union")


def subtract(spans: Iterable[Span], cut: Iterable[Span]) -> list[Span]:
    """差集：``union(spans)`` 扣掉 ``union(cut)``，依起點排序。"""
    raise NotImplementedError("T11: subtract")


def intersect(a: Iterable[Span], b: Iterable[Span]) -> list[Span]:
    """交集：``union(a) ∩ union(b)``。"""
    raise NotImplementedError("T11: intersect")


def merge_close(spans: Iterable[Span], max_gap_ms: int) -> list[Span]:
    """合併間隔不超過 ``max_gap_ms`` 的相鄰區間。"""
    raise NotImplementedError("T11: merge_close")


def find_overlaps(spans: Sequence[Span]) -> list[tuple[int, int, Span]]:
    """找出兩兩重疊（交集長度 > 0）的區間：回傳 ``(i, j, overlap)``，``i < j`` 為輸入索引，依 overlap 起點排序。"""
    raise NotImplementedError("T11: find_overlaps")


def total_ms(spans: Iterable[Span]) -> int:
    """聯集後的總長度。"""
    raise NotImplementedError("T11: total_ms")


def clip(span: Span, lo: int, hi: int) -> Span | None:
    """把區間裁到 ``[lo, hi]``；完全落在外面時回傳 None。"""
    raise NotImplementedError("T11: clip")
