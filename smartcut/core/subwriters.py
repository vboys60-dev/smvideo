"""字幕檔輸出：ASS（T13 擁有）。SRT 寫出使用 ``srt.write_srt``。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike

from smartcut.core.models import Cue
from smartcut.core.timecode import format_ass

ASS_FONT = "PingFang TC"

_STYLE_FORMAT = (
    "Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
    "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
    "MarginL, MarginR, MarginV, Encoding"
)
_EVENT_FORMAT = "Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"


def _escape(text: str) -> str:
    """轉成 ASS 的 Text 欄位。

    ASS 沒有反斜線本身的跳脫寫法，所以在原文的反斜線後插入不可見的 U+2060，
    避免 ``\\N``、``\\h`` 之類的原文被當成控制碼。
    """
    text = "\n".join(text.splitlines()).strip("\n")
    text = text.replace("\\", "\\\u2060")
    text = text.replace("{", "\\{").replace("}", "\\}")
    return text.replace("\n", "\\N")


def _style(name: str, size: int, alignment: int, outline: int, margin_h: int, margin_v: int) -> str:
    # 白字、黑邊、粗體（僅標題）；顏色格式是 &HAABBGGRR
    bold = -1 if name == "Title" else 0
    return (
        f"Style: {name},{ASS_FONT},{size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,{bold},0,0,0,"
        f"100,100,0,0,1,{outline},0,{alignment},{margin_h},{margin_h},{margin_v},1"
    )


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

    文字是空的，或捨到百分之一秒後長度為 0 的 cue 不寫出。``width``／``height`` 不是正數時丟出 ``ValueError``。
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"影片解析度不合法：{width}x{height}")

    # 字級與邊距依短邊縮放，直式影片的字才不會超出畫面寬度
    base = min(width, height)

    def scaled(value: int) -> int:
        return max(1, round(base * value / 1080))

    events: list[tuple[int, int, str]] = []
    for order, (style, cues) in enumerate((("Title", title_cues), ("Speech", speech_cues))):
        for cue in cues:
            start, end = format_ass(cue.start_ms), format_ass(cue.end_ms)
            text = _escape(cue.text)
            if start == end or not text.strip():
                continue
            events.append((cue.start_ms, order, f"Dialogue: 0,{start},{end},{style},,0,0,0,,{text}"))
    events.sort(key=lambda e: e[:2])

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        f"Format: {_STYLE_FORMAT}",
        _style("Title", scaled(56), 8, scaled(3), scaled(40), scaled(40)),
        _style("Speech", scaled(60), 2, scaled(3), scaled(40), scaled(40)),
        "",
        "[Events]",
        f"Format: {_EVENT_FORMAT}",
        *(line for _, _, line in events),
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write("".join(f"{line}\r\n" for line in lines))
