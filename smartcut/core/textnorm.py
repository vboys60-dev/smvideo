"""文字正規化（T14 擁有，PLAN 4.2）。只用於比對，**永遠不改寫輸出的字幕原文**。

正規化規則：逐字做 NFKC（全形英數轉半形、相容字轉標準字）、英文轉小寫，
只保留 Unicode 類別 L*（文字）與 N*（數字）的字元，標點、空白、符號一律去掉。
不做繁簡轉換（PLAN Q13：字幕是繁體）。
"""

from __future__ import annotations

import unicodedata


def _keep(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "LN"


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """和 ``normalize`` 相同，另外回傳每個輸出字元對應的原文索引（``len(map) == len(結果)``）。

    錯字候選用它把正規化字串上的位置換回 ``Cue.text`` 的位置。
    """
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).lower():
            if _keep(c):
                out.append(c)
                index.append(i)
    return "".join(out), index


def normalize(text: str) -> str:
    """NFKC、去掉標點與空白、英文轉小寫。用於比對與相似度計算。"""
    return normalize_with_map(text)[0]


def bigrams_of(normalized: str) -> set[str]:
    """已正規化字串的字元 bigram 集合（不再呼叫 ``normalize``）。"""
    if len(normalized) <= 1:
        return {normalized} if normalized else set()
    return {normalized[i : i + 2] for i in range(len(normalized) - 1)}


def char_bigrams(text: str) -> set[str]:
    """``normalize`` 後的字元 bigram 集合；長度 1 的字串回傳只含該字的集合。"""
    return bigrams_of(normalize(text))
