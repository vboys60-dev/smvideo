"""相似度（T14 擁有）。"""

from __future__ import annotations


def jaccard(a: str, b: str) -> float:
    """``normalize`` 後的字元 bigram Jaccard 相似度（0–1）。兩者都空時回傳 0。"""
    raise NotImplementedError("T14: jaccard")


def containment(needle: str, haystack: str) -> float:
    """``needle`` 的 bigram 有多少比例出現在 ``haystack``（0–1）。"""
    raise NotImplementedError("T14: containment")


def is_prefix_restart(prev: str, nxt: str) -> bool:
    """前一句正規化後是後一句的前綴（口誤重來的典型樣態）。"""
    raise NotImplementedError("T14: is_prefix_restart")
