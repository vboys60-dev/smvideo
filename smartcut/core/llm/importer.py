"""LLM 結果匯入與驗證（T15 擁有，PLAN 4.3）。"""

from __future__ import annotations

from os import PathLike
from typing import Any

from smartcut.core.models import ImportReport, LlmTask, Project


def import_result(project: Project, path: str | PathLike[str]) -> ImportReport:
    """讀取結果 JSON 檔（task 由檔案內的 ``task`` 欄位決定），逐筆驗證後轉成 Suggestion。"""
    raise NotImplementedError("T15: import_result")


def import_result_data(project: Project, task: LlmTask, data: Any) -> ImportReport:
    """同 ``import_result``，但輸入是已解析的資料（API 與 ``run_task`` 共用）。

    逐筆依 schema 驗證：不認得的 ID、超出範圍的時間、沒有附證據的項目都放進 ``rejected`` 並附原因；
    目標已 ``locked`` 的放進 ``skipped_locked``。通過的項目變成 ``status=open``、``source=llm`` 的 Suggestion，
    ID 從 project 現有最大的 ``SG`` 編號往後接。**不修改 project**；由呼叫端把 ``accepted`` 加進
    ``project.suggestions``。
    """
    raise NotImplementedError("T15: import_result_data")
