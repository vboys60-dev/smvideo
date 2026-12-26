"""編輯端點對 Project 草稿做的修改（T24 擁有）。

這裡的函式都原地修改傳進來的**複本**。剪輯清單的規則屬於 T20：PATCH／POST 走 ``cutlist.apply_edit``，
需要字幕才能判斷的欄位接著走 ``cutlist.refresh_with_cues``。
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from smartcut.core import audio_scan, outline_parser, snap
from smartcut.core import cutlist as cutlist_mod
from smartcut.core.cache import cache_for
from smartcut.core.llm.bundle import removal_open
from smartcut.core.llm.schema import CUES_KEY, cue_signature
from smartcut.core.models import (
    Axis,
    CandidateSource,
    Cue,
    Cutlist,
    Decision,
    EditOp,
    Flag,
    GapEditOp,
    HighlightCandidate,
    Issue,
    IssueSeverity,
    Item,
    MatchMethod,
    MatchResult,
    MatchVerdict,
    OutlineNodePatch,
    Project,
    Removal,
    RemovalAddOp,
    RemovalEditOp,
    RemovalKind,
    RemovalSource,
    Segment,
    SegmentEditOp,
    Span,
    Suggestion,
    SuggestionSource,
    SuggestionTask,
    TypoCandidate,
    TypoDecision,
    TypoSource,
    Unit,
)
from smartcut.core.pipeline import merge_highlights
from smartcut.server.common import api_error

_NODE_FIELDS: dict[type, frozenset[str]] = {
    Axis: frozenset({"title", "ranges", "unit_nos"}),
    Unit: frozenset({"title", "range", "core"}),
    Item: frozenset({"title", "ranges", "desc", "student_note"}),
}
_NOT_NULL = ("title", "ranges", "unit_nos", "desc")
_TIME_FIELDS = frozenset({"range", "ranges", "student_note", "unit_nos"})  # 改了要重建剪輯清單


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def find(items: Sequence, item_id: str):
    for item in items:
        if item.id == item_id:
            return item
    raise api_error(404, "NOT_FOUND", f"找不到 {item_id}")


def require_cutlist(project: Project) -> Cutlist:
    if project.cutlist is None:
        raise api_error(404, "NOT_FOUND", "尚未分析，沒有剪輯清單")
    return project.cutlist


def next_id(items: Sequence, prefix: str, width: int) -> str:
    numbers = [int(x.id[len(prefix) :]) for x in items if x.id.startswith(prefix) and x.id[len(prefix) :].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:0{width}d}"


def check_span(project: Project, span: Span) -> Span:
    """使用者給的切點：長度大於 0 且不超過影片。"""
    if span.end_ms <= span.start_ms:
        raise api_error(400, "BAD_REQUEST", "結束時間必須大於開始時間")
    if project.media is not None and span.end_ms > project.media.duration_ms:
        raise api_error(400, "BAD_REQUEST", "時間超過影片長度")
    return span


def reject_null(patch, *names: str) -> None:
    for name in names:
        if name in patch.model_fields_set and getattr(patch, name) is None:
            raise api_error(400, "BAD_REQUEST", f"{name} 不可以是 null")


def _cues_in(cues: Sequence[Cue], span: Span) -> list[Cue]:
    inside = [c for c in cues if c.start_ms < span.end_ms and c.end_ms > span.start_ms]
    return sorted(inside, key=lambda c: (c.start_ms, c.end_ms))


def _set_flag(segment: Segment, flag: Flag, on: bool) -> None:
    if on and flag not in segment.flags:
        segment.flags = [*segment.flags, flag]
    elif not on:
        segment.flags = [f for f in segment.flags if f != flag]


def set_issue(cutlist: Cutlist, code: str, ref: str, wanted: bool, severity: IssueSeverity, message: str) -> None:
    """讓「``code`` 且指向 ``ref``」的 Issue 存在或消失（可重複呼叫）。"""
    matches = [i for i in cutlist.issues if i.code == code and ref in i.refs]
    if not wanted:
        cutlist.issues = [i for i in cutlist.issues if i not in matches]
    elif not matches:
        issue = Issue(id=next_id(cutlist.issues, "I", 3), severity=severity, code=code, message=message, refs=[ref])
        cutlist.issues = [*cutlist.issues, issue]


# ---------------------------------------------------------------------------
# 大綱節點
# ---------------------------------------------------------------------------


def find_node(project: Project, node_id: str) -> Axis | Unit | Item:
    if project.outline is None:
        raise api_error(404, "NOT_FOUND", "尚未分析，沒有大綱")
    outline = project.outline
    return find([*outline.axes, *outline.units, *(i for u in outline.units for i in u.items)], node_id)


def cached_silences(project: Project) -> list[Span] | None:
    """分析時快取的原始靜音區間；沒有快取回傳 None（不解碼）。"""
    video = project.inputs.video.path
    if not os.path.isfile(video):
        return None
    # audio_scan 沒有「只讀快取」的公開函式（detect_silence 沒快取時會整支解碼）
    return audio_scan.load_silence(cache_for(video), project.settings.silence)


def patch_outline_node(
    project: Project, node_id: str, patch: OutlineNodePatch, cues: Sequence[Cue] | None
) -> tuple[Axis | Unit | Item, bool]:
    """回傳 ``(節點, reanalyze_needed)``。"""
    node = find_node(project, node_id)
    fields = patch.model_fields_set
    extra = fields - _NODE_FIELDS[type(node)]
    if extra:
        raise api_error(400, "BAD_REQUEST", f"{node_id} 沒有這些欄位：{'、'.join(sorted(extra))}")
    reject_null(patch, *_NOT_NULL)
    if not fields:
        return node, False
    for span in [*(patch.ranges or []), *([patch.range] if patch.range else [])]:
        check_span(project, span)
    for name in fields:
        setattr(node, name, getattr(patch, name))
    node.edited = True
    if not fields & _TIME_FIELDS:
        return node, False

    duration = project.media.duration_ms if project.media else None
    project.outline.outline_issues = outline_parser.find_outline_issues(project.outline, duration)
    if project.cutlist is None:
        return node, False
    return node, not rebuild_cutlist(project, cues)


def rebuild_cutlist(project: Project, cues: Sequence[Cue] | None) -> bool:
    """用快取的靜音區間重建剪輯清單與精華候選；字幕或快取讀不到時不動並回傳 False。"""
    silences = cached_silences(project)
    if silences is None or cues is None:
        return False
    project.cutlist = cutlist_mod.build_cutlist(
        project.outline, cues, project.media, silences, project.settings, prev=project.cutlist
    )
    if project.highlights.candidates:
        project.highlights = merge_highlights(project, cues)
    return True


def _outline_time(project: Project, segment: Segment) -> tuple[int, int] | None:
    """段落在目前大綱裡的時間；節點或那段時間已不存在時回傳 None。"""
    unit = next((u for u in project.outline.units if u.id == segment.unit_id), None)
    if unit is None:
        return None
    if segment.item_id is None:
        rng = unit.range
    else:
        ranges = next((i.ranges for i in unit.items if i.id == segment.item_id), [])
        rng = ranges[segment.range_index] if segment.range_index < len(ranges) else None
    return None if rng is None else (rng.start_ms, rng.end_ms)


def sync_segments(project: Project, cues: Sequence[Cue] | None) -> bool:
    """段落的 ``user``／``locked`` 改過之後更新剪輯清單，回傳 ``reanalyze_needed``。

    解除鎖定的段落若大綱時間已經改過（過期），就重建；重建不了、或過期段落還留著 ``user``
    （重建會丟掉它）時，只更新字幕欄位與空檔。
    """
    if cues is None:
        return True
    stale = [
        s
        for s in (project.cutlist.segments if project.outline is not None else [])
        if not s.locked
        and Flag.ORPHAN not in s.flags
        and _outline_time(project, s) != (s.outline.start_ms, s.outline.end_ms)
    ]
    if stale and not any(s.user for s in stale) and rebuild_cutlist(project, cues):
        return False
    refresh_cues(project, cues)
    rebuild_gaps(project, cues)
    return bool(stale)


# ---------------------------------------------------------------------------
# 剪輯清單
# ---------------------------------------------------------------------------


def check_op(project: Project, op: EditOp) -> None:
    """請求內容的檢查（``cutlist.apply_edit`` 不檢查的部分）。"""
    if isinstance(op, SegmentEditOp):
        reject_null(op.patch, "locked", "note", "verdict")
        span = op.patch.user
    elif isinstance(op, RemovalEditOp):
        reject_null(op.patch, "decision", "span", "reason")
        span = op.patch.span
    elif isinstance(op, RemovalAddOp):
        span = op.create.span
    else:
        span = None
    if span is not None:
        check_span(project, span)


def apply_edit(project: Project, op: EditOp) -> None:
    cutlist = require_cutlist(project)
    check_op(project, op)
    try:
        project.cutlist = cutlist_mod.apply_edit(cutlist, op)
    except KeyError as exc:
        raise api_error(404, "NOT_FOUND", f"找不到 {op.target_id}") from exc


def apply_edits(project: Project, ops: Sequence[EditOp], cues: Sequence[Cue] | None) -> bool:
    """依序套用多個操作，結果和逐一 ``apply_edit`` 相同；任何一個失敗就丟例外（呼叫端不要 commit）。
    回傳 ``reanalyze_needed``。

    ``cutlist.apply_edit`` 每次都複製整份清單，幾千筆會跑好幾分鐘，所以每次只給它相關的列：
    目標本身、共用同一個 Issue 的段落（手動調整會連帶處理重疊的另一段），以及全部的 Issue。
    """
    cutlist = require_cutlist(project)
    segments = {s.id: s for s in cutlist.segments}
    gaps = {g.id: g for g in cutlist.gaps}
    removals = {r.id: r for r in cutlist.removals}
    issues = list(cutlist.issues)
    refresh = sync = False

    for op in ops:
        check_op(project, op)
        if isinstance(op, RemovalAddOp):
            whole = cutlist.model_copy(update={"segments": [], "gaps": [], "removals": list(removals.values()), "issues": []})
            removals = {r.id: r for r in cutlist_mod.apply_edit(whole, op).removals}
            refresh = True
            continue
        target = op.target_id
        part: dict[str, list] = {"segments": [], "gaps": [], "removals": [], "issues": []}
        if isinstance(op, SegmentEditOp):
            linked = {ref for i in issues if target in i.refs for ref in i.refs} | {target}
            part.update(segments=[segments[i] for i in linked if i in segments], issues=issues)
            sync = sync or bool(op.patch.model_fields_set & {"user", "locked"})
        elif isinstance(op, GapEditOp):
            part.update(gaps=[gaps[target]] if target in gaps else [], issues=issues)
        else:
            part.update(removals=[removals[target]] if target in removals else [])
            refresh = refresh or op.patch.span is not None
        try:
            result = cutlist_mod.apply_edit(cutlist.model_copy(update=part), op)
        except KeyError as exc:
            raise api_error(404, "NOT_FOUND", f"找不到 {target}") from exc
        segments.update((s.id, s) for s in result.segments)
        gaps.update((g.id, g) for g in result.gaps)
        removals.update((r.id, r) for r in result.removals)
        if not isinstance(op, RemovalEditOp):
            issues = result.issues

    cutlist.segments = list(segments.values())
    cutlist.gaps = list(gaps.values())
    cutlist.removals = list(removals.values())
    cutlist.issues = issues
    if sync:
        return sync_segments(project, cues)
    if refresh:
        refresh_cues(project, cues)
    return False


def refresh_cues(project: Project, cues: Sequence[Cue] | None) -> None:
    """更新 ``cue_ids``、``MID_CUE_MANUAL`` 與刪除原文；字幕讀不到時保持原狀。"""
    if cues is not None and project.cutlist is not None:
        project.cutlist = cutlist_mod.refresh_with_cues(project.cutlist, cues)


def rebuild_gaps(project: Project, cues: Sequence[Cue] | None) -> None:
    """段落範圍改過之後重算空檔；字幕讀不到時保持原狀。"""
    if cues is not None and project.cutlist is not None and project.outline is not None:
        project.cutlist = cutlist_mod.rebuild_gaps(project.cutlist, project.outline, cues, project.media, project.settings)


# ---------------------------------------------------------------------------
# 精華
# ---------------------------------------------------------------------------


def update_highlight_cues(candidate: HighlightCandidate, cues: Sequence[Cue]) -> None:
    inside = _cues_in(cues, candidate.effective)
    if inside:  # cue_ids 不可為空；範圍內沒有字幕時保留原值
        candidate.cue_ids = (inside[0].id, inside[-1].id)


def regenerate_highlights(project: Project, cues: Sequence[Cue]) -> None:
    """重新產生候選。規則與分析時相同（見 ``pipeline.merge_highlights``）。"""
    require_cutlist(project)
    if project.outline is None:
        raise api_error(404, "NOT_FOUND", "尚未分析，沒有大綱")
    project.highlights = merge_highlights(project, cues)


# ---------------------------------------------------------------------------
# 建議（payload 語意見 docs/contracts.md 4.4）
# ---------------------------------------------------------------------------


def accept_suggestion(project: Project, suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    apply = {
        SuggestionTask.MATCH: _accept_match,
        SuggestionTask.TYPO: _accept_typo,
        SuggestionTask.DISFLUENCY: _accept_disfluency,
        SuggestionTask.HIGHLIGHT: _accept_highlight,
    }[suggestion.task]
    try:
        _check_signature(suggestion, cues)
        apply(project, suggestion, cues)
    except (KeyError, TypeError) as exc:
        raise api_error(409, "CONFLICT", f"建議 {suggestion.id} 的內容不完整，無法套用") from exc


def _check_signature(suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    """建議所依據的字幕和目前不同（或 LLM 建議沒有簽章可比對）就擋下。"""
    signature = suggestion.payload.get(CUES_KEY)
    if signature is None:
        if suggestion.source == SuggestionSource.LLM:
            raise api_error(409, "CONFLICT", "這筆建議是舊版匯入的，無法確認是否仍對得上目前的字幕，請重新產生")
    elif signature != cue_signature(cues, suggestion.evidence_cue_ids, suggestion.payload):
        raise api_error(409, "CONFLICT", "這筆建議是依舊的字幕產生的，字幕已改變，請重新分析")


def _accept_match(project: Project, suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    cutlist = require_cutlist(project)
    segment = find(cutlist.segments, suggestion.target_id)
    if segment.locked or segment.match.method == MatchMethod.USER:
        raise api_error(409, "CONFLICT", f"{segment.id} 已手動鎖定或由你標記過，無法套用建議")
    payload = suggestion.payload
    llm = suggestion.source == SuggestionSource.LLM
    segment.match = MatchResult(
        verdict=payload["verdict"],
        score=suggestion.confidence,
        method=MatchMethod.LLM if llm else MatchMethod.HEURISTIC,
        evidence=payload.get("reason") or "",
        evidence_cue_ids=list(suggestion.evidence_cue_ids),
        suggestion_id=suggestion.id,
    )
    if segment.match.verdict == MatchVerdict.MISMATCH_SUSPECT:
        _set_flag(segment, Flag.MISMATCH_SUSPECT, True)
        _set_flag(segment, Flag.PENDING_REVIEW, True)
        message = f"{segment.id} 疑似內容不符"
        set_issue(cutlist, "MISMATCH_SUSPECT", segment.id, True, IssueSeverity.PENDING, message)
        return
    _set_flag(segment, Flag.MISMATCH_SUSPECT, False)
    set_issue(cutlist, "MISMATCH_SUSPECT", segment.id, False, IssueSeverity.PENDING, "")
    # 還有其他待確認問題指向這一段時，保留 PENDING_REVIEW
    if not any(i.severity == IssueSeverity.PENDING and segment.id in i.refs for i in cutlist.issues):
        _set_flag(segment, Flag.PENDING_REVIEW, False)


def _accept_typo(project: Project, suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    payload = suggestion.payload
    fixed = payload.get("suggestion")
    target = next((t for t in project.typos if t.id == suggestion.target_id), None)
    cue_id = target.cue_id if target else suggestion.target_id
    # 目標是既有候選時，payload 沒帶位置就沿用候選的
    base = target.model_dump() if target else {}
    start, end, original = ({**base, **payload}[name] for name in ("char_start", "char_end", "original"))
    cue = next((c for c in cues if c.id == cue_id), None)
    if cue is None or cue.text[start:end] != original:
        raise api_error(409, "CONFLICT", "字幕內容已改變，無法套用這筆錯字建議")
    decided = next(
        (
            t
            for t in project.typos
            if t.cue_id == cue_id
            and t.decision != TypoDecision.PENDING
            and (t.id == suggestion.target_id or (t.char_start < end and t.char_end > start))
        ),
        None,
    )
    if decided is not None:
        raise api_error(409, "CONFLICT", f"錯字 {decided.id} 你已決定過，無法套用建議；要套用請先還原為待處理")
    if target is None:
        position = (cue_id, start, end)
        target = next((t for t in project.typos if (t.cue_id, t.char_start, t.char_end) == position), None)
    values = {
        "char_start": start,
        "char_end": end,
        "original": original,
        "suggestion": fixed,
        "decision": TypoDecision.FIXED if fixed is not None else TypoDecision.PENDING,
        "fixed_text": fixed,
    }
    if target is None:
        added = TypoCandidate(
            id=next_id(project.typos, "T", 3),
            cue_id=cue_id,
            reason=payload.get("reason") or "",
            source=TypoSource.LLM,
            confidence=suggestion.confidence,
            **values,
        )
        project.typos = [*project.typos, added]
    else:
        updated = TypoCandidate.model_validate({**target.model_dump(), **values})
        project.typos = [updated if t.id == target.id else t for t in project.typos]


def _accept_disfluency(project: Project, suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    cutlist = require_cutlist(project)
    payload = suggestion.payload
    span = check_span(project, Span.model_validate(payload["span"]))
    kind = RemovalKind(payload["kind"])
    closed = next(
        (r for r in cutlist.removals if not removal_open(r) and (r.id == suggestion.target_id or r.span == span)), None
    )
    if closed is not None:
        raise api_error(409, "CONFLICT", f"刪除候選 {closed.id} 你已決定或改過（或不是口誤／重複／離題），無法套用建議")
    if suggestion.target_id.startswith("R"):
        removal = find(cutlist.removals, suggestion.target_id)
        if not (removal.span.start_ms < span.end_ms and removal.span.end_ms > span.start_ms):
            raise api_error(409, "CONFLICT", f"建議的時間和刪除候選 {removal.id} 不重疊，無法套用")
    else:
        removal = Removal(
            id=next_id(cutlist.removals, "R", 4),
            kind=kind,
            span=span,
            reason=payload.get("reason") or "",
            source=RemovalSource.LLM,
            confidence=suggestion.confidence,
        )
        cutlist.removals = [*cutlist.removals, removal]
    removal.kind, removal.span, removal.source = kind, span, RemovalSource.LLM
    removal.reason = payload.get("reason") or removal.reason
    removal.decision = Decision.APPLY
    cutlist.removals = sorted(cutlist.removals, key=lambda r: (r.span.start_ms, r.id))
    refresh_cues(project, cues)


def _accept_highlight(project: Project, suggestion: Suggestion, cues: Sequence[Cue]) -> None:
    payload = suggestion.payload
    span = check_span(project, Span.model_validate(payload["span"]))
    unit_id = suggestion.target_id
    if project.outline is None or all(u.id != unit_id for u in project.outline.units):
        raise api_error(409, "CONFLICT", f"單元 {unit_id} 已不在大綱裡，無法加入精華候選")
    pads = project.settings.snap
    duration = project.media.duration_ms if project.media else None
    span = snap.snap_span(span, snap.build_groups(cues), pads.pre_pad_ms, pads.post_pad_ms, limit_ms=duration)
    inside = _cues_in(cues, span)
    if not inside:
        raise api_error(409, "CONFLICT", "建議的範圍內沒有字幕，無法加入精華候選")
    def overlap(segment: Segment) -> int:
        return min(segment.effective.end_ms, span.end_ms) - max(segment.effective.start_ms, span.start_ms)

    near = [
        s
        for s in (project.cutlist.segments if project.cutlist else [])
        if s.unit_id == unit_id and Flag.ORPHAN not in s.flags and overlap(s) > 0
    ]
    candidate = HighlightCandidate(
        id=next_id(project.highlights.candidates, "H", 3),
        unit_id=unit_id,
        item_id=max(near, key=overlap).item_id if near else None,
        span=span,
        cue_ids=(inside[0].id, inside[-1].id),
        score=float(payload.get("score") or 0.0),
        reason=payload.get("reason") or "",
        source=CandidateSource.LLM,
        selected=True,
    )
    project.highlights.candidates = [*project.highlights.candidates, candidate]
    project.highlights.order = [*project.highlights.order, candidate.id]
