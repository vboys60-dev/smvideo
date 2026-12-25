"""大綱 docx 解析（T10，PLAN 3.3）：合成大綱對照 expected/outline.json，以及各種邊界情況。"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import parse_xml

from smartcut.core.docx_blocks import iter_blocks
from smartcut.core.models import (
    Axis,
    Item,
    OutlineIssueKind,
    OutlineSource,
    OutlineTree,
    SourceLocKind,
    TimeRange,
    Unit,
)
from smartcut.core.models import (
    ParseWarningCode as C,
)
from smartcut.core.outline_parser import PARSER_VERSION, find_outline_issues, parse_outline

REPO = Path(__file__).resolve().parents[2]
GEN_DIR = REPO / "tests" / "fixtures" / "gen"
EXPECTED = json.loads((REPO / "tests" / "fixtures" / "expected" / "outline.json").read_text(encoding="utf-8"))
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NSDECL = f'xmlns:w="{W}"'


# ---------------------------------------------------------------- 合成大綱（T01 產生器）


@pytest.fixture(scope="session")
def outline_docx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """用 T01 的產生器產生 outline.docx（不跑自我檢查與 LibreOffice，約 0.2 秒）。"""
    sys.path.insert(0, str(GEN_DIR))
    try:
        gen = importlib.import_module("make_outline_docx")
        path = tmp_path_factory.mktemp("outline") / "outline.docx"
        gen.build(path)
    finally:
        sys.path.remove(str(GEN_DIR))
    return path


@pytest.fixture(scope="session")
def tree(outline_docx: Path) -> OutlineTree:
    return parse_outline(outline_docx, EXPECTED["duration_ms"])


def _ranges(ranges) -> list[dict]:
    return [{"start_ms": r.start_ms, "end_ms": r.end_ms, "raw": r.raw} for r in ranges]


def test_course(tree: OutlineTree):
    assert tree.course.model_dump() == EXPECTED["course"]
    assert tree.parser_version == PARSER_VERSION


def test_axes_match_expected(tree: OutlineTree):
    got = [
        {"no": a.no, "title": a.title, "unit_nos": a.unit_nos, "ranges": _ranges(a.ranges)} for a in tree.axes
    ]
    assert got == EXPECTED["axes"]
    assert [a.id for a in tree.axes] == [f"A{n:02d}" for n in range(1, 8)]
    assert all(a.loc.kind == SourceLocKind.TABLE_CELL and a.loc.table == 0 for a in tree.axes)
    assert tree.axes[0].raw.endswith("單元一、四、九｜00:00:38--00:01:52；00:13:10--00:15:06；00:25:26--00:31:25")


def test_units_and_items_match_expected(tree: OutlineTree):
    assert len(tree.units) == 10
    for unit, exp in zip(tree.units, EXPECTED["units"], strict=True):
        assert unit.id == f"U{exp['no']:02d}"
        assert (unit.no, unit.title, unit.core) == (exp["no"], exp["title"], exp["core"])
        assert _ranges([unit.range]) == [exp["range"]]
        got_items = [
            {"no": i.no, "title": i.title, "desc": i.desc, "ranges": _ranges(i.ranges), "student_note": i.student_note}
            for i in unit.items
        ]
        exp_items = [{k: e[k] for k in ("no", "title", "desc", "ranges", "student_note")} for e in exp["items"]]
        assert got_items == exp_items, f"第 {unit.no} 單元"
        assert [i.id for i in unit.items] == [f"{unit.id}-{n:02d}" for n in range(1, len(unit.items) + 1)]


def test_multi_span_item(tree: OutlineTree):
    item = tree.units[0].items[0]
    assert [(r.start_ms, r.end_ms) for r in item.ranges] == [(0, 37000), (140000, 182000)]


def test_auto_numbered_and_nested_table_items(tree: OutlineTree):
    for unit, exp in zip(tree.units, EXPECTED["units"]):
        for item, e in zip(unit.items, exp["items"]):
            if e["auto_numbered"]:
                assert item.raw.startswith(f"{e['no']}. "), item.raw  # raw 補上自動編號
    nested = tree.units[9].items
    assert all(i.loc.kind == SourceLocKind.TABLE_CELL for i in nested)  # 巢狀表格
    assert [(i.loc.row, i.loc.col) for i in nested] == [(0, 0), (1, 0)]


def test_tracked_changes(tree: OutlineTree):
    dumped = tree.model_dump_json()
    for text in EXPECTED["deleted_by_tracked_changes"]["texts"]:
        assert text not in dumped
    assert tree.units[2].title.endswith("與擲杯請示")  # w:ins
    assert tree.units[0].core.endswith("傳承現況")
    assert tree.axes[2].title == "法器與請示"
    assert tree.units[6].items[1].title == "淨壇與敕水"  # 整段插入
    assert [i.title for i in tree.units[4].items] == ["請神的步驟", "咒語唸誦的節奏", "起乩時的護持"]  # 整段刪除


def test_section_c_not_parsed_as_items(tree: OutlineTree):
    titles = {i.title for u in tree.units for i in u.items}
    assert not titles & {"淨身淨壇", "上香請神", "安營結界", "問事請示", "謝神送駕"}
    assert len(tree.units[9].items) == 2


def test_review_notes(tree: OutlineTree):
    got = [
        {"text": n.text, "ranges": [{"start_ms": r.start_ms, "end_ms": r.end_ms} for r in n.ranges],
         "unit_no": n.unit_no, "item_no": n.item_no}
        for n in tree.review_notes
    ]  # fmt: skip
    exp = [{k: n[k] for k in ("text", "ranges", "unit_no", "item_no")} for n in EXPECTED["review_notes"]]
    assert got == exp


def test_outline_issues_overlap_and_gaps(tree: OutlineTree):
    overlaps = [o for o in tree.outline_issues if o.kind == OutlineIssueKind.OVERLAP]
    gaps = [o for o in tree.outline_issues if o.kind == OutlineIssueKind.GAP]
    assert [o.span.model_dump() for o in overlaps] == [o["span"] for o in EXPECTED["overlaps"]]
    assert [o.refs for o in overlaps] == [[f"U{u:02d}-{i:02d}" for u, i in o["items"]] for o in EXPECTED["overlaps"]]
    assert overlaps[0].message == "第六單元細項 2 與第七單元細項 1 重疊 2 秒"
    assert [g.span.model_dump() for g in gaps] == EXPECTED["gaps"]
    assert gaps[0].refs == ["U01", "U02"]
    assert gaps[-1].refs == ["U10"]
    assert [o.id for o in tree.outline_issues] == [f"O{n:03d}" for n in range(1, len(tree.outline_issues) + 1)]
    starts = [o.span.start_ms for o in tree.outline_issues]
    assert starts == sorted(starts)


def test_axis_mismatch_semantics(tree: OutlineTree):
    # 主軸 01 只涵蓋第一單元的一部分：依 docs/contracts.md 4.1 不算 axis_mismatch，但記警告
    assert not [o for o in tree.outline_issues if o.kind == OutlineIssueKind.AXIS_MISMATCH]
    mismatch = [w for w in tree.warnings if w.code == C.AXIS_UNIT_TIME_MISMATCH]
    assert [int(w.raw[:2]) for w in mismatch] == EXPECTED["axis_mismatch_axis_nos"]


def test_no_unexpected_warnings(tree: OutlineTree):
    assert {w.code for w in tree.warnings} == {C.AXIS_UNIT_TIME_MISMATCH}


def test_without_duration_gaps_stop_at_last_range(outline_docx: Path):
    t = parse_outline(outline_docx)
    gaps = [o.span.model_dump() for o in t.outline_issues if o.kind == OutlineIssueKind.GAP]
    assert gaps == EXPECTED["gaps"][:-1]


def test_tree_round_trip_and_source(tree: OutlineTree, outline_docx: Path):
    import hashlib

    assert OutlineTree.model_validate_json(tree.model_dump_json()) == tree
    assert tree.source.sha1 == hashlib.sha1(outline_docx.read_bytes()).hexdigest()
    assert tree.source.path == str(outline_docx)


def test_block_index_is_stream_serial(outline_docx: Path):
    blocks = list(iter_blocks(outline_docx))
    assert [b.loc.block_index for b in blocks] == list(range(len(blocks)))
    texts = [b.text for b in blocks]
    assert "第三單元：法器認識與擲杯請示（00:09:05 – 00:12:30）" in texts  # Paragraph.text 會漏掉 w:ins
    assert not any("舊版請神注意事項" in t for t in texts)
    # 合併儲存格只出現一次
    assert texts.count("小法課程") == 1
    assert texts.count("課程總覽心智圖｜七個學習主軸") == 1


def test_block_num_labels(outline_docx: Path):
    labels = [(b.num_label, b.text[:4]) for b in iter_blocks(outline_docx) if b.num_label]
    assert labels[:3] == [("1.", "請神的步"), ("2.", "咒語唸誦"), ("3.", "起乩時的")]  # 刪除的段落不計數
    assert [lab for lab, _ in labels[3:5]] == ["1.", "2."]  # 每個單元重新計數


def test_not_a_docx_raises(tmp_path: Path):
    bad = tmp_path / "bad.docx"
    bad.write_text("not a docx", encoding="utf-8")
    with pytest.raises(PackageNotFoundError):
        parse_outline(bad)
    with pytest.raises(PackageNotFoundError):
        parse_outline(tmp_path / "missing.docx")


# ---------------------------------------------------------------- 自製小文件：邊界情況


def _add_raw_paragraph(doc, inner_xml: str) -> None:
    doc.element.body.append(parse_xml(f"<w:p {NSDECL}>{inner_xml}</w:p>"))
    body = doc.element.body
    sect = body.find(f"{{{W}}}sectPr")
    if sect is not None:
        body.remove(sect)
        body.append(sect)


def _textbox_run(paragraphs: list[str]) -> str:
    ps = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in paragraphs)
    return (
        '<w:r><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        f'<mc:Choice Requires="wps"><w:drawing><w:txbxContent>{ps}</w:txbxContent></w:drawing></mc:Choice>'
        f"<mc:Fallback><w:pict><w:txbxContent>{ps}</w:txbxContent></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r>"
    )


def test_textbox_mindmap_and_edge_cases(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("測試課程｜心智圖大綱")
    doc.add_paragraph("2025/3/7 上課")
    _add_raw_paragraph(doc, _textbox_run(["01 第一主軸", "對應原課程：單元一、二｜00:00:00--00:02:00"]))
    _add_raw_paragraph(doc, _textbox_run(["02 第二主軸", "對應原課程：單元三、九｜00:03:00--00:04:30"]))
    doc.add_paragraph("第1單元：甲（00:00:00--00:01:00）")
    doc.add_paragraph("1. 有時間的細項（00:00:00--00:00:30）：說明一")
    doc.add_paragraph("第二行說明")
    doc.add_paragraph("2. 沒有時間的細項：說明二")
    doc.add_paragraph("［學生版編註：獨立編註］")
    doc.add_paragraph("3. 時間倒置（00:00:50--00:00:40）")
    doc.add_paragraph("第二單元 乙（00:01:00--00:02:00）")  # 沒有冒號但有時間
    doc.add_paragraph("1) 半形括號編號 00:01:00-00:01:30 說明")  # 沒有括號的時間
    doc.add_paragraph("第二單元：乙重複（00:01:30--00:02:00）")
    doc.add_paragraph("2、併入的細項（00:01:30--00:02:00）")
    doc.add_paragraph("第四單元：丁（00:03:00--00:04:00）")
    doc.add_paragraph("第四單元結束後再談。")  # 句子裡提到單元，不是標題
    doc.add_paragraph("課程總結")
    doc.add_paragraph("1. 不是細項（00:03:10--00:03:20）")
    path = tmp_path / "edge.docx"
    doc.save(path)

    t = parse_outline(path, video_duration_ms=230_000)
    assert t.course.title == "測試課程｜心智圖大綱"
    assert t.course.date_iso == "2025-03-07"
    assert [(a.no, a.title, a.unit_nos) for a in t.axes] == [(1, "第一主軸", [1, 2]), (2, "第二主軸", [3, 9])]
    assert all(a.loc.kind == SourceLocKind.TEXTBOX for a in t.axes)
    assert [u.no for u in t.units] == [1, 2, 4]

    u1 = t.units[0]
    assert [i.title for i in u1.items] == ["有時間的細項", "沒有時間的細項", "時間倒置"]
    assert u1.items[0].desc == "說明一\n第二行說明"
    assert u1.items[1].ranges == [] and u1.items[1].desc == "說明二"
    assert u1.items[1].student_note == "獨立編註"
    u2 = t.units[1]
    assert u2.title == "乙"
    assert [(i.no, i.title, i.desc) for i in u2.items] == [(1, "半形括號編號", "說明"), (2, "併入的細項", "")]
    assert u2.items[0].ranges[0].raw == "00:01:00-00:01:30"
    assert t.units[2].items == []  # 區塊 C 之後不解析細項

    codes = [w.code for w in t.warnings]
    for code in (C.ITEM_NO_TIME, C.RANGE_INVERTED, C.UNIT_DUPLICATE, C.UNIT_MISSING, C.AXIS_UNIT_UNKNOWN,
                 C.RANGE_OUT_OF_VIDEO):  # fmt: skip
        assert code in codes, code
    missing = [w for w in t.warnings if w.code == C.UNIT_MISSING]
    assert [w.message for w in missing] == ["找不到第三單元"]
    no_time = [w for w in t.warnings if w.code == C.ITEM_NO_TIME]
    assert {w.loc.block_index for w in no_time} == {u1.items[1].loc.block_index, u1.items[2].loc.block_index}

    kinds = {(o.kind, o.span.start_ms, o.span.end_ms) for o in t.outline_issues}
    assert (OutlineIssueKind.GAP, 120_000, 180_000) in kinds
    assert not [k for k in kinds if k[0] == OutlineIssueKind.GAP and k[2] > 180_000]  # 單元四超出影片，先裁切
    # 主軸 02：單元三不存在、單元九不存在 → 全部超出
    axis_issues = [o for o in t.outline_issues if o.kind == OutlineIssueKind.AXIS_MISMATCH]
    assert [(o.span.start_ms, o.span.end_ms, o.refs) for o in axis_issues] == [(180_000, 230_000, ["A02"])]


def test_table_cells_merged_and_paragraph_mindmap(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("課程｜大綱")
    doc.add_paragraph("01 段落主軸")
    doc.add_paragraph("對應原課程：單元一至二｜00:00:00--00:01:30")
    table = doc.add_table(rows=2, cols=2)
    merged = table.cell(0, 0).merge(table.cell(1, 0))
    merged.paragraphs[0].add_run("02 合併格主軸")
    merged.add_paragraph("對應原課程：第一單元｜00:00:10--00:00:20")
    table.cell(0, 1).paragraphs[0].add_run("右上")
    table.cell(1, 1).paragraphs[0].add_run("右下")
    doc.add_paragraph("第一單元：甲（0:00--1:00）")
    doc.add_paragraph("第二單元：乙（1:00--1:30）")
    path = tmp_path / "cells.docx"
    doc.save(path)

    blocks = list(iter_blocks(path))
    cells = [(b.text, b.loc.row, b.loc.col) for b in blocks if b.loc.kind == SourceLocKind.TABLE_CELL]
    assert cells == [("02 合併格主軸", 0, 0), ("對應原課程：第一單元｜00:00:10--00:00:20", 0, 0), ("右上", 0, 1),
                     ("右下", 1, 1)]  # fmt: skip

    t = parse_outline(path)
    assert [(a.no, a.unit_nos, len(a.ranges)) for a in t.axes] == [(1, [1, 2], 1), (2, [1], 1)]
    assert t.axes[0].loc.kind == SourceLocKind.PARAGRAPH
    assert t.units[0].range.raw == "0:00--1:00"
    # 主軸 01 = 單元一、二的聯集 → 不警告；主軸 02 只涵蓋一部分 → 只有警告
    assert [w.raw[:2] for w in t.warnings if w.code == C.AXIS_UNIT_TIME_MISMATCH] == ["02"]
    assert not [o for o in t.outline_issues if o.kind == OutlineIssueKind.AXIS_MISMATCH]


def test_auto_numbering_from_word_numbering(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("第一單元：甲（00:00:00--00:01:00）")
    for title in ["自動一（00:00:00--00:00:20）：說明", "自動二（00:00:20--00:00:40）"]:
        doc.add_paragraph(title, style="List Number")  # 編號來自樣式的 numPr
    path = tmp_path / "num.docx"
    doc.save(path)
    labels = [b.num_label for b in iter_blocks(path)]
    assert labels == [None, "1.", "2."]
    t = parse_outline(path)
    assert [(i.id, i.title, i.desc) for i in t.units[0].items] == [("U01-01", "自動一", "說明"), ("U01-02", "自動二", "")]


# ---------------------------------------------------------------- find_outline_issues 直接測試


def _tree(units: list[Unit], axes: list[Axis] | None = None) -> OutlineTree:
    return OutlineTree(
        parser_version="t", source=OutlineSource(path="x", sha1="0", parsed_at="2026-01-01T00:00:00+08:00"),
        units=units, axes=axes or [],
    )  # fmt: skip


def _tr(a: int, b: int) -> TimeRange:
    return TimeRange(start_ms=a, end_ms=b)


def _unit(no: int, rng: tuple[int, int] | None, items: list[list[tuple[int, int]]]) -> Unit:
    return Unit(
        id=f"U{no:02d}", no=no, title=f"單元{no}", range=_tr(*rng) if rng else None,
        items=[Item(id=f"U{no:02d}-{k:02d}", no=k, title=f"細項{k}", ranges=[_tr(*r) for r in rs])
               for k, rs in enumerate(items, 1)],
    )  # fmt: skip


def test_issues_overlap_rules():
    t = _tree([
        _unit(1, (0, 10_000), [[(0, 6000), (5000, 7000)], [(5500, 10_000)]]),  # 同一細項內的兩段重疊不算
        _unit(2, (10_000, 20_000), []),  # 沒有細項：用單元範圍
        _unit(3, (19_000, 30_000), [[(19_000, 30_000)]]),
    ])  # fmt: skip
    issues = find_outline_issues(t, 30_000)
    got = [(o.kind, o.span.start_ms, o.span.end_ms, o.refs) for o in issues]
    assert got == [
        (OutlineIssueKind.OVERLAP, 5500, 6000, ["U01-01", "U01-02"]),
        (OutlineIssueKind.OVERLAP, 5500, 7000, ["U01-01", "U01-02"]),
        (OutlineIssueKind.OVERLAP, 19_000, 20_000, ["U02", "U03-01"]),
    ]


def test_issues_gap_threshold_and_clip():
    t = _tree([_unit(1, (1000, 5000), []), _unit(2, (5499, 9000), []), _unit(3, (9500, 40_000), [])])
    issues = find_outline_issues(t, 20_000)
    gaps = [(o.span.start_ms, o.span.end_ms, o.refs) for o in issues if o.kind == OutlineIssueKind.GAP]
    # 0–1000 是開頭空檔；5000–5499 不到 0.5 秒不列；9000–9500 剛好 0.5 秒要列；超出影片的範圍先裁切
    assert gaps == [(0, 1000, ["U01"]), (9000, 9500, ["U02", "U03"])]
    assert issues[0].message.startswith("影片開頭到 00:00:01")


def test_issues_axis_mismatch_only_for_exceeding_part():
    units = [_unit(1, (0, 60_000), []), _unit(2, None, [[(60_000, 90_000)]])]  # 單元二沒有標題時間：用細項
    axes = [
        Axis(id="A01", no=1, title="部分", unit_nos=[1], ranges=[_tr(10_000, 20_000)]),
        Axis(id="A02", no=2, title="超出", unit_nos=[1, 2], ranges=[_tr(50_000, 100_000)]),
    ]
    issues = find_outline_issues(_tree(units, axes), 120_000)
    mism = [(o.span.start_ms, o.span.end_ms, o.refs) for o in issues if o.kind == OutlineIssueKind.AXIS_MISMATCH]
    assert mism == [(90_000, 100_000, ["A02", "U01", "U02"])]


def test_issues_empty_tree():
    assert find_outline_issues(_tree([]), None) == []
    issues = find_outline_issues(_tree([]), 10_000)
    assert [(o.kind, o.span.start_ms, o.span.end_ms) for o in issues] == [(OutlineIssueKind.GAP, 0, 10_000)]


def test_paragraph_axis_with_bullets_before_mapping(tmp_path: Path):
    """主軸標題與「對應原課程」之間夾重點條列（真實大綱的版型）。"""
    doc = Document()
    for text in (
        "示範課程大綱",
        "01  第一個主軸",
        "• 重點甲",
        "• 重點乙",
        "• 重點丙",
        "對應原課程：單元一｜00:00:00–00:02:00",
        "02  第二個主軸",
        "• 只有條列，沒有對應單元",
        "03  第三個主軸",
        "• 重點丁",
        "對應原課程：單元二｜00:02:00–00:04:00",
        "第一單元：甲（00:00:00 – 00:02:00）",
        "1. 細項甲（00:00:00–00:02:00）：內容",
        "第二單元：乙（00:02:00 – 00:04:00）",
        "1. 細項乙（00:02:00–00:04:00）：內容",
    ):
        doc.add_paragraph(text)
    path = tmp_path / "axes.docx"
    doc.save(path)

    tree = parse_outline(path, 240_000)

    assert [(a.no, a.title, a.unit_nos) for a in tree.axes] == [(1, "第一個主軸", [1]), (3, "第三個主軸", [2])]
    assert [len(u.items) for u in tree.units] == [1, 1]


def test_plain_sentence_with_tail_keyword_does_not_end_the_outline(tmp_path: Path):
    doc = Document()
    for line in (
        "第一單元：手印（00:00:00--00:01:00）",
        "1. 甲（00:00:00--00:00:20）：說明",
        "詳見後方手印對照表",
        "2. 乙（00:00:20--00:00:40）",
        "對照表",
        "3. 丙（00:00:40--00:01:00）",
    ):
        doc.add_paragraph(line)
    path = tmp_path / "o.docx"
    doc.save(str(path))
    outline = parse_outline(path, 60_000)
    assert [i.title for i in outline.units[0].items] == ["甲", "乙"]
    assert any("沒有納入大綱" in w.message and "丙" in w.raw for w in outline.warnings)
