"""T14：大綱細項與字幕內容比對（judge_match、extract_keyterms）。"""

from __future__ import annotations

import pytest
from _t14_synth import cues_in, expected, item_text, synthetic_cues, synthetic_outline

from smartcut.core.glossary import Glossary, load_glossary, load_stopwords
from smartcut.core.match import extract_keyterms, judge_match
from smartcut.core.models import Cue, MatchMethod, MatchVerdict


@pytest.fixture(scope="module")
def cues() -> list[Cue]:
    return synthetic_cues()


@pytest.fixture(scope="module")
def outline():
    return synthetic_outline()


@pytest.fixture(scope="module")
def glossary() -> Glossary:
    return load_glossary()


def _item(outline, unit_no: int, item_no: int):
    unit = outline.units[unit_no - 1]
    return unit, unit.items[item_no - 1]


def _judge_all(outline, cues, glossary, text_fn=item_text):
    out = {}
    for unit in outline.units:
        for item in unit.items:
            for k, r in enumerate(item.ranges):
                out[(item.id, k)] = judge_match(text_fn(unit, item), cues_in(cues, r.start_ms, r.end_ms), cues, glossary)
    return out


def test_misplaced_item_is_mismatch_suspect(outline, cues, glossary) -> None:
    exp = expected("transcript")["mismatch"][0]
    unit, item = _item(outline, exp["unit_no"], exp["item_no"])
    r = exp["range"]
    res = judge_match(item_text(unit, item), cues_in(cues, r["start_ms"], r["end_ms"]), cues, glossary)
    assert res.verdict is MatchVerdict.MISMATCH_SUSPECT
    assert res.method is MatchMethod.HEURISTIC
    # 最佳匹配位置落在設計的「真正講擲杯的地方」
    better = exp["better_span"]
    by_id = {c.id: c for c in cues}
    ev = [by_id[i] for i in res.evidence_cue_ids]
    assert ev
    assert all(better["start_ms"] <= c.start_ms and c.end_ms <= better["end_ms"] for c in ev)
    # 原因與字幕原文
    assert "最佳匹配位置" in res.evidence and "疑似內容不符" in res.evidence
    assert ev[0].text in res.evidence
    assert "擲杯" in res.evidence
    assert res.score is not None and res.score < 0.2


def test_unrelated_without_evidence_is_unknown(outline, cues, glossary) -> None:
    exp = expected("transcript")["unknown_items"][0]
    unit, item = _item(outline, exp["unit_no"], exp["item_no"])
    for r in item.ranges:
        span = cues_in(cues, r.start_ms, r.end_ms)
        res = judge_match(item_text(unit, item), span, cues, glossary)
        assert res.verdict is MatchVerdict.UNKNOWN
        assert "未判斷" in res.evidence
        assert span[0].text in res.evidence
        assert res.evidence_cue_ids


def test_all_other_items_match(outline, cues, glossary) -> None:
    results = _judge_all(outline, cues, glossary)
    special = {"U03-02", "U09-04"}
    for (item_id, _k), res in results.items():
        assert res.evidence, item_id
        assert res.evidence_cue_ids, item_id
        if item_id not in special:
            assert res.verdict is MatchVerdict.MATCH, (item_id, res.evidence)
            by_id = {c.id: c for c in cues}
            assert by_id[res.evidence_cue_ids[0]].text in res.evidence


@pytest.mark.parametrize(
    "variant",
    ["title_desc_only", "no_glossary"],
)
def test_verdicts_robust_to_input_variants(outline, cues, glossary, variant) -> None:
    """T20 組 item_text 的方式或詞庫不同時，判定不應翻盤。"""
    if variant == "title_desc_only":
        results = _judge_all(outline, cues, glossary, lambda u, it: f"{it.title}\n{it.desc}")
    else:
        results = _judge_all(outline, cues, Glossary())
    verdicts = {k[0]: v.verdict for k, v in results.items()}
    assert verdicts["U03-02"] is MatchVerdict.MISMATCH_SUSPECT
    assert verdicts["U09-04"] is MatchVerdict.UNKNOWN
    assert sum(v is MatchVerdict.MISMATCH_SUSPECT for v in verdicts.values()) == 1


def test_swapped_item_text_points_to_real_location(outline, cues, glossary) -> None:
    """不只是合成資料的特例：把任一細項的文字套到另一段字幕，也要指出真正的位置。"""
    u3, it31 = _item(outline, 3, 1)  # 常用法器介紹 09:05–10:19
    _u8, it81 = _item(outline, 8, 1)  # 五寶的名稱與意義 22:55–23:50
    r = it81.ranges[0]
    res = judge_match(f"{it31.title}\n{it31.desc}", cues_in(cues, r.start_ms, r.end_ms), cues, glossary)
    assert res.verdict is MatchVerdict.MISMATCH_SUSPECT
    by_id = {c.id: c for c in cues}
    real = it31.ranges[0]
    assert all(real.start_ms - 60_000 <= by_id[i].start_ms <= real.end_ms + 60_000 for i in res.evidence_cue_ids)


def test_short_span_never_mismatch(outline, cues, glossary) -> None:
    unit, item = _item(outline, 3, 2)
    r = item.ranges[0]
    span = cues_in(cues, r.start_ms, r.start_ms + 20_000)
    res = judge_match(item_text(unit, item), span, cues, glossary)
    assert res.verdict is MatchVerdict.UNKNOWN
    assert "範圍太短" in res.evidence


def test_no_cues_and_no_terms(cues, glossary) -> None:
    res = judge_match("擲杯的判讀方式", [], cues, glossary)
    assert res.verdict is MatchVerdict.UNKNOWN and "沒有字幕" in res.evidence
    span = cues[:5]
    res = judge_match("，。", span, cues, glossary)
    assert res.verdict is MatchVerdict.UNKNOWN
    assert span[0].text in res.evidence


def test_glossary_synonym_counts_as_hit() -> None:
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=3000, text="咱台語講跋杯"),
        Cue(id="C0002", srt_index=2, start_ms=3500, end_ms=6000, text="博杯要連續三個聖筊"),
    ]
    g = Glossary(groups=[["擲杯", "跋杯", "博杯"], ["聖杯", "聖筊"]])
    res = judge_match("擲杯與聖杯", cues, cues, g)
    assert res.verdict is MatchVerdict.MATCH
    assert judge_match("擲杯與聖杯", cues, cues, Glossary()).verdict is not MatchVerdict.MATCH


def test_extract_keyterms(outline) -> None:
    terms = extract_keyterms(outline)
    assert len(terms) == len(set(terms))
    assert all(2 <= len(t) <= 4 for t in terms)
    for t in ("法服", "擲杯", "閭山派", "頭巾", "法器", "東南亞"):
        assert t in terms
    stop = load_stopwords()
    assert not stop & set(terms)
    # 原稿複查（「內容疑似與擲杯無關」）不是大綱詞彙的來源
    assert "無關" not in terms
    # 永遠只是較長片語一部分的子字串不算詞
    assert "東南亞小" not in terms
