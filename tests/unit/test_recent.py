"""最近開啟清單（T17）：排序、去重、上限 20 筆、略過已不存在的專案、壞檔容錯。

recent.json 放在 conftest 指定的 SMARTCUT_HOME/config 下，測試不會寫到真正的家目錄。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from smartcut.core import recent
from smartcut.core.paths import config_dir


def _make_project(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    project = folder / "project.smartcut.json"
    project.write_text(json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8")
    return project


def test_empty_when_nothing_recorded() -> None:
    assert recent.recent_list() == []


def test_add_then_list_returns_entry_with_name(tmp_path: Path) -> None:
    project = _make_project(tmp_path / "a", "小法課程")
    recent.recent_add(project)

    entries = recent.recent_list()
    assert [e.path for e in entries] == [str(project)]
    assert entries[0].name == "小法課程"
    assert entries[0].opened_at  # ISO 字串，非空


def test_explicit_name_wins(tmp_path: Path) -> None:
    project = _make_project(tmp_path / "a", "原名")
    recent.recent_add(project, name="自訂名稱")
    assert recent.recent_list()[0].name == "自訂名稱"


def test_default_name_falls_back_to_folder_name(tmp_path: Path) -> None:
    folder = tmp_path / "2026課程"
    folder.mkdir()
    project = folder / "project.smartcut.json"
    project.write_text("not json", encoding="utf-8")
    recent.recent_add(project)
    assert recent.recent_list()[0].name == "2026課程"


def test_newest_first(tmp_path: Path) -> None:
    first = _make_project(tmp_path / "a", "A")
    second = _make_project(tmp_path / "b", "B")
    recent.recent_add(first)
    recent.recent_add(second)
    assert [e.path for e in recent.recent_list()] == [str(second), str(first)]


def test_sorting_uses_real_time_not_string_order(tmp_path: Path) -> None:
    older = _make_project(tmp_path / "a", "較早")
    newer = _make_project(tmp_path / "b", "較晚")
    # 台北 10:00（UTC 02:00）早於 UTC 03:00，但字串比較會反過來
    payload = [
        {"path": str(newer), "name": "較晚", "opened_at": "2026-12-24T03:00:00+00:00"},
        {"path": str(older), "name": "較早", "opened_at": "2026-12-24T10:00:00+08:00"},
    ]
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "recent.json").write_text(json.dumps(payload), encoding="utf-8")

    assert [e.name for e in recent.recent_list()] == ["較晚", "較早"]


def test_same_path_is_kept_once_and_moved_to_front(tmp_path: Path) -> None:
    first = _make_project(tmp_path / "a", "A")
    second = _make_project(tmp_path / "b", "B")
    recent.recent_add(first)
    recent.recent_add(second)
    recent.recent_add(first, name="A 新名稱")

    entries = recent.recent_list()
    assert [e.path for e in entries] == [str(first), str(second)]
    assert entries[0].name == "A 新名稱"


def test_relative_and_absolute_paths_are_the_same_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    project = _make_project(tmp_path / "proj", "P")
    monkeypatch.chdir(tmp_path)
    recent.recent_add("proj/project.smartcut.json")
    recent.recent_add(project)

    entries = recent.recent_list()
    assert len(entries) == 1
    assert Path(entries[0].path).is_absolute()


def test_keeps_at_most_max_recent(tmp_path: Path) -> None:
    projects = [_make_project(tmp_path / f"p{i:02d}", f"專案{i:02d}") for i in range(recent.MAX_RECENT + 5)]
    for project in projects:
        recent.recent_add(project)

    entries = recent.recent_list()
    assert len(entries) == recent.MAX_RECENT == 20
    # 最新的在前面，最舊的 5 筆被擠掉
    assert entries[0].path == str(projects[-1])
    assert str(projects[0]) not in [e.path for e in entries]


def test_missing_project_files_are_skipped(tmp_path: Path) -> None:
    keep = _make_project(tmp_path / "keep", "保留")
    gone = _make_project(tmp_path / "gone", "會刪除")
    recent.recent_add(keep)
    recent.recent_add(gone)
    gone.unlink()

    assert [e.path for e in recent.recent_list()] == [str(keep)]


def test_corrupt_recent_file_is_treated_as_empty(tmp_path: Path) -> None:
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "recent.json").write_text("{ 壞掉的 JSON", encoding="utf-8")
    assert recent.recent_list() == []

    project = _make_project(tmp_path / "a", "A")
    recent.recent_add(project)  # 寫入時覆蓋壞檔
    assert [e.path for e in recent.recent_list()] == [str(project)]


def test_bad_single_entry_is_ignored(tmp_path: Path) -> None:
    project = _make_project(tmp_path / "a", "A")
    payload = [{"path": 123}, {"path": str(project), "name": "A", "opened_at": "2026-12-24T10:00:00+08:00"}]
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "recent.json").write_text(json.dumps(payload), encoding="utf-8")

    assert [e.name for e in recent.recent_list()] == ["A"]


def test_recent_file_lives_in_config_dir(tmp_path: Path, smartcut_home: Path) -> None:
    recent.recent_add(_make_project(tmp_path / "a", "A"))
    assert (smartcut_home / "config" / "recent.json").is_file()
