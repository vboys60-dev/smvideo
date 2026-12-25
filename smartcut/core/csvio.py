"""cutlist.csv 匯出與匯回（T25 擁有，需求 7.5）。UTF-8 BOM、CRLF、固定欄位。

列的種類與可編輯欄位（每一列只能改自己種類允許的欄位，其他欄位必須和匯出時一致）：

=========  ==========================  ====================================================
種類       可編輯欄位                  action 允許的值（對應的模型欄位）
=========  ==========================  ====================================================
segment    start、end、action、note    keep（段落沒有決定欄位，只能維持 keep）；start/end → ``Segment.user``，note → ``Segment.note``
gap        action                      pending、merge_prev、merge_next、delete、standalone（→ ``Gap.decision``）
removal    start、end、action          delete＝套用（APPLY）、keep＝拒絕（REJECT）、pending（→ ``Removal.decision``）
=========  ==========================  ====================================================

匯回規則：
- 依 ``id`` 比對；未知 ID、重複 ID 一律拒絕並列在 ``DiffReport.unknown_ids`` 與 ``rejected``。
- 不可編輯欄位（含 ``type``、``duration``、``outline_start`` 等）和目前專案的匯出值不同，就拒絕整列。
- 時間用 ``timecode.parse_timecode`` 寬鬆解析；無法解析、結束早於開始、超出影片長度的列整列拒絕。
- 拒絕是逐列的：有任何非法修改的列整列不套用，其他合法列照常套用。
- 欄位以標題列的名稱對應，Excel 調整欄位順序不影響匯回；缺少的欄位不檢查、不套用。
"""

from __future__ import annotations

import codecs
import csv
import io
from os import PathLike
from pathlib import Path
from typing import Any

from smartcut.core import cutlist as cutlist_mod
from smartcut.core.models import (
    GapPatch,
    RemovalPatch,
    SegmentPatch,
    Cutlist,
    Decision,
    DiffReport,
    FieldChange,
    Gap,
    GapDecision,
    OutlineTree,
    Project,
    RejectedItem,
    Removal,
    Segment,
    Span,
)
from smartcut.core.project_io import atomic_write_text
from smartcut.core.timecode import TimecodeError, format_clock, parse_timecode

CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "type",  # segment / gap / removal
    "axis",
    "unit",
    "item",
    "outline_start",
    "outline_end",
    "start",
    "end",
    "duration",
    "action",  # keep / delete / pending / merge_prev / merge_next / standalone
    "reason",
    "text",
    "flags",
    "note",
)
EDITABLE_COLUMNS: frozenset[str] = frozenset({"start", "end", "action", "note"})

_TIME_COLUMNS: frozenset[str] = frozenset({"outline_start", "outline_end", "start", "end", "duration"})
_EDITABLE_BY_TYPE: dict[str, frozenset[str]] = {
    "segment": frozenset({"start", "end", "action", "note"}),
    "gap": frozenset({"action"}),
    "removal": frozenset({"start", "end", "action"}),
}
_ACTIONS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "segment": ("keep",),
    "gap": tuple(d.value for d in GapDecision),
    "removal": ("delete", "keep", "pending"),
}
_ACTION_TO_DECISION: dict[str, Decision] = {
    "delete": Decision.APPLY,
    "keep": Decision.REJECT,
    "pending": Decision.PENDING,
}
_DECISION_TO_ACTION: dict[Decision, str] = {v: k for k, v in _ACTION_TO_DECISION.items()}

_Entry = tuple[str, Any, dict[str, str]]  # (列種類, 模型物件, 匯出時的欄位值)


def _fmt(ms: int) -> str:
    return format_clock(ms, 3)


def _norm(text: str | None) -> str:
    """統一換行並去掉前後空白（Excel 存檔可能把儲存格內的換行改成 CRLF）。"""
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _item_titles(outline: OutlineTree | None) -> dict[str, str]:
    if outline is None:
        return {}
    return {item.id: _norm(item.title) for unit in outline.units for item in unit.items}


def _entries(cutlist: Cutlist, outline: OutlineTree | None) -> list[_Entry]:
    """依 segments、gaps、removals 的順序產生每列的匯出值。"""
    titles = _item_titles(outline)
    entries: list[_Entry] = []
    for seg in cutlist.segments:
        eff = seg.effective
        row = {
            "id": seg.id,
            "type": "segment",
            "axis": ";".join(seg.axis_ids),
            "unit": seg.unit_id,
            "item": seg.item_id or "",
            "outline_start": _fmt(seg.outline.start_ms),
            "outline_end": _fmt(seg.outline.end_ms),
            "start": _fmt(eff.start_ms),
            "end": _fmt(eff.end_ms),
            "duration": _fmt(eff.duration_ms),
            "action": "keep",
            "reason": seg.match.evidence,
            "text": titles.get(seg.item_id or "", ""),
            "flags": ";".join(f.value for f in seg.flags),
            "note": seg.note,
        }
        entries.append(("segment", seg, row))
    for gap in cutlist.gaps:
        row = {
            "id": gap.id,
            "type": "gap",
            "axis": "",
            "unit": "",
            "item": "",
            "outline_start": "",
            "outline_end": "",
            "start": _fmt(gap.span.start_ms),
            "end": _fmt(gap.span.end_ms),
            "duration": _fmt(gap.span.duration_ms),
            "action": gap.decision.value,
            "reason": f"前段 {gap.prev_seg or '-'}／後段 {gap.next_seg or '-'}",
            "text": gap.text,
            "flags": "",
            "note": "",
        }
        entries.append(("gap", gap, row))
    for rem in cutlist.removals:
        row = {
            "id": rem.id,
            "type": "removal",
            "axis": "",
            "unit": "",
            "item": "",
            "outline_start": "",
            "outline_end": "",
            "start": _fmt(rem.span.start_ms),
            "end": _fmt(rem.span.end_ms),
            "duration": _fmt(rem.span.duration_ms),
            "action": _DECISION_TO_ACTION[rem.decision],
            "reason": rem.reason,
            "text": rem.removed_text,
            "flags": rem.kind.value,
            "note": "",
        }
        entries.append(("removal", rem, row))
    return entries


def export_csv(cutlist: Cutlist, outline: OutlineTree | None, path: str | PathLike[str]) -> None:
    """匯出 CSV；時間用 ``HH:MM:SS.mmm``。UTF-8 BOM、CRLF、欄位依 ``CSV_COLUMNS``。"""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for _kind, _obj, row in _entries(cutlist, outline):
        # 儲存格內的換行也寫成 CRLF，整個檔案的換行才會一致
        writer.writerow([_norm(row[col]).replace("\n", "\r\n") for col in CSV_COLUMNS])
    # 原子寫入：目標是符號連結時換掉連結本身，不寫穿到它指的檔案
    atomic_write_text(Path(path), "\ufeff" + buf.getvalue())


def _decode(data: bytes) -> str:
    """UTF-8（可有 BOM）優先；Excel 中文版常存成 Big5／CP950；UTF-16 也容忍。"""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp950"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("無法辨識 CSV 的文字編碼（支援 UTF-8 與 Big5／CP950）")


def _read_table(path: str | PathLike[str]) -> tuple[dict[str, int], list[tuple[int, list[str]]]]:
    """回傳 (標題列的欄位名稱→位置, [(資料列號從 1 起, 儲存格清單)])。"""
    text = _decode(Path(path).read_bytes())
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows:
        raise ValueError("CSV 檔案是空的")
    columns = {name.strip(): i for i, name in enumerate(rows[0]) if name.strip()}
    if "id" not in columns:
        raise ValueError("CSV 缺少 id 欄位")
    return columns, [(n, cells) for n, cells in enumerate(rows[1:], start=1)]


def _same(col: str, cell: str, expected: str) -> bool:
    """不可編輯欄位是否與匯出值相同。時間欄位以解析後的毫秒比較，Excel 改寫格式不算修改。"""
    if _norm(cell) == _norm(expected):
        return True
    if col in _TIME_COLUMNS and _norm(cell) and _norm(expected):
        try:
            return parse_timecode(cell) == parse_timecode(expected)
        except TimecodeError:
            return False
    return False


def _current_span(obj: Any) -> Span | None:
    if isinstance(obj, Segment):
        return obj.effective
    if isinstance(obj, Removal):
        return obj.span
    return None


def _not_editable_reason(col: str, kind: str) -> str:
    if col in EDITABLE_COLUMNS:
        return f"{kind} 列的 {col} 不能編輯"
    return f"欄位 {col} 不能修改（只能修改 start、end、action、note）"


def import_csv(project: Project, path: str | PathLike[str], dry_run: bool = False) -> tuple[Project, DiffReport]:
    """依 ID 比對，只套用 ``EDITABLE_COLUMNS``；時間解析寬鬆（``timecode.parse_timecode``，Excel 可能改成 ``1:02.5``）。

    非法修改列在 ``rejected`` 並拒絕；回傳新的 Project（不修改輸入）與差異報告。``dry_run`` 時回傳原 project。
    """
    columns, data = _read_table(path)
    cutlist = project.cutlist
    index: dict[str, _Entry] = {}
    if cutlist is not None:
        for kind, obj, row in _entries(cutlist, project.outline):
            index[row["id"]] = (kind, obj, row)
    media_end = project.media.duration_ms if project.media is not None else None

    changed: list[FieldChange] = []
    rejected: list[RejectedItem] = []
    unknown: list[str] = []
    seen: set[str] = set()
    updates: list[tuple[str, dict[str, Any]]] = []

    for row_no, cells in data:
        rec = {name: (cells[i] if i < len(cells) else "") for name, i in columns.items()}
        if not any(value.strip() for value in rec.values()):
            continue
        row_id = _norm(rec["id"])
        if not row_id:
            rejected.append(RejectedItem(index=row_no, id=None, field="id", reason="缺少 ID"))
            continue
        if row_id not in index:
            unknown.append(row_id)
            rejected.append(RejectedItem(index=row_no, id=row_id, field="id", reason="未知的 ID"))
            continue
        if row_id in seen:
            rejected.append(RejectedItem(index=row_no, id=row_id, field="id", reason="ID 重複，只採用第一列"))
            continue
        seen.add(row_id)

        kind, obj, expected = index[row_id]
        allowed = _EDITABLE_BY_TYPE[kind]
        problems: list[RejectedItem] = []
        edits: dict[str, Any] = {}
        row_changes: list[FieldChange] = []

        def problem(field: str, reason: str) -> None:
            problems.append(RejectedItem(index=row_no, id=row_id, field=field, reason=reason))

        # 1. 不可編輯欄位必須和目前專案的匯出值相同
        for col in CSV_COLUMNS:
            if col == "id" or col not in rec:
                continue
            if col in allowed:
                continue
            if not _same(col, rec[col], expected[col]):
                problem(col, _not_editable_reason(col, kind))

        # 2. 時間（段落、刪除候選）
        span = _current_span(obj)
        if span is not None:
            parsed: dict[str, int] = {}
            time_ok = True
            for col in ("start", "end"):
                if col not in rec or col not in allowed:
                    continue
                try:
                    parsed[col] = parse_timecode(rec[col])
                except TimecodeError:
                    time_ok = False
                    problem(col, f"時間格式無法解析：{rec[col]!r}（可用 01:02:03.456、1:02.5 這類格式）")
            if time_ok:
                final_start = parsed.get("start", span.start_ms)
                final_end = parsed.get("end", span.end_ms)
                touched = (final_start, final_end) != (span.start_ms, span.end_ms)
                if final_end < final_start or (touched and final_end == final_start):
                    problem("end", "結束時間必須晚於開始時間")
                elif media_end is not None and final_end > media_end:
                    problem("end", f"結束時間超出影片長度（{_fmt(media_end)}）")
            for col, ms in parsed.items():
                current = span.start_ms if col == "start" else span.end_ms
                if ms != current:
                    edits[col] = ms
                    row_changes.append(FieldChange(id=row_id, field=col, old=_fmt(current), new=_fmt(ms)))

        # 3. action
        if "action" in allowed and "action" in rec:
            act = _norm(rec["action"]).lower()
            valid = _ACTIONS_BY_TYPE[kind]
            if act not in valid:
                problem("action", f"action 必須是 {'、'.join(valid)} 之一，收到 {rec['action']!r}")
            elif act != expected["action"]:
                edits["action"] = act
                row_changes.append(FieldChange(id=row_id, field="action", old=expected["action"], new=act))

        # 4. note（只有段落可編輯）
        if "note" in allowed and "note" in rec:
            note = _norm(rec["note"])
            if note != _norm(expected["note"]):
                edits["note"] = note
                row_changes.append(FieldChange(id=row_id, field="note", old=expected["note"], new=note))

        if problems:
            rejected.extend(problems)
            continue
        changed.extend(row_changes)
        if edits:
            updates.append((row_id, edits))

    report = DiffReport(changed=changed, rejected=rejected, unknown_ids=sorted(set(unknown)), applied=not dry_run)
    if dry_run or cutlist is None:
        return project, report

    new_cutlist = cutlist.model_copy(deep=True)
    for row_id, edits in updates:
        obj = index[row_id][1]
        patch: dict[str, Any] = {}
        if "start" in edits or "end" in edits:
            cur = _current_span(obj)
            span = Span(start_ms=edits.get("start", cur.start_ms), end_ms=edits.get("end", cur.end_ms))
            patch["user" if isinstance(obj, Segment) else "span"] = span
        if "note" in edits:
            patch["note"] = edits["note"]
        if isinstance(obj, Segment):
            cutlist_mod._edit_segment(new_cutlist, row_id, SegmentPatch(**patch))
        elif isinstance(obj, Removal):
            if "action" in edits:
                patch["decision"] = _ACTION_TO_DECISION[edits["action"]]
            cutlist_mod._edit_removal(new_cutlist, row_id, RemovalPatch(**patch))
        elif "action" in edits:
            cutlist_mod._edit_gap(new_cutlist, row_id, GapPatch(decision=GapDecision(edits["action"])))

    return project.model_copy(update={"cutlist": new_cutlist}), report
