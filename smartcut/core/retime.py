"""字幕重新計時（T11 擁有，PLAN 3.8）。

``MeasuredPiece`` 的填法（T23 依 ``docs/spike-ffmpeg.md`` 第 10.4 節）：輸出時間 = ``O_i + (src − s_i) + Δ_i``，
其中 ``O_i`` 是前面各片段**實測**長度 ``D`` 的總和、``Δ_i`` 是實測的視訊起點延遲。所以渲染器應填
``src_start_ms = s_i``、``out_offset_ms = O_i + Δ_i``、``out_dur_ms = D_i − Δ_i``；本模組不自行推算任何長度。
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence

from smartcut.core.models import Cue, MeasuredPiece, TypoCandidate, TypoDecision


def apply_typo_fixes(cues: Sequence[Cue], overrides: Sequence[TypoCandidate]) -> list[Cue]:
    """套用錯字修正：只套 ``decision=fixed`` 且 ``fixed_text`` 不是 None 的項目，
    把 ``text[char_start:char_end]`` 換成 ``fixed_text``（同一 cue 多處時由後往前換，索引以原文為準）。
    ``text[char_start:char_end] != original`` 的項目略過（原文已變）。回傳新的 cue 清單，不修改輸入。
    """
    by_cue: dict[str, list[TypoCandidate]] = {}
    for fix in overrides:
        if fix.decision == TypoDecision.FIXED and fix.fixed_text is not None:
            by_cue.setdefault(fix.cue_id, []).append(fix)

    result: list[Cue] = []
    for cue in cues:
        text = cue.text
        applied_from = None  # 上一個已套用項目的起點（原文索引）
        for fix in sorted(by_cue.get(cue.id, []), key=lambda f: (f.char_start, f.char_end), reverse=True):
            start, end = fix.char_start, fix.char_end
            if end > len(cue.text) or cue.text[start:end] != fix.original:
                continue
            if applied_from is not None and (end > applied_from or start == applied_from):
                continue  # 和已套用的範圍重疊
            text = text[:start] + fix.fixed_text + text[end:]
            applied_from = start
        result.append(cue.model_copy(update={"text": text}))
    return result


def retime_cues(
    cues: Sequence[Cue],
    measured_pieces: Sequence[MeasuredPiece],
    min_keep_ms: int,
    overrides: Sequence[TypoCandidate] = (),
) -> list[Cue]:
    """把來源時間軸的 cue 映射到輸出時間軸。

    先 ``apply_typo_fixes(cues, overrides)``。對第 i 段 ``[a_i, b_i)``（``src_start_ms``／``src_end_ms``）
    與偏移 ``o_i``（``out_offset_ms``）：和它有交集的 cue →
    ``new_start = max(c.start, a_i) - a_i + o_i``、``new_end = min(c.end, b_i) - a_i + o_i``；
    ``new_end`` 另外不超過 ``o_i + out_dur_ms``（實測長度）。截斷後短於 ``min_keep_ms`` 就捨棄。同一 cue 跨兩段時會產生兩則（各自截斷），不會跨段。
    輸出依時間排序，沿用來源 cue 的 id 與 text。
    """
    fixed = apply_typo_fixes(cues, overrides)
    offsets = sorted(p.out_offset_ms for p in measured_pieces)
    result: list[Cue] = []
    for piece in measured_pieces:
        a, b, offset = piece.src_start_ms, piece.src_end_ms, piece.out_offset_ms
        out_end = offset + piece.out_dur_ms
        # 實測值若讓相鄰兩段在輸出上略為重疊，以下一段的起點為準，字幕才不會跨段
        following = bisect_right(offsets, offset)
        if following < len(offsets):
            out_end = min(out_end, offsets[following])
        for cue in fixed:
            if cue.start_ms >= b or cue.end_ms <= a:
                continue
            start = max(cue.start_ms, a) - a + offset
            end = min(min(cue.end_ms, b) - a + offset, out_end)
            if end <= start or end - start < min_keep_ms:
                continue
            result.append(
                Cue(id=cue.id, srt_index=cue.srt_index, start_ms=start, end_ms=end, text=cue.text)
            )
    result.sort(key=lambda c: (c.start_ms, c.end_ms))
    return result
