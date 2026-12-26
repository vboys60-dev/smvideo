"""渲染器：執行 RenderSpec（T23 擁有，PLAN 3.10；指令細節以 docs/spike-ffmpeg.md 為準）。

流程（``render``）：

1. 讀來源資訊（自己跑一次 ffprobe：容器、編碼、B-frame、位元率）。seek 不精確的容器（mpegts 等，
   ``REMUX_FORMATS``）先無損轉成 ``work_dir/source.mp4``，關鍵影格重新掃描後平移回來源時間軸。
2. 逐段切片段到 ``work_dir``：
   - copy（spike 10.1）：``-ss {kf+0.001} -i SRC -t … -c copy -avoid_negative_ts make_zero -use_editlist 0``；
     來源音訊放不進 mp4（PCM 等）時音訊轉 AAC。mp4／mov 以外的容器（mkv…）有 B-frame 時，ffmpeg
     會把輸入端 seek 的目標往前移 3/23 秒（``fftools`` 的 dts 啟發式，``AVFMT_SEEK_TO_PTS`` 以外的格式都會），
     所以 ``-ss`` 要再加 ``DTS_HEURISTIC_S``，否則會切到前一個關鍵影格。``-t`` 從 ``-ss`` 算，所以是 ``b − ss``。
     切完若實測長度比 ``b − kf`` 長很多（seek 仍落到更早的關鍵影格），依實測長度找出實際起點並警告。
   - 重新編碼（spike 10.2）：切點先對齊來源影格（``keyframes.list_frame_times_us``），每段各自編碼。
3. 每段切完立刻 ffprobe：``D``＝format.duration、``v_start``＝視訊串流 start_time。
4. 串接（spike 10.3，copy 與重新編碼共用；只有一段時也用同一個指令 remux，結果才一致）。
5. 依實測值建立 MeasuredPiece（spike 10.4），依剪輯清單的段落邊界細分 labels，
   重新計時逐字字幕、產生標題字幕、寫外掛 SRT（與選用的 ASS）。輸出影片只含影音，不封裝字軌。
6. 驗證（spike 10.5）：copy 和各段實測長度總和比（±2 秒）；重新編碼比視訊影格數（±1 格）。
7. 所有產物先寫在 ``work_dir``，全部成功才搬到輸出資料夾；取消或失敗時刪除 ``work_dir``，不留下未完成的檔案。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path
from typing import Any

from smartcut.core import keyframes as kf_mod
from smartcut.core.cache import Cache, cache_for, params_hash
from smartcut.core.ffbin import FFBins, videotoolbox_works
from smartcut.core.models import (
    Cue,
    EncodeMode,
    EncodeSettings,
    EnvReport,
    FileKind,
    Flag,
    MeasuredPiece,
    OutputFile,
    Piece,
    PieceLabels,
    Product,
    Project,
    RenderResult,
    RenderSpec,
    RenderStatus,
    Segment,
    TitleTrackSettings,
    VideoEncoder,
)
from smartcut.core.naming import ASS_SUFFIX, SPEECH_SRT_SUFFIX, TITLE_SRT_SUFFIX
from smartcut.core.plan import highlight_labels
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback
from smartcut.core.retime import retime_cues
from smartcut.core.runner import FFmpegError, run_ffmpeg
from smartcut.core.srt import write_srt
from smartcut.core.subwriters import write_ass
from smartcut.core.timecode import now_iso
from smartcut.core.titles import build_title_cues

__all__ = [
    "EncoderChoice",
    "RenderContext",
    "benchmark_speed",
    "estimate_render_seconds",
    "render",
    "select_encoder",
]

# --- 實測常數（docs/spike-ffmpeg.md） ---------------------------------------------------------

SEEK_EPS_S = 0.001
"""copy 片段的 ``-ss`` 比關鍵影格晚 1ms，任何影格率都不會因捨入退到前一個關鍵影格（spike (a) 觀察 1）。"""

DTS_HEURISTIC_S = 3 / 23
"""ffmpeg 對沒有 ``AVFMT_SEEK_TO_PTS`` 的容器（mkv、ts、avi…）且有 B-frame 時，把 seek 目標減掉 3/23 秒。"""

REENCODE_SEEK_BACK_S = 0.0005
"""重新編碼的 ``-ss`` 比對齊後的影格早 0.5ms（spike 10.2）。"""

REENCODE_PREROLL_FRAMES = 16
"""重新編碼：輸入端 seek 提早幾格，多出的部分由輸出端 ``-ss`` 精確裁掉。

mov demuxer 依 DTS 選關鍵影格。起點落在 open-GOP 關鍵影格的先行影格（RASL／open-GOP B-frame）時，
會直接從那個關鍵影格開始解碼，起點到關鍵影格之間的畫面就遺失。x264／x265 連續 B-frame 上限是 16。"""

SEEK_TO_PTS_FORMATS = frozenset({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"})
"""ffprobe ``format_name`` 中屬於 mov demuxer（有 ``AVFMT_SEEK_TO_PTS``）的名稱。"""

REMUX_FORMATS = frozenset({"mpegts", "mpeg", "mpegvideo", "h264", "hevc"})
"""seek 不精確的容器。實測 mpegts：輸入端 seek 後，第一個關鍵影格之後約 2 秒的影格會遺失（copy 與重新編碼都是），
所以先把來源無損轉成 mp4（``work_dir/source.mp4``）再切。"""

MP4_COPY_VIDEO = frozenset({"h264", "hevc", "mpeg4", "av1", "vp9"})
MP4_COPY_AUDIO = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})

COPY_TOLERANCE_MS = 2000
"""copy：輸出長度和各段實測長度總和的容許誤差（PLAN 3.10）。"""

REENCODE_FRAME_TOLERANCE = 1
"""重新編碼：輸出視訊影格數和對齊後影格數總和的容許誤差。"""

SEEK_SLIP_MS = 500
LEAD_AUDIO_HALF_PACKET_US = 10_700
"""copy 片段實測長度比 ``b − kf`` 多出超過這個值，視為 seek 落到更早的關鍵影格。"""

EDGE_SLIVER_MS = 2500
"""Piece 頭尾落在其他段落、短於這個長度的部分，labels 併入相鄰部分（關鍵影格間距 2 秒的 lead-in 也算在內）。"""

COPY_TAIL_MS = 100
"""copy 片段尾端通常多出的長度（B-frame 重排多 2～3 格，spike (a) 觀察 5），用來校正 seek 落點。"""

VT_QUALITY = 65
VT_MIN_BITRATE = 4_000_000
X264_PRESET = "veryfast"
X264_CRF = 20
AUDIO_BITRATE = "192k"

# 時間預估的經驗值（本容器 4 vCPU；Mac 由 T50 校正）
PREPARE_WEIGHT = 0.1  # 來源要先轉成 mp4 時，轉換占整體進度的比例
COPY_PIECE_OVERHEAD_S = 0.15
COPY_SPEED = 600.0  # 串流複製：媒體秒數／實際秒數
AUDIO_TRANSCODE_SPEED = 40.0  # copy 模式但音訊要轉 AAC（PCM 來源）
REENCODE_PIECE_OVERHEAD_S = 0.5
VT_DEFAULT_SPEED = 8.0
X264_1080P_SPEED = 3.5
BENCHMARK_SECONDS = 10.0
CONCAT_END = 0.98  # 串接結束時的整體進度；剩下的是字幕與驗證
WORK_DIRNAME = ".work"


# --- 公開型別 ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EncoderChoice:
    """``name`` 是 ``h264_videotoolbox`` 或 ``libx264``；``args`` 是視訊編碼參數（不含輸入輸出）。"""

    name: str
    args: tuple[str, ...] = ()
    fallback: "EncoderChoice | None" = None


@dataclass(slots=True)
class RenderContext:
    project: Project
    cues: Sequence[Cue]  # 原始 SRT cue（尚未套用錯字修正）
    bins: FFBins
    output_dir: Path
    work_dir: Path  # <output_dir>/.work/<key>/，完成或取消後刪除
    encoder: EncoderChoice | None = None
    benchmark_speed: float | None = None  # 重新編碼的速度倍數（快取的基準測試結果）
    extra: dict[str, object] = field(default_factory=dict)
    # extra 可選的 key（T30 可以用來避免重複掃描）：
    #   "keyframes_ms": list[int]、"frame_times_us": list[int]、"cache": cache.Cache、"source": 來源路徑


# --- 編碼器 -----------------------------------------------------------------------------------


def _x264(preset: str = X264_PRESET, crf: int = X264_CRF) -> EncoderChoice:
    return EncoderChoice("libx264", ("-c:v", "libx264", "-preset", preset, "-crf", str(crf)))


def _vt_bitrate(bitrate: str, fallback: EncoderChoice | None) -> EncoderChoice:
    return EncoderChoice(
        "h264_videotoolbox", ("-c:v", "h264_videotoolbox", "-b:v", bitrate, "-profile:v", "high"), fallback
    )


def select_encoder(env: EnvReport, preference: str = "auto") -> EncoderChoice:
    """``auto``：videotoolbox 試跑成功就用它（``fallback`` 設為 libx264），否則 libx264 ``-preset veryfast -crf 20``。

    videotoolbox 先用固定品質 ``-q:v 65``（Apple Silicon），失敗時改位元率模式，再失敗才用 libx264
    （spike (d)）。``preference="h264_videotoolbox"`` 但試跑失敗時同樣退回 libx264。
    ``env.videotoolbox_ok`` 來自 ``ffbin.env_report()``（實際試編碼 1 秒）。
    """
    pref = str(preference)
    if pref not in {e.value for e in VideoEncoder}:
        raise ValueError(f"不支援的視訊編碼器設定：{preference!r}（可用 auto、h264_videotoolbox、libx264）")
    x264 = _x264()
    if pref == VideoEncoder.LIBX264 or not env.videotoolbox_ok:
        return x264
    bitrate_mode = _vt_bitrate("6M", x264)
    return EncoderChoice(
        "h264_videotoolbox",
        ("-c:v", "h264_videotoolbox", "-q:v", str(VT_QUALITY), "-profile:v", "high"),
        bitrate_mode,
    )


def _configure(choice: EncoderChoice, settings: EncodeSettings, source_bitrate: int | None) -> EncoderChoice:
    """把專案的編碼設定（x264 crf／preset、videotoolbox 位元率）套到 ``select_encoder`` 的結果上。"""
    fallback = _configure(choice.fallback, settings, source_bitrate) if choice.fallback else None
    if choice.name == "libx264":
        return replace(_x264(settings.x264_preset, settings.x264_crf), fallback=fallback)
    if choice.name == "h264_videotoolbox":
        explicit = settings.vt_bitrate.strip().lower() not in ("", "auto")
        if "-b:v" in choice.args:
            rate = settings.vt_bitrate.strip() if explicit else str(max(source_bitrate or 0, VT_MIN_BITRATE))
            return _vt_bitrate(rate, fallback)
        if explicit:  # 使用者指定了位元率：不用固定品質
            return _vt_bitrate(
                settings.vt_bitrate.strip(),
                fallback.fallback if fallback and fallback.name == choice.name else fallback,
            )
    return replace(choice, fallback=fallback)


def _resolve_encoder(ctx: RenderContext, source_bitrate: int | None) -> EncoderChoice:
    settings = ctx.project.settings.encode
    if ctx.encoder is not None:
        return ctx.encoder
    vt_ok = False
    if settings.video_encoder != VideoEncoder.LIBX264:
        vt_ok = videotoolbox_works(ctx.bins)
    choice = select_encoder(EnvReport(videotoolbox_ok=vt_ok), settings.video_encoder.value)
    return _configure(choice, settings, source_bitrate)


# --- ffprobe ----------------------------------------------------------------------------------


def _ffprobe(bins: FFBins, path: Path) -> dict[str, Any]:
    cmd = [str(bins.ffprobe), "-v", "error", "-show_format", "-show_streams", "-of", "json", "-i", str(path)]
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120
    )
    if proc.returncode != 0:
        raise _RenderError(f"ffprobe 無法讀取 {path.name}：{proc.stderr.strip()[-300:]}")
    return json.loads(proc.stdout)


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _streams(data: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == kind]
    if kind == "video":
        streams = [s for s in streams if not s.get("disposition", {}).get("attached_pic")]
    return streams


@dataclass(frozen=True, slots=True)
class _Source:
    path: Path
    format_names: frozenset[str]
    vcodec: str
    acodec: str | None
    has_b_frames: bool
    video_bitrate: int | None
    width: int
    height: int
    frame_us: int  # 一格的長度（微秒），用於最後一格之後的終點
    vfr: bool = False
    duration_us: int = 0

    @property
    def vtag(self) -> list[str]:
        """HEVC 用 hvc1 標籤，QuickTime 才能播放。"""
        return ["-tag:v", "hvc1"] if self.vcodec == "hevc" else []

    @property
    def needs_dts_heuristic(self) -> bool:
        return self.has_b_frames and not (self.format_names & SEEK_TO_PTS_FORMATS)

    @property
    def audio_copy_ok(self) -> bool:
        return self.acodec in MP4_COPY_AUDIO


def _read_source(bins: FFBins, path: Path) -> _Source:
    data = _ffprobe(bins, path)
    videos = _streams(data, "video")
    if not videos:
        raise _RenderError(f"來源影片沒有視訊串流：{path}")
    video = videos[0]
    audios = _streams(data, "audio")
    fmt = data.get("format", {})

    def rate(key: str) -> float:
        num, _, den = str(video.get(key) or "0/1").partition("/")
        return _float(num) / (_float(den, 1.0) or 1.0)

    avg, real = rate("avg_frame_rate"), rate("r_frame_rate")
    fps = avg if avg > 0 else real
    bitrate = int(_float(video.get("bit_rate"))) or int(_float(fmt.get("bit_rate"))) or None
    return _Source(
        path=path,
        format_names=frozenset(str(fmt.get("format_name", "")).split(",")),
        vcodec=str(video.get("codec_name") or "unknown"),
        acodec=str(audios[0].get("codec_name") or "unknown") if audios else None,
        has_b_frames=int(_float(video.get("has_b_frames"))) > 0,
        video_bitrate=bitrate,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        frame_us=round(1_000_000 / fps) if fps > 0 else 33_333,
        vfr=avg > 0 and real > 0 and abs(avg - real) > 0.01 * real,
        duration_us=round(_float(fmt.get("duration")) * 1e6),
    )


@dataclass(frozen=True, slots=True)
class _Measured:
    duration_us: int  # format.duration
    v_start_us: int  # 視訊串流 start_time
    v_duration_us: int
    v_frames: int | None
    n_video: int
    n_audio: int
    n_other: int


def _measure(bins: FFBins, path: Path) -> _Measured:
    data = _ffprobe(bins, path)
    videos, audios = _streams(data, "video"), _streams(data, "audio")
    others = [s for s in data.get("streams", []) if s.get("codec_type") not in ("video", "audio")]
    video = videos[0] if videos else {}
    frames = video.get("nb_frames")
    return _Measured(
        duration_us=round(_float(data.get("format", {}).get("duration")) * 1e6),
        v_start_us=round(_float(video.get("start_time")) * 1e6),
        v_duration_us=round(_float(video.get("duration")) * 1e6),
        v_frames=int(frames) if str(frames or "").isdigit() else None,
        n_video=len(videos),
        n_audio=len(audios),
        n_other=len(others),
    )


# --- 內部資料 ---------------------------------------------------------------------------------


class _RenderError(RuntimeError):
    """渲染失敗（訊息是給使用者看的繁體中文）。"""


@dataclass(slots=True)
class _Cut:
    """切好的一段。時間都是來源媒體時間軸的微秒。"""

    piece: Piece
    path: Path
    start_us: int  # s_i：實際起點（copy 是關鍵影格，重新編碼是對齊後的影格）
    trim_start_us: int  # 字幕截斷用的規劃起點（copy 是 planned_start，重新編碼是 s_i）
    end_us: int  # 規劃終點 b_i
    frames: int = 0  # 重新編碼：對齊後的影格數
    m: _Measured | None = None


def _fmt_s(seconds: float) -> str:
    return f"{max(seconds, 0.0):.6f}"


def _spec_total_ms(spec: RenderSpec) -> int:
    return sum(p.src_end_ms - p.src_start_ms for p in spec.pieces)


# --- 進度 -------------------------------------------------------------------------------------


class _Progress:
    """把各個 ffmpeg 的進度換算成整體進度；ETA 用 speed 的指數滑動平均。"""

    def __init__(self, key: str, total_ms: int, cut_weight: float, cb: ProgressCallback | None) -> None:
        self.key = key
        self.total_ms = max(total_ms, 1)
        self.cut_weight = cut_weight
        self.cb = cb
        self.done_ms = 0
        self.speed: float | None = None
        self.started = time.monotonic()
        self.last = 0.0
        self.base = 0.0  # 前置步驟（來源轉成 mp4）已占的進度

    def _emit(self, fraction: float, message: str, eta: float | None) -> None:
        # 不倒退（重新編碼退回其他編碼器時從頭再切，進度維持在原處）
        self.last = max(self.last, min(1.0, max(0.0, fraction)))
        if self.cb is not None:
            self.cb(Progress(fraction=self.last, message=message, eta_s=eta, key=self.key))

    def _eta(self, fraction: float) -> float | None:
        if fraction <= 0.01:
            return None
        elapsed = time.monotonic() - self.started
        by_elapsed = elapsed * (1 - fraction) / fraction
        if self.speed:
            remaining_ms = self.total_ms * (1 - fraction)
            return max(0.0, remaining_ms / 1000 / self.speed)
        return max(0.0, by_elapsed)

    def _update_speed(self, p: Progress) -> None:
        if p.speed:
            self.speed = p.speed if self.speed is None else 0.7 * self.speed + 0.3 * p.speed

    def piece(self, index: int, count: int, piece_ms: int, message: str) -> ProgressCallback:
        def inner(p: Progress) -> None:
            self._update_speed(p)
            done = self.done_ms + min(p.out_time_ms or 0, piece_ms)
            fraction = self.base + (self.cut_weight - self.base) * done / self.total_ms
            self._emit(fraction, f"{message}（{index + 1}／{count}）", self._eta(fraction))

        return inner

    def piece_done(self, piece_ms: int) -> None:
        self.done_ms += piece_ms

    def concat(self) -> ProgressCallback:
        def inner(p: Progress) -> None:
            fraction = self.cut_weight + (CONCAT_END - self.cut_weight) * min(1.0, (p.out_time_ms or 0) / self.total_ms)
            self._emit(fraction, "串接片段", self._eta(fraction))

        return inner

    def step(self, fraction: float, message: str) -> None:
        self._emit(fraction, message, self._eta(fraction))


# --- labels 細分 -----------------------------------------------------------------------------


def _segment_labels(seg: Segment, piece: Piece, product: Product) -> PieceLabels:
    if product == Product.AXIS_CLIPS:
        axis = piece.labels.axis_id
    elif piece.labels.axis_id and piece.labels.axis_id in seg.axis_ids:
        axis = piece.labels.axis_id
    else:
        axis = seg.axis_ids[0] if seg.axis_ids else None
    return PieceLabels(axis_id=axis, unit_id=seg.unit_id, item_id=seg.item_id)


def _label_spans(piece: Piece, project: Project, product: Product) -> list[tuple[int, int, PieceLabels, int]]:
    """片段範圍內可用來決定 labels 的來源區間（毫秒）：``(start, end, labels, 優先序)``。

    優先序 0：``Piece.origin_ids`` 指到的 Segment／Gap／HighlightCandidate（找不到的 ID 略過）；
    優先序 1：沒列在 origin_ids、但和片段重疊的其他 Segment（規劃器可能只列第一段）。
    單元短片只採用同一個單元的 Segment；精華只看候選本身。
    沒有併入任何段落的空檔不提供 labels，由前後段落補上（標題才不會在每個空檔之後重新出現）。
    """
    cutlist = project.cutlist
    segments = {s.id: s for s in cutlist.segments if Flag.ORPHAN not in s.flags} if cutlist else {}
    gaps = {g.id: g for g in cutlist.gaps} if cutlist else {}
    candidates = {c.id: c for c in project.highlights.candidates}
    spans: list[tuple[int, int, PieceLabels, int]] = []
    for oid in piece.origin_ids:
        if oid in segments:
            seg = segments[oid]
            spans.append((seg.effective.start_ms, seg.effective.end_ms, _segment_labels(seg, piece, product), 0))
        elif oid in gaps:
            gap = gaps[oid]
            neighbor = {"merge_prev": gap.prev_seg, "merge_next": gap.next_seg}.get(gap.decision.value)
            if neighbor in segments:
                spans.append(
                    (gap.span.start_ms, gap.span.end_ms, _segment_labels(segments[neighbor], piece, product), 0)
                )
        elif oid in candidates:
            cand = candidates[oid]
            eff = cand.effective
            spans.append((eff.start_ms, eff.end_ms, highlight_labels(cand, cutlist.segments if cutlist else []), 0))
    if product != Product.HIGHLIGHTS and cutlist:
        listed = set(piece.origin_ids)
        for seg in segments.values():
            eff = seg.effective
            if seg.id in listed or eff.end_ms <= piece.src_start_ms or eff.start_ms >= piece.src_end_ms:
                continue
            if product == Product.UNIT_CLIPS and piece.labels.unit_id and seg.unit_id != piece.labels.unit_id:
                continue
            spans.append((eff.start_ms, eff.end_ms, _segment_labels(seg, piece, product), 1))
    return spans


def _subdivide(
    piece: Piece, lo_ms: int, hi_ms: int, project: Project, product: Product
) -> list[tuple[int, int, PieceLabels]]:
    """把 ``[lo_ms, hi_ms)`` 依段落邊界切成 labels 不同的幾段（只分對應關係，不切影片）。

    沒有任何段落涵蓋的部分（copy 的 lead-in、段落之間的小縫）沿用前一段的 labels，開頭則沿用下一段。
    """
    if hi_ms <= lo_ms:
        return [(lo_ms, max(hi_ms, lo_ms), piece.labels)]
    spans = [(max(a, lo_ms), min(b, hi_ms), lab, rank) for a, b, lab, rank in _label_spans(piece, project, product)]
    spans = [s for s in spans if s[1] > s[0]]
    if not spans:
        return [(lo_ms, hi_ms, piece.labels)]
    points = sorted({lo_ms, hi_ms, *(s[0] for s in spans), *(s[1] for s in spans)})
    parts: list[list[Any]] = []
    for x, y in pairwise(points):
        mid = (x + y) / 2
        covering = [s for s in spans if s[0] <= mid < s[1]]
        labels = min(covering, key=lambda s: (s[3], s[1] - s[0]))[2] if covering else None
        parts.append([x, y, labels])
    for i in range(1, len(parts)):
        if parts[i][2] is None:
            parts[i][2] = parts[i - 1][2]
    for i in range(len(parts) - 2, -1, -1):
        if parts[i][2] is None:
            parts[i][2] = parts[i + 1][2]
    merged: list[list[Any]] = []
    for part in parts:
        if merged and merged[-1][2] == part[2]:
            merged[-1][1] = part[1]
        else:
            merged.append(part)
    # 片段頭尾只帶到鄰近段落一點點（copy 的 lead-in、緩衝）時併入相鄰的部分，標題才不會閃一下
    if len(merged) > 1 and merged[0][1] - merged[0][0] < EDGE_SLIVER_MS:
        merged[1][0] = merged[0][0]
        del merged[0]
    if len(merged) > 1 and merged[-1][1] - merged[-1][0] < EDGE_SLIVER_MS:
        merged[-2][1] = merged[-1][1]
        del merged[-1]
    return [(x, y, lab) for x, y, lab in merged]


def is_input_file(project: Project, target: Path) -> bool:
    """``target`` 是否就是專案的某個輸入檔（比對實際檔案，不比對路徑字串）。"""
    for source in (project.inputs.video, project.inputs.srt, project.inputs.outline):
        try:
            if os.path.samefile(source.path, target):
                return True
        except OSError:  # 其中一個不存在，不可能相撞
            continue
    return False


def _balanced_sum(terms: list[str]) -> str:
    """兩兩加括號的加總：ffmpeg 運算式一長串相加超過 98 項會解析失敗。"""
    if len(terms) == 1:
        return f"({terms[0]})"
    mid = len(terms) // 2
    return f"({_balanced_sum(terms[:mid])}+{_balanced_sum(terms[mid:])})"


# --- 渲染 -------------------------------------------------------------------------------------


class _Job:
    def __init__(
        self, spec: RenderSpec, ctx: RenderContext, on_progress: ProgressCallback | None, cancel: CancelToken | None
    ):
        self.spec = spec
        self.ctx = ctx
        self.cancel = cancel
        self.warnings: list[str] = []
        self.copy = spec.encode == EncodeMode.COPY
        self.progress = _Progress(spec.key, _spec_total_ms(spec), 0.8 if self.copy else 0.97, on_progress)
        self.work = Path(ctx.work_dir)
        self.out_dir = Path(ctx.output_dir) / spec.subdir if spec.subdir else Path(ctx.output_dir)
        self.encoder_name = "copy" if self.copy else None
        self._cache: Cache | None = None
        # 來源先轉成 mp4 時（REMUX_FORMATS）：實際切的檔案、它的時間軸和來源媒體時間軸的差（來源 = 輸入 + offset）
        self.remuxed: Path | None = None
        self.offset_us = 0

    # -- 共用 --

    def _check_cancel(self) -> None:
        if self.cancel is not None:
            self.cancel.raise_if_cancelled()

    def _source_path(self) -> Path:
        raw = self.ctx.extra.get("source") or self.ctx.project.inputs.video.path
        path = Path(str(raw))
        if not path.is_file():
            raise _RenderError(f"找不到來源影片：{path}")
        return path

    def _cache_for(self, src: Path) -> Cache | None:
        if self._cache is None:
            given = self.ctx.extra.get("cache")
            self._cache = given if isinstance(given, Cache) else cache_for(src)
        return self._cache

    def _source_keyframes(self, src: Path) -> list[int]:
        given = self.ctx.extra.get("keyframes_ms")
        if isinstance(given, list):
            return sorted(int(k) for k in given)
        return kf_mod.list_keyframes(src, self._cache_for(src))

    def _source_frame_times(self, src: Path) -> list[int]:
        given = self.ctx.extra.get("frame_times_us")
        if isinstance(given, list):
            return sorted(int(t) for t in given)
        return kf_mod.list_frame_times_us(src, self._cache_for(src))

    def _keyframes(self, src: Path) -> list[int]:
        """關鍵影格（毫秒，來源媒體時間軸）。來源轉成 mp4 時用轉換後的檔案重新掃描，再平移回來源時間軸。"""
        keys = self._source_keyframes(src)
        if self.remuxed is None:
            return keys
        local = kf_mod.list_keyframes(self.remuxed)
        if not keys or not local:
            return []
        self.offset_us = (keys[0] - local[0]) * 1000
        return [k + keys[0] - local[0] for k in local]

    def _frame_times(self, src: Path) -> list[int]:
        """所有影格的時間（微秒，來源媒體時間軸），規則同 ``_keyframes``。"""
        frames = self._source_frame_times(src)
        if self.remuxed is None:
            return frames
        local = kf_mod.list_frame_times_us(self.remuxed)
        if not frames or not local:
            return []
        self.offset_us = frames[0] - local[0]
        return [t + self.offset_us for t in local]

    def _remux(self, src: _Source) -> _Source:
        """把 seek 不精確的來源無損轉成 mp4（音訊放不進 mp4 時轉 AAC），之後都從這個檔案切。"""
        self._check_cancel()
        out = self.work / "source.mp4"
        args = ["-i", str(src.path), "-map", "0:V:0"]
        if src.acodec is not None:
            args += ["-map", "0:a:0"]
        if src.acodec is None or src.audio_copy_ok:
            args += ["-c", "copy"]
        else:
            args += ["-c:v", "copy", "-c:a", "aac", "-b:a", self._audio_bitrate(), "-ar", "48000"]
        args += [*src.vtag, "-map_metadata", "-1", "-f", "mp4", str(out)]
        message = f"轉換來源容器（{'／'.join(sorted(src.format_names & REMUX_FORMATS))} → mp4）"

        def on_progress(p: Progress) -> None:
            self.progress.step(PREPARE_WEIGHT * p.fraction, message)

        self._ffmpeg(args, round(src.duration_us / 1000) or None, on_progress)
        self.remuxed = out
        self.warnings.append(f"來源容器 seek 不精確，已先無損轉成 mp4 再切（{', '.join(sorted(src.format_names))}）。")
        return _read_source(self.ctx.bins, out)

    def _ffmpeg(self, args: list[str], total_ms: int | None, cb: ProgressCallback | None) -> None:
        run_ffmpeg(["-y", "-loglevel", "error", *args], total_ms, cb, self.cancel)

    # -- copy --

    def _cut_copy(self, origin: _Source, src: _Source) -> list[_Cut]:
        """``origin`` 是原始來源；``src`` 是實際切的檔案（通常就是來源，seek 不精確的容器是轉換後的 mp4）。"""
        if src.vcodec not in MP4_COPY_VIDEO:
            raise _RenderError(f"來源視訊編碼 {src.vcodec} 無法以 copy 模式放進 mp4，請把這個成品改成重新編碼。")
        keys = self._keyframes(origin.path)
        if not keys:
            raise _RenderError("讀不到來源影片的關鍵影格，無法使用 copy 模式。")
        if src.acodec is None or src.audio_copy_ok:
            codecs = ["-c", "copy"]
        else:
            codecs = ["-c:v", "copy", "-c:a", "aac", "-b:a", self._audio_bitrate(), "-ar", "48000"]
            self.warnings.append(f"來源音訊（{src.acodec}）無法放進 mp4，音訊已轉成 AAC，視訊仍為 copy。")
        seek_extra = DTS_HEURISTIC_S if src.needs_dts_heuristic else 0.0
        moved = 0
        cuts: list[_Cut] = []
        prev_end_us: int | None = None
        count = len(self.spec.pieces)
        for i, piece in enumerate(self.spec.pieces):
            self._check_cancel()
            at = bisect_right(keys, piece.src_start_ms) - 1
            kf = keys[at] if at >= 0 else keys[0]
            if kf != piece.src_start_ms:
                moved += 1
            if piece.src_end_ms <= kf:
                raise _RenderError(f"第 {i + 1} 段的終點（{piece.src_end_ms} ms）不在關鍵影格之後，無法切出。")
            if prev_end_us is not None and kf * 1000 < prev_end_us:
                self.warnings.append(f"第 {i + 1} 段的關鍵影格早於前一段的終點，copy 模式下這兩段會有重複的畫面。")
            ss = (kf * 1000 - self.offset_us) / 1e6 + SEEK_EPS_S + seek_extra
            t = (piece.src_end_ms * 1000 - self.offset_us) / 1e6 + SEEK_EPS_S - ss
            out = self.work / f"p{i + 1:03d}.mp4"
            args = ["-ss", _fmt_s(ss), "-i", str(src.path), "-t", _fmt_s(t), "-map", "0:V:0"]
            if src.acodec is not None:
                args += ["-map", "0:a:0"]
            args += [
                *codecs,
                *src.vtag,
                "-avoid_negative_ts",
                "make_zero",
                "-use_editlist",
                "0",
                "-map_metadata",
                "-1",
                "-f",
                "mp4",
                str(out),
            ]
            piece_ms = piece.src_end_ms - piece.src_start_ms
            self._ffmpeg(args, piece_ms, self.progress.piece(i, count, piece_ms, "切出片段"))
            self.progress.piece_done(piece_ms)
            m = _measure(self.ctx.bins, out)
            cut = _Cut(
                piece=piece,
                path=out,
                start_us=kf * 1000,
                trim_start_us=max(piece.planned_start_ms, kf) * 1000,
                end_us=piece.src_end_ms * 1000,
                m=m,
            )
            self._correct_seek_slip(cut, keys, at, i)
            cuts.append(cut)
            prev_end_us = cut.end_us
        if moved:
            self.warnings.append(f"{moved} 個片段的起點不在關鍵影格上，已改從前一個關鍵影格開始（copy 模式）。")
        return cuts

    def _correct_seek_slip(self, cut: _Cut, keys: list[int], at: int, index: int) -> None:
        """片段實測長度比預期長很多時，代表 seek 落到更早的關鍵影格：找出實際起點，字幕才會同步。"""
        assert cut.m is not None
        content_us = cut.m.duration_us - cut.m.v_start_us
        overshoot = content_us - (cut.end_us - cut.start_us)
        if overshoot <= SEEK_SLIP_MS * 1000:
            return
        candidates = keys[: max(at, 0)]
        best = min(
            candidates, key=lambda k: abs(content_us - (cut.end_us - k * 1000) - COPY_TAIL_MS * 1000), default=None
        )
        if (
            best is not None
            and abs(content_us - (cut.end_us - best * 1000) - COPY_TAIL_MS * 1000) < SEEK_SLIP_MS * 1000
        ):
            cut.start_us = best * 1000
            self.warnings.append(
                f"第 {index + 1} 段實際從 {best / 1000:.3f} 秒的關鍵影格開始（比規劃早），字幕已依實際起點重新計時。"
            )
        else:
            self.warnings.append(f"第 {index + 1} 段的實測長度比規劃長 {overshoot / 1e6:.2f} 秒，起點可能不正確。")

    # -- 重新編碼 --

    def _audio_bitrate(self) -> str:
        return self.ctx.project.settings.encode.audio_bitrate or AUDIO_BITRATE

    def _cut_reencode(self, origin: _Source, src: _Source) -> list[_Cut]:
        frames = self._frame_times(origin.path)
        if not frames:
            raise _RenderError("讀不到來源影片的影格時間，無法重新編碼。")
        choice: EncoderChoice | None = _resolve_encoder(self.ctx, src.video_bitrate)
        preference = self.ctx.project.settings.encode.video_encoder
        if preference == VideoEncoder.H264_VIDEOTOOLBOX and choice.name != "h264_videotoolbox":
            self.warnings.append("videotoolbox 硬體編碼無法使用，改用 libx264。")
        while choice is not None:
            try:
                cuts = self._encode_all(src, frames, choice)
            except FFmpegError as exc:
                if choice.fallback is None:
                    raise
                self.warnings.append(
                    f"{choice.name} 編碼失敗，改用 {choice.fallback.name}（{str(exc).splitlines()[-1][:120]}）"
                )
                for leftover in self.work.glob("p*.mp4"):
                    leftover.unlink(missing_ok=True)
                self.progress.done_ms = 0
                choice = choice.fallback
                continue
            self.encoder_name = choice.name
            return cuts
        raise AssertionError("unreachable")

    def _encode_all(self, src: _Source, frames: list[int], choice: EncoderChoice) -> list[_Cut]:
        cuts: list[_Cut] = []
        count = len(self.spec.pieces)
        audio = ["-c:a", "aac", "-b:a", self._audio_bitrate(), "-ar", "48000", "-ac", "2"] if src.acodec else []
        for i, piece in enumerate(self.spec.pieces):
            self._check_cancel()
            i0 = bisect_left(frames, piece.src_start_ms * 1000)
            i1 = bisect_left(frames, piece.src_end_ms * 1000)
            if i0 >= len(frames) or i1 <= i0:
                raise _RenderError(
                    f"第 {i + 1} 段（{piece.src_start_ms}–{piece.src_end_ms} ms）沒有任何影格，無法輸出。"
                )
            a_us = frames[i0]
            b_us = frames[i1] if i1 < len(frames) else frames[-1] + src.frame_us
            out = self.work / f"p{i + 1:03d}.mp4"
            # 兩段式 seek：輸入端提早 16 格（避開 open-GOP 先行影格遺失），輸出端再裁到 a；影片開頭不足 16 格時從 0 開始
            pre_us = frames[max(0, i0 - REENCODE_PREROLL_FRAMES)]
            seek_s, pre_s = (max(0.0, (t - self.offset_us) / 1e6 - REENCODE_SEEK_BACK_S) for t in (a_us, pre_us))
            args = [
                "-ss",
                _fmt_s(pre_s),
                "-i",
                str(src.path),
                "-ss",
                _fmt_s(seek_s - pre_s),
                "-t",
                _fmt_s((b_us - a_us) / 1e6),
                "-map",
                "0:V:0",
            ]
            if src.acodec is not None:
                args += ["-map", "0:a:0"]
            # 重新編碼的片段不加 -use_editlist 0（AAC priming 會每段累積 21ms，spike 10.2）
            # 可變影格率的來源保留原本的時間戳，影格數才會和來源一致
            args += [
                *choice.args,
                "-pix_fmt",
                "yuv420p",
                "-tag:v",
                "avc1",
                *(["-fps_mode", "passthrough"] if src.vfr else []),
            ]
            args += [*audio, "-map_metadata", "-1", "-f", "mp4", str(out)]
            piece_ms = piece.src_end_ms - piece.src_start_ms
            self._ffmpeg(args, piece_ms, self.progress.piece(i, count, piece_ms, "重新編碼片段"))
            self.progress.piece_done(piece_ms)
            cuts.append(
                _Cut(
                    piece=piece,
                    path=out,
                    start_us=a_us,
                    trim_start_us=a_us,
                    end_us=piece.src_end_ms * 1000,
                    frames=i1 - i0,
                    m=_measure(self.ctx.bins, out),
                )
            )
        return cuts

    # -- 串接 --

    def _lead_audio_filter(self, cuts: list[_Cut], src: _Source) -> list[str]:
        """copy 模式直接複製聲音時，丟掉每段開頭「早於第一個畫面」的聲音封包。

        視訊有 B-frame 時，片段的第一個畫面在 Δ（視訊 start_time）才出現，聲音卻從 0 開始，
        內容是關鍵影格之前的 Δ 秒，可能是剛被刪掉的那一句。丟掉後那段時間是靜音。
        整支的第一個封包要保留，否則 mp4 會把聲音往前移、和畫面錯開。
        """
        if not self.copy or src.acodec is None or not src.audio_copy_ok:
            return []  # 重新編碼（含音訊轉 AAC）的聲音是從切點開始解碼，沒有多帶
        windows: list[str] = []
        offset_us = 0
        for cut in cuts:
            assert cut.m is not None
            # 以封包中點判斷（AAC 一包約 21ms）
            end_us = offset_us + cut.m.v_start_us - LEAD_AUDIO_HALF_PACKET_US
            if end_us > offset_us:
                windows.append(rf"between(pts*tb\,{(offset_us - 1000) / 1e6:.6f}\,{end_us / 1e6:.6f})")
            offset_us += cut.m.duration_us
        if not windows:
            return []
        return ["-bsf:a", f"noise=drop='gt(n\\,0)*{_balanced_sum(windows)}'"]

    def _concat(self, cuts: list[_Cut], src: _Source) -> Path:
        self._check_cancel()
        listing = self.work / "list.txt"
        lines = ["ffconcat version 1.0"]
        for cut in cuts:
            escaped = str(cut.path.resolve()).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = self.work / "output.mp4"
        args = ["-f", "concat", "-safe", "0", "-i", str(listing), "-map", "0:v"]
        if src.acodec is not None:
            args += ["-map", "0:a"]
        vtag = src.vtag if self.copy else []
        args += [
            "-c",
            "copy",
            *vtag,
            *self._lead_audio_filter(cuts, src),
            "-use_editlist",
            "0",
            "-movflags",
            "+faststart",
            "-map_metadata",
            "-1",
            "-f",
            "mp4",
            str(out),
        ]
        total_ms = sum(round((c.m.duration_us if c.m else 0) / 1000) for c in cuts)
        self._ffmpeg(args, total_ms, self.progress.concat())
        return out

    # -- 對應關係 --

    def _mappings(self, cuts: list[_Cut], final: _Measured) -> tuple[list[MeasuredPiece], list[MeasuredPiece]]:
        """回傳 ``(細分後的 MeasuredPiece, 字幕重新計時用的 MeasuredPiece)``。

        - 時間對應（spike 10.4）：``out = O_i + Δ_i + (src − s_i)``；copy 的 Δ_i 是片段自己的視訊 start_time，
          重新編碼的 Δ 是最終輸出的視訊 start_time（第一段 AAC priming，常數）。
        - 片段的有效來源範圍 ``[s_i, s_i + D_i − v_start_i]``（只扣該段自己的視訊 start_time）。
        - 字幕重新計時用的對應截在規劃範圍 ``[a_i, b_i]``（copy 的 lead-in 不顯示上一句的字幕）。
        """
        measured: list[MeasuredPiece] = []
        speech: list[MeasuredPiece] = []
        offset_us = 0  # O_i
        for cut in cuts:
            assert cut.m is not None
            delta_us = cut.m.v_start_us if self.copy else final.v_start_us
            base_us = offset_us + delta_us  # 來源 s_i 在輸出上的位置
            span_us = max(0, cut.m.duration_us - cut.m.v_start_us)
            src_end_us = cut.start_us + span_us

            def out_ms(src_us: int, base: int = base_us, origin: int = cut.start_us) -> int:
                return max(0, round((base + src_us - origin) / 1000))

            lo_ms, hi_ms = round(cut.start_us / 1000), round(src_end_us / 1000)
            for x, y, labels in _subdivide(cut.piece, lo_ms, hi_ms, self.ctx.project, self.spec.product):
                x_us = cut.start_us if x == lo_ms else x * 1000
                y_us = src_end_us if y == hi_ms else y * 1000
                measured.append(
                    MeasuredPiece(
                        src_start_ms=x,
                        src_end_ms=y,
                        out_offset_ms=out_ms(x_us),
                        out_dur_ms=max(0, out_ms(y_us) - out_ms(x_us)),
                        labels=labels,
                    )
                )
            t0 = max(cut.trim_start_us, cut.start_us)
            t1 = min(cut.end_us, src_end_us)
            if t1 > t0:
                speech.append(
                    MeasuredPiece(
                        src_start_ms=round(t0 / 1000),
                        src_end_ms=round(t1 / 1000),
                        out_offset_ms=out_ms(t0),
                        out_dur_ms=out_ms(t1) - out_ms(t0),
                        labels=cut.piece.labels,
                    )
                )
            offset_us += cut.m.duration_us
        return measured, speech

    # -- 驗證 --

    def _verify(self, cuts: list[_Cut], final: _Measured, has_audio: bool) -> tuple[int, int, str | None]:
        """回傳 ``(輸出長度 ms, duration_error_ms, 錯誤訊息或 None)``。"""
        expected_ms = self.spec.expected_duration_ms or _spec_total_ms(self.spec)
        if final.n_video != 1 or final.n_audio != (1 if has_audio else 0) or final.n_other:
            return (
                0,
                0,
                (
                    f"輸出串流數量不正確：視訊 {final.n_video}、音訊 {final.n_audio}、其他 {final.n_other}"
                    f"（應為視訊 1、音訊 {1 if has_audio else 0}）"
                ),
            )
        if self.copy:
            actual_ms = round(final.duration_us / 1000)
            measured_ms = round(sum(c.m.duration_us for c in cuts if c.m) / 1000)
            error_ms = actual_ms - expected_ms
            if abs(actual_ms - measured_ms) > COPY_TOLERANCE_MS:
                return (
                    actual_ms,
                    error_ms,
                    (
                        f"輸出長度 {actual_ms / 1000:.3f} 秒和各片段實測長度總和 {measured_ms / 1000:.3f} 秒"
                        "相差超過 2 秒"
                    ),
                )
            if abs(error_ms) > COPY_TOLERANCE_MS:
                self.warnings.append(
                    f"輸出比規劃長度 {'長' if error_ms > 0 else '短'} {abs(error_ms) / 1000:.2f} 秒："
                    "copy 模式每段約多出 0.1–0.2 秒（B-frame 延遲與片尾影格），字幕已依實測長度重新計時。"
                )
            return actual_ms, error_ms, None
        actual_ms = round((final.v_duration_us or final.duration_us) / 1000)
        error_ms = actual_ms - expected_ms
        expected_frames = sum(c.frames for c in cuts)
        frames = final.v_frames
        if frames is None:
            frames = self._count_frames(self.work / "output.mp4")
        if abs(frames - expected_frames) > REENCODE_FRAME_TOLERANCE:
            return actual_ms, error_ms, f"輸出視訊有 {frames} 格，應為 {expected_frames} 格（容許 ±1 格）"
        return actual_ms, error_ms, None

    def _count_frames(self, path: Path) -> int:
        cmd = [str(self.ctx.bins.ffprobe), "-v", "error", "-select_streams", "v:0", "-count_packets",
               "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)]  # fmt: skip
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
        try:
            return int(proc.stdout.strip().split(",")[0])
        except ValueError:
            return -1

    # -- 字幕 --

    def _write_subtitles(
        self, measured: list[MeasuredPiece], speech_map: list[MeasuredPiece], src: _Source
    ) -> list[tuple[Path, FileKind]]:
        project = self.ctx.project
        stem = self.spec.filename_stem
        speech = retime_cues(self.ctx.cues, speech_map, project.settings.snap.min_cue_keep_ms, project.typos)
        sub = self.spec.subtitle
        if project.outline is not None:
            title_settings = TitleTrackSettings(levels=sub.title_levels, mode=sub.title_mode, first_n_ms=sub.first_n_ms)
            titles = build_title_cues(measured, project.outline, title_settings, self.spec.product)
        else:
            titles = []
        bom, crlf = project.outputs.srt_bom, project.outputs.srt_crlf
        files: list[tuple[Path, FileKind]] = []
        title_path = self.work / f"{stem}{TITLE_SRT_SUFFIX}"
        speech_path = self.work / f"{stem}{SPEECH_SRT_SUFFIX}"
        if sub.sidecar_srt:  # 契約上一定是 true（使用者決定字幕只做外掛檔）
            write_srt(titles, title_path, bom=bom, crlf=crlf)
            write_srt(speech, speech_path, bom=bom, crlf=crlf)
            files += [(title_path, FileKind.TITLE_SRT), (speech_path, FileKind.SPEECH_SRT)]
        if sub.ass:
            ass_path = self.work / f"{stem}{ASS_SUFFIX}"
            write_ass(titles, speech, ass_path, src.width or 1920, src.height or 1080)
            files.append((ass_path, FileKind.ASS))
        return files

    # -- 主流程 --

    def run(self) -> RenderResult:
        if not self.spec.pieces:
            raise _RenderError("這支輸出沒有任何片段。")
        src = _read_source(self.ctx.bins, self._source_path())
        if not self._work_is_safe():
            raise _RenderError(f"暫存資料夾不在輸出資料夾的 {WORK_DIRNAME} 裡面：{self.work}")
        self._reject_input_overwrite()
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True)
        self.progress.step(0.0, "準備輸出")
        origin = src
        if src.format_names & REMUX_FORMATS:
            src = self._remux(src)
            self.progress.base = PREPARE_WEIGHT
        cuts = self._cut_copy(origin, src) if self.copy else self._cut_reencode(origin, src)
        has_audio = src.acodec is not None
        video = self._concat(cuts, src)
        final = _measure(self.ctx.bins, video)
        self._check_cancel()
        self.progress.step(0.99, "產生字幕")
        measured, speech_map = self._mappings(cuts, final)
        sidecars = self._write_subtitles(measured, speech_map, src)
        duration_ms, error_ms, problem = self._verify(cuts, final, has_audio)
        error = f"輸出後驗證未通過：{problem}" if problem else None
        if error is None and _source_changed(self.ctx):
            error = SOURCE_CHANGED_ERROR
        self._check_cancel()

        self._reject_input_overwrite()  # 編碼可能跑很久，搬檔前再查一次
        self.out_dir.mkdir(parents=True, exist_ok=True)
        produced = [(video, FileKind.VIDEO, self.out_dir / f"{self.spec.filename_stem}.mp4")]
        produced += [(path, kind, self.out_dir / path.name) for path, kind in sidecars]
        files: list[OutputFile] = []
        if error is not None:  # 沒通過的檔案另外命名，不蓋掉先前成功的成品
            stem = self.spec.filename_stem
            produced = [(p, k, t.with_name(f"{stem}{FAILED_SUFFIX}{t.name[len(stem):]}")) for p, k, t in produced]
        for _, _, target in produced:  # 最終檔名（含未通過的另名）全部查完才開始搬
            if is_input_file(self.ctx.project, target):
                raise _RenderError(f"輸出檔會覆寫來源檔，已拒絕輸出：{target}。請改輸出檔名或輸出資料夾。")
        for path, kind, target in produced:
            os.replace(path, target)
            files.append(OutputFile(path=str(target), kind=kind, size=target.stat().st_size))
        old_ass = self.out_dir / f"{self.spec.filename_stem}{ASS_SUFFIX}"
        if error is None and not self.spec.subtitle.ass and old_ass.exists():
            self.warnings.append(f"資料夾裡的 {old_ass.name} 是先前輸出的，時間可能和這次的影片不同步")
        self.progress.step(1.0, "完成" if error is None else "完成（驗證未通過）")
        return RenderResult(
            key=self.spec.key,
            status=RenderStatus.FAILED if error else RenderStatus.DONE,
            files=files,
            measured=measured,
            duration_ms=duration_ms,
            duration_error_ms=error_ms,
            encoder=self.encoder_name,
            warnings=[*self.spec.warnings, *self.warnings],
            error=error,
            finished_at=now_iso(),
        )

    def _work_is_safe(self) -> bool:
        """``work_dir`` 解析後（含 ``..`` 與符號連結）嚴格位於 ``<output_dir>/.work`` 之下才可以刪。"""
        root = Path(os.path.realpath(self.ctx.output_dir), WORK_DIRNAME)  # .work 本身不解析：它是符號連結時要擋下
        return root in Path(os.path.realpath(self.work)).parents

    def _reject_input_overwrite(self) -> None:
        for suffix in (".mp4", TITLE_SRT_SUFFIX, SPEECH_SRT_SUFFIX, ASS_SUFFIX):
            target = self.out_dir / f"{self.spec.filename_stem}{suffix}"
            if is_input_file(self.ctx.project, target):
                raise _RenderError(f"輸出檔會覆寫來源檔，已拒絕輸出：{target}。請改輸出檔名或輸出資料夾。")

    def cleanup(self) -> None:
        if not self._work_is_safe():
            return
        shutil.rmtree(self.work, ignore_errors=True)
        parent = self.work.parent
        if parent.name == WORK_DIRNAME:
            try:
                parent.rmdir()  # 其他輸出還在用時不是空的，保留
            except OSError:
                pass


def render(
    spec: RenderSpec,
    ctx: RenderContext,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> RenderResult:
    """切片段（copy／重新編碼）→ 量測實際長度 → 串接 → 重新計時逐字字軌（套用錯字修正）→ 標題字軌 →
    外掛 SRT／ASS（不封裝字軌，輸出影片只含影音）→
    驗證長度（copy ±2 秒、重新編碼 ±1 影格）→ 清理 ``work_dir``。

    取消時刪除未完成的輸出並回傳 ``status=cancelled``；失敗回傳 ``status=failed`` 與 ``error``（不丟例外）。

    所有產物先寫在 ``work_dir``，全部完成才搬到 ``output_dir/spec.subdir``，所以取消或失敗時輸出資料夾裡
    不會出現未完成的檔案。輸出後驗證未通過時，檔案保留（方便檢查），但 ``status=failed``。
    """
    job = _Job(spec, ctx, on_progress, cancel)
    try:
        return _check_source_after(job.run(), ctx)
    except Cancelled:
        return RenderResult(
            key=spec.key, status=RenderStatus.CANCELLED, encoder=job.encoder_name,
            warnings=[*spec.warnings, *job.warnings], error="已取消", finished_at=now_iso(),
        )  # fmt: skip
    except Exception as exc:  # noqa: BLE001 - render 不丟例外（契約）
        message = str(exc) if isinstance(exc, (_RenderError, FFmpegError)) else f"{type(exc).__name__}: {exc}"
        return RenderResult(
            key=spec.key, status=RenderStatus.FAILED, encoder=job.encoder_name,
            warnings=[*spec.warnings, *job.warnings], error=message, finished_at=now_iso(),
        )  # fmt: skip
    finally:
        job.cleanup()


FAILED_SUFFIX = "（驗證未通過）"
SOURCE_CHANGED_ERROR = "來源影片在輸出途中被修改，這支輸出可能混用新舊內容；檔案已保留，請重新分析並確認後再輸出"


def _source_changed(ctx: RenderContext) -> bool:
    from smartcut.core.project_io import video_changed

    try:
        return video_changed(ctx.project.inputs.video)
    except OSError:  # 來源檔在輸出途中不見或無法讀取，同樣視為變更
        return True


def _check_source_after(result: RenderResult, ctx: RenderContext) -> RenderResult:
    """輸出完成後再查一次來源影片；途中被改過就把這支標為失敗（已搬出的檔案保留）。"""
    if result.status != RenderStatus.DONE or not _source_changed(ctx):
        return result
    return result.model_copy(update={"status": RenderStatus.FAILED, "error": SOURCE_CHANGED_ERROR})


# --- 時間預估 ---------------------------------------------------------------------------------


def _default_reencode_speed(ctx: RenderContext) -> float:
    encoder = ctx.encoder.name if ctx.encoder else None
    if encoder == "h264_videotoolbox":
        return VT_DEFAULT_SPEED
    media = ctx.project.media
    pixels = (media.width * media.height) if media and media.width and media.height else 1920 * 1080
    fps = (media.fps_num / media.fps_den) if media and media.fps_num and media.fps_den else 30.0
    return max(0.5, X264_1080P_SPEED * (1920 * 1080 / pixels) * (30.0 / max(fps, 1.0)))


def estimate_render_seconds(spec: RenderSpec, ctx: RenderContext) -> float:
    """預估秒數：copy 依片段數與總長的經驗值；重新編碼 = 總長 / benchmark_speed ＋ 每段固定成本。

    不執行 ffmpeg（規劃畫面可以即時呼叫）。``ctx.benchmark_speed`` 沒有值時用解析度推估的預設速度；
    要更準的話先用 ``benchmark_speed()`` 跑一次基準測試（結果會快取）。
    """
    total_s = _spec_total_ms(spec) / 1000
    count = len(spec.pieces)
    media = ctx.project.media
    audio_ok = media is None or media.acodec is None or media.acodec in MP4_COPY_AUDIO
    concat_s = total_s / COPY_SPEED + COPY_PIECE_OVERHEAD_S
    if media is not None and set((media.format_name or "").split(",")) & REMUX_FORMATS:
        concat_s += media.duration_ms / 1000 / (COPY_SPEED if audio_ok else AUDIO_TRANSCODE_SPEED)
    if spec.encode == EncodeMode.COPY:
        speed = COPY_SPEED if audio_ok else AUDIO_TRANSCODE_SPEED
        return round(count * COPY_PIECE_OVERHEAD_S + total_s / speed + concat_s, 2)
    speed = ctx.benchmark_speed or _default_reencode_speed(ctx)
    return round(total_s / max(speed, 0.01) + count * REENCODE_PIECE_OVERHEAD_S + concat_s, 2)


def benchmark_speed(
    source: str | os.PathLike[str],
    encoder: EncoderChoice,
    cache: Cache | None = None,
    seconds: float = BENCHMARK_SECONDS,
) -> float:
    """對來源中段重新編碼 ``seconds`` 秒（輸出到 null），回傳速度倍數（媒體秒數／實際秒數）。

    結果依編碼參數與 ffmpeg 版本存在 ``cache``（``bench-<hash>.json``）。編碼失敗時丟 ``FFmpegError``。
    """
    from smartcut.core.ffbin import find_ffmpeg

    bins = find_ffmpeg()
    name = f"bench-{params_hash({'args': list(encoder.args), 'ffmpeg': bins.version, 'seconds': seconds})}.json"
    if cache is not None:
        hit = cache.get_json(name)
        if isinstance(hit, dict) and isinstance(hit.get("speed"), (int, float)) and hit["speed"] > 0:
            return float(hit["speed"])
    src = Path(source)
    info = _read_source(bins, src)
    data = _ffprobe(bins, src)
    duration = _float(data.get("format", {}).get("duration"))
    start = max(0.0, min(duration / 2, duration - seconds))
    length = min(seconds, max(duration - start, 0.1))
    args = ["-y", "-loglevel", "error", "-ss", _fmt_s(start), "-i", str(src), "-t", _fmt_s(length), "-map", "0:V:0"]
    if info.acodec:
        args += ["-map", "0:a:0", "-c:a", "aac", "-b:a", AUDIO_BITRATE]
    args += [*encoder.args, "-pix_fmt", "yuv420p", "-f", "null", "-"]
    result = run_ffmpeg(args, None)
    speed = length / max(result.elapsed_s, 1e-3)
    if cache is not None:
        cache.put_json(name, {"speed": speed, "encoder": encoder.name})
    return speed
