"""ffmpeg 子行程執行、``-progress`` 解析與取消（T12 擁有）。

``CancelToken`` 定義在 ``smartcut.core.progress``，這裡再匯出。
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback

__all__ = ["Cancelled", "CancelToken", "FFmpegError", "RunResult", "run_ffmpeg"]

CANCEL_POLL_S = 0.2
TERMINATE_GRACE_S = 3.0
STDERR_TAIL_LINES = 50

_CHUNK_BYTES = 64 * 1024
_MAX_LINE_BYTES = 8 * 1024


class FFmpegError(RuntimeError):
    """ffmpeg 以非 0 結束。``result`` 帶有 stderr 尾端。"""

    def __init__(self, message: str, result: "RunResult") -> None:
        super().__init__(message)
        self.result = result


@dataclass(frozen=True, slots=True)
class RunResult:
    """一次 ffmpeg 執行的結果。成功的定義是 ``returncode == 0`` 而且沒有被取消。

    ``cancelled=True`` 的結果只會掛在 ``Cancelled`` 例外的 ``result`` 屬性上。**取消（或失敗）時，
    輸出檔必須由呼叫端刪除**：ffmpeg 收到 SIGTERM 會寫出一個看起來完整、其實被截短的檔案
    （SIGKILL 則留下壞檔），runner 不知道哪些參數是輸出路徑，不會代為刪除。
    """

    returncode: int
    stderr_tail: str  # 最後 STDERR_TAIL_LINES 行
    elapsed_s: float
    cancelled: bool = False


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """SIGTERM，``TERMINATE_GRACE_S`` 秒後仍未結束就 SIGKILL。"""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(TERMINATE_GRACE_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _execute(
    cmd: Sequence[str],
    *,
    on_stdout: Callable[[bytes], None],
    on_stderr_line: Callable[[str], None] | None = None,
    cancel: CancelToken | None = None,
) -> RunResult:
    """執行一個子行程並串流 stdout／stderr（``audio_scan`` 也用這個，因為它的 stdout 是 PCM）。

    ``on_stdout`` 在呼叫端執行緒執行；``on_stderr_line`` 在讀 stderr 的執行緒執行。
    取消由另一條監看執行緒處理，所以 ffmpeg 暫時沒有任何輸出、或回呼卡住時也能取消。
    取消時丟 ``Cancelled``（``result`` 屬性是 ``RunResult``）；任何例外離開前子行程一定已經結束。
    """
    if cancel is not None:
        cancel.raise_if_cancelled()
    started = time.monotonic()
    proc = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None and proc.stderr is not None
    tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    stderr_errors: list[BaseException] = []
    finished = threading.Event()

    def read_stderr() -> None:
        pending = b""
        try:
            while chunk := proc.stderr.read1(_CHUNK_BYTES):
                *lines, pending = (pending + chunk).replace(b"\r", b"\n").split(b"\n")
                pending = pending[-_MAX_LINE_BYTES:]
                for raw in lines:
                    handle_line(raw)
            handle_line(pending)
        except BaseException as exc:  # 轉交給呼叫端執行緒
            stderr_errors.append(exc)
            while proc.stderr.read1(_CHUNK_BYTES):  # 排空，避免 ffmpeg 卡在寫 stderr
                pass

    def handle_line(raw: bytes) -> None:
        if not raw:
            return
        line = raw[:_MAX_LINE_BYTES].decode("utf-8", errors="replace")
        tail.append(line)
        if on_stderr_line is not None:
            on_stderr_line(line)

    def watch_cancel(token: CancelToken) -> None:
        while not finished.is_set() and proc.poll() is None:
            if token.wait(CANCEL_POLL_S):
                _stop(proc)
                return

    stderr_thread = threading.Thread(target=read_stderr, name="ffmpeg-stderr", daemon=True)
    stderr_thread.start()
    watcher = None
    if cancel is not None:
        watcher = threading.Thread(target=watch_cancel, args=(cancel,), name="ffmpeg-cancel", daemon=True)
        watcher.start()
    try:
        while chunk := proc.stdout.read1(_CHUNK_BYTES):
            on_stdout(chunk)
        proc.wait()
    finally:
        _stop(proc)  # 回呼丟例外或 KeyboardInterrupt 時不留下子行程
        finished.set()
        stderr_thread.join(TERMINATE_GRACE_S)
        proc.stdout.close()
        if not stderr_thread.is_alive():
            proc.stderr.close()

    cancelled = cancel is not None and cancel.is_cancelled
    result = RunResult(
        returncode=proc.returncode,
        stderr_tail="\n".join(list(tail)),
        elapsed_s=time.monotonic() - started,
        cancelled=cancelled,
    )
    if cancelled:
        exc = Cancelled()
        exc.result = result  # type: ignore[attr-defined]
        raise exc
    if stderr_errors:
        raise stderr_errors[0]
    return result


def _failure_message(result: RunResult) -> str:
    detail = "\n".join(result.stderr_tail.splitlines()[-5:])
    return f"ffmpeg 執行失敗（結束碼 {result.returncode}）：\n{detail}"


def _to_int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _to_speed(value: str) -> float | None:
    """``"10.3x"``、``"1.2e+03x"`` → float；``N/A`` 或 0 → None。"""
    try:
        speed = float(value.strip().removesuffix("x"))
    except ValueError:
        return None
    return speed if speed > 0 else None


class _ProgressParser:
    """解析 ``-progress`` 的 ``key=value`` 區塊；每遇到 ``progress=`` 就回報一次。"""

    def __init__(self, total_ms: int | None, on_progress: ProgressCallback) -> None:
        self.total_ms = total_ms if total_ms and total_ms > 0 else None
        self.on_progress = on_progress
        self.out_time_ms = 0
        self.speed: float | None = None
        self._pending = b""

    def feed(self, chunk: bytes) -> None:
        *lines, self._pending = (self._pending + chunk).split(b"\n")
        for raw in lines:
            key, sep, value = raw.decode("ascii", errors="replace").strip().partition("=")
            if not sep:
                continue
            if key == "out_time_us":  # out_time_ms 其實也是微秒（ffmpeg 的命名錯誤），不用
                us = _to_int(value)
                if us is not None:  # N/A 沿用上一個值；開頭可能是負數
                    self.out_time_ms = max(0, us // 1000)
            elif key == "speed":
                self.speed = _to_speed(value)
            elif key == "progress":
                self.emit()

    def emit(self, *, done: bool = False) -> None:
        fraction = 0.0
        eta = None
        if done:
            fraction, eta = 1.0, 0.0
        elif self.total_ms:
            fraction = min(1.0, self.out_time_ms / self.total_ms)
            if self.speed:
                eta = max(0, self.total_ms - self.out_time_ms) / 1000 / self.speed
        self.on_progress(
            Progress(fraction=fraction, eta_s=eta, out_time_ms=self.out_time_ms, speed=self.speed)
        )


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
      成功結束時最後再回報一次（``total_ms`` 有值時 fraction=1）。``progress=end`` 不代表成功。
    - 每 ``CANCEL_POLL_S`` 秒檢查 ``cancel``：取消時 ``terminate()``，``TERMINATE_GRACE_S`` 秒後仍未結束就 ``kill()``，
      然後丟 ``Cancelled``（例外的 ``result`` 屬性是 ``RunResult``）。**輸出檔由呼叫端刪除。**
    - stderr 只保留尾端（不整支存進記憶體）。``check=True`` 且非 0 結束時丟 ``FFmpegError``。
    - 覆寫既有輸出檔需要呼叫端自己在 ``args`` 加 ``-y``。``args`` 的輸出不可以是 ``pipe:1``。
    """
    cmd = [str(find_ffmpeg().ffmpeg), "-nostdin", "-hide_banner", "-progress", "pipe:1", "-nostats", *args]
    parser = _ProgressParser(total_ms, on_progress) if on_progress else None

    def on_stdout(chunk: bytes) -> None:
        if parser:
            parser.feed(chunk)

    result = _execute(cmd, on_stdout=on_stdout, cancel=cancel)
    if result.returncode != 0:
        if check:
            raise FFmpegError(_failure_message(result), result)
    elif parser and parser.total_ms:
        parser.emit(done=True)
    return result
