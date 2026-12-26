"""精華候選產生（T22 擁有，需求 5.5）。

做法（全部本機、可解釋）：

1. **範圍**：每個單元的可用範圍＝``cutlist.segments`` 中該單元的實際生效範圍（略過孤兒段落）。
   呼叫端要依 ``selections.highlights`` 限制範圍時，先把不要的 Segment 濾掉再傳進來。
   一句話（``build_groups`` 的句子組）的中點落在哪個單元的範圍，就屬於哪個單元。
2. **候選窗**：同一單元內連續的句子，長度 ``MIN_WINDOW_MS``–``MAX_WINDOW_MS``；不跨過超過
   ``MAX_INNER_GAP_MS`` 的空白，也不含已決定刪除（或待處理的手動刪除）的離題、口誤、重複句。
   整個單元排不出合格長度時（段落太短、單句太長、字幕彼此重疊無法切開），退而取長度最接近的一段。
3. **分數**（0–1）：細項標題關鍵詞命中率、單元核心關鍵詞命中率、字元 bigram 包含率、含關鍵詞句子的比例；
   頭尾落在停頓處加分，含靜音或尚未審核的離題／口誤／重複扣分。
4. **分配**：候選池＝``target_ms × pool_factor``，依單元長度比例分給各單元；每單元先取一段，
   再補給缺額最多的單元，直到總長接近候選池。

切點含 ``SnapSettings`` 預設的前後緩衝，最多用掉句間空白的一半，所以候選之間不會重疊。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from smartcut.core.glossary import Glossary, load_glossary
from smartcut.core.intervals import total_ms, union
from smartcut.core.match import extract_keyterms
from smartcut.core.models import (
    Cue,
    Cutlist,
    Decision,
    Flag,
    HighlightCandidate,
    HighlightSettings,
    OutlineTree,
    Removal,
    RemovalKind,
    SentenceGroup,
    Segment,
    SnapSettings,
    Span,
    Unit,
)
from smartcut.core.snap import build_groups, snap_end, snap_start
from smartcut.core.textnorm import bigrams_of, normalize

MIN_WINDOW_MS = 20_000
MAX_WINDOW_MS = 90_000
MAX_INNER_GAP_MS = 8_000
"""候選窗內相鄰兩句的最長空白；超過就視為段落中斷。"""

# 分數權重（總和 1）
_W_ITEM = 0.35
_W_CORE = 0.25
_W_GRAM = 0.2
_W_DENSITY = 0.2
_PAUSE_MS = 1_000
_PAUSE_BONUS = 0.02
_SILENCE_PENALTY = 0.3
_JUNK_PENALTY = 0.1
"""含尚未審核的離題／口誤／重複時的固定扣分（另外依占比再扣）。"""
_REPEAT_PENALTY = 0.15
"""和同單元已選候選的內容相似度扣分權重（避免挑到一樣的話）。"""
_LENGTH_PENALTY = 0.08

# 候選池容許誤差（相對 target_ms）：低於 goal − UNDER 才繼續補，最多到 goal ＋ OVER
_UNDER = 0.03
_OVER = 0.05


@dataclass(slots=True)
class _Sentence:
    group: SentenceGroup
    grams: set[str]  # 正規化（含同義詞代表詞）後的字元 bigram
    hits: set[str]  # 命中的大綱關鍵詞
    item_id: str | None = None
    region: Span = field(default_factory=lambda: Span(start_ms=0, end_ms=0))
    start_ms: int = 0  # 作為候選起點時的切點
    end_ms: int = 0  # 作為候選終點時的切點
    pause_before: bool = False
    pause_after: bool = False
    silence_ms: int = 0  # 這一句與它後面空白中的靜音刪除長度
    silence_inside_ms: int = 0  # 只算句子本身的部分（當最後一句時用）
    junk_ms: int = 0  # 尚未審核的離題／口誤／重複長度
    excluded: bool = False


@dataclass(slots=True)
class _Target:
    """某個細項（或沒有細項時的單元）要比對的關鍵詞與 bigram。"""

    title: str
    item_terms: list[str]
    core_terms: list[str]
    grams: set[str]


@dataclass(slots=True)
class _Window:
    first: int  # sentence index（含）
    last: int  # sentence index（含）
    start_ms: int
    end_ms: int
    item_id: str | None
    score: float
    silence_ms: int
    junk_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(slots=True)
class _UnitPool:
    unit: Unit
    targets: dict[str | None, _Target]
    length_ms: int
    windows: list[_Window]  # 依分數由高到低
    fallback: _Window | None = None
    chosen: list[_Window] = field(default_factory=list)

    @property
    def allocated_ms(self) -> int:
        return sum(w.duration_ms for w in self.chosen)


# ---------------------------------------------------------------------------
# 句子與單元
# ---------------------------------------------------------------------------


def _overlap_ms(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def _canon(text: str, glossary: Glossary) -> str:
    return glossary.canonicalize_text(normalize(text))


def _sentences(
    cues: Sequence[Cue],
    terms: Sequence[str],
    removals: Sequence[Removal],
    glossary: Glossary,
    snap: SnapSettings | None = None,
) -> list[_Sentence]:
    """把字幕合併成句子組，並算好每句的特徵與切點。"""
    groups = build_groups(cues)
    by_id = {c.id: c for c in cues}
    snap = snap or SnapSettings()

    cut = [r.span for r in removals if r.kind != RemovalKind.SILENCE and _is_cut(r)]
    junk = [r.span for r in removals if r.kind != RemovalKind.SILENCE and r.decision == Decision.PENDING and not _is_cut(r)]
    silence = [r.span for r in removals if r.kind == RemovalKind.SILENCE and r.decision != Decision.REJECT]
    cut, junk, silence = union(cut), union(junk), union(silence)

    out: list[_Sentence] = []
    for i, g in enumerate(groups):
        text = "".join(_canon(by_id[c].text, glossary) for c in g.cue_ids)
        s = _Sentence(group=g, grams=bigrams_of(text), hits={t for t in terms if t in text})
        prev_end = groups[i - 1].end_ms if i else None
        next_start = groups[i + 1].start_ms if i + 1 < len(groups) else None
        s.start_ms = snap_start(g.start_ms, groups, snap.pre_pad_ms)
        s.end_ms = snap_end(g.end_ms, groups, snap.post_pad_ms)
        if prev_end is not None:
            s.start_ms = max(s.start_ms, (prev_end + g.start_ms + 1) // 2)
        if next_start is not None:
            s.end_ms = min(s.end_ms, (g.end_ms + next_start) // 2)
        s.pause_before = prev_end is None or g.start_ms - prev_end >= _PAUSE_MS
        s.pause_after = next_start is None or next_start - g.end_ms >= _PAUSE_MS

        length = g.end_ms - g.start_ms
        removed = sum(_overlap_ms(g.start_ms, g.end_ms, r.start_ms, r.end_ms) for r in cut)
        # 很長的重疊句子組只被刪掉一小段時，不整組丟掉，改用扣分
        s.excluded = removed > 0 and (removed * 4 >= length or removed >= 3_000)
        s.junk_ms = sum(_overlap_ms(g.start_ms, g.end_ms, r.start_ms, r.end_ms) for r in junk) + (
            0 if s.excluded else removed
        )
        after = next_start if next_start is not None else g.end_ms
        s.silence_ms = sum(_overlap_ms(g.start_ms, after, r.start_ms, r.end_ms) for r in silence)
        s.silence_inside_ms = sum(_overlap_ms(g.start_ms, g.end_ms, r.start_ms, r.end_ms) for r in silence)
        out.append(s)
    return out


def _is_cut(r: Removal) -> bool:
    """這筆刪除是否已確定生效（待處理的手動刪除依契約視為套用）。"""
    return r.decision == Decision.APPLY or (r.decision == Decision.PENDING and r.kind == RemovalKind.MANUAL)


def _assign(sentences: list[_Sentence], segments: Sequence[Segment]) -> dict[str, list[int]]:
    """依句子中點分到單元，並記下所屬細項與該處的可用範圍。回傳 ``{unit_id: [sentence index]}``。"""
    ordered = sorted((s for s in segments if Flag.ORPHAN not in s.flags), key=lambda s: (s.effective.start_ms, s.id))
    unit_spans: dict[str, list[Span]] = {}
    for seg in ordered:
        unit_spans.setdefault(seg.unit_id, []).append(seg.effective)
    regions = sorted(
        ((r, unit_id) for unit_id, spans in unit_spans.items() for r in union(spans)),
        key=lambda x: (x[0].start_ms, x[1]),
    )
    result: dict[str, list[int]] = {unit_id: [] for unit_id in unit_spans}
    for i, s in enumerate(sentences):
        g = s.group
        mid = (g.start_ms + g.end_ms) // 2
        for region, unit_id in regions:
            if region.start_ms <= mid < region.end_ms:
                s.region = region
                best = 0
                for seg in ordered:
                    if seg.unit_id != unit_id:
                        continue
                    n = _overlap_ms(g.start_ms, g.end_ms, seg.effective.start_ms, seg.effective.end_ms)
                    if n > best:
                        best, s.item_id = n, seg.item_id
                result[unit_id].append(i)
                break
    return result


def _targets(unit: Unit, terms: Sequence[str], glossary: Glossary) -> dict[str | None, _Target]:
    def pick(text: str) -> list[str]:
        canon = _canon(text, glossary)
        return [t for t in terms if t in canon]

    def grams(*texts: str) -> set[str]:
        return set().union(*(bigrams_of(_canon(t, glossary)) for t in texts if t))

    core_text = unit.core or unit.title
    core_terms = pick(core_text)
    out: dict[str | None, _Target] = {None: _Target("", pick(unit.title), core_terms, grams(unit.title, core_text))}
    for item in unit.items:
        out[item.id] = _Target(
            item.title, pick(f"{item.title}\n{item.desc}"), core_terms, grams(item.title, core_text)
        )
    return out


# ---------------------------------------------------------------------------
# 候選窗
# ---------------------------------------------------------------------------


def _rate(found: set[str], wanted: Sequence[str]) -> float:
    return sum(t in found for t in wanted) / len(wanted) if wanted else 0.0


def _runs(sentences: Sequence[_Sentence], members: Sequence[int], skip_excluded: bool) -> Iterable[list[int]]:
    """把單元的句子切成可以串成候選窗的連續段落。"""
    run: list[int] = []
    for i in members:
        s = sentences[i]
        if skip_excluded and s.excluded:
            continue
        if run and (i != run[-1] + 1 or s.group.start_ms - sentences[run[-1]].group.end_ms > MAX_INNER_GAP_MS):
            yield run
            run = []
        run.append(i)
    if run:
        yield run


def _build_windows(pool: _UnitPool, sentences: Sequence[_Sentence], members: Sequence[int], skip_excluded: bool) -> None:
    fallback_key: tuple[int, float] | None = None
    for run in _runs(sentences, members, skip_excluded):
        for a, first in enumerate(run):
            head = sentences[first]
            start = max(head.start_ms, min(head.region.start_ms, head.group.start_ms))
            grams: set[str] = set()
            hits: set[str] = set()
            item_ms: dict[str | None, int] = {}
            with_hits = silence = junk = 0
            for n, last in enumerate(run[a:], start=1):
                s = sentences[last]
                grams |= s.grams
                hits |= s.hits
                item_ms[s.item_id] = item_ms.get(s.item_id, 0) + (s.group.end_ms - s.group.start_ms)
                with_hits += bool(s.hits)
                junk += s.junk_ms
                end = min(s.end_ms, max(s.region.end_ms, s.group.end_ms))
                duration = end - start
                window_silence = silence + s.silence_inside_ms
                silence += s.silence_ms
                item_id = max(item_ms, key=item_ms.__getitem__)
                target = pool.targets.get(item_id) or pool.targets[None]
                score = (
                    _W_ITEM * _rate(hits, target.item_terms)
                    + _W_CORE * _rate(hits, target.core_terms)
                    + _W_GRAM * (len(target.grams & grams) / len(target.grams) if target.grams else 0.0)
                    + _W_DENSITY * with_hits / n
                    + _PAUSE_BONUS * (head.pause_before + s.pause_after)
                )
                if duration > 0:
                    score -= _SILENCE_PENALTY * min(1.0, window_silence / duration)
                    if junk:
                        score -= _JUNK_PENALTY + _SILENCE_PENALTY * min(1.0, junk / duration)
                window = _Window(
                    first, last, start, end, item_id, round(min(1.0, max(0.0, score)), 3), window_silence, junk
                )
                if MIN_WINDOW_MS <= duration <= MAX_WINDOW_MS:
                    pool.windows.append(window)
                elif duration > 0:
                    distance = MIN_WINDOW_MS - duration if duration < MIN_WINDOW_MS else duration - MAX_WINDOW_MS
                    key = (distance, -window.score)
                    if fallback_key is None or key < fallback_key:
                        fallback_key, pool.fallback = key, window
                if duration > MAX_WINDOW_MS:
                    break
    pool.windows.sort(key=lambda w: (-w.score, w.first, w.last))


def _pick(pool: _UnitPool, sentences: Sequence[_Sentence], cap_ms: int, desired_ms: int) -> _Window | None:
    """和已選候選不重疊、長度不超過 ``cap_ms`` 的最佳候選窗。"""

    def grams(w: _Window) -> set[str]:
        return set().union(*(sentences[i].grams for i in range(w.first, w.last + 1)))

    chosen_grams = [grams(w) for w in pool.chosen]
    best: _Window | None = None
    best_value = float("-inf")
    for w in pool.windows:
        if w.score <= best_value:  # 之後的分數更低，扣分項只會讓它更小
            break
        if w.duration_ms > cap_ms or any(w.first <= c.last and c.first <= w.last for c in pool.chosen):
            continue
        value = w.score - _LENGTH_PENALTY * abs(w.duration_ms - desired_ms) / MAX_WINDOW_MS
        if chosen_grams and value > best_value:
            g = grams(w)
            value -= _REPEAT_PENALTY * max(len(g & c) / max(1, len(g | c)) for c in chosen_grams)
        if value > best_value:
            best, best_value = w, value
    return best


def _clamp(value: float, lo: int, hi: int) -> int:
    return int(min(max(value, lo), hi))


def _cover(pools: Sequence[_UnitPool], sentences: Sequence[_Sentence], quotas: Sequence[float], cap: float | None) -> None:
    """每個單元先取一段。"""
    for pool, quota in zip(pools, quotas):
        pool.chosen.clear()
        limit = int(cap if cap is not None else max(quota, 30_000))
        w = _pick(pool, sentences, limit, _clamp(quota, 25_000, 60_000))
        if w is None:
            w = min(pool.windows, key=lambda x: (x.duration_ms, -x.score), default=pool.fallback)
        if w is not None:
            pool.chosen.append(w)


def _allocate(pools: Sequence[_UnitPool], sentences: Sequence[_Sentence], target_ms: int, pool_factor: float) -> None:
    goal = target_ms * pool_factor
    total_length = sum(p.length_ms for p in pools) or 1
    quotas = [goal * p.length_ms / total_length for p in pools]
    ceiling = goal + _OVER * target_ms
    _cover(pools, sentences, quotas, None)
    if sum(p.allocated_ms for p in pools) > ceiling:  # 單元很多、目標很短時改取最短的候選
        _cover(pools, sentences, quotas, MIN_WINDOW_MS * 1.25)

    total = sum(p.allocated_ms for p in pools)
    while goal - total > _UNDER * target_ms:
        deficits = sorted(
            ((quota - pool.allocated_ms, k) for k, (pool, quota) in enumerate(zip(pools, quotas))),
            key=lambda x: (-x[0], x[1]),
        )
        for deficit, k in deficits:
            cap = int(min(ceiling - total, max(deficit + 10_000, 30_000)))
            desired = _clamp(min(deficit, goal - total), 25_000, 60_000)
            w = _pick(pools[k], sentences, cap, desired)
            if w is not None:
                pools[k].chosen.append(w)
                total += w.duration_ms
                break
        else:
            break  # 沒有可以再加的素材


# ---------------------------------------------------------------------------
# 輸出
# ---------------------------------------------------------------------------


def _term_list(terms: Sequence[str]) -> str:
    """列出最多 4 個命中詞；被其他命中詞包含的短詞不重複列。"""
    shown = [t for t in terms if not any(t != other and t in other for other in terms)]
    return "、".join(shown[:4]) + ("等" if len(shown) > 4 else "")


def _reason(w: _Window, pool: _UnitPool, sentences: Sequence[_Sentence]) -> str:
    target = pool.targets.get(w.item_id) or pool.targets[None]
    found: set[str] = set().union(*(sentences[i].hits for i in range(w.first, w.last + 1)))
    parts: list[str] = []
    item_found = [t for t in target.item_terms if t in found]
    if item_found:
        label = f"細項「{target.title}」" if target.title else "單元標題"
        parts.append(f"{label}關鍵詞 {len(item_found)}/{len(target.item_terms)}（{_term_list(item_found)}）")
    core_found = [t for t in target.core_terms if t in found]
    if core_found:
        parts.append(f"單元核心關鍵詞 {len(core_found)}/{len(target.core_terms)}（{_term_list(core_found)}）")
    if not parts:
        parts.append("未命中大綱關鍵詞，依單元長度比例保留")
    if w.silence_ms >= 1_000:
        parts.append(f"含靜音約 {round(w.silence_ms / 1000)} 秒")
    if w.junk_ms:
        parts.append("含待確認的離題／口誤／重複")
    if w.duration_ms < MIN_WINDOW_MS:
        parts.append("可用段落不足 20 秒")
    elif w.duration_ms > MAX_WINDOW_MS:
        parts.append("單句字幕太長或彼此重疊，無法切短，超過 90 秒")
    return "；".join(parts)


def _default_selection(candidates: Sequence[HighlightCandidate], target_ms: int, min_ms: int, max_ms: int) -> None:
    """先從每個單元各勾一段最高分的（需求 5.5「從各單元挑核心段落」，依分數高的單元優先，第一輪總長不超過目標，所以單元很多時不保證每個單元都選到），
    再把其餘候選依分數由高到低勾選；下一段會超過目標時，改挑一段讓總長最接近目標（盡量不低於 ``min_ms``）的就停止。
    總長不超過 ``max_ms``。"""
    ranked = sorted(candidates, key=lambda c: (-c.score, c.span.start_ms))
    total = 0
    seen_units: set[str] = set()
    for c in ranked:
        if c.unit_id in seen_units:
            continue
        seen_units.add(c.unit_id)
        if total + c.span.duration_ms <= min(target_ms, max_ms):
            c.selected = True
            total += c.span.duration_ms
    ranked = [c for c in ranked if not c.selected]

    def miss(n: int) -> tuple[bool, int]:
        return n < min_ms, abs(n - target_ms)

    for i, c in enumerate(ranked):
        if total + c.span.duration_ms <= min(target_ms, max_ms):
            c.selected = True
            total += c.span.duration_ms
            continue
        rest = [x for x in ranked[i:] if total + x.span.duration_ms <= max_ms]
        if rest:
            last = min(rest, key=lambda x: miss(total + x.span.duration_ms))  # 平手取分數高的
            if miss(total + last.span.duration_ms) < miss(total):
                last.selected = True
        break


def build_highlight_candidates(
    outline: OutlineTree,
    cutlist: Cutlist,
    cues: Sequence[Cue],
    settings: HighlightSettings,
    snap: SnapSettings | None = None,
) -> list[HighlightCandidate]:
    """依單元長度比例分配目標，用連續句子組成 20–90 秒的候選窗，以單元核心與細項標題的相似度評分。

    候選總長約為 ``target_ms × pool_factor``（1.4–1.6 倍）；每個有字幕的單元至少一個候選；
    頭尾對齊句子邊界。``selected`` 預設：每個單元先勾一段最高分的，再依分數補到接近 target_ms 為止。ID ``H001`` 起依時間排序。
    ``snap`` 是專案的前後緩衝設定（契約 2.2.0 新增，未給時用預設值）。
    """
    if not cues or not outline.units:
        return []
    target_ms = settings.target_ms
    if settings.min_ms <= settings.max_ms:
        target_ms = _clamp(target_ms, settings.min_ms, settings.max_ms)

    glossary = load_glossary()
    terms = list(dict.fromkeys(glossary.canonicalize_text(t) for t in extract_keyterms(outline)))
    sentences = _sentences(cues, terms, cutlist.removals, glossary, snap)
    unit_ids = {u.id for u in outline.units}
    segments = [s for s in cutlist.segments if s.unit_id in unit_ids]
    members = _assign(sentences, segments)

    pools: list[_UnitPool] = []
    for unit in outline.units:
        indexes = members.get(unit.id)
        if not indexes:
            continue
        length = total_ms(s.effective for s in segments if s.unit_id == unit.id and Flag.ORPHAN not in s.flags)
        pool = _UnitPool(unit, _targets(unit, terms, glossary), length, [])
        _build_windows(pool, sentences, indexes, skip_excluded=True)
        if not pool.windows and pool.fallback is None:  # 整個單元都在刪除範圍內：仍給一個候選
            _build_windows(pool, sentences, indexes, skip_excluded=False)
        pools.append(pool)

    _allocate(pools, sentences, target_ms, settings.pool_factor)

    chosen = sorted(((w, p) for p in pools for w in p.chosen), key=lambda x: (x[0].start_ms, x[0].end_ms))
    candidates = [
        HighlightCandidate(
            id=f"H{n:03d}",
            unit_id=pool.unit.id,
            item_id=w.item_id,
            span=Span(start_ms=w.start_ms, end_ms=w.end_ms),
            cue_ids=(sentences[w.first].group.cue_ids[0], sentences[w.last].group.cue_ids[-1]),
            score=w.score,
            reason=_reason(w, pool, sentences),
        )
        for n, (w, pool) in enumerate(chosen, start=1)
    ]
    _default_selection(candidates, target_ms, settings.min_ms, settings.max_ms)
    return candidates
