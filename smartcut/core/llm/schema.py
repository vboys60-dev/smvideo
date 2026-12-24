"""各 LLM task 的結果 JSON Schema（T15 擁有）。"""

from __future__ import annotations

from typing import Any

from smartcut.core.models import LlmTask, SuggestionTask

TASK_TO_SUGGESTION: dict[LlmTask, SuggestionTask] = {
    LlmTask.MATCH: SuggestionTask.MATCH,
    LlmTask.TYPOS: SuggestionTask.TYPO,
    LlmTask.DISFLUENCY: SuggestionTask.DISFLUENCY,
    LlmTask.HIGHLIGHTS: SuggestionTask.HIGHLIGHT,
}
"""LLM task 名稱（複數，CLI 用）→ Suggestion.task（單數，每筆建議用）。"""


def result_schema(task: LlmTask) -> dict[str, Any]:
    """回傳該 task 結果檔的 JSON Schema（給 prompt.md 與 structured outputs 使用）。

    共同規則：每筆結果必須引用 cue id 作為證據；不確定時回傳 ``"unknown"``；不得改寫原文。
    """
    raise NotImplementedError("T15: result_schema")
