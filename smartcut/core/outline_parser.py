"""大綱 docx → OutlineTree（T10 擁有，PLAN 3.3）。

狀態機（依 ``iter_blocks()`` 的區塊流）：

``head``（第一個單元之前）→ ``body``（單元與細項）→ ``tail``（區塊 C：核心科儀流程速記、對照表、
原稿複查、修訂紀錄、課程總結；不再解析細項）。``tail`` 中如果又出現完整的單元標題（含括號時間），
回到 ``body``。

比對都在 NFKC 正規化後的文字上進行（全形括號／冒號／｜／［］會變成半形），
擷取出的標題、說明等文字則取自原文（``timeparse.NormText`` 對照位置）。

拿到真實樣本前的寬鬆假設（都記在這裡，方便日後調整）：

- 課程名稱：第一個含「｜」且含「大綱」或「心智圖」的區塊；找不到時用樣式 Title 的區塊。
  日期：第一個符合 ``YYYY 年 M 月 D 日``（或 ``YYYY/M/D``、``YYYY-M-D``、``YYYY.M.D``）的區塊，``date_text`` 是整個區塊。
- 主軸：儲存格（或文字方塊、或第一單元前的段落）第一行符合 ``^(0?\\d|\\d{2})\\s+標題``，
  且同一格（段落時是下一個主軸或單元標題之前、8 個區塊內）有「對應原課程：單元…｜時間們」。單元清單可用頓號、逗號、及、和、與分隔，
  也接受「一至三」這類範圍。``Axis.raw`` = 標題行＋換行＋對應行。
- 單元標題：``第N單元[：]標題（時間）``；沒有冒號時一定要有括號時間，以免把「第六單元結束時間…」當成標題。
  同一單元編號重複出現時記 ``UNIT_DUPLICATE``，後面的細項併入先前的單元。
- 細項：文字編號 ``1.``／``1、``／``1．``，或 Word 自動編號（``num_label``）；時間取第一個「括號內含時間」的括號，
  沒有括號時退而取整行中的時間。編號行找不到時間時仍建立細項並記 ``ITEM_NO_TIME``。
  細項編號重複時改用流水號。細項之後、非標題樣式的一般段落視為該細項說明的延續（以換行接上）。
- 學生版編註：``［學生版編註：…］`` 掛到所在細項，獨立成段時掛到前一個細項；從說明中移除。
- 區塊 C 標題：去掉前導編號後長度 ≤ 20、不含時間、且含上述關鍵字之一。只在第一個單元之後生效。
- review_notes：「原稿複查」區段內含時間的區塊（去掉前導編號）；``unit_no`` 是文中第一個「第N單元」，
  ``item_no`` 是「第 N 項」或「細項 N」。複查內的單獨時間不另記警告。
- 主軸：主軸時間和其對應單元範圍的聯集不相等時記 ``AXIS_UNIT_TIME_MISMATCH`` 警告（含「只涵蓋一部分」）；
  OutlineIssue 的 ``axis_mismatch`` 只列出**超出**單元範圍的部分（docs/contracts.md 4.1）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from os import PathLike
from pathlib import Path

from smartcut.core.cnnum import cn_to_int
from smartcut.core.docx_blocks import Block, iter_blocks
from smartcut.core.models import (
    Axis,
    CourseInfo,
    Item,
    OutlineIssue,
    OutlineIssueKind,
    OutlineSource,
    OutlineTree,
    ParseWarning,
    ParseWarningCode,
    ReviewNote,
    SourceLoc,
    SourceLocKind,
    Span,
    TimeRange,
    Unit,
)
from smartcut.core.timecode import format_hms
from smartcut.core.timeparse import NormText, find_time_tokens, parse_time_ranges

PARSER_VERSION = "1.0.0"
"""寫入 OutlineTree.parser_version。"""

GAP_MIN_MS = 500
"""大綱空檔至少要這麼長才列出。"""

_CN_CHARS = "〇零○一二兩两三四五六七八九十百廿卅壹貳參肆伍陸柒捌玖拾佰"
_NUM = rf"[\d{_CN_CHARS}]+"

_TITLE_HINT_RE = re.compile(r"大綱|心智圖")
_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_DATE_ALT_RE = re.compile(r"(?<!\d)(\d{4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?!\d)")
_AXIS_HEAD_RE = re.compile(r"^\s*(0?\d|\d{2})(?:\s+|\s*[.、]\s*)(\S.*?)\s*$")
_AXIS_MAP_RE = re.compile(rf"對應原課程\s*[:]?\s*(?:第\s*)?(?:單元)?\s*([{_CN_CHARS}\d、,及和與至到~\-\s]+?)\s*(?:單元)?\s*[|｜]\s*(.*)$")
_UNIT_RE = re.compile(rf"^\s*第\s*({_NUM})\s*單元\s*(:)?\s*(.*?)\s*$")
_CORE_RE = re.compile(r"^\s*單元核心\s*:\s*(.*?)\s*$")
_ITEM_NUM_RE = re.compile(r"^\s*(\d{1,3})\s*(?:[.、]|\s*\))\s*(?!\d)")
_LABEL_NUM_RE = re.compile(rf"^\s*\(?\s*({_NUM})\s*[.、)]?\s*$")
_NOTE_RE = re.compile(r"[\[［【]\s*學生版編註\s*[:：]\s*(.*?)\s*[\]］】]")
_PAREN_RE = re.compile(r"\(([^()]*)\)")
_LEAD_ENUM_RE = re.compile(rf"^\s*(?:[\d{_CN_CHARS}]+|[A-Za-z])\s*[.、)]\s*")
_REVIEW_UNIT_RE = re.compile(rf"第\s*({_NUM})\s*單元")
_REVIEW_ITEM_RE = re.compile(rf"第\s*({_NUM})\s*(?:細項|項)|細項\s*({_NUM})")

_AXIS_LOOKAHEAD = 8  # 主軸標題到「對應原課程」之間最多幾段
_TAIL_KEYWORDS = ("核心科儀流程速記", "對照表", "原稿複查", "修訂紀錄", "課程總結")
_REVIEW_KEYWORDS = ("原稿複查", "複查")
_TAIL_HEADING_MAX = 20


# ---------------------------------------------------------------- 小工具


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _cn_no(n: int) -> str:
    """1 → 一、10 → 十、23 → 二十三，訊息用。"""
    digits = "零一二三四五六七八九"
    if 0 <= n < 10:
        return digits[n]
    if n < 100:
        t, o = divmod(n, 10)
        return ("" if t == 1 else digits[t]) + "十" + (digits[o] if o else "")
    return str(n)


def _secs(ms: int) -> str:
    return f"{ms // 1000}" if ms % 1000 == 0 else f"{ms / 1000:.1f}".rstrip("0").rstrip(".")


def _with_loc(warnings: list[ParseWarning], loc: SourceLoc | None) -> list[ParseWarning]:
    return [w.model_copy(update={"loc": loc}) for w in warnings]


def strip_enum(text: str) -> str:
    return _LEAD_ENUM_RE.sub("", text, count=1).strip()


def _union(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _subtract(base: list[tuple[int, int]], cut: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """base − cut（兩者都會先取聯集）。"""
    result: list[tuple[int, int]] = []
    cut = _union(cut)
    for a, b in _union(base):
        cur = a
        for c, d in cut:
            if d <= cur or c >= b:
                continue
            if c > cur:
                result.append((cur, c))
            cur = max(cur, d)
            if cur >= b:
                break
        if cur < b:
            result.append((cur, b))
    return result


# ---------------------------------------------------------------- 狀態機


@dataclass
class _Group:
    """同一個儲存格（或單一段落）的區塊。"""

    blocks: list[Block]

    @property
    def loc(self) -> SourceLoc:
        return self.blocks[0].loc


@dataclass
class _State:
    duration_ms: int | None
    course: CourseInfo = field(default_factory=CourseInfo)
    title_style_fallback: str | None = None
    axes: list[Axis] = field(default_factory=list)
    units: list[Unit] = field(default_factory=list)
    review_notes: list[ReviewNote] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)
    phase: str = "head"
    in_review: bool = False
    unit: Unit | None = None
    item: Item | None = None

    def warn(self, code: ParseWarningCode, message: str, raw: str, loc: SourceLoc | None) -> None:
        self.warnings.append(ParseWarning(code=code, message=message, raw=raw, loc=loc))

    def times(self, text: str, loc: SourceLoc | None) -> list[TimeRange]:
        ranges, warns = parse_time_ranges(text, self.duration_ms)
        self.warnings.extend(_with_loc(warns, loc))
        return ranges


def _cell_key(loc: SourceLoc) -> tuple | None:
    if loc.table is None:
        return None
    return (loc.kind, loc.table, loc.row, loc.col)


def _group_blocks(blocks: list[Block]) -> list[_Group]:
    """相鄰且屬於同一儲存格的區塊合成一組；其餘每個區塊自成一組。"""
    groups: list[_Group] = []
    for b in blocks:
        key = _cell_key(b.loc)
        if groups and key is not None and _cell_key(groups[-1].loc) == key:
            groups[-1].blocks.append(b)
        else:
            groups.append(_Group([b]))
    return groups


def _try_course(st: _State, block: Block, nt: NormText) -> None:
    text = block.text.strip()
    if st.course.title is None and "|" in nt.text and _TITLE_HINT_RE.search(nt.text):
        st.course.title = text
    if st.title_style_fallback is None and block.style and block.style.lower() == "title":
        st.title_style_fallback = text
    if st.course.date_text is None:
        m = _DATE_RE.search(nt.text) or _DATE_ALT_RE.search(nt.text)
        if m:
            y, mo, d = (int(x) for x in m.groups())
            st.course.date_text = text
            if 1 <= mo <= 12 and 1 <= d <= 31:
                st.course.date_iso = f"{y:04d}-{mo:02d}-{d:02d}"


def _parse_unit_list(text: str) -> list[int] | None:
    nos: list[int] = []
    for part in re.split(r"[、,及和與\s]+", text.strip()):
        if not part:
            continue
        rng = re.split(r"至|到|~|-", part)
        if len(rng) == 2:
            a, b = cn_to_int(rng[0]), cn_to_int(rng[1])
            if a is None or b is None or b < a:
                return None
            nos.extend(range(a, b + 1))
            continue
        n = cn_to_int(part)
        if n is None:
            return None
        nos.append(n)
    return nos


def _try_axis(st: _State, lines: list[tuple[Block, NormText]]) -> bool:
    """lines[0] 是主軸標題行；在其餘行中找「對應原課程」。成功建立主軸時回傳 True。"""
    head_block, head = lines[0]
    m = _AXIS_HEAD_RE.match(head.text)
    if not m or "對應原課程" in head.text:
        return False
    map_line = next(((b, nt) for b, nt in lines[1:] if "對應原課程" in nt.text), None)
    if map_line is None:
        return False
    no = int(m.group(1))
    title = head.orig(m.start(2), m.end(2)).strip()
    mb, mnt = map_line
    raw = head_block.text.strip() + "\n" + mb.text.strip()
    loc = head_block.loc
    unit_nos: list[int] = []
    ranges: list[TimeRange] = []
    mm = _AXIS_MAP_RE.search(mnt.text)
    if mm:
        parsed = _parse_unit_list(mm.group(1))
        if parsed is None:
            st.warn(ParseWarningCode.AXIS_UNIT_UNKNOWN, f"主軸 {no:02d} 的對應單元無法解讀", mb.text.strip(), loc)
        else:
            unit_nos = parsed
        times_text = mnt.orig(mm.start(2), mm.end(2))
    else:
        times_text = mb.text
        st.warn(ParseWarningCode.AXIS_UNIT_UNKNOWN, f"主軸 {no:02d} 的「對應原課程」格式無法解讀", mb.text.strip(), loc)
    ranges = st.times(times_text, loc)
    if not ranges:
        st.warn(ParseWarningCode.TIME_UNPARSED, f"主軸 {no:02d} 找不到時間", mb.text.strip(), loc)
    st.axes.append(
        Axis(id=f"A{no:02d}", no=no, title=title, unit_nos=unit_nos, ranges=ranges, raw=raw, loc=loc)
    )
    return True


def _axis_lookahead(groups, start: int) -> list[tuple[Block, NormText]]:
    """段落型主軸：往後取段落直到「對應原課程」。中間可以夾重點條列，遇到下一個主軸或單元標題就停。"""
    look: list[tuple[Block, NormText]] = []
    for group in groups[start : start + _AXIS_LOOKAHEAD]:
        for block in group.blocks[:1]:
            nt = NormText(block.text.strip())
            if _AXIS_HEAD_RE.match(nt.text) or _match_unit(nt) is not None:
                return look
            look.append((block, nt))
            if "對應原課程" in nt.text:
                return look
    return look


def _match_unit(nt: NormText) -> tuple[int, str, str | None] | None:
    """單元標題 → (編號, 標題原文, 時間原文|None)。"""
    m = _UNIT_RE.match(nt.text)
    if not m:
        return None
    no = cn_to_int(m.group(1))
    if no is None:
        return None
    rest_a, rest_b = m.start(3), m.end(3)
    rest = nt.text[rest_a:rest_b]
    time_text: str | None = None
    title_end = rest_b
    paren = None
    for p in _PAREN_RE.finditer(rest):
        if find_time_tokens(p.group(1)):
            paren = p
    if paren is not None:
        time_text = nt.orig(rest_a + paren.start(1), rest_a + paren.end(1))
        title_end = rest_a + paren.start()
    elif find_time_tokens(rest):
        first = find_time_tokens(rest)[0][0]
        time_text = nt.orig(rest_a + first, rest_b)
        title_end = rest_a + first
    if m.group(2) is None and time_text is None:
        return None  # 沒有冒號也沒有時間：多半是句子裡提到「第N單元」
    title = nt.orig(rest_a, title_end).strip().rstrip(":：-–— ").strip()
    return no, title, time_text


def _start_unit(st: _State, block: Block, nt: NormText, no: int, title: str, time_text: str | None) -> None:
    loc = block.loc
    raw = block.text.strip()
    rng: TimeRange | None = None
    if time_text is not None:
        n_before = len(st.warnings)
        ranges = st.times(time_text, loc)
        if ranges:
            rng = ranges[0]
            if len(ranges) > 1:
                st.warn(ParseWarningCode.TIME_UNPARSED, f"第{_cn_no(no)}單元標題有多段時間，只取第一段", raw, loc)
        elif len(st.warnings) == n_before:  # 已有 RANGE_INVERTED 等警告時不重複記
            st.warn(ParseWarningCode.TIME_UNPARSED, f"第{_cn_no(no)}單元標題的時間無法解讀", raw, loc)
    else:
        st.warn(ParseWarningCode.TIME_UNPARSED, f"第{_cn_no(no)}單元標題找不到時間", raw, loc)
    existing = next((u for u in st.units if u.no == no), None)
    if existing is not None:
        st.warn(ParseWarningCode.UNIT_DUPLICATE, f"第{_cn_no(no)}單元重複出現，細項併入先前的單元", raw, loc)
        st.unit = existing
    else:
        st.unit = Unit(id=f"U{no:02d}", no=no, title=title, range=rng, raw=raw, loc=loc)
        st.units.append(st.unit)
    st.item = None


def _split_item_text(nt: NormText, a: int) -> tuple[str, str | None, str]:
    """細項文字（正規化位置 a 之後）→ (標題原文, 時間原文|None, 說明原文)。"""
    text = nt.text
    paren = None
    for p in _PAREN_RE.finditer(text, a):
        if find_time_tokens(p.group(1)):
            paren = p
            break
    if paren is not None:
        title = nt.orig(a, paren.start()).strip()
        time_text = nt.orig(paren.start(1), paren.end(1))
        rest = paren.end()
    else:
        tokens = [t for t in find_time_tokens(text) if t[0] >= a]
        if not tokens:
            head = text[a:]
            m = re.search(r"[:]", head)
            if m:
                return nt.orig(a, a + m.start()).strip(), None, nt.orig(a + m.end(), len(text)).strip()
            return nt.orig(a, len(text)).strip(), None, ""
        title = nt.orig(a, tokens[0][0]).strip()
        time_text = nt.orig(tokens[0][0], tokens[-1][1])
        rest = tokens[-1][1]
    m = re.match(r"\s*[:]?\s*", text[rest:])
    desc = nt.orig(rest + (m.end() if m else 0), len(text)).strip()
    return title.rstrip(":：-–— ").strip(), time_text, desc


def _extract_note(text: str) -> tuple[str, str | None]:
    """回傳（移除編註後的文字, 編註內文|None）。"""
    m = _NOTE_RE.search(text)
    if not m:
        return text, None
    return (text[: m.start()] + text[m.end() :]).strip(), m.group(1).strip()


def _add_item(st: _State, block: Block, nt: NormText, no: int, start: int) -> None:
    unit = st.unit
    assert unit is not None
    loc = block.loc
    raw = block.text.strip()
    if block.num_label:
        raw = f"{block.num_label} {raw}"
    title, time_text, desc = _split_item_text(nt, start)
    title, note_in_title = _extract_note(title)
    desc, note = _extract_note(desc)
    note = note or note_in_title
    used = {i.no for i in unit.items}
    if no in used or no <= 0:
        no = max(used, default=0) + 1
    ranges: list[TimeRange] = []
    if time_text is not None:
        ranges = st.times(time_text, loc)
    if not ranges:
        st.warn(
            ParseWarningCode.ITEM_NO_TIME,
            f"第{_cn_no(unit.no)}單元細項 {no}「{title}」找不到時間",
            raw,
            loc,
        )
    st.item = Item(
        id=f"{unit.id}-{no:02d}",
        no=no,
        title=title,
        desc=desc,
        ranges=ranges,
        student_note=note,
        raw=raw,
        loc=loc,
    )
    unit.items.append(st.item)


def _is_tail_heading(block: Block, nt: NormText) -> bool:
    text = strip_enum(nt.text).strip(" []【】「」:")
    if len(text) > _TAIL_HEADING_MAX or find_time_tokens(nt.text):
        return False
    if _is_heading_style(block):
        return any(k in text for k in _TAIL_KEYWORDS)
    # 沒有標題樣式時只認「以關鍵字開頭、不是編號細項」的段落，說明句「詳見後方手印對照表」不算
    numbered = bool(block.num_label or _ITEM_NUM_RE.match(nt.text))
    return not numbered and text.startswith(_TAIL_KEYWORDS)


def _is_heading_style(block: Block) -> bool:
    s = (block.style or "").lower()
    return s.startswith(("heading", "標題")) or s == "title"


def _add_review_note(st: _State, block: Block, nt: NormText) -> None:
    if not find_time_tokens(nt.text):
        return
    m = _LEAD_ENUM_RE.match(nt.text)
    text = nt.orig(m.end(), len(nt.text)).strip() if m else nt.original
    ranges, _ = parse_time_ranges(text, st.duration_ms)  # 複查內的單獨時間是正常寫法，不記警告
    norm = NormText(text).text
    mu = _REVIEW_UNIT_RE.search(norm)
    mi = _REVIEW_ITEM_RE.search(norm)
    unit_no = cn_to_int(mu.group(1)) if mu else None
    item_no = cn_to_int(mi.group(1) or mi.group(2)) if mi else None
    st.review_notes.append(ReviewNote(text=text, ranges=ranges, unit_no=unit_no, item_no=item_no))


def _handle_body_line(st: _State, block: Block, nt: NormText) -> None:
    """body 階段的一個區塊（已確定不是單元標題、不是區塊 C 標題）。"""
    text = nt.text
    m = _CORE_RE.match(text)
    if m:
        if st.unit is not None:
            st.unit.core = nt.orig(m.start(1), m.end(1)).strip()
        return
    if st.unit is None:
        return

    # 細項：自動編號或文字編號
    if block.num_label:
        lm = _LABEL_NUM_RE.match(NormText(block.num_label).text)
        no = cn_to_int(lm.group(1)) if lm else None
        if no is not None:
            _add_item(st, block, nt, no, 0)
            return
    m = _ITEM_NUM_RE.match(text)
    if m:
        _add_item(st, block, nt, int(m.group(1)), m.end())
        return

    # 獨立的學生版編註
    rest, note = _extract_note(block.text.strip())
    if note is not None:
        if st.item is not None:
            st.item.student_note = note if st.item.student_note is None else f"{st.item.student_note}\n{note}"
        if not rest:
            return

    # 細項說明的延續
    if st.item is not None and not _is_heading_style(block) and block.loc.kind == SourceLocKind.PARAGRAPH:
        extra = rest.strip()
        if extra:
            st.item.desc = f"{st.item.desc}\n{extra}" if st.item.desc else extra
            st.item.raw = f"{st.item.raw}\n{block.text.strip()}"


def _process(st: _State, blocks: list[Block]) -> None:
    groups = _group_blocks(blocks)
    gi = 0
    while gi < len(groups):
        group = groups[gi]
        gi += 1
        lines = [(b, NormText(b.text.strip())) for b in group.blocks]

        if st.phase == "head":
            for b, nt in lines:
                _try_course(st, b, nt)

        # 主軸（心智圖）：儲存格／文字方塊，或第一單元前的段落
        if st.phase == "head" or any("對應原課程" in nt.text for _, nt in lines):
            cand = lines
            if len(lines) == 1 and group.loc.kind != SourceLocKind.TABLE_CELL and st.phase == "head":
                cand = lines + _axis_lookahead(groups, gi)
            if _try_axis(st, cand):
                if cand is not lines:  # 段落型主軸：跳過已用掉的「對應原課程」段落
                    used = next(i for i, (_, nt) in enumerate(cand) if i > 0 and "對應原課程" in nt.text)
                    gi += used
                continue

        for b, nt in lines:
            unit = _match_unit(nt)
            if unit is not None and (st.phase != "tail" or unit[2] is not None):
                st.phase = "body"
                st.in_review = False
                _start_unit(st, b, nt, *unit)
                continue
            if st.phase == "head":
                continue
            if _is_tail_heading(b, nt):
                st.phase = "tail"
                st.item = None
                st.in_review = any(k in nt.text for k in _REVIEW_KEYWORDS)
                continue
            if st.phase == "tail":
                if st.in_review:
                    _add_review_note(st, b, nt)
                elif (b.num_label or _ITEM_NUM_RE.match(nt.text)) and find_time_tokens(nt.text):
                    st.warn(
                        ParseWarningCode.LONE_TIME_TOKEN,
                        f"「{nt.original[:30]}」像是細項，但排在對照表／總結之後，沒有納入大綱",
                        b.text.strip(),
                        b.loc,
                    )
                continue
            _handle_body_line(st, b, nt)


def _check_units_and_axes(st: _State) -> None:
    nos = {u.no for u in st.units}
    if nos:
        for n in range(1, max(nos) + 1):
            if n not in nos:
                st.warn(ParseWarningCode.UNIT_MISSING, f"找不到第{_cn_no(n)}單元", "", None)
    by_no = {u.no: u for u in st.units}
    for axis in st.axes:
        unknown = [n for n in axis.unit_nos if n not in by_no]
        if unknown:
            names = "、".join(_cn_no(n) for n in unknown)
            st.warn(ParseWarningCode.AXIS_UNIT_UNKNOWN, f"主軸 {axis.no:02d} 對應的單元{names}不存在", axis.raw, axis.loc)
        unit_union = _union([s for n in axis.unit_nos if n in by_no for s in _unit_spans(by_no[n])])
        axis_union = _union([(r.start_ms, r.end_ms) for r in axis.ranges])
        if axis.ranges and unit_union and axis_union != unit_union:
            exceed = _subtract(axis_union, unit_union)
            detail = "超出對應單元的範圍" if exceed else "只涵蓋對應單元範圍的一部分"
            st.warn(
                ParseWarningCode.AXIS_UNIT_TIME_MISMATCH,
                f"主軸 {axis.no:02d} 的時間和對應單元範圍不一致（{detail}）",
                axis.raw,
                axis.loc,
            )


def _unit_spans(unit: Unit) -> list[tuple[int, int]]:
    """單元的範圍：有單元標題時間用它，否則用細項範圍。"""
    if unit.range is not None:
        return [(unit.range.start_ms, unit.range.end_ms)]
    return [(r.start_ms, r.end_ms) for i in unit.items for r in i.ranges]


# ---------------------------------------------------------------- 公開介面


def parse_outline(path: str | PathLike[str], video_duration_ms: int | None = None) -> OutlineTree:
    """解析課程大綱 docx。

    依 ``iter_blocks()`` 的區塊流跑狀態機：課程名稱／日期 → 心智圖表格（主軸 01–07 與「對應原課程」）
    → 「第N單元：標題（時間）」→「單元核心：」→ 編號細項（含多段時間、自動編號）→
    「［學生版編註：…］」掛到所在或前一個細項 → 區塊 C 標題（核心科儀流程速記、對照表、原稿複查、
    修訂紀錄、課程總結）後停止解析細項；「原稿複查」內的時間存成 review_notes。

    ID：主軸 ``A01``、單元 ``U01``、細項 ``U01-01``。``source.sha1`` 是 docx 檔案的 sha1。
    最後呼叫 ``find_outline_issues`` 填入 ``outline_issues``（``video_duration_ms`` 為 None 時，
    空檔只計算到最後一個範圍的終點）。解析不到的地方記成 ``warnings``，不丟例外；
    檔案打不開或不是 docx 才丟例外。
    """
    p = Path(path)
    blocks = list(iter_blocks(p))
    st = _State(duration_ms=video_duration_ms)
    _process(st, blocks)
    if st.course.title is None:
        st.course.title = st.title_style_fallback
    _check_units_and_axes(st)
    tree = OutlineTree(
        parser_version=PARSER_VERSION,
        source=OutlineSource(path=str(p), sha1=_sha1(p), parsed_at=_now_iso()),
        course=st.course,
        axes=st.axes,
        units=st.units,
        review_notes=st.review_notes,
        warnings=st.warnings,
    )
    tree.outline_issues = find_outline_issues(tree, video_duration_ms)
    return tree


_KIND_ORDER = {OutlineIssueKind.OVERLAP: 0, OutlineIssueKind.GAP: 1, OutlineIssueKind.AXIS_MISMATCH: 2}


def find_outline_issues(tree: OutlineTree, duration_ms: int | None) -> list[OutlineIssue]:
    """計算大綱層級的重疊、空檔與主軸不一致（驗收 2）。

    - overlap：所有細項範圍排序後，屬於不同細項且有交集者（例如第六／七單元 00:19:51–00:19:53）。
    - gap：``[0, duration_ms]`` 扣掉所有細項與單元範圍的聯集，≥ 0.5 秒才列出。
    - axis_mismatch：主軸範圍和其對應單元範圍的聯集對不上。
    ID 依序為 ``O001``、``O002``…（依 span.start_ms 排序）。

    細節：沒有細項的單元以單元範圍參與 overlap 計算；``duration_ms`` 有值時所有範圍先裁到影片長度；
    axis_mismatch 只列出主軸**超出**對應單元範圍聯集的部分（docs/contracts.md 4.1，主軸只涵蓋單元的
    一部分是正常的）；gap 的 refs 是緊鄰空檔前後的單元。
    """

    def clip(a: int, b: int) -> tuple[int, int]:
        if duration_ms is None:
            return a, b
        return min(a, duration_ms), min(b, duration_ms)

    found: list[tuple[int, int, OutlineIssueKind, list[str], str]] = []
    units_by_no = {u.no: u for u in tree.units}

    # overlap
    flat: list[tuple[int, int, str, str]] = []  # start, end, node id, 訊息用名稱
    for u in tree.units:
        if u.items:
            for it in u.items:
                for r in it.ranges:
                    a, b = clip(r.start_ms, r.end_ms)
                    flat.append((a, b, it.id, f"第{_cn_no(u.no)}單元細項 {it.no}"))
        elif u.range is not None:
            a, b = clip(u.range.start_ms, u.range.end_ms)
            flat.append((a, b, u.id, f"第{_cn_no(u.no)}單元"))
    flat.sort(key=lambda x: (x[0], x[1], x[2]))
    for i, (a0, a1, aid, aname) in enumerate(flat):
        for b0, b1, bid, bname in flat[i + 1 :]:
            if b0 >= a1:
                break
            lo, hi = max(a0, b0), min(a1, b1)
            if aid != bid and lo < hi:
                found.append(
                    (lo, hi, OutlineIssueKind.OVERLAP, [aid, bid], f"{aname} 與{bname} 重疊 {_secs(hi - lo)} 秒")
                )

    # gap
    unit_cover: dict[str, list[tuple[int, int]]] = {}
    for u in tree.units:
        spans = [clip(r.start_ms, r.end_ms) for it in u.items for r in it.ranges]
        if u.range is not None:
            spans.append(clip(u.range.start_ms, u.range.end_ms))
        unit_cover[u.id] = spans
    all_spans = [s for spans in unit_cover.values() for s in spans]
    if all_spans or duration_ms:
        end = duration_ms if duration_ms is not None else max(b for _, b in all_spans)
        for g0, g1 in _subtract([(0, end)], all_spans):
            if g1 - g0 < GAP_MIN_MS:
                continue
            prev = [uid for uid, spans in unit_cover.items() if any(b == g0 for _, b in spans)]
            nxt = [uid for uid, spans in unit_cover.items() if any(a == g1 for a, _ in spans)]
            refs = list(dict.fromkeys(prev + nxt))
            if g0 == 0 and g1 < end:
                msg = f"影片開頭到 {format_hms(g1)} 沒有被任何單元或細項涵蓋"
            elif duration_ms is not None and g1 == duration_ms:
                msg = f"{format_hms(g0)} 之後到影片結尾沒有被涵蓋"
            else:
                msg = f"{format_hms(g0)}–{format_hms(g1)} 沒有被任何單元或細項涵蓋"
            found.append((g0, g1, OutlineIssueKind.GAP, refs, msg))

    # axis_mismatch
    for axis in tree.axes:
        unit_union = [s for n in axis.unit_nos if n in units_by_no for s in _unit_spans(units_by_no[n])]
        unit_union = [clip(a, b) for a, b in unit_union]
        axis_spans = [clip(r.start_ms, r.end_ms) for r in axis.ranges]
        names = "、".join(f"第{_cn_no(n)}單元" for n in axis.unit_nos) or "（無）"
        refs = [axis.id] + [units_by_no[n].id for n in axis.unit_nos if n in units_by_no]
        for a, b in _subtract(axis_spans, unit_union):
            found.append(
                (a, b, OutlineIssueKind.AXIS_MISMATCH, refs, f"主軸 {axis.no:02d} 的時間超出對應單元（{names}）的範圍")
            )

    found.sort(key=lambda x: (x[0], x[1], _KIND_ORDER[x[2]], x[3]))
    return [
        OutlineIssue(id=f"O{i:03d}", kind=kind, span=Span(start_ms=a, end_ms=b), refs=refs, message=msg)
        for i, (a, b, kind, refs, msg) in enumerate(found, 1)
    ]
