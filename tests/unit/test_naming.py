"""T13：檔名淨化、預設檔名與重名處理。"""

from __future__ import annotations

import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smartcut.core.models import Axis, OutlineSource, OutlineTree, Unit
from smartcut.core.naming import (
    MAX_NAME_BYTES,
    axis_label,
    cn_number,
    dedupe,
    default_filename,
    sanitize,
    unit_label,
)

UNIT1 = "法師正統法服與東南亞小法發展現況"


def outline(unit_title: str = UNIT1, axis_title: str = "法服與派別規範") -> OutlineTree:
    return OutlineTree(
        parser_version="t",
        source=OutlineSource(path="/x.docx", sha1="0", parsed_at="2026-12-24T00:00:00+08:00"),
        units=[Unit(id="U01", no=1, title=unit_title), Unit(id="U10", no=10, title="傳承與學習建議")],
        axes=[Axis(id="A01", no=1, title=axis_title)],
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # 需求 7.6 的範例與要去掉的符號：｜ ： ／ 括號 引號
        (f"第一單元：{UNIT1}", f"第一單元_{UNIT1}"),
        (f"01_第一單元_{UNIT1}", f"01_第一單元_{UNIT1}"),
        ("小法課程｜學習心智圖大綱", "小法課程_學習心智圖大綱"),
        ("法服／派別", "法服_派別"),
        ("法服（含頭巾）", "法服含頭巾"),
        ("法服(含頭巾)", "法服含頭巾"),
        ("「擲杯」的判讀", "擲杯的判讀"),
        ("『操寶』安全", "操寶安全"),
        ('"quoted" \'name\'', "quoted name"),
        ("“彎引號” ‘單引號’", "彎引號 單引號"),
        ("【重要】《大悲咒》〈節錄〉[1]{2}<3>", "重要大悲咒節錄123"),
        # 其他分隔符號
        ("a:b", "a_b"),
        ("a|b", "a_b"),
        ("a/b", "a_b"),
        ("a\\b", "a_b"),
        ("法器、請示", "法器_請示"),
        ("../../etc/passwd", "etc_passwd"),
        # 保留的字元
        ("2026-12-21小法課程", "2026-12-21小法課程"),
        ("Version 2.0_final-copy", "Version 2.0_final-copy"),
        ("ㄅㄆㄇ 注音", "ㄅㄆㄇ 注音"),
        ("佇這个所在，欲閣講", "佇這个所在欲閣講"),
        ("①②Ⅳ", "①②Ⅳ"),
        ("𠮷野家 𪚥", "𠮷野家 𪚥"),
        ("café", "café"),
        ("cafe\u0301", "café"),  # NFD → NFC
        # 刪除的符號
        ("問題？答案！", "問題答案"),
        ("星*號?與<角>括號", "星號與角括號"),
        ("表情😀符號★☆→", "表情符號"),
        ("法服—傳承～…。，；", "法服傳承"),
        ("tab\tand\nnewline\r\n", "tab and newline"),
        ("全形　空格\u00a0不斷行", "全形 空格 不斷行"),
        ("nul\x00ctrl\x07\u200b零寬", "nulctrl零寬"),
        # 合併與頭尾
        ("a___b", "a_b"),
        ("a   b", "a b"),
        ("甲 ： 乙", "甲_乙"),
        ("甲：／｜乙", "甲_乙"),
        ("  .._前後__..  ", "前後"),
        (".hidden", "hidden"),
        ("file.", "file"),
        ("a..b", "a..b"),
        # 空結果
        ("", "untitled"),
        ("   ", "untitled"),
        ("...", "untitled"),
        ("：｜／", "untitled"),
        ("（）「」😀", "untitled"),
    ],
)
def test_sanitize(raw: str, expected: str) -> None:
    assert sanitize(raw) == expected


def test_sanitize_truncates_without_splitting_characters() -> None:
    assert sanitize("法" * 100) == "法" * 60  # 180 bytes
    out = sanitize("a" + "法" * 100)
    assert out == "a" + "法" * 59 and len(out.encode()) == 178
    assert sanitize("𠮷" * 60) == "𠮷" * 45
    # 截斷點剛好落在分隔符號上時去掉結尾
    assert sanitize("a" * (MAX_NAME_BYTES - 1) + " bcd") == "a" * (MAX_NAME_BYTES - 1)


@given(st.text(max_size=300))
def test_sanitize_properties(raw: str) -> None:
    out = sanitize(raw)
    assert out and len(out.encode("utf-8")) <= MAX_NAME_BYTES
    assert out == sanitize(out)
    assert out == unicodedata.normalize("NFC", out)
    assert out[0] not in "._ " and out[-1] not in "._ "
    assert all(c in "_-. " or unicodedata.category(c)[0] in "LN" for c in out)


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, "零"), (1, "一"), (9, "九"), (10, "十"), (11, "十一"), (20, "二十"), (21, "二十一"), (99, "九十九"), (100, "100")],
)
def test_cn_number(n: int, expected: str) -> None:
    assert cn_number(n) == expected


def test_labels() -> None:
    tree = outline()
    assert unit_label(tree.units[0]) == f"第一單元：{UNIT1}"
    assert unit_label(Unit(id="U02", no=2, title="")) == "第二單元"
    assert axis_label(tree.axes[0]) == "01 法服與派別規範"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("unit:U01", ("單元", f"01_第一單元_{UNIT1}")),
        ("unit:U10", ("單元", "10_第十單元_傳承與學習建議")),
        ("axis:A01", ("主軸", "主軸01_法服與派別規範")),
        ("condensed", ("", "2026-12-21小法課程_精簡版")),
        ("highlights", ("", "2026-12-21小法課程_重點精華")),
        ("unit:U01:student", ("學生版/單元", f"01_第一單元_{UNIT1}_學生版")),
        ("axis:A01:student", ("學生版/主軸", "主軸01_法服與派別規範_學生版")),
        ("condensed:student", ("學生版", "2026-12-21小法課程_精簡版_學生版")),
        ("highlights:student", ("學生版", "2026-12-21小法課程_重點精華_學生版")),
    ],
)
def test_default_filename(key: str, expected: tuple[str, str]) -> None:
    assert default_filename(key, outline(), "2026-12-21小法課程") == expected


@pytest.mark.parametrize(
    ("key", "subdir"),
    [("unit:U01", ""), ("axis:A01", ""), ("condensed", ""), ("unit:U01:student", "學生版"), ("condensed:student", "學生版")],
)
def test_default_filename_without_subdirs(key: str, subdir: str) -> None:
    assert default_filename(key, outline(), "v", use_subdirs=False)[0] == subdir


@pytest.mark.parametrize("key", ["unit:U99", "axis:A99", "unit:", "unit", "bogus", "condensed:x", ""])
def test_default_filename_rejects_unknown_keys(key: str) -> None:
    with pytest.raises(ValueError):
        default_filename(key, outline(), "v")


def test_default_filename_keeps_suffix_when_truncating() -> None:
    long = "長" * 100
    for key, suffix in [
        ("condensed", "_精簡版"),
        ("highlights:student", "_重點精華_學生版"),
        ("unit:U01:student", "_學生版"),
        ("axis:A01:student", "_學生版"),
    ]:
        stem = default_filename(key, outline(long, long), long)[1]
        assert stem.endswith(suffix) and len(stem.encode()) <= MAX_NAME_BYTES, key


@pytest.mark.parametrize(
    ("stems", "expected"),
    [
        ([], []),
        (["a", "b"], ["a", "b"]),
        (["a", "a", "a"], ["a", "a_2", "a_3"]),
        (["a_2", "a", "a"], ["a_2", "a", "a_3"]),
        (["a", "a", "a_2"], ["a", "a_2", "a_2_2"]),
        (["Abc", "abc"], ["Abc", "abc_2"]),  # macOS 不分大小寫
    ],
)
def test_dedupe(stems: list[str], expected: list[str]) -> None:
    assert dedupe(stems) == expected


def test_dedupe_respects_length_limit_and_suffix() -> None:
    stem = default_filename("condensed:student", outline(), "長" * 100)[1]
    out = dedupe([stem, stem, stem])
    assert len(set(out)) == 3
    assert all(len(s.encode()) <= MAX_NAME_BYTES for s in out)
    assert out[1].endswith("_精簡版_學生版_2") and out[2].endswith("_精簡版_學生版_3")
