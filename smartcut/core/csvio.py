"""cutlist.csv 匯出與匯回（T25 擁有，需求 7.5）。UTF-8 BOM、CRLF、固定欄位。"""

from __future__ import annotations

from os import PathLike

from smartcut.core.models import Cutlist, DiffReport, OutlineTree, Project

CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "type",  # segment / gap / removal
    "axis",
    "unit",
    "item",
    "outline_start",
    "outline_end",
    "start",
    "end",
    "duration",
    "action",  # keep / delete / pending / merge_prev / merge_next / standalone
    "reason",
    "text",
    "flags",
    "note",
)
EDITABLE_COLUMNS: frozenset[str] = frozenset({"start", "end", "action", "note"})


def export_csv(cutlist: Cutlist, outline: OutlineTree | None, path: str | PathLike[str]) -> None:
    """匯出 CSV；時間用 ``HH:MM:SS.mmm``。"""
    raise NotImplementedError("T25: export_csv")


def import_csv(project: Project, path: str | PathLike[str], dry_run: bool = False) -> tuple[Project, DiffReport]:
    """依 ID 比對，只套用 ``EDITABLE_COLUMNS``；時間解析寬鬆（``timecode.parse_timecode``，Excel 可能改成 ``1:02.5``）。

    非法修改列在 ``rejected`` 並拒絕；回傳新的 Project（不修改輸入）與差異報告。``dry_run`` 時回傳原 project。
    """
    raise NotImplementedError("T25: import_csv")
