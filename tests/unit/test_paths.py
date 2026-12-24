"""執行時資料位置（T17）：SMARTCUT_HOME 覆寫、XDG、macOS 路徑、輸出資料夾與專案檔名。

所有測試都用 tmp_path 與 monkeypatch，不會碰到真正的家目錄（conftest 的 autouse 已把 SMARTCUT_HOME 指到暫存資料夾）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smartcut.core import paths
from smartcut.core.project_io import PROJECT_FILENAME


def test_smartcut_home_override_puts_cache_and_config_under_it(smartcut_home: Path) -> None:
    assert paths.cache_root() == smartcut_home / "cache"
    assert paths.config_dir() == smartcut_home / "config"


def test_glossary_and_typo_dict_live_in_config_dir(smartcut_home: Path) -> None:
    assert paths.glossary_path() == smartcut_home / "config" / "glossary.tsv"
    assert paths.typo_dict_path() == smartcut_home / "config" / "typo_dict.tsv"


def test_linux_defaults_follow_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SMARTCUT_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(paths, "_is_macos", lambda: False)

    assert paths.cache_root() == tmp_path / ".cache" / "smartcut"
    assert paths.config_dir() == tmp_path / ".config" / "smartcut"


def test_xdg_env_vars_are_used_when_absolute(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SMARTCUT_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xc"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xg"))
    monkeypatch.setattr(paths, "_is_macos", lambda: False)

    assert paths.cache_root() == tmp_path / "xc" / "smartcut"
    assert paths.config_dir() == tmp_path / "xg" / "smartcut"


def test_relative_xdg_env_vars_are_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SMARTCUT_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    monkeypatch.setattr(paths, "_is_macos", lambda: False)

    assert paths.config_dir() == tmp_path / ".config" / "smartcut"


def test_macos_paths_use_library_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SMARTCUT_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(paths, "_is_macos", lambda: True)

    assert paths.cache_root() == tmp_path / "Library" / "Caches" / "smartcut"
    assert paths.config_dir() == tmp_path / "Library" / "Application Support" / "smartcut"


def test_default_output_dir_is_next_to_video(tmp_path: Path) -> None:
    video = tmp_path / "課程" / "2026-12-21小法課程.mp4"
    assert paths.default_output_dir(video) == tmp_path / "課程" / "2026-12-21小法課程_剪輯輸出"


def test_default_output_dir_accepts_relative_video_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    result = paths.default_output_dir("影片.mp4")
    assert result.is_absolute()
    assert result == tmp_path / "影片_剪輯輸出"


def test_project_file_name(tmp_path: Path) -> None:
    assert PROJECT_FILENAME == "project.smartcut.json"
    assert paths.project_file(tmp_path) == tmp_path / "project.smartcut.json"
