"""LLM 結果匯入與驗證（T15 擁有，PLAN 4.3）。

原則：工具不自己猜。任何對不上的項目都拒絕並說明原因；回傳 "unknown" 的項目列為「未判斷」
（放在 ``ImportReport.undetermined``，原因以 ``UNDETERMINED`` 開頭），不產生建議。

字幕不存在專案檔裡，公開函式會用 ``srt.read_srt(project.inputs.srt.path)`` 讀回來驗證 cue id。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any

from smartcut.core import srt
from smartcut.core.llm.bundle import build_input
from smartcut.core.llm.schema import (
    CUES_KEY,
    TASK_TO_SUGGESTION,
    UNKNOWN,
    cue_signature,
    item_schema,
    schema_errors,
)
from smartcut.core.models import (
    Cue,
    Decision,
    ImportReport,
    LlmTask,
    MatchMethod,
    Project,
    RejectedItem,
    RemovalSource,
    Suggestion,
    SuggestionSource,
    TypoDecision,
)

UNDETERMINED = "未判斷"
"""``RejectedItem.reason`` 以此開頭代表「未判斷」，不是資料錯誤。"""

UNIT_TOLERANCE_MS = 5000
"""精華片段可以超出單元範圍的容許量（切點吸附與緩衝）。"""

_MAX_TYPO_CHARS = 20
_MAX_TYPO_GROWTH = 3
_SUGGESTION_ID = re.compile(r"SG(\d+)")


_TARGET_KEYS = ("segment_id", "unit_id", "candidate_id", "removal_id")


class _Reject(Exception):
    def __init__(self, reason: str, field: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.field = field


class _Locked(Exception):
    def __init__(self, target_id: str) -> None:
        super().__init__(target_id)
        self.target_id = target_id


@dataclass(frozen=True)
class Scope:
    """結果可引用的字幕與目標 ID。"""

    cue_ids: frozenset[str]
    target_ids: frozenset[str]

    @classmethod
    def of(cls, chunks: Sequence[dict[str, Any]]) -> Scope:
        return cls(
            cue_ids=frozenset(c["id"] for chunk in chunks for c in chunk["cues"]),
            target_ids=frozenset(
                row[key]
                for chunk in chunks
                for row in (chunk, *chunk.get("segments", ()), *chunk.get("candidates", ()), *chunk.get("removals", ()))
                for key in _TARGET_KEYS
                if row.get(key) is not None
            ),
        )


class Importer:
    """逐筆驗證並累積 ``ImportReport``。不修改 project。"""

    def __init__(self, project: Project, task: LlmTask, cues: Sequence[Cue]) -> None:
        self.project = project
        self.task = LlmTask(task)
        self.cues = {c.id: c for c in cues}
        self.ordered = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
        if project.media is not None:
            self.duration_ms = project.media.duration_ms
        else:
            self.duration_ms = max((c.end_ms for c in cues), default=0)
        numbers = [int(m[1]) for s in project.suggestions if (m := _SUGGESTION_ID.fullmatch(s.id))]
        self.next_number = max(numbers, default=0) + 1
        self.seen = {
            self._key(s.target_id, s.payload): s.id
            for s in project.suggestions
            if s.task == TASK_TO_SUGGESTION[self.task]
        }
        self.schema = item_schema(self.task)
        self.total = 0
        self.accepted: list[Suggestion] = []
        self.rejected: list[RejectedItem] = []
        self.undetermined_items: list[RejectedItem] = []
        self.skipped_locked: list[str] = []

    def report(self) -> ImportReport:
        return ImportReport(
            task=self.task,
            total=self.total,
            accepted=self.accepted,
            rejected=self.rejected,
            undetermined=self.undetermined_items,
            skipped_locked=list(dict.fromkeys(self.skipped_locked)),
        )

    def undetermined(self, target_id: str | None, detail: str, index: int = -1) -> None:
        self.undetermined_items.append(RejectedItem(index=index, id=target_id, reason=f"{UNDETERMINED}：{detail}"))

    def add(self, item: Any, scope: Scope) -> None:
        index = self.total
        self.total += 1
        item_id = None
        if isinstance(item, dict):
            keys = ("segment_id", "candidate_id", "removal_id", "cue_id", "unit_id")
            item_id = next((item[k] for k in keys if isinstance(item.get(k), str)), None)
        try:
            try:
                json.dumps(item, ensure_ascii=False).encode("utf-8")
            except UnicodeEncodeError:
                item_id = None  # ID 本身也可能含有這種字元，報告不能帶出去
                raise _Reject("含有無法存檔的字元（不成對的 surrogate）") from None
            errors = schema_errors(item, self.schema)
            if errors:
                field, reason = errors[0]
                if field == "evidence_cue_ids" and reason == "缺少欄位":
                    reason = "缺少證據（evidence_cue_ids）"
                raise _Reject(reason, field or None)
            handler = {
                LlmTask.MATCH: self._match,
                LlmTask.TYPOS: self._typo,
                LlmTask.DISFLUENCY: self._disfluency,
                LlmTask.HIGHLIGHTS: self._highlight,
            }[self.task]
            result = handler(item)
            if result is None:
                self.undetermined(item_id, item.get("reason") or "模型無法確定", index)
                return
            self._check_scope(item, scope)
            self._accept(*result)
        except _Reject as exc:
            self.rejected.append(RejectedItem(index=index, id=item_id, field=exc.field, reason=exc.reason))
        except _Locked as exc:
            self.skipped_locked.append(exc.target_id)

    # -- 共用檢查 ----------------------------------------------------------

    @staticmethod
    def _key(target_id: str, payload: dict[str, Any]) -> str:
        core = {k: v for k, v in payload.items() if k not in ("reason", "original", "score", CUES_KEY)}
        return f"{target_id}|{json.dumps(core, sort_keys=True, ensure_ascii=False, default=str)}"

    def _accept(self, target_id: str, payload: dict[str, Any], evidence: list[str], confidence: float) -> None:
        key = self._key(target_id, payload)
        if key in self.seen:
            raise _Reject(f"重複：已有相同的建議 {self.seen[key]}")
        suggestion = Suggestion(
            id=f"SG{self.next_number:03d}",
            task=TASK_TO_SUGGESTION[self.task],
            target_id=target_id,
            payload={**payload, CUES_KEY: cue_signature(self.ordered, evidence, payload)},
            evidence_cue_ids=evidence,
            confidence=confidence,
            source=SuggestionSource.LLM,
        )
        self.next_number += 1
        self.seen[key] = suggestion.id
        self.accepted.append(suggestion)

    def _check_scope(self, item: dict[str, Any], scope: Scope) -> None:
        for field in _TARGET_KEYS:
            if item.get(field) is not None and item[field] not in scope.target_ids:
                raise _Reject(f"{item[field]} 不在本次送出的單元資料中", field)
        for cue_id in [item.get("cue_id"), *item["evidence_cue_ids"]]:
            if cue_id is not None and cue_id not in scope.cue_ids:
                raise _Reject(f"cue {cue_id} 不在本次送出的單元資料中", "evidence_cue_ids")
        if "start_ms" in item:
            start, end = item["start_ms"], item["end_ms"]
            unsent = next(
                (c for c in self.ordered if c.id not in scope.cue_ids and c.start_ms < end and c.end_ms > start),
                None,
            )
            if unsent is not None:
                raise _Reject(f"時間範圍包含沒有送出的字幕 {unsent.id}", "start_ms")

    def _evidence(self, item: dict[str, Any]) -> list[Cue]:
        ids = list(dict.fromkeys(item["evidence_cue_ids"]))
        if not ids:
            raise _Reject("缺少證據（evidence_cue_ids 是空的）", "evidence_cue_ids")
        missing = [i for i in ids if i not in self.cues]
        if missing:
            raise _Reject(f"證據引用了不存在的 cue：{'、'.join(missing[:5])}", "evidence_cue_ids")
        return [self.cues[i] for i in ids]

    def _ratio(self, item: dict[str, Any], field: str) -> float:
        value = item[field]
        if not 0 <= value <= 1:
            raise _Reject(f"{field} 必須在 0 到 1 之間", field)
        return float(value)

    def _reason(self, item: dict[str, Any]) -> str:
        reason = item["reason"].strip()
        if not reason:
            raise _Reject("缺少判斷理由", "reason")
        return reason

    def _range(self, start_ms: int, end_ms: int, field: str) -> None:
        if start_ms < 0 or end_ms <= start_ms:
            raise _Reject(f"時間範圍不合理（{start_ms}–{end_ms}）", field)
        if end_ms > self.duration_ms:
            raise _Reject(f"時間超出影片長度（{end_ms} > {self.duration_ms} 毫秒）", field)

    def _cut_points(self, start_ms: int, end_ms: int) -> None:
        for field, point in (("start_ms", start_ms), ("end_ms", end_ms)):
            cue = next((c for c in self.ordered if c.start_ms < point < c.end_ms), None)
            if cue is not None:
                raise _Reject(f"切點落在句子中間（{cue.id}）", field)
            if all(getattr(c, field) != point for c in self.ordered):
                raise _Reject("切點必須是某一句字幕的起點／終點", field)

    @staticmethod
    def _touches(cues: list[Cue], start_ms: int, end_ms: int) -> bool:
        return any(c.start_ms < end_ms and c.end_ms > start_ms for c in cues)

    # -- 各 task -----------------------------------------------------------

    def _match(self, item: dict[str, Any]):
        segments = self.project.cutlist.segments if self.project.cutlist else []
        segment = next((s for s in segments if s.id == item["segment_id"]), None)
        if segment is None:
            raise _Reject(f"不認得的段落 ID：{item['segment_id']}", "segment_id")
        if item["verdict"] == UNKNOWN:
            return None
        if segment.locked or segment.match.method == MatchMethod.USER:
            raise _Locked(segment.id)
        evidence = self._evidence(item)
        best = item.get("best_span")
        if best is not None:
            self._range(best["start_ms"], best["end_ms"], "best_span")
        span = segment.effective
        relevant = self._touches(evidence, span.start_ms, span.end_ms)
        if item["verdict"] == "mismatch_suspect" and best is not None:
            relevant = relevant or self._touches(evidence, best["start_ms"], best["end_ms"])
        if not relevant:
            raise _Reject("證據字幕不在這個段落（或 best_span）的時間範圍內", "evidence_cue_ids")
        payload: dict[str, Any] = {"verdict": item["verdict"], "reason": self._reason(item)}
        if best is not None and item["verdict"] == "mismatch_suspect":
            payload["best_span"] = {"start_ms": best["start_ms"], "end_ms": best["end_ms"]}
        return segment.id, payload, [c.id for c in evidence], self._ratio(item, "confidence")

    def _typo(self, item: dict[str, Any]):
        cue = self.cues.get(item["cue_id"])
        if cue is None:
            raise _Reject(f"不認得的 cue ID：{item['cue_id']}", "cue_id")
        candidate = None
        if item.get("candidate_id") is not None:
            candidate = next((t for t in self.project.typos if t.id == item["candidate_id"]), None)
            if candidate is None:
                raise _Reject(f"不認得的錯字候選 ID：{item['candidate_id']}", "candidate_id")
            if candidate.cue_id != cue.id:
                raise _Reject(f"錯字候選 {candidate.id} 不屬於 {cue.id}", "candidate_id")
        suggestion = item["suggestion"].strip()
        if suggestion.lower() == UNKNOWN:
            return None
        original = item["original"]
        if not original.strip() or len(original) > _MAX_TYPO_CHARS or "\n" in original:
            raise _Reject(f"original 必須是 1 到 {_MAX_TYPO_CHARS} 個字、不跨行", "original")
        if not suggestion or suggestion == original:
            raise _Reject("suggestion 是空的或和原文相同", "suggestion")
        if "\n" in suggestion or len(suggestion) > len(original) + _MAX_TYPO_GROWTH:
            raise _Reject("suggestion 改動過大：只能替換錯字本身，不得改寫原文", "suggestion")
        start, end = self._locate(cue.text, original, item.get("char_start"), item.get("char_end"))

        def overlaps(t) -> bool:
            return t.char_start < end and t.char_end > start

        if candidate is not None:
            if candidate.decision != TypoDecision.PENDING:
                raise _Locked(candidate.id)
            if not overlaps(candidate):
                raise _Reject(f"original 和錯字候選 {candidate.id} 的位置不重疊", "original")
        else:
            same_cue = [t for t in self.project.typos if t.cue_id == cue.id and overlaps(t)]
            decided = next((t for t in same_cue if t.decision != TypoDecision.PENDING), None)
            if decided is not None:
                raise _Locked(decided.id)
            candidate = next((t for t in same_cue if (t.char_start, t.char_end) == (start, end)), None)
        evidence = self._evidence(item)
        payload = {
            "suggestion": suggestion,
            "char_start": start,
            "char_end": end,
            "original": original,
            "reason": self._reason(item),
        }
        target = candidate.id if candidate is not None else cue.id
        return target, payload, [c.id for c in evidence], self._ratio(item, "confidence")

    @staticmethod
    def _locate(text: str, original: str, start: int | None, end: int | None) -> tuple[int, int]:
        positions = [m.start() for m in re.finditer(f"(?={re.escape(original)})", text)]
        if not positions:
            raise _Reject("字幕原文中找不到 original", "original")
        if start is None and end is not None:
            start = end - len(original)
        if start is None:
            if len(positions) > 1:
                raise _Reject("original 在句中出現多次，請指定 char_start", "char_start")
            start = positions[0]
        if start not in positions or (end is not None and end != start + len(original)):
            raise _Reject("char_start／char_end 和 original 的位置不符", "char_start")
        return start, start + len(original)

    def _disfluency(self, item: dict[str, Any]):
        removals = self.project.cutlist.removals if self.project.cutlist else []
        removal = None
        if item.get("removal_id") is not None:
            removal = next((r for r in removals if r.id == item["removal_id"]), None)
            if removal is None:
                raise _Reject(f"不認得的刪除候選 ID：{item['removal_id']}", "removal_id")
        if item["kind"] == UNKNOWN:
            return None

        def decided(r) -> bool:
            return r.decision != Decision.PENDING or r.source == RemovalSource.USER

        if removal is not None and decided(removal):
            raise _Locked(removal.id)
        start, end = item["start_ms"], item["end_ms"]
        self._range(start, end, "end_ms")
        if removal is not None and not (removal.span.start_ms < end and removal.span.end_ms > start):
            raise _Reject(f"建議的時間和刪除候選 {removal.id} 不重疊", "start_ms")
        same = next((r for r in removals if (r.span.start_ms, r.span.end_ms) == (start, end) and decided(r)), None)
        if same is not None:
            raise _Locked(same.id)
        evidence = self._evidence(item)
        self._cut_points(start, end)
        if not self._touches(evidence, start, end):
            raise _Reject("證據字幕不在建議刪除的時間範圍內", "evidence_cue_ids")
        inside = [c for c in self.ordered if self._touches([c], start, end)]
        if not inside:
            raise _Reject("建議刪除的範圍內沒有字幕", "start_ms")
        payload = {"kind": item["kind"], "span": {"start_ms": start, "end_ms": end}, "reason": self._reason(item)}
        target = removal.id if removal is not None else inside[0].id
        return target, payload, [c.id for c in evidence], self._ratio(item, "confidence")

    def _highlight(self, item: dict[str, Any]):
        units = self.project.outline.units if self.project.outline else []
        unit = next((u for u in units if u.id == item["unit_id"]), None)
        if unit is None:
            raise _Reject(f"不認得的單元 ID：{item['unit_id']}", "unit_id")
        start, end = item["start_ms"], item["end_ms"]
        self._range(start, end, "end_ms")
        limit = self.project.settings.highlights.max_ms
        if end - start > limit:
            raise _Reject(f"片段長度超過精華上限（{limit} 毫秒）", "end_ms")
        spans = [r for i in unit.items for r in i.ranges] + ([unit.range] if unit.range else [])
        if self.project.cutlist:
            spans += [s.effective for s in self.project.cutlist.segments if s.unit_id == unit.id]
        if not spans or (
            start < min(s.start_ms for s in spans) - UNIT_TOLERANCE_MS
            or end > max(s.end_ms for s in spans) + UNIT_TOLERANCE_MS
        ):
            raise _Reject(f"時間超出單元 {unit.id} 的範圍", "start_ms")
        for candidate in self.project.highlights.candidates:
            span = candidate.effective
            if candidate.unit_id == unit.id and (span.start_ms, span.end_ms) == (start, end):
                if candidate.user is not None or candidate.selected:
                    raise _Locked(candidate.id)
                raise _Reject(f"重複：和精華候選 {candidate.id} 相同")
        evidence = self._evidence(item)
        self._cut_points(start, end)
        if not self._touches(evidence, start, end):
            raise _Reject("證據字幕不在片段的時間範圍內", "evidence_cue_ids")
        score = self._ratio(item, "score")
        payload = {"span": {"start_ms": start, "end_ms": end}, "reason": self._reason(item), "score": score}
        return unit.id, payload, [c.id for c in evidence], score


def _load_cues(project: Project) -> list[Cue]:
    path = project.inputs.srt.path
    try:
        cues, _encoding = srt.read_srt(path)
    except OSError as exc:
        raise ValueError(f"無法讀取字幕檔，無法驗證 cue id：{path}（{exc}）") from exc
    return cues


def import_result(project: Project, path: str | PathLike[str]) -> ImportReport:
    """讀取結果 JSON 檔（task 由檔案內的 ``task`` 欄位決定），逐筆驗證後轉成 Suggestion。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ValueError(f"結果檔不是 UTF-8 文字：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"結果檔不是合法的 JSON（第 {exc.lineno} 行第 {exc.colno} 欄）：{path}") from exc
    name = data.get("task") if isinstance(data, dict) else None
    if name not in [t.value for t in LlmTask]:
        raise ValueError(f"結果檔缺少有效的 task 欄位（{'、'.join(t.value for t in LlmTask)}）：{path}")
    return import_result_data(project, LlmTask(name), data)


def import_result_data(project: Project, task: LlmTask, data: Any) -> ImportReport:
    """同 ``import_result``，但輸入是已解析的資料（API 與 ``run_task`` 共用）。

    逐筆依 schema 驗證：不認得的 ID、超出範圍的時間、沒有附證據的項目都放進 ``rejected`` 並附原因；
    目標已 ``locked`` 的放進 ``skipped_locked``。通過的項目變成 ``status=open``、``source=llm`` 的 Suggestion，
    ID 從 project 現有最大的 ``SG`` 編號往後接。**不修改 project**；由呼叫端把 ``accepted`` 加進
    ``project.suggestions``。
    """
    task = LlmTask(task)
    problem: tuple[str | None, str] | None = None
    if not isinstance(data, dict):
        problem = ("task", "最外層必須是物件")
    elif data.get("task") != task.value:
        problem = ("task", f"task 欄位必須是 {task.value}")
    elif not isinstance(data.get("items"), list):
        problem = ("items", "items 必須是陣列")
    else:
        extra = [k for k in data if k not in ("task", "items")]
        if extra:
            try:
                str(extra[0]).encode("utf-8")
                problem = (str(extra[0]), "不認得的欄位")
            except UnicodeEncodeError:
                problem = (None, "不認得的欄位（名稱含有無法存檔的字元）")
    if problem is not None:
        return ImportReport(task=task, rejected=[RejectedItem(index=0, field=problem[0], reason=problem[1])])
    cues = _load_cues(project)
    scope = Scope.of(build_input(project, cues, task)["chunks"])
    if task is LlmTask.MATCH:
        # 其他單元的段落可能在匯出後被確認或鎖定，其字幕仍可作為比對證據。
        scope = Scope(cue_ids=frozenset(c.id for c in cues), target_ids=scope.target_ids)
    importer = Importer(project, task, cues)
    for item in data["items"]:
        importer.add(item, scope)
    return importer.report()
