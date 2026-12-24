"""進度回報與取消（T00 實作；所有長時間工作共用）。

- ``CancelToken``：跨執行緒的取消旗標。runner 每 200ms 檢查一次（PLAN 3.10）。
- ``Progress``／``ProgressCallback``：進度事件。``fraction`` 介於 0–1。
- ``scaled()``：把子步驟的 0–1 進度映射到整體進度的一段（例如分析工作的權重，PLAN 3.13）。

``runner.py`` 會再匯出 ``CancelToken``，兩邊是同一個類別。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Callable

__all__ = ["Cancelled", "CancelToken", "Progress", "ProgressCallback", "noop_progress", "scaled"]


class Cancelled(Exception):
    """工作被使用者取消。長時間函式在偵測到取消時丟出此例外。"""


class CancelToken:
    """執行緒安全的取消旗標。"""

    __slots__ = ("_event",)

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled()

    def wait(self, timeout: float | None = None) -> bool:
        """等待最多 ``timeout`` 秒；期間被取消就回傳 True。"""
        return self._event.wait(timeout)

    def __repr__(self) -> str:  # pragma: no cover - 除錯用
        return f"CancelToken(cancelled={self.is_cancelled})"


@dataclass(frozen=True, slots=True)
class Progress:
    """一次進度事件。

    - ``fraction``：0–1，整體（或該 ``key`` 的）完成比例。
    - ``message``：繁體中文的步驟說明，例如「音訊掃描（波形＋靜音）」。
    - ``eta_s``：預估剩餘秒數，未知時為 None。
    - ``key``：多支輸出時是 RenderSpec.key；單一工作為 None。
    - ``out_time_ms``／``speed``：ffmpeg ``-progress`` 的 out_time 與 speed（runner 填入）。
    """

    fraction: float
    message: str = ""
    eta_s: float | None = None
    key: str | None = None
    out_time_ms: int | None = None
    speed: float | None = None


ProgressCallback = Callable[[Progress], None]


def noop_progress(_: Progress) -> None:
    """不做任何事的進度回呼（預設值）。"""


def scaled(cb: ProgressCallback | None, start: float, end: float, message: str | None = None) -> ProgressCallback:
    """回傳新的回呼：子步驟的 ``fraction``（0–1）會映射到 ``[start, end]`` 再交給 ``cb``。

    ``message`` 有值時取代子步驟的訊息。超出 0–1 的值會被夾住。
    """
    if not 0.0 <= start <= end <= 1.0:
        raise ValueError(f"需要 0 <= start <= end <= 1：{start}, {end}")
    target = cb or noop_progress

    def _inner(p: Progress) -> None:
        f = min(1.0, max(0.0, p.fraction))
        target(replace(p, fraction=start + (end - start) * f, message=message if message is not None else p.message))

    return _inner
