"""依文件順序走訪 docx，產出文字區塊流（T10 擁有，PLAN 3.3）。

直接走 XML，不用 python-docx 的 ``Paragraph.text``／``table.cell()``：

- ``Paragraph.text`` 會漏掉追蹤修訂插入（``w:ins``）的文字；這裡自己收集 ``w:t``，
  排除 ``w:del``／``w:moveFrom`` 底下的內容（等同「接受所有修訂」）。整段被刪除（段落符號也被刪、
  接受後沒有文字）的段落視為不存在，也不計入自動編號。
- ``table.cell()`` 對合併儲存格會重複回傳同一格；這裡逐一走訪 ``w:tc``，每個 ``w:tc`` 只會出現一次
  （等同以 ``cell._tc`` 去重），垂直合併的延續格（``w:vMerge`` 非 restart）略過。
  ``loc.col`` 是格線欄位（計入 ``w:gridBefore`` 與 ``w:gridSpan``）。
- 文字方塊（``w:txbxContent``）的段落緊接在其所在段落之後產出，``loc.kind="textbox"``；
  ``mc:AlternateContent`` 只取 ``mc:Choice``，避免 Fallback 重複。
- ``loc.table`` 是整份文件的表格流水號（依文件順序、含巢狀表格，從 0 起）；巢狀表格的 row／col
  指最內層的表格。
- 只有空白的段落不產出 Block（但自動編號仍會計數，和 Word 顯示一致）。

自動編號的假設：計數器以 ``numId`` 為單位（不同 numId 即使共用同一個 abstractNum 也各自從頭計數），
支援 ``w:lvlOverride/w:startOverride``、樣式帶的 ``w:numPr``、多層 ``%1.%2.`` 標籤。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from os import PathLike

from docx import Document

from smartcut.core.models import SourceLoc, SourceLocKind

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


W_P, W_TBL, W_TR, W_TC, W_SDT, W_SDT_CONTENT = map(_w, ("p", "tbl", "tr", "tc", "sdt", "sdtContent"))
W_T, W_TAB, W_BR, W_CR, W_NBH, W_DEL, W_INS = map(_w, ("t", "tab", "br", "cr", "noBreakHyphen", "del", "ins"))
W_MOVE_FROM, W_MOVE_TO, W_TXBX, W_PPR, W_RPR = map(_w, ("moveFrom", "moveTo", "txbxContent", "pPr", "rPr"))
W_CUSTOM_XML, W_SMART_TAG = _w("customXml"), _w("smartTag")
W_VAL = _w("val")
MC_FALLBACK = f"{{{MC_NS}}}Fallback"

# 這些子樹不含要讀的正文（屬性、刪除文字、域代碼等），收集文字時整棵略過。
_SKIP_TEXT = {W_DEL, W_MOVE_FROM, W_TXBX, MC_FALLBACK, W_PPR, W_RPR, _w("delText"), _w("instrText"),
              _w("delInstrText"), _w("tblPr"), _w("tcPr"), _w("trPr"), _w("sectPr"), _w("footnoteReference"),
              _w("endnoteReference"), _w("commentReference")}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Block:
    """docx 中的一個文字單位（段落或儲存格內的段落）。

    - ``text``：自行擷取的文字（收集 ``w:t``、排除 ``w:del``，等同「接受所有修訂」）。
    - ``loc``：來源位置；``loc.block_index`` 等於這個 Block 在串流中的流水號。
    - ``style``：段落樣式名稱（例如 ``Heading 2``），沒有時為 None。
    - ``num_label``：Word 自動編號補出的標籤（例如 ``"1."``），沒有自動編號時為 None。
    """

    text: str
    loc: SourceLoc
    style: str | None = None
    num_label: str | None = None


# ---------------------------------------------------------------- 文字擷取


def paragraph_text(p) -> str:
    """段落「接受所有修訂」後的文字（不含文字方塊內容）。"""
    out: list[str] = []
    _collect(p, out)
    return "".join(out)


def _collect(el, out: list[str]) -> None:
    for child in el:
        tag = child.tag
        if not isinstance(tag, str) or tag in _SKIP_TEXT:
            continue
        if tag == W_T:
            out.append(child.text or "")
        elif tag == W_TAB:
            out.append("\t")
        elif tag in (W_BR, W_CR):
            out.append("\n")
        elif tag == W_NBH:
            out.append("-")
        else:
            _collect(child, out)


def _iter_textboxes(el) -> Iterator:
    """el 底下最外層的 ``w:txbxContent``（略過 mc:Fallback 與被刪除的內容）。"""
    for child in el:
        tag = child.tag
        if not isinstance(tag, str) or tag in (MC_FALLBACK, W_DEL, W_MOVE_FROM):
            continue
        if tag == W_TXBX:
            yield child
        else:
            yield from _iter_textboxes(child)


def _paragraph_mark_deleted(p) -> bool:
    ppr = p.find(W_PPR)
    if ppr is None:
        return False
    rpr = ppr.find(W_RPR)
    return rpr is not None and (rpr.find(W_DEL) is not None or rpr.find(W_MOVE_FROM) is not None)


# ---------------------------------------------------------------- 樣式與編號


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_ROMAN = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
          (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]  # fmt: skip
_CN = "〇一二三四五六七八九"
_TIANGAN = "甲乙丙丁戊己庚辛壬癸"


def _cn(n: int) -> str:
    if n < 10:
        return _CN[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return ("" if tens == 1 else _CN[tens]) + "十" + (_CN[ones] if ones else "")
    return str(n)


def _format_number(n: int, fmt: str) -> str:
    if fmt in ("decimalZero",):
        return f"{n:02d}"
    if fmt in ("upperLetter", "lowerLetter"):
        s = chr(ord("A") + (n - 1) % 26) * ((n - 1) // 26 + 1) if n > 0 else str(n)
        return s if fmt == "upperLetter" else s.lower()
    if fmt in ("upperRoman", "lowerRoman") and n > 0:
        s, rest = "", n
        for v, sym in _ROMAN:
            while rest >= v:
                s, rest = s + sym, rest - v
        return s if fmt == "upperRoman" else s.lower()
    if fmt in ("chineseCounting", "chineseCountingThousand", "taiwaneseCounting", "taiwaneseCountingThousand",
               "chineseLegalSimplified", "ideographLegalTraditional"):  # fmt: skip
        return _cn(n)
    if fmt in ("ideographTraditional",) and 1 <= n <= 10:
        return _TIANGAN[n - 1]
    if fmt in ("decimalFullWidth", "decimalFullWidth2"):
        return "".join(chr(ord(c) + 0xFEE0) for c in str(n))
    if fmt in ("decimalEnclosedCircle", "decimalEnclosedCircleChinese") and 1 <= n <= 20:
        return chr(0x2460 + n - 1)
    if fmt == "none":
        return ""
    return str(n)


@dataclass(slots=True)
class _Level:
    start: int = 1
    fmt: str = "decimal"
    text: str | None = None


class _Numbering:
    """讀 numbering.xml 與 styles.xml，依段落順序計數並產生編號標籤。"""

    def __init__(self, doc) -> None:
        self.style_names: dict[str, str] = {}
        self._style_numpr: dict[str, tuple[str | None, int | None]] = {}
        self._style_based: dict[str, str] = {}
        self._abstract: dict[str, dict[int, _Level]] = {}
        self._abstract_link: dict[str, str] = {}
        self._num: dict[str, tuple[str, dict[int, int]]] = {}
        self._counters: dict[str, list[int | None]] = {}
        self._load_styles(doc)
        self._load_numbering(doc)

    def _load_styles(self, doc) -> None:
        try:
            root = doc.styles.element
        except (AttributeError, KeyError, NotImplementedError):  # pragma: no cover - 沒有樣式部件
            return
        for st in root.iter(_w("style")):
            sid = st.get(_w("styleId"))
            if not sid:
                continue
            name = st.find(_w("name"))
            self.style_names[sid] = name.get(W_VAL) if name is not None else sid
            based = st.find(_w("basedOn"))
            if based is not None and based.get(W_VAL):
                self._style_based[sid] = based.get(W_VAL)
            numpr = st.find(f"{W_PPR}/{_w('numPr')}")
            if numpr is not None:
                num_id = numpr.find(_w("numId"))
                ilvl = numpr.find(_w("ilvl"))
                self._style_numpr[sid] = (
                    num_id.get(W_VAL) if num_id is not None else None,
                    _int(ilvl.get(W_VAL)) if ilvl is not None else None,
                )

    def _load_numbering(self, doc) -> None:
        try:
            root = doc.part.numbering_part.element
        except (AttributeError, KeyError, NotImplementedError):  # 沒有 numbering.xml
            return
        for ab in root.iter(_w("abstractNum")):
            aid = ab.get(_w("abstractNumId"))
            levels: dict[int, _Level] = {}
            for lvl in ab.findall(_w("lvl")):
                levels[_int(lvl.get(_w("ilvl")))] = self._level(lvl)
            self._abstract[aid] = levels
            link = ab.find(_w("numStyleLink"))
            if link is not None and link.get(W_VAL):
                self._abstract_link[aid] = link.get(W_VAL)
        for num in root.iter(_w("num")):
            nid = num.get(_w("numId"))
            aref = num.find(_w("abstractNumId"))
            overrides: dict[int, int] = {}
            for ov in num.findall(_w("lvlOverride")):
                so = ov.find(_w("startOverride"))
                if so is not None:
                    overrides[_int(ov.get(_w("ilvl")))] = _int(so.get(W_VAL), 1)
            if aref is not None:
                self._num[nid] = (aref.get(W_VAL), overrides)

    @staticmethod
    def _level(lvl) -> _Level:
        out = _Level()
        start = lvl.find(_w("start"))
        if start is not None:
            out.start = _int(start.get(W_VAL), 1)
        fmt = lvl.find(_w("numFmt"))
        if fmt is not None and fmt.get(W_VAL):
            out.fmt = fmt.get(W_VAL)
        text = lvl.find(_w("lvlText"))
        if text is not None:
            out.text = text.get(W_VAL)
        return out

    def style_name(self, p) -> str | None:
        sid = self._style_id(p)
        if sid is None:
            return None
        return self.style_names.get(sid, sid)

    @staticmethod
    def _style_id(p) -> str | None:
        ps = p.find(f"{W_PPR}/{_w('pStyle')}")
        return ps.get(W_VAL) if ps is not None else None

    def _resolve_numpr(self, p) -> tuple[str | None, int]:
        num_id: str | None = None
        ilvl: int | None = None
        numpr = p.find(f"{W_PPR}/{_w('numPr')}")
        if numpr is not None:
            n = numpr.find(_w("numId"))
            lv = numpr.find(_w("ilvl"))
            num_id = n.get(W_VAL) if n is not None else None
            ilvl = _int(lv.get(W_VAL)) if lv is not None else None
        sid = self._style_id(p)
        seen: set[str] = set()
        while (num_id is None or ilvl is None) and sid and sid not in seen:
            seen.add(sid)
            s_num, s_lvl = self._style_numpr.get(sid, (None, None))
            num_id = num_id if num_id is not None else s_num
            ilvl = ilvl if ilvl is not None else s_lvl
            sid = self._style_based.get(sid)
        return num_id, ilvl or 0

    def _levels_for(self, num_id: str) -> tuple[dict[int, _Level], dict[int, int]] | None:
        entry = self._num.get(num_id)
        if entry is None:
            return None
        aid, overrides = entry
        levels = self._abstract.get(aid)
        link = self._abstract_link.get(aid)
        if (not levels) and link:  # numStyleLink：轉到樣式指定的編號
            s_num, _ = self._style_numpr.get(link, (None, None))
            if s_num and s_num != num_id and s_num in self._num:
                levels = self._abstract.get(self._num[s_num][0])
        if not levels:
            return None
        return levels, overrides

    def label(self, p) -> str | None:
        """計數並回傳這個段落的編號標籤；沒有自動編號時回傳 None。"""
        num_id, ilvl = self._resolve_numpr(p)
        if not num_id or num_id == "0":
            return None
        found = self._levels_for(num_id)
        if found is None:
            return None
        levels, overrides = found
        ilvl = max(0, min(ilvl, 8))
        counters = self._counters.setdefault(num_id, [None] * 9)

        def start_of(k: int) -> int:
            if k in overrides:
                return overrides[k]
            return levels[k].start if k in levels else 1

        counters[ilvl] = start_of(ilvl) if counters[ilvl] is None else counters[ilvl] + 1
        for k in range(ilvl + 1, 9):
            counters[k] = None
        lvl = levels.get(ilvl, _Level())
        if lvl.fmt == "bullet":
            return lvl.text or None
        template = lvl.text if lvl.text is not None else f"%{ilvl + 1}."
        label = template
        for k in range(9):
            key = f"%{k + 1}"
            if key in label:
                value = counters[k] if counters[k] is not None else start_of(k)
                fmt = levels[k].fmt if k in levels else "decimal"
                label = label.replace(key, _format_number(value, fmt))
        return label.strip() or None


# ---------------------------------------------------------------- 走訪


@dataclass(frozen=True, slots=True)
class _Ctx:
    kind: SourceLocKind
    table: int | None = None
    row: int | None = None
    col: int | None = None


class _Walker:
    def __init__(self, doc) -> None:
        self.numbering = _Numbering(doc)
        self.index = 0
        self.table_count = 0

    def container(self, el, ctx: _Ctx) -> Iterator[Block]:
        for child in el:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag == W_P:
                yield from self.paragraph(child, ctx)
            elif tag == W_TBL:
                yield from self.table(child, ctx)
            elif tag == W_SDT:
                content = child.find(W_SDT_CONTENT)
                if content is not None:
                    yield from self.container(content, ctx)
            elif tag in (W_CUSTOM_XML, W_SMART_TAG, W_INS, W_MOVE_TO):
                yield from self.container(child, ctx)

    def paragraph(self, p, ctx: _Ctx) -> Iterator[Block]:
        text = paragraph_text(p)
        if _paragraph_mark_deleted(p) and not text.strip():
            return  # 整段被刪除：接受修訂後不存在
        num_label = self.numbering.label(p)
        if text.strip():
            loc = SourceLoc(kind=ctx.kind, block_index=self.index, table=ctx.table, row=ctx.row, col=ctx.col)
            self.index += 1
            yield Block(text=text, loc=loc, style=self.numbering.style_name(p), num_label=num_label)
        for box in _iter_textboxes(p):
            yield from self.container(box, _Ctx(SourceLocKind.TEXTBOX))

    def table(self, tbl, ctx: _Ctx) -> Iterator[Block]:
        t_idx = self.table_count
        self.table_count += 1
        cell_kind = SourceLocKind.TEXTBOX if ctx.kind == SourceLocKind.TEXTBOX else SourceLocKind.TABLE_CELL
        for r, tr in enumerate(_iter_rows(tbl)):
            trpr = tr.find(_w("trPr"))
            if trpr is not None and trpr.find(W_DEL) is not None:
                continue  # 整列被刪除
            col = 0
            if trpr is not None:
                gb = trpr.find(_w("gridBefore"))
                if gb is not None:
                    col = _int(gb.get(W_VAL))
            for tc in _iter_cells(tr):
                tcpr = tc.find(_w("tcPr"))
                span = 1
                continuation = False
                if tcpr is not None:
                    gs = tcpr.find(_w("gridSpan"))
                    if gs is not None:
                        span = max(1, _int(gs.get(W_VAL), 1))
                    vm = tcpr.find(_w("vMerge"))
                    if vm is not None and vm.get(W_VAL) != "restart":
                        continuation = True
                    hm = tcpr.find(_w("hMerge"))
                    if hm is not None and hm.get(W_VAL) != "restart":
                        continuation = True
                if not continuation:
                    yield from self.container(tc, _Ctx(cell_kind, t_idx, r, col))
                col += span


def _iter_rows(tbl) -> Iterator:
    for child in tbl:
        if child.tag == W_TR:
            yield child
        elif child.tag in (W_SDT, W_CUSTOM_XML):
            inner = child.find(W_SDT_CONTENT) if child.tag == W_SDT else child
            if inner is not None:
                yield from _iter_rows(inner)


def _iter_cells(tr) -> Iterator:
    for child in tr:
        if child.tag == W_TC:
            yield child
        elif child.tag in (W_SDT, W_CUSTOM_XML):
            inner = child.find(W_SDT_CONTENT) if child.tag == W_SDT else child
            if inner is not None:
                yield from _iter_cells(inner)


def iter_blocks(path: str | PathLike[str]) -> Iterator[Block]:
    """依文件順序產出 Block。

    - ``document.element.body`` 的 ``w:p``、``w:tbl`` 都要處理；表格遞迴到儲存格內的段落與巢狀表格，
      合併儲存格用 ``cell._tc`` 去重。
    - 不用 ``Paragraph.text``（會漏掉 ``w:ins``），改用 xpath 收集 ``w:t``，排除 ``w:del`` 底下的內容。
    - 讀 ``w:numPr``（numId／ilvl）自己計數，補上 ``num_label``。
    - 另外掃描 ``.//w:txbxContent//w:p``（文字方塊，``loc.kind="textbox"``）。

    檔案打不開或不是 docx 時，在第一次取值前就丟出例外（python-docx 的例外）。
    """
    doc = Document(str(path))
    walker = _Walker(doc)
    return walker.container(doc.element.body, _Ctx(SourceLocKind.PARAGRAPH))
