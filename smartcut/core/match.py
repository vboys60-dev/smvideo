"""大綱細項與字幕內容的語意比對（T14 擁有，PLAN 4.2）。原則：證據不足就回 unknown，不猜。

做法（全部本機、可解釋）：

1. **關鍵詞**：把大綱文字依標點與虛詞（的、與、和、及、或、跟、並、又）切成短句塊，
   2–4 字的塊直接當關鍵詞；較長的塊用「已知詞」做最長匹配切詞，切不出來的字丟掉。
   「已知詞」在 ``judge_match`` 是「也出現在逐字稿裡的子字串」或同義詞庫的詞，
   在 ``extract_keyterms`` 是「在大綱中至少兩處出現的子字串」。泛用詞（``data/stopwords.tsv``）排除。
   同義詞（``glossary``）一律換成代表詞再比較，所以「跋杯」和「擲杯」算同一個詞。
2. **分數**：(a) 關鍵詞命中率＝範圍內字幕出現的相異關鍵詞數／關鍵詞總數；
   (b) bigram 包含率＝大綱文字的字元 bigram 有多少比例出現在範圍內字幕。
   ``score = 0.7 × (a) + 0.3 × (b)``。
3. **判定**（門檻都是下面的模組常數，T50 用真實樣本校正）：
   - ``match``：命中至少 ``MATCH_MIN_HITS`` 個相異關鍵詞而且命中率 ≥ ``MATCH_HIT_RATE``，
     或 ``score ≥ MATCH_SCORE``。
   - ``mismatch_suspect``：不是 match、範圍長度 ≥ ``MISMATCH_MIN_SPAN_MS``，**而且**在範圍以外找得到一個
     同樣長度的時間窗（``WINDOW_MIN_MS``–``WINDOW_MAX_MS``），相異關鍵詞命中數 ≥ ``ELSEWHERE_MIN_HITS``、
     命中率 ≥ ``MATCH_HIT_RATE``，而且比範圍內多至少 ``ELSEWHERE_MARGIN`` 個。evidence 寫出那個位置。
   - 其他一律 ``unknown``。

限制：沒有斷詞器與語音資料，台語口語、同音字、換句話說都抓不到；所以這裡只在「關鍵詞明顯集中在別處」時
才標待確認，其他情況寧可「未判斷」。
"""

from __future__ import annotations

import math
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from smartcut.core.glossary import Glossary, load_stopwords
from smartcut.core.models import Cue, MatchMethod, MatchResult, MatchVerdict, OutlineTree
from smartcut.core.textnorm import bigrams_of, normalize
from smartcut.core.timecode import format_hms

# ---------------------------------------------------------------------------
# 門檻（T50 以真實樣本校正；改動時請同步更新模組 docstring）
# ---------------------------------------------------------------------------

MATCH_HIT_RATE = 0.3
"""判 match 需要的關鍵詞命中率（相異關鍵詞）。"""
MATCH_MIN_HITS = 2
"""判 match 至少要命中的相異關鍵詞數（大綱只有 1 個關鍵詞時改為 1）。"""
MATCH_SCORE = 0.45
"""綜合分數達到這個值也判 match。"""
SCORE_HIT_WEIGHT = 0.7
"""綜合分數中關鍵詞命中率的權重（其餘是 bigram 包含率）。"""
MISMATCH_MIN_SPAN_MS = 30_000
"""範圍短於這個長度時不判 mismatch_suspect（PLAN 4.2：超過 30 秒）。"""
ELSEWHERE_MIN_HITS = 3
"""別處的時間窗至少要命中這麼多個相異關鍵詞，才算「明顯集中」。"""
ELSEWHERE_MARGIN = 2
"""別處的相異命中數至少要比範圍內多這麼多。"""
WINDOW_MIN_MS = 30_000
WINDOW_MAX_MS = 120_000
"""在別處搜尋時，時間窗長度 = 範圍長度，限制在這個區間內。"""
TIGHTEN_COVERAGE = 0.8
"""「最佳匹配位置」取時間窗內涵蓋這個比例 IDF 權重的最短一串句子（排除只帶到泛用詞的頭尾）。"""
MAX_EVIDENCE_QUOTES = 3
"""evidence 文字最多引用幾句字幕原文。"""
MAX_EVIDENCE_CUES = 12
"""evidence_cue_ids 最多列幾句。"""

_SPLIT_CHARS = frozenset("的與和及或跟並又")
"""切開大綱文字的虛詞（不會出現在詞中間的常見單字）。"""
_LEADING_CHARS = frozenset("從讓把將對向在於以被給用")
"""句塊開頭的介詞，去掉後剩下至少 2 字時才去掉（「從顏色」→「顏色」，「用途」不動）。"""
_TRAILING_CHARS = frozenset("時上前後中內")
"""句塊結尾的方位／時間後置詞，去掉後剩下至少 2 字時才去掉（「起乩時」→「起乩」，「事後」不動）。"""


# ---------------------------------------------------------------------------
# 切詞
# ---------------------------------------------------------------------------


def _chunks(text: str) -> list[str]:
    """NFKC＋小寫後，依非文字字元與虛詞切成句塊。"""
    out: list[str] = []
    cur: list[str] = []
    for ch in text:
        for c in unicodedata.normalize("NFKC", ch).lower():
            if unicodedata.category(c)[0] in "LN" and c not in _SPLIT_CHARS:
                cur.append(c)
            elif cur:
                out.append("".join(cur))
                cur = []
    if cur:
        out.append("".join(cur))
    result = []
    for chunk in out:
        if len(chunk) >= 3 and chunk[0] in _LEADING_CHARS:
            chunk = chunk[1:]
        if len(chunk) >= 3 and chunk[-1] in _TRAILING_CHARS:
            chunk = chunk[:-1]
        result.append(chunk)
    return result


def _segment(chunk: str, known: Callable[[str], bool], stop: frozenset[str]) -> list[str]:
    """把一個句塊切成 2–4 字的關鍵詞。"""
    n = len(chunk)
    if n < 2 or chunk in stop:
        return []
    if n == 2:
        return [chunk]
    if n == 3:
        if known(chunk):
            return [chunk]
        for part in (chunk[:2], chunk[1:]):
            if part not in stop and known(part):
                return [part]
        return [chunk]
    if n == 4:
        if known(chunk):
            return [chunk]
        # 四字句塊多半是 2+2（「穿戴順序」→「穿戴」「順序」）
        return [h for h in (chunk[:2], chunk[2:]) if h not in stop]
    return _greedy(chunk, known, stop)


def _greedy(chunk: str, known: Callable[[str], bool], stop: frozenset[str]) -> list[str]:
    """由左到右的最長匹配（4→2 字），只取已知詞，切不出來的字跳過。"""
    out: list[str] = []
    n = len(chunk)
    i = 0
    while i < n:
        for size in (4, 3, 2):
            part = chunk[i : i + size]
            if len(part) == size and part not in stop and known(part):
                out.append(part)
                i += size
                break
        else:
            i += 1
    return out


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for t in items:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def outline_fields(outline: OutlineTree) -> list[str]:
    """大綱中用來抽關鍵詞的文字：單元標題與核心、細項標題與描述、主軸標題（不含原稿複查）。"""
    fields: list[str] = []
    for unit in outline.units:
        fields.append(unit.title)
        if unit.core:
            fields.append(unit.core)
        for item in unit.items:
            fields.append(item.title)
            if item.desc:
                fields.append(item.desc)
    fields.extend(axis.title for axis in outline.axes)
    return [f for f in fields if f]


def outline_term_counts(outline: OutlineTree) -> dict[str, int]:
    """``extract_keyterms`` 的結果，以及每個詞出現在幾個大綱欄位（錯字比對用來判斷是否為專有名詞）。"""
    stop = load_stopwords()
    fields = outline_fields(outline)
    field_chunks = [_chunks(f) for f in fields]
    sub_fields: Counter[str] = Counter()
    for chunks in field_chunks:
        subs = set()
        for c in chunks:
            for size in (2, 3, 4, 5):  # 5 字只用來判斷 4 字詞是不是更長片語的一部分
                subs.update(c[i : i + size] for i in range(len(c) - size + 1))
        sub_fields.update(subs)
    # 每個子字串「多一個字的延伸」中最多的欄位數
    ext_max: Counter[str] = Counter()
    for x, cnt in sub_fields.items():
        if len(x) >= 3:
            for part in {x[:-1], x[1:]}:
                ext_max[part] = max(ext_max[part], cnt)

    # 已知詞：至少出現在兩個欄位，而且不是「永遠只是某個更長片語的一部分」
    # （例如「東南亞小」每次都接著「法」，就不算詞；「東南亞」單獨出現的次數較多，算詞）
    def known(s: str) -> bool:
        count = sub_fields[s]
        if count < 2:
            return False
        return ext_max[s] < count

    terms = _dedupe(t for chunks in field_chunks for c in chunks for t in _segment(c, known, stop))
    return {t: max(1, sub_fields[t]) for t in terms}


def extract_keyterms(outline: OutlineTree) -> list[str]:
    """從大綱（細項標題＋描述＋單元核心）抽出 2–4 字的關鍵詞（排除停用詞），去重後回傳。

    另外也納入單元標題與主軸標題（同樣是大綱詞彙）。回傳的是正規化形式（NFKC、小寫），依出現順序。
    """
    return list(outline_term_counts(outline))


# ---------------------------------------------------------------------------
# 逐字稿索引
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Corpus:
    cues: list[Cue]
    texts: list[str]  # 正規化並換成同義詞代表詞的文字
    joined: str
    key: tuple[int, tuple[tuple[str, ...], ...]]


_corpus_cache: list[_Corpus] = []
"""最近一次的逐字稿索引（同一份字幕連續判斷多個細項時不用重算）。"""


def _corpus(all_cues: Sequence[Cue], glossary: Glossary) -> _Corpus:
    key = (hash(tuple((c.id, c.start_ms, c.end_ms, c.text) for c in all_cues)), tuple(tuple(g) for g in glossary.groups))
    for corpus in _corpus_cache:
        if corpus.key == key:
            return corpus
    cues = sorted(all_cues, key=lambda c: (c.start_ms, c.end_ms))
    texts = [glossary.canonicalize_text(normalize(c.text)) for c in cues]
    corpus = _Corpus(cues, texts, "\x00".join(texts), key)
    _corpus_cache[:] = [corpus]
    return corpus


def _item_terms(item_text: str, corpus: _Corpus, glossary: Glossary) -> tuple[list[str], set[str]]:
    """細項文字的關鍵詞（代表詞形式）與 bigram 集合。"""
    stop = load_stopwords()
    gl_terms = {glossary.canonicalize_text(t) for t in glossary.terms()}

    def known(s: str) -> bool:
        s = glossary.canonicalize_text(s)
        return s in gl_terms or s in corpus.joined

    chunks = [glossary.canonicalize_text(c) for c in _chunks(item_text)]
    terms = _dedupe(glossary.canonicalize_text(t) for c in chunks for t in _segment(c, known, stop))
    terms = [t for t in terms if t not in stop]
    grams: set[str] = set()
    for c in chunks:
        grams |= bigrams_of(c)
    return terms, grams


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------


def _hits_per_cue(texts: Sequence[str], terms: Sequence[str]) -> list[set[int]]:
    return [{k for k, t in enumerate(terms) if t in text} for text in texts]


def _quote(cues: Sequence[Cue], limit: int = MAX_EVIDENCE_QUOTES) -> str:
    parts = [f"{c.id}「{c.text.replace(chr(10), ' ')}」" for c in cues[:limit]]
    more = f" 等 {len(cues)} 句" if len(cues) > limit else ""
    return "、".join(parts) + more


def _span_text(start_ms: int, end_ms: int) -> str:
    return f"{format_hms(start_ms)}–{format_hms(end_ms)}"


def _list_terms(terms: Sequence[str], idx: Iterable[int]) -> str:
    return "、".join(terms[k] for k in sorted(idx))


@dataclass(slots=True)
class _Window:
    first: int  # corpus index（含）
    last: int  # corpus index（含）
    hit_ids: set[int]


def _term_weights(hits: list[set[int]], n_terms: int) -> list[float]:
    """IDF 權重：在逐字稿越多句出現的詞，越不能代表「這裡在講這件事」。"""
    df = Counter(k for h in hits for k in h)
    n = len(hits)
    return [math.log(1 + n / (1 + df[k])) for k in range(n_terms)]


def _best_window(
    corpus: _Corpus, hits: list[set[int]], weights: list[float], span_start: int, span_end: int, window_ms: int
) -> _Window | None:
    """範圍以外、長度不超過 window_ms 的時間窗中，相異關鍵詞命中最多（再比 IDF 權重和）的一個，平手取較早。"""
    cues = corpus.cues
    n = len(cues)
    outside = [not (c.end_ms > span_start and c.start_ms < span_end) for c in cues]
    best: _Window | None = None
    best_key: tuple[int, float, int] | None = None
    i = 0
    while i < n:
        if not outside[i]:
            i += 1
            continue
        # 連續的範圍外區段 [i, j)：時間窗不跨過本段
        j = i
        while j < n and outside[j]:
            j += 1
        counts: Counter[int] = Counter()
        hi = i
        for lo in range(i, j):
            while hi < j and cues[hi].start_ms - cues[lo].start_ms < window_ms:
                counts.update(hits[hi])
                hi += 1
            if hits[lo]:  # 時間窗從有命中的句子開始
                ids = {k for k, v in counts.items() if v > 0}
                key = (len(ids), round(sum(weights[k] for k in ids), 6), -lo)
                if best_key is None or key > best_key:
                    best_key = key
                    best = _Window(lo, hi - 1, ids)
            counts.subtract(hits[lo])
        i = j
    return best


def _tighten(corpus: _Corpus, hits: list[set[int]], weights: list[float], win: _Window) -> _Window:
    """在時間窗內找出涵蓋至少 ``TIGHTEN_COVERAGE`` 權重的最短一串句子，作為「最佳匹配位置」。"""
    idx = [k for k in range(win.first, win.last + 1) if hits[k]]
    total = sum(weights[k] for k in win.hit_ids)
    best = win
    best_len: int | None = None
    for a in range(len(idx)):
        ids: set[int] = set()
        for b in range(a, len(idx)):
            ids |= hits[idx[b]]
            if sum(weights[k] for k in ids) >= TIGHTEN_COVERAGE * total - 1e-9:
                length = corpus.cues[idx[b]].end_ms - corpus.cues[idx[a]].start_ms
                if best_len is None or length < best_len:
                    best_len = length
                    best = _Window(idx[a], idx[b], set(ids))
                break
    return best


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

    ``evidence`` 一律寫出判斷原因並引用字幕原文；``score`` 是範圍內的綜合分數（0–1）。
    """
    span_cues = sorted(cues_in_span, key=lambda c: (c.start_ms, c.end_ms))
    if not span_cues:
        return MatchResult(
            verdict=MatchVerdict.UNKNOWN,
            score=None,
            method=MatchMethod.HEURISTIC,
            evidence="範圍內沒有字幕，無法比對，未判斷。",
        )
    corpus = _corpus(all_cues if all_cues else span_cues, glossary)
    terms, item_grams = _item_terms(item_text, corpus, glossary)
    span_texts = [glossary.canonicalize_text(normalize(c.text)) for c in span_cues]
    sample = _quote(span_cues)
    sample_ids = [c.id for c in span_cues[:MAX_EVIDENCE_QUOTES]]
    if not terms:
        return MatchResult(
            verdict=MatchVerdict.UNKNOWN,
            score=None,
            method=MatchMethod.HEURISTIC,
            evidence=f"大綱文字沒有可比對的關鍵詞，未判斷。範圍內字幕：{sample}",
            evidence_cue_ids=sample_ids,
        )

    span_hits = _hits_per_cue(span_texts, terms)
    hit_ids: set[int] = set().union(*span_hits)
    hit_rate = len(hit_ids) / len(terms)
    span_grams: set[str] = set()
    for t in span_texts:
        span_grams |= bigrams_of(t)
    contain = len(item_grams & span_grams) / len(item_grams) if item_grams else 0.0
    score = round(SCORE_HIT_WEIGHT * hit_rate + (1 - SCORE_HIT_WEIGHT) * contain, 3)
    hit_cues = [c for c, h in zip(span_cues, span_hits) if h]
    summary = (
        f"範圍內命中 {len(hit_ids)}/{len(terms)} 個大綱關鍵詞"
        + (f"（{_list_terms(terms, hit_ids)}）" if hit_ids else "")
        + f"，bigram 包含率 {contain:.0%}"
    )

    min_hits = min(MATCH_MIN_HITS, len(terms))
    if (len(hit_ids) >= min_hits and hit_rate >= MATCH_HIT_RATE) or score >= MATCH_SCORE:
        return MatchResult(
            verdict=MatchVerdict.MATCH,
            score=score,
            method=MatchMethod.HEURISTIC,
            evidence=f"{summary}，判定相符。例句：{_quote(hit_cues or span_cues)}",
            evidence_cue_ids=[c.id for c in (hit_cues or span_cues)][:MAX_EVIDENCE_CUES],
        )

    span_start, span_end = span_cues[0].start_ms, max(c.end_ms for c in span_cues)
    span_ms = span_end - span_start
    if span_ms >= MISMATCH_MIN_SPAN_MS:
        window_ms = max(WINDOW_MIN_MS, min(WINDOW_MAX_MS, span_ms))
        hits = _hits_per_cue(corpus.texts, terms)
        weights = _term_weights(hits, len(terms))
        best = _best_window(corpus, hits, weights, span_start, span_end, window_ms)
        if best is not None:
            best = _tighten(corpus, hits, weights, best)
            n_best = len(best.hit_ids)
            if (
                n_best >= ELSEWHERE_MIN_HITS
                and n_best / len(terms) >= MATCH_HIT_RATE
                and n_best >= len(hit_ids) + ELSEWHERE_MARGIN
            ):
                found = [corpus.cues[k] for k in range(best.first, best.last + 1) if hits[k]]
                where = _span_text(found[0].start_ms, found[-1].end_ms)
                return MatchResult(
                    verdict=MatchVerdict.MISMATCH_SUSPECT,
                    score=score,
                    method=MatchMethod.HEURISTIC,
                    evidence=(
                        f"{summary}，分數偏低；大綱關鍵詞集中出現在 {where}"
                        f"（命中 {n_best}/{len(terms)}：{_list_terms(terms, best.hit_ids)}），疑似內容不符，請回放確認。"
                        f"最佳匹配位置的字幕：{_quote(found)}；本段字幕：{sample}"
                    ),
                    evidence_cue_ids=[c.id for c in found][:MAX_EVIDENCE_CUES],
                )

    reason = "範圍太短" if span_ms < MISMATCH_MIN_SPAN_MS else "其他位置也沒有明顯集中的關鍵詞"
    return MatchResult(
        verdict=MatchVerdict.UNKNOWN,
        score=score,
        method=MatchMethod.HEURISTIC,
        evidence=f"{summary}，分數偏低但{reason}，證據不足，未判斷。範圍內字幕：{_quote(hit_cues or span_cues)}",
        evidence_cue_ids=[c.id for c in (hit_cues or span_cues)][:MAX_EVIDENCE_QUOTES],
    )
