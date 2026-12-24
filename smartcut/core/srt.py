"""SRT 讀寫（T11 擁有）。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike

from smartcut.core.models import Cue


def read_srt(path: str | PathLike[str]) -> tuple[list[Cue], str]:
    """讀取 SRT，回傳 ``(cues, encoding)``。

    - 自動偵測編碼：``utf-8-sig``、``utf-8``、``utf-16``（有 BOM）、``cp950``，依序嘗試；回傳實際使用的名稱。
    - 容忍格式錯誤：缺序號、多餘空白行、``.`` 當毫秒分隔、時間行多餘的座標文字、結尾沒有空白行。
      無法解析的區塊略過（不丟例外）。
    - cue 依檔案順序編號：``id = f"C{n:04d}"``（n 從 1 起），``srt_index`` 保留原檔序號（缺少時用 n）。
    - 多行文字以 ``\\n`` 串接，去掉每行頭尾空白；保留原本用字，不做任何正規化。
    - 不排序、不合併；時間重疊交給 ``snap.build_groups``。
    """
    raise NotImplementedError("T11: read_srt")


def write_srt(cues: Sequence[Cue], path: str | PathLike[str], bom: bool = False, crlf: bool = True) -> None:
    """寫出 SRT（UTF-8）。序號從 1 重新編號；``bom`` 決定是否加 UTF-8 BOM；``crlf`` 決定換行符號。

    時間格式用 ``timecode.format_srt``；cue 文字中的 ``\\n`` 依 ``crlf`` 轉換。
    """
    raise NotImplementedError("T11: write_srt")
