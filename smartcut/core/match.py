"""大綱細項與字幕內容的語意比對（T14 擁有，PLAN 4.2）。原則：證據不足就回 unknown，不猜。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.glossary import Glossary
from smartcut.core.models import Cue, MatchResult, OutlineTree


def extract_keyterms(outline: OutlineTree) -> list[str]:
    """從大綱（細項標題＋描述＋單元核心）抽出 2–4 字的關鍵詞（排除停用詞），去重後回傳。"""
    raise NotImplementedError("T14: extract_keyterms")


def judge_match(
    item_text: str,
    cues_in_span: Sequence[Cue],
    all_cues: Sequence[Cue],
    glossary: Glossary,
) -> MatchResult:
    """判斷一段字幕是否在講 ``item_text``（細項標題＋描述＋單元核心）。

    - 分數高 → ``match``。
    - 分數低、段落長於 30 秒，**而且**關鍵詞在其他時間明顯集中出現 → ``mismatch_suspect``，
      ``evidence`` 寫出最佳匹配位置，``evidence_cue_ids`` 附上那些 cue。
    - 其他 → ``unknown``。``method`` 一律 ``heuristic``。
    """
    raise NotImplementedError("T14: judge_match")
