"""相似度（T14 擁有）。"""

from __future__ import annotations


def common_prefix_len(a: str, b: str) -> int:
    """兩個（已正規化的）字串共同前綴的長度。"""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n
