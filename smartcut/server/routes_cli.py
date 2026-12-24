"""訂閱版 CLI 端點（T60b，PLAN T60）：偵測、估算、以背景工作執行。規格見 docs/api.md「匯出匯入與 LLM」。

前端只能指定工具名稱、模型與檔位：執行檔路徑一律來自本機偵測（``local_cli.detect_all``），
模型與檔位一律經 ``local_cli.resolve_choice`` 驗證。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from smartcut.core.llm import local_cli
from smartcut.core.models import JobKind, LlmTask, Project
from smartcut.core.progress import CancelToken, ProgressCallback
from smartcut.server.common import State, api_error, reply, to_json
from smartcut.server.jobs import JobFailed
from smartcut.server.routes_io import _add_suggestions, _task
from smartcut.server.state import ServerState

router = APIRouter()

PROVIDERS = {"claude": "Anthropic", "codex": "OpenAI", "agy": "Google"}
"""各工具會把內容送到哪個服務商。"""


def _detected(state: ServerState, rescan: bool = False) -> list[local_cli.ToolInfo]:
    with state.cli_lock:
        if rescan or state.cli_tools is None:
            state.cli_tools = local_cli.detect_all()
        return state.cli_tools


def _describe(info: local_cli.ToolInfo) -> dict[str, Any]:
    return {
        "name": info.name,
        "provider": PROVIDERS[info.name],
        "installed": info.path is not None,
        "path": info.path,
        "version": info.version,
        "auto": info.auto,
        "reason": info.reason,
        "models": [{"name": m.name, "note": m.note, "efforts": list(m.efforts)} for m in info.models],
        "models_note": info.models_note,
        "efforts": list(info.efforts),
        "default_model": info.default_model,
        "default_effort": info.default_effort,
    }


def _choice(
    state: ServerState, tool: str, model: str | None, effort: str | None
) -> tuple[local_cli.ToolInfo, str, str | None]:
    info = next((t for t in _detected(state) if t.name == tool), None)
    if info is None:
        raise api_error(400, "BAD_REQUEST", f"tool 只能是 {'、'.join(local_cli.TOOL_NAMES)}")
    if not info.auto:
        raise api_error(412, "LLM_UNAVAILABLE", f"無法用 {info.name} 自動分析：{info.reason}")
    try:
        model, effort = local_cli.resolve_choice(info, model, effort)
    except local_cli.LocalCliError as exc:
        raise api_error(400, "BAD_REQUEST", str(exc)) from exc
    return info, model, effort


def _require_outline(project: Project) -> None:
    if project.outline is None:
        raise api_error(400, "BAD_REQUEST", "專案還沒有大綱，請先分析")


def _require_enabled(state: ServerState) -> None:
    if not state.require().settings.llm.cli_enabled:
        raise api_error(403, "LLM_DISABLED", "尚未啟用訂閱版 CLI 分析")


@router.get("/api/llm/tools")
def list_tools(state: State):
    return {"tools": [_describe(t) for t in _detected(state)]}


@router.post("/api/llm/tools/rescan")
def rescan_tools(state: State):
    return {"tools": [_describe(t) for t in _detected(state, rescan=True)]}


@router.get("/api/llm/cli/estimate")
def cli_estimate(task: str, tool: str, state: State, model: str | None = None, effort: str | None = None):
    name = _task(task)
    state.require()
    info, model, effort = _choice(state, tool, model, effort)
    with state.lock:
        state.require()
        state.ensure_not_analyzing()
        cues = state.load_cues()
        project = state.require()
        _require_outline(project)
        calls, chars = local_cli.estimate_chars(project, cues, name)
    return {
        "tool": info.name,
        "provider": PROVIDERS[info.name],
        "model": model,
        "effort": effort,
        "calls": calls,
        "chars": chars,
    }


def _cli_job(
    state: ServerState,
    snapshot: Project,
    cues: list,
    task: LlmTask,
    info: local_cli.ToolInfo,
    model: str,
    effort: str | None,
    generation: int,
):
    def run(on_progress: ProgressCallback, cancel: CancelToken) -> dict[str, Any]:
        try:
            report = local_cli.run_task(
                snapshot, cues, task, info, model, effort, cancel=cancel, on_progress=on_progress
            )
        except local_cli.LocalCliError as exc:
            raise JobFailed(str(exc)) from exc
        with state.lock:
            cancel.raise_if_cancelled()
            report.accepted = _add_suggestions(state, generation, report.accepted)
        return to_json(report)

    return run


@router.post("/api/llm/cli/run", status_code=202)
def cli_run(task: str, tool: str, state: State, model: str | None = None, effort: str | None = None):
    name = _task(task)
    with state.lock:
        _require_enabled(state)
    info, model, effort = _choice(state, tool, model, effort)  # 可能要偵測，不持有 state.lock
    with state.lock:
        _require_enabled(state)
        state.ensure_not_analyzing()
        if state.has_active_job(JobKind.LLM):
            raise api_error(409, "JOB_RUNNING", "已有 LLM 分析在執行")
        cues = state.load_cues()
        snapshot = state.draft()
        _require_outline(snapshot)
        fn = _cli_job(state, snapshot, cues, name, info, model, effort, state.generation)
        return reply(state.jobs.submit(JobKind.LLM, fn), status=202)
