"""大綱時間寬鬆解析（T10，PLAN 3.1）。每種格式至少 3 個正例與 3 個反例。"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smartcut.core.models import ParseWarningCode as C
from smartcut.core.timeparse import NormText, has_time_token, parse_time_ranges


def spans(text: str, duration: int | None = None) -> list[tuple[int, int]]:
    ranges, _ = parse_time_ranges(text, duration)
    return [(r.start_ms, r.end_ms) for r in ranges]


def codes(text: str, duration: int | None = None) -> list[str]:
    return [w.code for w in parse_time_ranges(text, duration)[1]]


def ms(h: int = 0, m: int = 0, s: int = 0, milli: int = 0) -> int:
    return ((h * 60 + m) * 60 + s) * 1000 + milli


# ---------------------------------------------------------------- 時間 token 格式


@pytest.mark.parametrize(
    "text, expected",
    [
        ("00:00:38--00:01:52", (ms(0, 0, 38), ms(0, 1, 52))),
        ("01:02:03--01:59:59", (ms(1, 2, 3), ms(1, 59, 59))),
        ("10:00:00--12:30:45", (ms(10), ms(12, 30, 45))),
    ],
)
def test_hh_mm_ss_positive(text, expected):
    assert spans(text) == [expected]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("0:00:38--0:01:52", (ms(0, 0, 38), ms(0, 1, 52))),
        ("1:05:00--1:06:30", (ms(1, 5), ms(1, 6, 30))),
        ("0:5:07--0:6:00", (ms(0, 5, 7), ms(0, 6))),  # 分鐘一位數也接受
    ],
)
def test_h_mm_ss_positive(text, expected):
    assert spans(text) == [expected]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("05:52--07:00", (ms(0, 5, 52), ms(0, 7))),
        ("0:38-1:52", (ms(0, 0, 38), ms(0, 1, 52))),
        ("59:59~125:30", (ms(0, 59, 59), ms(0, 125, 30))),  # 兩段式一律是分:秒，分鐘可到 3 位
    ],
)
def test_mm_ss_positive(text, expected):
    assert spans(text) == [expected]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("00:00:01.5--00:00:02.25", (1500, 2250)),
        ("00:00:01,000--00:00:03,042", (1000, 3042)),  # SRT 式逗號小數
        ("1:02.7~1:03.125", (62700, 63125)),
    ],
)
def test_fraction_positive(text, expected):
    assert spans(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "00:00:60--00:01:00",  # 秒 ≥ 60
        "00:60:00--01:00:00",  # 三段式的分 ≥ 60
        "00:99--01:00",  # 兩段式的秒 ≥ 60
    ],
)
def test_invalid_values_negative(text):
    assert spans(text) == []
    assert C.TIME_UNPARSED in codes(text)


@pytest.mark.parametrize(
    "text",
    [
        "1:2:3--1:2:4",  # 秒只有一位數
        "123:45:67:89",  # 太多段
        "2026.12.21 上課",  # 日期不是時間
        "第 12 頁、共 345 字",
        "00:00:38::00:01:52",
        "001:002:003",
    ],
)
def test_not_a_time_negative(text):
    assert parse_time_ranges(text) == ([], [])


def test_non_time_tokens_produce_no_ranges_or_tokens():
    for text in ["1:2:3", "2026.12.21", "12345", "第三單元"]:
        assert parse_time_ranges(text) == ([], [])
        assert not has_time_token(text)


# ---------------------------------------------------------------- 區間分隔


@pytest.mark.parametrize(
    "sep",
    ["--", "-", "–", "—", "~", "〜", "～", "至", "到", " -- ", " – ", "\u3000至\u3000", "－", "---"],
)
def test_range_separators_positive(sep):
    assert spans(f"00:01:00{sep}00:02:00") == [(60000, 120000)]


@pytest.mark.parametrize(
    "text",
    [
        "00:01:00 與 00:02:00",
        "00:01:00 、 00:02:00",  # 多段分隔不是區間分隔
        "00:01:00 , 00:02:00",
        "00:01:00 到了 00:02:00",
    ],
)
def test_range_separators_negative(text):
    ranges, warnings = parse_time_ranges(text)
    assert ranges == []
    assert [w.code for w in warnings] == [C.LONE_TIME_TOKEN, C.LONE_TIME_TOKEN]


# ---------------------------------------------------------------- 多段分隔


@pytest.mark.parametrize(
    "sep", ["、", "；", ";", "，", ",", "／", "/", "及", "和", " 、 ", "\u3000；"]
)
def test_multi_span_separators_positive(sep):
    text = f"00:00:00--00:00:37{sep}00:02:20--00:03:02"
    assert spans(text) == [(0, 37000), (140000, 182000)]


def test_multi_span_three_ranges_keep_order_and_raw():
    text = "00:25:26--00:31:25；00:00:38--00:01:52；00:13:10--00:15:06"
    ranges, warnings = parse_time_ranges(text)
    assert warnings == []
    assert [r.raw for r in ranges] == ["00:25:26--00:31:25", "00:00:38--00:01:52", "00:13:10--00:15:06"]
    assert [r.start_ms for r in ranges] == [1526000, 38000, 790000]  # 依原文順序，不排序


@pytest.mark.parametrize(
    "text, n_ranges, n_lone",
    [
        ("00:00:00--00:00:37、00:02:20", 1, 1),
        ("00:00:00、00:00:37--00:01:00", 1, 1),
        ("00:00:01--00:00:02--00:00:03", 1, 1),  # 左邊先配
    ],
)
def test_multi_span_negative_lone_tokens(text, n_ranges, n_lone):
    ranges, warnings = parse_time_ranges(text)
    assert len(ranges) == n_ranges
    assert [w.code for w in warnings] == [C.LONE_TIME_TOKEN] * n_lone


# ---------------------------------------------------------------- 全形與原文保留


@pytest.mark.parametrize(
    "text, expected",
    [
        ("００：０８：１１--００：０９：０５", (491000, 545000)),
        ("00：08：11--00：09：05", (491000, 545000)),
        ("（00:22:55～00:23:50）", (1375000, 1430000)),
    ],
)
def test_fullwidth_positive_and_raw_is_original(text, expected):
    ranges, warnings = parse_time_ranges(text)
    assert warnings == []
    assert [(r.start_ms, r.end_ms) for r in ranges] == [expected]
    assert ranges[0].raw in text  # raw 取自原文，不是正規化後的文字


def test_raw_keeps_spaces_around_separator():
    ranges, _ = parse_time_ranges("第二單元（00:05:52 – 00:09:05）")
    assert ranges[0].raw == "00:05:52 – 00:09:05"


@pytest.mark.parametrize("text", ["００：６０：００--０１：００：００", "１：２：３", "０８：１"])
def test_fullwidth_negative(text):
    assert spans(text) == []


# ---------------------------------------------------------------- 警告


@pytest.mark.parametrize(
    "text",
    ["00:02:00--00:01:00", "00:19:53 – 00:19:51", "10:00~09:59"],
)
def test_inverted_range(text):
    ranges, warnings = parse_time_ranges(text)
    assert ranges == []
    assert [w.code for w in warnings] == [C.RANGE_INVERTED]
    assert warnings[0].raw == text


@pytest.mark.parametrize(
    "text",
    ["00:00:01--00:00:02", "00:00:00--00:00:00", "1:00--1:00.5"],
)
def test_not_inverted(text):
    assert C.RANGE_INVERTED not in codes(text)
    assert len(spans(text)) == 1


@pytest.mark.parametrize(
    "text, duration",
    [("00:34:30--00:36:00", 35 * 60000), ("00:36:10--00:37:00", 35 * 60000), ("2:00--2:01", 120000)],
)
def test_out_of_video_keeps_range(text, duration):
    ranges, warnings = parse_time_ranges(text, duration)
    assert len(ranges) == 1
    assert [w.code for w in warnings] == [C.RANGE_OUT_OF_VIDEO]


@pytest.mark.parametrize(
    "text, duration",
    [("00:34:30--00:35:00", 35 * 60000), ("00:00:00--00:00:01", None), ("2:00--2:01", 121000)],
)
def test_within_video(text, duration):
    assert codes(text, duration) == []


@pytest.mark.parametrize(
    "text",
    ["第六單元結束時間 00:19:53 待確認", "約在 12:30 左右", "00:00:01"],
)
def test_lone_token(text):
    ranges, warnings = parse_time_ranges(text)
    assert ranges == []
    assert [w.code for w in warnings] == [C.LONE_TIME_TOKEN]
    assert warnings[0].loc is None


def test_empty_and_plain_text():
    assert parse_time_ranges("") == ([], [])
    assert parse_time_ranges("頭巾、法裙、肚兜與腰帶") == ([], [])


def test_normtext_maps_back_to_original():
    nt = NormText("Ａ（００：０１）㈠")
    assert nt.text == "A(00:01)(一)"
    assert nt.orig(0, 3) == "Ａ（０"
    assert nt.orig(nt.text.index("(一"), len(nt.text)) == "㈠"


# ---------------------------------------------------------------- 性質測試

_SEPS = ["--", "-", "–", "—", "~", "〜", "～", "至", "到", " – "]
_MULTI = ["、", "；", ";", "，", ",", "／", "/", "及", "和"]


def _fmt(t: int) -> str:
    s = t // 1000
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


@given(
    st.lists(
        st.tuples(st.integers(0, 99 * 3600 - 1), st.integers(0, 3600), st.sampled_from(_SEPS)), min_size=1, max_size=5
    ),
    st.sampled_from(_MULTI),
)
def test_round_trip_property(parts, multi):
    expected = [(a * 1000, (a + d) * 1000) for a, d, _ in parts if a + d < 99 * 3600]
    pieces = [f"{_fmt(a * 1000)}{sep}{_fmt((a + d) * 1000)}" for a, d, sep in parts if a + d < 99 * 3600]
    ranges, warnings = parse_time_ranges(multi.join(pieces))
    assert warnings == []
    assert [(r.start_ms, r.end_ms) for r in ranges] == expected
    assert [r.raw for r in ranges] == pieces
