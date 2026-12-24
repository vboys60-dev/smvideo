"""原生選檔對話框與 Finder 顯示（T24 擁有）。macOS 用 osascript；其他平台回傳 None（前端改用手動輸入）。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Literal

PickKind = Literal["video", "srt", "docx", "dir", "project"]

_PROMPTS: dict[str, str] = {
    "video": "選擇影片",
    "srt": "選擇逐字稿（SRT）",
    "docx": "選擇課程大綱（docx）",
    "dir": "選擇輸出資料夾",
    "project": "選擇專案檔（project.smartcut.json）",
}
_TYPES: dict[str, str] = {
    "video": '{"public.movie", "mp4", "mov", "mkv", "m4v", "webm"}',
    "srt": '{"srt"}',
    "docx": '{"docx"}',
    "project": '{"json"}',
}
_CANCELLED = "-128"


class PickerUnsupported(RuntimeError):
    """目前平台沒有原生對話框（API 回 501）。"""


def _script(kind: str) -> list[str]:
    """AppleScript 各行。起始資料夾用 argv 傳入，路徑不會被當成程式碼。"""
    if kind == "dir":
        choose = f'choose folder with prompt "{_PROMPTS[kind]}"'
    else:
        choose = f'choose file with prompt "{_PROMPTS[kind]}" of type {_TYPES[kind]}'
    return [
        "on run argv",
        "if (count of argv) > 0 then",
        f"set picked to {choose} default location (POSIX file (item 1 of argv))",
        "else",
        f"set picked to {choose}",
        "end if",
        "return POSIX path of picked",
        "end run",
    ]


def pick(kind: PickKind, start_dir: str | None = None) -> str | None:
    """顯示選檔（``dir`` 時選資料夾）對話框，回傳絕對路徑；使用者取消回傳 None。"""
    if sys.platform != "darwin":
        raise PickerUnsupported("這個平台沒有原生選檔對話框，請直接貼上路徑")
    command = ["osascript"]
    for line in _script(kind):
        command += ["-e", line]
    if start_dir and os.path.isdir(start_dir):
        command.append(os.path.abspath(start_dir))
    proc = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        if _CANCELLED in proc.stderr:
            return None
        raise RuntimeError(f"無法顯示選檔對話框：{proc.stderr.strip()[-300:]}")
    path = proc.stdout.rstrip("\n")
    return os.path.normpath(path) if path else None


def reveal(path: str) -> None:
    """在 Finder 顯示（``open -R``）；Linux 用 ``xdg-open`` 開啟所在資料夾。"""
    target = Path(os.path.abspath(path))
    if not target.exists():
        raise FileNotFoundError(f"找不到檔案：{target}")
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", str(target)], check=True, timeout=30)
        return
    opener = shutil.which("xdg-open") if sys.platform.startswith("linux") else None
    if opener is None:
        raise PickerUnsupported("這個平台無法開啟檔案管理員")
    folder = target if target.is_dir() else target.parent
    proc = subprocess.Popen(
        [opener, str(folder)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    threading.Thread(target=proc.wait, daemon=True).start()  # 回收子行程，不擋住請求
