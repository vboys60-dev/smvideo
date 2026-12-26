"""SRT 讀寫（T11）：編碼偵測、容錯解析、寫出與來回轉換，以及合成逐字稿的整合測試。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from smartcut.core.intervals import union
from smartcut.core.models import Cue, MeasuredPiece, Span, TypoCandidate
from smartcut.core.retime import retime_cues
from smartcut.core.snap import assert_no_mid_cue, build_groups, snap_span
from smartcut.core.srt import SrtError, read_srt, write_srt

SAMPLE = "1\n00:00:01,000 --> 00:00:02,500\n今天先介紹法服\n\n2\n00:00:03,000 --> 00:00:04,000\n第一行\n第二行\n\n"


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "in.srt"
    path.write_bytes(data)
    return path


def _plain(cues: list[Cue]) -> list[tuple[int, int, str]]:
    return [(c.start_ms, c.end_ms, c.text) for c in cues]


EXPECTED = [(1000, 2500, "今天先介紹法服"), (3000, 4000, "第一行\n第二行")]


@pytest.mark.parametrize(
    ("data", "encoding"),
    [
        (SAMPLE.encode("utf-8"), "utf-8"),
        (SAMPLE.encode("utf-8-sig"), "utf-8-sig"),
        (SAMPLE.replace("\n", "\r\n").encode("utf-8-sig"), "utf-8-sig"),
        (SAMPLE.encode("utf-16"), "utf-16"),
        (b"\xfe\xff" + SAMPLE.encode("utf-16-be"), "utf-16"),
        (SAMPLE.encode("cp950"), "cp950"),
        (SAMPLE.replace("\n", "\r\n").encode("cp950"), "cp950"),
        (SAMPLE.replace("\n", "\r").encode("utf-8"), "utf-8"),
    ],
)
def test_read_encodings(tmp_path: Path, data: bytes, encoding: str) -> None:
    cues, used = read_srt(_write(tmp_path, data))
    assert used == encoding
    assert _plain(cues) == EXPECTED
    assert [c.id for c in cues] == ["C0001", "C0002"]
    assert [c.srt_index for c in cues] == [1, 2]


@pytest.mark.parametrize(
    "data",
    [
        b"1\n00:00:01,000 --> 00:00:02,000\n\xff\xff\xff\n",  # 三種編碼都解不開
        b"\xef\xbb\xbf1\n00:00:01,000 --> 00:00:02,000\n\xa4\xa4\n",  # 有 UTF-8 BOM 卻不是 UTF-8
        SAMPLE.encode("utf-16-le"),  # 沒有 BOM 的 UTF-16 不支援
    ],
)
def test_undecodable_raises(tmp_path: Path, data: bytes) -> None:
    with pytest.raises(SrtError, match="文字編碼"):
        read_srt(_write(tmp_path, data))


@pytest.mark.parametrize(
    "text",
    [
        "00:00:01,000 --> 00:00:02,500\n今天先介紹法服\n\n00:00:03,000 --> 00:00:04,000\n第一行\n第二行",  # 缺序號、檔尾無空行
        "\n\n1\n\n00:00:01,000 --> 00:00:02,500\n\n今天先介紹法服\n\n\n\n2\n\n00:00:03,000 --> 00:00:04,000\n第一行\n\n第二行\n\n\n",
        "1\n00:00:01.000 --> 00:00:02.500 X1:10 X2:20 Y1:30 Y2:40\n  今天先介紹法服  \n\n2\n0:00:03,0 --> 0:00:04\n\u3000第一行\n第二行\n",
        "1\n00:00:01,000-->00:00:02,500\n今天先介紹法服\n2\n00:00:03,000 --> 00:00:04,000\n第一行\n第二行\n",  # 缺空行
        "WEBVTT 之類的雜訊\n\n" + SAMPLE,
    ],
)
def test_tolerates_format_errors(tmp_path: Path, text: str) -> None:
    cues, _ = read_srt(_write(tmp_path, text.encode("utf-8")))
    assert _plain(cues) == EXPECTED


@pytest.mark.parametrize(
    "bad_block",
    [
        "9\n00:00:xx,000 --> 00:00:02,900\n壞掉的時間\n",
        "9\n00:99:00,000 --> 00:99:01,000\n分鐘超過 59\n",
        "9\n00:00:02,900 --> 00:00:02,600\n起點晚於終點\n",
        "9\n00:00:02,600 --> 00:00:02,900\n\n",  # 沒有文字
        "9\n這一塊沒有時間行\n",
    ],
)
def test_skips_unparseable_blocks(tmp_path: Path, bad_block: str) -> None:
    first, second = SAMPLE.strip().split("\n\n")
    cues, _ = read_srt(_write(tmp_path, f"{first}\n\n{bad_block}\n{second}\n".encode("utf-8")))
    assert _plain(cues) == EXPECTED
    assert [c.id for c in cues] == ["C0001", "C0002"]


def test_numeric_text_is_not_eaten_as_index(tmp_path: Path) -> None:
    text = "1\n00:00:01,000 --> 00:00:02,000\n108\n\n00:00:03,000 --> 00:00:04,000\n三十六\n36\n\n3\n00:00:05,000 --> 00:00:06,000\n72\n"
    cues, _ = read_srt(_write(tmp_path, text.encode("utf-8")))
    assert [c.text for c in cues] == ["108", "三十六\n36", "72"]
    assert [c.srt_index for c in cues] == [1, 2, 3]


def test_keeps_file_order_original_index_and_overlaps(tmp_path: Path) -> None:
    text = "7\n00:00:05,000 --> 00:00:06,000\n後\n\n3\n00:00:01,000 --> 00:00:05,500\n前（佇 欲 这个）\n"
    cues, _ = read_srt(_write(tmp_path, text.encode("utf-8")))
    assert [(c.id, c.srt_index, c.text) for c in cues] == [("C0001", 7, "後"), ("C0002", 3, "前（佇 欲 这个）")]


def test_stray_nul_and_double_bom(tmp_path: Path) -> None:
    data = b"\xef\xbb\xbf" + SAMPLE.split("\n", 1)[1].replace("法服", "法\x00服").encode("utf-8-sig")
    cues, _ = read_srt(_write(tmp_path, data))
    assert _plain(cues) == EXPECTED


def test_empty_file(tmp_path: Path) -> None:
    assert read_srt(_write(tmp_path, b"")) == ([], "utf-8")


@pytest.mark.parametrize("bom", [False, True])
@pytest.mark.parametrize("crlf", [False, True])
def test_write_bytes(tmp_path: Path, bom: bool, crlf: bool) -> None:
    cues = [Cue(id="C0042", srt_index=42, start_ms=3_723_456, end_ms=3_724_000, text="第一行\n\n第二行\r\n第三行")]
    path = tmp_path / "out.srt"
    write_srt(cues, path, bom=bom, crlf=crlf)
    nl = "\r\n" if crlf else "\n"
    body = nl.join(["1", "01:02:03,456 --> 01:02:04,000", "第一行", "第二行", "第三行", "", ""])
    assert path.read_bytes() == (b"\xef\xbb\xbf" if bom else b"") + body.encode("utf-8")


_line = (
    st.text(alphabet="法服營安今天佇欲这个0123456789：（）——｜ >-.,abc{}", min_size=1, max_size=12)
    .map(str.strip)
    .filter(lambda s: s and "-->" not in s)
)
_cue_data = st.tuples(st.integers(0, 10_000_000), st.integers(0, 20_000), st.lists(_line, min_size=1, max_size=3))


@settings(max_examples=100, deadline=None)
@given(st.lists(_cue_data, max_size=8), st.booleans(), st.booleans())
def test_write_read_roundtrip(tmp_path_factory: pytest.TempPathFactory, data, bom: bool, crlf: bool) -> None:
    cues = [
        Cue(id=f"C{n:04d}", srt_index=n, start_ms=s, end_ms=s + d, text="\n".join(lines))
        for n, (s, d, lines) in enumerate(data, 1)
    ]
    path = tmp_path_factory.mktemp("srt") / "r.srt"
    write_srt(cues, path, bom=bom, crlf=crlf)
    back, encoding = read_srt(path)
    assert back == cues
    assert encoding == ("utf-8-sig" if bom else "utf-8")


# ---------------------------------------------------------------------------
# 整合測試：合成逐字稿（tests/fixtures/gen）→ 讀取 → 吸附 → 重新計時 → 寫出
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory: pytest.TempPathFactory, repo_root: Path):
    cache = tmp_path_factory.mktemp("fixtures")
    script = repo_root / "tests" / "fixtures" / "gen" / "make_all.py"
    subprocess.run(
        [sys.executable, str(script), "--skip-video", "--cache-dir", str(cache)],
        check=True, capture_output=True,
    )
    expected = {
        name: json.loads((repo_root / "tests" / "fixtures" / "expected" / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("outline", "transcript", "media")
    }
    return cache / "transcript.srt", expected


def test_synthetic_roundtrip_is_byte_identical(synthetic, tmp_path: Path) -> None:
    path, expected = synthetic
    cues, encoding = read_srt(path)
    assert encoding == expected["transcript"]["encoding"]
    assert len(cues) == expected["transcript"]["cue_count"]
    out = tmp_path / "out.srt"
    write_srt(cues, out, crlf=False)
    assert out.read_bytes() == path.read_bytes()


def test_synthetic_snap_retime(synthetic, tmp_path: Path) -> None:
    path, expected = synthetic
    cues, _ = read_srt(path)
    groups = build_groups(cues)
    duration = expected["media"]["duration_ms"]

    # 相接的 cue 各自成句，重疊的併成同一句
    by_index = {c.srt_index: c.id for c in cues}
    group_of = {cid: i for i, g in enumerate(groups) for cid in g.cue_ids}
    for a, b in expected["transcript"]["touching_cue_pairs"]:
        assert group_of[by_index[a]] != group_of[by_index[b]]
    first, second = cues[0], cues[1].model_copy(update={"start_ms": cues[0].end_ms - 1})
    assert len(build_groups([first, second])) == 1

    # 大綱裡故意切在句子中間的時間，吸附後全部移到句外
    mid = [m["time_ms"] for m in expected["transcript"]["outline_times_inside_a_cue"]]
    assert mid and assert_no_mid_cue(mid, groups) == mid
    ranges = [
        r
        for unit in expected["outline"]["units"]
        for r in [unit["range"], *(r for item in unit["items"] for r in item["ranges"])]
    ]
    snapped = [snap_span(Span(start_ms=r["start_ms"], end_ms=r["end_ms"]), groups, 300, 500, duration) for r in ranges]
    assert assert_no_mid_cue([p for s in snapped for p in (s.start_ms, s.end_ms)], groups) == []

    # 只留前三個細項範圍，模擬實測長度比規劃多一點、視訊起點延遲 67ms
    first_items = expected["outline"]["units"][0]["items"][:3]
    kept = union(
        snap_span(Span(start_ms=r["start_ms"], end_ms=r["end_ms"]), groups, 300, 500, duration)
        for item in first_items
        for r in item["ranges"]
    )
    pieces, total = [], 0
    for span in kept:
        measured = span.duration_ms + 160
        pieces.append(MeasuredPiece(src_start_ms=span.start_ms, src_end_ms=span.end_ms,
                                    out_offset_ms=total + 67, out_dur_ms=measured - 67))
        total += measured
    typo = expected["transcript"]["typos"][0]
    fix = TypoCandidate(id="T001", cue_id=by_index[typo["srt_index"]], char_start=typo["char_start"],
                        char_end=typo["char_start"] + 2, original=typo["original"], source="dict",
                        decision="fixed", fixed_text=typo["suggestion"])
    result = retime_cues(cues, pieces, 300, [fix])

    inside = [c for c in cues if any(s.start_ms <= c.start_ms and c.end_ms <= s.end_ms for s in kept)]
    assert [c.id for c in result] == [c.id for c in inside]  # 被剪掉的句子不殘留
    for got, source in zip(result, inside):
        assert got.end_ms - got.start_ms == source.end_ms - source.start_ms  # 切點在句外，句子完整
    assert "法服" in next(c.text for c in result if c.id == fix.cue_id)

    out = tmp_path / "逐字.srt"
    write_srt(result, out)
    back, _ = read_srt(out)
    assert _plain(back) == _plain(result)
