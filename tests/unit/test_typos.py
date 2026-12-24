"""T14：錯字候選。"""

from __future__ import annotations

import pytest
from _t14_synth import expected, synthetic_cues, synthetic_outline

from smartcut.core.glossary import Glossary, load_glossary, load_typo_dict
from smartcut.core.models import Cue, TypoDecision, TypoSource
from smartcut.core.typos import find_typo_candidates


@pytest.fixture(scope="module")
def synth():
    cues = synthetic_cues()
    outline = synthetic_outline()
    cands = find_typo_candidates(cues, outline, load_glossary(), load_typo_dict())
    return cues, outline, cands


def _check_common(cands, cues) -> None:
    by_id = {c.id: c for c in cues}
    for n, t in enumerate(cands, 1):
        assert t.id == f"T{n:03d}"
        assert t.decision is TypoDecision.PENDING and t.fixed_text is None
        assert by_id[t.cue_id].text[t.char_start : t.char_end] == t.original
        assert t.suggestion and t.suggestion != t.original
        assert t.reason and by_id[t.cue_id].text.replace("\n", " ") in t.reason
    order = {c.id: i for i, c in enumerate(cues)}
    keys = [(order[t.cue_id], t.char_start) for t in cands]
    assert keys == sorted(keys)


def test_fafu_offered_for_fafu(synth) -> None:
    cues, _outline, cands = synth
    _check_common(cands, cues)
    idx = {c.id: c.srt_index for c in cues}
    for exp in expected("transcript")["typos"]:
        hit = [t for t in cands if idx[t.cue_id] == exp["srt_index"] and t.char_start == exp["char_start"]]
        assert hit, exp
        t = hit[0]
        assert (t.original, t.suggestion) == (exp["original"], exp["suggestion"])
        assert t.source is TypoSource.OUTLINE_NEAR
        assert 0.4 <= t.confidence <= 0.7
        assert "法服" in t.reason


def test_synthetic_false_positives_are_few(synth) -> None:
    """不是驗收條件，但候選太多就沒有人會看：設計的 2 處以外最多 2 處。"""
    cues, _outline, cands = synth
    idx = {c.id: c.srt_index for c in cues}
    designed = {(t["srt_index"], t["char_start"]) for t in expected("transcript")["typos"]}
    extra = [t for t in cands if (idx[t.cue_id], t.char_start) not in designed]
    assert len(extra) <= 2, [(t.original, t.suggestion) for t in extra]


def test_cues_are_not_modified(synth) -> None:
    cues, outline, _ = synth
    before = [c.model_dump() for c in cues]
    find_typo_candidates(cues, outline, load_glossary(), load_typo_dict())
    assert [c.model_dump() for c in cues] == before


def test_dict_hits_take_precedence_and_offsets(synth) -> None:
    _cues, outline, _ = synth
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=3000, text="ＯＫ，先跋貝再說；跋貝三次"),
        Cue(id="C0002", srt_index=2, start_ms=3500, end_ms=6000, text="正規的法符一定要包含頭巾跟法裙"),
        Cue(id="C0003", srt_index=3, start_ms=6500, end_ms=9000, text="老師傅常講法服不要自己亂改"),
    ]
    typo_dict = {"跋貝": "跋杯", "法符": "法服"}
    cands = find_typo_candidates(cues, outline, load_glossary(), typo_dict)
    _check_common(cands, cues)
    got = [(t.cue_id, t.char_start, t.original, t.suggestion, t.source) for t in cands]
    assert got == [
        ("C0001", 4, "跋貝", "跋杯", TypoSource.DICT),
        ("C0001", 9, "跋貝", "跋杯", TypoSource.DICT),
        ("C0002", 3, "法符", "法服", TypoSource.DICT),  # 詞庫優先，不再重複列 outline_near
    ]
    assert all(t.confidence >= 0.8 for t in cands)


def test_glossary_synonyms_are_not_typos(synth) -> None:
    _cues, outline, _ = synth
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=3000, text="正規的法符一定要包含頭巾"),
        Cue(id="C0002", srt_index=2, start_ms=3500, end_ms=6000, text="法服穿好再出門"),
    ]
    base = find_typo_candidates(cues, outline, Glossary(), {})
    assert [t.original for t in base] == ["法符"]
    syn = find_typo_candidates(cues, outline, Glossary(groups=[["法服", "法符"]]), {})
    assert syn == []


def test_empty() -> None:
    outline = synthetic_outline()
    assert find_typo_candidates([], outline, Glossary(), {}) == []


def test_word_used_with_term_in_same_cue_is_not_typo(synth) -> None:
    _cues, outline, _ = synth
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=3000, text="這個法服喔，正規的要有法帽、法冠還有腰帶。"),
        Cue(id="C0002", srt_index=2, start_ms=3500, end_ms=6000, text="法冠要戴正"),
        Cue(id="C0003", srt_index=3, start_ms=6500, end_ms=9000, text="穿上法符之後就不一樣了"),
    ]
    cands = find_typo_candidates(cues, outline, Glossary(), {})
    assert [(t.cue_id, t.original) for t in cands] == [("C0003", "法符")]


def test_weak_candidates_need_topic_locality(synth) -> None:
    """2 字詞的變體只在大綱含有該詞的單元時間內才列出。"""
    _cues, outline, _ = synth
    unit10 = outline.units[9].range  # 結語與學習建議：大綱文字沒有「法服」
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=10_000, end_ms=13_000, text="法服要穿整齊"),
        Cue(id="C0002", srt_index=2, start_ms=unit10.start_ms + 1000, end_ms=unit10.start_ms + 4000, text="穿上法符之後就不一樣了"),
    ]
    assert find_typo_candidates(cues, outline, Glossary(), {}) == []


def test_contract_example_typos(example_cues, example_project) -> None:
    """另一份獨立撰寫的資料：範例中的「法符」與詞庫錯字都要列出，「法裙」（同句也講了法服）不能列。"""
    cands = find_typo_candidates(example_cues, example_project.outline, load_glossary(), load_typo_dict())
    _check_common(cands, example_cues)
    pairs = {(t.original, t.suggestion) for t in cands}
    assert ("法符", "法服") in pairs
    assert all(t.original != "法裙" for t in cands)
    for t in example_project.typos:
        if t.source is TypoSource.DICT:
            assert any(c.cue_id == t.cue_id and c.original == t.original for c in cands), t
