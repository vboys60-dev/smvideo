"""T14：textnorm 與 similarity。"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from smartcut.core.similarity import common_prefix_len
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


def test_common_prefix_len() -> None:
    assert common_prefix_len("abcx", "abcy") == 3


@given(st.text(max_size=40))
def test_normalize_idempotent_and_map_consistent(text: str) -> None:
    norm, index = normalize_with_map(text)
    assert normalize(norm) == norm
    assert normalize(text) == norm
    assert len(index) == len(norm)
    assert index == sorted(index)
    assert all(0 <= i < len(text) for i in index)
