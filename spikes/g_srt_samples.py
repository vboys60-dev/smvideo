"""(g) 產生給剪映匯入測試的外掛 SRT：UTF-8 有／無 BOM × CRLF／LF，標題與逐字各一份。

檔案寫到 spikes/samples/jianying/（小型文字檔，有提交進 repo），
時間對應 mac_check.sh 產生的 60 秒測試影片 smartcut_check.mp4。
也用 ffmpeg 的 srt demuxer 驗證四種格式都讀得到相同的 cue 數。

用法：python spikes/g_srt_samples.py
"""
from __future__ import annotations

import re
from pathlib import Path

from common import FFMPEG, run, save

DIR = Path(__file__).resolve().parent / "samples" / "jianying"

SPEECH = [  # (start_s, end_s, 文字)：刻意包含台語用字、標點、全形符號
    (1.0, 3.5, "各位同學大家好，今仔日欲講法服。"),
    (4.0, 7.2, "這个法服佇東南亞的小法，有真濟無仝款的穿法。"),
    (8.0, 11.0, "第一點：顏色（紅、黑、黃）"),
    (12.0, 15.5, "閣來咱看這張相片——"),
    (20.0, 24.0, "這段前面有 4 秒的靜音，給你確認時間有沒有對上。"),
    (30.0, 34.0, "兩行字幕測試\n第二行"),
    (50.0, 55.0, "最後一句：多謝大家。"),
]
TITLE = [
    (0.0, 20.0, "小法課程｜2026年12月21日\n第一單元：法師正統法服與東南亞小法發展現況"),
    (20.0, 40.0, "01 法服與派別規範\n第一單元：法師正統法服"),
    (40.0, 60.0, "1. 法服顏色的意義"),
]


def ts(t: float) -> str:
    ms = round(t * 1000)
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt(cues, eol: str) -> str:
    blocks = [f"{i}{eol}{ts(a)} --> {ts(b)}{eol}{text.replace(chr(10), eol)}{eol}"
              for i, (a, b, text) in enumerate(cues, 1)]
    return eol.join(blocks)


def main() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    res = []
    for bom in (True, False):
        for eol_name, eol in (("crlf", "\r\n"), ("lf", "\n")):
            tag = f"{'bom' if bom else 'nobom'}_{eol_name}"
            for kind, cues in (("逐字", SPEECH), ("標題", TITLE)):
                path = DIR / f"smartcut_check.{tag}.{kind}.srt"
                data = srt(cues, eol).encode("utf-8")
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)
                p = run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
                         "-f", "srt", "-"])
                n = len(re.findall(r"-->", p.stdout))
                head = path.read_bytes()[:8]
                res.append({"file": path.name, "bytes": path.stat().st_size, "head_hex": head.hex(" "),
                            "ffmpeg_cues": n, "expected": len(cues),
                            "ffmpeg_text_ok": cues[0][2].split("\n")[0] in p.stdout})
                print(res[-1])
    save("g_srt_samples", res)


if __name__ == "__main__":
    main()
