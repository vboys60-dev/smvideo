"""匯出給 Claude Code 分析的 prompt 與資料（T15 擁有，PLAN 4.3）。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike
from pathlib import Path

from smartcut.core.models import Cue, LlmTask, Project


def export_bundle(project: Project, cues: Sequence[Cue], task: LlmTask, out_dir: str | PathLike[str]) -> list[Path]:
    """產生 ``<out_dir>/<task>_prompt.md``（指示＋輸出 JSON Schema＋規則）與 ``<out_dir>/<task>_input.json``
    （依單元分塊的資料），回傳寫出的檔案路徑。不修改 project。"""
    raise NotImplementedError("T15: export_bundle")
