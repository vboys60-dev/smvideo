"""執行時的資料位置（T17 擁有，PLAN 1.4）。macOS 用 ~/Library；其他平台走 XDG。

可用環境變數 ``SMARTCUT_HOME`` 覆寫（測試用：cache／config 都放在其下）。
"""

from __future__ import annotations

import os
import sys
from os import PathLike
from pathlib import Path

from smartcut.core.project_io import PROJECT_FILENAME

APP_NAME = "smartcut"


def _home_override() -> Path | None:
    value = os.environ.get("SMARTCUT_HOME", "").strip()
    return Path(value) if value else None


def _is_macos() -> bool:
    return sys.platform == "darwin"


def _xdg_dir(env_name: str, default_rel: str) -> Path:
    """XDG 規範：環境變數必須是絕對路徑才採用，否則用預設值。"""
    raw = os.environ.get(env_name, "").strip()
    base = Path(raw) if raw and os.path.isabs(raw) else Path.home() / default_rel
    return base / APP_NAME


def cache_root() -> Path:
    """macOS：``~/Library/Caches/smartcut``；Linux：``$XDG_CACHE_HOME/smartcut``（預設 ``~/.cache/smartcut``）。"""
    override = _home_override()
    if override is not None:
        return override / "cache"
    if _is_macos():
        return Path.home() / "Library" / "Caches" / APP_NAME
    return _xdg_dir("XDG_CACHE_HOME", ".cache")


def config_dir() -> Path:
    """macOS：``~/Library/Application Support/smartcut``；Linux：``$XDG_CONFIG_HOME/smartcut``。"""
    override = _home_override()
    if override is not None:
        return override / "config"
    if _is_macos():
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return _xdg_dir("XDG_CONFIG_HOME", ".config")


def glossary_path() -> Path:
    """使用者的同義詞庫：``config_dir() / "glossary.tsv"``。"""
    return config_dir() / "glossary.tsv"


def typo_dict_path() -> Path:
    """使用者的錯字詞庫：``config_dir() / "typo_dict.tsv"``。"""
    return config_dir() / "typo_dict.tsv"


def default_output_dir(video_path: str | PathLike[str]) -> Path:
    """``<影片所在資料夾>/<影片名>_剪輯輸出``。"""
    video = Path(os.path.abspath(video_path))
    return video.parent / f"{video.stem}_剪輯輸出"


def project_file(output_dir: str | PathLike[str]) -> Path:
    """``<output_dir>/project.smartcut.json``。"""
    return Path(output_dir) / PROJECT_FILENAME
