"""T14：textnorm 與 similarity。"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from smartcut.core.similarity import common_prefix_len, containment, is_prefix_restart, jaccard
from smartcut.core.textnorm import char_bigrams, normalize, normalize_with_map


def test_normalize_nfkc_punct_case() -> None:
    assert normalize("ＯＫ，法服！ Step\n１２３") == "ok法服step123"
    assert normalize("「正規的」法服……") == "正規的法服"
    assert normalize("  ，。、 ") == ""


def test_normalize_with_map_points_to_original() -> None:
    text = "喔，ＡＢ法符！"
    norm, index = normalize_with_map(text)
    assert norm == "喔ab法符"
    assert len(index) == len(norm)
    start = norm.index("法符")
    assert text[index[start] : index[start + 1] + 1] == "法符"


def test_char_bigrams() -> None:
    assert char_bigrams("") == set()
    assert char_bigrams("法") == {"法"}
    assert char_bigrams("法服，頭巾") == {"法服", "服頭", "頭巾"}


def test_jaccard_and_containment() -> None:
    assert jaccard("", "") == 0.0
    assert jaccard("法服頭巾", "法服頭巾") == 1.0
    assert jaccard("法服", "頭巾") == 0.0
    assert containment("法服", "正規的法服要穿好") == 1.0
    assert containment("", "法服") == 0.0
    assert 0 < containment("法服頭巾", "法服") < 1


def test_is_prefix_restart() -> None:
    assert is_prefix_restart("接下來我們要看的是派別", "接下來我們要看的是派別服飾的差異")
    assert is_prefix_restart("唸咒的時候，呼吸要", "唸咒的時候呼吸要跟著鑼鼓走")  # 標點不影響
    assert not is_prefix_restart("一樣的句子", "一樣的句子")  # 相同是「重複」
    assert not is_prefix_restart("", "任何句子")
    assert not is_prefix_restart("派別服飾", "接下來是派別服飾")
    assert common_prefix_len("abcx", "abcy") == 3


@given(st.text(max_size=40))
def test_normalize_idempotent_and_map_consistent(text: str) -> None:
    norm, index = normalize_with_map(text)
    assert normalize(norm) == norm
    assert normalize(text) == norm
    assert len(index) == len(norm)
    assert index == sorted(index)
    assert all(0 <= i < len(text) for i in index)


@given(st.text(max_size=30), st.text(max_size=30))
def test_similarity_bounds(a: str, b: str) -> None:
    j = jaccard(a, b)
    assert 0.0 <= j <= 1.0
    assert j == jaccard(b, a)
    assert 0.0 <= containment(a, b) <= 1.0
