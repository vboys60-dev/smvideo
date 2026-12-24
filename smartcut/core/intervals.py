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


def merge_close(spans: Iterable[Span], max_gap_ms: int) -> list[Span]:
    """合併間隔不超過 ``max_gap_ms`` 的相鄰區間。"""
    result: list[Span] = []
    for span in union(spans):
        if result and span.start_ms - result[-1].end_ms <= max_gap_ms:
            result[-1] = Span(start_ms=result[-1].start_ms, end_ms=span.end_ms)
        else:
            result.append(span)
    return result


def find_overlaps(spans: Sequence[Span]) -> list[tuple[int, int, Span]]:
    """找出兩兩重疊（交集長度 > 0）的區間：回傳 ``(i, j, overlap)``，``i < j`` 為輸入索引，依 overlap 起點排序。"""
    order = sorted(
        (i for i, s in enumerate(spans) if s.end_ms > s.start_ms),
        key=lambda i: spans[i].start_ms,
    )
    result: list[tuple[int, int, Span]] = []
    active: list[int] = []
    for j in order:
        start = spans[j].start_ms
        active = [i for i in active if spans[i].end_ms > start]
        for i in active:
            overlap = Span(start_ms=start, end_ms=min(spans[i].end_ms, spans[j].end_ms))
            result.append((min(i, j), max(i, j), overlap))
        active.append(j)
    result.sort(key=lambda item: (item[2].start_ms, item[0], item[1]))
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
