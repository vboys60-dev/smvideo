"""report.md 與 chapters.txt（T25 擁有，需求 7.5）。

刪除的計算方式（report 與章節共用）：
- 「已套用」：removal.decision=apply；gap.decision=delete。
- 「未審核，依設定套用」：decision=pending，且 ``Settings.heuristics.unreviewed_policy`` 對應的值為 apply。
  手動刪除（kind=manual）的待定項目一律視為套用（輸出時實際就是這樣做），不看設定。
  章節短片不納入未決定的空檔（Q3），這裡的空檔規則只用在精簡版的刪除統計。
- 其他（拒絕、待確認且設定為保留、合併、獨立）不計入刪除總時間。

copy 模式未生效的刪除：精簡版是 copy 時，實測片段的來源範圍 ``[src_start_ms, src_end_ms)`` 是關鍵影格對齊後的實際範圍。
落在這些範圍內的刪除區段，代表切點被移到關鍵影格而沒有真正刪掉，列在報告中。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

from smartcut.core.chapters import build_chapters
from smartcut.core.intervals import total_ms
from smartcut.core.models import (
    Cutlist,
    Decision,
    Flag,
    Gap,
    GapDecision,
    IssueSeverity,
    MeasuredPiece,
    OutlineTree,
    PieceLabels,
    PolicyAction,
    Project,
    RemovalKind,
    RenderResult,
    RenderStatus,
    Removal,
    Span,
    TypoDecision,
    UnreviewedPolicy,
)
from smartcut.core.naming import one_line
from smartcut.core.project_io import atomic_write_text
from smartcut.core.timecode import format_clock

MIN_YOUTUBE_CHAPTERS = 3
"""YouTube 至少需要這麼多章節才會啟用章節。"""

_SNIPPET_CHARS = 40

_APPLIED = "已套用"
_POLICY_APPLY = "未審核，依設定套用"
_POLICY_KEEP = "未審核，依設定保留"
_REJECTED = "已拒絕（保留）"
_EFFECTIVE_STATES = frozenset({_APPLIED, _POLICY_APPLY})
_PENDING_STATES = frozenset({_POLICY_APPLY, _POLICY_KEEP})

_KIND_LABELS = {
    RemovalKind.SILENCE.value: "靜音",
    RemovalKind.RESTART.value: "口誤重來",
    RemovalKind.REPEAT.value: "重複",
    RemovalKind.OFFTOPIC.value: "離題",
    RemovalKind.MANUAL.value: "手動",
    "gap": "空檔",
}


@dataclass(frozen=True)
class _Cut:
    id: str
    kind: str  # RemovalKind 的值，或 "gap"
    span: Span
    state: str
    detail: str


def _t(ms: int) -> str:
    return format_clock(ms, 3)


def _md(value: object) -> str:
    text = one_line(str(value)).replace("|", "\\|")
    return text or " "


def _snippet(text: str) -> str:
    flat = one_line(text)
    return flat if len(flat) <= _SNIPPET_CHARS else flat[:_SNIPPET_CHARS] + "…"


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    if not rows:
        return ["（無）"]
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(_md(c) for c in row) + " |" for row in rows]
    return lines


def _bullets(items: Sequence[str]) -> list[str]:
    return [f"- {item}" for item in items] if items else ["（無）"]


def _policy_action(policy: UnreviewedPolicy, kind: str) -> PolicyAction:
    mapping = {
        RemovalKind.SILENCE.value: policy.silence,
        RemovalKind.RESTART.value: policy.restart,
        RemovalKind.REPEAT.value: policy.repeat,
        RemovalKind.OFFTOPIC.value: policy.offtopic,
        RemovalKind.MANUAL.value: PolicyAction.APPLY,  # 待定的手動刪除一律視為套用
    }
    return mapping.get(kind, PolicyAction.KEEP)


def _cuts(cutlist: Cutlist, policy: UnreviewedPolicy) -> list[_Cut]:
    """所有與刪除有關的項目（含待確認者），依 removals、gaps 的順序。"""
    cuts: list[_Cut] = []
    for rem in cutlist.removals:
        cuts.append(_removal_cut(rem, policy))
    for gap in cutlist.gaps:
        cut = _gap_cut(gap, policy)
        if cut is not None:
            cuts.append(cut)
    return cuts


def _removal_cut(rem: Removal, policy: UnreviewedPolicy) -> _Cut:
    if rem.decision == Decision.APPLY:
        state = _APPLIED
    elif rem.decision == Decision.REJECT:
        state = _REJECTED
    else:
        state = _POLICY_APPLY if _policy_action(policy, rem.kind.value) == PolicyAction.APPLY else _POLICY_KEEP
    return _Cut(id=rem.id, kind=rem.kind.value, span=rem.span, state=state, detail=rem.reason)


def _gap_cut(gap: Gap, policy: UnreviewedPolicy) -> _Cut | None:
    if gap.decision == GapDecision.DELETE:
        state = _APPLIED
    elif gap.decision == GapDecision.PENDING:
        state = _POLICY_APPLY if policy.gap == PolicyAction.APPLY else _POLICY_KEEP
    else:
        return None  # 合併或獨立：保留
    return _Cut(id=gap.id, kind="gap", span=gap.span, state=state, detail=_snippet(gap.text))


def _overlap(a: Span, start: int, end: int) -> int:
    return max(0, min(a.end_ms, end) - max(a.start_ms, start))


def _condensed(results: Sequence[RenderResult]) -> RenderResult | None:
    return next((r for r in results if r.key == "condensed" and r.status == RenderStatus.DONE and r.measured), None)


def _identity_pieces(pieces: Sequence[MeasuredPiece]) -> list[MeasuredPiece]:
    """原始影片版本：時間軸恆等映射（與 test_chapters 的 O() 相同），只保留有長度的片段。"""
    out: list[MeasuredPiece] = []
    for p in pieces:
        if p.src_end_ms <= p.src_start_ms:
            continue
        out.append(
            MeasuredPiece(
                src_start_ms=p.src_start_ms,
                src_end_ms=p.src_end_ms,
                out_offset_ms=p.src_start_ms,
                out_dur_ms=p.src_end_ms - p.src_start_ms,
                labels=p.labels,
            )
        )
    return out


def _unit_range_pieces(outline: OutlineTree) -> list[MeasuredPiece]:
    """尚未輸出精簡版時，原始影片版本直接用大綱的單元範圍。"""
    out: list[MeasuredPiece] = []
    for unit in outline.units:
        if unit.range is None or unit.range.end_ms <= unit.range.start_ms:
            continue
        out.append(
            MeasuredPiece(
                src_start_ms=unit.range.start_ms,
                src_end_ms=unit.range.end_ms,
                out_offset_ms=unit.range.start_ms,
                out_dur_ms=unit.range.end_ms - unit.range.start_ms,
                labels=PieceLabels(unit_id=unit.id),
            )
        )
    return out


def _chapter_blocks(results: Sequence[RenderResult], outline: OutlineTree) -> tuple[bool, str, str]:
    """回傳 (是否有精簡版, 精簡版章節文字, 原始影片版本章節文字)。"""
    condensed = _condensed(results)
    if condensed is None:
        return False, "", build_chapters(_unit_range_pieces(outline), outline)
    cond_text = build_chapters(condensed.measured, outline)
    orig_text = build_chapters(_identity_pieces(condensed.measured), outline)
    return True, cond_text, orig_text


def _chapter_count(text: str) -> int:
    return len(text.split("\n")) if text else 0


def _chapter_count_text(text: str) -> str:
    return f"{_chapter_count(text)} 個"


def _chapter_lines(text: str) -> list[str]:
    if not text:
        return ["※ 沒有可用的章節（沒有單元片段）", _chapter_warning(0)]
    lines = text.split("\n")
    if len(lines) < MIN_YOUTUBE_CHAPTERS:
        lines.append(_chapter_warning(len(lines)))
    return lines


def _chapter_warning(count: int) -> str:
    return (
        f"※ 注意：YouTube 至少需要 {MIN_YOUTUBE_CHAPTERS} 個章節才會啟用章節，"
        f"這裡只有 {count} 個，YouTube 不會顯示章節。"
    )


def _pct(part: int, whole: int) -> str:
    return f"{part * 100 / whole:.1f}%" if whole > 0 else "—"


def _render_results_section(results: Sequence[RenderResult]) -> list[str]:
    rows = []
    notes: list[str] = []
    for r in results:
        if r.status == RenderStatus.DONE:
            expected = r.duration_ms - r.duration_error_ms
            rows.append([r.key, "完成", _t(expected), _t(r.duration_ms), r.duration_error_ms, r.encoder or "—"])
        else:
            rows.append([r.key, r.status.value, "—", "—", "—", r.encoder or "—"])
        notes += [f"[{r.key}] {w}" for w in r.warnings]
        if r.error:
            notes.append(f"[{r.key}] 錯誤：{r.error}")
    lines = _table(["輸出", "狀態", "預期長度", "實測長度", "誤差（毫秒）", "編碼"], rows)
    if notes:
        lines += ["", "渲染警告：", *_bullets(notes)]
    return lines


def write_report(project: Project, results: Sequence[RenderResult], path: str | PathLike[str]) -> None:
    """寫出 report.md：各段長度、刪掉的總時間、待確認項目、大綱時間疑點（outline_issues、review_notes）、
    copy 模式未生效的刪除、錯字修正數、``MID_CUE_MANUAL`` 清單、未審核項目。"""
    lines: list[str] = [f"# 處理報告：{one_line(project.name)}", ""]
    cutlist = project.cutlist
    outline = project.outline
    if cutlist is None:
        lines += ["尚未分析，沒有剪輯清單可以報告。"]
        atomic_write_text(Path(path), "\n".join(lines) + "\n")
        return

    policy = project.settings.heuristics.unreviewed_policy
    cuts = _cuts(cutlist, policy)
    effective = [c for c in cuts if c.state in _EFFECTIVE_STATES]
    pending = [c for c in cuts if c.state in _PENDING_STATES]
    removed_ms = total_ms(c.span for c in effective)
    media_ms = project.media.duration_ms if project.media is not None else 0
    live = [s for s in cutlist.segments if Flag.ORPHAN not in s.flags]
    orphan_count = len(cutlist.segments) - len(live)
    seg_total = sum(s.effective.duration_ms for s in live)
    typo_fixed = [t for t in project.typos if t.decision == TypoDecision.FIXED and t.fixed_text is not None]
    typo_pending = [t for t in project.typos if t.decision == TypoDecision.PENDING]
    typo_ignored = [t for t in project.typos if t.decision == TypoDecision.IGNORED]
    # GAP_PENDING 的空檔本身已列在待確認；Issue 的 refs 指到的段落只列 Issue 一次。
    pending_issues = [i for i in cutlist.issues if i.severity == IssueSeverity.PENDING and i.code != "GAP_PENDING"]
    issue_refs = {ref for i in pending_issues for ref in i.refs}
    flagged_pending = [s for s in live if Flag.PENDING_REVIEW in s.flags and s.id not in issue_refs]
    pending_lines = [
        f"段落 {s.id}（{s.unit_id} {s.item_id or ''}）：{', '.join(f.value for f in s.flags)}，"
        f"範圍 {_t(s.effective.start_ms)}–{_t(s.effective.end_ms)}"
        for s in flagged_pending
    ]
    pending_lines += [
        f"刪除候選 {c.id}（{_KIND_LABELS.get(c.kind, c.kind)}）：{_t(c.span.start_ms)}–{_t(c.span.end_ms)}，"
        f"{c.state}，{c.detail}"
        for c in pending
        if c.kind != "gap"
    ]
    pending_lines += [
        f"空檔 {c.id}：{_t(c.span.start_ms)}–{_t(c.span.end_ms)}，{c.state}，字幕：{c.detail}"
        for c in pending
        if c.kind == "gap"
    ]
    pending_lines += [
        f"錯字 {t.id}（字幕 {t.cue_id}）：{t.original} → {t.suggestion or '（無建議）'}，{t.reason}"
        for t in typo_pending
    ]
    pending_lines += [
        f"清單提示 {i.id}：{i.message}" + (f"（{', '.join(i.refs)}）" if i.refs else "") for i in pending_issues
    ]
    pending_count = len(pending_lines)
    chapters_has_cond, cond_chapters, orig_chapters = _chapter_blocks(results, outline) if outline else (False, "", "")
    review_text = (
        f"已於 {project.review.confirmed_at} 確認"
        if project.review.confirmed_at
        else "尚未確認（輸出前需要在 GUI 確認）"
    )

    # --- 摘要 ---
    lines += [
        "## 摘要",
        "",
        f"- 影片：{Path(project.inputs.video.path).name}（長度 {_t(media_ms)}）",
        f"- 剪輯清單產生時間：{cutlist.generated_at}",
        f"- 審核狀態：{review_text}",
        f"- 內容段落：{len(live)} 段，合計 {_t(seg_total)}"
        + (f"（另有 {orphan_count} 段對應的大綱已不存在，未計入）" if orphan_count else ""),
        f"- 刪掉的總時間：{_t(removed_ms)}（占影片 {_pct(removed_ms, media_ms)}）",
        f"- 待確認項目：{pending_count} 項",
        f"- 錯字：已修正 {len(typo_fixed)} 處，待確認 {len(typo_pending)} 處，略過 {len(typo_ignored)} 處",
        f"- 章節：精簡版 {_chapter_count_text(cond_chapters) if chapters_has_cond else '未輸出'}，"
        f"原始影片版本 {_chapter_count_text(orig_chapters)}",
        "",
    ]

    # --- 各段長度 ---
    titles = {item.id: one_line(item.title) for u in outline.units for item in u.items} if outline else {}
    seg_rows = []
    for seg in live:
        item_label = f"{seg.item_id or ''} {titles.get(seg.item_id or '', '')}".strip() or "（單元範圍）"
        flags = ", ".join(f.value for f in seg.flags)
        seg_rows.append(
            [
                seg.id,
                seg.unit_id,
                item_label,
                _t(seg.effective.start_ms),
                _t(seg.effective.end_ms),
                _t(seg.effective.duration_ms),
                flags,
            ]
        )
    seg_rows.append(["合計", "", "", "", "", _t(seg_total), ""])
    lines += ["## 各段長度", "", *_table(["段落", "單元", "細項", "起點", "終點", "長度", "旗標"], seg_rows), ""]

    # --- 輸出結果 ---
    lines += ["## 輸出結果", "", *(_render_results_section(results) if results else ["（尚未輸出）"]), ""]

    # --- 刪除總時間 ---
    state_rows = []
    for state in (_APPLIED, _POLICY_APPLY, _POLICY_KEEP, _REJECTED):
        group = [c for c in cuts if c.state == state]
        state_rows.append([state, len(group), _t(total_ms(c.span for c in group))])
    lines += [
        "## 刪除總時間",
        "",
        f"刪掉的總時間（合併重疊後）：**{_t(removed_ms)}**，占影片 {_pct(removed_ms, media_ms)}。"
        "「未審核，依設定套用」的項目已計入上述時間，但仍列在待確認項目中。",
        "",
        *_table(["狀態", "項目數", "時間長度（未合併）"], state_rows),
        "",
        "列入刪除的項目：",
        "",
        *_table(
            ["ID", "種類", "起點", "終點", "長度", "狀態", "說明"],
            [
                [c.id, _KIND_LABELS.get(c.kind, c.kind), _t(c.span.start_ms), _t(c.span.end_ms),
                 _t(c.span.duration_ms), c.state, c.detail]
                for c in effective
            ],
        ),
        "",
    ]

    # --- 待確認項目 ---
    lines += ["## 待確認項目", "", *_bullets(pending_lines), ""]

    # --- 大綱疑點 ---
    outline_lines: list[str] = []
    if outline is not None:
        outline_lines += [
            f"{o.id}（{o.kind.value}）{_t(o.span.start_ms)}–{_t(o.span.end_ms)}：{o.message}"
            + (f"（涉及 {', '.join(o.refs)}）" if o.refs else "")
            for o in outline.outline_issues
        ]
        outline_lines += [
            "原稿複查：" + n.text + ("（" + "、".join(r.raw or _t(r.start_ms) for r in n.ranges) + "）" if n.ranges else "")
            for n in outline.review_notes
        ]
        outline_lines += [f"解析警告 [{w.code.value}] {w.message}" + (f"（{w.raw}）" if w.raw else "") for w in outline.warnings]
    lines += ["## 大綱疑點", "", *_bullets(outline_lines), ""]

    # --- 剪輯清單提示 ---
    lines += [
        "## 剪輯清單提示",
        "",
        *_bullets(
            [
                f"{i.id} [{i.severity.value}] {i.code}：{i.message}" + (f"（{', '.join(i.refs)}）" if i.refs else "")
                for i in cutlist.issues
            ]
        ),
        "",
    ]

    # --- copy 模式未生效的刪除 ---
    lines += ["## copy 模式未生效的刪除", ""]
    condensed = _condensed(results)
    if condensed is None:
        lines += ["（尚未輸出精簡版，無法判斷）", ""]
    elif condensed.encoder != "copy":
        lines += [f"精簡版以 {condensed.encoder or '重新編碼'} 輸出，沒有 copy 模式的切點限制。", ""]
    else:
        ineffective: list[list[object]] = []
        lost_total = 0
        for cut in effective:
            lost = sum(_overlap(cut.span, m.src_start_ms, m.src_end_ms) for m in condensed.measured)
            if lost > 0:
                lost_total += lost
                ineffective.append([cut.id, _t(cut.span.start_ms), _t(cut.span.end_ms), _t(lost), cut.state])
        lines += _table(["刪除 ID", "起點", "終點", "未生效長度", "狀態"], ineffective)
        effective_total = total_ms(c.span for c in effective)
        ratio = lost_total / effective_total if effective_total > 0 else 0.0
        lines.append("")
        lines.append(
            f"未生效比例：{ratio * 100:.1f}%（門檻 {project.settings.encode.copy_ineffective_warn_ratio * 100:.0f}%）"
        )
        if ratio > project.settings.encode.copy_ineffective_warn_ratio:
            lines.append("⚠ 超過門檻，建議把精簡版改為重新編碼（輸出設定）。")
        lines.append("")

    # --- 錯字修正 ---
    lines += [
        "## 錯字修正",
        "",
        f"修正 {len(typo_fixed)} 處（只有決定為已修正且有修正文字者才會輸出）；"
        f"略過 {len(typo_ignored)} 處；待確認 {len(typo_pending)} 處。",
        "",
        *_bullets([f"{t.id}（字幕 {t.cue_id}）：{t.original} → {t.fixed_text}" for t in typo_fixed]),
        "",
    ]

    # --- MID_CUE_MANUAL ---
    mid = [s for s in cutlist.segments if Flag.MID_CUE_MANUAL in s.flags]
    mid_lines = [
        f"{s.id}（{s.unit_id} {s.item_id or ''}）：{_t(s.effective.start_ms)}–{_t(s.effective.end_ms)}"
        for s in mid
    ]
    mid_lines += [f"清單提示 {i.id}：{i.message}" for i in cutlist.issues if i.code == Flag.MID_CUE_MANUAL.value]
    lines += ["## MID_CUE_MANUAL 清單", "", "手動切點落在句子中間，輸出時可能切到半句話。", "", *_bullets(mid_lines), ""]

    # --- 章節 ---
    lines += ["## 章節", ""]
    if not chapters_has_cond:
        lines.append("尚未輸出精簡版，章節時間為原始影片時間。")
    lines.append(f"- 精簡版章節：{_chapter_count_text(cond_chapters) if chapters_has_cond else '未輸出'}")
    lines.append(f"- 原始影片版本章節：{_chapter_count_text(orig_chapters)}")
    if chapters_has_cond and _chapter_count(cond_chapters) < MIN_YOUTUBE_CHAPTERS:
        lines.append(f"- {_chapter_warning(_chapter_count(cond_chapters))}")
    if _chapter_count(orig_chapters) < MIN_YOUTUBE_CHAPTERS:
        lines.append(f"- {_chapter_warning(_chapter_count(orig_chapters))}")
    lines.append("")

    atomic_write_text(Path(path), "\n".join(lines) + "\n")


def write_chapters(results: Sequence[RenderResult], outline: OutlineTree, path: str | PathLike[str]) -> None:
    """寫出 chapters.txt：精簡版的章節（``key == "condensed"`` 的實測 pieces），另附原始影片版本。

    兩份都寫時各有一個標題。少於 ``MIN_YOUTUBE_CHAPTERS`` 章時在該段下方加注意事項。
    """
    has_cond, cond_text, orig_text = _chapter_blocks(results, outline)
    lines: list[str] = []
    if has_cond:
        lines += ["【精簡版】（章節時間以精簡版為準）", *_chapter_lines(cond_text), "", "【原始影片版本】（章節時間為原始影片的時間）"]
    else:
        lines.append("※ 尚未輸出精簡版，以下章節時間為原始影片的時間")
    lines += _chapter_lines(orig_text)
    atomic_write_text(Path(path), "\n".join(lines) + "\n")
