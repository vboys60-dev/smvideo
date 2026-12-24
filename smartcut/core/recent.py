"""最近開啟的專案清單（T17 擁有）。存在 ``paths.config_dir() / "recent.json"``，最多 20 筆。"""

from __future__ import annotations

from os import PathLike

from smartcut.core.models import RecentEntry

MAX_RECENT = 20


def recent_list() -> list[RecentEntry]:
    """依開啟時間新到舊回傳；略過已不存在的專案檔。"""
    raise NotImplementedError("T17: recent_list")


def recent_add(path: str | PathLike[str], name: str | None = None) -> None:
    """加入或移到最前面（同一路徑只留一筆）。"""
    raise NotImplementedError("T17: recent_add")
