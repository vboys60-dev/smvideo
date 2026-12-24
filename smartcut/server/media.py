"""影片 HTTP Range 串流與預覽代理檔（T24 擁有，PLAN 3.12）。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

CHUNK_BYTES = 1024 * 1024


def range_response(request: "Request", path: Path, media_type: str = "video/mp4") -> "Response":
    """依 ``Range: bytes=a-b`` 回 206＋``Content-Range``＋``Accept-Ranges: bytes``，以 1MB 為單位串流；
    沒有 Range 回 200；超出範圍回 416。"""
    raise NotImplementedError("T24: range_response")


def preview_path(video_path: Path) -> Path:
    """瀏覽器可直接播放時回傳原檔；mkv 等容器則回傳（必要時產生）快取中的 ``-c copy`` remux mp4 代理檔。"""
    raise NotImplementedError("T24: preview_path")
