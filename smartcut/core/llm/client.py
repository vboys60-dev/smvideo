"""選用的 Claude API 呼叫（T15 擁有，PLAN 4.4）。``anthropic`` 只在這裡延遲載入。"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
import threading
from collections.abc import Sequence
from typing import Any

from smartcut.core.llm.bundle import build_input, instructions
from smartcut.core.llm.importer import Importer, Scope
from smartcut.core.llm.schema import result_schema
from smartcut.core.models import Cue, ImportReport, LlmTask, Project
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback

MAX_TOKENS = 64_000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

_STOP_REASONS = {
    "refusal": "模型拒絕回答（refusal）",
    "max_tokens": "回應超過長度上限而被截斷（max_tokens）",
    "schema_enforcement_failed": "回應不符合指定格式（schema_enforcement_failed）",
    "model_context_window_exceeded": "資料超過模型的上下文長度（model_context_window_exceeded）",
}


class LlmUnavailable(RuntimeError):
    """沒有安裝 ``anthropic``、沒有金鑰，或 Settings.llm.api_enabled 為 false。"""


def sdk_available() -> bool:
    """``anthropic`` 是否已安裝（不實際 import 整個 SDK 也可以，用 importlib.util.find_spec）。"""
    if "anthropic" in sys.modules:
        return sys.modules["anthropic"] is not None
    return importlib.util.find_spec("anthropic") is not None


def _requests(project: Project, cues: Sequence[Cue], task: LlmTask) -> list[tuple[dict[str, Any], str]]:
    """每個單元一筆 ``(chunk, user 訊息)``。"""
    data = build_input(project, cues, task)
    return [
        (chunk, json.dumps({**data, "chunks": [chunk]}, ensure_ascii=False, separators=(",", ":")))
        for chunk in data["chunks"]
    ]


def estimate_chars(project: Project, cues: Sequence[Cue], task: LlmTask) -> int:
    """將送出的字元數（GUI 在送出前顯示，讓使用者確認）。"""
    task = LlmTask(task)
    fixed = len(instructions(task)) + len(json.dumps(result_schema(task), ensure_ascii=False))
    return sum(fixed + len(user) for _, user in _requests(project, cues, task))


def _is_error(sdk: Any, exc: BaseException, *names: str) -> bool:
    classes = tuple(c for name in names if isinstance(c := getattr(sdk, name, None), type))
    return isinstance(exc, classes)


def _stream_message(open_stream: Any, kwargs: dict[str, Any], cancel: CancelToken | None) -> Any:
    """串流呼叫並回傳完整訊息。可取消時在背景執行緒讀取，模型久久沒有輸出時也能立刻中止。"""
    state: dict[str, Any] = {}

    def work() -> None:
        try:
            with open_stream(**kwargs) as stream:
                state["stream"] = stream
                for _event in stream:
                    if cancel is not None and cancel.is_cancelled:
                        return
                state["message"] = stream.get_final_message()
        except BaseException as exc:  # 交回呼叫端執行緒
            state["error"] = exc

    if cancel is None:
        work()
    else:
        thread = threading.Thread(target=work, name="smartcut-llm", daemon=True)
        thread.start()
        while thread.is_alive() and not cancel.is_cancelled:
            thread.join(0.1)
        if cancel.is_cancelled:
            close = getattr(state.get("stream"), "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
            raise Cancelled()
    if "error" in state:
        raise state["error"]
    return state["message"]


def _parse(message: Any, task: LlmTask) -> list[Any] | None:
    """取出 ``items``；回應不是合法 JSON 或外層格式不對時回傳 None。"""
    texts = [b.text for b in message.content if getattr(b, "type", None) == "text"]
    if not texts:
        return None
    # 通常讀最後一個 text 區塊；串流途中換備援模型時，JSON 可能分成前後兩段
    for text in (texts[-1], "".join(texts)):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("task") == task.value and isinstance(data.get("items"), list):
            return data["items"]
    return None


def _targets(task: LlmTask, chunk: dict[str, Any]) -> list[str | None]:
    """某個單元呼叫失敗時要標記「未判斷」的 ID。"""
    if task is LlmTask.MATCH:
        return [s["segment_id"] for s in chunk["segments"]]
    return [chunk["unit_id"]]


def _scope(task: LlmTask, chunk: dict[str, Any]) -> Scope:
    targets = _targets(task, chunk)
    return Scope(
        cue_ids=frozenset(c["id"] for c in chunk["cues"]),
        target_ids=frozenset(t for t in targets if t is not None),
    )


def run_task(
    project: Project,
    cues: Sequence[Cue],
    task: LlmTask,
    model: str | None = None,
    cancel: CancelToken | None = None,
    on_progress: ProgressCallback | None = None,
) -> ImportReport:
    """以單元為單位呼叫 Claude API（structured outputs），結果交給 ``importer`` 驗證。

    ``model`` 為 None 時用 ``project.settings.llm.model``。檢查 ``stop_reason``：不是正常結束
    （``refusal``、``max_tokens``、``schema_enforcement_failed`` 等）或回應不符 schema 時，該單元記為
    「未判斷」，不重試猜測。可取消（丟 ``Cancelled``）。金鑰、模型名稱等設定問題丟 ``LlmUnavailable``。
    """
    task = LlmTask(task)
    settings = project.settings.llm
    if not settings.api_enabled:
        raise LlmUnavailable("Claude API 未啟用。請先在專案設定中開啟（settings.llm.api_enabled）。")
    if not sdk_available():
        raise LlmUnavailable("沒有安裝 Claude API 套件。請執行 pip install 'smartcut[llm]'。")
    if cancel is not None:
        cancel.raise_if_cancelled()

    requests = _requests(project, cues, task)
    importer = Importer(project, task, cues)
    if not requests:
        return importer.report()

    sdk = importlib.import_module("anthropic")
    try:
        client = sdk.Anthropic()
    except Exception as exc:
        raise LlmUnavailable(f"無法建立 Claude API 連線：{exc}") from exc

    base = {
        "model": model or settings.model,
        "max_tokens": MAX_TOKENS,
        "system": instructions(task),
        "output_config": {
            "effort": settings.effort,
            "format": {"type": "json_schema", "schema": result_schema(task)},
        },
    }
    use_fallback = True  # 模型拒絕時由伺服器改用備援模型；模型或 SDK 不支援時關閉

    for i, (chunk, user) in enumerate(requests):
        if cancel is not None:
            cancel.raise_if_cancelled()
        if on_progress is not None:
            label = chunk["unit_id"] or "全部字幕"
            on_progress(Progress(i / len(requests), f"Claude 分析 {label}（{i + 1}/{len(requests)}）"))
        kwargs = {**base, "messages": [{"role": "user", "content": user}]}
        failure = None
        message = None
        while True:
            try:
                if use_fallback:
                    extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
                    message = _stream_message(client.beta.messages.stream, {**kwargs, **extra}, cancel)
                else:
                    message = _stream_message(client.messages.stream, kwargs, cancel)
            except Cancelled:
                raise
            except Exception as exc:
                text = str(exc)
                old_sdk = isinstance(exc, (TypeError, AttributeError))
                rejected_fallback = _is_error(sdk, exc, "BadRequestError") and "fallback" in text
                if use_fallback and (rejected_fallback or old_sdk and any(w in text for w in ("fallback", "betas", "stream'"))):
                    use_fallback = False
                    continue
                if isinstance(exc, TypeError) and "authentication" in text:
                    raise LlmUnavailable("找不到 Claude API 金鑰。請設定環境變數 ANTHROPIC_API_KEY。") from exc
                if old_sdk and ("unexpected keyword" in text or "attribute 'stream'" in text):
                    raise LlmUnavailable("anthropic 套件版本過舊，請執行 pip install -U anthropic。") from exc
                if _is_error(sdk, exc, "AuthenticationError", "PermissionDeniedError"):
                    raise LlmUnavailable(f"Claude API 金鑰無效或沒有權限：{text}") from exc
                if _is_error(sdk, exc, "BadRequestError", "NotFoundError"):
                    raise LlmUnavailable(f"Claude API 拒絕這個請求（請檢查模型設定）：{text}") from exc
                if not _is_error(sdk, exc, "APIError"):
                    raise
                failure = f"API 呼叫失敗（{text}）"
            break

        items = None
        if failure is None:
            if message.stop_reason != "end_turn":
                failure = _STOP_REASONS.get(message.stop_reason, f"模型沒有正常結束（{message.stop_reason}）")
            else:
                items = _parse(message, task)
                if items is None:
                    failure = "回應不符合指定的 JSON 格式"
        if failure is not None:
            for target in _targets(task, chunk):
                importer.undetermined(target, failure)
            continue
        scope = _scope(task, chunk)
        for item in items:
            importer.add(item, scope)

    if on_progress is not None:
        on_progress(Progress(1.0, "Claude 分析完成"))
    return importer.report()
