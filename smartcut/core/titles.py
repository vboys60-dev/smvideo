"""課程標題字軌（T13 擁有，PLAN 3.9、需求 6.1）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, MeasuredPiece, OutlineTree, Product, TitleTrackSettings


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
    """
    raise NotImplementedError("T13: build_title_cues")
