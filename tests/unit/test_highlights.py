"""T22 精華候選產生。

兩組資料：``contracts/examples``（範例專案）與合成課程（``make_all.py --skip-video`` 產生的
docx／SRT）。T20 平行開發中，合成資料的 Cutlist 在這裡用大綱時間直接組出最小版本。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings as hyp_settings, strategies as st

from smartcut.core.highlights import MAX_WINDOW_MS, MIN_WINDOW_MS, build_highlight_candidates
from smartcut.core.models import (
    Cue,
    Cutlist,
    Decision,
    Flag,
    HighlightCandidate,
    HighlightSettings,
    Item,
    OutlineSource,
    OutlineTree,
    Removal,
    RemovalKind,
    RemovalSource,
    Segment,
    Span,
    TimeRange,
    Unit,
)
from smartcut.core.outline_parser import parse_outline
from smartcut.core.snap import assert_no_mid_cue, build_groups, snap_span
from smartcut.core.srt import read_srt

GEN = Path(__file__).resolve().parents[1] / "fixtures" / "gen" / "make_all.py"


def seg(n: int, unit_id: str, item_id: str | None, start: int, end: int, **extra) -> Segment:
    span = Span(start_ms=start, end_ms=end)
    return Segment(id=f"S{n:04d}", unit_id=unit_id, item_id=item_id, outline=span, snapped=span, **extra)


def cutlist_of(segments: list[Segment], removals: list[Removal] | None = None) -> Cutlist:
    return Cutlist(
        generator_version="test",
        generated_at="2026-12-24T00:00:00+08:00",
        params_hash="x",
        segments=segments,
        removals=removals or [],
    )


def minimal_cutlist(outline: OutlineTree, cues: list[Cue]) -> Cutlist:
    """每個細項時間段一個 Segment（沒有時間就用單元範圍），吸附後裁掉和前一段的重疊。"""
    groups = build_groups(cues)
    raw = []
    for unit in outline.units:
        ranges = [(i.id, r) for i in unit.items for r in i.ranges] or ([(None, unit.range)] if unit.range else [])
        raw += [(r.start_ms, r.end_ms, unit.id, item_id) for item_id, r in ranges]
    segments, prev_end = [], 0
    for n, (start, end, unit_id, item_id) in enumerate(sorted(raw, key=lambda x: x[:2]), start=1):
        span = snap_span(Span(start_ms=start, end_ms=end), groups, 300, 500)
        a = max(span.start_ms, prev_end)
        segments.append(seg(n, unit_id, item_id, a, max(a, span.end_ms)))
        prev_end = segments[-1].snapped.end_ms
    return cutlist_of(segments)


def check_invariants(result: list[HighlightCandidate], cues: list[Cue]) -> None:
    groups = build_groups(cues)
    points = [p for c in result for p in (c.span.start_ms, c.span.end_ms)]
    assert assert_no_mid_cue(points, groups) == []
    assert [c.id for c in result] == [f"H{n:03d}" for n in range(1, len(result) + 1)]
    for a, b in zip(result, result[1:]):
        assert a.span.end_ms <= b.span.start_ms
    by_id = {c.id: c for c in cues}
    for c in result:
        first, last = c.cue_ids
        assert c.span.start_ms <= by_id[first].start_ms
        assert by_id[last].end_ms <= c.span.end_ms
        assert 0.0 <= c.score <= 1.0
        assert c.reason
        assert c.user is None and c.source == "heuristic"


def pool_ratio(result: list[HighlightCandidate], target_ms: int = 420_000) -> float:
    return sum(c.span.duration_ms for c in result) / target_ms


def units_with_cues(cutlist: Cutlist, cues: list[Cue]) -> set[str]:
    return {
        s.unit_id
        for s in cutlist.segments
        if any(s.effective.start_ms <= (c.start_ms + c.end_ms) // 2 < s.effective.end_ms for c in cues)
    }


def check_acceptance(result, cutlist, cues, settings) -> None:
    check_invariants(result, cues)
    assert 1.4 <= pool_ratio(result, settings.target_ms) <= 1.6
    assert {c.unit_id for c in result} == units_with_cues(cutlist, cues)
    assert all(MIN_WINDOW_MS <= c.span.duration_ms <= MAX_WINDOW_MS for c in result)
    selected = sum(c.span.duration_ms for c in result if c.selected)
    assert settings.min_ms <= selected <= settings.max_ms
    assert abs(selected - settings.target_ms) <= MIN_WINDOW_MS


# ---------------------------------------------------------------------------
# 範例專案
# ---------------------------------------------------------------------------


def test_example_project_acceptance(example_project, example_cues) -> None:
    p = example_project
    settings = HighlightSettings()
    result = build_highlight_candidates(p.outline, p.cutlist, example_cues, settings)
    check_acceptance(result, p.cutlist, example_cues, settings)
    assert len(units_with_cues(p.cutlist, example_cues)) == 10
    items = {i.id: u.id for u in p.outline.units for i in u.items}
    for c in result:
        assert c.item_id is None or items[c.item_id] == c.unit_id


def test_deterministic_and_input_not_modified(example_project, example_cues) -> None:
    p = example_project
    before = p.model_dump()
    a = build_highlight_candidates(p.outline, p.cutlist, example_cues, HighlightSettings())
    b = build_highlight_candidates(p.outline, p.cutlist, list(reversed(example_cues)), HighlightSettings())
    assert a == b
    assert p.model_dump() == before


@pytest.mark.parametrize("target", [300_000, 360_000, 480_000, 600_000])
def test_pool_follows_target(example_project, example_cues, target) -> None:
    settings = HighlightSettings(target_ms=target)
    result = build_highlight_candidates(example_project.outline, example_project.cutlist, example_cues, settings)
    check_acceptance(result, example_project.cutlist, example_cues, settings)


def test_pool_factor(example_project, example_cues) -> None:
    settings = HighlightSettings(pool_factor=2.0)
    result = build_highlight_candidates(example_project.outline, example_project.cutlist, example_cues, settings)
    assert 1.9 <= pool_ratio(result) <= 2.1


def test_allocation_follows_unit_length(example_project, example_cues) -> None:
    p = example_project
    result = build_highlight_candidates(p.outline, p.cutlist, example_cues, HighlightSettings())
    per_unit: dict[str, int] = {}
    for c in result:
        per_unit[c.unit_id] = per_unit.get(c.unit_id, 0) + c.span.duration_ms
    lengths = {
        u: sum(s.effective.duration_ms for s in p.cutlist.segments if s.unit_id == u) for u in per_unit
    }
    longest, shortest = max(lengths, key=lengths.get), min(lengths, key=lengths.get)
    assert per_unit[longest] > per_unit[shortest]


def test_excluded_segments_give_no_candidates(example_project, example_cues) -> None:
    """呼叫端依 selections 濾掉 Segment 後，該範圍不再出現候選。"""
    p = example_project
    cutlist = cutlist_of([s for s in p.cutlist.segments if s.unit_id != "U03" and s.item_id != "U01-04"])
    result = build_highlight_candidates(p.outline, cutlist, example_cues, HighlightSettings())
    check_invariants(result, example_cues)
    assert "U03" not in {c.unit_id for c in result}
    assert "U01-04" not in {c.item_id for c in result}
    excluded = [s.effective for s in p.cutlist.segments if s.unit_id == "U03" or s.item_id == "U01-04"]
    for c in result:
        for e in excluded:
            assert min(c.span.end_ms, e.end_ms) - max(c.span.start_ms, e.start_ms) <= 800


def test_orphan_segments_are_skipped(example_project, example_cues) -> None:
    p = example_project
    cutlist = p.cutlist.model_copy(deep=True)
    for s in cutlist.segments:
        if s.unit_id == "U02":
            s.flags = [Flag.ORPHAN]
    result = build_highlight_candidates(p.outline, cutlist, example_cues, HighlightSettings())
    assert "U02" not in {c.unit_id for c in result}


def test_unit_without_cues(example_project, example_cues) -> None:
    p = example_project
    cues = [c for c in example_cues if not 370_000 <= c.start_ms < 570_000]  # U02 沒有字幕
    result = build_highlight_candidates(p.outline, p.cutlist, cues, HighlightSettings())
    check_invariants(result, cues)
    assert "U02" not in {c.unit_id for c in result}
    assert {c.unit_id for c in result} == units_with_cues(p.cutlist, cues)


def test_empty_inputs(example_project, example_cues) -> None:
    p = example_project
    assert build_highlight_candidates(p.outline, p.cutlist, [], HighlightSettings()) == []
    assert build_highlight_candidates(p.outline, cutlist_of([]), example_cues, HighlightSettings()) == []


# ---------------------------------------------------------------------------
# 刪除範圍
# ---------------------------------------------------------------------------


def _removal(span: Span, kind: RemovalKind, decision: Decision) -> Removal:
    return Removal(id="R0001", kind=kind, span=span, reason="測試", source=RemovalSource.HEURISTIC, decision=decision)


def _overlaps(c: HighlightCandidate, span: Span) -> bool:
    return c.span.start_ms < span.end_ms and span.start_ms < c.span.end_ms


@pytest.mark.parametrize(
    "kind,decision",
    [
        (RemovalKind.OFFTOPIC, Decision.APPLY),
        (RemovalKind.RESTART, Decision.APPLY),
        (RemovalKind.MANUAL, Decision.PENDING),
    ],
)
def test_applied_removals_are_skipped(example_project, example_cues, kind, decision) -> None:
    p = example_project
    base = build_highlight_candidates(p.outline, p.cutlist, example_cues, HighlightSettings())
    victim = max(base, key=lambda c: c.score)
    cue = next(c for c in example_cues if c.id == victim.cue_ids[0])
    span = Span(start_ms=cue.start_ms, end_ms=cue.end_ms)
    cutlist = p.cutlist.model_copy(deep=True)
    cutlist.removals = [_removal(span, kind, decision)]
    result = build_highlight_candidates(p.outline, cutlist, example_cues, HighlightSettings())
    check_invariants(result, example_cues)
    assert not any(_overlaps(c, span) for c in result)


def test_rejected_removal_is_ignored(example_project, example_cues) -> None:
    p = example_project
    clean = p.cutlist.model_copy(deep=True)
    clean.removals = []
    base = build_highlight_candidates(p.outline, clean, example_cues, HighlightSettings())
    rejected = clean.model_copy(deep=True)
    rejected.removals = [_removal(base[0].span, RemovalKind.OFFTOPIC, Decision.REJECT)]
    assert build_highlight_candidates(p.outline, rejected, example_cues, HighlightSettings()) == base


def test_pending_junk_lowers_score(example_project, example_cues) -> None:
    p = example_project
    clean = p.cutlist.model_copy(deep=True)
    clean.removals = []
    base = build_highlight_candidates(p.outline, clean, example_cues, HighlightSettings())
    victim = max(base, key=lambda c: c.score)
    cue = next(c for c in example_cues if c.id == victim.cue_ids[0])
    dirty = clean.model_copy(deep=True)
    dirty.removals = [_removal(Span(start_ms=cue.start_ms, end_ms=cue.end_ms), RemovalKind.OFFTOPIC, Decision.PENDING)]
    result = build_highlight_candidates(p.outline, dirty, example_cues, HighlightSettings())
    for c in result:
        if c.span == victim.span:
            assert c.score < victim.score
            assert "待確認" in c.reason


# ---------------------------------------------------------------------------
# 手工資料：評分、退路
# ---------------------------------------------------------------------------


def small_outline(*units: tuple[str, str, str]) -> OutlineTree:
    """``(單元標題, 核心, 細項標題)``，每單元一個細項。"""
    return OutlineTree(
        parser_version="t",
        source=OutlineSource(path="x.docx", sha1="0" * 40, parsed_at="2026-12-24T00:00:00+08:00"),
        units=[
            Unit(
                id=f"U{n:02d}",
                no=n,
                title=title,
                core=core,
                items=[Item(id=f"U{n:02d}-01", no=1, title=item, ranges=[TimeRange(start_ms=0, end_ms=1)])],
            )
            for n, (title, core, item) in enumerate(units, start=1)
        ],
    )


def make_cues(texts: list[str], start: int = 0, length: int = 4_000, gap: int = 500, first_no: int = 1) -> list[Cue]:
    return [
        Cue(
            id=f"C{first_no + i:04d}",
            srt_index=first_no + i,
            start_ms=start + i * (length + gap),
            end_ms=start + i * (length + gap) + length,
            text=t,
        )
        for i, t in enumerate(texts)
    ]


FILLER = "今天天氣很好大家喝個茶"


def test_keyword_passage_ranks_first() -> None:
    outline = small_outline(("法器認識", "學會擲杯請示", "聖杯笑杯的判讀"))
    texts = [FILLER] * 40
    texts[20:26] = ["擲杯請示的時候要專心", "一正一反就是聖杯", "兩個正面是笑杯", "判讀要看清楚", "聖杯表示同意", "笑杯要再請示"]
    cues = make_cues(texts)
    cutlist = cutlist_of([seg(1, "U01", "U01-01", 0, cues[-1].end_ms)])
    settings = HighlightSettings(target_ms=40_000, min_ms=20_000, max_ms=90_000)
    result = build_highlight_candidates(outline, cutlist, cues, settings)
    check_invariants(result, cues)
    best = max(result, key=lambda c: c.score)
    assert best.selected
    assert best.cue_ids[0] <= "C0022" and best.cue_ids[1] >= "C0023"
    assert "聖杯" in best.reason and "細項「聖杯笑杯的判讀」" in best.reason


def test_short_unit_still_gets_a_candidate() -> None:
    outline = small_outline(("甲單元", "甲重點", "甲細項"), ("乙單元", "乙重點", "乙細項"))
    long = make_cues([FILLER] * 60)
    short = make_cues(["乙重點很短"] * 2, start=long[-1].end_ms + 20_000, first_no=61)
    cues = long + short
    cutlist = cutlist_of(
        [
            seg(1, "U01", "U01-01", 0, long[-1].end_ms),
            seg(2, "U02", "U02-01", short[0].start_ms, short[-1].end_ms),
        ]
    )
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings(target_ms=60_000, min_ms=0))
    check_invariants(result, cues)
    only = [c for c in result if c.unit_id == "U02"]
    assert len(only) == 1
    assert only[0].cue_ids == ("C0061", "C0062")
    assert "不足 20 秒" in only[0].reason


def test_touching_cues_can_be_split() -> None:
    """字幕首尾相接的各算一句，整串可以切成數段，每段在長度上限內。"""
    outline = small_outline(("甲單元", "甲重點", "甲細項"))
    cues = make_cues([FILLER] * 40, gap=0)
    cutlist = cutlist_of([seg(1, "U01", None, 0, cues[-1].end_ms)])
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings())
    check_invariants(result, cues)
    assert len(result) > 1
    assert all(MIN_WINDOW_MS <= c.span.duration_ms <= MAX_WINDOW_MS for c in result)


def test_unit_entirely_removed_still_gets_a_candidate() -> None:
    outline = small_outline(("甲單元", "甲重點", "甲細項"))
    cues = make_cues([FILLER] * 10)
    end = cues[-1].end_ms
    cutlist = cutlist_of(
        [seg(1, "U01", "U01-01", 0, end)],
        [_removal(Span(start_ms=0, end_ms=end), RemovalKind.OFFTOPIC, Decision.APPLY)],
    )
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings(min_ms=0))
    check_invariants(result, cues)
    assert result and result[0].unit_id == "U01"


def test_long_silent_gap_is_not_spanned() -> None:
    outline = small_outline(("甲單元", "甲重點", "甲細項"))
    a = make_cues([FILLER] * 8)
    b = make_cues([FILLER] * 8, start=a[-1].end_ms + 60_000, first_no=9)
    cues = a + b
    cutlist = cutlist_of([seg(1, "U01", "U01-01", 0, b[-1].end_ms)])
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings(min_ms=0))
    check_invariants(result, cues)
    assert not any(c.span.start_ms < a[-1].end_ms and c.span.end_ms > b[0].start_ms for c in result)


def test_many_units_small_target_keeps_coverage() -> None:
    outline = small_outline(*[(f"第{n}單元", "重點", "細項") for n in range(8)])
    cues = make_cues([FILLER] * 160)
    size = 20 * 4_500
    cutlist = cutlist_of([seg(n + 1, f"U{n + 1:02d}", None, n * size, (n + 1) * size) for n in range(8)])
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings(target_ms=60_000, min_ms=0))
    check_invariants(result, cues)
    assert {c.unit_id for c in result} == {f"U{n:02d}" for n in range(1, 9)}
    assert len(result) == 8
    assert all(c.span.duration_ms <= 30_000 for c in result)


def test_two_hour_lecture_is_fast() -> None:
    outline = small_outline(*[(f"第{n}單元", "法服組成與禮儀", "壇場佈置") for n in range(10)])
    cues = make_cues(["法服的組成跟壇場佈置都要注意"] * 2400, length=2_500)
    size = 240 * 3_000
    cutlist = cutlist_of([seg(n + 1, f"U{n + 1:02d}", None, n * size, (n + 1) * size) for n in range(10)])
    started = time.perf_counter()
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings())
    assert time.perf_counter() - started < 10
    check_invariants(result, cues)
    assert 1.4 <= pool_ratio(result) <= 1.6


@hyp_settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.lists(
        st.tuples(st.integers(0, 12_000), st.integers(0, 15_000)),  # (與前一句的空白, 長度)
        min_size=1,
        max_size=80,
    ),
    st.integers(1, 4),
    st.integers(10_000, 600_000),
)
def test_random_cues_keep_invariants(shape, n_units, target) -> None:
    cues, t = [], 0
    for n, (gap, length) in enumerate(shape, start=1):
        t += gap
        cues.append(Cue(id=f"C{n:04d}", srt_index=n, start_ms=t, end_ms=t + length, text=f"句子{n % 7}"))
        t += length
    outline = small_outline(*[(f"單元{n}", "句子", "細項") for n in range(n_units)])
    step = t // n_units + 1
    cutlist = cutlist_of([seg(n + 1, f"U{n + 1:02d}", None, n * step, (n + 1) * step) for n in range(n_units)])
    result = build_highlight_candidates(outline, cutlist, cues, HighlightSettings(target_ms=target, min_ms=0))
    check_invariants(result, cues)
    # 覆蓋以「句子組」為單位：重疊的字幕是同一句，只能算在一個單元
    groups = [
        Cue(id="C0001", srt_index=1, start_ms=g.start_ms, end_ms=g.end_ms, text="x")
        for g in build_groups(cues)
        if g.end_ms > g.start_ms
    ]
    assert units_with_cues(cutlist, groups) <= {c.unit_id for c in result}


# ---------------------------------------------------------------------------
# 合成課程（docx＋SRT）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory) -> tuple[OutlineTree, list[Cue]]:
    out = tmp_path_factory.mktemp("t22_fixtures")
    subprocess.run(
        [sys.executable, str(GEN), "--skip-video", "--cache-dir", str(out)], check=True, capture_output=True
    )
    cues, _ = read_srt(next(out.glob("*.srt")))
    return parse_outline(out / "outline.docx"), cues


def test_synthetic_lesson_acceptance(synthetic) -> None:
    outline, cues = synthetic
    cutlist = minimal_cutlist(outline, cues)
    settings = HighlightSettings()
    result = build_highlight_candidates(outline, cutlist, cues, settings)
    check_acceptance(result, cutlist, cues, settings)
    assert {c.unit_id for c in result} == {u.id for u in outline.units}
    with_keywords = sum("關鍵詞" in c.reason and "未命中" not in c.reason for c in result)
    assert with_keywords >= 0.8 * len(result)


def test_default_selection_covers_more_units_first(synthetic) -> None:
    """需求 5.5「從各單元挑核心段落」：預設勾選先從各單元各取一段，再依分數補足。"""
    outline, cues = synthetic
    cutlist = minimal_cutlist(outline, cues)
    settings = HighlightSettings()
    result = build_highlight_candidates(outline, cutlist, cues, settings)
    chosen = [c for c in result if c.selected]
    covered = {c.unit_id for c in chosen}
    total = sum(c.span.duration_ms for c in chosen)
    assert len(covered) >= 8
    assert abs(total - settings.target_ms) <= 30_000
