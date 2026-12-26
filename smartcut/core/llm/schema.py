"""各 LLM task 的結果 JSON Schema（T15 擁有）。

Schema 只用 structured outputs 支援的關鍵字（沒有數值、字串長度限制，物件一律 ``additionalProperties: false``）。
數值範圍、ID 是否存在等檢查由 ``importer`` 負責。``schema_errors`` 是只支援這個子集合的小型驗證器，
讓手寫結果檔（路徑 B）和 API 回應（路徑 C）用同一份 schema 驗證，不必新增依賴。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from typing import Any

from smartcut.core.models import Cue, LlmTask, SuggestionTask

TASK_TO_SUGGESTION: dict[LlmTask, SuggestionTask] = {
    LlmTask.MATCH: SuggestionTask.MATCH,
    LlmTask.TYPOS: SuggestionTask.TYPO,
    LlmTask.DISFLUENCY: SuggestionTask.DISFLUENCY,
    LlmTask.HIGHLIGHTS: SuggestionTask.HIGHLIGHT,
}
"""LLM task 名稱（複數，CLI 用）→ Suggestion.task（單數，每筆建議用）。"""

UNKNOWN = "unknown"
"""不確定時的回傳值。"""

CUES_KEY = "cues_sha1"
"""``Suggestion.payload`` 裡存 ``cue_signature`` 的鍵；由程式計算，不在模型的結果 schema 裡。"""


def cue_signature(cues: Sequence[Cue], evidence_ids: Sequence[str], payload: dict[str, Any]) -> str:
    """建議所依據字幕（證據＋payload.span 範圍內）的編號、時間與文字的雜湊；重新分析後不同就代表建議過期。"""
    ids = set(evidence_ids)
    span = payload.get("span")
    rows = [
        (c.id, c.start_ms, c.end_ms, c.text)
        for c in sorted(cues, key=lambda c: (c.start_ms, c.end_ms, c.id))
        if c.id in ids or (span and c.start_ms < span["end_ms"] and c.end_ms > span["start_ms"])
    ]
    return hashlib.sha1(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _field(type_: str | list[str], description: str) -> dict[str, Any]:
    return {"type": type_, "description": description}


def _span() -> dict[str, Any]:
    return _object({"start_ms": {"type": "integer"}, "end_ms": {"type": "integer"}})


def _common() -> dict[str, Any]:
    return {
        "reason": _field("string", "判斷理由（繁體中文，簡短）"),
        "evidence_cue_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "作為依據的字幕 cue id，例如 C0012",
        },
    }


def _confidence() -> dict[str, Any]:
    return {"confidence": _field("number", "信心 0 到 1")}


def _item_schema(task: LlmTask) -> dict[str, Any]:
    if task is LlmTask.MATCH:
        return _object(
            {
                "segment_id": _field("string", "輸入中的 segment_id"),
                "verdict": {"type": "string", "enum": ["match", "mismatch_suspect", UNKNOWN]},
                "best_span": {
                    "anyOf": [_span(), {"type": "null"}],
                    "description": "mismatch_suspect 時，內容實際出現的時間；沒有就給 null",
                },
                **_common(),
                **_confidence(),
            }
        )
    if task is LlmTask.TYPOS:
        return _object(
            {
                "cue_id": _field("string", "有錯字的字幕 cue id"),
                "candidate_id": _field(["string", "null"], "若是針對輸入中既有的錯字候選，填它的 candidate_id"),
                "original": _field("string", "字幕原文中寫錯的那幾個字（只取錯字本身）"),
                "suggestion": _field("string", "正確的字；不確定時填 unknown"),
                "char_start": _field(["integer", "null"], "original 在該句文字中的起始字元位置（從 0 起）"),
                "char_end": _field(["integer", "null"], "結束字元位置（不含）"),
                **_common(),
                **_confidence(),
            }
        )
    if task is LlmTask.DISFLUENCY:
        return _object(
            {
                "kind": {"type": "string", "enum": ["restart", "repeat", "offtopic", UNKNOWN]},
                "removal_id": _field(["string", "null"], "若是針對輸入中既有的刪除候選，填它的 removal_id"),
                "start_ms": _field("integer", "建議刪除的起點（某一句字幕的 start_ms）"),
                "end_ms": _field("integer", "建議刪除的終點（某一句字幕的 end_ms）"),
                **_common(),
                **_confidence(),
            }
        )
    return _object(
        {
            "unit_id": _field("string", "所屬單元 id"),
            "start_ms": _field("integer", "片段起點（某一句字幕的 start_ms）"),
            "end_ms": _field("integer", "片段終點（某一句字幕的 end_ms）"),
            "score": _field("number", "精華程度 0 到 1"),
            **_common(),
        }
    )


def result_schema(task: LlmTask) -> dict[str, Any]:
    """回傳該 task 結果檔的 JSON Schema（給 prompt.md 與 structured outputs 使用）。

    共同規則：每筆結果必須引用 cue id 作為證據；不確定時回傳 ``"unknown"``；不得改寫原文。
    """
    task = LlmTask(task)
    return _object(
        {
            "task": {"type": "string", "enum": [task.value]},
            "items": {"type": "array", "items": _item_schema(task)},
        }
    )


def item_schema(task: LlmTask) -> dict[str, Any]:
    """單筆結果的 schema（匯入時逐筆驗證用）。"""
    return _item_schema(LlmTask(task))


_TYPE_NAMES = {
    "object": "物件",
    "array": "陣列",
    "string": "字串",
    "integer": "整數",
    "number": "數字",
    "boolean": "布林值",
    "null": "null",
}


def _is_type(value: Any, type_: str) -> bool:
    if type_ == "object":
        return isinstance(value, dict)
    if type_ == "array":
        return isinstance(value, list)
    if type_ == "string":
        return isinstance(value, str)
    if type_ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_ == "number":
        if isinstance(value, float):
            return math.isfinite(value)
        # 整數不經 isfinite：超大整數轉 float 會丟 OverflowError，交給 importer 的範圍檢查拒絕
        return isinstance(value, int) and not isinstance(value, bool)
    if type_ == "boolean":
        return isinstance(value, bool)
    return value is None


def _nullable(schema: dict[str, Any]) -> bool:
    if "anyOf" in schema:
        return any(_nullable(s) for s in schema["anyOf"])
    type_ = schema.get("type")
    return type_ == "null" or (isinstance(type_, list) and "null" in type_)


def schema_errors(value: Any, schema: dict[str, Any], path: str = "") -> list[tuple[str, str]]:
    """回傳 ``[(欄位路徑, 原因), …]``；空清單表示通過。允許省略可為 null 的欄位（手寫結果檔）。"""
    if "anyOf" in schema:
        results = [schema_errors(value, s, path) for s in schema["anyOf"]]
        if any(not r for r in results):
            return []
        return next((r for s, r in zip(schema["anyOf"], results) if s.get("type") != "null"), results[0])
    type_ = schema.get("type")
    types = [type_] if isinstance(type_, str) else list(type_ or [])
    if types and not any(_is_type(value, t) for t in types):
        return [(path, f"型別錯誤，應為{'或'.join(_TYPE_NAMES[t] for t in types)}")]
    if "enum" in schema and value not in schema["enum"]:
        return [(path, f"只能是 {'、'.join(map(str, schema['enum']))}")]
    errors: list[tuple[str, str]] = []
    if isinstance(value, dict) and "properties" in schema:
        properties = schema["properties"]
        for key in value:
            if key not in properties:
                errors.append((f"{path}.{key}".lstrip("."), "不認得的欄位"))
        for key, sub in properties.items():
            sub_path = f"{path}.{key}".lstrip(".")
            if key in value:
                errors.extend(schema_errors(value[key], sub, sub_path))
            elif key in schema.get("required", []) and not _nullable(sub):
                errors.append((sub_path, "缺少欄位"))
    if isinstance(value, list) and "items" in schema:
        for i, element in enumerate(value):
            errors.extend(schema_errors(element, schema["items"], f"{path}[{i}]"))
    return errors
