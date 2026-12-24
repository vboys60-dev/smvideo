"""執行時的資料位置（T17 擁有，PLAN 1.4）。macOS 用 ~/Library；其他平台走 XDG。

可用環境變數 ``SMARTCUT_HOME`` 覆寫（測試用：cache／config 都放在其下）。
"""

from __future__ import annotations

from os import PathLike
from pathlib import Path


def cache_root() -> Path:
    """macOS：``~/Library/Caches/smartcut``；Linux：``$XDG_CACHE_HOME/smartcut``（預設 ``~/.cache/smartcut``）。"""
    raise NotImplementedError("T17: cache_root")


def config_dir() -> Path:
    """macOS：``~/Library/Application Support/smartcut``；Linux：``$XDG_CONFIG_HOME/smartcut``。"""
    raise NotImplementedError("T17: config_dir")


def glossary_path() -> Path:
    """使用者的同義詞庫：``config_dir() / "glossary.tsv"``。"""
    raise NotImplementedError("T17: glossary_path")


def typo_dict_path() -> Path:
    """使用者的錯字詞庫：``config_dir() / "typo_dict.tsv"``。"""
    raise NotImplementedError("T17: typo_dict_path")


def default_output_dir(video_path: str | PathLike[str]) -> Path:
    """``<影片所在資料夾>/<影片名>_剪輯輸出``。"""
    raise NotImplementedError("T17: default_output_dir")


def project_file(output_dir: str | PathLike[str]) -> Path:
    """``<output_dir>/project.smartcut.json``。"""
    raise NotImplementedError("T17: project_file")
