"""選用的 Claude API 呼叫（T15 擁有，PLAN 4.4）。``anthropic`` 只在這裡延遲載入。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, ImportReport, LlmTask, Project
from smartcut.core.progress import CancelToken, ProgressCallback


class LlmUnavailable(RuntimeError):
    """沒有安裝 ``anthropic``、沒有金鑰，或 Settings.llm.api_enabled 為 false。"""


def sdk_available() -> bool:
    """``anthropic`` 是否已安裝（不實際 import 整個 SDK 也可以，用 importlib.util.find_spec）。"""
    raise NotImplementedError("T15: sdk_available")


def estimate_chars(project: Project, cues: Sequence[Cue], task: LlmTask) -> int:
    """將送出的字元數（GUI 在送出前顯示，讓使用者確認）。"""
    raise NotImplementedError("T15: estimate_chars")


def run_task(
    project: Project,
    cues: Sequence[Cue],
    task: LlmTask,
    model: str | None = None,
    cancel: CancelToken | None = None,
    on_progress: ProgressCallback | None = None,
) -> ImportReport:
    """以單元為單位呼叫 Claude API（structured outputs），結果交給 ``importer.import_result_data``。

    ``model`` 為 None 時用 ``project.settings.llm.model``。檢查 ``stop_reason``：``refusal`` 或
    ``schema_enforcement_failed`` 時，該單元記為「未判斷」，不重試猜測。可取消（丟 ``Cancelled``）。
    """
    raise NotImplementedError("T15: run_task")
