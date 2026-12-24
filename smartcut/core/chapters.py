"""YouTube 章節時間軸（T13 擁有，需求 7.5）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import MeasuredPiece, OutlineTree
from smartcut.core.naming import one_line, unit_label
from smartcut.core.timecode import format_youtube

MIN_CHAPTER_MS = 10_000

_HOUR_MS = 3_600_000
_FALLBACK_TITLE = "課程"


def build_chapters(pieces: Sequence[MeasuredPiece], outline: OutlineTree) -> str:
    """產生 YouTube 章節文字（每行 ``MM:SS 標題`` 或 ``H:MM:SS 標題``，用 ``timecode.format_youtube``）。

    章節依 ``labels.unit_id``（有細項時用「單元｜細項」以單元為主）變化切分；第一個必須是 ``00:00``；
    每章至少 ``MIN_CHAPTER_MS``，太短就併入前一章。

    - 精簡版：傳入渲染實測的 MeasuredPiece。
    - 原始影片版：呼叫端傳入 ``out_offset_ms = src_start_ms``、``out_dur_ms = src_end_ms - src_start_ms`` 的 piece
      （恆等映射）。

    只在單元改變時換章，標題是「第N單元：…」。沒有單元的片段（空檔）併入前一章，位於開頭時併入第一章。
    第一章太短時沒有前一章可併，改由下一章從 ``00:00`` 開始。回傳的文字結尾沒有換行；沒有片段時是空字串。
    """
    ordered = sorted((p for p in pieces if p.out_dur_ms > 0), key=lambda p: p.out_offset_ms)
    if not ordered:
        return ""
    total_ms = max(p.out_offset_ms + p.out_dur_ms for p in ordered)
    titles = {u.id: unit_label(u) for u in outline.units}

    chapters: list[tuple[int, str]] = []  # (開始時間, 單元 ID)
    for piece in ordered:
        unit_id = piece.labels.unit_id
        if unit_id not in titles:
            continue
        if not chapters:
            chapters.append((0, unit_id))
        elif chapters[-1][1] != unit_id:
            chapters.append((piece.out_offset_ms, unit_id))
    if not chapters:
        title = one_line(outline.course.title or "") or _FALLBACK_TITLE
        return f"{format_youtube(0, total_ms >= _HOUR_MS)} {title}"

    while len(chapters) > 1:
        ends = [start for start, _ in chapters[1:]] + [total_ms]
        short = next((i for i, (c, end) in enumerate(zip(chapters, ends)) if end - c[0] < MIN_CHAPTER_MS), None)
        if short is None:
            break
        del chapters[short]
        if short == 0:
            chapters[0] = (0, chapters[0][1])
        # 併掉短章後，前後兩章可能是同一個單元
        chapters = [c for i, c in enumerate(chapters) if i == 0 or c[1] != chapters[i - 1][1]]

    force_hours = total_ms >= _HOUR_MS
    return "\n".join(f"{format_youtube(start, force_hours)} {titles[unit_id]}" for start, unit_id in chapters)
