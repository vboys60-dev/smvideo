"""report.md 與 chapters.txt（T25 擁有，需求 7.5）。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike

from smartcut.core.models import OutlineTree, Project, RenderResult


def write_report(project: Project, results: Sequence[RenderResult], path: str | PathLike[str]) -> None:
    """寫出 report.md：各段長度、刪掉的總時間、待確認項目、大綱時間疑點（outline_issues、review_notes）、
    copy 模式未生效的刪除、錯字修正數、``MID_CUE_MANUAL`` 清單、未審核項目。"""
    raise NotImplementedError("T25: write_report")


def write_chapters(results: Sequence[RenderResult], outline: OutlineTree, path: str | PathLike[str]) -> None:
    """寫出 chapters.txt：精簡版的章節（``key == "condensed"`` 的實測 pieces），另附原始影片版本。"""
    raise NotImplementedError("T25: write_chapters")
