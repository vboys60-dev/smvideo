"""輸出規劃器：Project → RenderSpec[]（T21 擁有，PLAN 3.7）。

規劃分兩步：先依各成品的規則算出「規劃片段」（句子邊界上的來源區間），``estimate_lengths`` 到此為止；
``plan_outputs`` 再做 copy 模式的關鍵影格調整、檔名與警告。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from smartcut.core import intervals, naming, snap
from smartcut.core.models import (
    Axis,
    Cue,
    Decision,
    EncodeMode,
    Flag,
    Gap,
    GapDecision,
    HighlightCandidate,
    LengthEstimates,
    Piece,
    PieceLabels,
    PolicyAction,
    Product,
    ProductEstimate,
    Project,
    Removal,
    RemovalKind,
    RenderSpec,
    Segment,
    SentenceGroup,
    Span,
    StudentItemChoice,
    StudentMode,
    SubtitleSpec,
    TitleLevel,
    Unit,
)

_MIN_FRAGMENT_MS = 1000
"""扣除刪除區間後剩下、短於此長度而且沒有字幕的碎片直接丟掉。"""

_BRIDGE_EXTRA_MS = 500
"""單元／主軸短片中，短於「前後緩衝＋此值」且沒有字幕的縫隙直接接起來（同 PLAN 3.5 忽略的空檔）。"""

_STUDENT_TITLE_SUFFIX = "（學生版）"


@dataclass(frozen=True, slots=True)
class _Draft:
    """規劃片段（尚未做關鍵影格調整）。"""

    span: Span
    labels: PieceLabels
    origin_ids: tuple[str, ...]


@dataclass(slots=True)
class _Planned:
    """一支輸出的規劃結果。``drafts`` 依輸出順序。"""

    key: str
    product: Product
    display_title: str
    drafts: list[_Draft]
    # 精簡版的刪除清單 (ID, 區間)；None 表示以「片段之間的空隙」當作刪除
    deletions: list[tuple[str | None, Span]] | None = None
    notes: tuple[str, ...] = ()
    # copy 模式實際切到的範圍不可以碰到這些區間（精華：使用者已套用的刪除）
    protected: tuple[Span, ...] = ()


@dataclass(slots=True)
class _Cluster:
    """copy 模式調整後的一個實際片段。``positions`` 是併進來的規劃片段在輸出中的順序。"""

    start: int
    end: int
    planned_start: int
    positions: list[int]
    labels: PieceLabels
    origin_ids: list[str]


def highlight_labels(candidate: HighlightCandidate, segments: Sequence[Segment]) -> PieceLabels:
    """精華候選的標題標籤。主軸取同細項（沒有細項時同單元）中重疊最多的段落；都不重疊時取最近的。"""
    span = candidate.effective
    own = [
        s
        for s in segments
        if Flag.ORPHAN not in s.flags
        and (s.item_id == candidate.item_id if candidate.item_id else s.unit_id == candidate.unit_id)
    ]
    best = max(
        own,
        key=lambda s: min(s.effective.end_ms, span.end_ms) - max(s.effective.start_ms, span.start_ms),
        default=None,
    )
    axis_id = best.axis_ids[0] if best and best.axis_ids else None
    return PieceLabels(axis_id=axis_id, unit_id=candidate.unit_id, item_id=candidate.item_id)


class _Planner:
    """與學生版無關的資料只整理一次；``cut`` 是學生版要剪掉的區間（一般版為空）。"""

    def __init__(self, project: Project, groups: list[SentenceGroup]) -> None:
        assert project.outline is not None and project.cutlist is not None
        self.project = project
        self.outline = project.outline
        self.cutlist = project.cutlist
        self.groups = groups
        self.group_starts = [g.start_ms for g in groups]
        self.duration = _duration_ms(project, groups)
        self.cut: list[Span] = []
        self.cut_notes: list[tuple[str, str]] = []  # (單元 ID, 學生版沒有剪到或需要核對的說明)

        self.all_segments: list[tuple[Segment, Span]] = []
        for seg in self.cutlist.segments:
            span = intervals.clip(seg.effective, 0, self.duration)
            if span is not None:
                self.all_segments.append((seg, span))
        self.all_segments.sort(key=lambda item: (item[1].start_ms, item[1].end_ms))
        # 對應節點已不存在的舊段落不納入任何成品（但學生版仍照剪）
        self.segments = [(s, span) for s, span in self.all_segments if Flag.ORPHAN not in s.flags]
        orphans = len(self.all_segments) - len(self.segments)
        self.orphan_note = (f"有 {orphans} 段剪輯清單對應的大綱節點已不存在（ORPHAN），未納入",) if orphans else ()

        self.gaps: list[tuple[Gap, Span]] = []
        for gap in self.cutlist.gaps:
            span = intervals.clip(gap.span, 0, self.duration)
            if span is not None:
                self.gaps.append((gap, span))

    # -- 共用工具 -----------------------------------------------------------

    def pads(self) -> tuple[int, int]:
        return self.project.settings.snap.pre_pad_ms, self.project.settings.snap.post_pad_ms

    def snapped(self, span: Span) -> Span:
        """大綱時間吸附到句子邊界；沒有字幕時只裁到影片長度（不加緩衝）。"""
        if not self.groups:
            return intervals.clip(span, 0, self.duration) or Span(start_ms=0, end_ms=0)
        return snap.snap_span(span, self.groups, *self.pads(), limit_ms=self.duration)

    def has_speech(self, span: Span) -> bool:
        # groups 依起點排序且彼此不重疊：最後一個在 span.end 之前開始的句子組結束得最晚
        i = bisect_left(self.group_starts, span.end_ms) - 1
        return i >= 0 and self.groups[i].end_ms > span.start_ms

    def tidy(self, spans: Sequence[Span]) -> list[Span]:
        return [s for s in intervals.union(spans) if s.duration_ms >= _MIN_FRAGMENT_MS or self.has_speech(s)]

    def bridge(self, spans: list[Span], blocked: Sequence[Span]) -> list[Span]:
        """把沒有字幕、也不是刻意剪掉的小縫隙接起來。"""
        limit = sum(self.pads()) + _BRIDGE_EXTRA_MS
        result: list[Span] = []
        for span in spans:
            if result and span.start_ms - result[-1].end_ms <= limit:
                hole = Span(start_ms=result[-1].end_ms, end_ms=span.start_ms)
                if not self.has_speech(hole) and not intervals.intersect([hole], blocked):
                    result[-1] = Span(start_ms=result[-1].start_ms, end_ms=span.end_ms)
                    continue
            result.append(span)
        return result

    def node_selected(self, selection: dict[str, bool], seg: Segment) -> bool:
        """單元與細項都有勾選（不看主軸）。"""
        return selection.get(seg.unit_id, True) and (not seg.item_id or selection.get(seg.item_id, True))

    def selected(self, selection: dict[str, bool], seg: Segment) -> bool:
        """單元、細項有勾選，而且所屬主軸沒有全部取消。"""
        axis_on = not seg.axis_ids or any(selection.get(a, True) for a in seg.axis_ids)
        return axis_on and self.node_selected(selection, seg)

    def merged_gaps(self, seg_ids: set[str]) -> list[tuple[Gap, Span]]:
        """決定併入 ``seg_ids`` 中某一段的空檔。"""
        result = []
        for gap, span in self.gaps:
            target = None
            if gap.decision == GapDecision.MERGE_PREV:
                target = gap.prev_seg
            elif gap.decision == GapDecision.MERGE_NEXT:
                target = gap.next_seg
            if target in seg_ids:
                result.append((gap, span))
        return result

    def draft(
        self,
        span: Span,
        segments: Sequence[tuple[Segment, Span]],
        gaps: Sequence[tuple[Gap, Span]],
        *,
        unit_id: str | None = None,
        axis_id: str | None = None,
    ) -> _Draft:
        """``segments`` 必須依起點排序。labels 取第一個（有實質交集的）段落。"""
        overlapping: list[tuple[Segment, bool]] = []
        origins: list[tuple[int, str]] = []
        for seg, seg_span in segments:
            size = min(span.end_ms, seg_span.end_ms) - max(span.start_ms, seg_span.start_ms)
            if size > 0:
                # 交集夠長，或整段都在片段裡
                solid = size >= min(_MIN_FRAGMENT_MS, seg_span.duration_ms)
                overlapping.append((seg, solid))
                origins.append((seg_span.start_ms, seg.id))
        origins.extend((g.start_ms, gap.id) for gap, g in gaps if g.start_ms < span.end_ms and g.end_ms > span.start_ms)

        # 主軸短片優先取屬於該主軸的段落
        ranked = sorted(overlapping, key=lambda o: (not o[1], axis_id is not None and axis_id not in o[0].axis_ids))
        first = ranked[0][0] if ranked else None
        labels = PieceLabels(
            axis_id=axis_id or (first.axis_ids[0] if first and first.axis_ids else None),
            unit_id=(first.unit_id if first else None) or unit_id,
            item_id=first.item_id if first else None,
        )
        return _Draft(span, labels, tuple(dict.fromkeys(i for _, i in sorted(origins))))

    # -- 各成品 -------------------------------------------------------------

    def unit_clip(self, unit: Unit) -> _Planned | None:
        selection = self.project.selections.unit_clips
        if not selection.get(unit.id, True):
            return None
        own = [(s, span) for s, span in self.segments if s.unit_id == unit.id]
        # Q1：有細項段落時不再用整個單元範圍
        if any(s.item_id for s, _ in own):
            own = [(s, span) for s, span in own if s.item_id]
        chosen = [(s, span) for s, span in own if self.selected(selection, s)]
        gaps = self.merged_gaps({s.id for s, _ in chosen})
        spans = [span for _, span in chosen] + [span for _, span in gaps]
        if not own and not unit.items and unit.range is not None:
            spans = [self.snapped(unit.range)]
        excluded = intervals.subtract([span for s, span in own if not self.selected(selection, s)], spans)
        pieces = self.tidy(intervals.subtract(spans, self.cut))
        pieces = self.bridge(pieces, self.cut + excluded)
        if not pieces:
            return None
        drafts = [self.draft(p, chosen, gaps, unit_id=unit.id) for p in pieces]
        return _Planned(f"unit:{unit.id}", Product.UNIT_CLIPS, naming.unit_label(unit), drafts, notes=self.orphan_note)

    def axis_clip(self, axis: Axis) -> _Planned | None:
        """主軸時間段（吸附到句子邊界）為底，再套用空檔決定、手動調整、勾選與學生版。"""
        selection = self.project.selections.axis_clips
        if not selection.get(axis.id, True):
            return None
        own = [(s, span) for s, span in self.segments if axis.id in s.axis_ids]
        chosen = [(s, span) for s, span in self.segments if self.node_selected(selection, s)]
        unchosen = [(s, span) for s, span in self.segments if not self.node_selected(selection, s)]

        base = [self.snapped(r) for r in axis.ranges] if axis.ranges else [span for _, span in own]
        # 空檔只依使用者的決定納入（Q3）
        gaps = self.merged_gaps({s.id for s, _ in own if self.node_selected(selection, s)})
        base = intervals.subtract(base, [span for _, span in self.gaps])
        base = self._apply_user_edits(intervals.union(base + [span for _, span in gaps]), own)

        excluded = intervals.subtract([span for _, span in unchosen], [span for _, span in chosen])
        pieces = self.tidy(intervals.subtract(base, excluded + self.cut))
        pieces = self.bridge(pieces, self.cut + excluded)
        if not pieces:
            return None
        drafts = [self.draft(p, chosen, gaps, axis_id=axis.id) for p in pieces]
        return _Planned(f"axis:{axis.id}", Product.AXIS_CLIPS, naming.axis_label(axis), drafts, notes=self.orphan_note)

    def _apply_user_edits(self, base: list[Span], own: Sequence[tuple[Segment, Span]]) -> list[Span]:
        """手動縮短的部分扣掉；手動延長且和主軸內容相連的部分加入。"""
        edited = [(s, span) for s, span in own if s.user is not None]
        if not edited:
            return base
        kept = [span for _, span in own]
        trimmed = intervals.subtract([s.snapped for s, _ in edited], kept)
        base = intervals.subtract(base, trimmed)
        added = [
            part
            for s, span in edited
            for part in intervals.subtract([span], [s.snapped])
            if any(part.start_ms <= b.end_ms and part.end_ms >= b.start_ms for b in base)
        ]
        return intervals.union(base + added)

    def condensed(self) -> _Planned | None:
        selection = self.project.selections.condensed
        policy = self.project.settings.heuristics.unreviewed_policy
        deletions: list[tuple[str | None, Span]] = []

        for removal in self.cutlist.removals:
            span = intervals.clip(removal.span, 0, self.duration)
            if span is not None and _removal_applies(removal, self.project):
                deletions.append((removal.id, span))
        for gap, span in self.gaps:
            if gap.decision == GapDecision.DELETE or (
                gap.decision == GapDecision.PENDING and policy.gap == PolicyAction.APPLY
            ):
                deletions.append((gap.id, span))

        chosen = [(s, span) for s, span in self.segments if self.selected(selection, s)]
        unchosen = [(s, span) for s, span in self.segments if not self.selected(selection, s)]
        unchosen_spans = [span for _, span in unchosen]
        unchosen_spans += [span for _, span in self.merged_gaps({s.id for s, _ in unchosen})]
        excluded = intervals.subtract(unchosen_spans, [span for _, span in chosen])
        deletions.extend((None, span) for span in excluded)
        deletions.extend((None, span) for span in self.cut)
        deletions.sort(key=lambda item: (item[1].start_ms, item[1].end_ms))

        whole = [Span(start_ms=0, end_ms=self.duration)]
        pieces = self.tidy(intervals.subtract(whole, [span for _, span in deletions]))
        if not pieces:
            return None
        drafts = [self.draft(p, chosen, self.gaps) for p in pieces]
        title = f"{self._video_stem()} 精簡版"
        return _Planned("condensed", Product.CONDENSED, title, drafts, deletions)

    def highlights(self) -> _Planned | None:
        state = self.project.highlights
        chosen = {c.id: c for c in state.candidates if c.selected}
        ids = [i for i in dict.fromkeys(state.order) if i in chosen]
        rest = sorted((c for c in chosen.values() if c.id not in ids), key=lambda c: (c.effective.start_ms, c.id))
        ids += [c.id for c in rest]

        # 只扣使用者親自按「套用」的刪除；未審核的（含待定的靜音）不動
        removed = [r.span for r in self.cutlist.removals if r.decision == Decision.APPLY]
        drafts: list[_Draft] = []
        used: list[Span] = []
        overlapped: list[str] = []
        emptied: list[str] = []
        for candidate_id in ids:
            candidate = chosen[candidate_id]
            span = intervals.clip(candidate.effective, 0, self.duration)
            if span is None:
                continue
            if intervals.intersect([span], used):
                overlapped.append(candidate_id)
            if not intervals.subtract([span], removed):
                emptied.append(candidate_id)
            labels = highlight_labels(candidate, self.cutlist.segments)
            for part in self.tidy(intervals.subtract([span], used + self.cut + removed)):
                drafts.append(_Draft(part, labels, (candidate_id,)))
            used.append(span)
        if not drafts:
            return None
        notes = (f"精華片段 {'、'.join(overlapped)} 和排在前面的片段重疊，重疊部分只播放一次",) if overlapped else ()
        if emptied:
            notes += (f"精華片段 {'、'.join(emptied)} 的內容已全部被你套用的刪除扣掉，沒有輸出",)
        mid = [i for i in ids if (u := chosen[i].user) and snap.assert_no_mid_cue([u.start_ms, u.end_ms], self.groups)]
        if mid:
            notes += (f"精華片段 {'、'.join(mid)} 的切點落在句子中間",)
        title = f"{self._video_stem()} 重點精華"
        return _Planned("highlights", Product.HIGHLIGHTS, title, drafts, notes=notes, protected=tuple(removed))

    def _video_stem(self) -> str:
        return Path(self.project.inputs.video.path).stem

    def plan(self, products: Sequence[Product]) -> list[_Planned]:
        """依固定順序（單元、主軸、精簡版、精華）產生指定成品。"""
        planned: list[_Planned | None] = []
        if Product.UNIT_CLIPS in products:
            planned.extend(self.unit_clip(u) for u in self.outline.units)
        if Product.AXIS_CLIPS in products:
            planned.extend(self.axis_clip(a) for a in self.outline.axes)
        if Product.CONDENSED in products:
            planned.append(self.condensed())
        if Product.HIGHLIGHTS in products:
            planned.append(self.highlights())
        return [p for p in planned if p is not None]

    def student_cut(self) -> list[Span]:
        """學生版要剪掉的區間：細項的段落（沒有段落時用大綱時間）＋併入這些段落的空檔。"""
        student = self.project.student
        items = {item.id: item for unit in self.outline.units for item in unit.items}
        if student.mode == StudentMode.CUT:
            cut_ids = {i for i, item in items.items() if item.student_note is not None}
            cut_ids |= {i for i, c in student.per_item.items() if c == StudentItemChoice.CUT and i not in items}
        elif student.mode == StudentMode.PER_ITEM:
            cut_ids = {i for i, choice in student.per_item.items() if choice == StudentItemChoice.CUT}
        else:
            return []

        keep = {i for i, c in student.per_item.items() if c == StudentItemChoice.KEEP and i in items}
        spans: list[Span] = []
        seg_ids: set[str] = set()
        covered: set[str] = set()
        for seg, span in self.all_segments:
            if seg.item_id in cut_ids:
                out = [span]
                seg_ids.add(seg.id)
                covered.add(seg.item_id)
                # 和相鄰段落重疊的部分，不論一般版分給誰，學生版一律剪掉；調過又調回原位視同沒調過
                if seg.effective == seg.snapped:
                    out.extend(o.original for o in seg.overlap)
                # 鎖定之後大綱時間又改過：新的時間也剪
                ranges = items[seg.item_id].ranges if seg.item_id in items else []
                if seg.locked and seg.range_index < len(ranges):
                    r = ranges[seg.range_index]
                    if (r.start_ms, r.end_ms) != (seg.outline.start_ms, seg.outline.end_ms):
                        spans.append(self.snapped(r))
                # 消失細項的「剪掉」畫面上看不到、解不掉：大綱時間相同（還原、搬移）且選「保留」的段落要算數。
                # 只認時間相同的：時間只是涵蓋或重疊的保留細項，不能讓原本剪掉的內容跑回學生版
                if student.mode == StudentMode.PER_ITEM and seg.item_id not in items:
                    back = [sp for s, sp in self.segments if s.item_id in keep and s.outline == seg.outline]
                    out = intervals.subtract(out, back)
                spans.extend(out)
        for item_id in cut_ids - covered:
            item = items.get(item_id)
            for r in item.ranges if item else []:
                spans.append(self.snapped(r))
        self.cut_notes = self._cut_notes(cut_ids, covered)
        spans.extend(span for _, span in self.merged_gaps(seg_ids))
        return intervals.union(spans)

    def _cut_notes(self, cut_ids: set[str], covered: set[str]) -> list[tuple[str, str]]:
        """有學生版編註卻剪不到、還沒決定，或被剪掉卻沒有編註的細項。"""
        student = self.project.student
        notes = []
        for unit in self.outline.units:
            for item in unit.items:
                name = f"{naming.unit_label(unit)}細項 {item.no}「{naming.one_line(item.title)}」"
                if item.id in cut_ids and item.id not in covered and not item.ranges:
                    notes.append((unit.id, f"學生版沒有剪掉{name}：大綱沒有時間，這段內容可能還在影片裡，請補上時間"))
                elif item.student_note is not None and item.id not in cut_ids and item.id not in student.per_item:
                    notes.append((unit.id, f"學生版保留了{name}：有學生版編註但還沒決定，請到「逐一決定」選擇"))
                elif item.id in cut_ids and item.student_note is None:
                    notes.append((unit.id, f"學生版剪掉了{name}，但它沒有學生版編註，請核對是否選錯"))
        return notes


def _duration_ms(project: Project, groups: Sequence[SentenceGroup]) -> int:
    if project.media is not None:
        return project.media.duration_ms
    cutlist = project.cutlist
    assert cutlist is not None
    ends = [s.effective.end_ms for s in cutlist.segments]
    ends += [g.span.end_ms for g in cutlist.gaps]
    ends += [g.end_ms for g in groups[-1:]]
    return max(ends, default=0)


def _removal_applies(removal: Removal, project: Project) -> bool:
    if removal.decision != Decision.PENDING:
        return removal.decision == Decision.APPLY
    if removal.kind == RemovalKind.MANUAL:
        return True
    policy = project.settings.heuristics.unreviewed_policy
    return getattr(policy, removal.kind.value) == PolicyAction.APPLY


# ---------------------------------------------------------------------------
# copy 模式的關鍵影格調整
# ---------------------------------------------------------------------------


def _keyframe_at(t: int, keyframes: Sequence[int]) -> int:
    """不大於 ``t`` 的最大關鍵影格；沒有時從 0 開始。"""
    i = bisect_right(keyframes, t) - 1
    return keyframes[i] if i >= 0 else 0


def _adjust_to_keyframes(drafts: Sequence[_Draft], keyframes: Sequence[int]) -> list[_Cluster]:
    """起點移到關鍵影格；調整後在來源上重疊或相接的片段合併，放在其中最早播放的位置。"""
    items = sorted(
        ((_keyframe_at(d.span.start_ms, keyframes), d.span.start_ms, i, d) for i, d in enumerate(drafts)),
        key=lambda item: item[:3],
    )
    clusters: list[_Cluster] = []
    for kf, start, position, draft in items:
        last = clusters[-1] if clusters else None
        if last is not None and kf <= last.end:
            last.end = max(last.end, draft.span.end_ms)
            last.positions.append(position)
            last.origin_ids.extend(i for i in draft.origin_ids if i not in last.origin_ids)
        else:
            clusters.append(_Cluster(kf, draft.span.end_ms, start, [position], draft.labels, list(draft.origin_ids)))
    clusters.sort(key=lambda c: min(c.positions))
    return clusters


def _copy_tail_ms(project: Project) -> int:
    """copy 切段在終點之後最多會多帶的長度：4 格，至少 300 毫秒（聲音也會多約 70 毫秒）。"""
    media = project.media
    frame = 1000 * media.fps_den / media.fps_num if media is not None and media.fps_num else 0
    return max(300, round(4 * frame))


def _deletions(planned: _Planned) -> list[tuple[str | None, Span]]:
    """這支輸出規劃要刪掉的區間 (ID, 區間)。"""
    if planned.deletions is not None:
        return planned.deletions
    spans = [d.span for d in planned.drafts]
    if not spans:
        return []
    hull = Span(start_ms=min(s.start_ms for s in spans), end_ms=max(s.end_ms for s in spans))
    return [(None, hole) for hole in intervals.subtract([hull], spans)]


def _lost_deletions(planned: _Planned, actual: Sequence[Span]) -> list[tuple[str | None, Span]]:
    """被合併回來、完全沒有刪掉的刪除區間。"""
    return [(i, span) for i, span in _deletions(planned) if not intervals.subtract([span], actual)]


def _ineffective_warnings(planned: _Planned, actual: Sequence[Span], warn_ratio: float) -> list[str]:
    """被合併回來、完全沒有刪掉的刪除區間。"""
    deletions = _deletions(planned)
    if not deletions:
        return []
    lost = _lost_deletions(planned, actual)
    if not lost:
        return []

    seconds = intervals.total_ms(span for _, span in lost) / 1000
    ids = [i for i, _ in lost if i]
    shown = "、".join(ids[:10]) + ("…" if len(ids) > 10 else "")
    detail = f"：{shown}" if ids else ""
    warnings = [
        (
            f"copy 模式有 {len(lost)} 處刪除未生效{detail}（附近沒有可用的關鍵影格，前後片段已合併，"
            f"約 {seconds:.1f} 秒仍會保留）"
        )
    ]
    ratio = len(lost) / len(deletions)
    if ratio > warn_ratio:
        warnings.append(
            f"未生效的刪除占 {ratio:.0%}（{len(lost)}／{len(deletions)}），超過 {warn_ratio:.0%}，建議改用重新編碼"
        )
    return warnings


def _leadin_warnings(clusters: Sequence[_Cluster], groups: Sequence[SentenceGroup]) -> list[str]:
    """關鍵影格早於前一句結尾時，開頭會帶到前一句的尾巴（COPY_LEADIN_SPEECH）。"""
    ends = [g.end_ms for g in groups]
    lengths = []
    for cluster in clusters:
        i = bisect_right(ends, cluster.planned_start) - 1  # 前一句
        if i >= 0 and cluster.start < ends[i]:
            lengths.append(ends[i] - cluster.start)
    if not lengths:
        return []
    return [f"copy 模式有 {len(lengths)} 個片段開頭會帶到前一句的尾巴（最長 {max(lengths) / 1000:.1f} 秒）"]


def _pieces(
    planned: _Planned, encode: EncodeMode, keyframes: Sequence[int] | None, planner: _Planner
) -> tuple[EncodeMode, list[Piece], list[str]]:
    """回傳 ``(實際編碼模式, pieces, warnings)``。"""
    warnings = list(planned.notes)
    plain = [
        Piece(
            src_start_ms=d.span.start_ms,
            src_end_ms=d.span.end_ms,
            planned_start_ms=d.span.start_ms,
            labels=d.labels,
            origin_ids=list(d.origin_ids),
        )
        for d in planned.drafts
    ]
    if encode != EncodeMode.COPY:
        return encode, plain, warnings

    clusters = _adjust_to_keyframes(planned.drafts, keyframes) if keyframes else []
    actual = intervals.union(Span(start_ms=c.start, end_ms=c.end) for c in clusters)
    # 學生版剪掉的內容不可以因為切點移到關鍵影格而回到影片裡
    # copy 的片尾會多帶 2–3 格（spike-ffmpeg.md「片尾」），終點貼著剪掉的內容時也算帶到
    tail = _copy_tail_ms(planner.project)
    reach = [Span(start_ms=s.start_ms, end_ms=s.end_ms + tail) for s in actual]
    if planner.cut and (not keyframes or intervals.intersect(reach, planner.cut)):
        warnings.append("copy 模式的關鍵影格切點可能帶到學生版要剪掉的內容，本支改用重新編碼")
        return EncodeMode.REENCODE, plain, warnings
    if planned.protected and (not keyframes or intervals.intersect(reach, planned.protected)):
        warnings.append("copy 模式的關鍵影格切點可能帶回你已套用刪除的內容，本支改用重新編碼")
        return EncodeMode.REENCODE, plain, warnings
    if not keyframes:
        warnings.append("沒有關鍵影格資料，copy 模式的切點未調整，實際內容與長度可能有出入")
        return encode, plain, warnings

    pieces = [
        Piece(
            src_start_ms=c.start,
            src_end_ms=c.end,
            planned_start_ms=c.planned_start,
            labels=c.labels,
            origin_ids=c.origin_ids,
        )
        for c in clusters
    ]
    # positions 依來源順序排列；不是連續遞增代表播放順序被合併改變了
    if any(c.positions != list(range(c.positions[0], c.positions[0] + len(c.positions))) for c in clusters):
        warnings.append("copy 模式下有些片段在來源上重疊，已合併播放，順序和設定的不同")
    ratio = planner.project.settings.encode.copy_ineffective_warn_ratio
    warnings += _ineffective_warnings(planned, actual, ratio)
    warnings += _leadin_warnings(clusters, planner.groups)
    return encode, pieces, warnings


# ---------------------------------------------------------------------------
# 檔名
# ---------------------------------------------------------------------------


def _filename(project: Project, key: str) -> tuple[str, str]:
    assert project.outline is not None
    stem_of_video = Path(project.inputs.video.path).stem
    subdir, stem = naming.default_filename(key, project.outline, stem_of_video, project.outputs.use_subdirs)
    custom = project.student.variant_subdir.strip()
    if key.endswith(":student") and custom:
        # 學生版的第一層固定是「學生版」，換成使用者設定的名稱（淨化後不含路徑分隔符號）
        _, sep, rest = subdir.partition("/")
        subdir = naming.sanitize(custom) + sep + rest
    override = project.outputs.filename_overrides.get(key)
    if override:
        stem = naming.sanitize(override)
    return subdir, stem


def _dedupe_names(specs: list[RenderSpec]) -> None:
    folders: dict[str, list[RenderSpec]] = {}
    for spec in specs:
        folders.setdefault(spec.subdir.casefold(), []).append(spec)
    for group in folders.values():
        for spec, stem in zip(group, naming.dedupe([s.filename_stem for s in group]), strict=True):
            spec.filename_stem = stem


def _subtitle_spec(project: Project, product: Product) -> SubtitleSpec:
    track = project.settings.title_track
    levels = set(track.levels)
    if product == Product.AXIS_CLIPS:  # 主軸短片一定同時顯示主軸和當下的原單元
        levels |= {TitleLevel.AXIS, TitleLevel.UNIT}
    return SubtitleSpec(
        sidecar_srt=project.outputs.sidecar_srt,
        ass=project.outputs.ass,
        title_levels=[level for level in TitleLevel if level in levels],
        title_mode=track.mode,
        first_n_ms=track.first_n_ms,
    )


# ---------------------------------------------------------------------------
# 公開介面
# ---------------------------------------------------------------------------


def plan_outputs(project: Project, cues: Sequence[Cue], keyframes: Sequence[int] | None) -> list[RenderSpec]:
    """依 outputs／selections／student 設定產生所有 RenderSpec（順序：單元、主軸、精簡版、精華，然後學生版）。

    - 單元短片（Q1）：勾選細項之 Segment 實際生效範圍的聯集，依時間排序；單元沒有細項時用單元範圍；
      Gap decision=merge_prev/merge_next 時併入對應段落；未決定的空檔不納入（Q3）。
    - 主軸短片：主軸時間段依時間順序串接，labels 標註當下所屬單元。
    - 精簡版：全長扣掉生效的刪除（decision=apply，或 pending 且 unreviewed_policy 為 apply）。
    - 精華：``highlights.order`` 的順序，只含 ``selected`` 的候選。
    - copy 模式：起點調整到不大於規劃起點的最大關鍵影格；兩段之間找不到關鍵影格時合併並在 warnings 說明
      （``keyframes`` 為 None 時不調整，並加警告）。pieces 不重疊、依序排列。
    - 檔名：``outputs.filename_overrides[key]`` 優先，否則 ``naming.default_filename``。

    學生版（``outputs.student_variant`` 且 ``student.mode`` 為 cut／per_item）的 copy 切點若會帶到剪掉的內容，
    該支改用重新編碼。沒有任何片段的輸出不列出。``est_seconds`` 不在這裡填（見 ``render.estimate_render_seconds``）。
    尚未分析（沒有大綱或剪輯清單）時丟出 ``ValueError``。
    """
    if project.outline is None or project.cutlist is None:
        raise ValueError("專案尚未分析完成（缺少大綱或剪輯清單），無法規劃輸出")
    planner = _Planner(project, snap.build_groups(cues))
    outputs = project.outputs
    enabled = [p for p in Product if outputs.products[p].enabled]
    keyframes = sorted(keyframes) if keyframes is not None else None

    specs: list[RenderSpec] = []

    def emit(student: bool) -> None:
        for planned in planner.plan(enabled):
            encode, pieces, warnings = _pieces(planned, outputs.products[planned.product].encode, keyframes, planner)
            actual = [Span(start_ms=p.src_start_ms, end_ms=p.src_end_ms) for p in pieces]
            key = f"{planned.key}:student" if student else planned.key
            if student:
                warnings = [t for uid, t in planner.cut_notes if planned.product != Product.UNIT_CLIPS or planned.key == f"unit:{uid}"] + warnings
            subdir, stem = _filename(project, key)
            specs.append(
                RenderSpec(
                    key=key,
                    product=planned.product,
                    student=student,
                    display_title=planned.display_title + (_STUDENT_TITLE_SUFFIX if student else ""),
                    filename_stem=stem,
                    subdir=subdir,
                    encode=encode,
                    pieces=pieces,
                    expected_duration_ms=sum(p.src_end_ms - p.src_start_ms for p in pieces),
                    subtitle=_subtitle_spec(project, planned.product),
                    warnings=warnings,
                    removal_count=len(_deletions(planned)),
                    copy_ineffective_count=len(_lost_deletions(planned, actual)) if encode == EncodeMode.COPY else 0,
                )
            )

    emit(student=False)
    if outputs.student_variant and project.student.mode != StudentMode.MARK:
        planner.cut = planner.student_cut()
        emit(student=True)
    _dedupe_names(specs)
    return specs


def estimate_lengths(project: Project) -> LengthEstimates:
    """各成品的支數與總長度（不考慮關鍵影格），給大綱畫面即時顯示；10 單元的資料要在 50ms 內完成。

    四種成品都回傳（不論是否啟用），只算一般版；尚未分析時全部是 0。
    沒有字幕可吸附，主軸時間直接用大綱時間，和 ``plan_outputs`` 可能有少量差距。
    """
    estimates = {product: ProductEstimate() for product in Product}
    if project.outline is None or project.cutlist is None:
        return estimates
    for planned in _Planner(project, []).plan(list(Product)):
        estimate = estimates[planned.product]
        estimate.count += 1
        estimate.total_ms += sum(d.span.duration_ms for d in planned.drafts)
    return estimates
