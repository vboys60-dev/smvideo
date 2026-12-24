"""ffmpeg 子行程執行、``-progress`` 解析與取消（T12 擁有）。

``CancelToken`` 定義在 ``smartcut.core.progress``，這裡再匯出。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from smartcut.core.progress import Cancelled, CancelToken, ProgressCallback

__all__ = ["Cancelled", "CancelToken", "FFmpegError", "RunResult", "run_ffmpeg"]

CANCEL_POLL_S = 0.2
TERMINATE_GRACE_S = 3.0
STDERR_TAIL_LINES = 50


class FFmpegError(RuntimeError):
    """ffmpeg 以非 0 結束。``result`` 帶有 stderr 尾端。"""

    def __init__(self, message: str, result: "RunResult") -> None:
        super().__init__(message)
        self.result = result


@dataclass(frozen=True, slots=True)
class RunResult:
    returncode: int
    stderr_tail: str  # 最後 STDERR_TAIL_LINES 行
    elapsed_s: float
    cancelled: bool = False


def run_ffmpeg(
    args: Sequence[str],
    total_ms: int | None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
    *,
    check: bool = True,
) -> RunResult:
    """執行 ffmpeg（``args`` 不含執行檔本身；會自動補上 ``-nostdin -hide_banner -progress pipe:1 -nostats``）。

    - 解析 stdout 的 ``out_time_us``／``speed``，以 ``total_ms`` 換算 ``Progress.fraction``，並填入
      ``out_time_ms``、``speed``、``eta_s``。``total_ms`` 為 None 時 fraction 固定 0。
    - 每 ``CANCEL_POLL_S`` 秒檢查 ``cancel``：取消時 ``terminate()``，``TERMINATE_GRACE_S`` 秒後仍未結束就 ``kill()``，
      然後丟 ``Cancelled``。
    - stderr 只保留尾端（不整支存進記憶體）。``check=True`` 且非 0 結束時丟 ``FFmpegError``。
    """
    raise NotImplementedError("T12: run_ffmpeg")
