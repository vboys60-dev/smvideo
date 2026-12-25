"""剪輯清單建構器（T20 擁有，PLAN 3.4、3.5）。

流程（``build_cutlist``）：

1. **段落**：每個細項的每段時間範圍產生一個 Segment；單元底下沒有任何有時間的細項時，改用單元範圍
   （``item_id=None``、``range_index=0``）。``outline`` 是大綱原始時間，吸附時先裁到 ``[0, 影片長度]``，
   再用 ``snap.snap_span(..., limit_ms=影片長度)`` 吸附到句子邊界並加緩衝。
2. **重疊**（PLAN 3.5、Q2）：依吸附後的起點排序，相鄰兩段 A、B 在 ``A.end > B.start`` 時，重疊區 R 內的每一句
   判給大綱原始範圍和它交集較多的一段（平手給較早的一段）；實作上是在 R 內的句子之間找一個分界，讓「判給 A 的句子
   交集差」總和最大，所以結果一定是「前面幾句給 A、後面給 B」。分界點是兩組句子之間空白的中點，
   ``A.snapped.end == B.snapped.start``。R 內有字幕時兩段都加 ``OVERLAP_TRIMMED``、記 ``overlap``，並記 Issue
   ``OVERLAP_ASSIGNED``；R 內沒有字幕（只是緩衝相碰）時直接取中點，不加旗標。一段完全包含另一段時不裁切，
   兩段都標 ``PENDING_REVIEW``（Issue ``OVERLAP_CONTAINED``，待確認）。
3. **空檔**：``[0, 影片長度]`` 扣掉所有（非孤兒）段落 ``effective`` 的聯集（使用者手動調整優先，否則為 ``snapped``）。含字幕者建成 Gap（附字幕原文）；
   不含字幕的空檔不建 Gap（交給靜音處理），長於「前後緩衝＋0.5 秒」者另記一筆 info Issue ``GAP_NO_CUES``。
4. **刪除候選**：靜音（扣掉 ``keep_ms``、扣掉句子、不足 300ms 捨棄）＋ ``disfluency`` 的口誤重來、重複、離題。
   口誤／離題的範圍擴大到所在句子組（相接的 cue 一起刪），使切點不會落在句子中間；範圍完全相同的候選合併成一筆。
   全部依時間重新編號 ``R0001`` 起（T14 兩個偵測器的暫用 ID 會撞號）。
5. **比對**：``match.judge_match(title + "\\n" + desc + "\\n" + unit.core, 段落內字幕, 全部字幕, glossary)``；
   ``mismatch_suspect`` 時加 ``MISMATCH_SUSPECT``＋``PENDING_REVIEW`` 並記待確認 Issue。
6. **學生版**：有 ``student_note`` 的細項其 Segment 加 ``STUDENT_NOTE``。

重新分析（``prev`` 有值）時的合併規則：

- Segment 依 ``(unit_id, item_id, range_index)`` 對應，沿用舊 ID；新出現的段落從舊 ID 最大值往後編號。
- ``locked`` 的舊 Segment 整筆保留（不參與重疊處理；和它重疊的段落記 info Issue ``OVERLAP_LOCKED``）。
- 沒有 locked 的舊 Segment 以新結果取代，但保留 ``note``，以及使用者或 LLM 給的比對結果（``match.method`` 不是
  ``heuristic``）。``locked=false`` 代表「交給分析決定」，所以 ``user`` 不保留。
- 對應節點（或該段時間）已不存在的舊 Segment 保留並加 ``ORPHAN``，不參與重疊與空檔計算。
- Gap 依時間交集對應舊 Gap，沿用 ID 與使用者做過的決定；舊的已決定 Gap 不再存在時記 info Issue。
- Removal：手動新增的（``source=user``）與使用者做過決定的整筆保留；其餘依（種類、範圍）對應沿用 ID。
- Issue 每次重新產生（``I001`` 起）。

``apply_edit`` 套用伺服器的 PATCH／POST；需要字幕才能判斷的部分（``MID_CUE_MANUAL``、``cue_ids``、
手動刪除的原文）由 ``refresh_with_cues`` 處理，伺服器在 ``apply_edit`` 之後呼叫它。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter

from smartcut.core.disfluency import detect_offtopic, detect_restarts, same_sentence
from smartcut.core.glossary import Glossary, load_glossary
from smartcut.core.intervals import subtract, union
from smartcut.core.match import judge_match
from smartcut.core.models import (
    Cue,
    Cutlist,
    Decision,
    EditOp,
    Flag,
    Gap,
    GapDecision,
    GapEditOp,
    GapPatch,
    Issue,
    IssueSeverity,
    Item,
    MatchMethod,
    MatchResult,
    MatchVerdict,
    MediaInfo,
    OutlineIssueKind,
    OutlineTree,
    OverlapInfo,
    OverlapSide,
    ParseWarningCode,
    Removal,
    RemovalAddOp,
    RemovalEditOp,
    RemovalKind,
    RemovalPatch,
    RemovalSource,
    Segment,
    SegmentEditOp,
    SegmentPatch,
    SentenceGroup,
    Settings,
    Span,
    Unit,
)
from smartcut.core.naming import cn_number, one_line
from smartcut.core.snap import assert_no_mid_cue, build_groups, snap_span
from smartcut.core.timecode import format_clock, format_hms

GENERATOR_VERSION = "1.0.0"

MIN_SILENCE_REMOVAL_MS = 300
"""靜音扣掉保留空間與句子後，短於這個長度的片段捨棄。"""
SILENCE_CONFIDENCE = 0.95
GAP_IGNORE_EXTRA_MS = 500
"""不含字幕的空檔短於「前緩衝＋後緩衝＋這個值」時直接忽略（PLAN 3.5）。"""
MAX_GAP_TEXT_CUES = 400
"""Gap.text 最多串接幾句（避免極端情況下字串過大）。"""

_KIND_ORDER = {RemovalKind.SILENCE: 0, RemovalKind.RESTART: 1, RemovalKind.REPEAT: 2, RemovalKind.OFFTOPIC: 3, RemovalKind.MANUAL: 4}
_FLAG_ORDER = {f: i for i, f in enumerate(Flag)}
_EDIT_OP = TypeAdapter(EditOp)

SegKey = tuple[str, str | None, int]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sorted_flags(flags: Iterable[Flag]) -> list[Flag]:
    return sorted(set(flags), key=lambda f: _FLAG_ORDER[f])


def _seg_key(seg: Segment) -> SegKey:
    return (seg.unit_id, seg.item_id, seg.range_index)


def _id_no(id_: str, prefix: str) -> int:
    m = re.fullmatch(re.escape(prefix) + r"(\d+)", id_)
    return int(m.group(1)) if m else 0


def _next_no(ids: Iterable[str], prefix: str) -> int:
    return max((_id_no(i, prefix) for i in ids), default=0) + 1


def _cues_in(span: Span, cues: Sequence[Cue]) -> list[Cue]:
    """和 ``span`` 有正長度交集的 cue（``cues`` 已依起點排序）。"""
    return [c for c in cues if c.end_ms > span.start_ms and c.start_ms < span.end_ms]


def _unit_label(unit: Unit) -> str:
    return f"第{cn_number(unit.no)}單元"


def _node_label(unit: Unit | None, item: Item | None, fallback: str = "") -> str:
    if unit is None:
        return fallback
    if item is None:
        return f"{_unit_label(unit)}「{one_line(unit.title)}」"
    return f"{_unit_label(unit)}細項 {item.no}「{one_line(item.title)}」"


def _span_hms(span: Span) -> str:
    return f"{format_hms(span.start_ms)}–{format_hms(span.end_ms)}"


def _span_clock(span: Span) -> str:
    return f"{format_clock(span.start_ms)}–{format_clock(span.end_ms)}"


def _duration_of(outline: OutlineTree, cues: Sequence[Cue], media: MediaInfo | None) -> int:
    if media is not None and media.duration_ms > 0:
        return media.duration_ms
    ends = [c.end_ms for c in cues]
    for unit in outline.units:
        if unit.range is not None:
            ends.append(unit.range.end_ms)
        ends.extend(r.end_ms for it in unit.items for r in it.ranges)
    return max(ends, default=0)


class _Issues:
    """依序產生 Issue（``I001`` 起）。"""

    def __init__(self, start_no: int = 1) -> None:
        self.items: list[Issue] = []
        self._no = start_no

    def add(self, severity: IssueSeverity, code: str, message: str, refs: Iterable[str] = ()) -> Issue:
        issue = Issue(id=f"I{self._no:03d}", severity=severity, code=code, message=message, refs=list(dict.fromkeys(refs)))
        self._no += 1
        self.items.append(issue)
        return issue


# ---------------------------------------------------------------------------
# 1. 段落草稿與吸附
# ---------------------------------------------------------------------------


@dataclass(eq=False)
class _Draft:
    key: SegKey
    unit: Unit
    item: Item | None
    axis_ids: list[str]
    outline: Span
    start: int
    end: int
    flags: set[Flag] = field(default_factory=set)
    overlaps: list[tuple[_Draft, Span, int, OverlapSide]] = field(default_factory=list)
    locked: bool = False  # 對應到 locked 的舊 Segment：不參與重疊處理，最後以舊 Segment 取代
    seg_id: str = ""

    @property
    def label(self) -> str:
        return _node_label(self.unit, self.item)


def _axis_ids_for(outline: OutlineTree, unit: Unit, span: Span) -> list[str]:
    """包含此單元、而且主軸時間和段落大綱時間有交集（主軸沒有時間時只看單元）的主軸。"""
    out = []
    for axis in outline.axes:
        if unit.no not in axis.unit_nos:
            continue
        if not axis.ranges or any(r.start_ms < span.end_ms and span.start_ms < r.end_ms for r in axis.ranges):
            out.append(axis.id)
    return out


def _make_drafts(
    outline: OutlineTree, groups: Sequence[SentenceGroup], settings: Settings, duration: int, issues: _Issues
) -> list[_Draft]:
    pre, post = settings.snap.pre_pad_ms, settings.snap.post_pad_ms
    drafts: list[_Draft] = []

    def add(unit: Unit, item: Item | None, index: int, rng: Span) -> None:
        orig = Span(start_ms=rng.start_ms, end_ms=rng.end_ms)
        lo, hi = min(orig.start_ms, duration), min(orig.end_ms, duration)
        snapped = snap_span(Span(start_ms=lo, end_ms=hi), groups, pre, post, limit_ms=duration)
        d = _Draft(
            key=(unit.id, item.id if item else None, index),
            unit=unit,
            item=item,
            axis_ids=_axis_ids_for(outline, unit, orig),
            outline=orig,
            start=snapped.start_ms,
            end=snapped.end_ms,
        )
        if item is not None and item.student_note:
            d.flags.add(Flag.STUDENT_NOTE)
        if item is not None and unit.range is not None and (
            orig.start_ms < unit.range.start_ms or orig.end_ms > unit.range.end_ms
        ):
            d.flags.add(Flag.OUT_OF_UNIT_RANGE)
        drafts.append(d)

    for unit in outline.units:
        timed = [it for it in unit.items if it.ranges]
        for item in unit.items:
            if not item.ranges:
                issues.add(
                    IssueSeverity.WARN,
                    "ITEM_NO_TIME",
                    f"{_node_label(unit, item)}沒有時間，未產生段落。",
                    [item.id],
                )
        if timed:
            for item in timed:
                for i, rng in enumerate(item.ranges):
                    add(unit, item, i, rng)
        elif unit.range is not None:
            add(unit, None, 0, unit.range)
        else:
            issues.add(
                IssueSeverity.WARN,
                "ITEM_NO_TIME",
                f"{_node_label(unit, None)}與其細項都沒有時間，未產生段落。",
                [unit.id],
            )
    return drafts


# ---------------------------------------------------------------------------
# 2. 重疊處理
# ---------------------------------------------------------------------------


@dataclass
class _OverlapEvent:
    a: _Draft
    b: _Draft
    original: Span
    boundary: int
    n_a: int
    n_b: int
    reason: str


def _inter(span: Span, lo: int, hi: int) -> int:
    return max(0, min(span.end_ms, hi) - max(span.start_ms, lo))


def _resolve_pair(a: _Draft, b: _Draft, groups: Sequence[SentenceGroup]) -> _OverlapEvent | None:
    """依 PLAN 3.5 裁切 a、b（``a.start <= b.start``、``a.end > b.start``、互不包含）。"""
    r_lo, r_hi = b.start, a.end
    inside = [g for g in groups if g.start_ms >= r_lo and g.end_ms <= r_hi and g.end_ms > g.start_ms]
    if not inside:
        boundary = (r_lo + r_hi) // 2
        a.end = b.start = boundary
        if a.outline.end_ms > b.outline.start_ms:
            original = Span(start_ms=r_lo, end_ms=r_hi)
            a.overlaps.append((b, original, boundary, OverlapSide.SELF))
            b.overlaps.append((a, original, boundary, OverlapSide.OTHER))
        return None
    diffs = [_inter(a.outline, g.start_ms, g.end_ms) - _inter(b.outline, g.start_ms, g.end_ms) for g in inside]
    # 前 k 句給 a、其餘給 b：取 Σ_{j<k} diff_j 最大的 k；平手取較大的 k（判給較早的一段）
    best_k, best, acc = 0, 0, 0
    for k, d in enumerate(diffs, 1):
        acc += d
        if acc >= best:
            best_k, best = k, acc
    if best_k > 0:
        lo = inside[best_k - 1].end_ms
    else:
        before = [g.end_ms for g in groups if g.end_ms <= r_lo]
        lo = max([a.start, *before[-1:]])
    if best_k < len(inside):
        hi = inside[best_k].start_ms
    else:
        after = [g.start_ms for g in groups if g.start_ms >= r_hi]
        hi = min([b.end, *after[:1]])
    boundary = (lo + hi) // 2
    original = Span(start_ms=r_lo, end_ms=r_hi)
    tie = all(d == 0 for d in diffs)
    a.end = b.start = boundary
    dur_a = sum(g.end_ms - g.start_ms for g in inside[:best_k])
    dur_b = sum(g.end_ms - g.start_ms for g in inside[best_k:])
    side_a = OverlapSide.SELF if dur_a >= dur_b else OverlapSide.OTHER
    side_b = OverlapSide.OTHER if side_a is OverlapSide.SELF else OverlapSide.SELF
    a.flags.add(Flag.OVERLAP_TRIMMED)
    b.flags.add(Flag.OVERLAP_TRIMMED)
    a.overlaps.append((b, original, boundary, side_a))
    b.overlaps.append((a, original, boundary, side_b))
    reason = "兩段交集相同，平手判給較早的一段" if tie else "依大綱原始範圍交集較多者分配"
    return _OverlapEvent(a, b, original, boundary, best_k, len(inside) - best_k, reason)


def _resolve_overlaps(
    drafts: list[_Draft], groups: Sequence[SentenceGroup]
) -> tuple[list[_OverlapEvent], list[tuple[_Draft, _Draft]]]:
    active = sorted(
        (d for d in drafts if not d.locked and d.end > d.start),
        key=lambda d: (d.start, d.end, d.outline.start_ms, d.unit.no, d.item.no if d.item else 0, d.key[2]),
    )
    events: list[_OverlapEvent] = []
    contained: list[tuple[_Draft, _Draft]] = []
    for a, b in zip(active, active[1:]):
        if a.end <= b.start or b.start < a.start:  # 後者：前一對裁切後順序已交錯（多段交疊），留給最後的檢查
            continue
        if (a.start <= b.start and a.end >= b.end) or (b.start <= a.start and b.end >= a.end):
            a.flags.add(Flag.PENDING_REVIEW)
            b.flags.add(Flag.PENDING_REVIEW)
            contained.append((a, b))
            continue
        ev = _resolve_pair(a, b, groups)
        if ev is not None:
            events.append(ev)
    return events, contained


# ---------------------------------------------------------------------------
# 3. 空檔
# ---------------------------------------------------------------------------


def _build_gaps(
    segments: Sequence[Segment],
    cues: Sequence[Cue],
    duration: int,
    settings: Settings,
    prev: Cutlist | None,
    issues: _Issues,
) -> list[Gap]:
    live = [s for s in segments if Flag.ORPHAN not in s.flags]
    holes = subtract([Span(start_ms=0, end_ms=duration)], [s.effective for s in live])
    ignore_ms = settings.snap.pre_pad_ms + settings.snap.post_pad_ms + GAP_IGNORE_EXTRA_MS
    fresh: list[Gap] = []
    for hole in holes:
        inside = _cues_in(hole, cues)
        if not inside:
            if hole.duration_ms >= ignore_ms:
                issues.add(
                    IssueSeverity.INFO,
                    "GAP_NO_CUES",
                    f"{_span_clock(hole)}（{hole.duration_ms / 1000:.1f} 秒）沒有被大綱涵蓋、也沒有字幕，交給靜音處理。",
                )
            continue
        prev_seg = max((s for s in live if s.effective.end_ms <= hole.start_ms), key=lambda s: (s.effective.end_ms, s.effective.start_ms), default=None)
        next_seg = min((s for s in live if s.effective.start_ms >= hole.end_ms), key=lambda s: (s.effective.start_ms, s.effective.end_ms), default=None)
        fresh.append(
            Gap(
                id="",
                span=hole,
                cue_ids=[c.id for c in inside],
                text="\n".join(c.text for c in inside[:MAX_GAP_TEXT_CUES]),
                prev_seg=prev_seg.id if prev_seg else None,
                next_seg=next_seg.id if next_seg else None,
            )
        )

    old_gaps = list(prev.gaps) if prev else []
    used: set[str] = set()
    next_no = _next_no((g.id for g in old_gaps), "G")
    # 依交集長度由大到小配對舊 Gap
    pairs = sorted(
        (
            (_inter(new.span, old.span.start_ms, old.span.end_ms), i, j)
            for i, new in enumerate(fresh)
            for j, old in enumerate(old_gaps)
        ),
        key=lambda t: (-t[0], t[1], t[2]),
    )
    match: dict[int, Gap] = {}
    for overlap, i, j in pairs:
        if overlap <= 0:
            break
        old = old_gaps[j]
        if i in match or old.id in used:
            continue
        match[i] = old
        used.add(old.id)
    for i, gap in enumerate(fresh):
        old = match.get(i)
        if old is not None:
            gap.id = old.id
            gap.decision = old.decision
            # 空檔超出舊範圍（新露出的字幕）時，舊決定不適用，重設為待定讓使用者重選
            if (gap.span.start_ms < old.span.start_ms or gap.span.end_ms > old.span.end_ms) and old.decision is not GapDecision.PENDING:
                gap.decision = GapDecision.PENDING
                issues.add(
                    IssueSeverity.INFO,
                    "GAP_RESET",
                    f"空檔 {old.id} 範圍擴大（{_span_clock(gap.span)}），原本的決定「{old.decision}」已重設為待定，請重新選擇。",
                    [old.id],
                )
        else:
            gap.id = f"G{next_no:03d}"
            next_no += 1
    for old in old_gaps:
        if old.id not in used and old.decision is not GapDecision.PENDING:
            issues.add(
                IssueSeverity.INFO,
                "GAP_DROPPED",
                f"空檔 {old.id}（{_span_clock(old.span)}）重新分析後已不存在（已被大綱涵蓋），原本的決定「{old.decision}」不再適用。",
                [old.id],
            )
    fresh.sort(key=lambda g: g.span.start_ms)
    return fresh


# ---------------------------------------------------------------------------
# 4. 刪除候選
# ---------------------------------------------------------------------------


def _silence_removals(silences: Sequence[Span], groups: Sequence[SentenceGroup], settings: Settings, duration: int) -> list[Removal]:
    keep = settings.silence.keep_ms
    half_lo, half_hi = keep // 2, keep - keep // 2
    speech = [Span(start_ms=g.start_ms, end_ms=g.end_ms) for g in groups]
    out: list[Removal] = []
    for raw in union(silences):
        start, end = max(raw.start_ms, 0), min(raw.end_ms, duration) if duration else raw.end_ms
        if end <= start:
            continue
        core_lo, core_hi = start + half_lo, end - half_hi
        if core_hi - core_lo < MIN_SILENCE_REMOVAL_MS:
            continue
        pieces = subtract([Span(start_ms=core_lo, end_ms=core_hi)], speech)
        trimmed = len(pieces) != 1 or pieces[0].start_ms != core_lo or pieces[0].end_ms != core_hi
        for piece in pieces:
            if piece.duration_ms < MIN_SILENCE_REMOVAL_MS:
                continue
            reason = (
                f"靜音 {(end - start) / 1000:.1f} 秒（{settings.silence.noise_db:g}dB 以下），"
                f"保留前後各 {half_lo / 1000:.2f} 秒"
                + ("，避開字幕" if trimmed else "")
                + f"，刪除 {piece.duration_ms / 1000:.1f} 秒。"
            )
            out.append(
                Removal(
                    id="",
                    kind=RemovalKind.SILENCE,
                    span=piece,
                    reason=reason,
                    confidence=SILENCE_CONFIDENCE,
                    source=RemovalSource.SILENCEDETECT,
                )
            )
    return out


def _heuristic_removals(cues: Sequence[Cue], groups: Sequence[SentenceGroup], settings: Settings) -> list[Removal]:
    by_id = {c.id: c for c in cues}
    group_of = {cid: g for g in groups for cid in g.cue_ids}
    raw = detect_restarts(cues, settings.heuristics) + detect_offtopic(cues, settings.heuristics)
    merged: dict[tuple[int, int], Removal] = {}
    order: list[tuple[int, int]] = []
    for r in raw:
        gs = {id(group_of[c]): group_of[c] for c in r.cue_ids if c in group_of}
        if gs:
            lo = min(g.start_ms for g in gs.values())
            hi = max(g.end_ms for g in gs.values())
            ids = [cid for g in sorted(gs.values(), key=lambda g: g.start_ms) for cid in g.cue_ids]
        else:
            lo, hi, ids = r.span.start_ms, r.span.end_ms, list(r.cue_ids)
        extra = [cid for cid in ids if cid not in r.cue_ids]
        if r.kind in (RemovalKind.RESTART, RemovalKind.REPEAT) and any(
            same_sentence(by_id[a].text, by_id[b].text) for a in r.cue_ids for b in extra if a in by_id and b in by_id
        ):
            continue  # 重講的那句和這句相接，擴大到整組會兩句都刪掉
        reason = r.reason
        if extra:
            reason += f"（{'、'.join(extra)} 和這句時間相接或重疊，同屬一句，一併刪除。）"
        cand = r.model_copy(
            update={
                "span": Span(start_ms=lo, end_ms=hi),
                "cue_ids": ids,
                "removed_text": "\n".join(by_id[c].text for c in ids if c in by_id) or r.removed_text,
                "reason": reason,
            }
        )
        key = (lo, hi)
        if key in merged:
            old = merged[key]
            keep, other = (old, cand) if old.confidence >= cand.confidence else (cand, old)
            merged[key] = keep.model_copy(update={"reason": keep.reason + " " + other.reason})
        else:
            merged[key] = cand
            order.append(key)
    return [merged[k] for k in order]


def _removal_sort_key(r: Removal) -> tuple[int, int, int]:
    return (r.span.start_ms, r.span.end_ms, _KIND_ORDER[r.kind])


def _merge_removals(fresh: list[Removal], prev: Cutlist | None) -> list[Removal]:
    fresh.sort(key=_removal_sort_key)
    if prev is None:
        return [r.model_copy(update={"id": f"R{i:04d}"}) for i, r in enumerate(fresh, 1)]
    old_all = list(prev.removals)

    def user_owned(r: Removal) -> bool:
        return r.source is RemovalSource.USER or r.kind is RemovalKind.MANUAL or r.decision is not Decision.PENDING

    kept = [r.model_copy(deep=True) for r in old_all if user_owned(r)]
    candidates = [r for r in old_all if not user_owned(r)]
    used: set[str] = set()
    next_no = _next_no((r.id for r in old_all), "R")

    def find_old(r: Removal, pool: Sequence[Removal]) -> Removal | None:
        free = [o for o in pool if o.id not in used and o.kind is r.kind]
        for o in free:
            if (o.span.start_ms, o.span.end_ms) == (r.span.start_ms, r.span.end_ms) or (r.cue_ids and o.cue_ids == r.cue_ids):
                return o
        # 靜音參數改過、或使用者改過範圍時，範圍會略有不同：取交集最大者
        near = [o for o in free if r.kind is RemovalKind.SILENCE or o.source is RemovalSource.USER]
        if near:
            best = max(near, key=lambda o: _inter(o.span, r.span.start_ms, r.span.end_ms), default=None)
            if best is not None and _inter(best.span, r.span.start_ms, r.span.end_ms) > 0:
                return best
        return None

    out: list[Removal] = list(kept)
    for r in fresh:
        old = find_old(r, kept)
        if old is not None:  # 使用者已做過決定的同一筆：保留舊的
            used.add(old.id)
            continue
        old = find_old(r, candidates)
        if old is not None:
            used.add(old.id)
            out.append(r.model_copy(update={"id": old.id}))
        else:
            out.append(r.model_copy(update={"id": f"R{next_no:04d}"}))
            next_no += 1
    out.sort(key=_removal_sort_key)
    return out


# ---------------------------------------------------------------------------
# 5. 段落合併與比對
# ---------------------------------------------------------------------------


def _item_text(unit: Unit, item: Item | None) -> str:
    if item is None:
        return f"{unit.title}\n{unit.core or ''}"
    return f"{item.title}\n{item.desc}\n{unit.core or ''}"


def _match_flags(flags: set[Flag], match: MatchResult) -> set[Flag]:
    if match.verdict is MatchVerdict.MISMATCH_SUSPECT:
        return flags | {Flag.MISMATCH_SUSPECT, Flag.PENDING_REVIEW}
    return flags


def _assign_ids(drafts: list[_Draft], prev: Cutlist | None) -> None:
    prev_ids: dict[SegKey, str] = {}
    for s in prev.segments if prev else []:
        prev_ids.setdefault(_seg_key(s), s.id)  # 同一個 key 重複時取第一筆（其餘成為孤兒），和 _build_segments 一致
    next_no = _next_no((s.id for s in (prev.segments if prev else [])), "S")
    ordered = sorted(drafts, key=lambda d: (d.start, d.end, d.outline.start_ms, d.unit.no, d.item.no if d.item else 0, d.key[2]))
    for d in ordered:
        if d.key in prev_ids:
            d.seg_id = prev_ids[d.key]
        else:
            d.seg_id = f"S{next_no:04d}"
            next_no += 1


def _build_segments(
    drafts: list[_Draft],
    cues: Sequence[Cue],
    prev: Cutlist | None,
    glossary: Glossary,
    issues: _Issues,
) -> list[Segment]:
    prev_by_key: dict[SegKey, Segment] = {}
    for s in prev.segments if prev else []:
        prev_by_key.setdefault(_seg_key(s), s)
    fresh_keys = {d.key for d in drafts}
    all_cues = list(cues)
    out: list[Segment] = []
    for d in drafts:
        old = prev_by_key.get(d.key)
        if d.locked and old is not None:
            seg = old.model_copy(deep=True)
            seg.axis_ids = list(d.axis_ids)
            seg.flags = _sorted_flags(f for f in seg.flags if f is not Flag.ORPHAN)
            if (seg.outline.start_ms, seg.outline.end_ms) != (d.outline.start_ms, d.outline.end_ms):
                issues.add(
                    IssueSeverity.INFO,
                    "LOCKED_OUTLINE_CHANGED",
                    f"{d.label}的大綱時間已改為 {_span_hms(d.outline)}，但這段已手動調整（locked），重新分析沒有覆蓋。",
                    [seg.id],
                )
            out.append(seg)
            continue
        snapped = Span(start_ms=d.start, end_ms=d.end)
        judged = old is not None and old.match.method is not MatchMethod.HEURISTIC
        if judged and (old.outline.start_ms, old.outline.end_ms) == (d.outline.start_ms, d.outline.end_ms):
            match = old.match.model_copy(deep=True)
        else:
            if judged:
                issues.add(
                    IssueSeverity.INFO,
                    "MATCH_RESET",
                    f"{d.label}的大綱時間已改變，原本的內容比對結果不再適用，已重新判斷。",
                    [d.seg_id],
                )
            match = judge_match(_item_text(d.unit, d.item), _cues_in(snapped, cues), all_cues, glossary)
        flags = set(d.flags)
        if not _cues_in(snapped, cues):
            flags.add(Flag.NO_CUES)
        flags = _match_flags(flags, match)
        out.append(
            Segment(
                id=d.seg_id,
                unit_id=d.unit.id,
                item_id=d.item.id if d.item else None,
                axis_ids=list(d.axis_ids),
                range_index=d.key[2],
                outline=d.outline,
                snapped=snapped,
                user=None,
                cue_ids=None,
                flags=_sorted_flags(flags),
                match=match,
                overlap=[
                    OverlapInfo(with_=other.seg_id, original=orig, boundary_ms=boundary, assigned=side)
                    for other, orig, boundary, side in d.overlaps
                ],
                note=old.note if old is not None else "",
                locked=False,
            )
        )
    for s in prev.segments if prev else []:
        if _seg_key(s) in fresh_keys and prev_by_key.get(_seg_key(s)) is s:
            continue
        seg = s.model_copy(deep=True)
        seg.flags = _sorted_flags([*seg.flags, Flag.ORPHAN])
        out.append(seg)
    out.sort(key=lambda s: (s.snapped.start_ms, s.snapped.end_ms, _id_no(s.id, "S")))
    return out


# ---------------------------------------------------------------------------
# 6. Issues
# ---------------------------------------------------------------------------


def _segment_issues(
    segments: Sequence[Segment],
    outline: OutlineTree,
    events: Sequence[_OverlapEvent],
    contained: Sequence[tuple[_Draft, _Draft]],
    issues: _Issues,
) -> None:
    units = {u.id: u for u in outline.units}
    items = {it.id: (u, it) for u in outline.units for it in u.items}

    def label(seg: Segment) -> str:
        if seg.item_id and seg.item_id in items:
            u, it = items[seg.item_id]
            return _node_label(u, it)
        if seg.unit_id in units and seg.item_id is None:
            return _node_label(units[seg.unit_id], None)
        return f"段落 {seg.id}（{seg.item_id or seg.unit_id}）"

    outline_overlaps = [oi for oi in outline.outline_issues if oi.kind is OutlineIssueKind.OVERLAP]
    for ev in events:
        refs = [ev.a.seg_id, ev.b.seg_id]
        nodes = {ev.a.key[1] or ev.a.key[0], ev.b.key[1] or ev.b.key[0]}
        refs += [oi.id for oi in outline_overlaps if nodes <= set(oi.refs)]
        if ev.n_a and ev.n_b:
            who = f"重疊區 {ev.n_a + ev.n_b} 句字幕中，前 {ev.n_a} 句判給{ev.a.label}、後 {ev.n_b} 句判給{ev.b.label}"
        elif ev.n_a:
            who = f"重疊區的 {ev.n_a} 句字幕判給{ev.a.label}"
        else:
            who = f"重疊區的 {ev.n_b} 句字幕判給{ev.b.label}"
        issues.add(
            IssueSeverity.INFO,
            "OVERLAP_ASSIGNED",
            f"{ev.a.label}與{ev.b.label}重疊 {_span_clock(ev.original)}，{who}（{ev.reason}），"
            f"分界點 {format_clock(ev.boundary)}。",
            refs,
        )
    for a, b in contained:
        outer, inner = (a, b) if a.start <= b.start and a.end >= b.end else (b, a)
        issues.add(
            IssueSeverity.PENDING,
            "OVERLAP_CONTAINED",
            f"{outer.label}（{_span_hms(outer.outline)}）完全包含{inner.label}（{_span_hms(inner.outline)}），"
            "大綱可能有誤，未自動裁切，請確認時間。",
            [outer.seg_id, inner.seg_id],
        )

    live = [s for s in segments if Flag.ORPHAN not in s.flags]
    # 重疊處理後仍重疊的段落（三段以上交疊，或和手動調整的段落重疊）
    handled = {frozenset((a.seg_id, b.seg_id)) for a, b in contained}
    ordered = sorted(live, key=lambda s: (s.effective.start_ms, s.effective.end_ms))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if b.effective.start_ms >= a.effective.end_ms:
                break
            if b.effective.end_ms <= b.effective.start_ms or a.effective.end_ms <= a.effective.start_ms:
                continue
            if frozenset((a.id, b.id)) in handled:
                continue
            ov = Span(start_ms=b.effective.start_ms, end_ms=min(a.effective.end_ms, b.effective.end_ms))
            if a.locked or b.locked:
                issues.add(
                    IssueSeverity.INFO,
                    "OVERLAP_LOCKED",
                    f"{label(a)}與{label(b)}在 {_span_clock(ov)} 重疊；其中有手動調整的段落，保留使用者的範圍。",
                    [a.id, b.id],
                )
            else:
                for s in (a, b):
                    if Flag.PENDING_REVIEW not in s.flags:
                        s.flags = _sorted_flags([*s.flags, Flag.PENDING_REVIEW])
                issues.add(
                    IssueSeverity.PENDING,
                    "OVERLAP_UNRESOLVED",
                    f"{label(a)}與{label(b)}在 {_span_clock(ov)} 重疊，無法自動分配（多段交疊），請確認時間。",
                    [a.id, b.id],
                )

    for s in segments:
        if Flag.ORPHAN in s.flags:
            issues.add(
                IssueSeverity.WARN,
                "ORPHAN",
                f"段落 {s.id}（{s.item_id or s.unit_id}，{_span_hms(s.effective)}）對應的大綱節點或時間已不存在，"
                "保留供確認；不想要時可用「不沿用修改」重新分析。",
                [s.id],
            )
            continue
        if s.match.verdict is MatchVerdict.MISMATCH_SUSPECT and Flag.MISMATCH_SUSPECT in s.flags:
            issues.add(
                IssueSeverity.PENDING,
                "MISMATCH_SUSPECT",
                f"{label(s)}的字幕內容和大綱疑似不符，請回放確認時間。{s.match.evidence}",
                [s.id, *s.match.evidence_cue_ids[:3]],
            )
        if Flag.NO_CUES in s.flags:
            issues.add(IssueSeverity.WARN, "NO_CUES", f"{label(s)}（{_span_hms(s.outline)}）範圍內沒有字幕。", [s.id])
        if Flag.OUT_OF_UNIT_RANGE in s.flags:
            unit = units.get(s.unit_id)
            unit_rng = f"（單元範圍 {_span_hms(unit.range)}）" if unit and unit.range else ""
            issues.add(
                IssueSeverity.WARN,
                "OUT_OF_UNIT_RANGE",
                f"{label(s)}的時間 {_span_hms(s.outline)} 超出所屬單元範圍{unit_rng}。",
                [s.id, s.unit_id],
            )


def _outline_issues(outline: OutlineTree, segments: Sequence[Segment], gaps: Sequence[Gap], issues: _Issues) -> None:
    axes_reported: set[str] = set()
    for oi in outline.outline_issues:
        if oi.kind is OutlineIssueKind.AXIS_MISMATCH:
            issues.add(IssueSeverity.WARN, "AXIS_UNIT_TIME_MISMATCH", oi.message, [*oi.refs, oi.id])
            axes_reported.update(oi.refs)
    for w in outline.warnings:
        if w.code not in (ParseWarningCode.AXIS_UNIT_TIME_MISMATCH, ParseWarningCode.RANGE_OUT_OF_VIDEO):
            continue
        refs: list[str] = []
        if w.code is ParseWarningCode.AXIS_UNIT_TIME_MISMATCH:
            refs = [a.id for a in outline.axes if w.raw and a.raw and (w.raw in a.raw or a.raw in w.raw)]
            if refs and set(refs) <= axes_reported:
                continue  # 同一個主軸已由 OutlineIssue 記過
        msg = w.message + (f"（原文：{one_line(w.raw)}）" if w.raw else "")
        issues.add(IssueSeverity.WARN, str(w.code), msg, refs)
    units_by_no = {u.no: u for u in outline.units}
    live = [s for s in segments if Flag.ORPHAN not in s.flags]
    for note in outline.review_notes:
        unit = units_by_no.get(note.unit_no) if note.unit_no is not None else None
        refs = []
        if unit is not None:
            refs.append(unit.id if note.item_no is None else f"{unit.id}-{note.item_no:02d}")
        for s in live:
            if unit is not None and s.unit_id == unit.id:
                if note.item_no is None or s.item_id == f"{unit.id}-{note.item_no:02d}":
                    refs.append(s.id)
            elif any(s.outline.start_ms < r.end_ms and r.start_ms < s.outline.end_ms for r in note.ranges):
                refs.append(s.id)
        for g in gaps:
            if any(g.span.start_ms < r.end_ms and r.start_ms < g.span.end_ms for r in note.ranges):
                refs.append(g.id)
        issues.add(IssueSeverity.WARN, "REVIEW_NOTE", f"原稿複查：{one_line(note.text)}", refs)


def _gap_issue_message(gap: Gap) -> str:
    return f"空檔 {_span_clock(gap.span)} 含 {len(gap.cue_ids)} 句字幕，尚未決定併入或刪除。"


# ---------------------------------------------------------------------------
# 公開介面
# ---------------------------------------------------------------------------


def _params_hash(
    outline: OutlineTree, cues: Sequence[Cue], silences: Sequence[Span], settings: Settings, duration: int
) -> str:
    payload: dict[str, Any] = {
        "generator": GENERATOR_VERSION,
        "duration_ms": duration,
        "snap": settings.snap.model_dump(mode="json"),
        "silence": settings.silence.model_dump(mode="json"),
        "heuristics": settings.heuristics.model_dump(mode="json", exclude={"unreviewed_policy"}),
        "units": [u.model_dump(mode="json", exclude={"raw", "loc", "edited"}) for u in outline.units],
        "axes": [a.model_dump(mode="json", exclude={"raw", "loc", "edited"}) for a in outline.axes],
        "cues": hashlib.sha1(
            "\x1e".join(f"{c.id}\x1f{c.start_ms}\x1f{c.end_ms}\x1f{c.text}" for c in cues).encode("utf-8")
        ).hexdigest(),
        "silences": [[s.start_ms, s.end_ms] for s in silences],
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def build_cutlist(
    outline: OutlineTree,
    cues: Sequence[Cue],
    media: MediaInfo | None,
    silences: Sequence[Span],
    settings: Settings,
    prev: Cutlist | None = None,
    *,
    glossary: Glossary | None = None,
) -> Cutlist:
    """OutlineTree＋Cues＋原始靜音區間 → Cutlist。

    - 每個細項的每段時間範圍產生一個 Segment（沒有細項時用單元範圍），吸附＋緩衝（``snap.snap_span``）。
    - 重疊（PLAN 3.5、Q2）：重疊區的句子判給大綱原始範圍交集較多的一段，平手判給較早的一段；
      分界點設在兩組句子之間空白的中點；兩段都加 ``OVERLAP_TRIMMED`` 並記錄 ``overlap``。
      一段完全包含另一段時不裁切，標 ``PENDING_REVIEW``。
    - 空檔：``[0, duration]`` 扣掉所有段落的聯集，含字幕者建成 Gap（decision=pending）。
    - Removal：靜音（扣掉 keep_ms、裁到句間空白、不足 300ms 捨棄）＋ ``disfluency`` 的口誤／重複／離題。
    - 學生版：有 ``student_note`` 的細項其 Segment 加 ``STUDENT_NOTE``。
    - 比對：``match.judge_match``（``glossary`` 為 None 時用 ``load_glossary()``）。
    - ``prev`` 有值時合併：依 (unit_id, item_id, range_index) 沿用舊 ID；``locked`` 的 Segment 與使用者做過決定的
      Gap／Removal 保持不變；對應節點已不存在的舊 Segment 保留並標 ``ORPHAN``。

    合併細節見模組說明。``media`` 為 None 時以字幕與大綱的最晚時間當影片長度。
    """
    if glossary is None:
        glossary = load_glossary()
    cues = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
    duration = _duration_of(outline, cues, media)
    groups = build_groups(cues)
    issues = _Issues()

    drafts = _make_drafts(outline, groups, settings, duration, issues)
    locked_keys = {_seg_key(s) for s in prev.segments if s.locked} if prev else set()
    for d in drafts:
        d.locked = d.key in locked_keys
    events, contained = _resolve_overlaps(drafts, groups)
    _assign_ids(drafts, prev)

    seg_issues = _Issues()  # 先收集，最後依固定順序編號
    segments = _build_segments(drafts, cues, prev, glossary, seg_issues)
    gap_issues = _Issues()
    gaps = _build_gaps(segments, cues, duration, settings, prev, gap_issues)
    removals = _merge_removals(
        _silence_removals(silences, groups, settings, duration) + _heuristic_removals(cues, groups, settings), prev
    )

    _segment_issues(segments, outline, events, contained, issues)
    for g in gaps:
        if g.decision is GapDecision.PENDING:
            issues.add(IssueSeverity.PENDING, "GAP_PENDING", _gap_issue_message(g), [g.id])
    _outline_issues(outline, segments, gaps, issues)
    for extra in (seg_issues, gap_issues):
        for it in extra.items:
            issues.add(it.severity, it.code, it.message, it.refs)

    cutlist = Cutlist(
        generator_version=GENERATOR_VERSION,
        generated_at=_now_iso(),
        params_hash=_params_hash(outline, cues, silences, settings, duration),
        segments=segments,
        gaps=gaps,
        removals=removals,
        issues=issues.items,
    )
    return refresh_with_cues(cutlist, cues)


def refresh_with_cues(cutlist: Cutlist, cues: Sequence[Cue]) -> Cutlist:
    """依字幕更新需要 cue 才能判斷的欄位，回傳新的 Cutlist（不修改輸入）。伺服器在 ``apply_edit`` 之後呼叫。

    - ``Segment.cue_ids``：實際生效範圍內第一句與最後一句（沒有字幕時為 null）。
    - ``MID_CUE_MANUAL``：有 ``user`` 範圍、而且切點落在句子中間的段落加旗標並記 Issue；其餘移除旗標與 Issue。
    - ``Removal.cue_ids``／``removed_text``：依範圍內的字幕重新填寫（手動新增或改過範圍的刪除也會有原文）。
    """
    new = cutlist.model_copy(deep=True)
    ordered = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
    groups = build_groups(ordered)
    old_mid = {ref: it for it in new.issues if it.code == "MID_CUE_MANUAL" for ref in it.refs[:1]}
    issues = [it for it in new.issues if it.code != "MID_CUE_MANUAL"]
    next_no = _next_no((it.id for it in new.issues), "I")
    for seg in new.segments:
        inside = _cues_in(seg.effective, ordered)
        seg.cue_ids = (inside[0].id, inside[-1].id) if inside else None
        flags = [f for f in seg.flags if f is not Flag.MID_CUE_MANUAL]
        if seg.user is not None:
            bad = assert_no_mid_cue([seg.user.start_ms, seg.user.end_ms], groups)
            if bad:
                flags.append(Flag.MID_CUE_MANUAL)
                which = "、".join(("起點" if p == seg.user.start_ms else "終點") + f" {format_clock(p)}" for p in dict.fromkeys(bad))
                issue_id = old_mid[seg.id].id if seg.id in old_mid else f"I{next_no:03d}"
                if seg.id not in old_mid:
                    next_no += 1
                issues.append(
                    Issue(
                        id=issue_id,
                        severity=IssueSeverity.WARN,
                        code="MID_CUE_MANUAL",
                        message=f"段落 {seg.id}（{seg.item_id or seg.unit_id}）的{which} 被手動調整到句子中間。",
                        refs=[seg.id],
                    )
                )
        seg.flags = _sorted_flags(flags)
    for r in new.removals:
        inside = _cues_in(r.span, ordered)
        r.cue_ids = [c.id for c in inside]
        r.removed_text = "\n".join(c.text for c in inside)
    new.issues = sorted(issues, key=lambda it: _id_no(it.id, "I"))
    return new


def rebuild_gaps(
    cutlist: Cutlist, outline: OutlineTree, cues: Sequence[Cue], media: MediaInfo | None, settings: Settings
) -> Cutlist:
    """段落範圍改過之後重算空檔與空檔的 Issue，回傳新的 Cutlist（不修改輸入）。舊決定的沿用與重設規則和重新分析相同。"""
    new = cutlist.model_copy(deep=True)
    ordered = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
    kept = [it for it in new.issues if it.code not in ("GAP_PENDING", "GAP_NO_CUES")]
    pending = {it.refs[0]: it for it in new.issues if it.code == "GAP_PENDING"}
    issues = _Issues(_next_no((it.id for it in new.issues), "I"))
    new.gaps = _build_gaps(new.segments, ordered, _duration_of(outline, ordered, media), settings, new, issues)
    for gap in new.gaps:
        if gap.decision is not GapDecision.PENDING:
            continue
        old = pending.get(gap.id)
        if old is not None:
            kept.append(old.model_copy(update={"message": _gap_issue_message(gap)}))
        else:
            issues.add(IssueSeverity.PENDING, "GAP_PENDING", _gap_issue_message(gap), [gap.id])
    new.issues = sorted([*kept, *issues.items], key=lambda it: _id_no(it.id, "I"))
    return new


def _find(items: Sequence[Any], target_id: str, what: str) -> Any:
    for it in items:
        if it.id == target_id:
            return it
    raise KeyError(f"找不到{what} {target_id}")


def _next_issue_id(cutlist: Cutlist) -> str:
    return f"I{_next_no((it.id for it in cutlist.issues), 'I'):03d}"


def _edit_segment(cl: Cutlist, target_id: str, patch: SegmentPatch) -> None:
    seg: Segment = _find(cl.segments, target_id, "段落")
    fields = patch.model_fields_set
    if "user" in fields:
        seg.user = patch.user.model_copy() if patch.user is not None else None
        seg.flags = [f for f in seg.flags if f is not Flag.MID_CUE_MANUAL]
        cl.issues = [it for it in cl.issues if not (it.code == "MID_CUE_MANUAL" and seg.id in it.refs)]
        if patch.user is not None:
            seg.locked = True
            # 使用者已手動決定範圍：重疊類的待確認改為已處理
            partners: set[str] = set()
            for it in cl.issues:
                if it.code in ("OVERLAP_CONTAINED", "OVERLAP_UNRESOLVED") and seg.id in it.refs and it.severity is IssueSeverity.PENDING:
                    it.severity = IssueSeverity.INFO
                    it.message += f"（{seg.id} 已手動調整。）"
                    partners.update(it.refs)
            still_pending = {
                ref for it in cl.issues if it.severity is IssueSeverity.PENDING and it.code != "GAP_PENDING" for ref in it.refs
            }
            for s in cl.segments:
                if s.id in partners and s.id not in still_pending and Flag.PENDING_REVIEW in s.flags:
                    s.flags = [f for f in s.flags if f is not Flag.PENDING_REVIEW]
        elif "locked" not in fields:
            seg.locked = False
    if "locked" in fields and patch.locked is not None:
        seg.locked = patch.locked
    if "note" in fields:
        seg.note = patch.note or ""
    if "verdict" in fields and patch.verdict is not None:
        old = seg.match
        names = {MatchVerdict.MATCH: "相符", MatchVerdict.UNKNOWN: "未判斷", MatchVerdict.MISMATCH_SUSPECT: "疑似不符"}
        evidence = f"使用者標記為「{names[patch.verdict]}」。" + (f"原判斷：{old.evidence}" if old.evidence else "")
        seg.match = MatchResult(
            verdict=patch.verdict,
            score=old.score,
            method=MatchMethod.USER,
            evidence=evidence,
            evidence_cue_ids=list(old.evidence_cue_ids),
            suggestion_id=None,
        )
        if patch.verdict is MatchVerdict.MISMATCH_SUSPECT:
            seg.flags = _sorted_flags([*seg.flags, Flag.MISMATCH_SUSPECT])
        else:
            cl.issues = [it for it in cl.issues if not (it.code == "MISMATCH_SUSPECT" and it.refs[:1] == [seg.id])]
            still = any(it.severity is IssueSeverity.PENDING and seg.id in it.refs for it in cl.issues)
            seg.flags = [f for f in seg.flags if f is not Flag.MISMATCH_SUSPECT and (f is not Flag.PENDING_REVIEW or still)]


def _edit_gap(cl: Cutlist, target_id: str, patch: GapPatch) -> None:
    gap: Gap = _find(cl.gaps, target_id, "空檔")
    gap.decision = patch.decision
    cl.issues = [it for it in cl.issues if not (it.code == "GAP_PENDING" and it.refs == [gap.id])]
    if gap.decision is GapDecision.PENDING:
        cl.issues.append(
            Issue(id=_next_issue_id(cl), severity=IssueSeverity.PENDING, code="GAP_PENDING", message=_gap_issue_message(gap), refs=[gap.id])
        )


def _edit_removal(cl: Cutlist, target_id: str, patch: RemovalPatch) -> None:
    rem: Removal = _find(cl.removals, target_id, "刪除候選")
    fields = patch.model_fields_set
    if "decision" in fields and patch.decision is not None:
        rem.decision = patch.decision
    if "span" in fields and patch.span is not None:
        if patch.span != rem.span:
            rem.source = RemovalSource.USER  # 使用者改過範圍：重新分析時保留，不被自動偵測的範圍蓋掉
        rem.span = patch.span.model_copy()
    if "reason" in fields and patch.reason is not None:
        rem.reason = patch.reason


def apply_edit(cutlist: Cutlist, op: EditOp) -> Cutlist:
    """套用一個編輯操作（伺服器 PATCH 使用），回傳新的 Cutlist（不修改輸入）。

    Segment 的 ``user`` 有改時自動 ``locked=True``；手動切點落在句子中間時由呼叫端（有 cues）加 ``MID_CUE_MANUAL``。
    找不到 ID 時丟 KeyError。

    其他規則：``user`` 送 null（清除手動調整）時，除非同一個 patch 也送了 ``locked``，否則 ``locked=False``；
    ``verdict`` 會把 ``match.method`` 改成 ``user``，改成非「疑似不符」時移除 ``MISMATCH_SUSPECT`` 旗標與待確認 Issue；
    Gap 的決定不是 pending 時移除 ``GAP_PENDING``。``op`` 也可以是 dict（依 ``kind`` 驗證）。
    呼叫端（有字幕時）接著呼叫 ``refresh_with_cues`` 更新 ``MID_CUE_MANUAL``、``cue_ids`` 與刪除原文。
    """
    if isinstance(op, dict):
        op = _EDIT_OP.validate_python(op)
    cl = cutlist.model_copy(deep=True)
    if isinstance(op, SegmentEditOp):
        _edit_segment(cl, op.target_id, op.patch)
    elif isinstance(op, GapEditOp):
        _edit_gap(cl, op.target_id, op.patch)
    elif isinstance(op, RemovalEditOp):
        _edit_removal(cl, op.target_id, op.patch)
    elif isinstance(op, RemovalAddOp):
        create = op.create
        rem = Removal(
            id=f"R{_next_no((r.id for r in cl.removals), 'R'):04d}",
            kind=RemovalKind.MANUAL,
            span=create.span.model_copy(),
            reason=create.reason,
            confidence=1.0,
            source=RemovalSource.USER,
            decision=create.decision,
        )
        cl.removals = sorted([*cl.removals, rem], key=_removal_sort_key)
    else:  # pragma: no cover - EditOp 已窮舉
        raise TypeError(f"不支援的編輯操作：{type(op).__name__}")
    return cl
