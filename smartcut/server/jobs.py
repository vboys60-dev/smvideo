"""背景工作管理（T24 擁有，PLAN 3.13）。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from smartcut.core.models import Job, JobKind
from smartcut.core.progress import CancelToken, ProgressCallback

JobFn = Callable[[ProgressCallback, CancelToken], Any]
"""工作本體：收到進度回呼與取消旗標，回傳值（可轉成 dict）寫入 ``Job.result``。"""

MAX_ANALYZE_WORKERS = 2
MAX_RENDER_WORKERS = 1


class JobManager:
    """ThreadPoolExecutor：分析類（analyze／peaks／llm）最多並行 2 個，渲染類一次 1 個。狀態全部在記憶體。"""

    def submit(self, kind: JobKind, fn: JobFn, children: list[str] | None = None) -> Job:
        """排入工作並回傳初始 Job（status=queued）。``children`` 是子項目 key（例如各 RenderSpec.key）。"""
        raise NotImplementedError("T24: JobManager.submit")

    def get(self, job_id: str) -> Job:
        """回傳目前狀態的副本；找不到丟 KeyError。"""
        raise NotImplementedError("T24: JobManager.get")

    def list(self) -> list[Job]:
        """所有工作（新到舊）。"""
        raise NotImplementedError("T24: JobManager.list")

    def cancel(self, job_id: str) -> Job:
        """設定取消旗標；queued 的工作直接變 cancelled。"""
        raise NotImplementedError("T24: JobManager.cancel")

    def shutdown(self, wait: bool = False) -> None:
        """取消所有工作並關閉執行緒池（伺服器結束時呼叫）。"""
        raise NotImplementedError("T24: JobManager.shutdown")
