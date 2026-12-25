"""單次解碼同時算出波形峰值與靜音（T12 擁有，PLAN 3.6）。

靜音區間與峰值都在「媒體時間軸」上（pts − format.start_time，見 ``probe`` 模組說明）。
"""

from __future__ import annotations

import atexit
import math
import re
import shutil
import sys
import tempfile
import time
from array import array
from dataclasses import dataclass, field
from os import PathLike, fspath
from pathlib import Path
from typing import Any

from smartcut.core.cache import Cache, _write_atomic, params_hash
from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.models import SilenceSettings, Span
from smartcut.core.probe import _audio_stream, _duration_ms, _ffprobe_json, _format_start_s, _seconds
from smartcut.core.progress import CancelToken, Progress, ProgressCallback
from smartcut.core.runner import FFmpegError, RunResult, _execute, _failure_message

PEAK_LEVELS: tuple[int, ...] = (100, 20, 4, 1)
"""峰值解析度（每秒幾個值）。``GET /api/peaks?pps=`` 只接受這幾個值。"""

_SAMPLE_RATE = 8000
_SAMPLES_PER_PEAK = _SAMPLE_RATE // PEAK_LEVELS[0]  # 80
_CACHE_VERSION = 1
_SILENCE_CACHE_VERSION = 2
_PEAKS_META_NAME = "peaks.json"
_PROGRESS_INTERVAL_S = 0.2
_SILENCE_RE = re.compile(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)")
_SCAN_MESSAGE = "音訊掃描（波形＋靜音）"
_SILENCE_MESSAGE = "靜音偵測"


@dataclass(frozen=True, slots=True)
class PeaksFile:
    """峰值檔。每個解析度一個檔案：``files[pps]`` 是 raw Int8 陣列（值 0–127，代表 |sample| 最大值）。

    第 k 個值涵蓋 ``[k*1000/pps, (k+1)*1000/pps)`` 毫秒。長度 = ceil(duration_ms * pps / 1000)。
    沒有音軌時各檔案是空的（長度 0）。
    """

    duration_ms: int
    files: dict[int, Path] = field(default_factory=dict)

    def read(self, pps: int) -> bytes:
        """讀出某個解析度的整個陣列（2 小時、100pps 約 720KB）。不支援的 pps 丟 KeyError。"""
        return self.files[pps].read_bytes()


class _Peaks:
    """把串流進來的 s16le 單聲道 PCM 壓成 100 個／秒的峰值。"""

    def __init__(self, lead_samples: int) -> None:
        # 音訊比媒體時間軸晚開始時，前面補靜音，讓 index 對齊時間
        self.bytes_seen = 2 * lead_samples
        self.values = bytearray(lead_samples // _SAMPLES_PER_PEAK)
        self._buffer = bytearray(2 * (lead_samples % _SAMPLES_PER_PEAK))

    def feed(self, chunk: bytes) -> None:
        self.bytes_seen += len(chunk)  # chunk 不一定是偶數長度
        self._buffer += chunk
        block = 2 * _SAMPLES_PER_PEAK
        usable = len(self._buffer) - len(self._buffer) % block
        if usable:
            self._consume(self._buffer[:usable])
            del self._buffer[:usable]

    def finish(self) -> None:
        if len(self._buffer) >= 2:
            self._consume(self._buffer[: len(self._buffer) // 2 * 2])
        self._buffer.clear()

    @property
    def done_ms(self) -> int:
        return self.bytes_seen * 1000 // (2 * _SAMPLE_RATE)

    def _consume(self, data: bytearray) -> None:
        pcm = array("h", bytes(data))
        if sys.byteorder == "big":
            pcm.byteswap()
        view = memoryview(pcm)
        append = self.values.append
        for i in range(0, len(pcm), _SAMPLES_PER_PEAK):
            block = view[i : i + _SAMPLES_PER_PEAK]
            peak = max(max(block), -min(block)) >> 8
            append(peak if peak < 127 else 127)  # -32768 >> 8 = 128


class _SilenceCollector:
    """解析 silencedetect 寫在 stderr 的 ``silence_start``／``silence_end``（需搭配 ``-copyts``）。"""

    def __init__(self) -> None:
        self.pairs: list[list[float | None]] = []

    def feed(self, line: str) -> None:
        if "[silencedetect" not in line and "[Parsed_silencedetect" not in line:
            return
        for kind, value in _SILENCE_RE.findall(line):
            if kind == "start":
                self.pairs.append([float(value), None])
            elif self.pairs and self.pairs[-1][1] is None:
                self.pairs[-1][1] = float(value)

    def spans(self, origin_s: float, duration_ms: int) -> list[Span]:
        def to_ms(seconds: float) -> int:
            return min(duration_ms, max(0, round((seconds - origin_s) * 1000)))

        spans = []
        for start, end in self.pairs:
            span_start = to_ms(start)
            span_end = duration_ms if end is None else to_ms(end)  # 靜音延續到片尾
            if span_end > span_start:
                spans.append(Span(start_ms=span_start, end_ms=span_end))
        return spans


class _Reporter:
    """依已處理的媒體秒數回報進度。"""

    def __init__(self, total_ms: int, on_progress: ProgressCallback | None, message: str) -> None:
        self.total_ms = total_ms
        self.on_progress = on_progress
        self.message = message
        self.started = time.monotonic()
        self.last = -math.inf

    def update(self, done_ms: int) -> None:
        now = time.monotonic()
        if self.on_progress is None or now - self.last < _PROGRESS_INTERVAL_S:
            return
        self.last = now
        done_ms = max(0, min(done_ms, self.total_ms))
        speed = done_ms / 1000 / (now - self.started) if now > self.started and done_ms else None
        self.on_progress(
            Progress(
                fraction=done_ms / self.total_ms if self.total_ms else 0.0,
                message=self.message,
                eta_s=(self.total_ms - done_ms) / 1000 / speed if speed else None,
                out_time_ms=done_ms,
                speed=speed,
            )
        )

    def done(self) -> None:
        if self.on_progress is not None:
            self.on_progress(
                Progress(fraction=1.0, message=self.message, eta_s=0.0, out_time_ms=self.total_ms)
            )


@dataclass(frozen=True, slots=True)
class _Source:
    path: str
    duration_ms: int
    origin_s: float  # format.start_time
    has_audio: bool
    audio_lead_s: float  # 音訊串流比 origin 晚多少秒開始


def _inspect(path: str | PathLike[str]) -> _Source:
    data = _ffprobe_json(path)
    audio = _audio_stream(data)
    origin = _format_start_s(data)
    start = _seconds(audio.get("start_time")) if audio else None
    return _Source(
        path=fspath(path),
        duration_ms=_duration_ms(data),
        origin_s=origin,
        has_audio=audio is not None,
        audio_lead_s=max(0.0, start - origin) if start is not None else 0.0,
    )


def _filter(params: SilenceSettings) -> str:
    return f"silencedetect=noise={params.noise_db}dB:d={params.min_dur_ms / 1000}"


def _command(source: _Source, audio_filter: str, output: list[str]) -> list[str]:
    # -copyts：silencedetect 回報檔案原本的時間戳，再自己扣掉 origin
    return [
        str(find_ffmpeg().ffmpeg), "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
        "-copyts", "-i", source.path, "-map", "0:a:0", "-vn", "-af", audio_filter, *output,
    ]  # fmt: skip


def _require_success(result: RunResult) -> None:
    if result.returncode != 0:
        raise FFmpegError(_failure_message(result), result)


def _silence_name(params: SilenceSettings) -> str:
    # keep_ms 不影響原始靜音區間，不放進雜湊
    key = {"version": _SILENCE_CACHE_VERSION, "noise_db": params.noise_db, "min_dur_ms": params.min_dur_ms}
    return f"silence-{params_hash(key)}.json"


def _peaks_name(pps: int) -> str:
    return f"peaks-{pps}.bin"


def load_silence(cache: Cache | None, params: SilenceSettings) -> list[Span] | None:
    """只讀快取的靜音區間（原始結果，未扣 ``keep_ms``）；沒有快取時回傳 None，不解碼。"""
    return _load_silence(cache, params)


def _load_silence(cache: Cache | None, params: SilenceSettings) -> list[Span] | None:
    data: Any = cache.get_json(_silence_name(params)) if cache else None
    if data is None:
        return None
    try:
        return [Span(start_ms=start, end_ms=end) for start, end in data]
    except (TypeError, ValueError):
        return None


def _store_silence(cache: Cache | None, params: SilenceSettings, spans: list[Span]) -> None:
    if cache:
        cache.put_json(_silence_name(params), [[s.start_ms, s.end_ms] for s in spans])


def load_peaks(cache: Cache | None) -> PeaksFile | None:
    """讀取快取中的峰值，不解碼。沒有快取、還沒算完或檔案毀損時回傳 None。"""
    meta = cache.get_json(_PEAKS_META_NAME) if cache else None
    if not isinstance(meta, dict) or meta.get("version") != _CACHE_VERSION:
        return None
    try:
        files = {pps: cache.path(_peaks_name(pps)) for pps in PEAK_LEVELS}
        if any(files[pps].stat().st_size != meta["sizes"][str(pps)] for pps in PEAK_LEVELS):
            return None
        return PeaksFile(duration_ms=int(meta["duration_ms"]), files=files)
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _store_peaks(cache: Cache | None, duration_ms: int, base: bytes) -> PeaksFile:
    """由 100pps 的陣列降採樣出其他解析度並寫檔。``cache`` 為 None 時寫到行程結束就刪除的暫存資料夾。"""
    if cache is None:
        directory = Path(tempfile.mkdtemp(prefix="smartcut-peaks-"))
        atexit.register(shutil.rmtree, directory, ignore_errors=True)
        target = Cache(directory)
    else:
        target = cache
        target.path(_PEAKS_META_NAME).unlink(missing_ok=True)  # 寫到一半中斷時不能被當成完整

    files: dict[int, Path] = {}
    sizes: dict[str, int] = {}
    for pps in PEAK_LEVELS:
        factor = PEAK_LEVELS[0] // pps
        data = base if factor == 1 else bytes(max(base[i : i + factor]) for i in range(0, len(base), factor))
        files[pps] = target.path(_peaks_name(pps))
        _write_atomic(files[pps], data)
        sizes[str(pps)] = len(data)
    target.put_json(_PEAKS_META_NAME, {"version": _CACHE_VERSION, "duration_ms": duration_ms, "sizes": sizes})
    return PeaksFile(duration_ms=duration_ms, files=files)


def scan_audio(
    path: str | PathLike[str],
    silence_params: SilenceSettings,
    cache: Cache | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> tuple[PeaksFile, list[Span]]:
    """一次解碼完成峰值與 silencedetect。

    ``-copyts … -map 0:a:0 -vn -af "silencedetect=noise={noise_db}dB:d={min_dur},aresample=8000:async=1"
    -ac 1 -f s16le pipe:1``：stdout 以 64KB 為單位串流，每 80 個樣本取 |max| 存成 Int8；stderr 解析
    ``silence_start``／``silence_end``。``-ac 1`` 混成單聲道（只有右聲道有聲音也看得到波形）；
    silencedetect 在混音之前，要所有聲道都安靜才算靜音。回傳的是**原始靜音區間**（還沒扣 keep_ms），
    轉成 Removal 由 cutlist 負責。峰值與靜音分別快取（改靜音參數只重跑 silencedetect）。
    沒有音軌時回傳空峰值與空清單。取消時丟 ``Cancelled``，不寫快取。
    """
    if cancel is not None:
        cancel.raise_if_cancelled()
    peaks = load_peaks(cache)
    if peaks is not None:
        return peaks, detect_silence(path, silence_params, cache, on_progress, cancel)

    source = _inspect(path)
    reporter = _Reporter(source.duration_ms, on_progress, _SCAN_MESSAGE)
    if not source.has_audio:
        _store_silence(cache, silence_params, [])
        reporter.done()
        return _store_peaks(cache, source.duration_ms, b""), []

    collector = _SilenceCollector()
    builder = _Peaks(round(source.audio_lead_s * _SAMPLE_RATE))

    def on_stdout(chunk: bytes) -> None:
        builder.feed(chunk)
        reporter.update(builder.done_ms)

    # async=1：來源時間戳有斷層時補靜音／裁掉，波形不會越到後面偏越多
    audio_filter = f"{_filter(silence_params)},aresample={_SAMPLE_RATE}:async=1"
    cmd = _command(source, audio_filter, ["-ac", "1", "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"])
    _require_success(_execute(cmd, on_stdout=on_stdout, on_stderr_line=collector.feed, cancel=cancel))
    builder.finish()

    # 長度固定成 ceil(duration_ms * 100 / 1000)：音軌比影片短就補 0、長就截掉
    length = (source.duration_ms * PEAK_LEVELS[0] + 999) // 1000
    base = bytes(builder.values[:length]).ljust(length, b"\0")
    silences = collector.spans(source.origin_s, source.duration_ms)
    peaks = _store_peaks(cache, source.duration_ms, base)
    _store_silence(cache, silence_params, silences)
    reporter.done()
    return peaks, silences


def detect_silence(
    path: str | PathLike[str],
    params: SilenceSettings,
    cache: Cache | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> list[Span]:
    """只重跑 silencedetect（``-f null -``），用於只改靜音參數時。結果存成 ``silence-<參數雜湊>.json``。"""
    if cancel is not None:
        cancel.raise_if_cancelled()
    cached = _load_silence(cache, params)
    if cached is not None:
        _Reporter(0, on_progress, _SILENCE_MESSAGE).done()
        return cached

    source = _inspect(path)
    reporter = _Reporter(source.duration_ms, on_progress, _SILENCE_MESSAGE)
    if not source.has_audio:
        silences: list[Span] = []
    else:
        collector = _SilenceCollector()
        pending = b""

        def on_stdout(chunk: bytes) -> None:
            nonlocal pending
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                key, _, value = line.strip().partition(b"=")
                if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                    reporter.update(round(int(value) / 1000 - source.origin_s * 1000))

        cmd = _command(source, _filter(params), ["-f", "null", "-progress", "pipe:1", "-"])
        _require_success(_execute(cmd, on_stdout=on_stdout, on_stderr_line=collector.feed, cancel=cancel))
        silences = collector.spans(source.origin_s, source.duration_ms)
    _store_silence(cache, params, silences)
    reporter.done()
    return silences
