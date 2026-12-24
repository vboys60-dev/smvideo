#!/usr/bin/env python3
"""用 ffmpeg 產生合成課程影片：testsrc2 畫面，每句字幕對應一段固定頻率的音頻，句間靜音。

預設輸出 35 分鐘 640x360 的四種變體；--long 2h --hd 另做效能測試用的單一長片。
"""
from __future__ import annotations

import argparse
import array
import json
import math
import re
import shutil
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import scenario as sc
from common import DEFAULT_CACHE_DIR, check, load_expected, run

AMPLITUDE = round(32767 * 10 ** (-12 / 20))
LONG_GOP_MS = 2000


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"找不到 {tool}。macOS 請執行 brew install ffmpeg；Linux 請用套件管理器安裝。")


def parse_duration_ms(text: str) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(h|m|s)?", text)
    if not m:
        raise argparse.ArgumentTypeError(f"無法解讀長度：{text}（例如 2h、90m、600s）")
    return round(float(m[1]) * {"h": 3600, "m": 60, "s": 1, None: 1}[m[2]] * 1000)


def tile_cues(cues, total_ms: int):
    """長片：把 35 分鐘的字幕接龍重複到指定長度。大綱只對應第一輪。"""
    out = []
    for offset in range(0, total_ms, sc.DURATION_MS):
        for c in cues:
            if c.end_ms + offset <= total_ms:
                out.append(replace(c, index=len(out) + 1, start_ms=c.start_ms + offset,
                                   end_ms=c.end_ms + offset))
    return out


def write_audio(path: Path, cues, total_ms: int, rate: int) -> None:
    """16-bit 單聲道 WAV。頻率是整數 Hz，所以 1 秒的波形表可以直接重複拼接。"""
    tables: dict[int, bytes] = {}

    def tone(freq: int, samples: int) -> bytes:
        if freq not in tables:
            data = array.array("h", (round(AMPLITUDE * math.sin(2 * math.pi * freq * i / rate))
                                     for i in range(rate)))
            if sys.byteorder == "big":
                data.byteswap()
            tables[freq] = data.tobytes()
        whole, rest = divmod(samples, rate)
        return tables[freq] * whole + tables[freq][: rest * 2]

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        position = 0
        for c in cues:
            start, end = c.start_ms * rate // 1000, c.end_ms * rate // 1000
            wav.writeframesraw(bytes(2 * (start - position)))
            wav.writeframesraw(tone(c.freq_hz, end - start))
            position = end
        wav.writeframesraw(bytes(2 * (total_ms * rate // 1000 - position)))


FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]


def encode_h264(out: Path, audio: Path, total_ms: int, size: str, fps: int, gop_ms: int,
                bitrate: str | None = None) -> None:
    gop = gop_ms * fps // 1000
    quality = ["-b:v", bitrate] if bitrate else ["-crf", "28"]
    run(FFMPEG + [
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={total_ms / 1000}",
        "-i", str(audio), "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", *quality, "-pix_fmt", "yuv420p",
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)])


def remux(out: Path, video: Path, audio: Path, acodec: list[str]) -> None:
    run(FFMPEG + ["-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a",
                  "-c:v", "copy", *acodec, str(out)])


# ---------------------------------------------------------------- 自我檢查

def ffprobe_info(path: Path) -> dict:
    return json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                           "-of", "json", str(path)]).stdout)


def keyframes_ms(path: Path) -> list[int]:
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "packet=pts_time,flags", "-of", "csv=p=0", str(path)]).stdout
    rows = (line.split(",") for line in out.splitlines() if line)
    return sorted(round(float(r[0]) * 1000) for r in rows if "K" in r[1])


def detect_silences(path: Path, noise_db: int, min_ms: int, total_ms: int) -> list[tuple[int, int]]:
    err = run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-map", "0:a:0", "-af",
               f"silencedetect=noise={noise_db}dB:d={min_ms / 1000}", "-f", "null", "-"]).stderr
    starts = [max(0, round(float(x) * 1000)) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [round(float(x) * 1000) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    if len(ends) == len(starts) - 1:
        ends.append(total_ms)
    check(len(starts) == len(ends), f"{path.name}：silencedetect 輸出不成對")
    return list(zip(starts, ends))


def verify(path: Path, spec: dict, media: dict, silences: list[dict]) -> None:
    total = media["duration_ms"]
    info = ffprobe_info(path)
    streams = {s["codec_type"]: s for s in info["streams"]}
    video, audio = streams["video"], streams["audio"]
    duration = round(float(info["format"]["duration"]) * 1000)
    check(abs(duration - total) <= 100, f"{path.name}：長度 {duration} ms，應為 {total} ms")
    check((video["codec_name"], audio["codec_name"]) == (spec["vcodec"], spec["acodec"]),
          f"{path.name}：編碼 {video['codec_name']}/{audio['codec_name']} 不符")
    check((video["width"], video["height"]) == (media["width"], media["height"]),
          f"{path.name}：解析度不符")
    check(video["r_frame_rate"] == f"{media['fps']}/1", f"{path.name}：影格率 {video['r_frame_rate']}")
    check(int(audio["sample_rate"]) == media["audio_rate"], f"{path.name}：取樣率不符")

    keys = keyframes_ms(path)
    gop = spec["gop_ms"]
    check(len(keys) == (total + gop - 1) // gop and abs(keys[0]) <= 1
          and all(abs(k - i * gop) <= 2 for i, k in enumerate(keys)),
          f"{path.name}：關鍵影格間距不是 {gop} ms（前幾個：{keys[:4]}，共 {len(keys)} 個）")

    cfg = media["silence_detect"]
    found = detect_silences(path, cfg["noise_db"], cfg["min_dur_ms"], total)
    check(len(found) == len(silences), f"{path.name}：靜音數 {len(found)}，應為 {len(silences)}")
    worst = max((max(abs(a - s["start_ms"]), abs(b - s["end_ms"]))
                 for (a, b), s in zip(found, silences)), default=0)
    check(worst <= cfg["tolerance_ms"], f"{path.name}：靜音位置誤差 {worst} ms")
    print(f"  {path.name}: {duration / 1000:.2f}s, GOP {gop / 1000:g}s, "
          f"{len(found)} 段靜音（最大誤差 {worst} ms）, {path.stat().st_size / 1e6:.0f} MB")


def make(cache_dir: Path, update_expected: bool = False, hd: bool = False,
         fps: int | None = None, long_ms: int | None = None) -> list[Path]:
    require_ffmpeg()
    cues = sc.build_cues()
    media = dict(load_expected("media", sc.expected_media(cues), update_expected))
    if hd:
        media.update(width=1280, height=720)
    if fps:
        media.update(fps=fps)
    size = f"{media['width']}x{media['height']}"
    cache_dir.mkdir(parents=True, exist_ok=True)

    silences = media["silences"]
    if long_ms:
        cues = tile_cues(cues, long_ms)
        media["duration_ms"] = long_ms
        silences = [{"start_ms": a, "end_ms": b} for a, b in sc.silences(cues, long_ms)]
        label = f"long_{long_ms / 3_600_000:g}h" + ("_hd" if hd else "")

    total = media["duration_ms"]
    audio = cache_dir / ".audio.wav"
    try:
        write_audio(audio, cues, total, media["audio_rate"])
        if long_ms:
            out = cache_dir / f"{label}.mp4"
            # 固定位元率，讓 2 小時 720p 超過 1 GB
            encode_h264(out, audio, total, size, media["fps"], LONG_GOP_MS,
                        bitrate="1500k" if hd else None)
            (cache_dir / f"{label}.srt").write_bytes(sc.render_srt(cues).encode("utf-8"))
            specs = [{"file": out.name, "vcodec": "h264", "acodec": "aac", "gop_ms": LONG_GOP_MS}]
        else:
            specs = media["variants"]
            gop1, gop8, mov, mkv = (cache_dir / s["file"] for s in specs)
            with ThreadPoolExecutor(2) as pool:
                for job in [pool.submit(encode_h264, path, audio, total, size, media["fps"],
                                        spec["gop_ms"])
                            for path, spec in zip((gop1, gop8), specs)]:
                    job.result()
            remux(mov, gop1, audio, ["-c:a", "pcm_s16le"])
            remux(mkv, gop1, audio, ["-c:a", "aac", "-b:a", "128k"])
    finally:
        audio.unlink(missing_ok=True)

    paths = [cache_dir / s["file"] for s in specs]
    with ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(verify, p, s, media, silences) for p, s in zip(paths, specs)]:
            job.result()
    return paths


def add_video_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--long", type=parse_duration_ms, metavar="長度", dest="long_ms",
                    help="改產生效能測試用長片，例如 2h")
    ap.add_argument("--hd", action="store_true", help="1280x720（預設 640x360）")
    ap.add_argument("--fps", type=int, help="影格率（預設 10）")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--update-expected", action="store_true")
    add_video_args(ap)
    args = ap.parse_args()
    make(args.cache_dir, args.update_expected, args.hd, args.fps, args.long_ms)
