"""關鍵影格掃描（T12 擁有，PLAN 3.7）。

時間都在「媒體時間軸」上（pts − format.start_time，見 ``probe`` 模組說明）。
"""

from __future__ import annotations

import statistics
import subprocess
import tempfile
from collections.abc import Sequence
from itertools import pairwise
from os import PathLike, fspath

from smartcut.core.cache import Cache
from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.probe import _ffprobe_json, _format_start_s

_KEYFRAMES_NAME = "keyframes.json"
_PACKETS_NAME = "packets.json"
_CACHE_VERSION = 1


def _scan_packets(path: str | PathLike[str]) -> tuple[list[int], list[int]]:
    """讀一次視訊封包，回傳 ``(關鍵影格毫秒, 所有可顯示影格的微秒)``，都已排序、去重。"""
    origin_s = _format_start_s(_ffprobe_json(path))
    # V:0 = 第一條視訊串流（不含封面圖片）
    cmd = [
        str(find_ffmpeg().ffprobe), "-v", "error", "-select_streams", "V:0",
        "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", "-i", fspath(path),
    ]  # fmt: skip
    keys: set[int] = set()
    frames: set[int] = set()
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors) as proc:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:  # 逐行讀，2 小時約 20 萬行
                    fields = line.split(b",")
                    if len(fields) < 2:
                        continue
                    try:
                        us = round((float(fields[0]) - origin_s) * 1_000_000)
                    except ValueError:  # pts_time=N/A
                        continue
                    flags = fields[1]
                    if b"K" in flags:
                        # edit list 藏起來的開頭關鍵影格 pts 是負的，仍是最早可切的位置
                        keys.add(max(0, round(us / 1000)))
                    if b"D" not in flags and us >= 0:  # D = 解碼後丟棄，不會顯示
                        frames.add(us)
            except BaseException:
                proc.kill()
                raise
        if proc.returncode != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()[-500:]
            raise ValueError(f"ffprobe 無法讀取 {fspath(path)} 的封包：{detail}")
    return sorted(keys), sorted(frames)


def _cached(cache: Cache | None, name: str, key: str) -> list[int] | None:
    data = cache.get_json(name) if cache else None
    if isinstance(data, dict) and data.get("version") == _CACHE_VERSION and isinstance(data.get(key), list):
        return data[key]
    return None


def _scan_and_store(path: str | PathLike[str], cache: Cache | None) -> tuple[list[int], list[int]]:
    keys, frames = _scan_packets(path)
    if cache:
        cache.put_json(_PACKETS_NAME, {"version": _CACHE_VERSION, "pts_us": frames})
        cache.put_json(_KEYFRAMES_NAME, {"version": _CACHE_VERSION, "keyframes_ms": keys})
    return keys, frames


def list_keyframes(path: str | PathLike[str], cache: Cache | None = None) -> list[int]:
    """回傳視訊關鍵影格的時間（毫秒，遞增，媒體時間軸）。

    ``ffprobe -v error -select_streams V:0 -show_entries packet=pts_time,flags -of csv=p=0``，篩選 flags 含 ``K``。
    只讀封包、不解碼。``cache`` 有值時存成 ``keyframes.json``（同一次掃描的影格時間存 ``packets.json``）。
    """
    cached = _cached(cache, _KEYFRAMES_NAME, "keyframes_ms")
    return cached if cached is not None else _scan_and_store(path, cache)[0]


def list_frame_times_us(path: str | PathLike[str], cache: Cache | None = None) -> list[int]:
    """回傳所有會顯示的視訊影格時間（**微秒**，遞增，媒體時間軸）。

    重新編碼時把切點對齊到來源影格用（docs/spike-ffmpeg.md 10.2）。用微秒是因為 29.97fps 的影格時間
    四捨五入到毫秒後，``-ss a'-0.0005`` 會不夠精確。和 ``list_keyframes`` 共用同一次封包掃描。
    """
    cached = _cached(cache, _PACKETS_NAME, "pts_us")
    return cached if cached is not None else _scan_and_store(path, cache)[1]


def gop_stats(keyframes_ms: Sequence[int]) -> tuple[int, int]:
    """回傳 ``(gop_max_ms, gop_median_ms)``。少於 2 個關鍵影格時回傳 ``(0, 0)``。"""
    gaps = [b - a for a, b in pairwise(keyframes_ms)]
    if not gaps:
        return 0, 0
    return max(gaps), round(statistics.median(gaps))
