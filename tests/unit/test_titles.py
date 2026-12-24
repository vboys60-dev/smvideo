"""T13：課程標題字軌。"""

from __future__ import annotations

import pytest

from smartcut.core.models import (
    Axis,
    CourseInfo,
    Cue,
    Item,
    MeasuredPiece,
    OutlineSource,
    OutlineTree,
    PieceLabels,
    Product,
    TitleLevel,
    TitleMode,
    TitleTrackSettings,
    Unit,
)
from smartcut.core.titles import build_title_cues

COURSE = "小法課程｜學習心智圖大綱　2026 年 12 月 21 日｜拜師座談"
U1 = "第一單元：法師正統法服與東南亞小法發展現況"
U4 = "第四單元：各派別法服規範與辨識"
A1 = "01 法服與派別規範"

OUTLINE = OutlineTree(
    parser_version="t",
    source=OutlineSource(path="/x.docx", sha1="0", parsed_at="2026-12-24T00:00:00+08:00"),
    course=CourseInfo(title="小法課程｜學習心智圖大綱", date_text="2026 年 12 月 21 日｜拜師座談", date_iso="2026-12-21"),
    axes=[Axis(id="A01", no=1, title="法服與派別規範")],
    units=[
        Unit(
            id="U01",
            no=1,
            title="法師正統法服與東南亞小法發展現況",
            items=[Item(id="U01-01", no=1, title="正規法服組成"), Item(id="U01-02", no=2, title="派別服飾差異")],
        ),
        Unit(id="U04", no=4, title="各派別法服規範與辨識", items=[Item(id="U04-01", no=1, title="紅頭與黑頭的辨識")]),
    ],
)


def P(offset: int, dur: int, unit: str | None, item: str | None = None, axis: str | None = None) -> MeasuredPiece:
    return MeasuredPiece(
        src_start_ms=offset,
        src_end_ms=offset + dur,
        out_offset_ms=offset,
        out_dur_ms=dur,
        labels=PieceLabels(axis_id=axis, unit_id=unit, item_id=item),
    )


def build(pieces, levels=("unit", "item"), mode="persist", n=5000, product=Product.CONDENSED) -> list[Cue]:
    settings = TitleTrackSettings(levels=[TitleLevel(v) for v in levels], mode=TitleMode(mode), first_n_ms=n)
    return build_title_cues(pieces, OUTLINE, settings, product)


def rows(cues: list[Cue]) -> list[tuple[int, int, str]]:
    return [(c.start_ms, c.end_ms, c.text) for c in cues]


PIECES = [
    P(0, 20_000, "U01", "U01-01"),
    P(20_000, 10_000, "U01", "U01-01"),  # 同標籤 → 合併
    P(30_000, 3_000, "U01", "U01-02", "A01"),
    P(33_000, 40_000, "U04", "U04-01", "A01"),
]


def test_persist_merges_same_labels_and_lasts_until_change() -> None:
    assert rows(build(PIECES)) == [
        (0, 30_000, f"{U1}\n正規法服組成"),
        (30_000, 33_000, f"{U1}\n派別服飾差異"),
        (33_000, 73_000, f"{U4}\n紅頭與黑頭的辨識"),
    ]


def test_first_n_is_capped_by_run_length() -> None:
    cues = build(PIECES, mode="first_n")
    assert rows(cues) == [
        (0, 5_000, f"{U1}\n正規法服組成"),
        (30_000, 33_000, f"{U1}\n派別服飾差異"),
        (33_000, 38_000, f"{U4}\n紅頭與黑頭的辨識"),
    ]


def test_first_n_counts_from_merged_run_not_each_piece() -> None:
    pieces = [P(0, 2_000, "U01", "U01-01"), P(2_000, 9_000, "U01", "U01-01")]
    assert rows(build(pieces, mode="first_n")) == [(0, 5_000, f"{U1}\n正規法服組成")]


def test_cue_ids_and_indices() -> None:
    cues = build(PIECES)
    assert [c.id for c in cues] == ["T0001", "T0002", "T0003"]
    assert [c.srt_index for c in cues] == [1, 2, 3]


def test_all_levels_merge_into_one_multiline_cue_with_course_only_first() -> None:
    # 勾選順序不影響行序
    cues = build(PIECES, levels=("item", "course", "unit", "axis"))
    assert rows(cues) == [
        (0, 30_000, f"{COURSE}\n{U1}\n正規法服組成"),
        (30_000, 33_000, f"{A1}\n{U1}\n派別服飾差異"),
        (33_000, 73_000, f"{A1}\n{U4}\n紅頭與黑頭的辨識"),
    ]


def test_unit_only_does_not_restart_on_item_change() -> None:
    assert rows(build(PIECES, levels=("unit",), mode="first_n")) == [(0, 5_000, U1), (33_000, 38_000, U4)]


def test_course_only() -> None:
    assert rows(build(PIECES, levels=("course",), mode="first_n")) == [(0, 5_000, COURSE)]


def test_course_shows_even_if_video_starts_with_gap() -> None:
    pieces = [P(0, 8_000, None), P(8_000, 10_000, "U01", "U01-01")]
    assert rows(build(pieces, levels=("course", "unit"), mode="first_n")) == [(0, 5_000, COURSE), (8_000, 13_000, U1)]


def test_course_falls_back_to_iso_date() -> None:
    outline = OUTLINE.model_copy(update={"course": CourseInfo(title="課", date_iso="2026-12-21")})
    settings = TitleTrackSettings(levels=[TitleLevel.COURSE])
    assert build_title_cues(PIECES, outline, settings, Product.CONDENSED)[0].text == "課　2026-12-21"


def test_axis_clips_force_axis_and_unit_lines() -> None:
    pieces = [P(0, 8_000, "U01", "U01-02", "A01"), P(8_000, 9_000, "U04", "U04-01", "A01")]
    for levels in ([], ["item"], ["unit"]):
        cues = build(pieces, levels=levels, product=Product.AXIS_CLIPS)
        assert [c.text.split("\n")[:2] for c in cues] == [[A1, U1], [A1, U4]], levels
    assert build(pieces, levels=["item"], product=Product.AXIS_CLIPS)[0].text == f"{A1}\n{U1}\n派別服飾差異"
    # 其他成品不強制
    assert build(pieces, levels=[]) == []


def test_unlabelled_pieces_have_no_title() -> None:
    pieces = [P(0, 8_000, "U01"), P(8_000, 2_000, None), P(10_000, 8_000, "U01")]
    assert rows(build(pieces)) == [(0, 8_000, U1), (10_000, 18_000, U1)]


def test_unknown_ids_are_ignored() -> None:
    assert rows(build([P(0, 8_000, "U99", "U99-01"), P(8_000, 8_000, "U01", "U99-01")])) == [(8_000, 16_000, U1)]


def test_overlapping_measurements_never_overlap_titles() -> None:
    pieces = [P(0, 8_001, "U01"), P(8_000, 5_000, "U04")]
    assert rows(build(pieces)) == [(0, 8_000, U1), (8_000, 13_000, U4)]


@pytest.mark.parametrize("mode", ["persist", "first_n"])
def test_empty_and_zero_length(mode: str) -> None:
    assert build([], mode=mode) == []
    assert build([P(0, 0, "U01")], mode=mode) == []


def test_first_n_zero_produces_nothing() -> None:
    assert build(PIECES, mode="first_n", n=0) == []
