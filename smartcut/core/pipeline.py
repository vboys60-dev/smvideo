"""管線協調（T30 擁有）：串接所有核心模組，供 CLI 與伺服器共用。

``PipelineFacade`` 是伺服器（T24）與管線之間的介面；T24 在 T30 完成前用自己的 stub 實作測試。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from smartcut.core.audio_scan import PeaksFile
from smartcut.core.models import Cue, EnvReport, LengthEstimates, Project, RenderResult, RenderSpec
from smartcut.core.progress import CancelToken, ProgressCallback

ANALYZE_WEIGHTS: dict[str, float] = {
    "probe": 0.02,
    "outline": 0.03,
    "srt": 0.02,
    "keyframes": 0.20,
    "audio": 0.60,
    "cutlist": 0.13,
}
"""分析工作各步驟的進度權重（PLAN 3.13），總和為 1。"""


@runtime_checkable
class PipelineFacade(Protocol):
    """伺服器呼叫管線的唯一入口。所有方法都是同步的；長時間方法由 JobManager 放到背景執行緒。"""

    def env(self) -> EnvReport:
        """環境檢查（``GET /api/env``）。"""
        ...

    def load_cues(self, project: Project) -> list[Cue]:
        """讀取專案的 SRT（依 sha1 快取；SRT 變了要更新 ``inputs.srt.sha1`` 並回報警告）。"""
        ...

    def analyze(self, project: Project, on_progress: ProgressCallback, cancel: CancelToken) -> Project:
        """完整分析（見模組函式 ``analyze``），回傳新的 Project。"""
        ...

    def plan(self, project: Project) -> list[RenderSpec]:
        """``plan.plan_outputs``（含關鍵影格調整與檔名；``GET /api/plan``）。"""
        ...

    def estimate(self, project: Project) -> LengthEstimates:
        """``plan.estimate_lengths``（每個 PATCH 回應的 ``estimates``）。"""
        ...

    def peaks(self, project: Project) -> PeaksFile:
        """波形峰值（快取中沒有時同步計算；``GET /api/peaks``）。"""
        ...

    def render(
        self, project: Project, keys: Sequence[str] | None, on_progress: ProgressCallback, cancel: CancelToken
    ) -> list[RenderResult]:
        """``render_all``：呼叫前伺服器已檢查確認 hash。"""
        ...


def analyze(project: Project, on_progress: ProgressCallback | None = None, cancel: CancelToken | None = None) -> Project:
    """probe → 解析大綱 → 讀 SRT → 關鍵影格 → 音訊掃描（峰值＋靜音）→ 剪輯清單（沿用舊 cutlist 合併）→
    精華候選 → 錯字候選。回傳更新後的新 Project（不修改輸入）；``review`` 清空（需要重新確認）。"""
    raise NotImplementedError("T30: analyze")


def render_all(
    project: Project,
    keys: Sequence[str] | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> list[RenderResult]:
    """檢查確認 hash（不一致丟 ``ConfirmRequired``）→ ``plan_outputs`` → 逐支 ``render`` →
    chapters.txt、report.md、cutlist.json／csv。``keys`` 為 None 時輸出全部已啟用的成品。"""
    raise NotImplementedError("T30: render_all")


class ConfirmRequired(RuntimeError):
    """剪輯清單尚未確認，或確認後又有修改（hash 不一致）。"""


class DefaultFacade:
    """``PipelineFacade`` 的正式實作（T30）。"""

    def __init__(self) -> None:
        raise NotImplementedError("T30: DefaultFacade")
