"""輸出規劃器（T21）。用手刻的小專案測各規則，再用 contracts 範例做整體比對。

小專案的時間軸（秒），每 10 秒一句字幕（x0.5–x9.5）：

- U01：U01-01 [0,30)、U01-02 [30,60)（學生版編註）、U01-03 [70,100)；空檔 G001 [60,70)
- U02：U02-01 [100,160)
- A01 = [30,60)＋[100,160)
"""

from __future__ import annotations

import json
import time
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from smartcut.core import intervals
from smartcut.core.models import (
    Axis,
    Cue,
    Cutlist,
    Decision,
    EncodeMode,
    Flag,
    Gap,
    GapDecision,
    HighlightCandidate,
    Inputs,
    Item,
    MediaInfo,
    OutlineInput,
    OutlineSource,
    OutlineTree,
    OverlapInfo,
    PolicyAction,
    Product,
    ProductOutput,
    Project,
    Removal,
    RemovalKind,
    RemovalSource,
    RenderSpec,
    Segment,
    Span,
    SrtInput,
    StudentItemChoice,
    StudentMode,
    TimeRange,
    TitleLevel,
    Unit,
    VideoInput,
)
from smartcut.core.plan import estimate_lengths, plan_outputs

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"
NOW = "2026-12-24T10:00:00+08:00"
DURATION = 160_000


def span(a: float, b: float) -> Span:
    return Span(start_ms=round(a * 1000), end_ms=round(b * 1000))


def trange(a: float, b: float) -> TimeRange:
    return TimeRange(start_ms=round(a * 1000), end_ms=round(b * 1000))


def every(step_s: int, until_ms: int = DURATION) -> list[int]:
    return list(range(0, until_ms, step_s * 1000))


def make_cues() -> list[Cue]:
    return [
        Cue(id=f"C{i + 1:04d}", srt_index=i + 1, start_ms=i * 10_000 + 500, end_ms=i * 10_000 + 9500, text="字幕")
        for i in range(DURATION // 10_000)
    ]


def seg(n: int, unit: str, item: str | None, a: float, b: float, axes: list[str] | None = None, **kw) -> Segment:
    return Segment(
        id=f"S{n:04d}", unit_id=unit, item_id=item, axis_ids=axes or [], outline=span(a, b), snapped=span(a, b), **kw
    )


def removal(n: int, a: float, b: float, kind=RemovalKind.SILENCE, decision=Decision.PENDING) -> Removal:
    return Removal(
        id=f"R{n:04d}", kind=kind, span=span(a, b), reason="測試", source=RemovalSource.USER, decision=decision
    )


def make_project() -> Project:
    outline = OutlineTree(
        parser_version="t",
        source=OutlineSource(path="o.docx", sha1="0", parsed_at=NOW),
        axes=[Axis(id="A01", no=1, title="法服", ranges=[trange(100, 160), trange(30, 60)])],
        units=[
            Unit(
                id="U01",
                no=1,
                title="法服",
                items=[
                    Item(id="U01-01", no=1, title="甲", ranges=[trange(0, 30)]),
                    Item(id="U01-02", no=2, title="乙", ranges=[trange(30, 60)], student_note="省略細節"),
                    Item(id="U01-03", no=3, title="丙", ranges=[trange(70, 100)]),
                ],
            ),
            Unit(id="U02", no=2, title="擲杯", items=[Item(id="U02-01", no=1, title="丁", ranges=[trange(100, 160)])]),
        ],
    )
    cutlist = Cutlist(
        generator_version="t",
        generated_at=NOW,
        params_hash="0",
        segments=[
            seg(1, "U01", "U01-01", 0, 30),
            seg(2, "U01", "U01-02", 30, 60, ["A01"]),
            seg(3, "U01", "U01-03", 70, 100),
            seg(4, "U02", "U02-01", 100, 160, ["A01"]),
        ],
        gaps=[Gap(id="G001", span=span(60, 70), prev_seg="S0002", next_seg="S0003")],
    )
    return Project(
        app_version="0",
        id="p",
        name="p",
        created_at=NOW,
        updated_at=NOW,
        inputs=Inputs(
            video=VideoInput(path="/v/小法課程.mp4"),
            srt=SrtInput(path="/v/a.srt"),
            outline=OutlineInput(path="/v/o.docx"),
        ),
        output_dir="/v/out",
        media=MediaInfo(duration_ms=DURATION, fps_num=30, width=1280, height=720, vcodec="h264"),
        outline=outline,
        cutlist=cutlist,
    )


def plan(project: Project, keyframes: list[int] | None = None) -> dict[str, RenderSpec]:
    """``keyframes`` 省略時用 0.1 秒一個（下面用到的切點都剛好落在上面）。"""
    if keyframes is None:
        keyframes = list(range(0, DURATION, 100))
    return {s.key: s for s in plan_outputs(project, make_cues(), keyframes)}


def times(spec: RenderSpec) -> list[tuple[float, float]]:
    return [(p.src_start_ms / 1000, p.src_end_ms / 1000) for p in spec.pieces]


def check_invariants(specs) -> None:
    for spec in specs:
        assert spec.pieces
        ordered = sorted(spec.pieces, key=lambda p: p.src_start_ms)
        for a, b in pairwise(ordered):
            assert a.src_end_ms <= b.src_start_ms, (spec.key, a, b)
        if spec.product != Product.HIGHLIGHTS:
            assert ordered == spec.pieces, spec.key
        assert spec.expected_duration_ms == sum(p.src_end_ms - p.src_start_ms for p in spec.pieces)


# ---------------------------------------------------------------------------
# 單元、主軸
# ---------------------------------------------------------------------------


def test_order_titles_and_names():
    specs = plan(make_project())
    assert list(specs) == ["unit:U01", "unit:U02", "axis:A01", "condensed"]  # 精華沒有勾選候選
    assert (specs["unit:U01"].subdir, specs["unit:U01"].filename_stem) == ("單元", "01_第一單元_法服")
    assert specs["unit:U01"].display_title == "第一單元：法服"
    assert (specs["axis:A01"].subdir, specs["axis:A01"].filename_stem) == ("主軸", "主軸01_法服")
    assert specs["condensed"].filename_stem == "小法課程_精簡版"
    assert specs["condensed"].display_title == "小法課程 精簡版"
    assert specs["unit:U01"].subtitle.title_levels == [TitleLevel.UNIT, TitleLevel.ITEM]
    assert specs["axis:A01"].subtitle.title_levels == [TitleLevel.AXIS, TitleLevel.UNIT, TitleLevel.ITEM]
    check_invariants(specs.values())


def test_disabled_product_and_unanalyzed():
    project = make_project()
    project.outputs.products[Product.AXIS_CLIPS] = ProductOutput(enabled=False)
    assert "axis:A01" not in plan(project)
    project.cutlist = None
    with pytest.raises(ValueError):
        plan_outputs(project, make_cues(), None)


def test_unit_clip_excludes_pending_gap():
    spec = plan(make_project())["unit:U01"]
    assert times(spec) == [(0, 60), (70, 100)]
    first = spec.pieces[0]
    assert first.origin_ids == ["S0001", "S0002"]
    assert (first.labels.unit_id, first.labels.item_id, first.labels.axis_id) == ("U01", "U01-01", None)


@pytest.mark.parametrize("decision", [GapDecision.MERGE_PREV, GapDecision.MERGE_NEXT])
def test_unit_clip_merges_gap(decision):
    project = make_project()
    project.cutlist.gaps[0].decision = decision
    spec = plan(project)["unit:U01"]
    assert times(spec) == [(0, 100)]
    assert "G001" in spec.pieces[0].origin_ids


@pytest.mark.parametrize("decision", [GapDecision.DELETE, GapDecision.STANDALONE])
def test_gap_not_in_chapter_clips(decision):
    project = make_project()
    project.cutlist.gaps[0].decision = decision
    assert times(plan(project)["unit:U01"]) == [(0, 60), (70, 100)]


def test_unit_and_item_selection():
    project = make_project()
    project.selections.unit_clips = {"U01-02": False, "U02": False}
    specs = plan(project)
    assert times(specs["unit:U01"]) == [(0, 30), (70, 100)]
    assert "unit:U02" not in specs


def test_unit_without_items_uses_unit_range():
    project = make_project()
    project.outline.units.append(Unit(id="U03", no=3, title="戊", range=trange(122, 148)))
    spec = plan(project)["unit:U03"]
    assert times(spec) == [(120.2, 150)]  # 吸附到句子邊界加緩衝
    assert spec.pieces[0].labels.unit_id == "U03"


def test_small_silent_hole_is_bridged():
    project = make_project()
    project.cutlist.segments[0].snapped = span(0, 29.8)
    assert times(plan(project)["unit:U01"])[0] == (0, 60)


def test_axis_clip_time_order_and_labels():
    spec = plan(make_project())["axis:A01"]
    assert times(spec) == [(29.7, 60), (99.7, 160)]
    assert [(p.labels.axis_id, p.labels.unit_id, p.labels.item_id) for p in spec.pieces] == [
        ("A01", "U01", "U01-02"),
        ("A01", "U02", "U02-01"),
    ]


def test_axis_clip_gap_merge_and_selection():
    project = make_project()
    project.cutlist.gaps[0].decision = GapDecision.MERGE_PREV
    assert times(plan(project)["axis:A01"])[0] == (29.7, 70)

    project.selections.axis_clips = {"U01-02": False}
    assert times(plan(project)["axis:A01"]) == [(99.7, 160)]

    project.selections.axis_clips = {"A01": False}
    assert "axis:A01" not in plan(project)


def test_axis_clip_follows_manual_adjustment():
    project = make_project()
    project.cutlist.segments[1].user = span(40, 60)  # 縮短
    assert times(plan(project)["axis:A01"])[0] == (40, 60)
    project.cutlist.segments[1].user = span(20, 60)  # 延長
    assert times(plan(project)["axis:A01"])[0] == (20, 60)


def test_orphan_segment_is_left_out_with_warning():
    project = make_project()
    project.cutlist.segments[0].flags = ["ORPHAN"]
    spec = plan(project)["unit:U01"]
    assert times(spec)[0] == (30, 60)
    assert any("ORPHAN" in w for w in spec.warnings)


# ---------------------------------------------------------------------------
# 精簡版
# ---------------------------------------------------------------------------


def test_condensed_applies_only_effective_deletions():
    project = make_project()
    project.cutlist.removals = [
        removal(1, 10, 20),  # 靜音未審核：刪
        removal(2, 30, 40, RemovalKind.REPEAT),  # 重複未審核：留
        removal(3, 50, 60, RemovalKind.OFFTOPIC, Decision.APPLY),
        removal(4, 80, 90, RemovalKind.SILENCE, Decision.REJECT),
        removal(5, 120, 130, RemovalKind.MANUAL),  # 手動：未審核也刪
    ]
    spec = plan(project)["condensed"]
    assert times(spec) == [(0, 10), (20, 50), (60, 120), (130, 160)]

    project.settings.heuristics.unreviewed_policy.repeat = PolicyAction.APPLY
    assert times(plan(project)["condensed"])[:3] == [(0, 10), (20, 30), (40, 50)]


def test_condensed_gap_and_selection():
    project = make_project()
    assert times(plan(project)["condensed"]) == [(0, 160)]  # 未決定的空檔預設保留
    project.settings.heuristics.unreviewed_policy.gap = PolicyAction.APPLY
    assert times(plan(project)["condensed"]) == [(0, 60), (70, 160)]
    project.settings.heuristics.unreviewed_policy.gap = PolicyAction.KEEP
    project.cutlist.gaps[0].decision = GapDecision.DELETE
    assert times(plan(project)["condensed"]) == [(0, 60), (70, 160)]
    project.cutlist.gaps[0].decision = GapDecision.STANDALONE
    project.selections.condensed = {"U01-01": False}
    assert times(plan(project)["condensed"]) == [(30, 160)]


# ---------------------------------------------------------------------------
# 精華
# ---------------------------------------------------------------------------


def candidate(n: int, a: float, b: float, selected: bool = True, unit="U01", item=None) -> HighlightCandidate:
    return HighlightCandidate(
        id=f"H{n:03d}", unit_id=unit, item_id=item, span=span(a, b), cue_ids=("C0001", "C0001"), selected=selected
    )


def test_highlights_follow_order_and_never_repeat():
    project = make_project()
    project.highlights.candidates = [
        candidate(1, 10, 20),
        candidate(2, 100, 120, unit="U02", item="U02-01"),
        candidate(3, 40, 50, selected=False),
        candidate(4, 110, 130, unit="U02", item="U02-01"),  # 和 H002 重疊
        candidate(5, 70, 80),  # 不在 order：排最後
    ]
    project.highlights.order = ["H002", "H001", "H003", "H004"]
    spec = plan(project)["highlights"]
    assert times(spec) == [(100, 120), (10, 20), (120, 130), (70, 80)]
    assert [p.origin_ids for p in spec.pieces] == [["H002"], ["H001"], ["H004"], ["H005"]]
    assert spec.pieces[0].labels.axis_id == "A01"
    assert spec.encode == EncodeMode.REENCODE
    assert any("H004" in w for w in spec.warnings)
    check_invariants([spec])


def test_highlights_copy_mode_reordered_overlap_is_merged():
    project = make_project()
    project.outputs.products[Product.HIGHLIGHTS] = ProductOutput(encode=EncodeMode.COPY)
    project.highlights.candidates = [candidate(1, 42, 50), candidate(2, 100, 110), candidate(3, 10, 40)]
    project.highlights.order = ["H001", "H002", "H003"]
    spec = plan(project, every(40))["highlights"]
    assert times(spec) == [(0, 50), (80, 110)]
    assert any("順序" in w for w in spec.warnings)
    check_invariants([spec])


# ---------------------------------------------------------------------------
# copy 模式
# ---------------------------------------------------------------------------


def test_copy_gop8_merges_ineffective_deletions_and_warns():
    project = make_project()
    project.cutlist.removals = [
        removal(1, 20, 23),  # 之後最近的關鍵影格 16 < 20：刪不掉
        removal(2, 40, 58),  # 關鍵影格 56：有效（帶回 56–58）
    ]
    spec = plan(project, every(8))["condensed"]
    assert spec.encode == EncodeMode.COPY
    assert times(spec) == [(0, 40), (56, 160)]
    assert [p.planned_start_ms for p in spec.pieces] == [0, 58_000]
    assert any("1 處刪除未生效：R0001" in w for w in spec.warnings)
    assert any("超過 10%" in w and "重新編碼" in w for w in spec.warnings)
    assert spec.expected_duration_ms == 144_000
    assert (spec.copy_ineffective_count, spec.removal_count) == (1, 2)  # 契約 2.2.0
    check_invariants([spec])


def test_copy_warn_ratio_threshold():
    project = make_project()
    project.cutlist.removals = [removal(1, 20, 23), removal(2, 40, 58)]
    project.settings.encode.copy_ineffective_warn_ratio = 0.5  # 剛好 50% 不算超過
    warnings = plan(project, every(8))["condensed"].warnings
    assert any("未生效" in w for w in warnings)
    assert not any("超過" in w for w in warnings)


def test_copy_leadin_speech_warning():
    project = make_project()
    spec = plan(project, every(8))["unit:U02"]
    assert times(spec) == [(96, 160)]  # 起點 100 → 關鍵影格 96，前一句到 99.5
    assert any("最長 3.5 秒" in w for w in spec.warnings)


def test_copy_without_keyframes_and_reencode_is_exact():
    project = make_project()
    specs = {s.key: s for s in plan_outputs(project, make_cues(), None)}
    assert times(specs["unit:U02"]) == [(100, 160)]
    assert any("關鍵影格" in w for w in specs["unit:U02"].warnings)

    project.outputs.products[Product.UNIT_CLIPS] = ProductOutput(encode=EncodeMode.REENCODE)
    spec = plan(project, every(8))["unit:U02"]
    assert times(spec) == [(100, 160)] and spec.warnings == []


# ---------------------------------------------------------------------------
# 學生版
# ---------------------------------------------------------------------------


def student_project(mode=StudentMode.CUT) -> Project:
    project = make_project()
    project.student.mode = mode
    project.outputs.student_variant = True
    return project


def test_student_cut_removes_item_time_everywhere():
    project = student_project()
    project.highlights.candidates = [candidate(1, 40, 80)]
    specs = plan(project)
    keys = list(specs)
    assert keys[-5:] == [
        "unit:U01:student",
        "unit:U02:student",
        "axis:A01:student",
        "condensed:student",
        "highlights:student",
    ]
    assert times(specs["unit:U01"]) == [(0, 60), (70, 100)]  # 一般版照常
    assert times(specs["unit:U01:student"]) == [(0, 30), (70, 100)]
    assert times(specs["highlights:student"]) == [(60, 80)]
    for key, spec in specs.items():
        if spec.student:
            assert key.endswith(":student")
            assert not intervals.intersect(
                [Span(start_ms=p.src_start_ms, end_ms=p.src_end_ms) for p in spec.pieces], [span(30, 60)]
            )
    spec = specs["unit:U01:student"]
    assert (spec.subdir, spec.filename_stem) == ("學生版/單元", "01_第一單元_法服_學生版")
    assert spec.display_title.endswith("（學生版）")
    check_invariants(specs.values())


def test_student_cut_includes_merged_gap():
    project = student_project()
    project.cutlist.gaps[0].decision = GapDecision.MERGE_PREV
    assert times(plan(project)["condensed:student"]) == [(0, 30), (70, 160)]


def test_student_per_item_and_mark():
    project = student_project(StudentMode.PER_ITEM)
    project.student.per_item = {"U01-01": StudentItemChoice.CUT, "U01-02": StudentItemChoice.KEEP}
    assert times(plan(project)["unit:U01:student"]) == [(30, 60), (70, 100)]

    project.student.mode = StudentMode.MARK
    assert not any(s.student for s in plan(project).values())
    project.student.mode = StudentMode.CUT
    project.outputs.student_variant = False
    assert not any(s.student for s in plan(project).values())


def test_student_keep_overrides_hidden_cut_of_lost_item():
    project = student_project(StudentMode.PER_ITEM)
    lost = next(s for s in project.cutlist.segments if s.item_id == "U01-02")  # 30–60
    project.cutlist.segments.append(lost.model_copy(update={"id": "S0099", "item_id": "U01-91", "flags": [Flag.ORPHAN]}))
    project.student.per_item = {"U01-91": StudentItemChoice.CUT}
    assert times(plan(project)["unit:U01:student"]) == [(0, 30), (70, 100)]  # 沒選保留：照剪
    project.student.per_item["U01-02"] = StudentItemChoice.KEEP
    assert times(plan(project)["unit:U01:student"]) == times(plan(project)["unit:U01"])
    project.student.mode = StudentMode.CUT  # 全部剪掉模式不受影響
    assert times(plan(project)["unit:U01:student"]) == [(0, 30), (70, 100)]


@pytest.mark.parametrize(("a", "b"), [(40, 50), (20, 40)], ids=["merged", "overlap"])
def test_student_keep_does_not_leak_lost_item(a: int, b: int):
    """A 剪、B 保留：A 從 Word 刪掉，B 只是涵蓋或重疊 A（大綱時間不同），A 的區間仍不進學生版。"""
    project = student_project(StudentMode.PER_ITEM)
    project.cutlist.segments.append(seg(99, "U01", "U01-91", a, b, flags=[Flag.ORPHAN]))
    project.student.per_item = {"U01-91": StudentItemChoice.CUT, "U01-02": StudentItemChoice.KEEP}
    specs = [s for s in plan(project).values() if s.student]
    assert specs
    for spec in specs:
        pieces = [Span(start_ms=p.src_start_ms, end_ms=p.src_end_ms) for p in spec.pieces]
        assert not intervals.intersect(pieces, [span(a, b)]), spec.key


def test_student_copy_falls_back_to_reencode_when_keyframe_would_leak():
    project = student_project()
    specs = plan(project, every(8))
    leaked = specs["condensed:student"]  # 60 → 關鍵影格 56 會帶回被剪的內容
    assert leaked.encode == EncodeMode.REENCODE
    assert times(leaked) == [(0, 30), (60, 160)]
    assert any("重新編碼" in w for w in leaked.warnings)
    assert specs["unit:U02:student"].encode == EncodeMode.COPY  # 96 不在剪掉範圍
    # 切點剛好是關鍵影格也不行：copy 的片尾會多帶 2–3 格
    assert plan(project, every(10))["condensed:student"].encode == EncodeMode.REENCODE
    # 沒有關鍵影格資料時無法保證，一律重新編碼
    specs = {s.key: s for s in plan_outputs(project, make_cues(), None)}
    assert specs["condensed:student"].encode == EncodeMode.REENCODE


def test_variant_subdir_and_filenames():
    project = student_project()
    project.student.variant_subdir = "../給學生"
    project.outputs.filename_overrides = {
        "unit:U01": "同名",
        "unit:U02": "同名",
        "unit:U01:student": "a/b?",
    }
    specs = plan(project)
    assert specs["unit:U01"].filename_stem == "同名"
    assert specs["unit:U02"].filename_stem == "同名_2"
    assert specs["unit:U01:student"].filename_stem == "a_b"
    assert specs["unit:U01:student"].subdir == "給學生/單元"
    assert specs["condensed:student"].subdir == "給學生"
    project.outputs.use_subdirs = False
    specs = plan(project)
    assert specs["unit:U01"].subdir == "" and specs["unit:U01:student"].subdir == "給學生"


# ---------------------------------------------------------------------------
# 預估與整體
# ---------------------------------------------------------------------------


def test_estimate_lengths():
    project = student_project()
    estimates = estimate_lengths(project)
    assert list(estimates) == list(Product)
    assert (estimates[Product.UNIT_CLIPS].count, estimates[Product.UNIT_CLIPS].total_ms) == (2, 150_000)
    assert (estimates[Product.AXIS_CLIPS].count, estimates[Product.AXIS_CLIPS].total_ms) == (1, 90_000)
    assert (estimates[Product.CONDENSED].count, estimates[Product.CONDENSED].total_ms) == (1, 160_000)
    assert (estimates[Product.HIGHLIGHTS].count, estimates[Product.HIGHLIGHTS].total_ms) == (0, 0)
    project.cutlist = None
    assert all(e.count == 0 and e.total_ms == 0 for e in estimate_lengths(project).values())


@pytest.fixture(scope="module")
def example():
    project = Project.model_validate_json((EXAMPLES / "project.example.json").read_text("utf-8"))
    cues = [Cue.model_validate(c) for c in json.loads((EXAMPLES / "cues.example.json").read_text("utf-8"))]
    return project, cues


def test_matches_example_render_specs(example):
    project, cues = example
    specs = {s.key: s for s in plan_outputs(project, cues, every(2, project.media.duration_ms))}
    expected = json.loads((EXAMPLES / "render_specs.example.json").read_text("utf-8"))
    for item in expected:
        spec = specs[item["key"]]
        for name in ("product", "student", "display_title", "filename_stem", "subdir", "encode"):
            assert getattr(spec, name) == item[name], (spec.key, name)
        assert [(p.src_start_ms, p.src_end_ms, p.planned_start_ms) for p in spec.pieces] == [
            (p["src_start_ms"], p["src_end_ms"], p["planned_start_ms"]) for p in item["pieces"]
        ], spec.key
        assert spec.expected_duration_ms == item["expected_duration_ms"]
    check_invariants(specs.values())


def test_estimate_lengths_is_fast(example):
    project, _ = example
    assert len(project.outline.units) == 10
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        estimate_lengths(project)
        best = min(best, time.perf_counter() - started)
    assert best < 0.05


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    keyframes=st.lists(st.integers(0, 2_202_000), max_size=300).map(lambda k: sorted({0, *k})),
    mode=st.sampled_from(list(StudentMode)),
    cut_items=st.sets(st.sampled_from(["U01-01", "U02-02", "U08-02", "U09-01", "U10-03"])),
    applied=st.booleans(),
)
def test_invariants_on_example(example, keyframes, mode, cut_items, applied):
    project, cues = example
    project = project.model_copy(deep=True)
    project.student.mode = mode
    project.student.per_item = dict.fromkeys(cut_items, StudentItemChoice.CUT)
    project.outputs.student_variant = True
    project.outputs.products[Product.HIGHLIGHTS] = ProductOutput(encode=EncodeMode.COPY)
    for r in project.cutlist.removals:
        r.decision = Decision.APPLY if applied else Decision.PENDING

    specs = plan_outputs(project, cues, keyframes)
    check_invariants(specs)

    items = {i.id: i for u in project.outline.units for i in u.items}
    cut_ids = {
        StudentMode.CUT: {i for i, item in items.items() if item.student_note},
        StudentMode.PER_ITEM: cut_items,
        StudentMode.MARK: set(),
    }[mode]
    cut = [s.effective for s in project.cutlist.segments if s.item_id in cut_ids]
    for spec in specs:
        if spec.student:
            pieces = [Span(start_ms=p.src_start_ms, end_ms=p.src_end_ms) for p in spec.pieces]
            assert not intervals.intersect(pieces, cut), spec.key


def test_reencode_has_no_ineffective_deletions():
    project = make_project()
    project.cutlist.removals = [removal(1, 20, 23), removal(2, 40, 58)]
    project.outputs.products[Product.CONDENSED].encode = EncodeMode.REENCODE
    spec = plan(project, every(8))["condensed"]
    assert (spec.copy_ineffective_count, spec.removal_count) == (0, 2)


def test_student_warns_when_annotated_item_cannot_be_cut():
    project = student_project()
    item = project.outline.units[0].items[1]
    item.ranges = []
    project.cutlist.segments = [s for s in project.cutlist.segments if s.item_id != item.id]
    specs = plan(project)
    assert any("沒有時間" in w and item.title in w for w in specs["condensed:student"].warnings)
    assert any("沒有時間" in w for w in specs["unit:U01:student"].warnings)
    assert specs["unit:U02:student"].warnings == [] and specs["condensed"].warnings == []


def test_student_per_item_warns_about_undecided_and_unannotated():
    project = student_project(StudentMode.PER_ITEM)
    project.student.per_item = {"U01-01": StudentItemChoice.CUT}
    text = "\n".join(plan(project)["condensed:student"].warnings)
    assert "還沒決定" in text and "沒有學生版編註" in text
    project.student.per_item = {"U01-02": StudentItemChoice.KEEP}
    assert plan(project)["condensed:student"].warnings == []


def test_student_cut_takes_whole_overlap():
    """重疊區在一般版判給前一段，學生版仍一律剪掉。"""
    project = student_project()
    cut = next(s for s in project.cutlist.segments if s.item_id == "U01-02")
    cut.snapped = span(35, 60)
    cut.overlap = [OverlapInfo(with_="S0001", original=span(25, 35), boundary_ms=35_000, assigned="other")]
    assert times(plan(project)["condensed:student"])[0] == (0, 25)
    cut.user = span(40, 60)  # 使用者自己調過範圍：照使用者的
    assert times(plan(project)["condensed:student"])[0] == (0, 40)


def test_student_cut_when_adjusted_back_to_auto():
    """切點調過又調回原位視同沒調過；真的不同才照使用者的範圍。"""
    project = student_project()
    cut = next(s for s in project.cutlist.segments if s.item_id == "U01-02")
    cut.snapped = span(35, 60)
    cut.overlap = [OverlapInfo(with_="S0001", original=span(25, 35), boundary_ms=35_000, assigned="other")]
    untouched = times(plan(project)["condensed:student"])
    cut.user = span(35, 60)
    assert times(plan(project)["condensed:student"]) == untouched
    assert untouched[0] == (0, 25)
    cut.user = span(35, 59)
    assert times(plan(project)["condensed:student"])[0] == (0, 35)


def test_student_cut_adds_new_time_of_locked_segment():
    project = student_project()
    cut = next(s for s in project.cutlist.segments if s.item_id == "U01-02")
    cut.user, cut.locked = span(30, 60), True
    project.outline.units[0].items[1].ranges = [trange(30, 80)]
    assert not intervals.intersect(
        [Span(start_ms=p.src_start_ms, end_ms=p.src_end_ms) for p in plan(project)["condensed:student"].pieces], [span(30, 80)]
    )


def test_highlights_drop_only_applied_removals():
    project = make_project()
    project.highlights.candidates = [candidate(1, 10, 50)]
    project.cutlist.removals = [
        removal(1, 20, 23, decision=Decision.APPLY),
        removal(2, 25, 28),  # 待定靜音
        removal(3, 30, 32, RemovalKind.RESTART),  # 待定口誤
        removal(4, 35, 37, RemovalKind.MANUAL),  # 待定手動
        removal(5, 40, 42, decision=Decision.REJECT),
    ]
    spec = plan(project)["highlights"]
    assert times(spec) == [(10, 20), (23, 50)]
    first, second = spec.pieces
    assert (first.labels, first.origin_ids) == (second.labels, second.origin_ids)
    assert not any("扣掉" in w for w in spec.warnings)

    # 整段扣光：有提示；同一刪除可以跨兩個候選
    project.highlights.candidates = [candidate(1, 10, 20), candidate(2, 25, 35), candidate(3, 40, 50)]
    project.cutlist.removals = [removal(1, 15, 36, decision=Decision.APPLY)]
    spec = plan(project)["highlights"]
    assert times(spec) == [(10, 15), (40, 50)]
    assert "精華片段 H002 的內容已全部被你套用的刪除扣掉，沒有輸出" in spec.warnings
    project.cutlist.removals = [removal(1, 0, 60, decision=Decision.APPLY)]
    assert "highlights" not in plan(project)

    # 學生版剪除和已套用的刪除同時生效
    project = student_project()
    project.highlights.candidates = [candidate(1, 40, 80)]
    project.cutlist.removals = [removal(1, 65, 67, decision=Decision.APPLY)]
    assert times(plan(project)["highlights:student"]) == [(60, 65), (67, 80)]


@pytest.mark.parametrize(
    ("start", "cut", "keyframes", "decision", "expected"),
    [
        (10.3, (9.9, 10.2), every(3), Decision.APPLY, EncodeMode.REENCODE),  # 關鍵影格 9 會帶回
        (10.3, (5, 6), every(3), Decision.APPLY, EncodeMode.COPY),
        (12, (11, 12), every(3), Decision.APPLY, EncodeMode.COPY),  # 起點就是關鍵影格
        (12, (20.2, 21), every(3), Decision.APPLY, EncodeMode.REENCODE),  # copy 片尾多帶
        (12, (100, 101), every(3), Decision.APPLY, EncodeMode.COPY),
        (12, (100, 101), None, Decision.APPLY, EncodeMode.REENCODE),
        (10.3, (9.9, 10.2), every(3), Decision.PENDING, EncodeMode.COPY),
    ],
)
def test_highlights_copy_never_brings_back_applied_removals(start, cut, keyframes, decision, expected):
    project = make_project()
    project.highlights.candidates = [candidate(1, start, 20)]
    project.cutlist.removals = [removal(1, *cut, decision=decision)]
    for product in (Product.HIGHLIGHTS, Product.CONDENSED):
        project.outputs.products[product] = ProductOutput(encode=EncodeMode.COPY)
    specs = {s.key: s for s in plan_outputs(project, make_cues(), keyframes)}
    spec = specs["highlights"]
    assert spec.encode == expected
    assert any("已套用刪除" in w for w in spec.warnings) == (expected == EncodeMode.REENCODE)
    assert specs["condensed"].encode == EncodeMode.COPY  # 精簡版不受影響


def test_highlight_cut_inside_sentence_is_reported():
    project = make_project()
    project.highlights.candidates = [candidate(1, 40, 80)]
    project.highlights.candidates[0].user = span(43, 80)
    assert any("句子中間" in w for w in plan(project)["highlights"].warnings)


def test_highlight_axis_comes_from_the_most_overlapping_segment():
    project = make_project()
    project.highlights.candidates = [
        candidate(1, 28, 55),  # 沒有細項：大半在 A01 的 S0002
        candidate(2, 5, 32),  # 大半在沒有主軸的 S0001
    ]
    pieces = plan(project)["highlights"].pieces
    assert {p.origin_ids[0]: p.labels.axis_id for p in pieces} == {"H001": "A01", "H002": None}
