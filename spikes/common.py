"""T02 spike 共用工具：執行 ffmpeg/ffprobe、產物路徑、量測標記。

只給 spikes/ 使用，不是正式程式碼。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / ".out"
MEDIA = OUT / "media"
RESULTS = OUT / "results"
for _d in (OUT, MEDIA, RESULTS):
    _d.mkdir(parents=True, exist_ok=True)

FFMPEG = os.environ.get("FFMPEG", shutil.which("ffmpeg") or "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", shutil.which("ffprobe") or "ffprobe")

# 標記：每 51 個影格（30fps 時 1.7 秒）出現一次，持續 9 影格（0.3 秒）。
# 畫面左上角平常是黑色方塊，標記時變白；聲音同時出現 1kHz 正弦波。
MARK_PERIOD_FRAMES = 51
MARK_ON_FRAMES = 9


def run(cmd: list[str], *, check: bool = True, capture: bool = True, **kw) -> subprocess.CompletedProcess:
    t0 = time.monotonic()
    p = subprocess.run(cmd, text=True, capture_output=capture, **kw)
    p.elapsed = time.monotonic() - t0  # type: ignore[attr-defined]
    if check and p.returncode != 0:
        sys.stderr.write(" ".join(cmd) + "\n" + (p.stderr or "")[-3000:])
        raise RuntimeError(f"command failed rc={p.returncode}")
    return p


def ff(*args: str, **kw) -> subprocess.CompletedProcess:
    return run([FFMPEG, "-nostdin", "-hide_banner", "-y", "-loglevel", "error", *args], **kw)


def probe(path: Path | str, *extra: str) -> dict:
    p = run([FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", *extra, str(path)])
    return json.loads(p.stdout)


def stream_times(path: Path | str) -> dict:
    """各串流的 start_time / duration（秒），以及容器長度。"""
    j = probe(path)
    out: dict = {"format_duration": float(j["format"].get("duration", "nan"))}
    for s in j["streams"]:
        key = s["codec_type"][0]  # v / a / s
        if key in out:
            key += str(s["index"])
        out[key + "_start"] = float(s.get("start_time", "nan"))
        out[key + "_dur"] = float(s.get("duration", "nan"))
    return out


def keyframes(path: Path | str) -> list[float]:
    """§3.7 的指令：只讀封包，篩 flags 含 K。"""
    p = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "packet=pts_time,flags", "-of", "csv=p=0", str(path)])
    kfs = []
    for line in p.stdout.splitlines():
        pts, _, flags = line.partition(",")
        if "K" in flags and pts not in ("", "N/A"):
            kfs.append(float(pts))
    return sorted(kfs)


def video_marks(path: Path | str, noedl: bool = False) -> list[float]:
    """解碼輸出，回傳畫面標記（左上角變白）開始的時間（檔案時間軸）。

    noedl=True 時忽略 edit list，模擬不支援 edit list 的播放器／剪輯軟體。
    """
    pre = ["-ignore_editlist", "1"] if noedl else []
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-copyts", *pre, "-i", str(path), "-map", "0:v:0", "-an",
             "-vf", "crop=40:40:20:20,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:file=-",
             "-f", "null", "-"])
    onsets, prev, t = [], False, None
    for line in p.stdout.splitlines():
        m = re.search(r"pts_time:(-?[\d.]+)", line)
        if m:
            t = float(m.group(1))
            continue
        if not line.startswith("lavfi.signalstats.YAVG=") or t is None:
            continue
        y = float(line.split("=", 1)[1])
        on = y > 128
        if on and not prev:
            onsets.append(t)
        prev = on
    return onsets


def video_first_last(path: Path | str) -> tuple[float, float, int]:
    p = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time",
             "-of", "csv=p=0", str(path)])
    ts = [float(x) for x in p.stdout.split() if x not in ("N/A",)]
    return ts[0], ts[-1], len(ts)


_SIL_END = re.compile(r"silence_end: (-?[\d.]+)")
_SIL_START = re.compile(r"silence_start: (-?[\d.]+)")


def audio_marks(path: Path | str, noise: str = "-30dB", d: float = 0.05, noedl: bool = False) -> list[float]:
    """silencedetect 的 silence_end = 標記聲音開始的時間（以檔案時間軸計）。

    注意要加 -copyts：否則 ffmpeg 會先減掉檔案的 start_time，量出假的 A/V 偏移。
    """
    pre = ["-ignore_editlist", "1"] if noedl else []
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-copyts", *pre, "-i", str(path), "-map", "0:a:0", "-vn",
             "-af", f"silencedetect=noise={noise}:d={d}", "-f", "null", "-"])
    ends = [float(x) for x in _SIL_END.findall(p.stderr)]
    return ends


def pair_offsets(a: list[float], v: list[float], tol: float = 0.5) -> list[float]:
    """每個畫面標記找最近的聲音標記，回傳 (audio - video) 秒。"""
    out = []
    for tv in v:
        best = min(a, key=lambda ta: abs(ta - tv), default=None)
        if best is not None and abs(best - tv) <= tol:
            out.append(best - tv)
    return out


def frame_hashes(path: Path | str, *pre: str) -> list[tuple[float, str]]:
    """framemd5：(pts 秒, md5)。用來判斷輸出的第一格對應來源的哪一格。"""
    p = run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", *pre, "-i", str(path),
             "-map", "0:v:0", "-f", "framemd5", "-"])
    rows = []
    tb = None
    for line in p.stdout.splitlines():
        if line.startswith("#tb 0:"):
            num, den = line.split(":", 1)[1].strip().split("/")
            tb = int(num) / int(den)
        if line.startswith("#") or not line.strip():
            continue
        parts = [x.strip() for x in line.split(",")]
        rows.append((int(parts[2]) * tb, parts[5]))
    return rows


def save(name: str, data) -> Path:
    path = RESULTS / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return path


def stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    xs2 = sorted(xs)
    return {"n": len(xs), "min_ms": round(xs2[0] * 1000, 1), "max_ms": round(xs2[-1] * 1000, 1),
            "median_ms": round(xs2[len(xs2) // 2] * 1000, 1)}
