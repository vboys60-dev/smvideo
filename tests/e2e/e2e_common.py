"""端到端驗收測試的工具：跑完整流程，以及「不相信渲染器自己回報的數字」的量測。

成品每一格對應到來源的哪一格：

- copy 模式：解碼結果和來源逐格相同，用每格的雜湊（framecrc）直接比對。
- 重新編碼：有損壓縮、雜湊不可能相同，改比較每個片段頭尾影格和來源前後數格的灰階差異
  （取代 PLAN §8 的 framemd5）。

有了這個對應，字幕時間、聲音、刪除區段都能在成品上獨立驗證。
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from operator import sub
from pathlib import Path

import pytest

from smartcut.core import pipeline, project_io, snap
from smartcut.core.models import (
    Cue,
    Decision,
    EncodeMode,
    FileKind,
    GapDecision,
    Product,
    Project,
    RemovalKind,
    RenderResult,
    RenderSpec,
    RenderStatus,
    SentenceGroup,
    TypoDecision,
)
from smartcut.core.srt import read_srt
from test_render import ffprobe_json, nearest

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(os.environ.get("SMARTCUT_FIXTURES") or REPO / ".fixtures_cache")

VARIANTS = {
    "gop1": "lesson_gop1.mp4",
    "gop8": "lesson_gop8.mp4",
    "pcm_mov": "lesson_pcm.mov",
    "mkv": "lesson.mkv",
}
FRAME_MS = 100  # 合成課程影片固定 10fps
ALL_KEYS = 19  # 10 單元＋7 主軸＋精簡版＋精華
# GOP 1 秒輸出全部；其他來源只輸出涵蓋各種情況的幾支（控制在 10 分鐘內）：
# 單元二（GOP 8 秒時開頭提早 7 秒）、單元三（併入空檔）、單元五（重疊分配）、主軸一（跨三個單元的三段）、
# 精簡版、精華。PCM 轉 AAC 很慢（約 15 倍速），不輸出 33 分鐘的精簡版（同步由 test_e2e_sync 另外檢查）。
SUBSET_KEYS: dict[str, tuple[str, ...]] = {
    "gop8": ("unit:U02", "unit:U03", "unit:U05", "axis:A01", "condensed", "highlights"),
    "mkv": ("unit:U02", "unit:U03", "axis:A01", "condensed", "highlights"),
    "pcm_mov": ("unit:U02", "unit:U03", "axis:A01", "highlights"),
}
REENCODE_KEYS = ("condensed",)
WORKERS = 3

MIN_CUE_MS = 300  # SnapSettings.min_cue_keep_ms 的預設值
SYNC_S = 0.100  # 驗收 5
COPY_TOLERANCE_MS = 2000  # 驗收 4
COPY_TAIL_FRAMES = 6  # copy 片段在規劃終點後最多多帶的影格（B-frame 重排）
COPY_TAIL_SOUND_S = 0.5  # copy 片段在規劃終點後最多多帶的聲音（見 test_…_no_sound_after_cut）


# ---------------------------------------------------------------------------
# 流程
# ---------------------------------------------------------------------------


@dataclass
class Course:
    variant: str
    source: Path
    project_path: Path
    analyzed: Project  # 分析完、還沒審核
    project: Project  # 審核並輸出後（含 last_render）
    cues: list[Cue]
    specs: dict[str, RenderSpec]
    results: dict[str, RenderResult]
    _probes: dict[str, "Output | Exception"] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return self.project_path.parent

    @property
    def groups(self) -> list[SentenceGroup]:
        return snap.build_groups(self.cues)


def lesson_folder(folder: Path, variant: str) -> Path:
    name = VARIANTS[variant]
    needed = (name, "transcript.srt", "outline.docx")
    if not all((FIXTURES / n).is_file() for n in needed):
        pytest.skip(f"缺少合成影片（{FIXTURES}）：先執行 python tests/fixtures/gen/make_all.py")
    suffix = Path(name).suffix
    for source, target in zip(needed, (f"lesson{suffix}", "字幕.srt", "大綱.docx")):
        (folder / target).symlink_to(FIXTURES / source)
    return folder


def review(project: Project) -> None:
    """模擬使用者在 GUI 審核：所有刪除候選套用、三個空檔分別刪除／併入前段／刪除、修正錯字「法符」。"""
    assert project.cutlist is not None
    for removal in project.cutlist.removals:
        removal.decision = Decision.APPLY
    gaps = sorted(project.cutlist.gaps, key=lambda g: g.span.start_ms)
    assert len(gaps) == 3, gaps
    for gap, decision in zip(gaps, (GapDecision.DELETE, GapDecision.MERGE_PREV, GapDecision.DELETE)):
        gap.decision = decision
    for typo in project.typos:
        if typo.original == "法符":
            typo.decision, typo.fixed_text = TypoDecision.FIXED, "法服"


def _smartcut(home: Path, *args: str) -> None:
    """跑一次 CLI（子行程，多種來源可以平行）。"""
    env = {**os.environ, "PYTHONPATH": str(REPO), "SMARTCUT_HOME": str(home)}
    run = subprocess.run(
        [sys.executable, "-m", "smartcut", *args], cwd=REPO, env=env, capture_output=True, text=True, check=False
    )
    assert run.returncode == 0, f"smartcut {args[0]} 失敗：{run.stdout[-3000:]}\n{run.stderr[-3000:]}"


def _load(course_path: Path, variant: str, source: Path, analyzed: Project) -> Course:
    project, warnings = project_io.load_project(course_path)
    assert not warnings, warnings
    specs = {s.key: s for s in pipeline.plan(project)}
    results = {r.key: r for r in project.last_render}
    return Course(variant, source, course_path, analyzed, project, pipeline.load_cues(project), specs, results)


def run_course(folder: Path, variant: str, home: Path) -> Course:
    """CLI 分析 → 程式化審核 → ``render --yes``（確認並輸出）。"""
    source = folder / f"lesson{Path(VARIANTS[variant]).suffix}"
    out = folder / "輸出"
    args = [str(source), "--srt", str(folder / "字幕.srt"), "--outline", str(folder / "大綱.docx")]
    _smartcut(home, "analyze", *args, "--out", str(out))
    path = out / "project.smartcut.json"
    analyzed, _ = project_io.load_project(path)
    edited = analyzed.model_copy(deep=True)
    review(edited)
    project_io.save_project(edited, path)
    only = ["--only", *SUBSET_KEYS[variant]] if variant in SUBSET_KEYS else []
    _smartcut(home, "render", str(path), "--yes", *only)
    return _load(path, variant, source, analyzed)


def render_reencoded(course: Course, out: Path, home: Path) -> Course:
    project = course.project.model_copy(deep=True)
    project.output_dir = str(out)
    project.last_render = []
    project.settings.encode.x264_preset = "ultrafast"  # 只求快；切點與格數和預設值相同
    for product in Product:
        project.outputs.products[product].encode = EncodeMode.REENCODE
    path = out / "project.smartcut.json"
    project_io.save_project(project, path)
    _smartcut(home, "render", str(path), "--yes", "--only", *REENCODE_KEYS)
    return _load(path, course.variant, course.source, course.analyzed)


def file_of(result: RenderResult, kind: FileKind) -> Path:
    return Path(next(f.path for f in result.files if f.kind == kind))


# ---------------------------------------------------------------------------
# 影片量測
# ---------------------------------------------------------------------------


def frame_hashes(path: Path) -> list[tuple[float, str]]:
    """每一格的 ``(檔案時間軸秒數, 解碼畫面雜湊)``，依顯示順序。"""
    text = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-copyts", "-i", str(path), "-map", "0:v:0",
         "-fps_mode", "passthrough", "-f", "framecrc", "-"],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    base = re.search(r"^#tb 0: (\d+)/(\d+)", text, re.M)
    assert base
    unit = int(base[1]) / int(base[2])
    rows = (line.split(",") for line in text.splitlines() if line and not line.startswith("#"))
    return [(int(row[2]) * unit, row[5].strip()) for row in rows]


def video_offset_ms(path: Path) -> int:
    """來源第一格在媒體時間軸（pts − format.start_time）上的時間；mkv 的 AAC priming 會讓它是 21ms。"""
    data = ffprobe_json(path)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return round((float(video["start_time"]) - float(data["format"]["start_time"])) * 1000)


def gray_frames(path: Path, wanted: set[int]) -> tuple[dict[int, bytes], int]:
    """回傳指定影格（顯示順序）的 320x180 灰階畫面，以及總格數。"""
    width, height = 320, 180
    process = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
         "-vf", f"scale={width}:{height},format=gray", "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE,
    )  # fmt: skip
    assert process.stdout is not None
    frames: dict[int, bytes] = {}
    count = 0
    with process.stdout as stream:
        while len(data := stream.read(width * height)) == width * height:
            if count in wanted:
                frames[count] = data
            count += 1
    assert process.wait() == 0
    return frames, count


def difference(a: bytes, b: bytes) -> float:
    return sum(map(abs, map(sub, a, b))) / len(a)


class SourceCache:
    def __init__(self) -> None:
        self._hashes: dict[str, dict[str, int]] = {}
        self._gray: dict[str, dict[int, bytes]] = {}
        self._lock = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def _lock_for(self, key: str) -> threading.Lock:
        with self._lock:
            return self._locks.setdefault(key, threading.Lock())

    def hash_index(self, path: Path) -> dict[str, int]:
        key = str(path.resolve())
        with self._lock_for(key):
            if key not in self._hashes:
                hashes = [h for _, h in frame_hashes(path)]
                assert len(set(hashes)) == len(hashes), "來源影格雜湊不唯一，無法用來對位"
                self._hashes[key] = {h: i for i, h in enumerate(hashes)}
        return self._hashes[key]

    def gray(self, path: Path, wanted: set[int]) -> dict[int, bytes]:
        key = str(path.resolve())
        with self._lock_for(key):
            frames = self._gray.setdefault(key, {})
            missing = wanted - frames.keys()
            if missing:
                frames.update(gray_frames(path, missing)[0])
        return frames


@dataclass
class PieceAt:
    """一個片段在成品上的實際位置（由畫面內容量出來）。"""

    offset_s: float  # 第一格在成品上的時間
    first_ms: int  # 第一格的來源時間
    planned_ms: int
    end_ms: int
    tail_frames: int = 0  # 規劃終點之後多帶的格數


@dataclass
class Output:
    video: Path
    duration_ms: int
    streams: list[str]
    pieces: list[PieceAt]
    frames: list[tuple[float, int]]  # (成品秒數, 來源影格序號)
    sounds: list[tuple[float, float]]  # 有聲音的區間
    source_offset_ms: int  # 來源第 0 格的媒體時間


def first_frame(ms: int, offset_ms: int) -> int:
    """時間 ``>= ms`` 的第一個來源影格序號。"""
    return max(0, math.ceil((ms - offset_ms) / FRAME_MS))


def _locate_copy(
    video: Path, spec: RenderSpec, source: Path, cache: SourceCache, origin_ms: int
) -> tuple[list[PieceAt], list[tuple[float, int]]]:
    """逐片段在成品中對位。每一段必須從關鍵影格 kf 開始、到規劃終點為止一格不缺；
    段與段之間只允許前一段終點之後的少量尾巴影格（不可以有重複或多餘的內容）。"""
    output = frame_hashes(video)
    index_of = cache.hash_index(source)
    unknown = [t for t, h in output if h not in index_of]
    assert not unknown, f"{video.name}：有 {len(unknown)} 格畫面在來源找不到（第一格在 {unknown[0]} 秒）"
    frames = [(t, index_of[h]) for t, h in output]
    pieces: list[PieceAt] = []
    pos = 0
    previous_end = None
    for number, piece in enumerate(spec.pieces):
        start = round((piece.src_start_ms - origin_ms) / FRAME_MS)  # 關鍵影格
        end = first_frame(piece.src_end_ms, origin_ms)
        tail = 0
        while pos < len(frames) and frames[pos][1] != start:
            assert previous_end is not None, f"{spec.key}：開頭不是來源第 {start} 格，而是第 {frames[pos][1]} 格"
            assert previous_end <= frames[pos][1] < previous_end + COPY_TAIL_FRAMES, (
                f"{spec.key} 第 {number} 段之前有不該出現的來源第 {frames[pos][1]} 格（前一段終點 {previous_end}）"
            )
            tail += 1
            pos += 1
        if pieces:
            pieces[-1].tail_frames = tail
        assert pos < len(frames), f"{spec.key} 第 {number} 段（來源第 {start} 格）不在成品裡"
        got = [index for _, index in frames[pos : pos + end - start]]
        assert got == list(range(start, end)), f"{spec.key} 第 {number} 段內容有缺格或順序錯誤"
        first_ms = origin_ms + start * FRAME_MS
        pieces.append(PieceAt(frames[pos][0], first_ms, piece.planned_start_ms, piece.src_end_ms))
        pos += end - start
        previous_end = end
    rest = [index for _, index in frames[pos:]]
    assert all(previous_end <= i < previous_end + COPY_TAIL_FRAMES for i in rest), f"{spec.key} 結尾多出 {rest}"
    pieces[-1].tail_frames = len(rest)
    return pieces, frames


def _locate_reencode(
    video: Path, spec: RenderSpec, source: Path, cache: SourceCache, origin_ms: int
) -> tuple[list[PieceAt], list[tuple[float, int]]]:
    """重新編碼：總格數 ±1；每段頭尾影格和來源前後三格比較，最像的必須是規劃的那一格（±1）。"""
    spans = [(first_frame(p.src_start_ms, origin_ms), first_frame(p.src_end_ms, origin_ms)) for p in spec.pieces]
    expected = sum(b - a for a, b in spans)
    probes: list[tuple[int, int]] = []  # (成品影格, 預期的來源影格)
    k = 0
    for a, b in spans:
        probes += [(k, a), (k + b - a - 1, b - 1)]
        k += b - a
    mine, count = gray_frames(video, {min(k, expected - 1) for k, _ in probes})
    assert abs(count - expected) <= 1, f"{spec.key}：成品 {count} 格，剪輯清單是 {expected} 格（容許 ±1）"
    theirs = cache.gray(source, {i + d for _, i in probes for d in range(-3, 4) if i + d >= 0})
    for k, index in probes:
        frame = mine[min(k, count - 1)]
        scores = {j: difference(frame, theirs[j]) for j in range(index - 3, index + 4) if j in theirs}
        best = min(scores, key=scores.__getitem__)
        assert abs(best - index) <= 1, f"{spec.key}：成品第 {k} 格最像來源第 {best} 格，應為第 {index} 格 {scores}"

    times = [t for t, _ in frame_hashes(video)]
    pieces: list[PieceAt] = []
    frames: list[tuple[float, int]] = []
    k = 0
    for (a, b), piece in zip(spans, spec.pieces):
        pieces.append(PieceAt(times[k], origin_ms + a * FRAME_MS, piece.planned_start_ms, piece.src_end_ms))
        frames += [(times[n], a + n - k) for n in range(k, min(k + b - a, len(times)))]
        k += b - a
    return pieces, frames


def _probe(course: Course, key: str, cache: SourceCache) -> Output:
    spec, result = course.specs[key], course.results[key]
    assert result.status == RenderStatus.DONE, (key, result.error)
    video = file_of(result, FileKind.VIDEO)
    data = ffprobe_json(video)
    duration_ms = round(float(data["format"]["duration"]) * 1000)
    origin = video_offset_ms(course.source)
    locate = _locate_copy if spec.encode == EncodeMode.COPY else _locate_reencode
    pieces, frames = locate(video, spec, course.source, cache, origin)
    streams = [s["codec_type"] for s in data["streams"]]
    return Output(video, duration_ms, streams, pieces, frames, sounds(video, duration_ms / 1000), origin)


def probe_all(course: Course, cache: SourceCache) -> None:
    """平行量完這次輸出的全部成品。對位失敗的例外保留到查詢那一支時才丟出。"""

    def attempt(key: str) -> Output | Exception:
        try:
            return _probe(course, key, cache)
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(WORKERS) as pool:
        course._probes.update(zip(course.results, pool.map(attempt, course.results)))


def inspect_output(course: Course, key: str, cache: SourceCache) -> Output:
    """一支成品的量測結果（``probe_all`` 已經量好，多個驗收測試共用）。"""
    if not course._probes:
        probe_all(course, cache)
    output = course._probes[key]
    if isinstance(output, Exception):
        raise output
    return output


# ---------------------------------------------------------------------------
# 字幕與聲音
# ---------------------------------------------------------------------------


def fixed_text(course: Course, cue: Cue) -> str:
    text = cue.text
    for typo in sorted(course.project.typos, key=lambda t: -t.char_start):
        if typo.cue_id == cue.id and typo.decision == TypoDecision.FIXED and typo.fixed_text is not None:
            text = text[: typo.char_start] + typo.fixed_text + text[typo.char_end :]
    return text


def kept_cues(course: Course, spec: RenderSpec) -> list[tuple[int, Cue]]:
    """剪輯清單上應該出現在成品的字幕：``(片段序號, cue)``，依輸出順序。
    copy 模式提早到關鍵影格的部分（planned 之前）不上字幕。"""
    result = []
    for number, piece in enumerate(spec.pieces):
        for cue in course.cues:
            start = max(cue.start_ms, piece.planned_start_ms, piece.src_start_ms)
            if min(cue.end_ms, piece.src_end_ms) - start >= MIN_CUE_MS:
                result.append((number, cue))
    return result


def removed_cues(course: Course) -> dict[str, str]:
    """審核後決定刪掉的字幕：``cue_id -> 刪除項目 ID``（精簡版不可以出現）。"""
    cutlist = course.project.cutlist
    assert cutlist is not None
    removed: dict[str, str] = {}
    for removal in cutlist.removals:
        if removal.decision == Decision.APPLY and removal.kind != RemovalKind.SILENCE:
            removed.update(dict.fromkeys(removal.cue_ids, removal.id))
    for gap in cutlist.gaps:
        if gap.decision == GapDecision.DELETE:
            for cue_id in gap.cue_ids:
                removed.setdefault(cue_id, gap.id)
    return removed


def check_subtitles(course: Course, key: str, output: Output) -> float:
    """逐字 SRT 和剪輯清單一致、和畫面與聲音同步。回傳最大的同步誤差（秒）。"""
    spec, result = course.specs[key], course.results[key]
    out_cues, _ = read_srt(file_of(result, FileKind.SPEECH_SRT))
    expected = kept_cues(course, spec)
    assert [c.text for c in out_cues] == [fixed_text(course, c) for _, c in expected], f"{key} 逐字字幕內容不符"

    onsets = [start for start, _ in output.sounds]
    previous_end = {cue.id: prev.end_ms for prev, cue in zip(course.cues, course.cues[1:])}
    times = [t for t, _ in output.frames]
    worst = 0.0
    measured_onsets = 0
    cursor = 0
    for out, (number, cue) in zip(out_cues, expected):
        piece = output.pieces[number]
        start = max(cue.start_ms, piece.planned_ms)
        # 畫面：字幕出現時播放中的那一格，換算回來源時間要等於字幕的來源時間
        t = out.start_ms / 1000
        while cursor + 1 < len(times) and times[cursor + 1] <= t + 0.001:
            cursor += 1
        while cursor > 0 and times[cursor] > t + 0.001:
            cursor -= 1
        shown = (output.source_offset_ms + output.frames[cursor][1] * FRAME_MS) / 1000 + (t - times[cursor])
        error = abs(shown - start / 1000)
        assert error <= SYNC_S + 0.001, f"{key} {cue.id}：字幕和畫面差 {error * 1000:.0f} ms"
        worst = max(worst, error)
        # 聲音：前面有靜音、而且沒有從中間切開的句子，量聲音開始的時間
        if cue.start_ms >= piece.planned_ms and cue.start_ms - previous_end.get(cue.id, 0) >= 200:
            error = nearest(onsets, t)
            assert error <= SYNC_S, f"{key} {cue.id}：字幕 {t:.3f}s 附近沒有聲音起點（差 {error * 1000:.0f} ms）"
            worst = max(worst, error)
            measured_onsets += 1
    assert measured_onsets >= len(out_cues) * 0.8, f"{key}：只量到 {measured_onsets}／{len(out_cues)} 句"
    return worst


def sounds(path: Path, duration_s: float) -> list[tuple[float, float]]:
    """有聲音的區間（檔案時間軸）。"""
    log = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-copyts", "-i", str(path), "-map", "0:a:0", "-vn",
         "-af", "silencedetect=noise=-40dB:d=0.1", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    ).stderr  # fmt: skip
    result, start = [], 0.0
    for kind, value in re.findall(r"silence_(start|end): (-?[\d.]+)", log):
        if kind == "start":
            if float(value) - start > 0.02:
                result.append((start, float(value)))
            start = math.inf
        else:
            start = float(value)
    if start < duration_s:
        result.append((start, duration_s))
    return result


def check_no_stray_sound(course: Course, key: str, output: Output, tail_s: float) -> None:
    """成品裡的聲音都要有字幕對應：被剪掉的句子不可以殘留聲音。
    例外是 copy 模式提早到關鍵影格帶進來的部分（規劃階段會警告），以及每段規劃終點後 ``tail_s`` 秒。"""
    allowed: list[tuple[float, float]] = []
    for piece in output.pieces:
        allowed.append((piece.offset_s, piece.offset_s + (piece.planned_ms - piece.first_ms) / 1000))
        if tail_s:
            end = piece.offset_s + (piece.end_ms - piece.first_ms) / 1000
            allowed.append((end, end + tail_s))
    for number, cue in kept_cues(course, course.specs[key]):
        piece = output.pieces[number]
        a = max(cue.start_ms, piece.planned_ms) - piece.first_ms
        b = min(cue.end_ms, piece.end_ms) - piece.first_ms
        allowed.append((piece.offset_s + a / 1000, piece.offset_s + b / 1000))
    merged: list[list[float]] = []
    for a, b in sorted((a - SYNC_S, b + SYNC_S) for a, b in allowed):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for start, end in output.sounds:
        covered = sum(max(0.0, min(end, b) - max(start, a)) for a, b in merged)
        assert end - start - covered < MIN_CUE_MS / 1000, (
            f"{key}：{start:.2f}–{end:.2f}s 有 {end - start - covered:.2f} 秒沒有字幕對應的聲音"
        )


def leaked_after_cut(course: Course, key: str, output: Output) -> dict[str, float]:
    """緊接在片段終點開始、而且沒有要留的句子，在成品裡聽得到幾秒：``{cue_id: 秒}``。"""
    spec = course.specs[key]
    leaked: dict[str, float] = {}
    for number, piece in enumerate(output.pieces):
        end = piece.offset_s + (piece.end_ms - piece.first_ms) / 1000
        following = output.pieces[number + 1].offset_s if number + 1 < len(output.pieces) else output.duration_ms / 1000
        kept = {cue.id for n, cue in kept_cues(course, spec) if n == number}
        for cue in course.cues:
            if cue.id not in kept and 0 <= cue.start_ms - piece.end_ms < SYNC_S * 1000:
                heard = sum(max(0.0, min(b, following) - max(a, end)) for a, b in output.sounds)
                leaked[cue.id] = round(heard, 3)
    return leaked


def report_ineffective_ids(course: Course) -> set[str]:
    """report.md「copy 模式未生效的刪除」表格列出的 ID。"""
    text = (course.folder / "report.md").read_text(encoding="utf-8")
    section = text.split("## copy 模式未生效的刪除", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^\| ([RG]\d+) \|", section, re.M))


def expected_json(name: str) -> dict:
    return json.loads((REPO / "tests" / "fixtures" / "expected" / f"{name}.json").read_text(encoding="utf-8"))
