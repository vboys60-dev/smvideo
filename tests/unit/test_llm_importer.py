"""T15：結果 JSON 匯入與驗證。"""

from __future__ import annotations

import json

import pytest

from smartcut.core import srt
from smartcut.core.llm.importer import UNDETERMINED, Importer, Scope, import_result, import_result_data
from smartcut.core.llm.schema import CUES_KEY, cue_signature
from smartcut.core.models import LlmTask, MatchMethod, Span


@pytest.fixture(autouse=True)
def _cues_from_example(monkeypatch, example_cues):
    monkeypatch.setattr(srt, "read_srt", lambda path: (example_cues, "utf-8"))


@pytest.fixture
def project(example_project):
    example_project.suggestions = []
    return example_project


def _inside(cues, span: Span):
    return [c for c in cues if c.start_ms < span.end_ms and c.end_ms > span.start_ms]


def _open_segment(project, cues):
    return next(s for s in project.cutlist.segments if not s.locked and s.match.method != "user" and _inside(cues, s.effective))


def _match(segment_id, evidence, **extra):
    item = {
        "segment_id": segment_id,
        "verdict": "match",
        "reason": "內容符合",
        "evidence_cue_ids": evidence,
        "confidence": 0.8,
    }
    return {**item, **extra}


def _run(project, task, *items):
    return import_result_data(project, task, {"task": task.value, "items": list(items)})


def test_hand_written_result_file_with_bad_items(project, example_cues, tmp_path):
    """驗收：壞資料（不存在的 ID、缺少證據、時間越界…）逐筆拒絕並附原因。"""
    segment = _open_segment(project, example_cues)
    locked = next(s for s in project.cutlist.segments if s.locked)
    cue = _inside(example_cues, segment.effective)[0]
    duration = project.media.duration_ms
    no_evidence = _match(segment.id, [])
    del no_evidence["evidence_cue_ids"]
    items = [
        _match(segment.id, [cue.id]),  # 0 正確
        _match("S9999", [cue.id]),  # 1 不存在的段落
        no_evidence,  # 2 缺少證據欄位
        _match(segment.id, []),  # 3 證據是空的
        _match(segment.id, ["C9999"]),  # 4 不存在的 cue
        _match(segment.id, [cue.id], verdict="mismatch_suspect", best_span={"start_ms": 0, "end_ms": duration + 1}),  # 5
        _match(segment.id, [cue.id], confidence=1.5),  # 6
        _match(segment.id, [cue.id], surprise=True),  # 7 不認得的欄位
        _match(locked.id, [cue.id]),  # 8 已鎖定
        _match(segment.id, [cue.id], verdict="unknown"),  # 9 未判斷
        "不是物件",  # 10
    ]
    path = tmp_path / "match_result.json"
    path.write_text(json.dumps({"task": "match", "items": items}, ensure_ascii=False), encoding="utf-8-sig")
    before = project.model_dump(mode="json")

    report = import_result(project, path)

    assert project.model_dump(mode="json") == before
    assert report.task is LlmTask.MATCH and report.total == len(items)
    assert [(s.id, s.target_id, s.status, s.source) for s in report.accepted] == [("SG001", segment.id, "open", "llm")]
    assert report.skipped_locked == [locked.id]
    reasons = {r.index: r.reason for r in report.rejected + report.undetermined}
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)
    assert not any(r.reason.startswith(UNDETERMINED) for r in report.rejected)
    assert set(reasons) == {1, 2, 3, 4, 5, 6, 7, 9, 10}
    assert "不認得的段落" in reasons[1]
    assert "缺少證據" in reasons[2] and "缺少證據" in reasons[3]
    assert "不存在的 cue" in reasons[4]
    assert "超出影片長度" in reasons[5]
    assert "0 到 1" in reasons[6]
    assert "不認得的欄位" in reasons[7]
    assert reasons[9].startswith(UNDETERMINED)


def test_suggestion_ids_continue_and_duplicates_are_rejected(example_project, example_cues):
    project = example_project  # 範例已有 SG001、SG002
    segment = _open_segment(project, example_cues)
    cue = _inside(example_cues, segment.effective)[0]
    report = _run(project, LlmTask.MATCH, _match(segment.id, [cue.id]), _match(segment.id, [cue.id]))
    assert [s.id for s in report.accepted] == ["SG003"]
    assert "重複" in report.rejected[0].reason
    project.suggestions = [*project.suggestions, *report.accepted]
    again = _run(project, LlmTask.MATCH, _match(segment.id, [cue.id]))
    assert not again.accepted and "SG003" in again.rejected[0].reason


def test_match_evidence_must_be_near_the_segment(project, example_cues):
    segment = _open_segment(project, example_cues)
    far = next(c for c in example_cues if c.start_ms > segment.effective.end_ms + 600_000)
    report = _run(project, LlmTask.MATCH, _match(segment.id, [far.id]))
    assert "時間範圍" in report.rejected[0].reason


@pytest.mark.parametrize("confirmed", ["locked", "user"])
def test_manual_match_keeps_evidence_after_other_unit_is_confirmed(project, example_cues, confirmed):
    cue = next(c for c in example_cues if c.id == "C0110")  # U02 的字幕
    item = _match(
        "S0002",  # U01 的目標段落
        [cue.id],
        verdict="mismatch_suspect",
        best_span={"start_ms": cue.start_ms, "end_ms": cue.end_ms},
    )
    before = _run(project, LlmTask.MATCH, item)
    assert [s.target_id for s in before.accepted] == ["S0002"]

    for segment in project.cutlist.segments:
        if segment.unit_id == "U02":
            if confirmed == "locked":
                segment.locked = True
            else:
                segment.match.method = MatchMethod.USER

    report = _run(project, LlmTask.MATCH, item)
    assert report == before


def _typo(cue_id, original, suggestion, **extra):
    item = {
        "cue_id": cue_id,
        "original": original,
        "suggestion": suggestion,
        "reason": "同音字",
        "evidence_cue_ids": [cue_id],
        "confidence": 0.7,
    }
    return {**item, **extra}


def test_typos(project, example_cues):
    # C0319 有待處理的 T002（跋貝）；C0002 的 T001 已由使用者修正
    cue = next(c for c in example_cues if c.id == "C0001")
    word = cue.text[2:4]
    report = _run(
        project,
        LlmTask.TYPOS,
        _typo("C0319", "跋貝", "跋杯"),
        _typo("C0002", "法符", "法服"),
        _typo("C0001", word, "某某"),
        _typo("C0001", "完全沒有", "別的字"),
        _typo("C0001", word, "把整句話改寫成另一個樣子"),
        _typo("C0001", word, word),
        _typo("C0001", word, "unknown"),
        _typo("C0001", word, "甲乙", char_start=0),
        _typo("C9999", word, "甲乙"),
        _typo("C0001", word, "甲乙", candidate_id="T999"),
    )
    assert [s.target_id for s in report.accepted] == ["T002", "C0001"]
    payload = report.accepted[1].payload
    assert cue.text[payload["char_start"] : payload["char_end"]] == word
    assert report.skipped_locked == ["T001"]
    reasons = {r.index: r.reason for r in report.rejected + report.undetermined}
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)
    assert not any(r.reason.startswith(UNDETERMINED) for r in report.rejected)
    assert set(reasons) == {3, 4, 5, 6, 7, 8, 9}
    assert "找不到" in reasons[3]
    assert "改寫" in reasons[4]
    assert "相同" in reasons[5]
    assert reasons[6].startswith(UNDETERMINED)
    assert "位置不符" in reasons[7]


def test_typo_repeated_substring_needs_position(project, example_cues, monkeypatch):
    cue = example_cues[0].model_copy(update={"text": "跋貝跋貝"})
    monkeypatch.setattr(srt, "read_srt", lambda path: ([cue], "utf-8"))
    project.typos = []
    report = _run(project, LlmTask.TYPOS, _typo(cue.id, "跋貝", "跋杯"), _typo(cue.id, "跋貝", "跋杯", char_start=2))
    assert "多次" in report.rejected[0].reason
    assert report.accepted[0].payload["char_start"] == 2


def _cut(start, end, evidence, **extra):
    item = {
        "kind": "offtopic",
        "start_ms": start,
        "end_ms": end,
        "reason": "設備調整",
        "evidence_cue_ids": evidence,
        "confidence": 0.5,
    }
    return {**item, **extra}


def test_disfluency(project, example_cues):
    gap = project.cutlist.gaps[0]
    first, second = [c for c in example_cues if c.id in gap.cue_ids][1:3]
    decided = next(r for r in project.cutlist.removals if r.decision != "pending")
    report = _run(
        project,
        LlmTask.DISFLUENCY,
        _cut(first.start_ms, second.end_ms, [first.id]),
        _cut(first.start_ms + 100, second.end_ms, [first.id]),
        _cut(first.start_ms, project.media.duration_ms + 5, [first.id]),
        _cut(second.end_ms, first.start_ms, [first.id]),
        _cut(first.start_ms, second.end_ms, ["C0001"]),
        _cut(decided.span.start_ms, decided.span.end_ms, [first.id]),
        _cut(first.start_ms, first.end_ms, [first.id], removal_id="R9999"),
        _cut(first.start_ms, first.end_ms, [first.id], kind="unknown"),
    )
    assert [(s.task, s.target_id) for s in report.accepted] == [("disfluency", first.id)]
    assert report.accepted[0].payload["span"] == {"start_ms": first.start_ms, "end_ms": second.end_ms}
    assert report.skipped_locked == [decided.id]
    reasons = {r.index: r.reason for r in report.rejected + report.undetermined}
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)
    assert not any(r.reason.startswith(UNDETERMINED) for r in report.rejected)
    assert set(reasons) == {1, 2, 3, 4, 6, 7}
    assert "句子中間" in reasons[1]
    assert "超出影片長度" in reasons[2]
    assert "不合理" in reasons[3]
    assert "證據" in reasons[4]
    assert reasons[7].startswith(UNDETERMINED)


def _clip(unit_id, start, end, evidence, **extra):
    item = {"unit_id": unit_id, "start_ms": start, "end_ms": end, "score": 0.9, "reason": "重點", "evidence_cue_ids": evidence}
    return {**item, **extra}


def test_highlights(project, example_cues):
    unit = project.outline.units[0]
    inside = [c for c in example_cues if unit.range.start_ms <= c.start_ms and c.end_ms <= unit.range.end_ms]
    a, b = inside[20], inside[23]
    far = example_cues[-1]
    chosen = next(c for c in project.highlights.candidates if c.selected)
    report = _run(
        project,
        LlmTask.HIGHLIGHTS,
        _clip(unit.id, a.start_ms, b.end_ms, [a.id, b.id]),
        _clip("U99", a.start_ms, b.end_ms, [a.id]),
        _clip(unit.id, far.start_ms, far.end_ms, [far.id]),
        _clip(unit.id, a.start_ms, a.start_ms + project.settings.highlights.max_ms + 1, [a.id]),
        _clip(chosen.unit_id, chosen.effective.start_ms, chosen.effective.end_ms, [chosen.cue_ids[0]]),
        _clip(unit.id, a.start_ms, b.end_ms, []),
    )
    assert [(s.task, s.target_id, s.confidence) for s in report.accepted] == [("highlight", unit.id, 0.9)]
    assert report.skipped_locked == [chosen.id]
    reasons = {r.index: r.reason for r in report.rejected + report.undetermined}
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)
    assert not any(r.reason.startswith(UNDETERMINED) for r in report.rejected)
    assert set(reasons) == {1, 2, 3, 5}
    assert "超出單元" in reasons[2]
    assert "上限" in reasons[3]


@pytest.mark.parametrize(
    "data",
    [[], {"task": "typos", "items": []}, {"task": "match"}, {"task": "match", "items": {}}, {"task": "match", "items": [], "x": 1}],
)
def test_bad_top_level(project, data):
    report = import_result_data(project, LlmTask.MATCH, data)
    assert not report.accepted and report.rejected


@pytest.mark.parametrize("content", ["{", '{"items": []}', '{"task": "nope", "items": []}'])
def test_unreadable_result_file(project, tmp_path, content):
    path = tmp_path / "r.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="結果檔"):
        import_result(project, path)


def test_missing_srt_is_reported(project, monkeypatch):
    def missing(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(srt, "read_srt", missing)
    with pytest.raises(ValueError, match="字幕檔"):
        import_result_data(project, LlmTask.MATCH, {"task": "match", "items": []})


def test_lone_surrogate_items_are_rejected(project, example_cues):
    segment = _open_segment(project, example_cues)
    cue = _inside(example_cues, segment.effective)[0]
    report = _run(
        project,
        LlmTask.MATCH,
        _match(segment.id, [cue.id], reason="壞\ud800"),
        _match("S\ud800", [cue.id]),  # ID 本身有問題：不能把它寫進報告
        _match(segment.id, [cue.id], reason="成對的 \U0001f600 可以"),
    )
    assert [r.index for r in report.rejected] == [0, 1]
    assert all("無法存檔的字元" in r.reason and r.id is None for r in report.rejected)
    assert len(report.accepted) == 1
    report.model_dump_json()  # 報告可以序列化

    top = import_result_data(project, LlmTask.MATCH, {"task": "match", "items": [], "壞\ud800": 1})
    assert not top.accepted and top.rejected[0].field is None and "無法存檔的字元" in top.rejected[0].reason
    top.model_dump_json()


def test_disfluency_cannot_touch_unsent_or_unrelated_removals(project, example_cues):
    """靜音候選從未送給模型；時間對不上的候選也不能被搬走。"""
    removals = project.cutlist.removals
    gap = project.cutlist.gaps[0]
    first, second = [c for c in example_cues if c.id in gap.cue_ids][1:3]
    base = removals[0]
    span = Span(start_ms=first.start_ms, end_ms=second.end_ms)
    far = Span(start_ms=example_cues[-1].start_ms, end_ms=example_cues[-1].end_ms)

    def make(rid, kind, where, ids):
        return type(base).model_validate({
            **base.model_dump(),
            "id": rid,
            "kind": kind,
            "span": where,
            "cue_ids": ids,
            "decision": "pending",
            "source": "heuristic",
        })
    project.cutlist.removals = [
        make("R0901", "silence", Span(start_ms=span.start_ms, end_ms=span.end_ms + 10), []),
        make("R0902", "restart", far, [example_cues[-1].id]),
        make("R0903", "restart", Span(start_ms=first.start_ms, end_ms=first.end_ms), [first.id]),
    ]
    report = _run(
        project,
        LlmTask.DISFLUENCY,
        *[_cut(span.start_ms, span.end_ms, [first.id], removal_id=r) for r in ("R0901", "R0902", "R0903")],
    )
    assert [s.target_id for s in report.accepted] == ["R0903"]
    assert {r.index: r.field for r in report.rejected} == {0: "removal_id", 1: "start_ms"}


def test_highlights_outside_the_selection_are_rejected(project, example_cues):
    unit = project.outline.units[0]
    a, b = [c for c in example_cues if unit.range.start_ms <= c.start_ms and c.end_ms <= unit.range.end_ms][20:24:3]
    clip = _clip(unit.id, a.start_ms, b.end_ms, [a.id, b.id])
    assert _run(project, LlmTask.HIGHLIGHTS, clip).accepted
    item = next(
        s.item_id for s in project.cutlist.segments
        if s.effective.start_ms <= a.start_ms < s.effective.end_ms and s.unit_id == unit.id
    )  # fmt: skip
    for off in (unit.id, item):
        project.selections.highlights = {off: False}
        report = _run(project, LlmTask.HIGHLIGHTS, clip)
        assert not report.accepted and "送出" in report.rejected[0].reason

    # 證據有送出，但片段橫跨取消勾選的細項。
    project.selections.highlights = {item: False}
    other = next(s for s in project.cutlist.segments if s.unit_id == unit.id and s.item_id != item)
    evidence = _inside(example_cues, other.effective)[0]
    start, end = min(a.start_ms, evidence.start_ms), max(b.end_ms, evidence.end_ms)
    report = _run(project, LlmTask.HIGHLIGHTS, _clip(unit.id, start, end, [evidence.id]))
    assert not report.accepted
    assert report.rejected[0].field == "start_ms" and "沒有送出的字幕" in report.rejected[0].reason


def test_suggestion_records_cue_signature(project, example_cues):
    unit = project.outline.units[0]
    inside = [c for c in example_cues if unit.range.start_ms <= c.start_ms and c.end_ms <= unit.range.end_ms]
    first, middle, last = inside[20:23]
    item = _clip(unit.id, first.start_ms, last.end_ms, [first.id])
    (suggestion,) = _run(project, LlmTask.HIGHLIGHTS, item).accepted
    signature = suggestion.payload[CUES_KEY]

    def signed(cue_id=None, **update):
        cues = [c.model_copy(update=update) if c.id == cue_id else c for c in example_cues]
        return cue_signature(cues, suggestion.evidence_cue_ids, suggestion.payload)

    assert signed() == signature
    assert signed(first.id, start_ms=first.start_ms + 1) != signature  # 證據的時間
    assert signed(first.id, text=first.text + "啊") != signature  # 證據的文字
    assert signed(middle.id, text=middle.text + "啊") != signature  # span 內的其他句
    assert signed(example_cues[-1].id, text="無關") == signature

    # 簽章不影響重複判斷，舊專案裡沒有簽章的建議也一樣
    for payload in (suggestion.payload, {k: v for k, v in suggestion.payload.items() if k != CUES_KEY}):
        project.suggestions = [suggestion.model_copy(update={"payload": payload})]
        again = _run(project, LlmTask.HIGHLIGHTS, item)
        assert not again.accepted and suggestion.id in again.rejected[0].reason


@pytest.mark.parametrize("task", [LlmTask.DISFLUENCY, LlmTask.HIGHLIGHTS])
def test_cut_points_must_be_cue_edges(project, example_cues, task):
    unit = project.outline.units[0]
    base = unit.range.start_ms
    cue = example_cues[0].model_copy(update={"start_ms": base + 1000, "end_ms": base + 2000})
    project.cutlist.removals = []
    project.highlights.candidates = []
    importer = Importer(project, task, [cue])
    scope = Scope(cue_ids=frozenset({cue.id}), target_ids=frozenset({unit.id}))
    for a, b in ((700, 2500), (700, 2000), (1000, 2500), (1000, 2000)):
        if task is LlmTask.DISFLUENCY:
            importer.add(_cut(base + a, base + b, [cue.id]), scope)
        else:
            importer.add(_clip(unit.id, base + a, base + b, [cue.id]), scope)
    report = importer.report()
    assert [(r.index, r.field) for r in report.rejected] == [(0, "start_ms"), (1, "start_ms"), (2, "end_ms")]
    assert all("某一句字幕的起點／終點" in r.reason for r in report.rejected)
    assert report.accepted[0].payload["span"] == {"start_ms": cue.start_ms, "end_ms": cue.end_ms}


@pytest.mark.parametrize("bad", [10**400, True, False, float("nan"), float("inf")])
@pytest.mark.parametrize("field", ["confidence", "score"])
def test_huge_integer_rejects_only_that_item(project, example_cues, field, bad):
    unit = project.outline.units[0]
    a, b = [c for c in example_cues if unit.range.start_ms <= c.start_ms and c.end_ms <= unit.range.end_ms][20:22]
    if field == "score":
        task = LlmTask.HIGHLIGHTS
        items = [_clip(unit.id, c.start_ms, c.end_ms, [c.id]) for c in (a, b)]
    else:
        task = LlmTask.MATCH
        segment = _open_segment(project, example_cues)
        evidence = [_inside(example_cues, segment.effective)[0].id]
        items = [_match(segment.id, evidence), _match(segment.id, evidence, verdict="mismatch_suspect")]
    items[0][field] = bad
    report = _run(project, task, *items)
    assert [(r.index, r.field) for r in report.rejected] == [(0, field)]
    assert len(report.accepted) == 1
