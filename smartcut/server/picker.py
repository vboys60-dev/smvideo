"""原生選檔對話框與 Finder 顯示（T24 擁有）。macOS 用 osascript；其他平台回傳 None（前端改用手動輸入）。"""

from __future__ import annotations

from typing import Literal

PickKind = Literal["video", "srt", "docx", "dir", "project"]


class PickerUnsupported(RuntimeError):
    """目前平台沒有原生對話框（API 回 501）。"""


def pick(kind: PickKind, start_dir: str | None = None) -> str | None:
    """顯示選檔（``dir`` 時選資料夾）對話框，回傳絕對路徑；使用者取消回傳 None。"""
    raise NotImplementedError("T24: pick")


def reveal(path: str) -> None:
    """在 Finder 顯示（``open -R``）；Linux 用 ``xdg-open`` 開啟所在資料夾。"""
    raise NotImplementedError("T24: reveal")
