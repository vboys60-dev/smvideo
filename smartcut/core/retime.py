"""字幕重新計時（T11 擁有，PLAN 3.8）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, MeasuredPiece, TypoCandidate


def apply_typo_fixes(cues: Sequence[Cue], overrides: Sequence[TypoCandidate]) -> list[Cue]:
    """套用錯字修正：只套 ``decision=fixed`` 且 ``fixed_text`` 不是 None 的項目，
    把 ``text[char_start:char_end]`` 換成 ``fixed_text``（同一 cue 多處時由後往前換，索引以原文為準）。
    ``text[char_start:char_end] != original`` 的項目略過（原文已變）。回傳新的 cue 清單，不修改輸入。
    """
    raise NotImplementedError("T11: apply_typo_fixes")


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
    raise NotImplementedError("T11: retime_cues")
