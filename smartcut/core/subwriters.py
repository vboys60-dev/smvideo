"""字幕檔輸出：ASS（T13 擁有）。SRT 寫出使用 ``srt.write_srt``。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike

from smartcut.core.models import Cue

ASS_FONT = "PingFang TC"


def write_ass(
    title_cues: Sequence[Cue],
    speech_cues: Sequence[Cue],
    path: str | PathLike[str],
    width: int,
    height: int,
) -> None:
    """寫出一個 ASS 檔，內含兩種樣式：``Title``（Alignment 8，上方）與 ``Speech``（Alignment 2，下方）。

    字型 ``ASS_FONT``，``PlayResX/PlayResY`` 等於影片解析度；換行轉成 ``\\N``，跳脫 ``{`` ``}``；
    時間用 ``timecode.format_ass``。UTF-8（有 BOM），CRLF。
    """
    raise NotImplementedError("T13: write_ass")
