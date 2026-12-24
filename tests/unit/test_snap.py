"""切點吸附（T11）：單元測試與 property test。"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.models import Cue, Span
from smartcut.core.snap import (
    assert_no_mid_cue,
    build_groups,
    neighbor_boundary,
    snap_end,
    snap_span,
    snap_start,
)


def cue(n: int, start: int, end: int) -> Cue:
    return Cue(id=f"C{n:04d}", srt_index=n, start_ms=start, end_ms=end, text=f"第{n}句")


# 三組句子：[1000,2000)、[3000,5000)（兩個重疊 cue）、[5200,6000)（兩個相接 cue）
CUES = [cue(1, 1000, 2000), cue(2, 3000, 4500), cue(3, 4000, 5000), cue(4, 5200, 5600), cue(5, 5600, 6000)]
GROUPS = build_groups(CUES)


def test_build_groups() -> None:
    assert [(g.start_ms, g.end_ms, g.cue_ids) for g in GROUPS] == [
        (1000, 2000, ["C0001"]),
        (3000, 5000, ["C0002", "C0003"]),
        (5200, 6000, ["C0004", "C0005"]),
    ]
    assert build_groups(list(reversed(CUES))) == GROUPS
    assert build_groups([]) == []
    # 被前一句完全包住的 cue 不會縮短句子
    assert [(g.start_ms, g.end_ms) for g in build_groups([cue(1, 0, 900), cue(2, 100, 200), cue(3, 800, 950)])] == [(0, 950)]


@pytest.mark.parametrize(
    ("t", "expected"),
    [
        (2500, 2200),  # 空白處：往前緩衝 300
        (2100, 2000),  # 緩衝不吃進前一句
        (3000, 2700),  # 剛好在句首
        (4000, 2700),  # 句子中間 → 句首，再緩衝
        (2000, 2000),  # 剛好在前一句結尾：沒有緩衝空間
        (5100, 5000),
        (5300, 5000),  # 句首 5200，緩衝只到 5000
        (100, 0),
        (1500, 700),
    ],
)
def test_snap_start(t: int, expected: int) -> None:
    assert snap_start(t, GROUPS, 300) == expected


@pytest.mark.parametrize(
    ("t", "expected"),
    [
        (2300, 2800),  # 空白處：往後緩衝 500
        (2700, 3000),  # 緩衝不吃進下一句
        (1500, 2500),  # 句子中間 → 句尾，再緩衝
        (2000, 2500),  # 剛好在句尾
        (3000, 3000),  # 剛好在下一句開頭
        (4200, 5200),
        (7000, 7500),
    ],
)
def test_snap_end(t: int, expected: int) -> None:
    assert snap_end(t, GROUPS, 500) == expected


def test_limit_ms() -> None:
    assert snap_end(5900, GROUPS, 500, limit_ms=6200) == 6200
    assert snap_end(100, GROUPS, 500, limit_ms=10_000) == 600
    # 影片比字幕短：只能停在影片結尾
    assert snap_end(5900, GROUPS, 500, limit_ms=5800) == 5800
    # 整段在影片之外：收成空區間，不丟例外
    assert snap_span(Span(start_ms=8000, end_ms=9000), GROUPS, 300, 500, limit_ms=7000) == Span(start_ms=7000, end_ms=7000)


def test_snap_span() -> None:
    assert snap_span(Span(start_ms=1200, end_ms=4200), GROUPS, 300, 500) == Span(start_ms=700, end_ms=5200)
    assert snap_span(Span(start_ms=1200, end_ms=4200), [], 300, 500) == Span(start_ms=900, end_ms=4700)


def test_neighbor_boundary() -> None:
    assert neighbor_boundary(3000, GROUPS, "prev") == 2000
    assert neighbor_boundary(3000, GROUPS, "next") == 5000
    assert neighbor_boundary(3500, GROUPS, "prev") == 3000
    assert neighbor_boundary(1000, GROUPS, "prev") is None
    assert neighbor_boundary(6000, GROUPS, "next") is None
    assert neighbor_boundary(0, [], "next") is None
    with pytest.raises(ValueError):
        neighbor_boundary(0, GROUPS, "up")  # type: ignore[arg-type]


def test_assert_no_mid_cue() -> None:
    points = [0, 1000, 1001, 2000, 2500, 4500, 5000, 5600, 6000]
    assert assert_no_mid_cue(points, GROUPS) == [1001, 4500, 5600]
    assert assert_no_mid_cue(points, []) == []


# ---------------------------------------------------------------------------
# property test
# ---------------------------------------------------------------------------

# 範圍刻意小，讓重疊、相接、緩衝相碰的情況常常出現
cue_lists = st.lists(st.tuples(st.integers(0, 30_000), st.integers(0, 4000)), max_size=25).map(
    lambda data: [cue(n, s, s + d) for n, (s, d) in enumerate(data, 1)]
)
pads = st.integers(0, 3000)


def times(cues: list[Cue]) -> st.SearchStrategy[int]:
    """任意時間點，偏重句子邊界附近（±1ms）。"""
    edges = sorted({max(0, e + d) for c in cues for e in (c.start_ms, c.end_ms) for d in (-1, 0, 1)})
    anywhere = st.integers(0, 40_000)
    return st.one_of(anywhere, st.sampled_from(edges)) if edges else anywhere


@st.composite
def cases(draw):
    cues = draw(cue_lists)
    a, b = sorted((draw(times(cues)), draw(times(cues))))
    return cues, Span(start_ms=a, end_ms=b), draw(pads), draw(pads)


def brute_mid(p: int, cues: list[Cue]) -> bool:
    """不透過 snap 的內部實作，直接用「相接或重疊就同一句」判斷 p 是否在句中。"""
    merged: list[list[int]] = []
    for c in sorted(cues, key=lambda c: c.start_ms):
        if merged and c.start_ms <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], c.end_ms)
        else:
            merged.append([c.start_ms, c.end_ms])
    return any(a < p < b for a, b in merged)


@settings(max_examples=500, deadline=None)
@given(cases())
def test_cut_points_never_mid_sentence(case) -> None:
    cues, span, pre, post = case
    groups = build_groups(cues)
    snapped = snap_span(span, groups, pre, post)
    assert not brute_mid(snapped.start_ms, cues)
    assert not brute_mid(snapped.end_ms, cues)
    assert assert_no_mid_cue([snapped.start_ms, snapped.end_ms], groups) == []
    assert snapped.start_ms <= span.start_ms and snapped.end_ms >= span.end_ms
    # 個別 cue 也一樣（句子組涵蓋所有 cue）
    for c in cues:
        assert not c.start_ms < snapped.start_ms < c.end_ms
        assert not c.start_ms < snapped.end_ms < c.end_ms


@settings(max_examples=500, deadline=None)
@given(cases())
def test_buffers_never_eat_neighbours(case) -> None:
    cues, span, pre, post = case
    groups = build_groups(cues)
    snapped = snap_span(span, groups, pre, post)
    core = snap_span(span, groups, 0, 0)  # 只吸附、不緩衝
    for lo, hi, limit in ((snapped.start_ms, core.start_ms, pre), (core.end_ms, snapped.end_ms, post)):
        assert 0 <= hi - lo <= limit
        # 緩衝區段內沒有任何字幕
        assert not [c for c in cues if c.start_ms < hi and lo < c.end_ms]
    # 緩衝要嘛給足，要嘛是被相鄰句（或 0）擋住
    if core.start_ms - snapped.start_ms < pre:
        assert snapped.start_ms == 0 or any(g.end_ms == snapped.start_ms for g in groups)
    if snapped.end_ms - core.end_ms < post:
        assert any(g.start_ms == snapped.end_ms for g in groups)


@settings(max_examples=200, deadline=None)
@given(cases(), st.integers(0, 5000))
def test_limit_property(case, extra: int) -> None:
    cues, span, pre, post = case
    groups = build_groups(cues)
    limit = max((g.end_ms for g in groups), default=0) + extra
    snapped = snap_span(span, groups, pre, post, limit_ms=limit)
    assert 0 <= snapped.start_ms <= snapped.end_ms <= limit
    assert assert_no_mid_cue([snapped.start_ms, snapped.end_ms], groups) == []


@settings(max_examples=200, deadline=None)
@given(cases())
def test_neighbor_boundary_property(case) -> None:
    cues, span, _, _ = case
    groups = build_groups(cues)
    t = span.start_ms
    edges = [e for g in groups for e in (g.start_ms, g.end_ms)]
    assert neighbor_boundary(t, groups, "prev") == max((e for e in edges if e < t), default=None)
    assert neighbor_boundary(t, groups, "next") == min((e for e in edges if e > t), default=None)
