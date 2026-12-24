"""相似度（T14 擁有）。所有函式都先 ``normalize`` 再比較。"""

from __future__ import annotations

from smartcut.core.textnorm import char_bigrams, normalize


def jaccard(a: str, b: str) -> float:
    """``normalize`` 後的字元 bigram Jaccard 相似度（0–1）。兩者都空時回傳 0。"""
    ga, gb = char_bigrams(a), char_bigrams(b)
    union = ga | gb
    if not union:
        return 0.0
    return len(ga & gb) / len(union)


def containment(needle: str, haystack: str) -> float:
    """``needle`` 的 bigram 有多少比例出現在 ``haystack``（0–1）。"""
    gn = char_bigrams(needle)
    if not gn:
        return 0.0
    return len(gn & char_bigrams(haystack)) / len(gn)


def common_prefix_len(a: str, b: str) -> int:
    """兩個（已正規化的）字串共同前綴的長度。"""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def is_prefix_restart(prev: str, nxt: str) -> bool:
    """前一句正規化後是後一句的前綴（口誤重來的典型樣態）。

    兩句相同不算（那是「重複」）；前一句正規化後是空字串也不算。
    """
    p, n = normalize(prev), normalize(nxt)
    return bool(p) and len(p) < len(n) and n.startswith(p)
