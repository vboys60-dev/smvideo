"""口誤重來、重複、離題偵測（T14 擁有，PLAN 4.2）。產生的 Removal 一律 decision=pending、source=heuristic。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, HeuristicsSettings, Removal


def detect_restarts(cues: Sequence[Cue], settings: HeuristicsSettings) -> list[Removal]:
    """口誤重來（kind=restart）與重複（kind=repeat）。

    - 相鄰兩句間隔 < ``restart_max_gap_ms``，前一句是後一句的前綴，或 bigram Jaccard ≥ ``repeat_sim``
      → 建議刪除前一句，原因「口誤重來」。
    - ``repeat_window_ms`` 內出現相同的句子 → 「重複」。
    - 刪除範圍對齊到 cue 邊界；``removed_text`` 是被刪 cue 的原文；``reason`` 是繁體中文說明。
    - Removal ID 暫用 ``R`` + 序號，由 cutlist 重新編號。
    """
    raise NotImplementedError("T14: detect_restarts")


def detect_offtopic(cues: Sequence[Cue], settings: HeuristicsSettings) -> list[Removal]:
    """離題／設備調整（kind=offtopic）：命中 ``offtopic_keywords`` 的句子，低信心（confidence ≤ 0.5）。"""
    raise NotImplementedError("T14: detect_offtopic")
