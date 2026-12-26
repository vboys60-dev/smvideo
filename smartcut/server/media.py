"""影片 HTTP Range 串流與預覽代理檔（T24 擁有，PLAN 3.12）。"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.responses import Response, StreamingResponse

from smartcut.core.cache import cache_for
from smartcut.core.probe import probe
from smartcut.core.runner import FFmpegError, run_ffmpeg

if TYPE_CHECKING:
    from starlette.requests import Request

CHUNK_BYTES = 1024 * 1024

BROWSER_SUFFIXES = frozenset({".mp4", ".m4v", ".mov", ".webm"})
"""瀏覽器可直接播放的容器；其他（mkv、ts、avi…）改用 remux 代理檔。"""

PREVIEW_NAME = "preview-2.mp4"
"""換名讓舊版沒有 ``hvc1`` 標籤的 ``preview.mp4`` 失效。"""

_RANGE = re.compile(r"^\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*$", re.IGNORECASE)
_preview_lock = threading.Lock()


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """回傳 ``(start, end)``（含端點）；None 表示沒有或看不懂（回整個檔案）；False 表示超出範圍。"""
    match = _RANGE.match(header or "")
    if match is None:
        return None
    first, last = match.groups()
    if not first:
        if not last:
            return None
        length = int(last)
        return (max(0, size - length), size - 1) if length and size else False
    start = int(first)
    end = int(last) if last else size - 1
    if last and end < start:
        return None
    if start >= size:
        return False
    return start, min(end, size - 1)


def _read(path: Path, start: int, length: int) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        fh.seek(start)
        while length > 0:
            chunk = fh.read(min(CHUNK_BYTES, length))
            if not chunk:
                break
            length -= len(chunk)
            yield chunk


def range_response(request: "Request", path: Path, media_type: str = "video/mp4") -> "Response":
    """依 ``Range: bytes=a-b`` 回 206＋``Content-Range``＋``Accept-Ranges: bytes``，以 1MB 為單位串流；
    沒有 Range 回 200；超出範圍回 416。"""
    size = os.stat(path).st_size
    span = _parse_range(request.headers.get("range"), size)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-cache"}
    if span is False:
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    start, end = span if span is not None else (0, size - 1)
    length = max(0, end - start + 1)
    headers["Content-Length"] = str(length)
    if span is not None:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        _read(path, start, length),
        status_code=206 if span is not None else 200,
        headers=headers,
        media_type=media_type,
    )


def preview_path(video_path: Path) -> Path:
    """瀏覽器可直接播放時回傳原檔；mkv 等容器則回傳（必要時產生）快取中的 ``-c copy`` remux mp4 代理檔。"""
    video_path = Path(video_path)
    if video_path.suffix.lower() in BROWSER_SUFFIXES:
        return video_path
    cache = cache_for(video_path)
    target = cache.path(PREVIEW_NAME)
    with _preview_lock:
        if target.is_file() and target.stat().st_size > 0:
            return target
        # HEVC 要標 hvc1，Safari／QuickTime 才能播放
        tag = ["-tag:v", "hvc1"] if probe(video_path).vcodec == "hevc" else []
        partial = cache.path(f".preview-{os.getpid()}.part.mp4")
        try:
            _remux(video_path, partial, ["-c", "copy", *tag])
        except FFmpegError:  # 聲音格式放不進 mp4（例如 PCM）時，只把聲音轉成 AAC
            try:
                _remux(video_path, partial, ["-c:v", "copy", "-c:a", "aac", *tag])
            except BaseException:
                partial.unlink(missing_ok=True)
                raise
        os.replace(partial, target)
        cache.path("preview.mp4").unlink(missing_ok=True)
    return target


def _remux(source: Path, target: Path, codec_args: list[str]) -> None:
    run_ffmpeg(
        ["-y", "-i", str(source), "-map", "0:V:0", "-map", "0:a:0?", *codec_args,
         "-movflags", "+faststart", "-f", "mp4", str(target)],
        None,
    )  # fmt: skip
