#!/usr/bin/env python3
"""產生合成的課程大綱 docx（刻意包含各種解析難點），並對照 expected/outline.json 自我檢查。"""
from __future__ import annotations

import argparse
import re
import shutil
import tempfile
import zipfile
from itertools import count
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

import scenario as sc
from common import DEFAULT_CACHE_DIR, check, load_expected, run

FILENAME = "outline.docx"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
AUTHOR = "校稿者"
DATE = "2026-12-22T10:00:00Z"


# ---------------------------------------------------------------- 產生

class Writer:
    def __init__(self, doc):
        self.doc = doc
        self._ids = count(100)

    def _mark(self, tag):
        el = OxmlElement(tag)
        el.set(qn("w:id"), str(next(self._ids)))
        el.set(qn("w:author"), AUTHOR)
        el.set(qn("w:date"), DATE)
        return el

    def fill(self, paragraph, segments, whole=None):
        """寫入文字段落。segments 可含 Ins/Del；whole="ins"|"del" 表示整段（含段落符號）被修訂。"""
        if isinstance(segments, str):
            segments = [segments]
        for seg in segments:
            if whole:
                seg = (sc.Ins if whole == "ins" else sc.Del)(sc.accepted([seg]) or seg.text)
            deleted = isinstance(seg, sc.Del)
            run_el = OxmlElement("w:r")
            text_el = OxmlElement("w:delText" if deleted else "w:t")
            text_el.text = seg if isinstance(seg, str) else seg.text
            text_el.set(qn("xml:space"), "preserve")
            run_el.append(text_el)
            if isinstance(seg, str):
                paragraph._p.append(run_el)
            else:
                wrapper = self._mark("w:del" if deleted else "w:ins")
                wrapper.append(run_el)
                paragraph._p.append(wrapper)
        if whole:
            p_pr = paragraph._p.get_or_add_pPr()
            r_pr = OxmlElement("w:rPr")
            r_pr.append(self._mark(f"w:{whole}"))
            p_pr.append(r_pr)
        return paragraph

    def para(self, segments, style=None, whole=None, container=None, num_id=None):
        p = (container or self.doc).add_paragraph(style=style)
        if num_id is not None:
            num_pr = p._p.get_or_add_pPr().get_or_add_numPr()
            num_pr.get_or_add_ilvl().val = 0
            num_pr.get_or_add_numId().val = num_id
        return self.fill(p, segments, whole)

    def cell(self, cell, paragraphs):
        self.fill(cell.paragraphs[0], paragraphs[0])
        for segments in paragraphs[1:]:
            self.fill(cell.add_paragraph(), segments)

    def new_numbering(self) -> int:
        """建立一組從 1 開始的十進位自動編號，回傳 numId。"""
        numbering = self.doc.part.numbering_part.element
        abstract_id = str(next(self._ids))
        abstract = OxmlElement("w:abstractNum")
        abstract.set(qn("w:abstractNumId"), abstract_id)
        lvl = OxmlElement("w:lvl")
        lvl.set(qn("w:ilvl"), "0")
        for tag, val in (("w:start", "1"), ("w:numFmt", "decimal"), ("w:lvlText", "%1.")):
            el = OxmlElement(tag)
            el.set(qn("w:val"), val)
            lvl.append(el)
        p_pr = OxmlElement("w:pPr")
        ind = OxmlElement("w:ind")
        ind.set(qn("w:left"), "480")
        ind.set(qn("w:hanging"), "360")
        p_pr.append(ind)
        lvl.append(p_pr)
        abstract.append(lvl)
        first_num = numbering.find(qn("w:num"))
        if first_num is None:
            numbering.append(abstract)
        else:
            first_num.addprevious(abstract)
        return numbering.add_num(int(abstract_id)).numId


def item_segments(unit, item):
    """細項段落的內容（不含自動編號）。"""
    open_, close = ("(", ")") if unit.half_paren else ("（", "）")
    times = sc.item_times_raw(item)
    head = [item.title + open_]
    if item.old_range:                        # 時間被修訂過：舊值刪除、新值插入
        head += [sc.Del(sc.format_range(item.old_range, item.sep)), sc.Ins(times)]
    else:
        head.append(times)
    desc = item.desc if isinstance(item.desc, list) else [item.desc]
    segments = head + [close + "："] + desc
    if item.student_note and not item.note_standalone:
        segments.append(f"［學生版編註：{item.student_note}］")
    return segments


def write_item(w, unit, no, item, num_id, container=None, cell_paragraph=None):
    segments = item_segments(unit, item)
    if num_id is None:
        segments = [f"{no}{unit.num_sep}"] + segments
    whole = "ins" if item.inserted else None
    if cell_paragraph is not None:
        w.fill(cell_paragraph, segments, whole)
    else:
        w.para(segments, whole=whole, container=container, num_id=num_id)
    if item.student_note and item.note_standalone:
        w.para(f"［學生版編註：{item.student_note}］", container=container)


def write_unit(w, unit):
    doc = w.doc
    title = unit.title if isinstance(unit.title, list) else [unit.title]
    w.para([f"第{sc.CN_NUM[unit.no]}單元："] + title + [f"（{sc.unit_header_time(unit)}）"],
           style="Heading 2")
    core = unit.core if isinstance(unit.core, list) else [unit.core]
    if unit.core_in_table:
        table = doc.add_table(rows=1, cols=1, style="Table Grid")
        w.fill(table.cell(0, 0).paragraphs[0], ["單元核心："] + core)
    else:
        w.para(["單元核心："] + core)

    num_id = w.new_numbering() if unit.auto_number else None
    if unit.items_in_nested_table:            # 表格裡還有表格
        outer = doc.add_table(rows=1, cols=1, style="Table Grid")
        cell = outer.cell(0, 0)
        w.fill(cell.paragraphs[0], "本單元細項")
        inner = cell.add_table(rows=len(unit.items), cols=1)
        inner.style = "Table Grid"
        for no, item in enumerate(unit.items, 1):
            write_item(w, unit, no, item, num_id, cell_paragraph=inner.cell(no - 1, 0).paragraphs[0])
        return

    for no, item in enumerate(unit.items, 1):
        write_item(w, unit, no, item, num_id)
        ghost = sc.GHOST_ITEM
        if unit.no == ghost["unit_no"] and no == ghost["after_item_no"]:
            text = f"{ghost['title']}（{sc.format_range(ghost['range'])}）：{ghost['desc']}"
            w.para(text, whole="del", num_id=num_id)


def write_mindmap(w):
    table = w.doc.add_table(rows=5, cols=3, style="Table Grid")
    w.fill(table.cell(0, 0).merge(table.cell(0, 2)).paragraphs[0], "課程總覽心智圖｜七個學習主軸")
    w.fill(table.cell(1, 0).merge(table.cell(4, 0)).paragraphs[0], "小法課程")
    slots = [table.cell(r, c) for r in (1, 2, 3) for c in (1, 2)]
    slots.append(table.cell(4, 1).merge(table.cell(4, 2)))
    for axis, cell in zip(sc.AXES, slots):
        title = axis.title if isinstance(axis.title, list) else [axis.title]
        w.cell(cell, [[f"{axis.no:02d}\u3000"] + title, sc.axis_line(axis), f"關鍵：{axis.keywords}"])


def build(path: Path) -> None:
    doc = Document()
    doc.styles["Normal"].element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "新細明體")
    w = Writer(doc)

    w.para(sc.COURSE_TITLE, style="Title")
    w.para(sc.COURSE_DATE_TEXT)
    w.para("課程總覽", style="Heading 1")
    write_mindmap(w)

    w.para("詳細課程大綱", style="Heading 1")
    for unit in sc.UNITS:
        write_unit(w, unit)

    w.para("核心科儀流程速記", style="Heading 1")
    for no, step in enumerate(["淨身淨壇", "上香請神", "安營結界", "問事請示", "謝神送駕"], 1):
        w.para(f"{no}. {step}")

    w.para("對照表", style="Heading 1")
    rows = [("口語／台語", "書面語"), ("跋杯", "擲杯"), ("紅頭仔", "紅頭法師"), ("收兵", "謝營")]
    table = doc.add_table(rows=len(rows), cols=2, style="Table Grid")
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            w.fill(table.cell(r, c).paragraphs[0], text)

    w.para("原稿複查與修訂紀錄", style="Heading 1")
    for no, note in enumerate(sc.REVIEW_NOTES, 1):
        w.para(f"{no}. {note['text']}")

    w.para("課程總結", style="Heading 1")
    w.para("本次課程從法服規範談到科儀流程與傳承，重點在先守禮、再學藝。")

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


# ---------------------------------------------------------------- 自我檢查

def _accepted_text(p) -> str:
    return "".join(t.text or "" for t in p.iterfind(".//w:t", NS)
                   if not any(a.tag == f"{{{W}}}del" for a in t.iterancestors()))


def _parse_raw(raw: str) -> tuple[int, int]:
    """和產生端分開寫的時間解讀，用來確認 raw 與毫秒值一致。"""
    times = re.findall(r"(\d\d)[:：](\d\d)[:：](\d\d)", raw)
    check(len(times) == 2, f"時間片段格式不對：{raw}")
    return tuple((int(h) * 3600 + int(m) * 60 + int(s)) * 1000 for h, m, s in times)


def _spans(covered: bytearray, value: int, min_s: int = 1):
    out, start = [], None
    for i, v in enumerate(covered + bytearray([255])):
        if v == value and start is None:
            start = i
        elif v != value and start is not None:
            if i - start >= min_s:
                out.append({"start_ms": start * 1000, "end_ms": i * 1000})
            start = None
    return out


def _check_intervals(exp) -> None:
    """用逐秒覆蓋的方式重算重疊與空檔（大綱時間都是整秒）。"""
    seconds = exp["duration_ms"] // 1000

    def cover(ranges, into=None):
        into = bytearray(seconds) if into is None else into
        for r in ranges:
            for s in range(r["start_ms"] // 1000, r["end_ms"] // 1000):
                into[s] += 1
        return into

    item_ranges = [r for u in exp["units"] for i in u["items"] for r in i["ranges"]]
    items = cover(item_ranges)
    overlapping = bytearray(1 if v > 1 else 0 for v in items)
    check(_spans(overlapping, 1) == [o["span"] for o in exp["overlaps"]], "重疊清單和大綱內容不符")
    check(_spans(cover([u["range"] for u in exp["units"]], bytearray(items)), 0) == exp["gaps"],
          "空檔清單和大綱內容不符")
    check(_spans(items, 0, 6) == exp["item_level_gaps_over_5s"], "細項層級空檔和大綱內容不符")
    mismatched = [a["no"] for a in exp["axes"]
                  if cover(a["ranges"]).translate(bytes([0] + [1] * 255))
                  != cover([exp["units"][n - 1]["range"] for n in a["unit_nos"]])
                  .translate(bytes([0] + [1] * 255))]
    check(mismatched == exp["axis_mismatch_axis_nos"], "主軸與單元範圍的差異清單不符")


def verify(path: Path, exp: dict) -> None:
    with zipfile.ZipFile(path) as zf:
        root = etree.fromstring(zf.read("word/document.xml"))
        numbering = etree.fromstring(zf.read("word/numbering.xml"))
    paragraphs = root.findall(".//w:p", NS)
    texts = [_accepted_text(p) for p in paragraphs]
    full = "\n".join(texts)

    check(exp["course"]["title"] in texts, "找不到課程名稱")
    check(exp["course"]["date_text"] in texts, "找不到課程日期")

    check(len(exp["axes"]) == 7 and len(exp["units"]) == 10, "主軸或單元數量不對")
    for axis in exp["axes"]:
        check(f"{axis['no']:02d}\u3000{axis['title']}" in texts, f"找不到主軸 {axis['no']}")
        raws = "；".join(r["raw"] for r in axis["ranges"])
        check(any(t.startswith("對應原課程：單元") and t.endswith("｜" + raws) for t in texts),
              f"找不到主軸 {axis['no']} 的時間")
    check("單元一、四、九｜00:00:38--00:01:52；00:13:10--00:15:06；00:25:26--00:31:25" in full,
          "主軸 01 的三段時間和需求範例不符")

    declared_nums = {n.get(f"{{{W}}}numId") for n in numbering.findall("w:num", NS)}
    for unit in exp["units"]:
        header = f"第{sc.CN_NUM[unit['no']]}單元：{unit['title']}（{unit['range']['raw']}）"
        check(header in texts, f"找不到單元標題：{header}")
        check(f"單元核心：{unit['core']}" in texts, f"找不到第 {unit['no']} 單元核心")
        for item in unit["items"]:
            raws = "、".join(r["raw"] for r in item["ranges"])
            hits = [p for p, t in zip(paragraphs, texts) if item["title"] in t and raws in t]
            check(len(hits) == 1, f"第 {unit['no']} 單元第 {item['no']} 項應出現一次：{len(hits)}")
            num_id = hits[0].find("w:pPr/w:numPr/w:numId", NS)
            check((num_id is not None) == item["auto_numbered"], f"{item['title']} 的自動編號狀態不對")
            if num_id is not None:
                check(num_id.get(f"{{{W}}}val") in declared_nums, "numId 沒有對應的編號定義")
            else:
                check(re.match(rf"{item['no']}[.、．]", _accepted_text(hits[0])) is not None,
                      f"{item['title']} 缺少文字編號")
            if item["student_note"]:
                check(f"［學生版編註：{item['student_note']}］" in full, "缺少學生版編註")
        for r in [unit["range"]] + [r for i in unit["items"] for r in i["ranges"]]:
            check(_parse_raw(r["raw"]) == (r["start_ms"], r["end_ms"]), f"raw 與毫秒不符：{r}")
    for note in exp["review_notes"]:
        check(any(note["text"] in t for t in texts), f"找不到複查紀錄：{note['text']}")

    deleted = "".join(t.text for t in root.iterfind(".//w:del//w:delText", NS))
    for text in exp["deleted_by_tracked_changes"]["texts"]:
        check(text in deleted, f"刪除修訂裡應該要有：{text}")
        check(text not in full, f"接受修訂後不該出現：{text}")

    check(root.find(".//w:ins/w:r", NS) is not None, "沒有追蹤修訂的插入")
    check(root.find(".//w:pPr/w:rPr/w:ins", NS) is not None, "沒有整段插入")
    check(root.find(".//w:pPr/w:rPr/w:del", NS) is not None, "沒有整段刪除")
    check(root.find(".//w:gridSpan", NS) is not None, "沒有水平合併儲存格")
    check(root.find(".//w:vMerge", NS) is not None, "沒有垂直合併儲存格")
    check(root.find(".//w:tc/w:tbl", NS) is not None, "沒有巢狀表格")
    check("符" not in full, "大綱不可出現「符」，否則錯字案例「法符」會失效")

    # 確認難點真的存在：python-docx 的 Paragraph.text 會漏掉 w:ins
    naive = "\n".join(p.text for p in Document(str(path)).paragraphs)
    check("與擲杯請示" not in naive, "Paragraph.text 竟然讀得到插入文字，追蹤修訂案例失效")

    _check_intervals(exp)
    _verify_with_libreoffice(path, exp)


def _verify_with_libreoffice(path: Path, exp: dict) -> None:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
        soffice = str(mac) if mac.exists() else None
    if not soffice:
        print("  （沒有 LibreOffice，略過開檔測試）")
        return
    with tempfile.TemporaryDirectory() as tmp:
        run([soffice, f"-env:UserInstallation={Path(tmp, 'profile').as_uri()}", "--headless",
             "--convert-to", "txt:Text (encoded):UTF8", "--outdir", tmp, str(path)], timeout=180)
        out = Path(tmp, path.stem + ".txt")
        check(out.exists(), "LibreOffice 沒有輸出文字檔")
        text = out.read_text(encoding="utf-8-sig")
    for needle in [exp["course"]["title"]] + [u["title"] for u in exp["units"]]:
        check(needle in text, f"LibreOffice 轉出的文字缺少：{needle}")
    print("  LibreOffice 開檔正常")


def make(cache_dir: Path, update_expected: bool = False) -> Path:
    exp = load_expected("outline", sc.expected_outline(), update_expected)
    path = cache_dir / FILENAME
    build(path)
    verify(path, exp)
    print(f"  {path}（自我檢查通過）")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--update-expected", action="store_true")
    args = ap.parse_args()
    make(args.cache_dir, args.update_expected)
