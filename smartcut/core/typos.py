"""錯字候選（T14 擁有，PLAN 4.2）。只產生候選，永遠不自動改字。

兩種來源：

1. **錯字詞庫**（``typo_dict``）：字幕原文中出現詞庫的錯字 → ``source=dict``，信心 ``DICT_CONFIDENCE``。
2. **貼近大綱詞彙**（``outline_near``）：字幕中和大綱「專有名詞」同長度、只差一個字的子字串，例如「法符」→「法服」。
   為了壓低誤報，同時要求：
   - 大綱詞是專有名詞：至少 3 字，或至少出現在 ``NEAR_MIN_OUTLINE_FIELDS`` 個大綱欄位（2 字的泛用詞常常只出現一次），
     而且不含虛詞（「不可」不算）；
   - 證據較弱時（2 字詞，或大綱詞在字幕中從未正確出現），這句字幕的時間要落在大綱文字含有這個詞的
     單元／細項／主軸範圍內（講者正在講這個主題）；
   - 不同的那個字不在大綱的任何文字裡（PLAN 4.2「那個字不在大綱詞彙裡」），也不是虛詞、數字或非漢字；
   - 這個子字串本身沒有出現在大綱裡，而且和大綱詞不屬於同一組同義詞（``glossary``）；
   - 不和字幕中已經正確出現的大綱詞／同義詞重疊（「問過師父」的「過師」不是「拜師」的錯字）；
   - 逐字稿中沒有任何一句同時出現大綱詞與變體（同一句兩個都講，表示是兩個不同的詞，例如「法服」與「法裙」）；
   - 變體出現的次數不多於大綱詞正確出現的次數（「直接」很常見，不是「交接」的錯字）；
     2 字詞另外要求大綱詞在字幕中至少正確出現一次；
   - 證據較弱時（2 字詞，或大綱詞在字幕中從未正確出現），替換進來的字在逐字稿其他地方最多出現
     ``NEAR_RARE_CHAR_OTHER`` 次（剪映辨識錯的字通常只出現在那個詞裡）。
   信心：2 字詞 ``NEAR_CONFIDENCE_2``，3 字以上 ``NEAR_CONFIDENCE_LONG``。

限制（PLAN R5）：沒有語音資料、也不重新辨識，所以只能抓到「和大綱詞彙長得像」的錯字；
台語同音字、大綱沒有的詞都抓不到，召回率有限，要靠錯字詞庫累積與 LLM 路徑補強。
反過來，大綱沒列、但和大綱詞只差一個字的正常詞（例如大綱有「請神」、字幕說「請祖師」）仍可能被列為候選；
替換的字在逐字稿其他地方常出現時（真實逐字稿通常如此）就會被排除。所有候選都只是建議，預設保留原字。
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from smartcut.core.glossary import Glossary, TypoDict
from smartcut.core.match import outline_fields, outline_term_counts
from smartcut.core.models import Cue, OutlineTree, TypoCandidate, TypoDecision, TypoSource
from smartcut.core.textnorm import normalize, normalize_with_map

DICT_CONFIDENCE = 0.9
NEAR_CONFIDENCE_2 = 0.5
NEAR_CONFIDENCE_LONG = 0.6
NEAR_MIN_OUTLINE_FIELDS = 2
"""2 字的大綱詞至少要出現在幾個大綱欄位，才拿來做近似比對。"""

NEAR_MAX_UNSEEN_VARIANT = 2
"""3 字以上的大綱詞在字幕中從未正確出現時，變體最多出現幾次仍列為候選（剪映可能一直辨識錯）。"""

NEAR_RARE_CHAR_OTHER = 1
"""2 字詞（或字幕中從未正確出現的大綱詞）的變體：替換進來的字在其他地方最多出現幾次。"""

_FUNCTION_CHARS = frozenset(
    "的了是在有和與就都也又要會能可不沒這那個我你他她它們嗎呢吧啊喔欸啦咧嘛哦呀囉嘿哈耶唉"
    "一二三四五六七八九十百千萬兩幾第"
)
"""不同的字若是這些虛詞或數字，多半是正常的另一個詞，不列為錯字。"""

_NON_TERM_CHARS = frozenset("不沒的了這那我你他她它們嗎呢吧啊喔欸啦")
"""含有這些字的大綱「詞」（例如「不可」）是虛詞組合，不拿來做近似比對。"""


def _is_han(ch: str) -> bool:
    return unicodedata.name(ch, "").startswith("CJK")


@dataclass(slots=True)
class _Hit:
    cue_pos: int
    char_start: int
    char_end: int
    original: str
    suggestion: str
    reason: str
    source: TypoSource
    confidence: float


def _context(cue: Cue) -> str:
    return cue.text.replace("\n", " ")


def _dict_hits(cues: Sequence[Cue], typo_dict: TypoDict) -> list[_Hit]:
    out: list[_Hit] = []
    entries = sorted(((w, r) for w, r in typo_dict.items() if w and w != r), key=lambda e: -len(e[0]))
    for pos, cue in enumerate(cues):
        taken: list[tuple[int, int]] = []
        for wrong, right in entries:
            start = cue.text.find(wrong)
            while start >= 0:
                end = start + len(wrong)
                if all(end <= a or start >= b for a, b in taken):
                    taken.append((start, end))
                    out.append(
                        _Hit(
                            pos,
                            start,
                            end,
                            wrong,
                            right,
                            f"錯字詞庫：「{wrong}」→「{right}」。字幕：「{_context(cue)}」",
                            TypoSource.DICT,
                            DICT_CONFIDENCE,
                        )
                    )
                start = cue.text.find(wrong, end)
    return out


def _local_terms(outline: OutlineTree, terms: Sequence[str]):
    """回傳函式：cue → 時間上涵蓋這句的單元／細項／主軸，其大綱文字裡出現的詞。"""
    blocks: list[tuple[int, int, set[str]]] = []

    def add(ranges, texts) -> None:
        joined = "\x00".join(normalize(t) for t in texts if t)
        found = {t for t in terms if t in joined}
        for r in ranges:
            if r is not None:
                blocks.append((r.start_ms, r.end_ms, found))

    for unit in outline.units:
        unit_texts = [unit.title, unit.core or ""] + [x for it in unit.items for x in (it.title, it.desc)]
        add([unit.range] + [r for it in unit.items for r in it.ranges], unit_texts)
    for axis in outline.axes:
        add(axis.ranges, [axis.title])

    def local(cue: Cue) -> set[str]:
        out: set[str] = set()
        for a, b, found in blocks:
            if cue.start_ms < b and a < cue.end_ms:
                out |= found
        return out

    return local


def _near_hits(cues: Sequence[Cue], outline: OutlineTree, glossary: Glossary) -> list[_Hit]:
    term_fields = outline_term_counts(outline)
    outline_norm = [normalize(f) for f in outline_fields(outline)]
    outline_chars = set("".join(outline_norm))
    outline_joined = "\x00".join(outline_norm)
    terms = [
        t
        for t, n in term_fields.items()
        if 2 <= len(t) <= 4
        and all(_is_han(c) and c not in _NON_TERM_CHARS for c in t)
        and (len(t) >= 3 or n >= NEAR_MIN_OUTLINE_FIELDS)
    ]
    # 萬用字元索引：「法?」→ [(法服, 1), …]
    patterns: dict[str, list[tuple[str, int]]] = {}
    for t in terms:
        for k in range(len(t)):
            patterns.setdefault(t[:k] + "\x01" + t[k + 1 :], []).append((t, k))
    lengths = sorted({len(t) for t in terms}, reverse=True)

    local = _local_terms(outline, terms)
    normed = [normalize_with_map(c.text) for c in cues]
    corpus = "\x00".join(n for n, _ in normed)
    transcript_count: Counter[str] = Counter()

    def tcount(s: str) -> int:
        if s not in transcript_count:
            transcript_count[s] = corpus.count(s)
        return transcript_count[s]

    exact_terms = sorted(
        {t for t in term_fields if len(t) >= 2} | {t for t in glossary.terms() if len(t) >= 2}, key=len, reverse=True
    )

    # 同一句裡同時出現大綱詞和變體 → 講者在區分兩個詞，變體是另一個正常的詞（「法服……法裙」）
    co_cache: dict[tuple[str, str], bool] = {}

    def co_occur(t: str, sub: str) -> bool:
        key = (t, sub)
        if key not in co_cache:
            co_cache[key] = any(t in n and sub in n for n, _ in normed)
        return co_cache[key]

    out: list[_Hit] = []
    for pos, (cue, (norm, index)) in enumerate(zip(cues, normed)):
        # 已經正確出現的大綱詞／同義詞所占的位置：候選不可以和它們重疊（「問過師父」的「過師」不是錯字）
        covered = [False] * len(norm)
        for t in exact_terms:
            at = norm.find(t)
            while at >= 0:
                for i in range(at, at + len(t)):
                    covered[i] = True
                at = norm.find(t, at + 1)
        for size in lengths:
            for p in range(len(norm) - size + 1):
                if any(covered[p : p + size]):
                    continue
                sub = norm[p : p + size]
                found: list[str] = []
                for k in range(size):
                    c = sub[k]
                    if c in outline_chars or c in _FUNCTION_CHARS or not _is_han(c):
                        continue
                    for t, tk in patterns.get(sub[:k] + "\x01" + sub[k + 1 :], ()):
                        if tk == k and t != sub and t not in found:
                            found.append(t)
                if not found or sub in outline_joined:
                    continue
                # 變體比大綱詞本身還常出現，多半是另一個正常的詞（「直接」不是「交接」的錯字）；
                # 2 字詞另外要求大綱詞在字幕中至少正確出現過一次
                n_sub = tcount(sub)

                here = local(cue)

                def plausible(t: str) -> bool:
                    if glossary.same_group(t, sub):
                        return False
                    if (size == 2 or tcount(t) == 0) and t not in here:
                        return False
                    seen = tcount(t)
                    if size == 2 and seen == 0:
                        return False
                    if n_sub > (seen if seen > 0 else NEAR_MAX_UNSEEN_VARIANT):
                        return False
                    if size == 2 or seen == 0:
                        # 證據較弱時，要求替換進來的字在逐字稿其他地方幾乎沒出現過（辨識錯的字通常只出現在這個詞裡）
                        k = next(i for i in range(size) if sub[i] != t[i])
                        if tcount(sub[k]) - n_sub > NEAR_RARE_CHAR_OTHER:
                            return False
                    return True

                found = [t for t in found if plausible(t) and not co_occur(t, sub)]
                if not found:
                    continue
                start, end = index[p], index[p + size - 1] + 1
                original = cue.text[start:end]
                if normalize(original) != sub or len(original) != size:
                    continue  # 中間夾了標點或相容字，交給人工
                found.sort(key=lambda t: (-term_fields[t], -tcount(t), terms.index(t)))
                best = found[0]
                k = next(i for i in range(size) if sub[i] != best[i])
                others = f"；其他可能：{'、'.join(found[1:])}" if len(found) > 1 else ""
                reason = (
                    f"和大綱詞彙「{best}」只差一個字（「{sub[k]}」→「{best[k]}」），「{sub[k]}」不在大綱裡；"
                    f"「{best}」在大綱 {term_fields[best]} 處、字幕 {tcount(best)} 次出現{others}。"
                    f"字幕：「{_context(cue)}」"
                )
                conf = NEAR_CONFIDENCE_2 if size == 2 else NEAR_CONFIDENCE_LONG
                out.append(_Hit(pos, start, end, original, best, reason, TypoSource.OUTLINE_NEAR, conf))
    return out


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

    同一段文字只列一次：詞庫命中優先，其次是較長的大綱詞。``reason`` 附上字幕原文。
    """
    hits = _dict_hits(cues, typo_dict) + _near_hits(cues, outline, glossary)
    rank = {TypoSource.DICT: 0, TypoSource.OUTLINE_NEAR: 1}
    hits.sort(key=lambda h: (rank[h.source], -(h.char_end - h.char_start), h.cue_pos, h.char_start))
    kept: list[_Hit] = []
    taken: dict[int, list[tuple[int, int]]] = {}
    for h in hits:
        spans = taken.setdefault(h.cue_pos, [])
        if any(h.char_start < b and a < h.char_end for a, b in spans):
            continue
        spans.append((h.char_start, h.char_end))
        kept.append(h)
    kept.sort(key=lambda h: (h.cue_pos, h.char_start))
    return [
        TypoCandidate(
            id=f"T{n:03d}",
            cue_id=cues[h.cue_pos].id,
            char_start=h.char_start,
            char_end=h.char_end,
            original=h.original,
            suggestion=h.suggestion,
            reason=h.reason,
            source=h.source,
            confidence=h.confidence,
            decision=TypoDecision.PENDING,
        )
        for n, h in enumerate(kept, 1)
    ]
