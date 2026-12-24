"""SRT 讀寫（T11 擁有）。"""

from __future__ import annotations

import codecs
import re
from collections.abc import Sequence
from os import PathLike
from pathlib import Path

from smartcut.core.models import Cue
from smartcut.core.timecode import TimecodeError, format_srt, parse_srt_time

_TIME = r"\d+:\d{1,2}:\d{1,2}(?:[,.]\d{1,3})?"
# 時間行：後面可以接座標之類的多餘文字（以空白分開）
_TIME_LINE = re.compile(rf"^\s*({_TIME})\s*-->\s*({_TIME})(?!\S)")
# 「看起來像時間行」：即使解析失敗也當成區塊分界，壞掉的區塊才不會黏到上一句
_BOUNDARY = re.compile(r"^\s*-?\d+\s*[:：][^>]*-->")
_INDEX = re.compile(r"^\s*([0-9]+)\s*$")


class SrtError(ValueError):
    """SRT 檔的文字編碼無法辨識。"""


def _decode(data: bytes, path: Path) -> tuple[str, str]:
    if data.startswith(codecs.BOM_UTF8):
        candidates = ["utf-8-sig"]
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        candidates = ["utf-16"]
    else:
        candidates = ["utf-8", "cp950"]
    for encoding in candidates:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        # 大量 NUL 代表其實是沒有 BOM 的 UTF-16；零星的 NUL 只是雜訊，拿掉即可
        if text.count("\x00") * 10 <= len(text):
            return text.replace("\x00", "").lstrip("\ufeff"), encoding
    raise SrtError(
        f"無法辨識字幕檔的文字編碼：{path}（支援 UTF-8、含 BOM 的 UTF-16、Big5/CP950）。"
        "請用文字編輯器另存成 UTF-8 再試一次。"
    )


def _index_line(lines: list[str], time_at: int) -> int | None:
    """時間行 ``lines[time_at]`` 的序號行位置；沒有序號時回傳 None。

    時間行前面最後一個非空白行是純數字，而且「緊貼著時間行」或「前面是空行／檔頭」才算序號；
    否則它是上一句的文字（例如上一句剛好只有「108」，而這一句缺序號）。
    """
    i = time_at - 1
    while i >= 0 and not lines[i].strip():
        i -= 1
    if i < 0 or not _INDEX.match(lines[i]):
        return None
    if i == time_at - 1 or i == 0 or not lines[i - 1].strip():
        return i
    return None


def _cue_text(lines: list[str]) -> str:
    """區塊的文字行。空行之後又出現純數字行，代表下一個（缺時間行的）壞區塊，到此為止。"""
    kept: list[str] = []
    after_blank = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            after_blank = True
            continue
        if kept and after_blank and _INDEX.match(stripped):
            break
        kept.append(stripped)
        after_blank = False
    return "\n".join(kept)


def read_srt(path: str | PathLike[str]) -> tuple[list[Cue], str]:
    """讀取 SRT，回傳 ``(cues, encoding)``。

    - 自動偵測編碼：``utf-8-sig``、``utf-8``、``utf-16``（有 BOM）、``cp950``，依序嘗試；回傳實際使用的名稱。
    - 容忍格式錯誤：缺序號、多餘空白行、``.`` 當毫秒分隔、時間行多餘的座標文字、結尾沒有空白行。
      無法解析的區塊略過（不丟例外）。
    - cue 依檔案順序編號：``id = f"C{n:04d}"``（n 從 1 起），``srt_index`` 保留原檔序號（缺少時用 n）。
    - 多行文字以 ``\\n`` 串接，去掉每行頭尾空白；保留原本用字，不做任何正規化。
    - 不排序、不合併；時間重疊交給 ``snap.build_groups``。
    """
    path = Path(path)
    text, encoding = _decode(path.read_bytes(), path)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    times = [i for i, line in enumerate(lines) if _BOUNDARY.match(line)]
    indexes = [_index_line(lines, i) for i in times]
    cues: list[Cue] = []
    for k, at in enumerate(times):
        match = _TIME_LINE.match(lines[at])
        if not match:
            continue
        try:
            start, end = parse_srt_time(match[1]), parse_srt_time(match[2])
        except TimecodeError:
            continue
        if k + 1 < len(times):
            stop = indexes[k + 1] if indexes[k + 1] is not None else times[k + 1]
        else:
            stop = len(lines)
        body = _cue_text(lines[at + 1 : stop])
        if end < start or not body:
            continue
        n = len(cues) + 1
        index_at = indexes[k]
        srt_index = int(lines[index_at]) if index_at is not None else n
        cues.append(Cue(id=f"C{n:04d}", srt_index=srt_index, start_ms=start, end_ms=end, text=body))
    return cues, encoding


def write_srt(cues: Sequence[Cue], path: str | PathLike[str], bom: bool = False, crlf: bool = True) -> None:
    """寫出 SRT（UTF-8）。序號從 1 重新編號；``bom`` 決定是否加 UTF-8 BOM；``crlf`` 決定換行符號。

    時間格式用 ``timecode.format_srt``；cue 文字中的 ``\\n`` 依 ``crlf`` 轉換。
    """
    newline = "\r\n" if crlf else "\n"
    blocks: list[str] = []
    for n, cue in enumerate(cues, 1):
        # 文字中的空行會把區塊切開，寫出前拿掉
        lines = cue.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        body = newline.join(line for line in lines if line.strip())
        blocks.append(
            f"{n}{newline}{format_srt(cue.start_ms)} --> {format_srt(cue.end_ms)}{newline}{body}{newline}{newline}"
        )
    Path(path).write_bytes("".join(blocks).encode("utf-8-sig" if bom else "utf-8"))
