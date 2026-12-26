"""匯出匯入端點（T24 擁有）：cutlist.csv、llm export／import／run。規格見 docs/api.md「匯出匯入與 LLM」。"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from smartcut.core import csvio
from smartcut.core.llm import bundle, client, importer
from smartcut.core.models import ImportReport, JobKind, LlmTask, ReviewState, Suggestion
from smartcut.core.progress import CancelToken, ProgressCallback
from smartcut.server import edits
from smartcut.server.common import State, api_error, reply, to_json
from smartcut.server.jobs import JobFailed
from smartcut.server.state import ServerState

router = APIRouter()

MAX_IMPORT_BYTES = 10 * 1024 * 1024
_KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def _task(name: str) -> LlmTask:
    try:
        return LlmTask(name)
    except ValueError:
        raise api_error(400, "BAD_REQUEST", f"task 只能是 {'、'.join(t.value for t in LlmTask)}") from None


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_IMPORT_BYTES:
            raise api_error(413, "TOO_LARGE", "檔案太大（上限 10MB）")
    return bytes(data)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


@router.get("/api/export/cutlist.csv")
def export_csv(state: State):
    with state.lock:
        project = state.require()
        cutlist = edits.require_cutlist(project)
        with tempfile.TemporaryDirectory(prefix="smartcut-csv-") as folder:
            path = Path(folder) / "cutlist.csv"
            csvio.export_csv(cutlist, project.outline, path)
            data = path.read_bytes()
    return Response(
        data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''cutlist.csv"},
    )


def _import_csv(state: ServerState, data: bytes, dry_run: bool):
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        cues = state.try_load_cues()
        draft = state.draft()
        edits.require_cutlist(draft)
        with tempfile.TemporaryDirectory(prefix="smartcut-csv-") as folder:
            path = Path(folder) / "cutlist.csv"
            path.write_bytes(data)
            updated, report = csvio.import_csv(draft, path, dry_run)
        if not dry_run and report.changed:
            segment_ids = {s.id for s in updated.cutlist.segments}
            if any(c.field in ("start", "end") and c.id in segment_ids for c in report.changed):
                if edits.sync_segments(updated, cues):  # 只設不清，做法同 routes_edit._commit
                    updated.reanalyze_needed, updated.review = True, ReviewState()
            else:
                edits.refresh_cues(updated, cues)
                edits.rebuild_gaps(updated, cues)
            state.commit(updated)
        return reply(report)


@router.post("/api/import/cutlist.csv")
async def import_csv(request: Request, state: State, dry_run: int = 0):
    if dry_run not in (0, 1):
        raise api_error(400, "BAD_REQUEST", "dry_run 只能是 0 或 1")
    data = await _body(request)
    return await run_in_threadpool(_import_csv, state, data, bool(dry_run))


# ---------------------------------------------------------------------------
# LLM：路徑 B（匯出／匯入）與路徑 C（API）
# ---------------------------------------------------------------------------


def _add_suggestions(state: ServerState, generation: int, accepted: Sequence[Suggestion]) -> list[Suggestion]:
    """把通過驗證的建議加進專案（呼叫端持有 lock）。期間 ID 被別的匯入用掉時往後編號。"""
    if state.generation != generation:
        raise JobFailed("分析期間專案已經換掉，結果沒有套用")
    project = state.require()
    used = {s.id for s in project.suggestions}
    added: list[Suggestion] = []
    for suggestion in accepted:
        if suggestion.id in used:
            new_id = edits.next_id([*project.suggestions, *added], "SG", 3)
            suggestion = suggestion.model_copy(update={"id": new_id})
        used.add(suggestion.id)
        added.append(suggestion)
    if added:
        state.commit(project.model_copy(update={"suggestions": [*project.suggestions, *added]}))
    return added


@router.post("/api/llm/export")
def llm_export(task: str, state: State):
    name = _task(task)
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        cues = state.load_cues()
        project = state.require()
        try:
            written = bundle.export_bundle(project, cues, name, Path(project.output_dir) / "llm")
        except OSError as exc:
            raise api_error(500, "SAVE_FAILED", f"無法寫入匯出檔：{exc}") from exc
    return {"paths": [str(p) for p in written]}


def _llm_import(state: ServerState, data: bytes):
    try:
        payload: Any = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise api_error(400, "BAD_REQUEST", "匯入內容不是合法的 UTF-8 JSON") from None
    name = _task(str(payload.get("task"))) if isinstance(payload, dict) else _task("")
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        state.try_load_cues()
        report = importer.import_result_data(state.require(), name, payload)
        report.accepted = _add_suggestions(state, state.generation, report.accepted)
        return reply(report)


@router.post("/api/llm/import")
async def llm_import(request: Request, state: State):
    data = await _body(request)
    return await run_in_threadpool(_llm_import, state, data)


@router.get("/api/llm/estimate")
def llm_estimate(task: str, state: State):
    name = _task(task)
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        cues = state.load_cues()
        project = state.require()
        return {"chars": client.estimate_chars(project, cues, name), "model": project.settings.llm.model}


@router.post("/api/llm/run", status_code=202)
def llm_run(task: str, state: State):
    name = _task(task)
    with state.lock:
        project = state.require()
        if not project.settings.llm.api_enabled:
            raise api_error(403, "LLM_DISABLED", "尚未啟用 Claude API 分析")
        if not client.sdk_available():
            raise api_error(412, "LLM_UNAVAILABLE", "沒有安裝 Claude API 套件。請執行 pip install 'smartcut[llm]'。")
        if not any(os.environ.get(v) for v in _KEY_VARIABLES):
            raise api_error(412, "LLM_UNAVAILABLE", "找不到 Claude API 金鑰。請設定環境變數 ANTHROPIC_API_KEY。")
        state.ensure_not_analyzing()
        if state.has_active_job(JobKind.LLM):
            raise api_error(409, "JOB_RUNNING", "已有 LLM 分析在執行")
        cues = state.load_cues()
        snapshot = state.draft()
        if snapshot.outline is None:
            raise api_error(400, "BAD_REQUEST", "專案還沒有大綱，請先分析")
        generation = state.generation

        def run(on_progress: ProgressCallback, cancel: CancelToken) -> dict[str, Any]:
            report: ImportReport = client.run_task(snapshot, cues, name, cancel=cancel, on_progress=on_progress)
            with state.lock:
                cancel.raise_if_cancelled()
                report.accepted = _add_suggestions(state, generation, report.accepted)
            return to_json(report)

        return reply(state.jobs.submit(JobKind.LLM, run), status=202)
