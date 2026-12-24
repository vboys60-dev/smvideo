"""輸出規劃器：Project → RenderSpec[]（T21 擁有，PLAN 3.7）。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, LengthEstimates, Project, RenderSpec


def plan_outputs(project: Project, cues: Sequence[Cue], keyframes: Sequence[int] | None) -> list[RenderSpec]:
    """依 outputs／selections／student 設定產生所有 RenderSpec（順序：單元、主軸、精簡版、精華，然後學生版）。

    - 單元短片（Q1）：勾選細項之 Segment 實際生效範圍的聯集，依時間排序；單元沒有細項時用單元範圍；
      Gap decision=merge_prev/merge_next 時併入對應段落；未決定的空檔不納入（Q3）。
    - 主軸短片：主軸時間段依時間順序串接，labels 標註當下所屬單元。
    - 精簡版：全長扣掉生效的刪除（decision=apply，或 pending 且 unreviewed_policy 為 apply）。
    - 精華：``highlights.order`` 的順序，只含 ``selected`` 的候選。
    - copy 模式：起點調整到不大於規劃起點的最大關鍵影格；兩段之間找不到關鍵影格時合併並在 warnings 說明
      （``keyframes`` 為 None 時不調整，並加警告）。pieces 不重疊、依序排列。
    - 檔名：``outputs.filename_overrides[key]`` 優先，否則 ``naming.default_filename``。
    """
    raise NotImplementedError("T21: plan_outputs")


def estimate_lengths(project: Project) -> LengthEstimates:
    """各成品的支數與總長度（不考慮關鍵影格），給大綱畫面即時顯示；10 單元的資料要在 50ms 內完成。"""
    raise NotImplementedError("T21: estimate_lengths")
