"""背景工作管理（T24 擁有，PLAN 3.13）。"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from smartcut.core.models import Job, JobChild, JobKind, JobStatus
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback

JobFn = Callable[[ProgressCallback, CancelToken], Any]
"""工作本體：收到進度回呼與取消旗標，回傳值（可轉成 dict）寫入 ``Job.result``。"""

MAX_ANALYZE_WORKERS = 2
MAX_RENDER_WORKERS = 1
MAX_FINISHED = 20
"""只保留最近結束的這麼多個工作紀錄。"""

log = logging.getLogger("smartcut.server")

_TERMINAL = (JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED)


class JobFailed(Exception):
    """工作失敗，但仍有部分結果要留在 ``Job.result``（例如多支輸出中有幾支失敗）。"""

    def __init__(self, message: str, result: Any = None) -> None:
        super().__init__(message)
        self.result = result


class JobCancelled(Cancelled):
    """工作被取消，並附上部分結果。"""

    def __init__(self, result: Any = None) -> None:
        super().__init__()
        self.result = result


@dataclass(slots=True)
class _Entry:
    job: Job
    fn: JobFn | None
    token: CancelToken
    future: Future | None = None
    started: float = 0.0
    finished: float = 0.0


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _result_dict(result: Any) -> dict[str, Any] | None:
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json", by_alias=True)
    return result if isinstance(result, dict) else None


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


class JobManager:
    """ThreadPoolExecutor：分析類（analyze／peaks／llm）最多並行 2 個，渲染類一次 1 個。狀態全部在記憶體。

    進度事件沒有 ``key`` 時 ``fraction`` 是整體進度；``key`` 對應某個子項目時是**該子項目**的進度，
    整體取子項目的平均。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, _Entry] = {}
        self._analyze = ThreadPoolExecutor(MAX_ANALYZE_WORKERS, thread_name_prefix="smartcut-analyze")
        self._render = ThreadPoolExecutor(MAX_RENDER_WORKERS, thread_name_prefix="smartcut-render")

    def submit(self, kind: JobKind, fn: JobFn, children: list[str] | None = None) -> Job:
        """排入工作並回傳初始 Job（status=queued）。``children`` 是子項目 key（例如各 RenderSpec.key）。"""
        job = Job(id=uuid.uuid4().hex, kind=kind, children=[JobChild(key=k) for k in children or []])
        entry = _Entry(job=job, fn=fn, token=CancelToken())
        pool = self._render if job.kind == JobKind.RENDER else self._analyze
        with self._lock:
            # 依結束時間淘汰：跑很久的工作剛結束時，前端還要查得到
            done = sorted((e for e in self._entries.values() if e.job.status in _TERMINAL), key=lambda e: e.finished)
            for old in done[:-MAX_FINISHED]:
                del self._entries[old.job.id]
            self._entries[job.id] = entry
            snapshot = job.model_copy(deep=True)
            entry.future = pool.submit(self._run, entry)
        return snapshot

    def get(self, job_id: str) -> Job:
        """回傳目前狀態的副本；找不到丟 KeyError。"""
        with self._lock:
            return self._entries[job_id].job.model_copy(deep=True)

    def list(self) -> list[Job]:
        """所有工作（新到舊）。"""
        with self._lock:
            return [e.job.model_copy(deep=True) for e in reversed(self._entries.values())]

    def cancel(self, job_id: str) -> Job:
        """設定取消旗標；queued 的工作直接變 cancelled。"""
        with self._lock:
            entry = self._entries[job_id]
            if entry.job.status not in _TERMINAL:
                entry.token.cancel()
                if entry.job.status == JobStatus.QUEUED:
                    if entry.future is not None:
                        entry.future.cancel()
                    self._finish(entry, JobStatus.CANCELLED)
            return entry.job.model_copy(deep=True)

    def set_result(self, job_id: str, result: Any) -> Job:
        """替已結束、沒有結果的工作補上結果（例如還在排隊就被取消的輸出工作）。"""
        with self._lock:
            entry = self._entries[job_id]
            if entry.job.status in _TERMINAL and entry.job.result is None:
                entry.job.result = _result_dict(result)
                self._finish(entry, entry.job.status)
            return entry.job.model_copy(deep=True)

    def shutdown(self, wait: bool = False) -> None:
        """取消所有工作並關閉執行緒池（伺服器結束時呼叫）。"""
        with self._lock:
            for job_id in list(self._entries):
                self.cancel(job_id)
        for pool in (self._analyze, self._render):
            pool.shutdown(wait=wait, cancel_futures=True)

    # -- 執行緒池內 --------------------------------------------------------

    def _run(self, entry: _Entry) -> None:
        with self._lock:
            if entry.job.status != JobStatus.QUEUED:
                return
            entry.job.status = JobStatus.RUNNING
            entry.job.started_at = _now()
            entry.started = time.monotonic()
        try:
            result = entry.fn(lambda p: self._progress(entry, p), entry.token)
        except Cancelled as exc:
            self._close(entry, JobStatus.CANCELLED, getattr(exc, "result", None))
        except JobFailed as exc:
            self._close(entry, JobStatus.FAILED, exc.result, str(exc))
        except Exception as exc:
            log.error("背景工作 %s 失敗", entry.job.kind, exc_info=True)
            self._close(entry, JobStatus.FAILED, None, str(exc) or type(exc).__name__)
        else:
            self._close(entry, JobStatus.DONE, result)

    def _progress(self, entry: _Entry, p: Progress) -> None:
        with self._lock:
            job = entry.job
            if job.status != JobStatus.RUNNING:
                return
            child = next((c for c in job.children if c.key == p.key), None) if p.key else None
            if child is not None:
                child.progress = _clamp(p.fraction)
                child.status = JobStatus.DONE if child.progress >= 1 else JobStatus.RUNNING
                child.eta_s = 0.0 if child.progress >= 1 else p.eta_s
                overall = sum(c.progress for c in job.children) / len(job.children)
            else:
                overall = _clamp(p.fraction)
            job.progress = _clamp(max(job.progress, overall))
            if p.message:
                job.message = p.message
            # 子步驟的 eta 不代表整體，整體剩餘時間用已經過的時間推估
            elapsed = time.monotonic() - entry.started
            job.eta_s = elapsed * (1 - job.progress) / job.progress if job.progress >= 0.02 else None

    def _close(self, entry: _Entry, status: JobStatus, result: Any, error: str | None = None) -> None:
        try:
            payload = _result_dict(result)
        except Exception as exc:  # 結果轉不成 JSON
            status, payload, error = JobStatus.FAILED, None, str(exc)
        with self._lock:
            entry.job.result = payload
            entry.job.error = error
            self._finish(entry, status)

    def _finish(self, entry: _Entry, status: JobStatus) -> None:
        job = entry.job
        reported = {
            r["key"]: JobStatus(r["status"])
            for r in (job.result or {}).get("results", [])
            if isinstance(r, dict) and "key" in r and "status" in r
        }
        for child in job.children:
            if child.key in reported:
                child.status = reported[child.key]
            elif status == JobStatus.DONE:
                child.status = JobStatus.DONE
            elif child.status != JobStatus.DONE:
                child.status = status
            if child.status == JobStatus.DONE:
                child.progress = 1.0
            child.eta_s = None
        entry.fn = None  # 閉包抓著專案與字幕快照
        entry.finished = time.monotonic()
        job.status = status
        job.finished_at = job.finished_at or _now()
        if status == JobStatus.DONE:
            job.progress, job.eta_s = 1.0, 0.0
        else:
            job.eta_s = None
