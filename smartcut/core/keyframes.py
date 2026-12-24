"""關鍵影格掃描（T12 擁有，PLAN 3.7）。"""

from __future__ import annotations

from collections.abc import Sequence
from os import PathLike

from smartcut.core.cache import Cache


def list_keyframes(path: str | PathLike[str], cache: Cache | None = None) -> list[int]:
    """回傳視訊關鍵影格的 pts（毫秒，遞增）。

    ``ffprobe -v error -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0``，篩選 flags 含 ``K``。
    只讀封包、不解碼。``cache`` 有值時存成 ``keyframes.json``。
    """
    raise NotImplementedError("T12: list_keyframes")


def gop_stats(keyframes_ms: Sequence[int]) -> tuple[int, int]:
    """回傳 ``(gop_max_ms, gop_median_ms)``。少於 2 個關鍵影格時回傳 ``(0, 0)``。"""
    raise NotImplementedError("T12: gop_stats")
