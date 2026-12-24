"""單次解碼同時算出波形峰值與靜音（T12 擁有，PLAN 3.6）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path

from smartcut.core.cache import Cache
from smartcut.core.models import SilenceSettings, Span
from smartcut.core.progress import CancelToken, ProgressCallback

PEAK_LEVELS: tuple[int, ...] = (100, 20, 4, 1)
"""峰值解析度（每秒幾個值）。``GET /api/peaks?pps=`` 只接受這幾個值。"""


@dataclass(frozen=True, slots=True)
class PeaksFile:
    """峰值檔。每個解析度一個檔案：``files[pps]`` 是 raw Int8 陣列（值 0–127，代表 |sample| 最大值）。

    第 k 個值涵蓋 ``[k*1000/pps, (k+1)*1000/pps)`` 毫秒。長度 = ceil(duration_ms * pps / 1000)。
    """

    duration_ms: int
    files: dict[int, Path] = field(default_factory=dict)

    def read(self, pps: int) -> bytes:
        """讀出某個解析度的整個陣列（2 小時、100pps 約 720KB）。不支援的 pps 丟 KeyError。"""
        raise NotImplementedError("T12: PeaksFile.read")


def scan_audio(
    path: str | PathLike[str],
    silence_params: SilenceSettings,
    cache: Cache | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> tuple[PeaksFile, list[Span]]:
    """一次解碼完成峰值與 silencedetect。

    ``-map 0:a:0 -vn -af "silencedetect=noise={noise_db}dB:d={min_dur},aresample=8000,pan=mono|c0=c0"
    -f s16le pipe:1``：stdout 以 64KB 為單位串流，每 80 個樣本取 |max| 存成 Int8；stderr 解析
    ``silence_start``／``silence_end``。回傳的是**原始靜音區間**（還沒扣 keep_ms），轉成 Removal 由 cutlist 負責。
    結果依參數雜湊快取。沒有音軌時回傳空峰值與空清單。
    """
    raise NotImplementedError("T12: scan_audio")


def detect_silence(
    path: str | PathLike[str],
    params: SilenceSettings,
    cache: Cache | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> list[Span]:
    """只重跑 silencedetect（``-f null -``），用於只改靜音參數時。結果存成 ``silence-<參數雜湊>.json``。"""
    raise NotImplementedError("T12: detect_silence")
