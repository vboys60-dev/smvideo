"""區間運算（T11 擁有）。所有區間都是半開區間 ``[start_ms, end_ms)``；長度為 0 的區間在結果中丟棄。"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from itertools import islice

from smartcut.core.models import Span


def union(spans: Iterable[Span]) -> list[Span]:
    """聯集：排序後合併重疊或相接的區間。"""
    merged: list[list[int]] = []
    for start, end in sorted((s.start_ms, s.end_ms) for s in spans if s.end_ms > s.start_ms):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [Span(start_ms=a, end_ms=b) for a, b in merged]


def subtract(spans: Iterable[Span], cut: Iterable[Span]) -> list[Span]:
    """差集：``union(spans)`` 扣掉 ``union(cut)``，依起點排序。"""
    holes = union(cut)
    result: list[Span] = []
    first = 0  # 第一個可能還會影響後面區間的 hole
    for span in union(spans):
        while first < len(holes) and holes[first].end_ms <= span.start_ms:
            first += 1
        cursor = span.start_ms
        for hole in islice(holes, first, None):
            if hole.start_ms >= span.end_ms:
                break
            if hole.start_ms > cursor:
                result.append(Span(start_ms=cursor, end_ms=hole.start_ms))
            cursor = hole.end_ms
        if cursor < span.end_ms:
            result.append(Span(start_ms=cursor, end_ms=span.end_ms))
    return result


def intersect(a: Iterable[Span], b: Iterable[Span]) -> list[Span]:
    """交集：``union(a) ∩ union(b)``。"""
    left, right = union(a), union(b)
    result: list[Span] = []
    i = j = 0
    while i < len(left) and j < len(right):
        start = max(left[i].start_ms, right[j].start_ms)
        end = min(left[i].end_ms, right[j].end_ms)
        if start < end:
            result.append(Span(start_ms=start, end_ms=end))
        if left[i].end_ms <= right[j].end_ms:
            i += 1
        else:
            j += 1
    return result


def total_ms(spans: Iterable[Span]) -> int:
    """聯集後的總長度。"""
    return sum(s.duration_ms for s in union(spans))


def clip(span: Span, lo: int, hi: int) -> Span | None:
    """把區間裁到 ``[lo, hi]``；完全落在外面時回傳 None。"""
    start, end = max(span.start_ms, lo), min(span.end_ms, hi)
    if end <= start:
        return None
    return Span(start_ms=start, end_ms=end)
