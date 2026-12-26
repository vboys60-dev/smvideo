"""管線協調（T30 擁有）：串接所有核心模組，供 CLI 與伺服器共用。

``PipelineFacade`` 是伺服器（T24）與管線之間的介面，``DefaultFacade`` 是正式實作；CLI 直接用同一組模組函式。

幾個約定：

- 所有函式都不修改傳入的 ``Project``，唯一例外是 ``load_cues``：SRT 檔變了要更新 ``project.inputs.srt``
  （伺服器靠這個發現變更，確認 hash 隨之失效）。
- 關鍵影格、峰值、靜音、編碼速度都存在影片的快取資料夾（``cache.cache_for``），換參數才重算。
- 渲染的暫存檔在 ``<output_dir>/.work/smartcut-*/<key>/``，每次輸出用自己的 ``smartcut-*`` 資料夾，結束（完成、失敗、
  取消）後只刪這個資料夾；``.work`` 空了才移除。
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from itertools import count
from pathlib import Path
from typing import Any, Protocol, TypeVar, runtime_checkable

from smartcut import __version__
from smartcut.core import keyframes as keyframes_mod
from smartcut.core import paths, project_io
from smartcut.core.audio_scan import PeaksFile, load_peaks, scan_audio
from smartcut.core.cache import Cache, cache_for, fingerprint
from smartcut.core.csvio import export_csv
from smartcut.core.cutlist import build_cutlist
from smartcut.core.ffbin import FFmpegNotFound, env_report, find_ffmpeg, videotoolbox_works
from smartcut.core.glossary import load_glossary, load_typo_dict
from smartcut.core.highlights import build_highlight_candidates
from smartcut.core.llm.schema import CUES_KEY, cue_signature
from smartcut.core.models import (
    Axis,
    CandidateSource,
    Cue,
    Cutlist,
    EnvReport,
    FileKind,
    HighlightCandidate,
    HighlightsState,
    Inputs,
    Issue,
    IssueSeverity,
    Item,
    LengthEstimates,
    MediaInfo,
    OutlineInput,
    OutlineTree,
    OutputFile,
    Product,
    Project,
    RenderResult,
    RenderSpec,
    RenderStatus,
    ReviewState,
    Segment,
    Selections,
    SrtInput,
    StudentItemChoice,
    StudentMode,
    Suggestion,
    SuggestionSource,
    SuggestionStatus,
    SuggestionTask,
    TypoCandidate,
    TypoDecision,
    TypoSource,
    Unit,
    VideoEncoder,
    VideoInput,
)
from smartcut.core.naming import one_line
from smartcut.core.outline_parser import find_outline_issues, parse_outline, strip_enum
from smartcut.core.plan import estimate_lengths, plan_outputs
from smartcut.core.probe import probe
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback, noop_progress, scaled
from smartcut.core.render import (
    AUDIO_BITRATE,
    MP4_COPY_AUDIO,
    REMUX_FORMATS,
    WORK_DIRNAME,
    EncoderChoice,
    RenderContext,
    benchmark_speed,
    estimate_render_seconds,
    is_input_file,
    render,
    select_encoder,
)
from smartcut.core.reports import write_chapters, write_report
from smartcut.core.runner import FFmpegError, run_ffmpeg
from smartcut.core.srt import read_srt
from smartcut.core.timecode import now_iso
from smartcut.core.typos import find_typo_candidates

log = logging.getLogger("smartcut.pipeline")

ANALYZE_WEIGHTS: dict[str, float] = {
    "probe": 0.02,
    "outline": 0.03,
    "srt": 0.02,
    "keyframes": 0.20,
    "audio": 0.60,
    "cutlist": 0.13,
}
"""分析工作各步驟的進度權重（PLAN 3.13），總和為 1。"""

CHAPTERS_FILENAME = "chapters.txt"
REPORT_FILENAME = "report.md"
CUTLIST_JSON_FILENAME = "cutlist.json"
CUTLIST_CSV_FILENAME = "cutlist.csv"

_RUN_PREFIX = "smartcut-"
_RUN_MARKER = ".smartcut-run"
"""放在每次輸出的暫存資料夾裡；清殘留時只刪有它的資料夾。"""

_SPEED_CACHE_NAME = "render-speed.json"
_REMUX_WEIGHT = 0.05
_SAME_CANDIDATE_RATIO = 0.5
"""重新產生精華候選時，重疊超過較短一方的這個比例就視為同一段。"""

T = TypeVar("T")


class ConfirmRequired(RuntimeError):
    """剪輯清單尚未確認，或確認後又有修改（hash 不一致）。"""


@runtime_checkable
class PipelineFacade(Protocol):
    """伺服器呼叫管線的唯一入口。所有方法都是同步的；長時間方法由 JobManager 放到背景執行緒。"""

    def env(self) -> EnvReport:
        """環境檢查（``GET /api/env``）。"""
        ...

    def load_cues(self, project: Project) -> list[Cue]:
        """讀取專案的 SRT（依 sha1 快取；SRT 變了要更新 ``inputs.srt.sha1`` 並回報警告）。"""
        ...

    def analyze(self, project: Project, on_progress: ProgressCallback, cancel: CancelToken) -> Project:
        """完整分析（見模組函式 ``analyze``），回傳新的 Project。"""
        ...

    def plan(self, project: Project) -> list[RenderSpec]:
        """``plan.plan_outputs``（含關鍵影格調整與檔名；``GET /api/plan``）。"""
        ...

    def estimate(self, project: Project) -> LengthEstimates:
        """``plan.estimate_lengths``（每個 PATCH 回應的 ``estimates``）。"""
        ...

    def peaks(
        self, project: Project, on_progress: ProgressCallback | None = None, cancel: CancelToken | None = None
    ) -> PeaksFile:
        """波形峰值（快取中沒有時同步計算；``GET /api/peaks``）。取消時丟 ``Cancelled``。"""
        ...

    def render(
        self, project: Project, keys: Sequence[str] | None, on_progress: ProgressCallback, cancel: CancelToken
    ) -> list[RenderResult]:
        """``render_all``：呼叫前伺服器已檢查確認 hash。取消時回傳部分結果，不丟例外。"""
        ...


# ---------------------------------------------------------------------------
# 專案與輸入檔
# ---------------------------------------------------------------------------


def _require_file(label: str, path: str) -> Path:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"找不到{label}檔：{path}")
    return Path(path)


def _raise_if_cancelled(cancel: CancelToken | None) -> None:
    if cancel is not None:
        cancel.raise_if_cancelled()


def create_project(
    video: str | os.PathLike[str],
    srt: str | os.PathLike[str],
    outline: str | os.PathLike[str],
    output_dir: str | os.PathLike[str] | None = None,
    name: str | None = None,
) -> Project:
    """建立尚未分析、還沒存檔的專案（CLI 用）。檔案不存在丟 FileNotFoundError；雜湊等資訊由 ``analyze`` 填入。"""
    files = [
        str(_require_file(label, os.path.abspath(os.path.expanduser(raw))))
        for label, raw in (("影片", video), ("字幕", srt), ("大綱", outline))
    ]
    folder = Path(os.path.abspath(os.path.expanduser(output_dir))) if output_dir else paths.default_output_dir(files[0])
    now = now_iso()
    return Project(
        app_version=__version__,
        id=str(uuid.uuid4()),
        name=(name or "").strip() or Path(files[0]).stem,
        created_at=now,
        updated_at=now,
        inputs=Inputs(
            video=VideoInput(path=files[0]), srt=SrtInput(path=files[1]), outline=OutlineInput(path=files[2])
        ),
        output_dir=str(folder),
    )


_cues_memo: tuple[str, list[Cue], str] | None = None  # (sha1, cues, encoding)：伺服器每個請求都會讀字幕


def load_cues(project: Project) -> list[Cue]:
    """讀取專案的 SRT；內容依 sha1 快取，沒變就不重新解析。

    檔案內容和 ``project.inputs.srt.sha1`` 不同時**原地更新** ``inputs.srt``（確認 hash 隨之改變，需要重新確認）
    並記錄警告。字幕不進專案檔，所以字幕 ID 會依新檔重新編號，建議接著重新分析。
    """
    global _cues_memo
    path = _require_file("字幕", project.inputs.srt.path)
    digest = hashlib.sha1(path.read_bytes()).hexdigest()
    memo = _cues_memo
    if memo is None or memo[0] != digest:
        cues, encoding = read_srt(path)
        memo = _cues_memo = (digest, cues, encoding)
    recorded = project.inputs.srt.sha1
    if recorded != digest:
        if recorded is not None:
            log.warning("字幕檔內容已變更，需要重新確認，建議重新分析：%s", path)
            if project.cutlist is not None:  # 剪輯清單還是用舊字幕算的
                project.reanalyze_needed, project.review = True, ReviewState()
        project.inputs.srt = project.inputs.srt.model_copy(update={"sha1": digest, "encoding": memo[2]})
    return list(memo[1])


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------

_locks_guard = threading.Lock()
_scan_locks: dict[str, threading.Lock] = {}


@contextmanager
def _exclusive_scan(cache: Cache, cancel: CancelToken | None) -> Iterator[None]:
    """同一支影片的音訊一次只解碼一次：GUI 會在分析進行中另外要峰值，等分析寫完快取再讀即可。"""
    with _locks_guard:
        lock = _scan_locks.setdefault(cache.dir.name, threading.Lock())
    while not lock.acquire(timeout=0.1):
        _raise_if_cancelled(cancel)
    try:
        yield
    finally:
        lock.release()


def _interruptible(fn: Callable[[], T], cancel: CancelToken | None) -> T:
    """執行沒有取消參數的步驟（封包掃描、編碼測速），取消時立刻丟 ``Cancelled``。

    子行程留在背景執行緒自己跑完（只讀來源、只寫快取，不產生輸出檔）。
    """
    if cancel is None:
        return fn()
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # 轉交給呼叫端執行緒
            box["error"] = exc

    thread = threading.Thread(target=work, name="smartcut-step", daemon=True)
    thread.start()
    while thread.is_alive():
        cancel.raise_if_cancelled()
        thread.join(0.05)
    cancel.raise_if_cancelled()
    if "error" in box:
        raise box["error"]
    return box["value"]


def analyze(project: Project, on_progress: ProgressCallback | None = None, cancel: CancelToken | None = None) -> Project:
    """probe → 解析大綱 → 讀 SRT → 關鍵影格 → 音訊掃描（峰值＋靜音）→ 剪輯清單（沿用舊 cutlist 合併）→
    精華候選 → 錯字候選。回傳更新後的新 Project（不修改輸入）；``review`` 清空（需要重新確認）。

    重新分析時保留使用者做過的事：大綱中改過的節點、鎖定的段落與各種決定（``build_cutlist``）、
    手動調整過的精華候選與勾選、錯字的決定。最後跑一次編碼測速，供 ``plan`` 估計重新編碼的時間。
    取消時丟 ``Cancelled``。
    """
    result = project.model_copy(deep=True)
    done = 0.0

    def step(name: str, message: str) -> ProgressCallback:
        """進入下一個步驟：回報起點，回傳這個步驟自己的 0–1 進度回呼。"""
        nonlocal done
        _raise_if_cancelled(cancel)
        start, done = done, min(1.0, done + ANALYZE_WEIGHTS[name])
        report = scaled(on_progress, start, done, message)
        report(Progress(0.0))
        return report

    step("probe", "讀取影片資訊")
    video = _require_file("影片", result.inputs.video.path)
    media = probe(video)
    stat = video.stat()
    result.inputs.video = result.inputs.video.model_copy(
        update={"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "fingerprint": fingerprint(video)}
    )
    cache = cache_for(video)

    step("outline", "解析大綱")
    old_outline = result.outline
    parsed = parse_outline(_require_file("大綱", result.inputs.outline.path), media.duration_ms)
    id_changes: list[tuple[str, str, list[str]]] = []
    if old_outline is not None:
        id_changes = _remap_outline_ids(result, parsed)
        old_outline = result.outline
    outline, edited_ids, adopted = _merge_outline(old_outline, parsed, media.duration_ms)
    outline_changed = bool(edited_ids) and old_outline is not None and old_outline.source.sha1 != parsed.source.sha1
    result.inputs.outline = result.inputs.outline.model_copy(update={"sha1": parsed.source.sha1})

    step("srt", "讀取字幕")
    cues = load_cues(result)
    if not cues:
        raise ValueError(f"字幕檔沒有任何可用的字幕：{result.inputs.srt.path}")
    result.suggestions, stale_note = _drop_stale_suggestions(result.suggestions, cues)

    step("keyframes", "掃描關鍵影格")
    keyframes = _interruptible(lambda: keyframes_mod.list_keyframes(video, cache), cancel)
    gop_max, gop_median = keyframes_mod.gop_stats(keyframes)
    media = media.model_copy(update={"gop_max_ms": gop_max, "gop_median_ms": gop_median})

    on_audio = step("audio", "音訊掃描（波形＋靜音）")
    with _exclusive_scan(cache, cancel):
        # 原始靜音區間直接交給 build_cutlist，keep_ms 由它扣
        _, silences = scan_audio(video, result.settings.silence, cache, on_audio, cancel)

    on_cutlist = step("cutlist", "建立剪輯清單")
    cutlist = build_cutlist(outline, cues, media, silences, result.settings, prev=result.cutlist)
    _raise_if_cancelled(cancel)
    on_cutlist(Progress(0.4))
    result.media, result.outline, result.cutlist = media, outline, cutlist
    result.highlights = merge_highlights(result, cues)
    _raise_if_cancelled(cancel)
    on_cutlist(Progress(0.6))
    fresh = find_typo_candidates(cues, outline, load_glossary(), load_typo_dict())
    result.typos, dropped = _merge_typos(result.typos, fresh, cues)
    if outline_changed:
        _add_issue(
            cutlist,
            "OUTLINE_SOURCE_CHANGED",
            f"大綱 docx 已變更；你改過的 {len(edited_ids)} 個節點（{'、'.join(edited_ids[:8])}"
            f"{'…' if len(edited_ids) > 8 else ''}）沿用你的修改，請核對是否和新的大綱一致。",
            edited_ids,
        )
    if adopted:
        titles = {i.id: one_line(i.title) for u in outline.units for i in u.items}
        text = "、".join(f"「{titles[i]}」" for i in adopted[:8]) + ("…" if len(adopted) > 8 else "")
        _add_issue(
            cutlist,
            "STUDENT_NOTE_ADOPTED",
            f"大綱 docx 已變更，這些你改過的細項採用了新版的學生版編註，請核對：{text}",
            adopted,
        )
    for code, message, refs in id_changes:
        _add_issue(cutlist, code, message, refs)
    if dropped:
        _add_issue(
            cutlist, "TYPO_DECISION_DROPPED", f"字幕內容已變更，{dropped} 筆先前的錯字決定對不上新的字幕，已移除。", []
        )
    if stale_note:
        _add_issue(cutlist, "SUGGESTION_STALE", stale_note, [])
    _raise_if_cancelled(cancel)

    on_speed = scaled(on_progress, 1.0 - ANALYZE_WEIGHTS["cutlist"] * 0.3, 1.0, "測試編碼速度")
    on_speed(Progress(0.0))
    _measure_speed(result, video, cache, cancel)
    result.review = ReviewState()
    result.reanalyze_needed = False
    on_speed(Progress(1.0, eta_s=0.0))
    return result


def _drop_stale_suggestions(suggestions: Sequence[Suggestion], cues: Sequence[Cue]) -> tuple[list[Suggestion], str]:
    """移除對不上目前字幕的未處理 AI 建議（移除而非標記，重新匯入同一筆才不會被當成重複）。回傳 ``(保留的, 提示)``。"""
    pending = [s for s in suggestions if s.source == SuggestionSource.LLM and s.status == SuggestionStatus.OPEN]
    unsigned = {s.id for s in pending if CUES_KEY not in s.payload}  # 舊版匯入的沒有簽章
    stale = {
        s.id
        for s in pending
        if s.id not in unsigned and s.payload[CUES_KEY] != cue_signature(cues, s.evidence_cue_ids, s.payload)
    }
    notes = []
    if stale:
        notes.append(f"字幕內容已變更，{len(stale)} 筆未處理的 AI 建議已移除")
    if unsigned:
        notes.append(f"{len(unsigned)} 筆舊版匯入的 AI 建議無法確認是否對得上目前的字幕，已移除")
    message = "；".join(notes) + "；需要的話請重新執行 AI 分析。" if notes else ""
    return [s for s in suggestions if s.id not in unsigned | stale], message


def _add_issue(cutlist: Cutlist, code: str, message: str, refs: list[str]) -> None:
    number = max((int(i.id[1:]) for i in cutlist.issues if i.id[1:].isdigit()), default=0) + 1
    issue = Issue(id=f"I{number:03d}", severity=IssueSeverity.WARN, code=code, message=message, refs=refs)
    cutlist.issues = [*cutlist.issues, issue]


_LOST_NO = 91
"""新大綱裡找不到的舊節點改用 91 起的編號，新節點才不會撿到它的決定（ponytail：單元或細項超過 90 個時才會不夠用）。"""


def _match_nodes(old: Sequence[Any], new: Sequence[Any]) -> tuple[dict[str, str], list[str]]:
    """新舊節點配對：``({舊 ID: 新 ID}, 只靠編號配對、不確定的舊 ID)``。每一步只接受兩邊都唯一的。"""

    def times(n: Any) -> Any:
        ranges = [n.range] if isinstance(n, Unit) and n.range else getattr(n, "ranges", [])
        return tuple((r.start_ms, r.end_ms) for r in ranges) or None

    keys: list[Callable[[Any], Any]] = [
        lambda n: (n.id, n.raw),
        lambda n: strip_enum(n.raw) or None,
        lambda n: one_line(n.title) or None,
        times,
        lambda n: n.id,
    ]
    ids: dict[str, str] = {}
    unsure: list[str] = []
    left, right = list(old), list(new)
    for step, key in enumerate(keys):
        a, b = Counter(map(key, left)), Counter(map(key, right))
        target = {key(n): n.id for n in right}
        hit = {n.id: target[k] for n in left if (k := key(n)) is not None and a[k] == b[k] == 1}
        ids |= hit
        if step == len(keys) - 1:
            unsure = list(hit)
        left = [n for n in left if n.id not in hit]
        right = [n for n in right if n.id not in hit.values()]
    return ids, unsure


def _remap_outline_ids(project: Project, new: OutlineTree) -> list[tuple[str, str, list[str]]]:
    """docx 插入、刪除、調換單元或細項後 ID 會位移：先把舊專案裡的節點 ID 換成新大綱的 ID（原地修改），
    後面照 ID 沿用修改的步驟才不會套到別的內容。回傳要加進剪輯清單的 ``(code, message, refs)``。
    """
    old = project.outline
    assert old is not None
    ids: dict[str, str] = {}
    unsure: list[str] = []
    lost: list[str] = []

    known = {n.id for n in (*old.axes, *old.units, *(i for u in old.units for i in u.items))}
    taken = {k for s in (project.cutlist.segments if project.cutlist else []) for k in (s.unit_id, s.item_id)} | set(project.student.per_item)
    taken -= known

    def pair(olds: Sequence[Any], news: Sequence[Any], prefix: str) -> None:
        found, doubtful = _match_nodes(olds, news)
        ids.update(found)
        unsure.extend(doubtful)
        numbers = (n for n in count(_LOST_NO) if f"{prefix}{n:02d}" not in taken)
        for node in olds:
            if node.id not in found:
                ids[node.id] = f"{prefix}{next(numbers):02d}"
                lost.append(node.id)

    pair(old.axes, new.axes, "A")
    pair(old.units, new.units, "U")
    new_items = {u.id: u.items for u in new.units}
    for unit in old.units:
        pair(unit.items, new_items.get(ids[unit.id], []), f"{ids[unit.id]}-")

    names = {n.id: n.title for n in (*old.axes, *old.units, *(i for u in old.units for i in u.items))}
    issues: list[tuple[str, str, list[str]]] = []
    moved = [i for i in ids if ids[i] != i and i not in lost]

    def names_of(nodes: list[str], show: Callable[[str], str]) -> str:
        return "、".join(map(show, nodes[:8])) + ("…" if len(nodes) > 8 else "")

    if moved:
        text = names_of(moved, lambda i: f"「{one_line(names[i])}」{i}→{ids[i]}")
        issues.append(("OUTLINE_IDS_MOVED", f"大綱 docx 的編號有位移，你的勾選與修改已跟著內容移動，請核對：{text}", [ids[i] for i in moved]))
    if unsure:
        text = names_of(unsure, lambda i: f"{i}「{one_line(names[i])}」")
        issues.append(("OUTLINE_MATCH_UNSURE", f"這些節點的標題和時間都改了，只能依編號沿用你的勾選與修改，請核對：{text}", [ids[i] for i in unsure]))
    if lost:
        edited = {n.id for n in (*old.axes, *old.units, *(i for u in old.units for i in u.items)) if n.edited}
        lost.sort(key=lambda i: i not in edited)  # 改過的排前面，截斷時才看得到
        text = names_of(lost, lambda i: f"{i}「{one_line(names[i])}」{'（你改過）' if i in edited else ''}")
        message = f"新的大綱裡找不到這些節點，相關的勾選與學生版決定不再套用到其他內容，請核對：{text}；不會放回大綱，也不會輸出成單元或主軸短片；精簡版仍含這段內容"
        gone, cancelled = set(lost), False  # 這裡的候選還是舊 ID
        for c in project.highlights.candidates:
            manual = c.source != CandidateSource.HEURISTIC or c.user is not None
            if c.selected and manual and gone & {c.unit_id, c.item_id}:
                c.selected, cancelled = False, True  # 候選保留，可再勾回
        if cancelled:
            message += "；相關精華已取消勾選"
        issues.append(("OUTLINE_NODE_LOST", message, []))
    for node_id in unsure:  # 不確定是不是同一項：「保留」要重新決定，學生版才會提醒
        if project.student.per_item.get(node_id) == StudentItemChoice.KEEP:
            del project.student.per_item[node_id]
    per_item = project.student.per_item
    for item in (i for u in old.units for i in u.items):
        if item.id in lost and item.student_note is not None:
            if project.student.mode == StudentMode.CUT or item.id not in per_item:
                per_item[item.id] = StudentItemChoice.CUT
    if all(k == v for k, v in ids.items()):
        return issues

    fresh = {n.id for n in (*new.axes, *new.units, *(i for u in new.units for i in u.items))}

    def swap(node: Any, **extra: Any) -> Any:
        new_id = ids[node.id]
        return node.model_copy(update={"id": new_id, "no": int(new_id.rsplit("-", 1)[-1].lstrip("AU")), **extra})

    def rekey(table: dict[str, Any]) -> dict[str, Any]:
        # 早就不在舊大綱裡的 key 撞到新節點的 ID 時丟掉
        return {ids.get(k, k): v for k, v in table.items() if k in ids or k not in fresh}

    unit_nos = {u.no: swap(u).no for u in old.units}
    project.outline = old.model_copy(
        update={
            "axes": [swap(a, unit_nos=[unit_nos.get(n, n) for n in a.unit_nos]) for a in old.axes],
            "units": [swap(u, items=[swap(i) for i in u.items]) for u in old.units],
        }
    )
    for name in ("unit_clips", "axis_clips", "condensed", "highlights"):
        setattr(project.selections, name, rekey(getattr(project.selections, name)))
    project.student.per_item = rekey(project.student.per_item)
    names_by_key = {}
    for key, value in project.outputs.filename_overrides.items():
        kind, *rest = key.split(":")
        if rest and rest[0] in ids:
            key = ":".join([kind, ids[rest[0]], *rest[1:]])
        names_by_key[key] = value
    project.outputs.filename_overrides = names_by_key
    for node in (*(project.cutlist.segments if project.cutlist else []), *project.highlights.candidates):
        node.unit_id = ids.get(node.unit_id, node.unit_id)
        if node.item_id is not None:
            node.item_id = ids.get(node.item_id, node.item_id)
    for seg in project.cutlist.segments if project.cutlist else []:
        seg.axis_ids = [ids.get(a, a) for a in seg.axis_ids]
    for suggestion in project.suggestions:
        if suggestion.task == SuggestionTask.HIGHLIGHT:
            suggestion.target_id = ids.get(suggestion.target_id, suggestion.target_id)
    project.last_render = []  # 舊結果的 key 與章節標籤都是舊編號
    return issues


_EDITABLE: dict[type, tuple[str, ...]] = {
    Axis: ("title", "ranges", "unit_nos"),
    Unit: ("title", "range", "core"),
    Item: ("title", "ranges", "desc", "student_note"),
}
"""GUI 可以改的大綱欄位（docs/api.md：PATCH /api/outline/nodes）。"""


def _merge_nodes(old: Sequence[Any], new: Sequence[Any], docx_changed: bool, adopted: list[str]) -> list[Any]:
    """使用者改過的節點沿用修改後的欄位；新大綱裡已經沒有的節點不放回（段落由 ``build_cutlist`` 標 ORPHAN）。

    例外：docx 變了、使用者的細項沒有學生版編註而新版有，採用新版的編註，細項 ID 記進 ``adopted``。
    docx 沒變時 ``None`` 代表使用者清掉的，照舊沿用。
    """
    edited = {n.id: n for n in old if n.edited}
    result = []
    for node in new:
        mine = edited.get(node.id)
        if mine is not None:
            fields = {name: getattr(mine, name) for name in _EDITABLE[type(node)]}
            if docx_changed and isinstance(node, Item) and mine.student_note is None and node.student_note is not None:
                del fields["student_note"]
                adopted.append(node.id)
            node = node.model_copy(update={**fields, "edited": True})
        result.append(node)
    return sorted(result, key=lambda n: n.no)


def _merge_outline(
    old: OutlineTree | None, new: OutlineTree, duration_ms: int
) -> tuple[OutlineTree, list[str], list[str]]:
    """重新解析的大綱套上使用者的修改（``edited``），回傳 ``(大綱, 仍在大綱裡的改過節點 ID, 採用新編註的細項 ID)``。"""
    if old is None:
        return new, [], []
    old_nodes = [*old.axes, *old.units, *(i for u in old.units for i in u.items)]
    if not any(n.edited for n in old_nodes):
        return new, [], []
    docx_changed = old.source.sha1 != new.source.sha1
    adopted: list[str] = []

    def merge(mine: Sequence[Any], theirs: Sequence[Any]) -> list[Any]:
        return _merge_nodes(mine, theirs, docx_changed, adopted)

    old_items = {u.id: u.items for u in old.units}
    units = [u.model_copy(update={"items": merge(old_items.get(u.id, []), u.items)}) for u in merge(old.units, new.units)]
    merged = new.model_copy(update={"axes": merge(old.axes, new.axes), "units": units})
    merged.outline_issues = find_outline_issues(merged, duration_ms)
    present = {n.id for n in (*merged.axes, *merged.units, *(i for u in merged.units for i in u.items))}
    return merged, [n.id for n in old_nodes if n.edited and n.id in present], adopted


# ---------------------------------------------------------------------------
# 精華候選與錯字候選的合併
# ---------------------------------------------------------------------------


def allowed_segments(cutlist: Cutlist, selections: Selections) -> list[Segment]:
    """``selections.highlights`` 沒有取消的段落（規則同輸出規劃：單元、細項、所屬主軸全部取消都會排除）。"""
    chosen = selections.highlights

    def allowed(seg: Segment) -> bool:
        if seg.axis_ids and not any(chosen.get(a, True) for a in seg.axis_ids):
            return False
        return chosen.get(seg.unit_id, True) and (seg.item_id is None or chosen.get(seg.item_id, True))

    return [s for s in cutlist.segments if allowed(s)]


def _overlap_ratio(a: HighlightCandidate, b: HighlightCandidate) -> float:
    """兩個候選的實際範圍重疊占較短一方的比例。"""
    x, y = a.effective, b.effective
    shared = min(x.end_ms, y.end_ms) - max(x.start_ms, y.start_ms)
    return shared / max(1, min(x.duration_ms, y.duration_ms)) if shared > 0 else 0.0


def merge_highlights(project: Project, cues: Sequence[Cue]) -> HighlightsState:
    """依目前的大綱、剪輯清單與勾選重新產生精華候選，回傳新的 ``HighlightsState``（不修改 project）。

    - 只在 ``selections.highlights`` 沒有取消的段落裡挑，切點用專案的前後緩衝。
    - 使用者與 LLM 加入的候選、手動調整過切點的候選原樣保留；和它們大致重疊的新候選略過。
    - 新候選和舊的啟發式候選大致是同一段時，沿用 ID 與勾選；其餘從舊 ID 最大值往後編號。
    - 已經有舊候選時，新出現的候選只在總長不超過 ``max_ms`` 的範圍內依分數預設勾選。
    - ``order`` 只含勾選的候選：沒改過順序就依時間排，使用者排過的順序保留、新勾選的排在最後。
    """
    if project.outline is None or project.cutlist is None:
        raise ValueError("專案尚未分析完成，無法產生精華候選")
    settings = project.settings
    pool = project.cutlist.model_copy(update={"segments": allowed_segments(project.cutlist, project.selections)})
    fresh = build_highlight_candidates(project.outline, pool, cues, settings.highlights, snap=settings.snap)

    old = project.highlights.candidates
    kept = [_with_cues(c, cues) for c in old if c.source != CandidateSource.HEURISTIC or c.user is not None]
    reusable = [c for c in old if c.source == CandidateSource.HEURISTIC and c.user is None]
    next_no = max((int(c.id[1:]) for c in old if c.id[1:].isdigit()), default=0) + 1

    result = list(kept)
    added: list[HighlightCandidate] = []
    for candidate in fresh:
        if any(_overlap_ratio(candidate, k) >= _SAME_CANDIDATE_RATIO for k in kept):
            continue
        before = max(reusable, key=lambda c: _overlap_ratio(candidate, c), default=None)
        if before is not None and _overlap_ratio(candidate, before) >= _SAME_CANDIDATE_RATIO:
            reusable.remove(before)
            candidate = candidate.model_copy(update={"id": before.id, "selected": before.selected})
        else:
            candidate = candidate.model_copy(update={"id": f"H{next_no:03d}"})
            next_no += 1
            added.append(candidate)
        result.append(candidate)
    if old:
        new_ids = {c.id for c in added}
        room = settings.highlights.max_ms
        room -= sum(c.effective.duration_ms for c in result if c.selected and c.id not in new_ids)
        for candidate in sorted((c for c in added if c.selected), key=lambda c: -c.score):
            candidate.selected = candidate.effective.duration_ms <= room
            if candidate.selected:
                room -= candidate.effective.duration_ms
    result.sort(key=lambda c: (c.effective.start_ms, c.id))
    return HighlightsState(candidates=result, order=_highlight_order(project.highlights, result))


def _with_cues(candidate: HighlightCandidate, cues: Sequence[Cue]) -> HighlightCandidate:
    """依實際範圍更新保留候選的 ``cue_ids``（字幕檔可能換過）；範圍內沒有字幕時保留原值。"""
    span = candidate.effective
    inside = sorted(
        (c for c in cues if c.start_ms < span.end_ms and c.end_ms > span.start_ms), key=lambda c: (c.start_ms, c.end_ms)
    )
    return candidate.model_copy(update={"cue_ids": (inside[0].id, inside[-1].id)} if inside else {})


def _highlight_order(old: HighlightsState, candidates: Sequence[HighlightCandidate]) -> list[str]:
    starts = {c.id: c.effective.start_ms for c in old.candidates}
    previous = [starts.get(i, 0) for i in old.order]
    selected = [c.id for c in candidates if c.selected]  # 已依時間排序
    if previous == sorted(previous):
        return selected
    kept = [i for i in old.order if i in selected]
    return kept + [i for i in selected if i not in kept]


def _merge_typos(
    old: Sequence[TypoCandidate], fresh: Sequence[TypoCandidate], cues: Sequence[Cue]
) -> tuple[list[TypoCandidate], int]:
    """保留使用者決定過的與 LLM 加入的錯字，其餘換成新結果；ID 沿用。回傳 ``(候選, 對不上字幕而移除的決定數)``。"""
    index = {c.id: n for n, c in enumerate(cues)}

    def key(t: TypoCandidate) -> tuple[str, int, int, str]:
        return t.cue_id, t.char_start, t.char_end, t.original

    def still_there(t: TypoCandidate) -> bool:
        return t.cue_id in index and cues[index[t.cue_id]].text[t.char_start : t.char_end] == t.original

    result: dict[tuple[str, int, int, str], TypoCandidate] = {}
    dropped = 0
    for typo in old:
        decided = typo.decision != TypoDecision.PENDING
        if not decided and typo.source != TypoSource.LLM:
            continue
        if still_there(typo):
            result[key(typo)] = typo
        else:
            dropped += decided
    ids = {key(t): t.id for t in old}
    next_no = max((int(t.id[1:]) for t in old if t.id[1:].isdigit()), default=0) + 1
    for typo in fresh:
        if key(typo) in result:
            continue
        known = ids.get(key(typo))
        if known is None:
            known, next_no = f"T{next_no:03d}", next_no + 1
        result[key(typo)] = typo.model_copy(update={"id": known})
    return sorted(result.values(), key=lambda t: (index[t.cue_id], t.char_start, t.char_end)), dropped


# ---------------------------------------------------------------------------
# 規劃與時間預估
# ---------------------------------------------------------------------------


def _encoder_for(project: Project) -> EncoderChoice:
    """專案設定實際會用的編碼器（測速與預估用；渲染器自己會依設定再選一次）。"""
    encode = project.settings.encode
    wants_vt = encode.video_encoder != VideoEncoder.LIBX264
    vt_ok = wants_vt and videotoolbox_works(find_ffmpeg())
    choice = select_encoder(EnvReport(videotoolbox_ok=vt_ok), encode.video_encoder.value)
    if choice.name == "libx264":
        args = ("-c:v", "libx264", "-preset", encode.x264_preset, "-crf", str(encode.x264_crf))
        choice = EncoderChoice(choice.name, args)
    return choice


def _measure_speed(project: Project, video: Path, cache: Cache, cancel: CancelToken | None) -> None:
    """量一次重新編碼的速度並記在快取（每支影片、每種編碼參數一次）。量不到只影響時間預估，不算分析失敗。"""
    try:
        preferred = _encoder_for(project)
        choice: EncoderChoice | None = preferred
        while choice is not None:
            current = choice
            try:
                speed = _interruptible(lambda: benchmark_speed(video, current, cache), cancel)
            except FFmpegError:
                choice = choice.fallback
                continue
            speeds = cache.get_json(_SPEED_CACHE_NAME)
            speeds = speeds if isinstance(speeds, dict) else {}
            # 用設定選到的編碼器名稱記錄：這裡退回其他編碼器時，實際輸出也會退回
            cache.put_json(_SPEED_CACHE_NAME, {**speeds, preferred.name: speed})
            return
        log.warning("編碼測速失敗，時間預估改用預設值")
    except Cancelled:
        raise
    except Exception:
        log.warning("編碼測速失敗，時間預估改用預設值", exc_info=True)


def _cached_speed(cache: Cache | None, encoder: EncoderChoice) -> float | None:
    speeds = cache.get_json(_SPEED_CACHE_NAME) if cache else None
    speed = speeds.get(encoder.name) if isinstance(speeds, dict) else None
    return float(speed) if isinstance(speed, (int, float)) and speed > 0 else None


def _needs_remux(media: MediaInfo | None) -> bool:
    return media is not None and bool(set((media.format_name or "").split(",")) & REMUX_FORMATS)


def plan(project: Project, cues: list[Cue] | None = None) -> list[RenderSpec]:
    """``plan_outputs`` 加上關鍵影格（毫秒）與 ``est_seconds``。尚未分析時丟 ValueError。

    預估秒數只用快取的測速結果，不會在這裡執行編碼。影片檔不見時照樣規劃（切點不調整，``warnings`` 會說明）。
    ``cues`` 有給就不再讀字幕（``render_all`` 讓規劃和渲染用同一份）。
    """
    if cues is None:
        cues = load_cues(project)
    video = Path(project.inputs.video.path)
    cache = cache_for(video) if video.is_file() else None
    keyframes = keyframes_mod.list_keyframes(video, cache) if cache else None
    specs = plan_outputs(project, cues, keyframes)
    try:
        encoder = _encoder_for(project)
        context = RenderContext(
            project=project,
            cues=cues,
            bins=find_ffmpeg(),
            output_dir=Path(project.output_dir),
            work_dir=Path(project.output_dir) / WORK_DIRNAME,
            encoder=encoder,
            benchmark_speed=_cached_speed(cache, encoder),
        )
    except FFmpegNotFound:
        return specs
    for spec in specs:
        spec.est_seconds = estimate_render_seconds(spec, context)
        if project.media is not None and _needs_remux(context.project.media):
            # 來源容器只轉換一次（見 render_all），算在第一支
            media = project.media.model_copy(update={"format_name": "mov,mp4,m4a,3gp,3g2,mj2"})
            context.project = project.model_copy(update={"media": media})
    return specs


# ---------------------------------------------------------------------------
# 輸出
# ---------------------------------------------------------------------------


def select_specs(specs: Sequence[RenderSpec], keys: Sequence[str] | None) -> list[RenderSpec]:
    """依 ``keys`` 挑出要輸出的項目（維持規劃的順序）。有不存在的 key 或沒有任何項目時丟 ValueError。"""
    if keys is not None:
        unknown = sorted(set(keys) - {s.key for s in specs})
        if unknown:
            raise ValueError(f"沒有這些輸出項目：{'、'.join(unknown)}（可用：{'、'.join(s.key for s in specs)}）")
        specs = [s for s in specs if s.key in set(keys)]
    if not specs:
        raise ValueError("沒有可輸出的項目")
    return list(specs)


def is_confirmed(project: Project) -> bool:
    """剪輯清單已確認，而且確認後沒有再修改。"""
    return project.cutlist is not None and project.review.confirmed_hash == project_io.compute_confirm_hash(project)


def render_all(
    project: Project,
    keys: Sequence[str] | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> list[RenderResult]:
    """檢查確認 hash（不一致丟 ``ConfirmRequired``）→ ``plan_outputs`` → 逐支 ``render`` →
    chapters.txt、report.md、cutlist.json／csv。``keys`` 為 None 時輸出全部已啟用的成品。

    進度事件有 ``key`` 時是該支的比例，沒有 key 時是整體比例。取消時不丟例外：已完成的照常回傳，
    其餘是 ``status=cancelled``。單支失敗不影響其他支。清單類檔案附在最後一支完成的結果的 ``files``。
    """
    project = project.model_copy(update={"inputs": project.inputs.model_copy(deep=True)})
    cues = load_cues(project)  # SRT 換過的話會設 reanalyze_needed
    if project.reanalyze_needed:
        raise ConfirmRequired("字幕、大綱或分析參數改過，剪輯清單還是舊的結果；請先重新分析並確認後再輸出")
    if not is_confirmed(project):
        raise ConfirmRequired("尚未確認剪輯清單，或確認後又有修改；請先確認再輸出")
    video = _require_file("影片", project.inputs.video.path)
    changed_msg = f"來源影片的內容和分析時不同，請重新分析並確認後再輸出：{video}"
    if project_io.video_changed(project.inputs.video):
        raise ValueError(changed_msg)
    specs = select_specs(plan(project, cues), keys)
    output_dir = Path(project.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_root = output_dir / WORK_DIRNAME
    if work_root.is_symlink():  # 暫存檔會寫到、刪到別的地方
        raise ValueError(f"暫存資料夾不可以是符號連結：{work_root}")
    for source in (project.inputs.video, project.inputs.srt, project.inputs.outline):
        if not source.path or not work_root.exists():
            continue
        # 比對實際資料夾，不比對字串：macOS 的 realpath 不統一大小寫與 Unicode 正規化
        paths_ = (Path(os.path.abspath(source.path)), Path(os.path.realpath(source.path)))
        if any(os.path.exists(d) and os.path.samefile(d, work_root) for p in paths_ for d in (p, *p.parents)):
            raise ValueError(f"來源檔位於暫存資料夾之下，輸出會刪除來源：{source.path}")
    results: list[RenderResult] = []
    lock = _lock_output(output_dir)
    run_root: Path | None = None
    try:
        work_root.mkdir(exist_ok=True)
        if lock is not None:  # 沒鎖到（檔案系統不支援）就不清：可能是別的執行個體正在用
            _remove_crashed_runs(work_root)
        run_root = Path(tempfile.mkdtemp(prefix=_RUN_PREFIX, dir=work_root))
        (run_root / _RUN_MARKER).touch()
        try:
            extra = _render_sources(project, video, specs, run_root, on_progress, cancel)
        except Cancelled:
            extra = {}  # 下面的迴圈會把每一支標成取消
        bins = find_ffmpeg()
        for spec in specs:
            if cancel is not None and cancel.is_cancelled:
                results.append(
                    RenderResult(key=spec.key, status=RenderStatus.CANCELLED, error="已取消", finished_at=now_iso())
                )
                continue
            try:
                changed = project_io.video_changed(project.inputs.video)
            except OSError:
                changed = True
            if changed:
                results.append(
                    RenderResult(key=spec.key, status=RenderStatus.FAILED, error=changed_msg, finished_at=now_iso())
                )
                continue
            context = RenderContext(
                project=project,
                cues=cues,
                bins=bins,
                output_dir=output_dir,
                work_dir=run_root / spec.key.replace(":", "_"),
                extra=dict(extra),
            )
            results.append(render(spec, context, on_progress, cancel))
    finally:
        if run_root is not None:
            shutil.rmtree(run_root, ignore_errors=True)
        with suppress(OSError):
            work_root.rmdir()  # 還有別的東西就留著
        if lock is not None:
            os.close(lock)
    if any(r.status == RenderStatus.DONE for r in results):
        _write_summaries(project, results, output_dir)
    return results


def _lock_output(folder: Path) -> int | None:
    """鎖住輸出資料夾（跨程序；程式結束時自動釋放），避免 GUI 與 CLI 同時輸出時互相覆寫成品。

    回傳要關閉的 fd；平台或檔案系統不支援時回傳 None（不擋輸出）。
    """
    try:
        import fcntl
    except ImportError:  # Windows
        return None
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise ValueError(f"另一個輸出正在使用這個資料夾，請等它完成後再試：{folder}") from None
    except OSError:
        os.close(fd)
        return None
    return fd


def _remove_crashed_runs(work_root: Path) -> None:
    """刪掉先前當掉的輸出留下的暫存資料夾（只認有標記檔的；呼叫端要先拿到鎖）。"""
    for folder in work_root.glob(f"{_RUN_PREFIX}*"):
        if not folder.is_symlink() and (folder / _RUN_MARKER).is_file():
            shutil.rmtree(folder, ignore_errors=True)


def _render_sources(
    project: Project,
    video: Path,
    specs: Sequence[RenderSpec],
    work_root: Path,
    on_progress: ProgressCallback | None,
    cancel: CancelToken | None,
) -> dict[str, object]:
    """準備 ``RenderContext.extra``：共用快取；seek 不精確的來源（ts 等）先轉成 mp4 一次，讓每一支共用。"""
    cache = cache_for(video)
    shared: dict[str, object] = {"cache": cache, "keyframes_ms": keyframes_mod.list_keyframes(video, cache)}
    media = project.media
    if len(specs) < 2 or media is None or not _needs_remux(media):
        return shared
    work_root.mkdir(parents=True, exist_ok=True)
    target = work_root / "source.mp4"
    target.unlink(missing_ok=True)
    audio = ["-map", "0:a:0"] if media.acodec else []
    if media.acodec and media.acodec not in MP4_COPY_AUDIO:
        bitrate = project.settings.encode.audio_bitrate or AUDIO_BITRATE
        codecs = ["-c:v", "copy", "-c:a", "aac", "-b:a", bitrate, "-ar", "48000"]
    else:
        codecs = ["-c", "copy"]
    tag = ["-tag:v", "hvc1"] if media.vcodec == "hevc" else []
    args = ["-y", "-loglevel", "error", "-i", str(video), "-map", "0:V:0", *audio, *codecs, *tag]
    args += ["-map_metadata", "-1", "-f", "mp4", str(target)]
    message = "轉換來源容器（只做一次，所有輸出共用）"
    try:
        run_ffmpeg(args, media.duration_ms or None, scaled(on_progress, 0.0, _REMUX_WEIGHT, message), cancel)
        frames = keyframes_mod.list_frame_times_us(target)
        source_frames = keyframes_mod.list_frame_times_us(video, cache)
        if frames and source_frames and abs(frames[0] - source_frames[0]) < 1000:
            keys = keyframes_mod.list_keyframes(target)
            return {"source": str(target), "keyframes_ms": keys, "frame_times_us": frames}
        log.warning("轉換後的時間軸和來源不同，改由每一支輸出各自轉換")
    except (FFmpegError, ValueError):
        log.warning("來源容器轉換失敗，改由每一支輸出各自轉換", exc_info=True)
    target.unlink(missing_ok=True)
    return shared


def merge_results(previous: Sequence[RenderResult], results: Sequence[RenderResult]) -> list[RenderResult]:
    """以 key 合併先前仍有效的輸出與本次輸出（不修改傳入清單）。

    未在本次輸出的 key，若先前狀態為完成且影片檔仍存在則保留；
    本次輸出的 key（無論完成、失敗或取消）一律以最新結果覆蓋。
    """
    current = {r.key for r in results}
    earlier = [
        r
        for r in previous
        if r.key not in current
        and r.status == RenderStatus.DONE
        and any(f.kind == FileKind.VIDEO and os.path.isfile(f.path) for f in r.files)
    ]
    return [*earlier, *results]


def _write_summaries(project: Project, results: list[RenderResult], output_dir: Path) -> None:
    """寫 chapters.txt、report.md、cutlist.json、cutlist.csv。寫不出來（例如 CSV 正被 Excel 開著）只加警告。"""
    assert project.outline is not None and project.cutlist is not None
    outline, cutlist = project.outline, project.cutlist
    owner = next(r for r in reversed(results) if r.status == RenderStatus.DONE)
    # 只重新輸出其中幾支時，先前輸出、檔案還在的結果仍然有效（精簡版章節要靠它的實測對應）
    known = merge_results(project.last_render, results)
    chapters = output_dir / CHAPTERS_FILENAME
    # 精簡版有啟用但這次沒有它的實測值時，不要用只有原始影片時間的版本蓋掉先前的檔案
    has_condensed = any(r.key == "condensed" and r.status == RenderStatus.DONE and r.measured for r in known)
    wants_condensed = project.outputs.products[Product.CONDENSED].enabled
    keep_chapters = wants_condensed and not has_condensed and chapters.is_file()

    def write_cutlist_json(path: Path) -> None:
        project_io.atomic_write_text(path, cutlist.model_dump_json(indent=2) + "\n")

    writers: list[tuple[FileKind, Path, Callable[[Path], None]]] = [
        (FileKind.CUTLIST_JSON, output_dir / CUTLIST_JSON_FILENAME, write_cutlist_json),
        (FileKind.CUTLIST_CSV, output_dir / CUTLIST_CSV_FILENAME, lambda p: export_csv(cutlist, outline, p)),
        (FileKind.REPORT, output_dir / REPORT_FILENAME, lambda p: write_report(project, known, p)),
    ]
    if not keep_chapters:
        writers.insert(0, (FileKind.CHAPTERS, chapters, lambda p: write_chapters(known, outline, p)))
    files, warnings = list(owner.files), list(owner.warnings)
    for kind, path, write in writers:
        if is_input_file(project, path):
            warnings.append(f"沒有寫入 {path.name}：會覆寫來源檔")
            continue
        try:
            write(path)
            files.append(OutputFile(path=str(path), kind=kind, size=path.stat().st_size))
        except OSError as exc:
            warnings.append(f"無法寫入 {path.name}：{exc}")
    owner.files, owner.warnings = files, warnings


# ---------------------------------------------------------------------------
# 伺服器用的 facade
# ---------------------------------------------------------------------------


class DefaultFacade:
    """``PipelineFacade`` 的正式實作（T30）。沒有自己的狀態，可以在多個執行緒同時使用。"""

    def env(self) -> EnvReport:
        return env_report()

    def load_cues(self, project: Project) -> list[Cue]:
        return load_cues(project)

    def analyze(self, project: Project, on_progress: ProgressCallback, cancel: CancelToken) -> Project:
        return analyze(project, on_progress, cancel)

    def plan(self, project: Project) -> list[RenderSpec]:
        return plan(project)

    def estimate(self, project: Project) -> LengthEstimates:
        return estimate_lengths(project)

    def peaks(
        self, project: Project, on_progress: ProgressCallback | None = None, cancel: CancelToken | None = None
    ) -> PeaksFile:
        video = _require_file("影片", project.inputs.video.path)
        cache = cache_for(video)
        (on_progress or noop_progress)(Progress(0.0, "計算波形"))
        with _exclusive_scan(cache, cancel):
            ready = load_peaks(cache)
            if ready is not None:  # 等待期間分析已經算好
                return ready
            return scan_audio(video, project.settings.silence, cache, on_progress, cancel)[0]

    def render(
        self, project: Project, keys: Sequence[str] | None, on_progress: ProgressCallback, cancel: CancelToken
    ) -> list[RenderResult]:
        return render_all(project, keys, on_progress, cancel)
