"""T14：口誤重來、重複、離題偵測。"""

from __future__ import annotations

import pytest
from _t14_synth import expected, synthetic_cues
from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.disfluency import detect_offtopic, detect_restarts
from smartcut.core.models import Cue, Decision, HeuristicsSettings, RemovalKind, RemovalSource


def _cues(*specs: tuple[int, int, str]) -> list[Cue]:
    return [Cue(id=f"C{i:04d}", srt_index=i, start_ms=s, end_ms=e, text=t) for i, (s, e, t) in enumerate(specs, 1)]


def _check_common(removals, cues) -> None:
    by_id = {c.id: c for c in cues}
    for r in removals:
        assert r.decision is Decision.PENDING
        assert r.source is RemovalSource.HEURISTIC
        assert r.reason
        assert len(r.cue_ids) == 1
        cue = by_id[r.cue_ids[0]]
        assert (r.span.start_ms, r.span.end_ms) == (cue.start_ms, cue.end_ms)
        assert r.removed_text == cue.text
        assert r.id.startswith("R") and len(r.id) == 5


def test_synthetic_all_designed_found_with_at_most_one_false_positive() -> None:
    cues = synthetic_cues()
    exp = expected("transcript")
    st_ = HeuristicsSettings()
    restarts = detect_restarts(cues, st_)
    offtopic = detect_offtopic(cues, st_)
    _check_common(restarts, cues)
    _check_common(offtopic, cues)
    idx = {c.id: c.srt_index for c in cues}

    designed: list[tuple[str, set[int]]] = []  # (kind, 可接受的 srt_index)
    for d in exp["disfluencies"]:
        if d["kind"] == "restart":
            designed.append(("restart", {d["remove"]["srt_index"]}))
        else:
            designed.append(("repeat", {c["srt_index"] for c in d["either_of"]}))
    designed += [("offtopic", {o["srt_index"]}) for o in exp["offtopic"]]

    found = [(r.kind.value, idx[r.cue_ids[0]]) for r in restarts + offtopic]
    for kind, ok in designed:
        assert any(k == kind and i in ok for k, i in found), (kind, ok)
    matched = {(k, i) for k, i in found for kind, ok in designed if k == kind and i in ok}
    false_positives = [f for f in found if f not in matched]
    assert len(false_positives) <= 1, false_positives
    # 口誤重來刪的是前一句（不完整的那句）
    for d in exp["disfluencies"]:
        if d["kind"] == "restart":
            r = next(r for r in restarts if idx[r.cue_ids[0]] == d["remove"]["srt_index"])
            assert r.kind is RemovalKind.RESTART and "口誤重來" in r.reason
            assert d["keep"]["text"] in r.reason


def test_restart_prefix_similar_and_near_prefix() -> None:
    cues = _cues(
        (0, 2000, "接下來我們要看的是派別"),
        (2500, 6000, "接下來我們要看的是派別服飾的差異"),
        (20_000, 22_000, "我們今天要講的那個"),
        (22_400, 26_000, "我們今天要講的是法服的穿法"),
        (40_000, 43_000, "法服的穿戴順序很重要喔"),
        (43_200, 46_000, "法服穿戴順序很重要"),
    )
    rs = detect_restarts(cues, HeuristicsSettings())
    assert [(r.kind, r.cue_ids[0]) for r in rs] == [
        (RemovalKind.RESTART, "C0001"),
        (RemovalKind.RESTART, "C0003"),
        (RemovalKind.RESTART, "C0005"),
    ]
    assert rs[0].confidence > rs[1].confidence
    assert [r.id for r in rs] == ["R0001", "R0002", "R0003"]


def test_restart_respects_gap_and_min_length() -> None:
    cues = _cues(
        (0, 2000, "接下來我們要看的是派別"),
        (5000, 8000, "接下來我們要看的是派別服飾的差異"),  # 間隔 3 秒 → 不算
        (20_000, 20_500, "好"),
        (20_800, 23_000, "好今天先講法服"),  # 發語詞太短 → 不算
    )
    assert detect_restarts(cues, HeuristicsSettings()) == []
    loose = HeuristicsSettings(restart_max_gap_ms=4000)
    assert [r.cue_ids for r in detect_restarts(cues, loose)] == [["C0001"]]


def test_repeat_window() -> None:
    cues = _cues(
        (0, 3000, "拜師之前一定要先跟家裡的人講清楚"),
        (3500, 6000, "紅包的數目隨意就好"),
        (7000, 10_000, "拜師之前，一定要先跟家裡的人講清楚。"),
        (30_000, 33_000, "拜師之前一定要先跟家裡的人講清楚"),  # 離上一次超過 15 秒
        (33_500, 34_000, "對對"),
        (34_200, 34_600, "對對"),  # 太短
    )
    rs = detect_restarts(cues, HeuristicsSettings())
    assert [(r.kind, r.cue_ids[0]) for r in rs] == [(RemovalKind.REPEAT, "C0003")]
    assert "C0001" in rs[0].reason and "重複" in rs[0].reason
    wide = HeuristicsSettings(repeat_window_ms=60_000)
    assert [r.cue_ids[0] for r in detect_restarts(cues, wide)] == ["C0003", "C0004"]


def test_unsorted_input_is_handled() -> None:
    cues = _cues((2500, 6000, "唸咒的時候呼吸要跟著鑼鼓走"), (0, 2000, "唸咒的時候呼吸要"))
    rs = detect_restarts(cues, HeuristicsSettings())
    assert [r.cue_ids[0] for r in rs] == ["C0002"]


def test_offtopic_keywords_and_confidence() -> None:
    cues = _cues(
        (0, 2000, "喂喂後排聽得到嗎"),
        (2500, 5000, "麥克風好像沒有聲音了"),
        (60_000, 64_000, "法服穿好之後我們等一下會示範正規的穿法跟細節要注意的地方"),
        (70_000, 72_000, "法服要洗乾淨"),
    )
    rs = detect_offtopic(cues, HeuristicsSettings())
    assert [r.cue_ids[0] for r in rs] == ["C0001", "C0002", "C0003"]
    assert all(r.kind is RemovalKind.OFFTOPIC and r.confidence <= 0.5 for r in rs)
    assert rs[2].confidence < rs[0].confidence  # 長句、孤立 → 信心較低
    assert "喂" in rs[0].reason and "聽得到" in rs[0].reason
    _check_common(rs, cues)
    custom = HeuristicsSettings(offtopic_keywords=["洗乾淨", "  "])
    assert [r.cue_ids[0] for r in detect_offtopic(cues, custom)] == ["C0004"]
    assert detect_offtopic(cues, HeuristicsSettings(offtopic_keywords=[])) == []


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(0, 3000), st.integers(300, 4000), st.sampled_from(["法服要穿好", "法服要", "麥克風", "好", "測試一下", "跋杯"])),
        max_size=25,
    )
)
def test_property_spans_on_cue_boundaries(raw) -> None:
    t = 0
    specs = []
    for gap, dur, text in raw:
        t += gap
        specs.append((t, t + dur, text))
        t += dur
    cues = _cues(*specs)
    s = HeuristicsSettings()
    rs = detect_restarts(cues, s)
    _check_common(rs, cues)
    _check_common(detect_offtopic(cues, s), cues)
    assert len({r.cue_ids[0] for r in rs}) == len(rs)


def test_empty_input() -> None:
    assert detect_restarts([], HeuristicsSettings()) == []
    assert detect_offtopic([], HeuristicsSettings()) == []


@pytest.mark.parametrize("bad", ["", "，，"])
def test_blank_cues_are_ignored(bad: str) -> None:
    cues = _cues((0, 1000, bad), (1200, 2000, bad))
    assert detect_restarts(cues, HeuristicsSettings()) == []


def test_restart_stutter_tail_overlap() -> None:
    cues = _cues(
        (0, 3000, "這個…這個法鈴喔，"),
        (3500, 6500, "這個法鈴喔，要用右手拿。"),
        (10_000, 13_000, "我們先講法服的顏色"),
        (13_500, 16_000, "顏色有五種"),  # 重疊太短，是正常接話
    )
    rs = detect_restarts(cues, HeuristicsSettings())
    assert [(r.kind, r.cue_ids[0]) for r in rs] == [(RemovalKind.RESTART, "C0001")]
    assert "這個法鈴喔" in rs[0].reason


def test_contract_example_cues(example_cues, example_project) -> None:
    """另一份獨立撰寫的資料（contracts/examples）：範例中設計的口誤、重複、離題都要找得到。"""
    s = HeuristicsSettings()
    found = {(r.kind, r.cue_ids[0]) for r in detect_restarts(example_cues, s) + detect_offtopic(example_cues, s)}
    by_id = {c.id: c for c in example_cues}
    for rm in example_project.cutlist.removals:
        if rm.kind in (RemovalKind.RESTART, RemovalKind.OFFTOPIC):
            assert (rm.kind, rm.cue_ids[0]) in found, rm
        elif rm.kind is RemovalKind.REPEAT:
            text = by_id[rm.cue_ids[0]].text
            assert any(k is RemovalKind.REPEAT and by_id[c].text == text for k, c in found), rm


def test_similar_pair_keeps_one_sentence():
    cues = [
        Cue(id="C0001", srt_index=1, start_ms=0, end_ms=3000, text="現在我們一起來學習如何製作這堂課程"),
        Cue(id="C0002", srt_index=2, start_ms=3200, end_ms=6000, text="現在我們一起來學習如何製作這堂課程喔"),
    ]
    assert len(detect_restarts(cues, HeuristicsSettings())) == 1
