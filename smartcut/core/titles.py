"""課程標題字軌（T13 擁有，PLAN 3.9、需求 6.1）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from smartcut.core.models import (
    CourseInfo,
    Cue,
    MeasuredPiece,
    OutlineTree,
    PieceLabels,
    Product,
    TitleLevel,
    TitleMode,
    TitleTrackSettings,
)
from smartcut.core.naming import axis_label, one_line, unit_label


@dataclass
class _Run:
    """輸出時間軸上一段「顯示內容相同」的連續範圍。"""

    start_ms: int
    end_ms: int
    key: tuple[tuple[TitleLevel, str], ...]
    lines: list[str]


def _course_line(course: CourseInfo) -> str:
    parts = (one_line(course.title or ""), one_line(course.date_text or course.date_iso or ""))
    return "　".join(p for p in parts if p)


def build_title_cues(
    measured_pieces: Sequence[MeasuredPiece],
    outline: OutlineTree,
    settings: TitleTrackSettings,
    product: Product,
) -> list[Cue]:
    """依輸出時間軸（``MeasuredPiece.out_offset_ms``／``out_dur_ms``）產生標題字幕。

    - 每行內容：課程名稱＋日期（``course``，只在影片開頭）、主軸「01 法服與派別規範」、
      單元「第一單元：…」、細項標題；依 ``settings.levels`` 選取，多行以 ``\\n`` 合併成一則。
    - 標籤組合（``labels``）一變就開新的一則；相鄰且組合相同的片段合併。
    - ``persist``：持續到下一次變化；``first_n``：顯示 ``min(first_n_ms, 該組合的長度)``。
    - ``product == axis_clips`` 時強制包含「主軸＋當下原單元」兩行。
    - cue id 為 ``T0001``、``T0002``…，``srt_index`` 從 1 起。

    「組合」只看有顯示出來的層級：例如只勾單元時，同一單元內換細項不會重新開一則。
    沒有任何可顯示標籤的片段（例如精簡版的空檔）期間不顯示標題。
    課程行併在影片的第一則裡，顯示時間依 ``mode`` 和該則其他行相同。
    """
    levels = set(settings.levels)
    if product == Product.AXIS_CLIPS:
        levels |= {TitleLevel.AXIS, TitleLevel.UNIT}

    axes = {a.id: axis_label(a) for a in outline.axes}
    units = {u.id: unit_label(u) for u in outline.units}
    items = {i.id: one_line(i.title) for u in outline.units for i in u.items}

    def describe(labels: PieceLabels) -> tuple[tuple[tuple[TitleLevel, str], ...], list[str]]:
        key: list[tuple[TitleLevel, str]] = []
        lines: list[str] = []
        for level, node_id, names in (
            (TitleLevel.AXIS, labels.axis_id, axes),
            (TitleLevel.UNIT, labels.unit_id, units),
            (TitleLevel.ITEM, labels.item_id, items),
        ):
            text = names.get(node_id) if level in levels and node_id else None
            if text:
                key.append((level, node_id))
                lines.append(text)
        return tuple(key), lines

    runs: list[_Run] = []
    for piece in sorted(measured_pieces, key=lambda p: p.out_offset_ms):
        if piece.out_dur_ms <= 0:
            continue
        key, lines = describe(piece.labels)
        end = piece.out_offset_ms + piece.out_dur_ms
        if runs and runs[-1].key == key:
            runs[-1].end_ms = max(runs[-1].end_ms, end)
        else:
            runs.append(_Run(piece.out_offset_ms, end, key, lines))

    if runs and TitleLevel.COURSE in levels:
        course = _course_line(outline.course)
        if course:
            runs[0].lines = [course, *runs[0].lines]

    cues: list[Cue] = []
    for index, run in enumerate(runs):
        if not run.lines:
            continue
        end = run.end_ms
        if settings.mode == TitleMode.FIRST_N:
            end = min(end, run.start_ms + settings.first_n_ms)
        # 實測長度的捨入可能讓相鄰片段重疊 1ms，標題不可互相重疊
        if index + 1 < len(runs):
            end = min(end, runs[index + 1].start_ms)
        if end <= run.start_ms:
            continue
        number = len(cues) + 1
        cues.append(
            Cue(id=f"T{number:04d}", srt_index=number, start_ms=run.start_ms, end_ms=end, text="\n".join(run.lines))
        )
    return cues
