"""口誤重來、重複、離題偵測（T14 擁有，PLAN 4.2）。產生的 Removal 一律 decision=pending、source=heuristic。

規則（門檻是下面的模組常數或 ``HeuristicsSettings``，T50 用真實樣本校正）：

- **口誤重來**（``restart``，刪前一句）：相鄰兩句間隔 < ``restart_max_gap_ms``，而且
  (1) 前一句正規化後是後一句的前綴（信心 ``RESTART_PREFIX_CONFIDENCE``），或
  (2) bigram Jaccard ≥ ``repeat_sim``（信心 ``RESTART_SIMILAR_CONFIDENCE``），或
  (3) 兩句開頭有一大段相同（共同前綴 ≥ ``NEAR_PREFIX_RATIO`` × 前一句長度，至少 ``NEAR_PREFIX_MIN_CHARS`` 字），
      後一句比較長——講到一半改口（信心 ``RESTART_NEAR_PREFIX_CONFIDENCE``），或
  (4) 前一句的後段就是後一句的開頭（重疊 ≥ ``TAIL_OVERLAP_RATIO`` × 前一句長度，至少
      ``TAIL_OVERLAP_MIN_CHARS`` 字）——「這個…這個法鈴喔，」→「這個法鈴喔，要用右手拿。」
      （信心 ``RESTART_TAIL_OVERLAP_CONFIDENCE``）。
  前一句正規化後少於 ``MIN_RESTART_CHARS`` 字時不判（「好」「那」這類發語詞太常見）。
- **重複**（``repeat``，刪後一句）：``repeat_window_ms`` 內出現正規化後相同的句子（或 Jaccard ≥
  ``REPEAT_NEAR_SIM`` 的幾乎相同句，兩句都至少 ``REPEAT_NEAR_MIN_CHARS`` 字），至少 ``MIN_REPEAT_CHARS`` 字。
- **離題／設備調整**（``offtopic``）：命中 ``offtopic_keywords`` 的句子，一句一筆，低信心：
  基本 ``OFFTOPIC_BASE_CONFIDENCE``，句子短（≤ ``OFFTOPIC_SHORT_CHARS`` 字）或前後句也命中時各加
  ``OFFTOPIC_BONUS``，上限 ``OFFTOPIC_MAX_CONFIDENCE``（≤ 0.5，一定要人工確認）。

刪除範圍一律是被刪 cue 本身的 ``[start_ms, end_ms)``（cue 邊界）；吸附到句子群組、合併相鄰刪除由 T20 處理。
"""

from __future__ import annotations

from collections.abc import Sequence

from smartcut.core.models import Cue, Decision, HeuristicsSettings, Removal, RemovalKind, RemovalSource, Span
from smartcut.core.similarity import common_prefix_len
from smartcut.core.textnorm import bigrams_of, normalize

MIN_RESTART_CHARS = 3
MIN_REPEAT_CHARS = 4
NEAR_PREFIX_RATIO = 0.7
NEAR_PREFIX_MIN_CHARS = 4
REPEAT_NEAR_SIM = 0.85
REPEAT_NEAR_MIN_CHARS = 6
RESTART_PREFIX_CONFIDENCE = 0.8
RESTART_SIMILAR_CONFIDENCE = 0.6
RESTART_NEAR_PREFIX_CONFIDENCE = 0.5
TAIL_OVERLAP_RATIO = 0.6
TAIL_OVERLAP_MIN_CHARS = 4
RESTART_TAIL_OVERLAP_CONFIDENCE = 0.5
REPEAT_EXACT_CONFIDENCE = 0.8
REPEAT_NEAR_CONFIDENCE = 0.6

OFFTOPIC_BASE_CONFIDENCE = 0.3
OFFTOPIC_BONUS = 0.1
OFFTOPIC_MAX_CONFIDENCE = 0.5
OFFTOPIC_SHORT_CHARS = 15
OFFTOPIC_NEIGHBOR_GAP_MS = 10_000
"""前後句在這個間隔內也命中離題關鍵字時，視為一串設備調整，提高信心。"""


def _sorted(cues: Sequence[Cue]) -> list[Cue]:
    return sorted(cues, key=lambda c: (c.start_ms, c.end_ms))


def _jac(a: str, b: str) -> float:
    ga, gb = bigrams_of(a), bigrams_of(b)
    union = ga | gb
    return len(ga & gb) / len(union) if union else 0.0


def same_sentence(a: str, b: str) -> bool:
    """兩句是不是同一句的重講（前綴或幾乎相同）。"""
    na, nb = normalize(a), normalize(b)
    return bool(na and nb) and (na.startswith(nb) or nb.startswith(na) or _jac(na, nb) >= 0.6)


def _sec(ms: int) -> str:
    return f"{max(ms, 0) / 1000:.1f}"


def _oneline(text: str) -> str:
    return text.replace("\n", " ")


def _removal(n: int, kind: RemovalKind, cue: Cue, reason: str, confidence: float) -> Removal:
    return Removal(
        id=f"R{n:04d}",
        kind=kind,
        span=Span(start_ms=cue.start_ms, end_ms=cue.end_ms),
        cue_ids=[cue.id],
        removed_text=cue.text,
        reason=reason,
        confidence=confidence,
        source=RemovalSource.HEURISTIC,
        decision=Decision.PENDING,
    )


def _tail_head_overlap(a: str, b: str) -> int:
    """a 的結尾和 b 的開頭重疊的最長長度（不含 a 整句，那是前綴規則）。"""
    for k in range(min(len(a) - 1, len(b)), 0, -1):
        if a[-k:] == b[:k]:
            return k
    return 0


def detect_restarts(cues: Sequence[Cue], settings: HeuristicsSettings) -> list[Removal]:
    """口誤重來（kind=restart）與重複（kind=repeat）。

    - 相鄰兩句間隔 < ``restart_max_gap_ms``，前一句是後一句的前綴，或 bigram Jaccard ≥ ``repeat_sim``
      → 建議刪除前一句，原因「口誤重來」。
    - ``repeat_window_ms`` 內出現相同的句子 → 「重複」。
    - 刪除範圍對齊到 cue 邊界；``removed_text`` 是被刪 cue 的原文；``reason`` 是繁體中文說明。
    - Removal ID 暫用 ``R`` + 序號，由 cutlist 重新編號。

    結果依時間排序；每句最多被列一次。
    """
    ordered = _sorted(cues)
    norms = [normalize(c.text) for c in ordered]
    found: dict[int, tuple[RemovalKind, str, float]] = {}

    # 重複：和視窗內較早的一句相同 → 刪後一句
    for j in range(1, len(ordered)):
        nj = norms[j]
        if len(nj) < MIN_REPEAT_CHARS:
            continue
        for i in range(j - 1, -1, -1):
            gap = ordered[j].start_ms - ordered[i].end_ms
            if gap > settings.repeat_window_ms:
                break
            if i in found and found[i][0] is RemovalKind.REPEAT:
                continue
            ni = norms[i]
            if ni == nj:
                conf, how = REPEAT_EXACT_CONFIDENCE, "相同"
            elif min(len(ni), len(nj)) >= REPEAT_NEAR_MIN_CHARS and _jac(ni, nj) >= REPEAT_NEAR_SIM:
                conf, how = REPEAT_NEAR_CONFIDENCE, "幾乎相同"
            else:
                continue
            reason = (
                f"重複：和 {_sec(gap)} 秒前的 {ordered[i].id}「{_oneline(ordered[i].text)}」{how}，建議刪除後一次。"
            )
            found[j] = (RemovalKind.REPEAT, reason, conf)
            break

    # 口誤重來：相鄰兩句，前一句是後一句的開頭或幾乎相同 → 刪前一句
    for i in range(len(ordered) - 1):
        if i in found or i + 1 in found:  # 下一句已建議刪除（重複）：這句要留著，至少保留一份
            continue
        a, b = ordered[i], ordered[i + 1]
        gap = b.start_ms - a.end_ms
        if gap >= settings.restart_max_gap_ms:
            continue
        na, nb = norms[i], norms[i + 1]
        if len(na) < MIN_RESTART_CHARS or na == nb:
            continue
        if len(na) < len(nb) and nb.startswith(na):
            conf, how = RESTART_PREFIX_CONFIDENCE, "以這句開頭重講"
        elif _jac(na, nb) >= settings.repeat_sim:
            conf, how = RESTART_SIMILAR_CONFIDENCE, f"內容幾乎相同（相似度 {_jac(na, nb):.2f}）"
        elif (
            len(na) < len(nb)
            and common_prefix_len(na, nb) >= max(NEAR_PREFIX_MIN_CHARS, NEAR_PREFIX_RATIO * len(na))
        ):
            conf, how = RESTART_NEAR_PREFIX_CONFIDENCE, f"開頭 {common_prefix_len(na, nb)} 字相同、改口重講"
        elif (k := _tail_head_overlap(na, nb)) >= max(TAIL_OVERLAP_MIN_CHARS, TAIL_OVERLAP_RATIO * len(na)):
            conf, how = RESTART_TAIL_OVERLAP_CONFIDENCE, f"從這句後段的「{na[-k:]}」重講"
        else:
            continue
        reason = f"口誤重來：下一句 {b.id}（間隔 {_sec(gap)} 秒）{how}：「{_oneline(b.text)}」，建議刪除這句。"
        found[i] = (RemovalKind.RESTART, reason, conf)

    return [_removal(n, kind, ordered[k], reason, conf) for n, (k, (kind, reason, conf)) in enumerate(sorted(found.items()), 1)]


def detect_offtopic(cues: Sequence[Cue], settings: HeuristicsSettings) -> list[Removal]:
    """離題／設備調整（kind=offtopic）：命中 ``offtopic_keywords`` 的句子，低信心（confidence ≤ 0.5）。

    一句一筆（方便逐句接受或拒絕），依時間排序。``reason`` 列出命中的關鍵字。
    """
    keywords = [(k, normalize(k)) for k in settings.offtopic_keywords]
    keywords = [(k, n) for k, n in keywords if n]
    ordered = _sorted(cues)
    norms = [normalize(c.text) for c in ordered]
    matched = [[k for k, n in keywords if n in text] for text in norms]

    out: list[Removal] = []
    for i, cue in enumerate(ordered):
        if not matched[i]:
            continue
        conf = OFFTOPIC_BASE_CONFIDENCE
        notes = []
        if len(norms[i]) <= OFFTOPIC_SHORT_CHARS:
            conf += OFFTOPIC_BONUS
            notes.append("句子短")
        neighbor = (i > 0 and matched[i - 1] and cue.start_ms - ordered[i - 1].end_ms <= OFFTOPIC_NEIGHBOR_GAP_MS) or (
            i + 1 < len(ordered) and matched[i + 1] and ordered[i + 1].start_ms - cue.end_ms <= OFFTOPIC_NEIGHBOR_GAP_MS
        )
        if neighbor:
            conf += OFFTOPIC_BONUS
            notes.append("前後句也像設備調整")
        conf = round(min(conf, OFFTOPIC_MAX_CONFIDENCE), 2)
        extra = f"（{'、'.join(notes)}）" if notes else ""
        reason = f"疑似離題／設備調整：命中關鍵字「{'」「'.join(matched[i])}」{extra}，低信心，請人工確認。"
        out.append(_removal(len(out) + 1, RemovalKind.OFFTOPIC, cue, reason, conf))
    return out
