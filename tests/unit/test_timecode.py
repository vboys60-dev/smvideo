"""timecode.py 的測試（T00）。"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smartcut.core import timecode as tc

T = 3_723_456  # 1:02:03.456
MAX_MS = 100 * 3_600_000  # 100 小時

ms_values = st.integers(min_value=0, max_value=MAX_MS)


@pytest.mark.parametrize(
    ("fn", "ms", "expected"),
    [
        (tc.format_srt, T, "01:02:03,456"),
        (tc.format_srt, 0, "00:00:00,000"),
        (tc.format_srt, 100 * 3_600_000 + 1, "100:00:00,001"),
        (tc.format_vtt, T, "01:02:03.456"),
        (tc.format_hms, T, "01:02:03"),
        (tc.format_hms, 37_999, "00:00:37"),
        (tc.format_clock, T, "01:02:03.4"),
        (tc.format_clock, 140_000, "00:02:20.0"),
        (tc.format_duration, 340_000, "5:40"),
        (tc.format_duration, 37_900, "0:37"),
        (tc.format_duration, 7_100_000, "1:58:20"),
        (tc.format_ass, T, "1:02:03.45"),
        (tc.format_ass, 999, "0:00:00.99"),
        (tc.format_youtube, 0, "00:00"),
        (tc.format_youtube, 123_000, "02:03"),
        (tc.format_youtube, T, "1:02:03"),
        (tc.format_seconds, T, "3723.456"),
        (tc.format_seconds, 300, "0.3"),
        (tc.format_seconds, 12_000, "12"),
        (tc.format_seconds, 1_050, "1.05"),
    ],
)
def test_format(fn, ms: int, expected: str) -> None:
    assert fn(ms) == expected


def test_format_clock_digits() -> None:
    assert tc.format_clock(T, 0) == "01:02:03"
    assert tc.format_clock(T, 2) == "01:02:03.45"
    assert tc.format_clock(T, 3) == "01:02:03.456"
    with pytest.raises(tc.TimecodeError):
        tc.format_clock(T, 4)


def test_format_youtube_force_hours() -> None:
    assert tc.format_youtube(123_000, force_hours=True) == "0:02:03"


@pytest.mark.parametrize("bad", [-1, 1.5, "10", True, None])
def test_format_rejects_bad_ms(bad) -> None:
    with pytest.raises(tc.TimecodeError):
        tc.format_srt(bad)


@pytest.mark.parametrize(
    ("text", "ms"),
    [
        ("01:02:03,456", T),
        ("01:02:03.456", T),
        (" 01:02:03,456 ", T),
        ("00:00:01,5", 1500),
        ("00:00:01,05", 1050),
        ("0:00:01,000", 1000),
        ("00:00:01", 1000),
        ("123:00:00,000", 123 * 3_600_000),
    ],
)
def test_parse_srt_time(text: str, ms: int) -> None:
    assert tc.parse_srt_time(text) == ms


@pytest.mark.parametrize("bad", ["", "1:2", "00:60:00,000", "00:00:61,000", "aa:bb:cc,ddd", "00:00:01,1234", "-00:00:01,000"])
def test_parse_srt_time_rejects(bad: str) -> None:
    with pytest.raises(tc.TimecodeError):
        tc.parse_srt_time(bad)


@pytest.mark.parametrize(
    ("text", "ms"),
    [
        ("01:02:03", 3_723_000),
        ("1:02:03.456", T),
        ("02:03", 123_000),  # 兩段式 = 分:秒
        ("1:02.5", 62_500),  # Excel 改寫
        ("00:00:01,500", 1500),
        ("62.5", 62_500),
        ("62", 62_000),
        ("０１：０２：０３", 3_723_000),  # 全形
        ("75:00", 4_500_000),  # 分鐘可以超過 59（沒有小時欄位時）
        ("1:02:03.4567", T),  # 超過 3 位的小數捨去
    ],
)
def test_parse_timecode(text: str, ms: int) -> None:
    assert tc.parse_timecode(text) == ms


@pytest.mark.parametrize("bad", ["", "abc", "1:60", "1:60:00", "1::2", "-1", "1:2:3:4", "12.3.4"])
def test_parse_timecode_rejects(bad: str) -> None:
    with pytest.raises(tc.TimecodeError):
        tc.parse_timecode(bad)


def test_parse_timecode_rejects_non_str() -> None:
    with pytest.raises(tc.TimecodeError):
        tc.parse_timecode(12)  # type: ignore[arg-type]


@pytest.mark.parametrize(("sec", "ms"), [(0.0, 0), (2.0005, 2001), (0.0015, 2), (12.345, 12_345), (12.3449, 12_345), (3723.456, T), (7, 7000)])
def test_seconds_to_ms(sec: float, ms: int) -> None:
    assert tc.seconds_to_ms(sec) == ms


@pytest.mark.parametrize("bad", [-0.001, float("nan"), float("inf"), "1", True])
def test_seconds_to_ms_rejects(bad) -> None:
    with pytest.raises(tc.TimecodeError):
        tc.seconds_to_ms(bad)


@given(ms_values)
def test_srt_round_trip(ms: int) -> None:
    assert tc.parse_srt_time(tc.format_srt(ms)) == ms
    assert tc.parse_timecode(tc.format_srt(ms)) == ms
    assert tc.parse_timecode(tc.format_vtt(ms)) == ms


@given(ms_values)
def test_seconds_round_trip(ms: int) -> None:
    assert tc.seconds_to_ms(float(tc.format_seconds(ms))) == ms
    assert tc.seconds_to_ms(tc.ms_to_seconds(ms)) == ms


@given(ms_values, st.integers(min_value=0, max_value=3))
def test_display_formats_floor(ms: int, digits: int) -> None:
    """顯示格式捨去：解析回來不會比原值大，差距小於該格式的精度。"""
    step = 10 ** (3 - digits)
    back = tc.parse_timecode(tc.format_clock(ms, digits))
    assert back <= ms < back + step
    back = tc.parse_timecode(tc.format_hms(ms))
    assert back <= ms < back + 1000
    back = tc.parse_timecode(tc.format_duration(ms))
    assert back <= ms < back + 1000


@given(ms_values)
def test_ass_format_shape(ms: int) -> None:
    h, mm, rest = tc.format_ass(ms).split(":")
    ss, cs = rest.split(".")
    assert int(h) * 3_600_000 + int(mm) * 60_000 + int(ss) * 1000 + int(cs) * 10 == ms - ms % 10


@given(st.integers(min_value=0, max_value=MAX_MS), st.integers(min_value=0, max_value=MAX_MS))
def test_format_srt_preserves_order(a: int, b: int) -> None:
    if a < b:
        assert tc.parse_srt_time(tc.format_srt(a)) < tc.parse_srt_time(tc.format_srt(b))
