"""T13：ASS 輸出。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from smartcut.core.models import Cue
from smartcut.core.subwriters import ASS_FONT, write_ass


def C(cue_id: str, start: int, end: int, text: str) -> Cue:
    return Cue(id=cue_id, srt_index=1, start_ms=start, end_ms=end, text=text)


TITLES = [C("T0001", 0, 5_000, "第一單元：法服\n正規法服組成")]
SPEECH = [
    C("C0001", 500, 2_000, "佇這个所在，欲閣講"),
    C("C0002", 3_723_456, 3_725_000, "大括號 {\\b1} 與反斜線 C:\\Name\r\n第二行"),
]


def written(tmp_path: Path, titles=TITLES, speech=SPEECH, width: int = 1920, height: int = 1080) -> str:
    path = tmp_path / "x.ass"
    write_ass(titles, speech, path, width, height)
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\n") == raw.count(b"\r\n")
    return raw.decode("utf-8-sig")


def styles(text: str) -> dict[str, dict[str, str]]:
    lines = text.splitlines()
    keys = [k.strip() for k in lines[lines.index("[V4+ Styles]") + 1].removeprefix("Format:").split(",")]
    out = {}
    for line in lines:
        if line.startswith("Style:"):
            values = dict(zip(keys, line.removeprefix("Style:").strip().split(","), strict=True))
            out[values["Name"]] = values
    return out


def dialogues(text: str) -> list[list[str]]:
    return [
        line.removeprefix("Dialogue: ").split(",", 9) for line in text.splitlines() if line.startswith("Dialogue:")
    ]


def test_header_and_styles(tmp_path: Path) -> None:
    text = written(tmp_path, width=1280, height=720)
    assert "PlayResX: 1280\r\n" in text and "PlayResY: 720\r\n" in text
    st = styles(text)
    assert set(st) == {"Title", "Speech"}
    assert st["Title"]["Alignment"] == "8" and st["Speech"]["Alignment"] == "2"
    assert st["Title"]["Fontname"] == st["Speech"]["Fontname"] == ASS_FONT == "PingFang TC"


def test_font_scales_with_short_side(tmp_path: Path) -> None:
    full = styles(written(tmp_path))["Speech"]["Fontsize"]
    assert styles(written(tmp_path, width=640, height=360))["Speech"]["Fontsize"] == str(int(full) // 3)
    assert styles(written(tmp_path, width=1080, height=1920))["Speech"]["Fontsize"] == full


def test_events_timing_order_and_escaping(tmp_path: Path) -> None:
    rows = dialogues(written(tmp_path))
    assert [(r[1], r[2], r[3]) for r in rows] == [
        ("0:00:00.00", "0:00:05.00", "Title"),
        ("0:00:00.50", "0:00:02.00", "Speech"),
        ("1:02:03.45", "1:02:05.00", "Speech"),
    ]
    assert rows[0][9] == "第一單元：法服\\N正規法服組成"
    assert rows[1][9] == "佇這个所在，欲閣講"  # 原文逗號保留
    assert rows[2][9] == "大括號 \\{\\\u2060b1\\} 與反斜線 C:\\\u2060Name\\N第二行"


def test_skips_empty_and_sub_centisecond_cues(tmp_path: Path) -> None:
    speech = [C("C1", 0, 5, "太短"), C("C2", 0, 1_000, ""), C("C3", 0, 1_000, "\n")]
    assert dialogues(written(tmp_path, titles=[], speech=speech)) == []


@pytest.mark.parametrize(("width", "height"), [(0, 1080), (1920, 0), (-1, -1)])
def test_rejects_bad_resolution(tmp_path: Path, width: int, height: int) -> None:
    with pytest.raises(ValueError):
        write_ass([], [], tmp_path / "x.ass", width, height)


@pytest.mark.ffmpeg
def test_ffmpeg_can_read(tmp_path: Path) -> None:
    path = tmp_path / "x.ass"
    write_ass(TITLES, SPEECH, path, 1920, 1080)
    base = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path)]
    # null muxer 沒有預設字幕編碼器，純字幕輸入必須指定 -c:s
    decoded = subprocess.run([*base, "-c:s", "ass", "-f", "null", "-"], capture_output=True, text=True)
    assert decoded.returncode == 0 and decoded.stderr == ""
    srt = subprocess.run([*base, "-f", "srt", "-"], capture_output=True, text=True, encoding="utf-8", check=True)
    assert srt.stdout.count("-->") == 3
    for piece in ("正規法服組成", "佇這个所在，欲閣講", "第二行", "01:02:03,450 --> 01:02:05,000"):
        assert piece in srt.stdout
