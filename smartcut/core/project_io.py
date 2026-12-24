"""專案檔存取與版本遷移（T17 擁有，PLAN 2.5）。"""

from __future__ import annotations

from os import PathLike
from typing import Any

from smartcut.core.models import Project, ProjectWarning

PROJECT_FILENAME = "project.smartcut.json"


def load_project(path: str | PathLike[str]) -> tuple[Project, list[ProjectWarning]]:
    """讀取專案檔：``migrate()`` → ``Project.model_validate`` → 解析輸入檔位置。

    輸入檔先用絕對路徑找，找不到改用相對於專案檔的 ``rel_path``（警告 ``INPUT_RELOCATED``，並更新 path）；
    都找不到記 ``INPUT_MISSING``。sha1／指紋不同記 ``INPUT_CHANGED``。不丟例外，除非檔案不是合法專案。
    """
    raise NotImplementedError("T17: load_project")


def save_project(project: Project, path: str | PathLike[str]) -> None:
    """原子寫入（先寫同資料夾的暫存檔再 ``os.replace``），覆寫前把舊檔複製成 ``<path>.bak``。

    更新 ``updated_at`` 與各輸入的 ``rel_path``；JSON 以 UTF-8、``ensure_ascii=False``、縮排 2 寫出。
    """
    raise NotImplementedError("T17: save_project")


def migrate(data: dict[str, Any]) -> tuple[dict[str, Any], list[ProjectWarning]]:
    """依序執行 v1→v2→… 的遷移，直到 ``PROJECT_SCHEMA_VERSION``。比目前版本新的檔案丟 ValueError。"""
    raise NotImplementedError("T17: migrate")


def compute_confirm_hash(project: Project) -> str:
    """確認雜湊：所有影響輸出的欄位正規化後的 sha1 hex。

    包含：cutlist 各項的實際生效範圍與決定（Segment.effective、Gap.decision、Removal.span／decision）、
    selections、highlights（selected、effective、order）、student、outputs、typos 的修正
    （decision、fixed_text）、settings 中影響輸出的部分（snap、silence、title_track、encode、heuristics.unreviewed_policy）、
    outline 中使用者改過的標題與時間。**不包含** ui、review、last_render、updated_at、suggestions。
    """
    raise NotImplementedError("T17: compute_confirm_hash")
