"""區間運算（T11）：以「整數毫秒集合」當對照模型的 property test。"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.intervals import clip, intersect, subtract, total_ms, union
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
@given(spans_st, st.integers(0, 60), st.integers(0, 30))
def test_clip(a: list[Span], lo: int, width: int) -> None:
    for s in a:
        got = clip(s, lo, lo + width)
        want = points([s]) & set(range(lo, lo + width))
        assert (points([got]) if got else set()) == want
