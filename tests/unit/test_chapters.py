"""T13：YouTube 章節。"""

from __future__ import annotations

from smartcut.core.chapters import MIN_CHAPTER_MS, build_chapters
from smartcut.core.models import CourseInfo, MeasuredPiece, OutlineSource, OutlineTree, PieceLabels, Unit
from smartcut.core.timecode import parse_timecode

OUTLINE = OutlineTree(
    parser_version="t",
    source=OutlineSource(path="/x.docx", sha1="0", parsed_at="2026-12-24T00:00:00+08:00"),
    course=CourseInfo(title="小法課程"),
    units=[Unit(id="U01", no=1, title="法服"), Unit(id="U02", no=2, title="拜師"), Unit(id="U03", no=3, title="法器")],
)
T1, T2, T3 = "第一單元：法服", "第二單元：拜師", "第三單元：法器"


def P(offset: int, dur: int, unit: str | None, item: str | None = None) -> MeasuredPiece:
    """精簡版：輸出時間軸上的片段。"""
    return MeasuredPiece(
        src_start_ms=offset + 1000,
        src_end_ms=offset + 1000 + dur,
        out_offset_ms=offset,
        out_dur_ms=dur,
        labels=PieceLabels(unit_id=unit, item_id=item),
    )


def O(start: int, end: int, unit: str | None) -> MeasuredPiece:
    """原始影片版：恆等映射。"""
    return MeasuredPiece(
        src_start_ms=start, src_end_ms=end, out_offset_ms=start, out_dur_ms=end - start,
        labels=PieceLabels(unit_id=unit),
    )


def lines(pieces) -> list[str]:
    return build_chapters(pieces, OUTLINE).split("\n")


def test_condensed_variant_splits_on_unit_change_not_item() -> None:
    pieces = [P(0, 30_000, "U01", "U01-01"), P(30_000, 40_000, "U01", "U01-02"), P(70_000, 50_000, "U02")]
    assert lines(pieces) == [f"00:00 {T1}", f"01:10 {T2}"]


def test_original_variant_starts_at_zero_and_keeps_source_times() -> None:
    pieces = [O(12_500, 340_000, "U01"), O(352_400, 545_000, "U02"), O(545_000, 750_000, "U03")]
    assert lines(pieces) == [f"00:00 {T1}", f"05:52 {T2}", f"09:05 {T3}"]


def test_short_chapter_is_merged_into_previous() -> None:
    pieces = [P(0, 60_000, "U01"), P(60_000, 9_999, "U02"), P(69_999, 60_000, "U03")]
    assert lines(pieces) == [f"00:00 {T1}", f"01:09 {T3}"]


def test_exactly_ten_seconds_is_kept() -> None:
    pieces = [P(0, 60_000, "U01"), P(60_000, MIN_CHAPTER_MS, "U02"), P(70_000, 60_000, "U03")]
    assert lines(pieces) == [f"00:00 {T1}", f"01:00 {T2}", f"01:10 {T3}"]


def test_short_last_chapter_is_merged() -> None:
    assert lines([P(0, 60_000, "U01"), P(60_000, 5_000, "U02")]) == [f"00:00 {T1}"]


def test_short_first_chapter_is_absorbed_by_next() -> None:
    pieces = [P(0, 3_000, "U01"), P(3_000, 60_000, "U02"), P(63_000, 60_000, "U03")]
    assert lines(pieces) == [f"00:00 {T2}", f"01:03 {T3}"]


def test_same_unit_around_a_short_one_is_joined() -> None:
    pieces = [P(0, 60_000, "U01"), P(60_000, 4_000, "U02"), P(64_000, 60_000, "U01")]
    assert lines(pieces) == [f"00:00 {T1}"]


def test_many_consecutive_short_chapters() -> None:
    pieces = [P(i * 4_000, 4_000, ["U01", "U02", "U03"][i % 3]) for i in range(30)]
    out = lines(pieces)
    starts = [parse_timecode(line.split()[0]) for line in out]
    assert starts[0] == 0
    assert all(b - a >= MIN_CHAPTER_MS for a, b in zip(starts, [*starts[1:], 120_000]))


def test_gap_pieces_join_previous_or_first_chapter() -> None:
    pieces = [P(0, 20_000, None), P(20_000, 40_000, "U01"), P(60_000, 20_000, None), P(80_000, 40_000, "U02")]
    assert lines(pieces) == [f"00:00 {T1}", f"01:20 {T2}"]


def test_unordered_input_is_sorted() -> None:
    assert lines([P(60_000, 60_000, "U02"), P(0, 60_000, "U01")]) == [f"00:00 {T1}", f"01:00 {T2}"]


def test_hour_format_applies_to_every_line() -> None:
    pieces = [P(0, 3_000_000, "U01"), P(3_000_000, 700_000, "U02")]
    assert lines(pieces) == [f"0:00:00 {T1}", f"0:50:00 {T2}"]


def test_video_shorter_than_minimum() -> None:
    assert lines([P(0, 4_000, "U01"), P(4_000, 4_000, "U02")]) == [f"00:00 {T2}"]


def test_no_units_and_no_pieces() -> None:
    assert build_chapters([P(0, 60_000, None)], OUTLINE) == "00:00 小法課程"
    assert build_chapters([], OUTLINE) == ""
