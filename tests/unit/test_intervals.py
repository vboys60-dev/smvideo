"""區間運算（T11）：以「整數毫秒集合」當對照模型的 property test。"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.intervals import clip, find_overlaps, intersect, merge_close, subtract, total_ms, union
from smartcut.core.models import Span


def S(a: int, b: int) -> Span:
    return Span(start_ms=a, end_ms=b)


def points(spans) -> set[int]:
    return {p for s in spans for p in range(s.start_ms, s.end_ms)}


def canonical(spans: list[Span]) -> bool:
    """排序、不重疊、不相接、沒有空區間。"""
    return all(s.start_ms < s.end_ms for s in spans) and all(a.end_ms < b.start_ms for a, b in zip(spans, spans[1:]))


spans_st = st.lists(
    st.tuples(st.integers(0, 60), st.integers(0, 15)).map(lambda t: S(t[0], t[0] + t[1])), max_size=10
)


def test_examples() -> None:
    assert union([S(5, 8), S(0, 3), S(3, 4), S(6, 7), S(9, 9)]) == [S(0, 4), S(5, 8)]
    assert subtract([S(0, 10), S(20, 30)], [S(2, 4), S(8, 22), S(30, 40)]) == [S(0, 2), S(4, 8), S(22, 30)]
    assert subtract([S(0, 10)], [S(0, 10)]) == []
    assert intersect([S(0, 10), S(20, 30)], [S(5, 25)]) == [S(5, 10), S(20, 25)]
    assert intersect([S(0, 10)], [S(10, 20)]) == []
    assert merge_close([S(0, 1), S(3, 4), S(7, 8)], 2) == [S(0, 4), S(7, 8)]
    assert find_overlaps([S(10, 20), S(0, 5), S(15, 30), S(4, 12), S(20, 25)]) == [
        (1, 3, S(4, 5)),
        (0, 3, S(10, 12)),
        (0, 2, S(15, 20)),
        (2, 4, S(20, 25)),
    ]
    assert total_ms([S(0, 10), S(5, 15)]) == 15
    assert clip(S(5, 15), 0, 10) == S(5, 10)
    assert clip(S(5, 15), 15, 20) is None
    assert clip(S(5, 15), 20, 30) is None
    assert clip(S(7, 7), 0, 10) is None


@settings(max_examples=300, deadline=None)
@given(spans_st, spans_st)
def test_set_semantics(a: list[Span], b: list[Span]) -> None:
    for got, want in (
        (union(a), points(a)),
        (subtract(a, b), points(a) - points(b)),
        (intersect(a, b), points(a) & points(b)),
    ):
        assert canonical(got)
        assert points(got) == want
    assert total_ms(a) == len(points(a))


@settings(max_examples=200, deadline=None)
@given(spans_st, st.integers(0, 10))
def test_merge_close(a: list[Span], gap: int) -> None:
    got = merge_close(a, gap)
    assert canonical(got)
    assert points(a) <= points(got)
    assert all(y.start_ms - x.end_ms > gap for x, y in zip(got, got[1:]))
    base = union(a)
    filled = [S(x.end_ms, y.start_ms) for x, y in zip(base, base[1:]) if y.start_ms - x.end_ms <= gap]
    assert points(got) == points(a) | points(filled)


@settings(max_examples=200, deadline=None)
@given(spans_st)
def test_find_overlaps_matches_brute_force(a: list[Span]) -> None:
    want = set()
    for i in range(len(a)):
        for j in range(i + 1, len(a)):
            lo, hi = max(a[i].start_ms, a[j].start_ms), min(a[i].end_ms, a[j].end_ms)
            if lo < hi:
                want.add((i, j, lo, hi))
    got = find_overlaps(a)
    assert {(i, j, o.start_ms, o.end_ms) for i, j, o in got} == want
    assert len(got) == len(want)
    assert [o.start_ms for _, _, o in got] == sorted(o.start_ms for _, _, o in got)


@settings(max_examples=200, deadline=None)
@given(spans_st, st.integers(0, 60), st.integers(0, 30))
def test_clip(a: list[Span], lo: int, width: int) -> None:
    for s in a:
        got = clip(s, lo, lo + width)
        want = points([s]) & set(range(lo, lo + width))
        assert (points([got]) if got else set()) == want
