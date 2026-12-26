"""T20 剪輯清單建構器測試。

合成資料：大綱由 T01 產生器寫出 docx 再用 ``outline_parser.parse_outline`` 解析；字幕由產生器寫出 SRT 再用
``srt.read_srt`` 讀入；靜音直接取 ``tests/fixtures/expected/media.json``（不需要影片）。
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

from smartcut.core.cutlist import GENERATOR_VERSION, apply_edit, build_cutlist, rebuild_gaps, refresh_with_cues
from smartcut.core.glossary import Glossary
from smartcut.core.models import (
    CourseInfo,
    Cue,
    Cutlist,
    Decision,
    Flag,
    GapDecision,
    GapEditOp,
    GapPatch,
    IssueSeverity,
    Item,
    MatchMethod,
    MatchVerdict,
    MediaInfo,
    OutlineSource,
    OutlineTree,
    Project,
    Removal,
    RemovalAddOp,
    RemovalCreate,
    RemovalEditOp,
    RemovalKind,
    RemovalPatch,
    RemovalSource,
    SegmentEditOp,
    SegmentPatch,
    Settings,
    Span,
    TimeRange,
    Unit,
)
from smartcut.core.outline_parser import parse_outline
from smartcut.core.snap import assert_no_mid_cue, build_groups
from smartcut.core.srt import read_srt

REPO = Path(__file__).resolve().parents[2]
GEN_DIR = REPO / "tests" / "fixtures" / "gen"
EXPECTED_DIR = REPO / "tests" / "fixtures" / "expected"


def _expected(name: str) -> dict:
    return json.loads((EXPECTED_DIR / f"{name}.json").read_text(encoding="utf-8"))


MEDIA = _expected("media")
TRANSCRIPT = _expected("transcript")
OUTLINE = _expected("outline")


# ---------------------------------------------------------------- 合成資料


@pytest.fixture(scope="module")
def synth(tmp_path_factory: pytest.TempPathFactory):
    """(outline, cues, media, silences)：docx 與 SRT 都經過 T10／T11 的正式讀取路徑。"""
    out = tmp_path_factory.mktemp("t20")
    sys.path.insert(0, str(GEN_DIR))
    try:
        gen = importlib.import_module("make_outline_docx")
        scenario = importlib.import_module("scenario")
        gen.build(out / "outline.docx")
        (out / "transcript.srt").write_text(scenario.render_srt(scenario.build_cues()), encoding="utf-8")
    finally:
        sys.path.remove(str(GEN_DIR))
    outline = parse_outline(out / "outline.docx", MEDIA["duration_ms"])
    cues, _ = read_srt(out / "transcript.srt")
    assert len(cues) == TRANSCRIPT["cue_count"]
    media = MediaInfo(
        duration_ms=MEDIA["duration_ms"], fps_num=MEDIA["fps"], width=MEDIA["width"], height=MEDIA["height"], vcodec="h264"
    )
    silences = [Span(start_ms=s["start_ms"], end_ms=s["end_ms"]) for s in MEDIA["silences"]]
    return outline, cues, media, silences


@pytest.fixture(scope="module")
def built(synth) -> Cutlist:
    outline, cues, media, silences = synth
    return build_cutlist(outline, cues, media, silences, Settings())


def _cue(cues, srt_index: int) -> Cue:
    return next(c for c in cues if c.srt_index == srt_index)


def _seg(cl: Cutlist, item_id: str, range_index: int = 0):
    return next(s for s in cl.segments if s.item_id == item_id and s.range_index == range_index)


def _cut_points(cl: Cutlist) -> list[int]:
    pts = [p for s in cl.segments for p in (s.effective.start_ms, s.effective.end_ms)]
    pts += [p for g in cl.gaps for p in (g.span.start_ms, g.span.end_ms)]
    pts += [p for r in cl.removals for p in (r.span.start_ms, r.span.end_ms)]
    return pts


def _strip_time(cl: Cutlist) -> dict:
    data = cl.model_dump(mode="json")
    data.pop("generated_at")
    return data


# ---------------------------------------------------------------- 驗收：切點


def test_every_cut_point_passes_no_mid_cue(synth, built):
    _, cues, _, _ = synth
    groups = build_groups(cues)
    assert built.generator_version == GENERATOR_VERSION
    assert len(built.segments) == sum(len(it.ranges) for u in synth[0].units for it in u.items)
    assert assert_no_mid_cue(_cut_points(built), groups) == []


def test_outline_times_inside_a_cue_are_snapped_outward(synth, built):
    _, cues, _, _ = synth
    points = {p for s in built.segments for p in (s.snapped.start_ms, s.snapped.end_ms)}
    for case in TRANSCRIPT["outline_times_inside_a_cue"]:
        cue = _cue(cues, case["srt_index"])
        assert case["time_ms"] not in points
        # 那句字幕一定完整落在某一段之內
        owners = [s for s in built.segments if s.snapped.start_ms <= cue.start_ms and cue.end_ms <= s.snapped.end_ms]
        assert owners, case


def test_segments_have_cue_ids_and_ids_in_time_order(built):
    ids = [s.id for s in built.segments]
    assert ids == [f"S{i:04d}" for i in range(1, len(ids) + 1)]
    starts = [s.snapped.start_ms for s in built.segments]
    assert starts == sorted(starts)
    for s in built.segments:
        assert s.cue_ids is not None and Flag.NO_CUES not in s.flags
        assert s.snapped.start_ms <= s.snapped.end_ms
    # 段落之間不重疊（重疊都已分配）
    for a, b in zip(built.segments, built.segments[1:]):
        assert a.snapped.end_ms <= b.snapped.start_ms


def test_axis_ids_follow_axis_ranges(built):
    assert _seg(built, "U01-01").axis_ids == []  # 主軸 01 只取第一單元 00:00:38–00:01:52
    assert _seg(built, "U01-02").axis_ids == ["A01"]
    assert _seg(built, "U06-02").axis_ids == ["A05"]
    assert _seg(built, "U09-04").axis_ids == ["A01"]


# ---------------------------------------------------------------- 驗收：第六／七單元重疊


def test_unit6_unit7_overlap_assigned_to_one_side_and_annotated(synth, built):
    outline, cues, _, _ = synth
    a, b = _seg(built, "U06-02"), _seg(built, "U07-01")
    cue = _cue(cues, TRANSCRIPT["overlap_cues"][0]["srt_index"])
    # 重疊句完整交集兩邊相同 → 平手判給較早的第六單元
    assert a.snapped.start_ms <= cue.start_ms and cue.end_ms <= a.snapped.end_ms
    assert not (b.snapped.start_ms < cue.end_ms and cue.start_ms < b.snapped.end_ms)
    assert a.snapped.end_ms == b.snapped.start_ms
    nxt = _cue(cues, TRANSCRIPT["overlap_cues"][0]["srt_index"] + 1)
    assert a.snapped.end_ms == (cue.end_ms + nxt.start_ms) // 2  # 兩組句子之間空白的中點
    assert Flag.OVERLAP_TRIMMED in a.flags and Flag.OVERLAP_TRIMMED in b.flags
    (oa,), (ob,) = a.overlap, b.overlap
    assert (oa.with_, oa.assigned, ob.with_, ob.assigned) == (b.id, "self", a.id, "other")
    assert oa.boundary_ms == ob.boundary_ms == a.snapped.end_ms
    assert oa.original.start_ms < cue.start_ms and cue.end_ms < oa.original.end_ms
    dumped = a.model_dump(mode="json")
    assert dumped["overlap"][0]["with"] == b.id

    outline_issue = next(oi for oi in outline.outline_issues if oi.kind == "overlap")
    issue = next(i for i in built.issues if i.code == "OVERLAP_ASSIGNED" and a.id in i.refs and b.id in i.refs)
    assert outline_issue.id in issue.refs
    assert "第六單元細項 2" in issue.message and "判給第六單元細項 2" in issue.message and "平手" in issue.message


# ---------------------------------------------------------------- 驗收：空檔


def test_gaps_carry_subtitle_text(synth, built):
    _, cues, _, _ = synth
    by_id = {c.id: c for c in cues}
    assert built.gaps, "合成資料有未涵蓋的段落"
    for g in built.gaps:
        assert g.cue_ids and g.decision == GapDecision.PENDING
        assert g.text == "\n".join(by_id[c].text for c in g.cue_ids)
        for cid in g.cue_ids:
            c = by_id[cid]
            assert g.span.start_ms <= c.start_ms and c.end_ms <= g.span.end_ms
        for s in built.segments:
            assert g.span.end_ms <= s.snapped.start_ms or s.snapped.end_ms <= g.span.start_ms
        issue = next(i for i in built.issues if i.code == "GAP_PENDING" and i.refs == [g.id])
        assert issue.severity == IssueSeverity.PENDING
    # 大綱的空檔（含字幕者）都有對應的 Gap
    for exp in OUTLINE["gaps"]:
        inside = [c for c in cues if c.start_ms >= exp["start_ms"] and c.end_ms <= exp["end_ms"]]
        if not inside:
            continue
        gap = next(g for g in built.gaps if g.span.start_ms <= exp["start_ms"] + 1000 and exp["end_ms"] - 1000 <= g.span.end_ms)
        assert {c.id for c in inside} <= set(gap.cue_ids)
    first = built.gaps[0]
    assert "幫忙開燈" in first.text
    assert first.prev_seg == _seg(built, "U01-04").id and first.next_seg == _seg(built, "U02-01").id
    assert built.gaps[-1].next_seg is None
    # 沒有字幕的長空檔不建 Gap，另記 info
    assert any(i.code == "GAP_NO_CUES" and i.severity == IssueSeverity.INFO for i in built.issues)


# ---------------------------------------------------------------- 驗收：刪除候選


def test_every_removal_has_reason_and_text(synth, built):
    _, cues, _, silences = synth
    by_id = {c.id: c for c in cues}
    ids = [r.id for r in built.removals]
    assert ids == [f"R{i:04d}" for i in range(1, len(ids) + 1)]  # 兩個偵測器的 ID 已重新編號、不撞號
    for r in built.removals:
        assert r.reason.strip()
        if r.kind == RemovalKind.SILENCE:
            assert r.source == RemovalSource.SILENCEDETECT and r.cue_ids == [] and r.removed_text == ""
            assert r.span.duration_ms >= 300
            assert not any(c.end_ms > r.span.start_ms and c.start_ms < r.span.end_ms for c in cues)
            assert any(s.start_ms + 250 <= r.span.start_ms and r.span.end_ms <= s.end_ms - 250 for s in silences)
            assert "靜音" in r.reason
        else:
            assert r.source == RemovalSource.HEURISTIC and r.decision == Decision.PENDING
            assert r.cue_ids and r.removed_text == "\n".join(by_id[c].text for c in r.cue_ids)


def test_expected_disfluencies_and_offtopic_found(built):
    by_kind: dict[str, set[str]] = {}
    for r in built.removals:
        by_kind.setdefault(r.kind, set()).update(r.cue_ids)
    for d in TRANSCRIPT["disfluencies"]:
        if d["kind"] == "restart":
            assert f"C{d['remove']['srt_index']:04d}" in by_kind["restart"]
        else:
            assert {f"C{c['srt_index']:04d}" for c in d["either_of"]} & by_kind["repeat"]
    for o in TRANSCRIPT["offtopic"]:
        assert f"C{o['srt_index']:04d}" in by_kind["offtopic"]
    assert len(by_kind["silence"]) == 0


# ---------------------------------------------------------------- 比對、學生版


def test_mismatch_suspect_flags_and_issue(built):
    seg = _seg(built, "U03-02")
    assert seg.match.verdict == MatchVerdict.MISMATCH_SUSPECT
    assert Flag.MISMATCH_SUSPECT in seg.flags and Flag.PENDING_REVIEW in seg.flags
    issue = next(i for i in built.issues if i.code == "MISMATCH_SUSPECT")
    assert issue.severity == IssueSeverity.PENDING and issue.refs[0] == seg.id
    assert "00:12:30" in issue.message  # 最佳匹配位置（better_span 00:12:30 起）
    assert _seg(built, "U09-04").match.verdict == MatchVerdict.UNKNOWN
    assert Flag.MISMATCH_SUSPECT not in _seg(built, "U09-04").flags
    assert sum(s.match.verdict == MatchVerdict.MISMATCH_SUSPECT for s in built.segments) == 1


def test_student_note_flag(built):
    flagged = {s.item_id for s in built.segments if Flag.STUDENT_NOTE in s.flags}
    assert flagged == {"U05-03", "U08-02"}


def test_review_notes_and_axis_warning_become_issues(built):
    notes = [i for i in built.issues if i.code == "REVIEW_NOTE"]
    assert len(notes) == len(OUTLINE["review_notes"])
    assert _seg(built, "U03-02").id in next(i for i in notes if "第三單元第 2 項" in i.message).refs
    assert any(i.code == "AXIS_UNIT_TIME_MISMATCH" and "A01" in i.refs for i in built.issues)
    assert len({i.id for i in built.issues}) == len(built.issues)


# ---------------------------------------------------------------- 驗收：手動調整後重新分析


def test_reanalysis_without_changes_is_stable(synth, built):
    outline, cues, media, silences = synth
    again = build_cutlist(outline, cues, media, silences, Settings(), prev=built)
    assert _strip_time(again) == _strip_time(built)


def test_manual_edits_survive_reanalysis(synth, built):
    outline, cues, media, silences = synth
    groups = build_groups(cues)
    seg = _seg(built, "U02-02")
    other = _seg(built, "U03-02")
    gap = built.gaps[0]
    restart = next(r for r in built.removals if r.kind == RemovalKind.RESTART)
    silence = next(r for r in built.removals if r.kind == RemovalKind.SILENCE)
    user_span = Span(start_ms=seg.snapped.start_ms + 2000, end_ms=seg.snapped.end_ms - 3000)  # 故意切在句子中間

    cl = built
    cl = apply_edit(cl, SegmentEditOp(target_id=seg.id, patch=SegmentPatch(user=user_span, note="頭尾修短")))
    cl = apply_edit(cl, SegmentEditOp(target_id=other.id, patch=SegmentPatch(verdict=MatchVerdict.MATCH)))
    cl = apply_edit(cl, GapEditOp(target_id=gap.id, patch=GapPatch(decision=GapDecision.DELETE)))
    cl = apply_edit(cl, RemovalEditOp(target_id=restart.id, patch=RemovalPatch(decision=Decision.APPLY)))
    cl = apply_edit(cl, RemovalEditOp(target_id=silence.id, patch=RemovalPatch(decision=Decision.REJECT)))
    manual_span = Span(start_ms=_cue(cues, 200).start_ms, end_ms=_cue(cues, 201).end_ms)
    cl = apply_edit(cl, RemovalAddOp(create=RemovalCreate(span=manual_span, reason="講錯了")))
    cl = refresh_with_cues(cl, cues)

    edited = next(s for s in cl.segments if s.id == seg.id)
    assert edited.locked and edited.user == user_span and Flag.MID_CUE_MANUAL in edited.flags
    assert any(i.code == "MID_CUE_MANUAL" and i.refs == [seg.id] for i in cl.issues)
    manual = next(r for r in cl.removals if r.kind == RemovalKind.MANUAL)
    assert manual.source == RemovalSource.USER and manual.decision == Decision.APPLY
    assert manual.removed_text == f"{_cue(cues, 200).text}\n{_cue(cues, 201).text}"
    assert not any(i.code == "GAP_PENDING" and gap.id in i.refs for i in cl.issues)
    assert not any(i.code == "MISMATCH_SUSPECT" for i in cl.issues)

    again = build_cutlist(outline, cues, media, silences, Settings(), prev=cl)
    kept = next(s for s in again.segments if s.id == seg.id)
    assert kept.model_dump() == edited.model_dump()
    assert assert_no_mid_cue([kept.user.start_ms, kept.user.end_ms], groups)  # 仍是手動的句中切點
    assert any(i.code == "MID_CUE_MANUAL" and i.refs == [seg.id] for i in again.issues)
    confirmed = next(s for s in again.segments if s.id == other.id)
    assert confirmed.match.method == MatchMethod.USER and confirmed.match.verdict == MatchVerdict.MATCH
    assert Flag.MISMATCH_SUSPECT not in confirmed.flags and Flag.PENDING_REVIEW not in confirmed.flags
    assert not any(i.code == "MISMATCH_SUSPECT" for i in again.issues)
    assert next(g for g in again.gaps if g.id == gap.id).decision == GapDecision.DELETE
    assert not any(i.code == "GAP_PENDING" and gap.id in i.refs for i in again.issues)
    assert next(r for r in again.removals if r.id == restart.id).decision == Decision.APPLY
    assert next(r for r in again.removals if r.id == silence.id).decision == Decision.REJECT
    assert next(r for r in again.removals if r.id == manual.id).model_dump() == manual.model_dump()
    assert [s.id for s in again.segments] == [s.id for s in built.segments]
    assert {r.id for r in again.removals} == {r.id for r in cl.removals}
    # 除了手動段落以外，切點仍然合格
    others = [p for s in again.segments if s.id != seg.id for p in (s.effective.start_ms, s.effective.end_ms)]
    assert assert_no_mid_cue(others, groups) == []


def test_gap_decision_resets_when_gap_grows(synth, built):
    # 縮短前一段後，空檔範圍擴大（露出新字幕）：舊決定應重設為待定並留下 GAP_RESET
    outline, cues, media, silences = synth
    gap = built.gaps[0]
    prev = next(s for s in built.segments if s.id == gap.prev_seg)
    cl = apply_edit(built, GapEditOp(target_id=gap.id, patch=GapPatch(decision=GapDecision.DELETE)))
    shrink = Span(start_ms=prev.effective.start_ms, end_ms=prev.effective.end_ms - 3000)
    cl = apply_edit(cl, SegmentEditOp(target_id=prev.id, patch=SegmentPatch(user=shrink)))
    again = build_cutlist(outline, cues, media, silences, Settings(), prev=cl)
    grown = next(g for g in again.gaps if g.id == gap.id)
    assert grown.span.start_ms < gap.span.start_ms
    assert grown.decision == GapDecision.PENDING
    assert any(i.code == "GAP_RESET" and i.refs == [gap.id] for i in again.issues)


def test_reanalysis_with_changed_outline_keeps_ids_and_marks_orphans(synth, built):
    outline, cues, media, silences = synth
    target = _seg(built, "U02-02")
    locked = apply_edit(
        built,
        SegmentEditOp(target_id=_seg(built, "U10-02").id, patch=SegmentPatch(user=_seg(built, "U10-02").snapped)),
    )
    # 刪掉 U02-02、改 U03-03 的時間、刪掉 U10-02（已 locked）、新增 U03-04
    units = []
    for u in outline.units:
        items = []
        for it in u.items:
            if it.id in ("U02-02", "U10-02"):
                continue
            if it.id == "U03-03":
                it = it.model_copy(update={"ranges": [TimeRange(start_ms=691000, end_ms=740000)], "edited": True})
            items.append(it)
        if u.id == "U03":
            items.append(Item(id="U03-04", no=4, title="新增的細項", ranges=[TimeRange(start_ms=741000, end_ms=760000)]))
        units.append(u.model_copy(update={"items": items}))
    changed = outline.model_copy(update={"units": units})
    again = build_cutlist(changed, cues, media, silences, Settings(), prev=locked)

    by_id = {s.id: s for s in again.segments}
    orphan = by_id[target.id]
    assert Flag.ORPHAN in orphan.flags and orphan.item_id == "U02-02"
    locked_orphan = by_id[_seg(built, "U10-02").id]
    assert Flag.ORPHAN in locked_orphan.flags and locked_orphan.locked
    assert {i.refs[0] for i in again.issues if i.code == "ORPHAN"} == {target.id, locked_orphan.id}
    moved = _seg(again, "U03-03")
    assert moved.id == _seg(built, "U03-03").id and moved.outline.end_ms == 740000
    new = _seg(again, "U03-04")
    assert new.id == f"S{len(built.segments) + 1:04d}"
    # 孤兒不參與空檔計算：U02-02 原本的時間變成空檔
    assert any(g.span.start_ms <= target.snapped.start_ms + 1000 and target.snapped.end_ms - 1000 <= g.span.end_ms for g in again.gaps)
    live = [s for s in again.segments if Flag.ORPHAN not in s.flags]
    groups = build_groups(cues)
    assert assert_no_mid_cue([p for s in live for p in (s.snapped.start_ms, s.snapped.end_ms)], groups) == []
    # 原本那段被改到的大綱節點又回來時，孤兒恢復正常
    back = build_cutlist(outline, cues, media, silences, Settings(), prev=again)
    assert Flag.ORPHAN not in next(s for s in back.segments if s.id == target.id).flags
    assert not any(s.item_id == "U03-04" and Flag.ORPHAN not in s.flags for s in back.segments)


def test_locked_segment_updates_axis_ids_when_axis_unit_nos_change(synth, built):
    outline, cues, media, silences = synth
    seg = _seg(built, "U09-04")
    assert seg.axis_ids == ["A01"]
    user_span = Span(start_ms=seg.snapped.start_ms + 500, end_ms=seg.snapped.end_ms - 500)
    cl = apply_edit(built, SegmentEditOp(target_id=seg.id, patch=SegmentPatch(user=user_span)))
    assert next(s for s in cl.segments if s.id == seg.id).locked

    axes = [a.model_copy(update={"unit_nos": [1, 4]}) if a.id == "A01" else a for a in outline.axes]
    changed = outline.model_copy(update={"axes": axes})
    again = build_cutlist(changed, cues, media, silences, Settings(), prev=cl)
    updated = next(s for s in again.segments if s.id == seg.id)
    assert updated.locked and updated.user == user_span
    assert updated.axis_ids != ["A01"]
    assert updated.axis_ids == []


def test_keep_edits_false_means_fresh_build(synth, built):
    outline, cues, media, silences = synth
    fresh = build_cutlist(outline, cues, media, silences, Settings(), prev=None)
    assert _strip_time(fresh) == _strip_time(built)


# ---------------------------------------------------------------- 小型情境


def _tree(units: list[Unit]) -> OutlineTree:
    return OutlineTree(
        parser_version="test",
        source=OutlineSource(path="x.docx", sha1="0", parsed_at="2026-12-24T00:00:00+08:00"),
        course=CourseInfo(),
        units=units,
    )


def _item(unit_no: int, no: int, *ranges: tuple[int, int], note: str | None = None) -> Item:
    return Item(
        id=f"U{unit_no:02d}-{no:02d}",
        no=no,
        title=f"細項{no}",
        ranges=[TimeRange(start_ms=a, end_ms=b) for a, b in ranges],
        student_note=note,
    )


def _cues(*spans: tuple[int, int]) -> list[Cue]:
    return [Cue(id=f"C{i:04d}", srt_index=i, start_ms=a, end_ms=b, text=f"第{i}句") for i, (a, b) in enumerate(spans, 1)]


def _build(units, cues, duration=None, silences=(), prev=None, settings=None):
    media = None if duration is None else MediaInfo(duration_ms=duration, fps_num=30, width=1, height=1, vcodec="h264")
    return build_cutlist(_tree(units), cues, media, list(silences), settings or Settings(), prev, glossary=Glossary())


def test_overlap_split_by_intersection():
    # A 大綱到 10.0 秒，B 從 8.0 秒開始；8.1–9.0 交集 A 0.9 秒、B 0.9 秒（平手→A），9.2–11.0 交集 A 0.8、B 1.8（→B）
    cues = _cues((1000, 7000), (8100, 9000), (9200, 11000), (12000, 19000))
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 10000)), _item(1, 2, (8000, 20000))])
    cl = _build([unit], cues, duration=20000)
    a, b = cl.segments
    assert a.snapped.end_ms == b.snapped.start_ms == (9000 + 9200) // 2
    assert a.cue_ids == ("C0001", "C0002") and b.cue_ids == ("C0003", "C0004")
    assert (a.overlap[0].assigned, b.overlap[0].assigned) == ("other", "self")  # 重疊區的字幕 B 分到較多（1.8 秒 vs 0.9 秒）
    issue = next(i for i in cl.issues if i.code == "OVERLAP_ASSIGNED")
    assert "前 1 句" in issue.message and "後 1 句" in issue.message


def test_buffer_only_overlap_takes_midpoint_without_flags():
    cues = _cues((1000, 4000), (6000, 9000))
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 5000)), _item(1, 2, (5200, 10000))])
    cl = _build([unit], cues, duration=10000)
    a, b = cl.segments
    # A.end = min(5000+500, 6000) = 5500；B.start = max(5200-300, 4000) = 4900；中點 5200
    assert a.snapped.end_ms == b.snapped.start_ms == 5200
    assert not a.flags and not b.flags and not a.overlap
    assert not any(i.code == "OVERLAP_ASSIGNED" for i in cl.issues)


def test_outline_overlap_without_cues_records_overlap():
    # 重疊區內沒有字幕，但大綱原始時間真的重疊：仍須記下 overlap，學生版才會整段剪掉
    cues = _cues((1000, 4000), (16000, 19000))
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 12000), note="省略"), _item(1, 2, (8000, 20000))])
    cl = _build([unit], cues, duration=20000)
    a, b = cl.segments
    assert a.snapped.end_ms == b.snapped.start_ms
    (oa,), (ob,) = a.overlap, b.overlap
    assert (oa.with_, oa.assigned, ob.with_, ob.assigned) == (b.id, "self", a.id, "other")
    assert oa.original == ob.original and oa.original.start_ms <= 8000 and oa.original.end_ms >= 12000
    assert oa.boundary_ms == ob.boundary_ms == a.snapped.end_ms


def test_containment_is_not_trimmed_and_needs_review():
    cues = _cues((1000, 4000), (5000, 8000), (9000, 12000))
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 13000)), _item(1, 2, (4800, 8500))])
    cl = _build([unit], cues, duration=13000)
    outer, inner = cl.segments
    assert outer.snapped == Span(start_ms=0, end_ms=13000)
    assert inner.snapped == Span(start_ms=4500, end_ms=9000)
    assert Flag.PENDING_REVIEW in outer.flags and Flag.PENDING_REVIEW in inner.flags
    issue = next(i for i in cl.issues if i.code == "OVERLAP_CONTAINED")
    assert issue.severity == IssueSeverity.PENDING and set(issue.refs) == {outer.id, inner.id}
    # 使用者手動調整後，待確認改為已處理
    cl2 = apply_edit(cl, SegmentEditOp(target_id=outer.id, patch=SegmentPatch(user=Span(start_ms=0, end_ms=4500))))
    issue2 = next(i for i in cl2.issues if i.id == issue.id)
    assert issue2.severity == IssueSeverity.INFO
    assert all(Flag.PENDING_REVIEW not in s.flags for s in cl2.segments)
    # 重新分析：locked 的段落不參與重疊處理，不再產生待確認
    again = _build([unit], cues, duration=13000, prev=cl2)
    assert not any(i.severity == IssueSeverity.PENDING and i.code.startswith("OVERLAP") for i in again.issues)
    assert next(s for s in again.segments if s.id == outer.id).user == Span(start_ms=0, end_ms=4500)


def test_unit_without_items_uses_unit_range_and_media_none():
    cues = _cues((1000, 4000), (5000, 8000))
    unit = Unit(id="U01", no=1, title="一", range=TimeRange(start_ms=500, end_ms=6000))
    cl = _build([unit], cues, duration=None)
    (seg,) = cl.segments
    assert seg.item_id is None and seg.range_index == 0 and seg.unit_id == "U01"
    assert seg.snapped == Span(start_ms=200, end_ms=8000)  # 6.0 秒在第 2 句中間 → 延到句尾；影片長度取字幕結尾
    assert cl.gaps == []


def test_item_without_time_and_out_of_unit_range_and_no_cues():
    cues = _cues((1000, 4000))
    unit = Unit(
        id="U01",
        no=1,
        title="一",
        range=TimeRange(start_ms=0, end_ms=5000),
        items=[_item(1, 1, (0, 5000)), _item(1, 2), _item(1, 3, (6000, 9000), note="危險")],
    )
    cl = _build([unit], cues, duration=10000)
    codes = {i.code for i in cl.issues}
    assert {"ITEM_NO_TIME", "OUT_OF_UNIT_RANGE", "NO_CUES"} <= codes
    third = _seg(cl, "U01-03")
    assert {Flag.OUT_OF_UNIT_RANGE, Flag.NO_CUES, Flag.STUDENT_NOTE} <= set(third.flags)
    assert third.cue_ids is None and third.match.verdict == MatchVerdict.UNKNOWN


def test_silence_trimmed_by_keep_and_speech():
    cues = _cues((0, 1000), (3000, 4000), (10000, 11000))
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 12000))])
    # 第一段靜音和第 2 句重疊（字幕時間不準），第二段扣掉保留空間後不足 300ms
    cl = _build([unit], cues, duration=12000, silences=[Span(start_ms=1000, end_ms=9800), Span(start_ms=4200, end_ms=4600)])
    sil = [r for r in cl.removals if r.kind == RemovalKind.SILENCE]
    assert [r.span for r in sil] == [Span(start_ms=1250, end_ms=3000), Span(start_ms=4000, end_ms=9550)]
    assert all("避開字幕" in r.reason for r in sil)


@pytest.mark.parametrize(
    ("second_start", "removed", "start_ms"),
    [(2000, ["C0002"], 2000), (1900, ["C0001", "C0002"], 0)],  # 相接：只刪那一句；重疊：同屬一句一起刪
)
def test_only_overlapping_cues_removed_together(second_start, removed, start_ms):
    # 第 2 句是第 3 句的前綴
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=2000, text="今天我們來講"),
        Cue(id="C0002", srt_index=2, start_ms=second_start, end_ms=3000, text="法服的組成"),
        Cue(id="C0003", srt_index=3, start_ms=3500, end_ms=6000, text="法服的組成有頭巾跟法裙"),
    ]
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 6000))])
    cl = _build([unit], cues, duration=6000)
    (r,) = [r for r in cl.removals if r.kind == RemovalKind.RESTART]
    assert r.span == Span(start_ms=start_ms, end_ms=3000) and r.cue_ids == removed
    assert ("同屬一句" in r.reason) is (len(removed) > 1)
    assert assert_no_mid_cue([r.span.start_ms, r.span.end_ms], build_groups(cues)) == []


def test_continuous_subtitles_do_not_stretch_segments():
    # 約 500 句完全首尾相接：段落只延到句子邊界，不會黏成一大句
    length = 3000
    cues = _cues(*[(i * length, (i + 1) * length) for i in range(500)])
    total = 500 * length
    ranges = [(61_000, 190_500), (400_200, 700_900), (905_000, 1_201_000)]
    unit = Unit(id="U01", no=1, title="一", items=[_item(1, n, r) for n, r in enumerate(ranges, 1)])
    cl = _build([unit], cues, duration=total)
    pad = Settings().snap
    assert len(cl.segments) == len(ranges)
    for s in cl.segments:
        assert 0 <= s.outline.start_ms - s.snapped.start_ms <= length + pad.pre_pad_ms
        assert 0 <= s.snapped.end_ms - s.outline.end_ms <= length + pad.post_pad_ms
        assert s.snapped.start_ms % length == 0 and s.snapped.end_ms % length == 0


# ---------------------------------------------------------------- apply_edit


def test_apply_edit_does_not_mutate_and_validates(built):
    before = built.model_dump(mode="json")
    seg = built.segments[0]
    out = apply_edit(built, {"kind": "segment", "target_id": seg.id, "patch": {"user": {"start_ms": 0, "end_ms": 1000}}})
    assert built.model_dump(mode="json") == before
    s0 = out.segments[0]
    assert s0.locked and s0.user == Span(start_ms=0, end_ms=1000)
    cleared = apply_edit(out, SegmentEditOp(target_id=seg.id, patch=SegmentPatch(user=None)))
    assert cleared.segments[0].user is None and not cleared.segments[0].locked
    kept_lock = apply_edit(out, SegmentEditOp(target_id=seg.id, patch=SegmentPatch(user=None, locked=True)))
    assert kept_lock.segments[0].locked
    with pytest.raises(KeyError):
        apply_edit(built, SegmentEditOp(target_id="S9999", patch=SegmentPatch(note="x")))
    with pytest.raises(KeyError):
        apply_edit(built, GapEditOp(target_id="G999", patch=GapPatch(decision=GapDecision.DELETE)))
    with pytest.raises(KeyError):
        apply_edit(built, RemovalEditOp(target_id="R9999", patch=RemovalPatch(decision=Decision.APPLY)))
    # 改回 pending 時重新出現待確認
    g = built.gaps[0]
    decided = apply_edit(built, GapEditOp(target_id=g.id, patch=GapPatch(decision=GapDecision.MERGE_PREV)))
    assert not any(i.code == "GAP_PENDING" and i.refs == [g.id] for i in decided.issues)
    back = apply_edit(decided, GapEditOp(target_id=g.id, patch=GapPatch(decision=GapDecision.PENDING)))
    assert any(i.code == "GAP_PENDING" and i.refs == [g.id] for i in back.issues)
    assert len({i.id for i in back.issues}) == len(back.issues)


def test_example_cutlist_round_trips_through_apply_edit(example_project: Project, example_cues):
    cl = example_project.cutlist
    assert cl is not None
    ops = [
        SegmentEditOp(target_id="S0002", patch=SegmentPatch(user=Span(start_ms=38250, end_ms=110000), note="試改")),
        SegmentEditOp(target_id="S0017", patch=SegmentPatch(verdict=MatchVerdict.MATCH)),
        SegmentEditOp(target_id="S0001", patch=SegmentPatch(user=None)),
        GapEditOp(target_id="G001", patch=GapPatch(decision=GapDecision.MERGE_NEXT)),
        RemovalEditOp(target_id="R0001", patch=RemovalPatch(decision=Decision.REJECT, span=Span(start_ms=221000, end_ms=225000))),
        RemovalAddOp(create=RemovalCreate(span=Span(start_ms=500000, end_ms=503000))),
    ]
    out = cl
    for op in ops:
        out = apply_edit(out, op)
        out = Cutlist.model_validate(json.loads(json.dumps(out.model_dump(mode="json"), ensure_ascii=False)))
    out = refresh_with_cues(out, example_cues)
    segs = {s.id: s for s in out.segments}
    assert segs["S0002"].locked and segs["S0002"].note == "試改"
    assert segs["S0017"].match.method == MatchMethod.USER and Flag.MISMATCH_SUSPECT not in segs["S0017"].flags
    assert not any(i.code == "MISMATCH_SUSPECT" for i in out.issues)
    assert segs["S0001"].user is None and not segs["S0001"].locked
    assert next(g for g in out.gaps if g.id == "G001").decision == GapDecision.MERGE_NEXT
    assert not any(i.code == "GAP_PENDING" for i in out.issues)
    r1 = next(r for r in out.removals if r.id == "R0001")
    assert r1.decision == Decision.REJECT and r1.span == Span(start_ms=221000, end_ms=225000)
    added = next(r for r in out.removals if r.kind == RemovalKind.MANUAL and r.id not in {x.id for x in cl.removals})
    assert added.id == "R0009" and added.reason == "手動刪除" and added.decision == Decision.APPLY
    starts = [r.span.start_ms for r in out.removals]
    assert starts == sorted(starts)
    # 範例的 S0010 手動切在句子中間：refresh 保留旗標與 Issue
    assert Flag.MID_CUE_MANUAL in segs["S0010"].flags
    assert sorted(i.refs[0] for i in out.issues if i.code == "MID_CUE_MANUAL") == ["S0002", "S0010"]  # S0002 改到 110.0 秒（句中）
    assert cl == example_project.cutlist  # 輸入未被修改


def test_example_project_reanalysis_keeps_user_state(example_project: Project, example_cues):
    prev = example_project.cutlist
    again = build_cutlist(example_project.outline, example_cues, example_project.media, [], example_project.settings, prev)
    old = {s.id: s for s in prev.segments}
    new = {s.id: s for s in again.segments}
    assert set(new) == set(old)
    for sid in ("S0001", "S0010"):  # locked
        assert new[sid].user == old[sid].user and new[sid].locked and new[sid].note == old[sid].note
    assert new["S0007"].match == old["S0007"].match  # 使用者確認的比對結果
    assert {(s.unit_id, s.item_id, s.range_index) for s in new.values()} == {
        (s.unit_id, s.item_id, s.range_index) for s in old.values()
    }
    assert next(g for g in again.gaps if g.id == "G002").decision == GapDecision.DELETE
    rem = {r.id: r for r in again.removals}
    assert rem["R0003"].decision == Decision.REJECT and rem["R0007"].decision == Decision.APPLY
    assert rem["R0008"].kind == RemovalKind.MANUAL
    assert len(rem) == len(again.removals)
    Cutlist.model_validate(again.model_dump(mode="json"))


def test_judged_match_is_reset_when_outline_time_changes(synth, built):
    outline, cues, media, silences = synth
    seg = _seg(built, "U03-03")
    cl = apply_edit(built, SegmentEditOp(target_id=seg.id, patch=SegmentPatch(verdict=MatchVerdict.MATCH)))
    changed = outline.model_copy(deep=True)
    item = next(i for u in changed.units for i in u.items if i.id == "U03-03")
    item.ranges = [TimeRange(start_ms=700_000, end_ms=740_000)]
    again = build_cutlist(changed, cues, media, silences, Settings(), prev=cl)
    assert _seg(again, "U03-03").match.method == MatchMethod.HEURISTIC
    assert any(i.code == "MATCH_RESET" and i.refs == [seg.id] for i in again.issues)


def test_rebuild_gaps_follows_manual_segment_range(synth, built):
    outline, cues, media, _ = synth
    gap = built.gaps[0]
    prev = next(s for s in built.segments if s.id == gap.prev_seg)
    cl = apply_edit(built, GapEditOp(target_id=gap.id, patch=GapPatch(decision=GapDecision.DELETE)))

    def drag(end_ms: int) -> Cutlist:
        user = Span(start_ms=prev.effective.start_ms, end_ms=end_ms)
        edited = apply_edit(cl, SegmentEditOp(target_id=prev.id, patch=SegmentPatch(user=user)))
        return rebuild_gaps(edited, outline, cues, media, Settings())

    assert gap.id not in {g.id for g in drag(gap.span.end_ms).gaps}  # 段落吃進空檔
    grown = drag(prev.effective.end_ms - 3000)
    found = next(g for g in grown.gaps if g.id == gap.id)
    assert found.span.start_ms < gap.span.start_ms and found.decision == GapDecision.PENDING
    assert sum(i.code == "GAP_PENDING" and i.refs == [gap.id] for i in grown.issues) == 1
    assert len({i.id for i in grown.issues}) == len(grown.issues)


def test_edited_removal_range_survives_reanalysis(synth, built):
    outline, cues, media, silences = synth
    silence = next(r for r in built.removals if r.kind == RemovalKind.SILENCE and r.span.duration_ms > 2000)
    user = Span(start_ms=silence.span.start_ms + 1000, end_ms=silence.span.end_ms)
    cl = apply_edit(built, RemovalEditOp(target_id=silence.id, patch=RemovalPatch(span=user)))
    again = build_cutlist(outline, cues, media, silences, Settings(), prev=cl)
    kept = next(r for r in again.removals if r.id == silence.id)
    assert (kept.span, kept.decision) == (user, Decision.PENDING)
    assert len(again.removals) == len(built.removals)


def test_retake_touching_the_first_take_is_not_removed_with_it():
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=2000, text="法服的組成"),
        Cue(id="C0002", srt_index=2, start_ms=2000, end_ms=6000, text="法服的組成有頭巾跟法裙"),
    ]
    cl = _build([Unit(id="U01", no=1, title="一", items=[_item(1, 1, (0, 6000))])], cues, duration=6000)
    (r,) = [r for r in cl.removals if r.kind in (RemovalKind.RESTART, RemovalKind.REPEAT)]
    assert r.cue_ids == ["C0001"] and r.span == Span(start_ms=0, end_ms=2000)


def test_llm_removal_reset_to_pending_survives_reanalysis(synth, built):
    outline, cues, media, silences = synth
    cue = _cue(cues, 200)
    llm = Removal(
        id="R9000",
        kind=RemovalKind.OFFTOPIC,
        span=Span(start_ms=cue.start_ms, end_ms=cue.end_ms),
        reason="LLM 建議",
        source=RemovalSource.LLM,
        decision=Decision.APPLY,  # 接受建議後的狀態
    )
    accepted = built.model_copy(update={"removals": [*built.removals, llm]})
    reset = apply_edit(accepted, RemovalEditOp(target_id=llm.id, patch=RemovalPatch(decision=Decision.PENDING)))
    again = build_cutlist(outline, cues, media, silences, Settings(), prev=reset)
    kept = next((r for r in again.removals if r.id == llm.id), None)
    assert kept is not None and kept.source == RemovalSource.LLM and kept.decision == Decision.PENDING
