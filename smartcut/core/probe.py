"""ffprobe 讀取媒體資訊（T12 擁有）。

**媒體時間軸**（本層所有模組共用）：``時間 = 封包／影格 pts − format.start_time``，也就是
ffmpeg ``-ss``／``-t`` 與播放器使用的時間軸，影片開頭是 0。mp4／mov 的 ``start_time`` 通常是 0，
和 ffprobe 的 pts 相同；mkv（例如 -0.021 秒）、ts（例如 1.4 秒）則會差一個常數。
關鍵影格（``keyframes``）、靜音與波形峰值（``audio_scan``）都已換算到這個時間軸。
"""

from __future__ import annotations

import json
import subprocess
from os import PathLike, fspath
from pathlib import Path
from typing import Any

from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.models import MediaInfo

_PROBE_TIMEOUT_S = 120.0
_VFR_TOLERANCE = 0.01  # avg_frame_rate 和 r_frame_rate 差超過 1% 視為可變影格率


def _ffprobe_json(path: str | PathLike[str]) -> dict[str, Any]:
    """``ffprobe -show_format -show_streams`` 的結果。檔案不存在丟 FileNotFoundError，讀不了丟 ValueError。"""
    name = fspath(path)
    if not Path(name).is_file():
        raise FileNotFoundError(f"找不到影片檔：{name}")
    cmd = [
        str(find_ffmpeg().ffprobe), "-v", "error", "-show_format", "-show_streams", "-of", "json",
        "-i", name,
    ]  # fmt: skip
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_PROBE_TIMEOUT_S,
    )
    if proc.returncode != 0:
        raise ValueError(f"ffprobe 無法讀取 {name}：{proc.stderr.strip()[-500:]}")
    return json.loads(proc.stdout)


def _seconds(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _positive_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _rate(value: Any) -> tuple[int, int] | None:
    """``"30000/1001"`` → (30000, 1001)；``"0/0"`` 或無法解讀 → None。"""
    num, _, den = str(value or "").partition("/")
    n, d = _positive_int(num), _positive_int(den or 1)
    return (n, d) if n and d else None


def _video_stream(data: dict[str, Any]) -> dict[str, Any] | None:
    """第一條視訊串流（略過封面圖片）。"""
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    return None


def _audio_stream(data: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)


def _format_start_s(data: dict[str, Any]) -> float:
    """媒體時間軸的原點（秒，可能是負數）。"""
    return _seconds(data.get("format", {}).get("start_time")) or 0.0


def _duration_ms(data: dict[str, Any]) -> int:
    duration = _seconds(data.get("format", {}).get("duration"))
    if duration is None:
        duration = max((_seconds(s.get("duration")) or 0.0 for s in data.get("streams", [])), default=0.0)
    return max(0, round(duration * 1000))


def _is_rotated_sideways(stream: dict[str, Any]) -> bool:
    values = [stream.get("tags", {}).get("rotate")]
    values += [side.get("rotation") for side in stream.get("side_data_list", [])]
    for value in values:
        degrees = _seconds(value)
        if degrees is not None:
            return round(degrees) % 180 == 90
    return False


def probe(path: str | PathLike[str]) -> MediaInfo:
    """用 ffprobe 讀取第一條視訊與第一條音訊串流的資訊。

    ``duration_ms`` 取 format duration；``fps_num/fps_den`` 取 avg_frame_rate，和 r_frame_rate 明顯不同時
    ``vfr=True``。``gop_max_ms``／``gop_median_ms`` 留空（由 keyframes 掃描後填入）。
    ``width``／``height`` 是顯示尺寸（旋轉 90／270 度的影片會對調）。
    沒有視訊串流時丟 ValueError；檔案不存在丟 FileNotFoundError。
    """
    data = _ffprobe_json(path)
    video = _video_stream(data)
    if video is None:
        raise ValueError(f"檔案沒有視訊串流：{fspath(path)}")
    audio = _audio_stream(data)
    fmt = data.get("format", {})

    avg = _rate(video.get("avg_frame_rate"))
    real = _rate(video.get("r_frame_rate"))
    fps_num, fps_den = avg or real or (0, 1)
    vfr = bool(avg and real and abs(avg[0] / avg[1] - real[0] / real[1]) > _VFR_TOLERANCE * real[0] / real[1])

    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    if _is_rotated_sideways(video):
        width, height = height, width

    return MediaInfo(
        duration_ms=_duration_ms(data),
        fps_num=fps_num,
        fps_den=fps_den,
        vfr=vfr,
        width=width,
        height=height,
        vcodec=video.get("codec_name") or "unknown",
        acodec=(audio.get("codec_name") or "unknown") if audio else None,
        audio_rate=_positive_int(audio.get("sample_rate")) if audio else None,
        audio_channels=_positive_int(audio.get("channels")) if audio else None,
        bitrate=_positive_int(fmt.get("bit_rate")),
        format_name=fmt.get("format_name"),
    )
