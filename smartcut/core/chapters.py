"""YouTube 章節時間軸（T13 擁有，需求 7.5）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import MeasuredPiece, OutlineTree

MIN_CHAPTER_MS = 10_000


def build_chapters(pieces: Sequence[MeasuredPiece], outline: OutlineTree) -> str:
    """產生 YouTube 章節文字（每行 ``MM:SS 標題`` 或 ``H:MM:SS 標題``，用 ``timecode.format_youtube``）。

    章節依 ``labels.unit_id``（有細項時用「單元｜細項」以單元為主）變化切分；第一個必須是 ``00:00``；
    每章至少 ``MIN_CHAPTER_MS``，太短就併入前一章。

    - 精簡版：傳入渲染實測的 MeasuredPiece。
    - 原始影片版：呼叫端傳入 ``out_offset_ms = src_start_ms``、``out_dur_ms = src_end_ms - src_start_ms`` 的 piece
      （恆等映射）。
    """
    raise NotImplementedError("T13: build_chapters")
