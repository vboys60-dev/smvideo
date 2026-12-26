"""工作端點（T24 擁有）：analyze、render、jobs。規格見 docs/api.md「背景工作」。"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter

from smartcut.core.models import (
    AnalyzeRequest,
    HighlightsState,
    JobKind,
    JobStatus,
    Project,
    ProjectWarningCode,
    RenderRequest,
    RenderResult,
    RenderStatus,
    ReviewState,
)
from smartcut.core.pipeline import merge_results
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback
from smartcut.core.project_io import compute_confirm_hash, video_changed
from smartcut.server.common import State, api_error, reply, to_json
from smartcut.server.jobs import JobCancelled, JobFailed
from smartcut.server.state import ServerState

router = APIRouter()


def _require_inputs(project: Project, *names: str) -> None:
    labels = {"video": "影片", "srt": "字幕", "outline": "大綱"}
    for name in names:
        path = getattr(project.inputs, name).path
        if not os.path.isfile(path):
            raise api_error(400, "INPUT_NOT_FOUND", f"找不到{labels[name]}檔：{path}")


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------


def _analyze_job(state: ServerState, snapshot: Project, generation: int):
    def run(on_progress: ProgressCallback, cancel: CancelToken) -> dict[str, Any]:
        result = state.facade.analyze(snapshot, on_progress, cancel)
        with state.lock:
            cancel.raise_if_cancelled()
            if state.generation != generation:
                raise JobFailed("分析期間專案已經換掉，結果沒有套用")
            current = state.require()
            # 分析期間只有 ui 與 last_render（輸出完成寫回）可能變動；輸出資料夾以專案檔所在處為準；分析後需要重新確認
            state.commit(
                result.model_copy(
                    update={
                        "ui": current.ui,
                        "output_dir": current.output_dir,
                        # 大綱編號位移時 analyze 會清空 last_render（舊 key 已不對應），其他情況保留分析期間的新結果
                        "last_render": [] if snapshot.last_render and not result.last_render else current.last_render,
                        "review": ReviewState(),
                        "reanalyze_needed": False,
                    }
                ),
                save_now=True,
            )
            state.warnings = [w for w in state.warnings if w.code != ProjectWarningCode.INPUT_CHANGED]
        return {"project_updated": True}

    return run


@router.post("/api/analyze", status_code=202)
def analyze(state: State, request: AnalyzeRequest | None = None):
    keep_edits = request.keep_edits if request else True
    with state.lock:
        state.require()
        if state.has_active_job(JobKind.ANALYZE):
            raise api_error(409, "JOB_RUNNING", "分析工作已在執行")
        if state.has_active_job(JobKind.LLM):  # 分析結果會整份蓋掉這段期間加入的建議
            raise api_error(409, "JOB_RUNNING", "AI 分析還在執行，請等它完成或取消後再重新分析")
        if state.has_active_job(JobKind.RENDER):
            raise api_error(409, "JOB_RUNNING", "輸出還在執行，請等它完成或取消後再重新分析")
        _require_inputs(state.require(), "video", "srt", "outline")
        snapshot = state.draft()
        if not keep_edits:  # 全部重來；勾選、設定與輸出選項保留
            snapshot.outline, snapshot.cutlist = None, None
            snapshot.highlights = HighlightsState()
            snapshot.typos, snapshot.suggestions = [], []
        return reply(state.jobs.submit(JobKind.ANALYZE, _analyze_job(state, snapshot, state.generation)), status=202)


# ---------------------------------------------------------------------------
# 輸出
# ---------------------------------------------------------------------------


def _save_results(state: ServerState, results: list[RenderResult], generation: int) -> dict[str, Any]:
    """合併寫入 ``project.last_render``，回傳本次輸出的 ``job.result``。"""
    with state.lock:
        if state.generation == generation:
            project = state.require()
            merged = merge_results(project.last_render, results)
            state.commit(project.model_copy(update={"last_render": merged}), save_now=True)
    return {"results": to_json(results)}


def _cancelled_results(keys: list[str], done: set[str]) -> list[RenderResult]:
    return [RenderResult(key=k, status=RenderStatus.DONE if k in done else RenderStatus.CANCELLED) for k in keys]


def _render_job(state: ServerState, snapshot: Project, keys: list[str] | None, planned: list[str], generation: int):
    def run(on_progress: ProgressCallback, cancel: CancelToken) -> dict[str, Any]:
        finished: set[str] = set()

        def track(p: Progress) -> None:
            if p.key is not None and p.fraction >= 1:
                finished.add(p.key)
            on_progress(p)

        try:
            results: list[RenderResult] = list(state.facade.render(snapshot, keys, track, cancel))
            interrupted = False
        except Cancelled:  # facade 沒有回傳部分結果：依進度事件推斷哪些已完成（檔案清單不明）
            results, interrupted = [], True
        if interrupted or cancel.is_cancelled:
            reported = {r.key for r in results}
            results += _cancelled_results([k for k in planned if k not in reported], finished)
        payload = _save_results(state, results, generation)
        if interrupted or any(r.status == RenderStatus.CANCELLED for r in results):
            raise JobCancelled(payload)
        failed = [r for r in results if r.status == RenderStatus.FAILED]
        if failed:
            detail = "；".join(f"{r.key}：{r.error or '未知錯誤'}" for r in failed)
            raise JobFailed(f"{len(failed)} 支輸出失敗：{detail}", payload)
        return payload

    return run


@router.post("/api/render", status_code=202)
def render(state: State, request: RenderRequest | None = None):
    keys = request.keys if request else None
    with state.lock:
        state.require()
        if state.has_active_job(JobKind.RENDER):
            raise api_error(409, "JOB_RUNNING", "已有輸出工作在執行")
        state.ensure_not_analyzing()
        state.ensure_current_on_disk()
        state.try_load_cues()
        project = state.require()
        if project.reanalyze_needed:
            raise api_error(409, "REANALYZE_REQUIRED", "字幕、大綱或分析參數改過，剪輯清單還是舊的結果，請先重新分析再輸出")
        # 未經確認不得輸出
        if project.cutlist is None or project.review.confirmed_hash != compute_confirm_hash(project):
            raise api_error(409, "CONFIRM_REQUIRED", "尚未確認剪輯清單，或確認後又有修改")
        _require_inputs(project, "video", "srt")
        if video_changed(project.inputs.video):
            raise api_error(409, "INPUT_CHANGED", "來源影片的內容和分析時不同，請重新分析並確認後再輸出")
        snapshot = state.draft()
        specs = state.facade.plan(snapshot.model_copy(deep=True))
        if keys is not None:
            unknown = sorted(set(keys) - {s.key for s in specs})
            if unknown:
                raise api_error(400, "BAD_REQUEST", f"沒有這些輸出項目：{'、'.join(unknown)}")
            specs = [s for s in specs if s.key in keys]
        if not specs:
            raise api_error(400, "BAD_REQUEST", "沒有可輸出的項目")
        planned = [s.key for s in specs]
        fn = _render_job(state, snapshot, keys, planned, state.generation)
        return reply(state.jobs.submit(JobKind.RENDER, fn, children=planned), status=202)


# ---------------------------------------------------------------------------
# 查詢與取消
# ---------------------------------------------------------------------------


@router.get("/api/jobs")
def list_jobs(state: State):
    return reply(state.jobs.list())


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str, state: State):
    try:
        return reply(state.jobs.get(job_id))
    except KeyError:
        raise api_error(404, "NOT_FOUND", "找不到這個工作") from None


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, state: State):
    with state.lock:
        try:
            job = state.jobs.cancel(job_id)
        except KeyError:
            raise api_error(404, "NOT_FOUND", "找不到這個工作") from None
        # 還沒開始就取消的輸出工作不會執行工作本體，結果在這裡補上
        if job.kind == JobKind.RENDER and job.status == JobStatus.CANCELLED and job.result is None:
            results = _cancelled_results([c.key for c in job.children], set())
            job = state.jobs.set_result(job_id, _save_results(state, results, state.generation))
        return reply(job)
