"""文字正規化（T14 擁有，PLAN 4.2）。只用於比對，**永遠不改寫輸出的字幕原文**。"""

from __future__ import annotations


def normalize(text: str) -> str:
    """NFKC、去掉標點與空白、英文轉小寫。用於比對與相似度計算。"""
    raise NotImplementedError("T14: normalize")


def char_bigrams(text: str) -> set[str]:
    """``normalize`` 後的字元 bigram 集合；長度 1 的字串回傳只含該字的集合。"""
    raise NotImplementedError("T14: char_bigrams")
