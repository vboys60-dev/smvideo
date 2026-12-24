"""字幕重新計時（T11）：單元測試與 property test。"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.intervals import intersect, subtract, union
from smartcut.core.models import Cue, MeasuredPiece, Span, TypoCandidate
from smartcut.core.retime import apply_typo_fixes, retime_cues
from smartcut.core.snap import build_groups, snap_span


def cue(n: int, start: int, end: int, text: str = "") -> Cue:
    return Cue(id=f"C{n:04d}", srt_index=n, start_ms=start, end_ms=end, text=text or f"第{n}句")


def piece(a: int, b: int, offset: int, dur: int | None = None) -> MeasuredPiece:
    return MeasuredPiece(src_start_ms=a, src_end_ms=b, out_offset_ms=offset, out_dur_ms=b - a if dur is None else dur)


def times(cues: list[Cue]) -> list[tuple[str, int, int]]:
    return [(c.id, c.start_ms, c.end_ms) for c in cues]


def fix(cue_id: str, start: int, end: int, original: str, fixed: str | None, decision: str = "fixed") -> TypoCandidate:
    return TypoCandidate(id="T001", cue_id=cue_id, char_start=start, char_end=end, original=original,
                         source="dict", decision=decision, fixed_text=fixed)


def test_typo_fixes() -> None:
    cues = [cue(1, 0, 1000, "法符跟法裙，法符"), cue(2, 1000, 2000, "法符")]
    overrides = [
        fix("C0001", 0, 2, "法符", "正規法服"),  # 前面先換長也不影響後面的索引
        fix("C0001", 6, 8, "法符", "法服"),
        fix("C0001", 3, 5, "法群", "法裙"),  # 原文不符：略過
        fix("C0002", 0, 2, "法符", "法服", decision="pending"),
        fix("C0002", 0, 2, "法符", "法服", decision="ignored"),
        fix("C0002", 0, 2, "法符", None),
        fix("C0002", 0, 9, "法符", "超出範圍"),
    ]
    out = apply_typo_fixes(cues, overrides)
    assert [c.text for c in out] == ["正規法服跟法裙，法服", "法符"]
    assert [c.text for c in cues] == ["法符跟法裙，法符", "法符"]  # 不修改輸入
    assert out[1] is not cues[1]


def test_typo_fixes_overlapping_and_duplicate() -> None:
    cues = [cue(1, 0, 1000, "甲乙丙丁")]
    out = apply_typo_fixes(cues, [fix("C0001", 0, 3, "甲乙丙", "X"), fix("C0001", 2, 4, "丙丁", "Y")])
    assert out[0].text == "甲乙Y"
    out = apply_typo_fixes(cues, [fix("C0001", 1, 2, "乙", "二"), fix("C0001", 1, 2, "乙", "二")])
    assert out[0].text == "甲二丙丁"


def test_retime_basic() -> None:
    cues = [cue(1, 500, 1500), cue(2, 1800, 4200), cue(3, 4500, 4600), cue(4, 5200, 6000), cue(5, 9000, 9500)]
    pieces = [piece(1000, 2000, 0), piece(4000, 6000, 1000)]
    assert times(retime_cues(cues, pieces, 300)) == [
        ("C0001", 0, 500),  # 前端截斷
        # C0002 在第一段只剩 200ms、第二段剩 200ms，都丟掉
        # C0003 只有 100ms
        ("C0004", 2200, 3000),
    ]
    assert times(retime_cues(cues, pieces, 0)) == [
        ("C0001", 0, 500), ("C0002", 800, 1000), ("C0002", 1000, 1200), ("C0003", 1500, 1600), ("C0004", 2200, 3000),
    ]


def test_retime_measured_offsets() -> None:
    """spike 10.4：out = O_i + (src − s_i) + Δ_i，cue 不超過 O_i + D_i。"""
    cues = [cue(1, 1000, 2000), cue(2, 10_000, 12_000)]
    d0, d1, delta = 1160, 1900, 67
    pieces = [piece(1000, 2000, delta, d0 - delta), piece(10_000, 12_000, d0 + delta, d1 - delta)]
    assert times(retime_cues(cues, pieces, 300)) == [("C0001", 67, 1067), ("C0002", 1227, 3060)]


def test_retime_clamps_to_next_piece_and_keeps_piece_order() -> None:
    cues = [cue(1, 0, 1000), cue(2, 5000, 6000)]
    # 第一段實測值和下一段起點重疊 50ms
    pieces = [piece(0, 1000, 0, 1000), piece(5000, 6000, 950)]
    assert times(retime_cues(cues, pieces, 0)) == [("C0001", 0, 950), ("C0002", 950, 1950)]
    # 精華片段的順序可以和來源時間相反
    pieces = [piece(5000, 6000, 0), piece(0, 1000, 1000)]
    assert times(retime_cues(cues, pieces, 0)) == [("C0002", 0, 1000), ("C0001", 1000, 2000)]


def test_retime_applies_overrides_and_keeps_identity() -> None:
    cues = [cue(7, 0, 1000, "法符")]
    out = retime_cues(cues, [piece(0, 1000, 500)], 300, [fix("C0007", 0, 2, "法符", "法服")])
    assert (out[0].id, out[0].srt_index, out[0].text) == ("C0007", 7, "法服")
    assert retime_cues(cues, [], 300) == []
    assert retime_cues([], [piece(0, 1000, 0)], 300) == []


# ---------------------------------------------------------------------------
# property test
# ---------------------------------------------------------------------------

cue_lists = st.lists(st.tuples(st.integers(0, 30_000), st.integers(1, 4000)), max_size=25).map(
    lambda data: [cue(n, s, s + d) for n, (s, d) in enumerate(data, 1)]
)
span_lists = st.lists(
    st.tuples(st.integers(0, 30_000), st.integers(0, 6000)).map(lambda t: Span(start_ms=t[0], end_ms=t[0] + t[1])),
    max_size=8,
)


@st.composite
def measured(draw, kept: list[Span]) -> list[MeasuredPiece]:
    """照 spike 10.4 組出實測值：實測長度和規劃長度有出入，視訊起點有延遲。"""
    pieces, total = [], 0
    for span in kept:
        dur = max(0, span.duration_ms + draw(st.integers(-100, 200)))
        delta = min(dur, draw(st.integers(0, 70)))
        pieces.append(piece(span.start_ms, span.end_ms, total + delta, dur - delta))
        total += dur
    return pieces


@settings(max_examples=300, deadline=None)
@given(cue_lists, span_lists, span_lists, st.integers(0, 600), st.data())
def test_no_crossing_and_nothing_from_deleted_regions(cues, content, removals, min_keep, data) -> None:
    kept = subtract(content, removals)
    removed = union(removals)
    pieces = data.draw(measured(kept))
    result = retime_cues(cues, pieces, min_keep)
    originals = {c.id: c for c in cues}

    assert [(c.start_ms, c.end_ms) for c in result] == sorted((c.start_ms, c.end_ms) for c in result)
    for got in result:
        assert got.end_ms > got.start_ms and got.end_ms - got.start_ms >= min_keep
        # 恰好落在某一段裡，不跨段
        owners = [p for p in pieces
                  if p.out_offset_ms <= got.start_ms and got.end_ms <= p.out_offset_ms + p.out_dur_ms]
        assert len(owners) == 1
        p = owners[0]
        # 換回來源時間：在保留區、在原 cue 範圍內、不碰刪除區
        src = Span(start_ms=got.start_ms - p.out_offset_ms + p.src_start_ms,
                   end_ms=got.end_ms - p.out_offset_ms + p.src_start_ms)
        source = originals[got.id]
        assert p.src_start_ms <= src.start_ms and src.end_ms <= p.src_end_ms
        assert source.start_ms <= src.start_ms and src.end_ms <= source.end_ms
        assert intersect([src], removed) == []

    # 不漏：保留區裡夠長的部分一定出現
    for p in pieces:
        for c in cues:
            start = max(c.start_ms, p.src_start_ms) - p.src_start_ms
            end = min(min(c.end_ms, p.src_end_ms) - p.src_start_ms, p.out_dur_ms)
            if end - start >= max(min_keep, 1):
                assert (c.id, p.out_offset_ms + start, p.out_offset_ms + end) in times(result)


@settings(max_examples=300, deadline=None)
@given(cue_lists, span_lists, st.integers(0, 1000), st.integers(0, 1000))
def test_snapped_cuts_never_truncate_sentences(cues, ranges, pre, post) -> None:
    """切點吸附後再重新計時：每句不是完整保留、就是完全不出現。"""
    groups = build_groups(cues)
    kept = union(snap_span(r, groups, pre, post) for r in ranges if r.duration_ms)
    pieces, total = [], 0
    for span in kept:
        pieces.append(piece(span.start_ms, span.end_ms, total))
        total += span.duration_ms
    result = retime_cues(cues, pieces, 0)
    inside = [c for c in cues if any(s.start_ms <= c.start_ms and c.end_ms <= s.end_ms for s in kept)]
    assert sorted((c.id, c.end_ms - c.start_ms) for c in result) == sorted((c.id, c.end_ms - c.start_ms) for c in inside)
