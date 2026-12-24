"""資料契約（models.py）與範例 JSON 的測試（T00）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from smartcut.core import models as m

# ---------------------------------------------------------------------------
# 範例 JSON：驗證與 round-trip
# ---------------------------------------------------------------------------


def test_example_project_validates(example_project: m.Project) -> None:
    assert example_project.schema_ == "smartcut/project"
    assert example_project.version == m.PROJECT_SCHEMA_VERSION


def test_example_project_round_trip_identical(example_project_data: dict) -> None:
    project = m.Project.model_validate(example_project_data)
    dumped = project.model_dump(mode="json")
    assert dumped == example_project_data
    # 文字層級也一致（鍵的順序、數字格式）
    original = json.dumps(example_project_data, ensure_ascii=False, indent=2)
    assert json.dumps(dumped, ensure_ascii=False, indent=2) == original
    # 從 JSON 字串再讀一次
    again = m.Project.model_validate_json(project.model_dump_json())
    assert again == project


def test_example_project_file_is_canonical(repo_root: Path, example_project: m.Project) -> None:
    """範例檔就是 model_dump 的輸出格式（縮排 2、ensure_ascii=False、結尾換行）。"""
    text = (repo_root / "contracts/examples/project.example.json").read_text(encoding="utf-8")
    assert text == json.dumps(example_project.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def test_example_cues_and_specs_validate(example_cues: list[m.Cue], example_specs: list[m.RenderSpec]) -> None:
    assert len(example_cues) > 500
    assert [c.id for c in example_cues] == [f"C{i:04d}" for i in range(1, len(example_cues) + 1)]
    assert all(a.end_ms <= b.start_ms for a, b in zip(example_cues, example_cues[1:]))
    assert {s.product for s in example_specs} == set(m.Product)
    for s in example_specs:
        if s.product == m.Product.HIGHLIGHTS:  # 精華依使用者排序，只要求不重疊
            ps = sorted(s.pieces, key=lambda p: p.src_start_ms)
        else:
            ps = s.pieces
        assert all(a.src_end_ms <= b.src_start_ms for a, b in zip(ps, ps[1:])), s.key
        assert s.expected_duration_ms == sum(p.src_end_ms - p.src_start_ms for p in s.pieces)


# ---------------------------------------------------------------------------
# 範例的內容要涵蓋需求列出的難點
# ---------------------------------------------------------------------------


def test_example_outline_shape(example_project: m.Project) -> None:
    ol = example_project.outline
    assert ol is not None
    assert len(ol.units) == 10 and len(ol.axes) == 7
    assert [u.id for u in ol.units] == [f"U{i:02d}" for i in range(1, 11)]
    assert [a.id for a in ol.axes] == [f"A{i:02d}" for i in range(1, 8)]
    a01 = ol.axes[0]
    assert a01.unit_nos == [1, 4, 9] and len(a01.ranges) == 3
    multi = [it for u in ol.units for it in u.items if len(it.ranges) > 1]
    assert multi, "需要至少一個多段時間的細項"
    assert any(it.student_note for u in ol.units for it in u.items)
    kinds = {i.kind for i in ol.outline_issues}
    assert {m.OutlineIssueKind.OVERLAP, m.OutlineIssueKind.GAP} <= kinds
    overlap = next(i for i in ol.outline_issues if i.kind == m.OutlineIssueKind.OVERLAP)
    assert (overlap.span.start_ms, overlap.span.end_ms) == (19 * 60_000 + 51_000, 19 * 60_000 + 53_000)
    assert set(overlap.refs) == {"U06-02", "U07-01"}


def test_example_cutlist_features(example_project: m.Project) -> None:
    cl = example_project.cutlist
    assert cl is not None
    assert cl.gaps and cl.gaps[0].text and cl.gaps[0].cue_ids
    assert {r.kind for r in cl.removals} == set(m.RemovalKind)
    assert {r.decision for r in cl.removals} == set(m.Decision)
    flags = {f for s in cl.segments for f in s.flags}
    assert {m.Flag.STUDENT_NOTE, m.Flag.OVERLAP_TRIMMED, m.Flag.PENDING_REVIEW, m.Flag.MID_CUE_MANUAL} <= flags
    assert any(s.user is not None and s.locked for s in cl.segments)
    assert {s.match.verdict for s in cl.segments} == set(m.MatchVerdict)
    assert example_project.highlights.candidates and example_project.typos
    total = sum(c.effective.duration_ms for c in example_project.highlights.candidates)
    target = example_project.settings.highlights.target_ms
    assert 1.4 * target <= total <= 1.6 * target


def test_example_referential_integrity(example_project: m.Project, example_cues: list[m.Cue]) -> None:
    p = example_project
    assert p.outline is not None and p.cutlist is not None
    cue_ids = {c.id for c in example_cues}
    unit_ids = {u.id for u in p.outline.units}
    item_ids = {it.id for u in p.outline.units for it in u.items}
    axis_ids = {a.id for a in p.outline.axes}
    node_ids = unit_ids | item_ids | axis_ids
    seg_ids = {s.id for s in p.cutlist.segments}
    gap_ids = {g.id for g in p.cutlist.gaps}
    oi_ids = {o.id for o in p.outline.outline_issues}
    cand_ids = {c.id for c in p.highlights.candidates}
    typo_ids = {t.id for t in p.typos}
    sugg_ids = {s.id for s in p.suggestions}
    all_ids = node_ids | seg_ids | gap_ids | oi_ids | {r.id for r in p.cutlist.removals}

    for u in p.outline.units:
        for it in u.items:
            assert it.id.startswith(u.id + "-")
    for s in p.cutlist.segments:
        assert s.unit_id in unit_ids and s.item_id in item_ids
        assert set(s.axis_ids) <= axis_ids
        assert s.cue_ids is None or set(s.cue_ids) <= cue_ids
        assert set(s.match.evidence_cue_ids) <= cue_ids
        assert s.match.suggestion_id is None or s.match.suggestion_id in sugg_ids
        for ov in s.overlap:
            assert ov.with_ in seg_ids
    for g in p.cutlist.gaps:
        assert set(g.cue_ids) <= cue_ids
        assert g.prev_seg is None or g.prev_seg in seg_ids
        assert g.next_seg is None or g.next_seg in seg_ids
    for r in p.cutlist.removals:
        assert set(r.cue_ids) <= cue_ids
    for i in p.cutlist.issues:
        assert set(i.refs) <= all_ids, i
    for o in p.outline.outline_issues:
        assert set(o.refs) <= node_ids
    assert set(p.highlights.order) <= cand_ids
    for c in p.highlights.candidates:
        assert c.unit_id in unit_ids and set(c.cue_ids) <= cue_ids
    cue_text = {c.id: c.text for c in example_cues}
    for t in p.typos:
        assert t.cue_id in cue_ids
        assert cue_text[t.cue_id][t.char_start : t.char_end] == t.original
    for sg in p.suggestions:
        assert sg.target_id in seg_ids | typo_ids | cand_ids | {r.id for r in p.cutlist.removals}
    for sel in (p.selections.unit_clips, p.selections.axis_clips, p.selections.condensed, p.selections.highlights):
        assert set(sel) <= node_ids
    assert set(p.student.per_item) <= item_ids


def _mid_cue(points: list[int], cues: list[m.Cue]) -> list[int]:
    return [p for p in points if any(c.start_ms < p < c.end_ms for c in cues)]


def test_example_cut_points_on_cue_boundaries(example_project: m.Project, example_cues: list[m.Cue]) -> None:
    """範例本身也要遵守驗收 3：除了標 MID_CUE_MANUAL 的手動切點，全部落在句子邊界。"""
    cl = example_project.cutlist
    assert cl is not None
    points: list[int] = []
    for s in cl.segments:
        points += [s.snapped.start_ms, s.snapped.end_ms]
        if s.user is not None and m.Flag.MID_CUE_MANUAL not in s.flags:
            points += [s.user.start_ms, s.user.end_ms]
    for r in cl.removals:
        points += [r.span.start_ms, r.span.end_ms]
    for g in cl.gaps:
        points += [g.span.start_ms, g.span.end_ms]
    for c in example_project.highlights.candidates:
        points += [c.effective.start_ms, c.effective.end_ms]
    assert _mid_cue(points, example_cues) == []
    manual = [s for s in cl.segments if m.Flag.MID_CUE_MANUAL in s.flags]
    assert manual and all(_mid_cue([s.effective.end_ms], example_cues) for s in manual)


# ---------------------------------------------------------------------------
# 預設值（PLAN 2.5 與 Q1–Q14 的預設）
# ---------------------------------------------------------------------------


def test_settings_defaults() -> None:
    s = m.Settings()
    assert (s.snap.pre_pad_ms, s.snap.post_pad_ms, s.snap.min_cue_keep_ms, s.snap.snap_drag) == (300, 500, 300, True)
    assert (s.silence.noise_db, s.silence.min_dur_ms, s.silence.keep_ms) == (-35.0, 2000, 500)
    # Q12
    assert s.title_track.levels == [m.TitleLevel.UNIT, m.TitleLevel.ITEM]
    assert s.title_track.mode == m.TitleMode.FIRST_N and s.title_track.first_n_ms == 5000
    # Q10
    assert (s.highlights.target_ms, s.highlights.min_ms, s.highlights.max_ms) == (420_000, 300_000, 600_000)
    assert s.highlights.pool_factor == 1.5
    # Q3、Q4
    pol = s.heuristics.unreviewed_policy
    assert pol.silence == m.PolicyAction.APPLY
    assert pol.restart == pol.repeat == pol.offtopic == pol.gap == m.PolicyAction.KEEP
    assert s.heuristics.repeat_sim == 0.6 and s.heuristics.repeat_window_ms == 15_000
    assert "開燈" in s.heuristics.offtopic_keywords and "麥克風" in s.heuristics.offtopic_keywords
    # Q5
    assert s.encode.video_encoder == m.VideoEncoder.AUTO and s.encode.x264_crf == 20
    assert s.encode.copy_ineffective_warn_ratio == 0.10
    # Q7
    assert s.llm.api_enabled is False


def test_outputs_and_student_defaults() -> None:
    o = m.Outputs()
    assert list(o.products) == list(m.Product)
    assert o.products[m.Product.UNIT_CLIPS].encode == m.EncodeMode.COPY
    assert o.products[m.Product.AXIS_CLIPS].encode == m.EncodeMode.COPY
    assert o.products[m.Product.CONDENSED].encode == m.EncodeMode.COPY  # Q5
    assert o.products[m.Product.HIGHLIGHTS].encode == m.EncodeMode.REENCODE
    assert all(p.enabled for p in o.products.values())
    assert o.sidecar_srt is True and o.embed_mov_text is True and o.ass is False
    assert o.container == "mp4"  # Q8
    assert o.subtitle_default_track is False  # Q14
    assert o.use_subdirs is True  # Q9
    st = m.StudentSettings()
    assert st.mode == m.StudentMode.MARK and st.variant_subdir == "學生版"  # Q6
    with pytest.raises(ValidationError):
        m.Outputs(sidecar_srt=False)


def test_outputs_products_filled_and_ordered() -> None:
    o = m.Outputs.model_validate({"products": {"highlights": {"enabled": False, "encode": "copy"}}})
    assert list(o.products) == list(m.Product)
    assert o.products[m.Product.HIGHLIGHTS].enabled is False
    assert o.products[m.Product.UNIT_CLIPS].enabled is True


def test_minimal_project_uses_defaults() -> None:
    p = m.Project(
        app_version="0.1.0",
        id="00000000-0000-4000-8000-000000000000",
        name="測試",
        created_at="2026-12-24T10:00:00+08:00",
        updated_at="2026-12-24T10:00:00+08:00",
        inputs=m.Inputs(video=m.VideoInput(path="/a.mp4"), srt=m.SrtInput(path="/a.srt"), outline=m.OutlineInput(path="/a.docx")),
        output_dir="/a_剪輯輸出",
    )
    data = p.model_dump(mode="json")
    assert data["schema"] == "smartcut/project" and data["version"] == 1
    assert data["outline"] is None and data["cutlist"] is None
    assert m.Project.model_validate(data) == p


# ---------------------------------------------------------------------------
# 驗證規則
# ---------------------------------------------------------------------------


def test_span_rejects_inverted_and_negative() -> None:
    with pytest.raises(ValidationError):
        m.Span(start_ms=10, end_ms=5)
    with pytest.raises(ValidationError):
        m.Span(start_ms=-1, end_ms=5)
    with pytest.raises(ValidationError):
        m.TimeRange(start_ms=10, end_ms=5, raw="x")
    assert m.Span(start_ms=5, end_ms=5).duration_ms == 0


def test_extra_fields_forbidden() -> None:
    with pytest.raises(ValidationError):
        m.Span.model_validate({"start_ms": 0, "end_ms": 1, "foo": 1})


def test_project_rejects_wrong_schema(example_project_data: dict) -> None:
    example_project_data["schema"] = "other"
    with pytest.raises(ValidationError):
        m.Project.model_validate(example_project_data)


def test_validate_assignment() -> None:
    s = m.Span(start_ms=0, end_ms=10)
    with pytest.raises(ValidationError):
        s.start_ms = -5


def test_overlap_alias() -> None:
    by_alias = m.OverlapInfo.model_validate(
        {"with": "S0002", "original": {"start_ms": 1, "end_ms": 2}, "boundary_ms": 1, "assigned": "self"}
    )
    by_name = m.OverlapInfo(with_="S0002", original=m.Span(start_ms=1, end_ms=2), boundary_ms=1, assigned="self")
    assert by_alias == by_name
    assert by_name.model_dump()["with"] == "S0002"
    assert "with_" not in by_name.model_dump_json()


def test_effective_spans() -> None:
    seg = m.Segment(id="S0001", unit_id="U01", outline=m.Span(start_ms=0, end_ms=10), snapped=m.Span(start_ms=0, end_ms=12))
    assert seg.effective == m.Span(start_ms=0, end_ms=12)
    seg.user = m.Span(start_ms=1, end_ms=11)
    assert seg.effective == m.Span(start_ms=1, end_ms=11)
    hc = m.HighlightCandidate(id="H001", unit_id="U01", span=m.Span(start_ms=0, end_ms=5), cue_ids=("C0001", "C0002"))
    assert hc.effective == hc.span


def test_typo_candidate_range() -> None:
    with pytest.raises(ValidationError):
        m.TypoCandidate(id="T001", cue_id="C0001", char_start=3, char_end=2, original="", source="dict")


def test_edit_op_discriminator() -> None:
    ta = TypeAdapter(m.EditOp)
    op = ta.validate_python({"kind": "gap", "target_id": "G001", "patch": {"decision": "merge_prev"}})
    assert isinstance(op, m.GapEditOp) and op.patch.decision == m.GapDecision.MERGE_PREV
    op = ta.validate_python({"kind": "removal_add", "create": {"span": {"start_ms": 0, "end_ms": 100}}})
    assert isinstance(op, m.RemovalAddOp) and op.create.kind == m.RemovalKind.MANUAL
    with pytest.raises(ValidationError):
        ta.validate_python({"kind": "nope", "target_id": "x"})


def test_patch_fields_set_semantics() -> None:
    """PATCH 只套用有出現的欄位；明確送 null 與不送是兩回事。"""
    p1 = m.SegmentPatch.model_validate({"user": None})
    p2 = m.SegmentPatch.model_validate({"locked": True})
    assert p1.model_fields_set == {"user"}
    assert p2.model_fields_set == {"locked"}


def test_length_estimates_adapter() -> None:
    ta = TypeAdapter(m.LengthEstimates)
    est = ta.validate_python({"unit_clips": {"count": 10, "total_ms": 7_100_000}})
    assert est[m.Product.UNIT_CLIPS].count == 10


def test_enum_values_are_strings() -> None:
    assert m.Flag.PENDING_REVIEW == "PENDING_REVIEW"
    assert json.loads(m.Removal(id="R0001", kind="silence", span=m.Span(start_ms=0, end_ms=1), reason="x", source="silencedetect").model_dump_json())["kind"] == "silence"


# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------


def test_contract_version_recorded(repo_root: Path) -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", m.CONTRACT_VERSION)
    changelog = (repo_root / "docs/contracts-changelog.md").read_text(encoding="utf-8")
    assert f"## {m.CONTRACT_VERSION}" in changelog
    index = json.loads((repo_root / "contracts/schemas/index.json").read_text(encoding="utf-8"))
    assert index["contract_version"] == m.CONTRACT_VERSION
    assert index["project_schema_version"] == m.PROJECT_SCHEMA_VERSION
