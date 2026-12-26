"""T15：匯出 bundle 與結果 schema。"""

from __future__ import annotations

import json

import pytest

from smartcut.core.llm.bundle import build_input, chunk_requests, export_bundle
from smartcut.core.llm.schema import TASK_TO_SUGGESTION, result_schema, schema_errors
from smartcut.core.models import LlmTask

TASKS = list(LlmTask)


def _walk(schema):
    yield schema
    for value in schema.values():
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, dict):
                yield from _walk(child)


@pytest.mark.parametrize("task", TASKS)
def test_schema_is_structured_output_compatible(task):
    schema = result_schema(task)
    unsupported = {"minimum", "maximum", "multipleOf", "minLength", "maxLength", "minItems", "maxItems", "nullable"}
    for node in _walk(schema):
        assert not unsupported & set(node)
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
    assert schema["properties"]["task"]["enum"] == [task.value]
    assert task in TASK_TO_SUGGESTION


def test_schema_errors_reports_paths():
    schema = result_schema(LlmTask.MATCH)
    bad = {"task": "match", "items": [{"segment_id": 3, "verdict": "maybe", "oops": 1}]}
    fields = {field for field, _ in schema_errors(bad, schema)}
    assert {"items[0].segment_id", "items[0].verdict", "items[0].oops", "items[0].evidence_cue_ids"} <= fields
    assert "items[0].best_span" not in fields  # 可為 null 的欄位可以省略


@pytest.mark.parametrize("task", TASKS)
def test_export_bundle_writes_two_files_without_changing_project(task, example_project, example_cues, tmp_path):
    before = example_project.model_dump(mode="json")
    paths = export_bundle(example_project, example_cues, task, tmp_path / "llm")
    assert [p.name for p in paths] == [f"{task.value}_prompt.md", f"{task.value}_input.json"]
    assert example_project.model_dump(mode="json") == before

    prompt = paths[0].read_text(encoding="utf-8")
    assert f"{task.value}_result.json" in prompt
    assert "evidence_cue_ids" in prompt and "unknown" in prompt
    assert json.dumps(result_schema(task), ensure_ascii=False, indent=2) in prompt

    raw = paths[1].read_text(encoding="utf-8")
    assert example_project.inputs.srt.path not in raw
    assert example_project.inputs.video.path not in raw
    data = json.loads(raw)
    assert data["task"] == task.value
    unit_ids = [c["unit_id"] for c in data["chunks"]]
    assert unit_ids and len(unit_ids) == len(set(unit_ids))


@pytest.mark.parametrize("task", [LlmTask.TYPOS, LlmTask.DISFLUENCY])
def test_text_tasks_cover_every_cue_exactly_once(task, example_project, example_cues):
    data = build_input(example_project, example_cues, task)
    ids = [c["id"] for chunk in data["chunks"] for c in chunk["cues"]]
    assert sorted(ids) == sorted(c.id for c in example_cues)


def test_match_skips_locked_segments(example_project, example_cues):
    data = build_input(example_project, example_cues, LlmTask.MATCH)
    sent = {s["segment_id"] for chunk in data["chunks"] for s in chunk["segments"]}
    locked = {s.id for s in example_project.cutlist.segments if s.locked or s.match.method == "user"}
    assert locked and not locked & sent
    assert sent == {s.id for s in example_project.cutlist.segments} - locked


def test_highlights_respects_selections(example_project, example_cues):
    example_project.selections.highlights = {"U02": False}
    data = build_input(example_project, example_cues, LlmTask.HIGHLIGHTS)
    assert "U02" not in [c["unit_id"] for c in data["chunks"]]
    assert data["limits"]["target_ms"] == example_project.settings.highlights.target_ms


def test_export_needs_analysis(example_project, example_cues, tmp_path):
    example_project.cutlist = None
    for task in (LlmTask.MATCH, LlmTask.HIGHLIGHTS):
        with pytest.raises(ValueError, match="剪輯清單"):
            export_bundle(example_project, example_cues, task, tmp_path)
    example_project.outline = None
    with pytest.raises(ValueError, match="大綱"):
        export_bundle(example_project, example_cues, LlmTask.TYPOS, tmp_path)


def test_highlights_leave_out_unselected_axes(example_project, example_cues):
    """主軸取消勾選後，只屬於它的細項（標題與字幕）都不送出。"""
    project = example_project
    axis = next(a.id for a in project.outline.axes if any(s.axis_ids == [a.id] for s in project.cutlist.segments))
    project.selections.highlights = {axis: False}
    segments = project.cutlist.segments
    shared = next(s for s in segments if s.axis_ids == [axis])
    shared.axis_ids = [axis, next(a.id for a in project.outline.axes if a.id != axis)]
    kept = [s for s in segments if s.axis_ids != [axis]]
    items = {s.item_id for s in segments if s.item_id} - {s.item_id for s in kept}
    assert items
    data = build_input(project, example_cues, LlmTask.HIGHLIGHTS)
    sent_items = {i["item_id"] for chunk in data["chunks"] for i in chunk["items"]}
    assert not items & sent_items
    assert shared.item_id in sent_items
    sent = {c["id"] for chunk in data["chunks"] for c in chunk["cues"]}
    assert sent == {
        c.id for c in example_cues if any(c.start_ms < s.effective.end_ms and c.end_ms > s.effective.start_ms for s in kept)
    }


def test_export_bundle_replaces_symlinks_instead_of_writing_through(example_project, example_cues, tmp_path):
    out = tmp_path / "llm"
    out.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep", encoding="utf-8")
    targets = [out / "match_prompt.md", out / "match_input.json"]
    for target in targets:
        target.symlink_to(victim)

    export_bundle(example_project, example_cues, LlmTask.MATCH, out)

    assert victim.read_text(encoding="utf-8") == "keep"
    assert not any(t.is_symlink() for t in targets)
    assert "match_result.json" in targets[0].read_text(encoding="utf-8")
    assert json.loads(targets[1].read_text(encoding="utf-8"))["task"] == "match"


def test_chunk_requests_split_highlight_budget(example_project, example_cues, tmp_path):
    h = example_project.settings.highlights
    full = {"target_ms": h.target_ms, "min_ms": h.min_ms, "max_ms": h.max_ms}
    requests = chunk_requests(example_project, example_cues, LlmTask.HIGHLIGHTS)
    assert len(requests) > 1
    limits = [json.loads(data)["limits"] for _, data in requests]
    for key, value in full.items():
        assert abs(sum(part[key] for part in limits) - value) <= len(requests)
    lengths = [sum(c["end_ms"] - c["start_ms"] for c in chunk["cues"]) for chunk, _ in requests]
    targets = [part["target_ms"] for part in limits]
    assert targets.index(max(targets)) == lengths.index(max(lengths))

    # 手動匯出一次給全部單元，仍是整份目標
    paths = export_bundle(example_project, example_cues, LlmTask.HIGHLIGHTS, tmp_path)
    assert json.loads(paths[1].read_text(encoding="utf-8"))["limits"] == full

    # 全是零長度字幕：不縮放、不除以零
    flat = [c.model_copy(update={"end_ms": c.start_ms}) for c in example_cues]
    zero = chunk_requests(example_project, flat, LlmTask.HIGHLIGHTS)
    assert zero and all(json.loads(data)["limits"] == full for _, data in zero)
    assert chunk_requests(example_project, [], LlmTask.HIGHLIGHTS) == []
