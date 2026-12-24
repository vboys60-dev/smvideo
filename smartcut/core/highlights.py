"""精華候選產生（T22 擁有，需求 5.5）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, Cutlist, HighlightCandidate, HighlightSettings, OutlineTree

MIN_WINDOW_MS = 20_000
MAX_WINDOW_MS = 90_000


def build_highlight_candidates(
    outline: OutlineTree,
    cutlist: Cutlist,
    cues: Sequence[Cue],
    settings: HighlightSettings,
) -> list[HighlightCandidate]:
    """依單元長度比例分配目標，用連續句子組成 20–90 秒的候選窗，以單元核心與細項標題的相似度評分。

    候選總長約為 ``target_ms × pool_factor``（1.4–1.6 倍）；每個有字幕的單元至少一個候選；
    頭尾對齊句子邊界。``selected`` 預設：分數由高到低選到接近 target_ms 為止。ID ``H001`` 起依時間排序。
    """
    raise NotImplementedError("T22: build_highlight_candidates")
