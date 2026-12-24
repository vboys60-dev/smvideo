"""錯字候選（T14 擁有，PLAN 4.2）。只產生候選，永遠不自動改字。"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.glossary import Glossary, TypoDict
from smartcut.core.models import Cue, OutlineTree, TypoCandidate


def find_typo_candidates(
    cues: Sequence[Cue],
    outline: OutlineTree,
    glossary: Glossary,
    typo_dict: TypoDict,
) -> list[TypoCandidate]:
    """找出疑似剪映辨識錯誤的詞。

    1. ``typo_dict`` 命中 → ``source=dict``，信心高（≥ 0.8）。
    2. 和大綱專有名詞同長度、只差一個字，而且那個字不在大綱詞彙裡 → ``source=outline_near``，信心中等
       （例如「法符」→「法服」）。
    ``char_start/char_end`` 指向 ``Cue.text``；``decision=pending``；ID ``T001`` 起依 (cue, 位置) 排序。
    """
    raise NotImplementedError("T14: find_typo_candidates")
