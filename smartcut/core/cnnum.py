"""中文數字轉整數（T10 擁有，PLAN 3.2）。"""

from __future__ import annotations


def cn_to_int(s: str) -> int | None:
    """中文數字、阿拉伯數字或全形數字 → 整數（0–999），無法解析回傳 None。

    支援 〇零一二兩三四五六七八九十百、廿（20）、卅（30）：
    ``十→10``、``十一→11``、``二十→20``、``二十三→23``、``廿一→21``、``一百零五→105``、``０７→7``。
    前後空白忽略；混入其他字元時回傳 None。
    """
    raise NotImplementedError("T10: cn_to_int")
