"""專案檔存取（T17）：原子寫入與 .bak、讀回一致、搬家後靠相對路徑找到輸入、輸入變動偵測、遷移鏈、確認雜湊。

測試資料以 ``contracts/examples/project.example.json`` 為底；輸入檔是在 tmp_path 底下產生的假檔案，
並把範例的輸入路徑與指紋換成這些檔案的實際值。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from smartcut.core import project_io as pio
from smartcut.core.models import (
    Decision,
    Flag,
    GapDecision,
    OverlapInfo,
    PolicyAction,
    Product,
    Project,
    ProjectWarningCode,
    Span,
    StudentItemChoice,
    StudentMode,
    TypoDecision,
)
from smartcut.core.paths import project_file

# ---------------------------------------------------------------------------
# 共用的準備工作
# ---------------------------------------------------------------------------


def _sha1_of(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _prepare(tmp_path: Path, example: dict[str, Any], folder_name: str = "課程") -> tuple[Path, Project]:
    """在 ``tmp_path/<folder_name>/素材/`` 產生三個輸入檔，並讓範例指向它們（相對路徑由 save 補上）。"""
    folder = tmp_path / folder_name
    media = folder / "素材"
    media.mkdir(parents=True)

    video = media / "2026-12-21小法課程.mp4"
    video.write_bytes(bytes(range(256)) * (3 * 4096))  # 3MB：指紋的前後各 1MB 不重疊
    srt = media / "2026-12-21小法課程.srt"
    srt.write_bytes("1\n00:00:00,000 --> 00:00:01,000\n大家好\n".encode("utf-8-sig"))
    docx = media / "2026-12-21小法課程內容.docx"
    docx.write_bytes(b"PK\x03\x04 fake docx payload")

    data = copy.deepcopy(example)
    data["inputs"] = {
        "video": {
            "path": str(video),
            "rel_path": None,
            "size": video.stat().st_size,
            "mtime_ns": video.stat().st_mtime_ns,
            "fingerprint": pio._file_fingerprint(video),
        },
        "srt": {"path": str(srt), "rel_path": None, "sha1": _sha1_of(srt), "encoding": "utf-8-sig"},
        "outline": {"path": str(docx), "rel_path": None, "sha1": _sha1_of(docx)},
    }
    data["output_dir"] = str(folder)
    return folder, Project.model_validate(data)


@pytest.fixture
def prepared(tmp_path: Path, example_project_data: dict[str, Any]) -> tuple[Path, Project]:
    return _prepare(tmp_path, example_project_data)


def _codes(warnings: list) -> list[ProjectWarningCode]:
    return [w.code for w in warnings]


# ---------------------------------------------------------------------------
# 讀寫一致性與格式
# ---------------------------------------------------------------------------


def test_save_then_load_gives_identical_project(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)

    pio.save_project(project, path)
    loaded, warnings = pio.load_project(path)

    assert loaded == project
    assert warnings == []


def test_save_then_load_round_trip_through_dump(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    loaded, _ = pio.load_project(path)

    assert loaded.model_dump(mode="json") == project.model_dump(mode="json")


def test_save_writes_utf8_unescaped_with_indent_2(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)

    text = path.read_text(encoding="utf-8")
    assert "小法課程" in text  # ensure_ascii=False
    assert "\\u" not in text
    assert text.splitlines()[1].startswith('  "')  # 縮排 2
    assert json.loads(text)["schema"] == "smartcut/project"


def test_save_sets_relative_paths_and_updated_at(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["inputs"]["video"]["rel_path"] == "素材/2026-12-21小法課程.mp4"
    assert raw["inputs"]["srt"]["rel_path"] == "素材/2026-12-21小法課程.srt"
    assert raw["inputs"]["outline"]["rel_path"] == "素材/2026-12-21小法課程內容.docx"
    assert raw["inputs"]["video"]["path"] == str(folder / "素材" / "2026-12-21小法課程.mp4")
    assert raw["updated_at"] != "2026-12-24T10:31:07+08:00"  # 由 save 更新


def test_save_creates_missing_folder(tmp_path: Path, example_project: Project) -> None:
    path = tmp_path / "新資料夾" / "子資料夾" / "project.smartcut.json"
    pio.save_project(example_project, path)
    assert path.is_file()


# ---------------------------------------------------------------------------
# 原子寫入與 .bak
# ---------------------------------------------------------------------------


def test_first_save_creates_no_bak(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    pio.save_project(project, project_file(folder))
    assert not (folder / "project.smartcut.json.bak").exists()


def test_overwrite_keeps_previous_file_as_bak(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    previous = path.read_bytes()

    project.name = "改過的名稱"
    pio.save_project(project, path)

    bak = folder / "project.smartcut.json.bak"
    assert bak.read_bytes() == previous
    assert pio.load_project(path)[0].name == "改過的名稱"


def test_no_temp_files_left_after_successful_save(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    pio.save_project(project, path)

    names = sorted(p.name for p in folder.iterdir())
    assert names == ["project.smartcut.json", "project.smartcut.json.bak", "素材"]


def _crashing_fdopen(real_fdopen: Callable[..., Any]) -> Callable[..., Any]:
    """模擬寫到一半斷電：只寫出前半段，然後丟 OSError。"""

    class _Crashing:
        def __init__(self, fh: Any) -> None:
            self._fh = fh

        def __enter__(self) -> "_Crashing":
            return self

        def __exit__(self, *exc: object) -> bool:
            self._fh.close()
            return False

        def write(self, data: bytes) -> int:
            self._fh.write(data[: len(data) // 2])
            self._fh.flush()
            raise OSError("模擬寫入中斷")

        def flush(self) -> None:
            self._fh.flush()

        def fileno(self) -> int:
            return self._fh.fileno()

    return lambda fd, mode="r", *a, **kw: _Crashing(real_fdopen(fd, mode, *a, **kw))


def _boom(*_args: object, **_kwargs: object) -> None:
    raise OSError("模擬失敗")


@pytest.mark.parametrize(
    "break_point",
    ["mid_write", "fsync", "replace"],
)
def test_interrupted_write_never_corrupts_original(
    prepared: tuple[Path, Project], monkeypatch: pytest.MonkeyPatch, break_point: str
) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    original = path.read_bytes()

    if break_point == "mid_write":
        monkeypatch.setattr(pio.os, "fdopen", _crashing_fdopen(os.fdopen))
    elif break_point == "fsync":
        monkeypatch.setattr(pio.os, "fsync", _boom)
    else:
        monkeypatch.setattr(pio.os, "replace", _boom)

    project.name = "不應該寫入"
    with pytest.raises(OSError):
        pio.save_project(project, path)
    monkeypatch.undo()

    assert path.read_bytes() == original
    loaded, _ = pio.load_project(path)
    assert loaded.name != "不應該寫入"
    leftovers = [p.name for p in folder.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_interrupted_first_write_leaves_no_partial_file(
    tmp_path: Path, example_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "新專案" / "project.smartcut.json"
    monkeypatch.setattr(pio.os, "fdopen", _crashing_fdopen(os.fdopen))
    with pytest.raises(OSError):
        pio.save_project(example_project, path)
    monkeypatch.undo()

    assert not path.exists()
    assert list(path.parent.iterdir()) == []


# ---------------------------------------------------------------------------
# 輸入檔：搬家、遺失、變動
# ---------------------------------------------------------------------------


def test_inputs_found_through_relative_paths_after_moving_folder(
    tmp_path: Path, example_project_data: dict[str, Any]
) -> None:
    folder, project = _prepare(tmp_path / "原位置", example_project_data)
    pio.save_project(project, project_file(folder))

    moved_root = tmp_path / "搬到這裡"
    moved_root.mkdir()
    new_folder = moved_root / "課程"
    shutil.move(str(folder), str(new_folder))

    loaded, warnings = pio.load_project(project_file(new_folder))

    assert _codes(warnings) == [ProjectWarningCode.INPUT_RELOCATED] * 3
    assert loaded.inputs.video.path == str(new_folder / "素材" / "2026-12-21小法課程.mp4")
    assert loaded.inputs.srt.path == str(new_folder / "素材" / "2026-12-21小法課程.srt")
    assert loaded.inputs.outline.path == str(new_folder / "素材" / "2026-12-21小法課程內容.docx")
    assert Path(loaded.inputs.video.path).is_file()
    assert all(w.path for w in warnings)


def test_save_preserves_rel_path_when_inputs_missing_after_move(
    tmp_path: Path, example_project_data: dict[str, Any]
) -> None:
    folder, project = _prepare(tmp_path / "原位置", example_project_data)
    pio.save_project(project, project_file(folder))

    new_folder = tmp_path / "搬到這裡" / "課程"
    new_folder.mkdir(parents=True)
    new_proj = project_file(new_folder)
    shutil.move(str(project_file(folder)), str(new_proj))
    stash = tmp_path / "暫存素材"
    shutil.move(str(folder / "素材"), str(stash))

    loaded, warnings = pio.load_project(new_proj)
    assert _codes(warnings) == [ProjectWarningCode.INPUT_MISSING] * 3

    pio.save_project(loaded, new_proj)
    pio.save_project(loaded, new_proj)

    shutil.move(str(stash), str(new_folder / "素材"))
    relocated, warnings_after = pio.load_project(new_proj)

    assert _codes(warnings_after) == [ProjectWarningCode.INPUT_RELOCATED] * 3
    assert relocated.inputs.video.path == str(new_folder / "素材" / "2026-12-21小法課程.mp4")
    assert relocated.inputs.srt.path == str(new_folder / "素材" / "2026-12-21小法課程.srt")
    assert relocated.inputs.outline.path == str(new_folder / "素材" / "2026-12-21小法課程內容.docx")


def test_missing_input_is_reported_not_raised(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    (folder / "素材" / "2026-12-21小法課程.srt").unlink()

    loaded, warnings = pio.load_project(path)

    assert _codes(warnings) == [ProjectWarningCode.INPUT_MISSING]
    assert warnings[0].path is not None and warnings[0].path.endswith(".srt")
    assert loaded.inputs.srt.path == project.inputs.srt.path  # 找不到時不改路徑


def test_changed_srt_is_reported(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    srt = folder / "素材" / "2026-12-21小法課程.srt"
    srt.write_bytes(srt.read_bytes() + "\n2\n00:00:01,000 --> 00:00:02,000\n新句子\n".encode("utf-8"))

    _, warnings = pio.load_project(path)
    assert _codes(warnings) == [ProjectWarningCode.INPUT_CHANGED]


def test_changed_video_is_reported(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    video = folder / "素材" / "2026-12-21小法課程.mp4"
    with video.open("ab") as fh:
        fh.write(b"extra")

    _, warnings = pio.load_project(path)
    assert _codes(warnings) == [ProjectWarningCode.INPUT_CHANGED]


def test_example_project_loads_with_three_missing_inputs(
    tmp_path: Path, example_project_data: dict[str, Any], example_project: Project
) -> None:
    path = tmp_path / "project.smartcut.json"
    path.write_text(json.dumps(example_project_data, ensure_ascii=False), encoding="utf-8")

    loaded, warnings = pio.load_project(path)

    assert _codes(warnings) == [ProjectWarningCode.INPUT_MISSING] * 3
    assert loaded == example_project


# ---------------------------------------------------------------------------
# 遷移鏈
# ---------------------------------------------------------------------------


def test_migrate_current_version_is_noop(example_project_data: dict[str, Any]) -> None:
    result, warnings = pio.migrate(example_project_data)
    assert result == example_project_data
    assert warnings == []
    assert result is not example_project_data  # 回傳副本


def test_migrate_rejects_newer_version(example_project_data: dict[str, Any]) -> None:
    data = dict(example_project_data, version=pio.PROJECT_SCHEMA_VERSION + 1)
    with pytest.raises(ValueError):
        pio.migrate(data)


@pytest.mark.parametrize("bad_version", [0, -1, "1", True, None])
def test_migrate_rejects_invalid_version(example_project_data: dict[str, Any], bad_version: Any) -> None:
    data = dict(example_project_data, version=bad_version)
    with pytest.raises(ValueError):
        pio.migrate(data)


def test_migration_chain_runs_each_step_in_order(
    example_project_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
        calls.append(1)
        data["renamed_field"] = data.pop("app_version")
        return data

    def v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
        calls.append(2)
        assert "renamed_field" in data  # 第二步看得到第一步的結果
        data["app_version"] = data.pop("renamed_field")
        return data

    monkeypatch.setattr(pio, "PROJECT_SCHEMA_VERSION", 3)
    monkeypatch.setitem(pio._MIGRATIONS, 1, v1_to_v2)
    monkeypatch.setitem(pio._MIGRATIONS, 2, v2_to_v3)

    data = dict(example_project_data, version=1)
    result, warnings = pio.migrate(data)

    assert calls == [1, 2]
    assert result["version"] == 3
    assert result["app_version"] == example_project_data["app_version"]
    assert _codes(warnings) == [ProjectWarningCode.MIGRATED]
    assert "1" in warnings[0].message and "3" in warnings[0].message
    assert data["version"] == 1  # 不改動輸入


def test_migration_from_older_version_without_step_fails(
    example_project_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pio, "PROJECT_SCHEMA_VERSION", 2)
    monkeypatch.setattr(pio, "_MIGRATIONS", {})
    with pytest.raises(ValueError):
        pio.migrate(dict(example_project_data, version=1))


def test_load_migrates_old_file_and_reports_migrated(
    tmp_path: Path, example_project_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def bump(data: dict[str, Any]) -> dict[str, Any]:
        data["ui"] = {"migrated": True}
        return data

    monkeypatch.setattr(pio, "PROJECT_SCHEMA_VERSION", 2)
    monkeypatch.setitem(pio._MIGRATIONS, 1, bump)
    path = tmp_path / "project.smartcut.json"
    path.write_text(json.dumps(dict(example_project_data, version=1), ensure_ascii=False), encoding="utf-8")

    loaded, warnings = pio.load_project(path)
    assert loaded.version == 2
    assert loaded.ui == {"migrated": True}
    assert ProjectWarningCode.MIGRATED in _codes(warnings)


# ---------------------------------------------------------------------------
# 確認雜湊
# ---------------------------------------------------------------------------


@pytest.fixture
def base(example_project: Project) -> Project:
    return example_project.model_copy(deep=True)


def _first_unit_id(p: Project) -> str:
    return p.outline.units[0].id


def _flip_gap(p: Project) -> None:
    gap = p.cutlist.gaps[0]
    gap.decision = GapDecision.STANDALONE if gap.decision != GapDecision.STANDALONE else GapDecision.DELETE


def _flip_removal(p: Project) -> None:
    rem = p.cutlist.removals[0]
    rem.decision = Decision.APPLY if rem.decision != Decision.APPLY else Decision.REJECT


def _shift_segment(p: Project) -> None:
    seg = p.cutlist.segments[0]
    eff = seg.effective
    seg.user = Span(start_ms=eff.start_ms, end_ms=eff.end_ms + 1)


def _user_equals_snapped(p: Project) -> None:
    seg = next(s for s in p.cutlist.segments if s.user is None)
    seg.user = seg.snapped.model_copy()


def _lock_segment(p: Project) -> None:
    p.cutlist.segments[0].locked = not p.cutlist.segments[0].locked


def _move_snapped(p: Project) -> None:
    seg = p.cutlist.segments[0]
    seg.user = seg.effective  # 生效範圍不變
    seg.snapped = Span(start_ms=seg.snapped.start_ms, end_ms=seg.snapped.end_ms + 1)


def _move_outline(p: Project) -> None:
    seg = p.cutlist.segments[0]
    seg.outline = Span(start_ms=seg.outline.start_ms, end_ms=seg.outline.end_ms + 1)


def _add_overlap(p: Project) -> None:
    seg = p.cutlist.segments[0]
    other = p.cutlist.segments[1]
    seg.overlap = [*seg.overlap, OverlapInfo(with_=other.id, original=seg.snapped, boundary_ms=0, assigned="other")]


def _orphan_segment(p: Project) -> None:
    seg = p.cutlist.segments[0]
    seg.flags = [*seg.flags, Flag.ORPHAN]


def _flip_selection(p: Project) -> None:
    uid = _first_unit_id(p)
    p.selections.unit_clips[uid] = not p.selections.unit_clips.get(uid, True)


def _flip_highlight(p: Project) -> None:
    cand = p.highlights.candidates[0]
    cand.selected = not cand.selected


def _shift_highlight_span(p: Project) -> None:
    cand = p.highlights.candidates[0]
    cand.user = Span(start_ms=cand.span.start_ms, end_ms=cand.span.end_ms + 500)


def _reorder_highlights(p: Project) -> None:
    p.highlights.order = list(reversed(p.highlights.order))


def _student_mode(p: Project) -> None:
    p.student.mode = StudentMode.CUT if p.student.mode != StudentMode.CUT else StudentMode.MARK


def _student_item(p: Project) -> None:
    item_id = next(iter(p.student.per_item), None) or p.outline.units[0].items[0].id
    p.student.per_item[item_id] = (
        StudentItemChoice.CUT if p.student.per_item.get(item_id) != StudentItemChoice.CUT else StudentItemChoice.KEEP
    )


def _toggle_product(p: Project) -> None:
    out = p.outputs.products[Product.UNIT_CLIPS]
    out.enabled = not out.enabled


def _toggle_ass(p: Project) -> None:
    p.outputs.ass = not p.outputs.ass


def _typo_decision(p: Project) -> None:
    t = p.typos[0]
    t.decision = TypoDecision.FIXED if t.decision != TypoDecision.FIXED else TypoDecision.PENDING
    t.fixed_text = t.fixed_text or "修正字"


def _typo_fixed_text(p: Project) -> None:
    t = next(t for t in p.typos if t.decision == TypoDecision.FIXED)
    t.fixed_text = (t.fixed_text or "") + "更"


def _snap_pad(p: Project) -> None:
    p.settings.snap.pre_pad_ms += 1


def _silence_noise(p: Project) -> None:
    p.settings.silence.noise_db -= 1


def _title_first_n(p: Project) -> None:
    p.settings.title_track.first_n_ms += 1000


def _encode_crf(p: Project) -> None:
    p.settings.encode.x264_crf += 1


def _unreviewed_gap(p: Project) -> None:
    pol = p.settings.heuristics.unreviewed_policy
    pol.gap = PolicyAction.APPLY if pol.gap != PolicyAction.APPLY else PolicyAction.KEEP


def _edit_unit_title(p: Project) -> None:
    unit = p.outline.units[0]
    unit.title = unit.title + "（改）"
    unit.edited = True


def _edit_item_time(p: Project) -> None:
    item = next(i for u in p.outline.units for i in u.items if i.ranges)
    item.ranges = [type(item.ranges[0])(start_ms=0, end_ms=1000, raw=None)]
    item.edited = True


def _edit_item_student_note(p: Project) -> None:
    item = next(i for u in p.outline.units for i in u.items if i.edited)
    item.student_note = None if item.student_note is not None else "學生版編註"


AFFECTING: dict[str, Callable[[Project], None]] = {
    "cutlist segment effective": _shift_segment,
    "segment user equals snapped": _user_equals_snapped,
    "segment locked": _lock_segment,
    "segment snapped": _move_snapped,
    "segment outline": _move_outline,
    "segment overlap": _add_overlap,
    "segment orphan": _orphan_segment,
    "gap decision": _flip_gap,
    "removal decision": _flip_removal,
    "selections": _flip_selection,
    "highlight selected": _flip_highlight,
    "highlight effective span": _shift_highlight_span,
    "highlight order": _reorder_highlights,
    "student mode": _student_mode,
    "student per_item": _student_item,
    "outputs product enabled": _toggle_product,
    "outputs ass": _toggle_ass,
    "typo decision": _typo_decision,
    "typo fixed_text": _typo_fixed_text,
    "settings.snap": _snap_pad,
    "settings.silence": _silence_noise,
    "settings.title_track": _title_first_n,
    "settings.encode": _encode_crf,
    "settings.heuristics.unreviewed_policy": _unreviewed_gap,
    "outline edited unit title": _edit_unit_title,
    "outline edited item time": _edit_item_time,
    "outline edited item student_note": _edit_item_student_note,
}


def _unaffecting_ui(p: Project) -> None:
    p.ui = {"last_tab": "outline", "timeline": {"zoom_pps": 99, "scroll_ms": 0}}


def _unaffecting_review(p: Project) -> None:
    p.review.confirmed_at = "2030-01-01T00:00:00+08:00"
    p.review.confirmed_hash = "deadbeef"


def _unaffecting_last_render(p: Project) -> None:
    p.last_render = []


def _unaffecting_updated_at(p: Project) -> None:
    p.updated_at = "2030-01-01T00:00:00+08:00"


def _unaffecting_suggestions(p: Project) -> None:
    for s in p.suggestions:
        s.status = "rejected"
    p.suggestions = p.suggestions[:1]


def _unaffecting_cutlist_meta(p: Project) -> None:
    p.cutlist.generated_at = "2030-01-01T00:00:00+08:00"
    p.cutlist.params_hash = "000000000000"


def _unaffecting_segment_note(p: Project) -> None:
    p.cutlist.segments[0].note = "只是備註"


def _unaffecting_llm_settings(p: Project) -> None:
    p.settings.llm.effort = "high"


def _unaffecting_unedited_title(p: Project) -> None:
    unit = p.outline.units[0]
    unit.edited = False
    unit.title = unit.title + "（僅顯示）"


def _unaffecting_default_selection(p: Project) -> None:
    uid = _first_unit_id(p)
    p.selections.unit_clips.pop(uid, None)
    p.selections.unit_clips[uid] = True  # True 與未列入等價


UNAFFECTING: dict[str, Callable[[Project], None]] = {
    "ui": _unaffecting_ui,
    "review": _unaffecting_review,
    "last_render": _unaffecting_last_render,
    "updated_at": _unaffecting_updated_at,
    "suggestions": _unaffecting_suggestions,
    "cutlist meta": _unaffecting_cutlist_meta,
    "segment note": _unaffecting_segment_note,
    "settings.llm": _unaffecting_llm_settings,
    "unedited outline title": _unaffecting_unedited_title,
    "selection True vs absent": _unaffecting_default_selection,
}


def test_hash_is_stable_and_format_is_sha1_hex(base: Project) -> None:
    h = pio.compute_confirm_hash(base)
    assert h == pio.compute_confirm_hash(base.model_copy(deep=True))
    assert len(h) == 40 and all(c in "0123456789abcdef" for c in h)


def test_hash_survives_save_and_load(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    before = pio.compute_confirm_hash(project)
    pio.save_project(project, project_file(folder))
    loaded, _ = pio.load_project(project_file(folder))
    assert pio.compute_confirm_hash(loaded) == before


@pytest.mark.parametrize("name", sorted(AFFECTING))
def test_output_affecting_change_changes_hash(base: Project, name: str) -> None:
    before = pio.compute_confirm_hash(base)
    changed = base.model_copy(deep=True)
    AFFECTING[name](changed)
    assert changed.model_dump(mode="json") != base.model_dump(mode="json"), "測試資料沒有真的改到"
    assert pio.compute_confirm_hash(changed) != before


@pytest.mark.parametrize("name", sorted(UNAFFECTING))
def test_unrelated_change_keeps_hash(base: Project, name: str) -> None:
    before = pio.compute_confirm_hash(base)
    changed = base.model_copy(deep=True)
    UNAFFECTING[name](changed)
    assert pio.compute_confirm_hash(changed) == before


def test_hash_covers_snapped_when_user_range_is_set(base: Project) -> None:
    """手動範圍沒動、只有 snapped 變：生效範圍相同，學生版規劃仍可能不同。"""
    _lock_segment(base)
    base.cutlist.segments[0].user = base.cutlist.segments[0].effective
    before = pio.compute_confirm_hash(base)
    changed = base.model_copy(deep=True)
    _move_snapped(changed)
    assert pio.compute_confirm_hash(changed) != before


@pytest.mark.parametrize("lost_cut", [True, False])
def test_hash_covers_keep_only_when_a_lost_item_is_cut(base: Project, lost_cut: bool) -> None:
    """大綱已不存在的細項設為 cut 時，「保留」會改變學生版規劃，要重新確認；否則等同未列入。"""
    item_id = base.outline.units[0].items[0].id
    base.student.per_item.pop(item_id, None)
    if lost_cut:
        base.student.per_item["U99-01"] = StudentItemChoice.CUT
    before = pio.compute_confirm_hash(base)
    changed = base.model_copy(deep=True)
    changed.student.per_item[item_id] = StudentItemChoice.KEEP
    assert (pio.compute_confirm_hash(changed) != before) is lost_cut


def test_hash_ignores_ui_even_with_big_change(base: Project) -> None:
    before = pio.compute_confirm_hash(base)
    changed = base.model_copy(deep=True)
    changed.ui = {"anything": list(range(1000))}
    assert pio.compute_confirm_hash(changed) == before


def test_edited_item_student_note_confirm_hash_and_student_variant(base: Project, example_cues: list) -> None:
    from smartcut.core.plan import plan_outputs

    def _item(p: Project):
        return next(i for u in p.outline.units for i in u.items if i.id == "U08-02")

    base.student.mode = StudentMode.CUT
    _item(base).edited = True
    assert _item(base).student_note is not None

    # 改文字內容但維持非 None：hash 不變（布林，不是文字）
    reworded = base.model_copy(deep=True)
    _item(reworded).student_note = "另一段編註文字"
    assert pio.compute_confirm_hash(reworded) == pio.compute_confirm_hash(base)

    # 清空 student_note：hash 必須改變；再新增回來：hash 變回原值
    cleared = base.model_copy(deep=True)
    _item(cleared).student_note = None
    assert pio.compute_confirm_hash(cleared) != pio.compute_confirm_hash(base)

    readded = cleared.model_copy(deep=True)
    _item(readded).student_note = "重新加上編註"
    assert pio.compute_confirm_hash(readded) != pio.compute_confirm_hash(cleared)
    assert pio.compute_confirm_hash(readded) == pio.compute_confirm_hash(base)

    # 只在 outputs.student_variant=True（學生版）時才影響輸出規劃
    base.outputs.student_variant = False
    cleared.outputs.student_variant = False
    assert plan_outputs(base, example_cues, None) == plan_outputs(cleared, example_cues, None)

    base.outputs.student_variant = True
    cleared.outputs.student_variant = True
    assert pio.compute_confirm_hash(cleared) != pio.compute_confirm_hash(base)
    assert plan_outputs(base, example_cues, None) != plan_outputs(cleared, example_cues, None)


def test_edited_axis_unit_nos_changes_hash(base: Project) -> None:
    base.outline.axes[0].edited = True  # 先設好，確保差異只來自 unit_nos
    before = pio.compute_confirm_hash(base)

    changed = base.model_copy(deep=True)
    changed.outline.axes[0].unit_nos = [1, 4]
    assert pio.compute_confirm_hash(changed) != before

    # 順序與重複不影響輸出，不必重新確認
    reordered = base.model_copy(deep=True)
    reordered.outline.axes[0].unit_nos = [9, 1, 4, 4]
    assert pio.compute_confirm_hash(reordered) == before


def test_unedited_axis_unit_nos_keeps_hash(base: Project) -> None:
    axis = base.outline.axes[0]
    assert axis.edited is False
    before = pio.compute_confirm_hash(base)
    axis.unit_nos = [1, 4]
    assert pio.compute_confirm_hash(base) == before


def test_input_content_change_changes_hash_but_path_does_not() -> None:
    """契約 2.1.0：換掉輸入檔內容要重新確認；路徑改變（搬家）不影響。"""
    import json as _json
    from pathlib import Path as _Path

    from smartcut.core.models import Project as _Project
    from smartcut.core.project_io import compute_confirm_hash as _hash

    root = _Path(__file__).resolve().parents[2]
    base = _Project.model_validate(_json.loads((root / "contracts/examples/project.example.json").read_text(encoding="utf-8")))
    h0 = _hash(base)
    moved = base.model_copy(deep=True)
    moved.inputs.video.path = "/elsewhere/" + _Path(moved.inputs.video.path).name
    assert _hash(moved) == h0
    for mutate in (
        lambda p: setattr(p.inputs.srt, "sha1", "0" * 40),
        lambda p: setattr(p.inputs.outline, "sha1", "1" * 40),
        lambda p: setattr(p.inputs.video, "size", (p.inputs.video.size or 0) + 1),
    ):
        changed = base.model_copy(deep=True)
        mutate(changed)
        assert _hash(changed) != h0


# ---------------------------------------------------------------------------
# P1：節點 ID、影片變更、無法序列化的文字
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["units", "axes"])
@pytest.mark.parametrize("bad", ["/../../../victim", "..", "U1", "U01\n", "U01/x", ""])
def test_load_rejects_unsafe_node_id(tmp_path: Path, example_project_data: dict[str, Any], kind: str, bad: str) -> None:
    example_project_data["outline"][kind][0]["id"] = bad
    path = tmp_path / "project.smartcut.json"
    path.write_text(json.dumps(example_project_data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="ID 不合法"):
        pio.load_project(path)


def test_load_accepts_three_digit_node_id(tmp_path: Path, example_project_data: dict[str, Any]) -> None:
    example_project_data["outline"]["units"][0]["id"] = "U100"
    path = tmp_path / "project.smartcut.json"
    path.write_text(json.dumps(example_project_data, ensure_ascii=False), encoding="utf-8")
    assert pio.load_project(path)[0].outline.units[0].id == "U100"


def test_video_changed_ignores_mtime_but_sees_same_size_content(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    pio.save_project(project, path)
    video = Path(project.inputs.video.path)

    os.utime(video, ns=(1, 1))  # 只改時間戳記
    assert not pio.video_changed(project.inputs.video)
    assert pio.load_project(path)[1] == []

    data = bytearray(video.read_bytes())
    data[0] ^= 0xFF  # 大小相同、內容不同
    video.write_bytes(data)
    os.utime(video, ns=(project.inputs.video.mtime_ns, project.inputs.video.mtime_ns))
    assert pio.video_changed(project.inputs.video)
    assert _codes(pio.load_project(path)[1]) == [ProjectWarningCode.INPUT_CHANGED]


def test_load_rejects_lone_surrogate(tmp_path: Path, example_project_data: dict[str, Any]) -> None:
    example_project_data["name"] = "壞\ud800"
    path = tmp_path / "project.smartcut.json"
    path.write_text(json.dumps(example_project_data), encoding="utf-8")  # ensure_ascii：檔案裡是 \\ud800 跳脫字元
    with pytest.raises(ValueError, match="無法存檔的字元"):
        pio.load_project(path)


def test_save_without_backup_leaves_bak_alone(prepared: tuple[Path, Project]) -> None:
    folder, project = prepared
    path = project_file(folder)
    bak = path.with_name(path.name + ".bak")
    pio.save_project(project, path)
    pio.save_project(project, path, backup=False)
    assert not bak.exists()


def test_outline_warning_when_unreadable(prepared: tuple[Path, Project]) -> None:
    _, project = prepared
    outline = Path(project.inputs.outline.path)
    outline.chmod(0)
    try:
        warning = pio.outline_warning(project)
    finally:
        outline.chmod(0o644)
    assert warning is not None and warning.code == ProjectWarningCode.INPUT_CHANGED
    assert warning.message == "無法讀取大綱檔，無法確認是否有變更" and warning.path == str(outline)
