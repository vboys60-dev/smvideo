"""最近開啟的專案清單（T17 擁有）。存在 ``paths.config_dir() / "recent.json"``，最多 20 筆。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from os import PathLike
from pathlib import Path

from pydantic import ValidationError

from smartcut.core.models import RecentEntry
from smartcut.core.paths import config_dir
from smartcut.core.project_io import atomic_write_text

MAX_RECENT = 20

RECENT_FILENAME = "recent.json"


def _recent_file() -> Path:
    return config_dir() / RECENT_FILENAME


def _read_entries() -> list[RecentEntry]:
    """讀取 recent.json；檔案不存在或壞掉時回傳空清單，壞掉的單筆會被略過。"""
    try:
        raw = json.loads(_recent_file().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    entries: list[RecentEntry] = []
    for item in raw:
        try:
            entries.append(RecentEntry.model_validate(item))
        except ValidationError:
            continue
    return entries


def _opened_sort_key(entry: RecentEntry) -> float:
    try:
        return datetime.fromisoformat(entry.opened_at).timestamp()
    except ValueError:
        return float("-inf")


def _normalize(path: str | PathLike[str]) -> str:
    return os.path.normpath(os.path.abspath(path))


def _default_name(project_path: str) -> str:
    """專案名稱：取專案檔裡的 ``name``；讀不到時用專案所在資料夾的名稱。"""
    try:
        data = json.loads(Path(project_path).read_text(encoding="utf-8-sig"))
        name = data.get("name") if isinstance(data, dict) else None
        if isinstance(name, str) and name.strip():
            return name.strip()
    except (OSError, ValueError):
        pass
    return Path(project_path).parent.name or Path(project_path).stem


def recent_list() -> list[RecentEntry]:
    """依開啟時間新到舊回傳；略過已不存在的專案檔。"""
    entries = [e for e in _read_entries() if Path(e.path).is_file()]
    entries.sort(key=_opened_sort_key, reverse=True)
    return entries


def recent_add(path: str | PathLike[str], name: str | None = None) -> None:
    """加入或移到最前面（同一路徑只留一筆）。"""
    full = _normalize(path)
    entry = RecentEntry(
        path=full,
        name=name if name is not None else _default_name(full),
        opened_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    others = [e for e in _read_entries() if _normalize(e.path) != full]
    entries = [entry, *others][:MAX_RECENT]

    text = json.dumps([e.model_dump(mode="json") for e in entries], ensure_ascii=False, indent=2) + "\n"
    config_dir().mkdir(parents=True, exist_ok=True)
    atomic_write_text(_recent_file(), text)
