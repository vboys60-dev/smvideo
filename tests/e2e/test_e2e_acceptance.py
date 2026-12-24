"""驗收 2、3、4、5（PLAN §8）：35 分鐘合成課程影片「分析 → 審核 → 確認 → 輸出」。

四種來源各跑一次完整流程：GOP 1 秒（全部 19 支成品）、GOP 8 秒（邊界案例）、mov／PCM、mkv（各 4–6 支）。
精華四種來源都用重新編碼；GOP 8 秒另外把精簡版改用重新編碼再輸出一次（copy 做不到刪除時的建議做法）。
"""

from __future__ import annotations

import re

import pytest

import e2e_common as common
from smartcut.core import snap
from smartcut.core.models import EncodeMode, FileKind, OutlineIssueKind, RenderStatus
from smartcut.core.srt import read_srt

pytestmark = [pytest.mark.e2e, pytest.mark.ffmpeg]


def _clock(ms: int) -> str:
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def test_pipeline_produces_all_outputs(course: common.Course) -> None:
    keys = common.SUBSET_KEYS.get(course.variant, tuple(course.specs))
    assert len(course.specs) == common.ALL_KEYS
    assert sorted(course.results) == sorted(keys)
    assert [r.status for r in course.results.values()] == [RenderStatus.DONE] * len(keys)
    assert course.project.review.confirmed_hash, "render --yes 要記錄確認"
    for result in course.results.values():
        for kind in (FileKind.VIDEO, FileKind.TITLE_SRT, FileKind.SPEECH_SRT):
            assert common.file_of(result, kind).stat().st_size > 0
        video_ms = result.duration_ms
        titles, _ = read_srt(common.file_of(result, FileKind.TITLE_SRT))
        assert titles and titles[-1].end_ms <= video_ms + 100, result.key
    for name in ("chapters.txt", "report.md", "cutlist.json", "cutlist.csv"):
        assert (course.folder / name).is_file()
    assert not (course.folder / ".work").exists()
    transcoded = [w for r in course.results.values() for w in r.warnings if "AAC" in w]
    assert bool(transcoded) == (course.variant == "pcm_mov"), transcoded


def test_acceptance2_outline_overlaps_and_gaps_are_listed(course: common.Course) -> None:
    expected = common.expected_json("outline")
    outline = course.analyzed.outline
    assert outline is not None
    spans = {
        kind: [(i.span.start_ms, i.span.end_ms) for i in outline.outline_issues if i.kind == kind]
        for kind in OutlineIssueKind
    }
    gaps = [(g["start_ms"], g["end_ms"]) for g in expected["gaps"]]
    # 最後一個空檔到影片結尾為止；mkv 的媒體時間軸比 35 分鐘多 21ms（AAC priming）
    duration = course.analyzed.media.duration_ms
    assert abs(duration - expected["duration_ms"]) <= 50
    gaps[-1] = (gaps[-1][0], duration)
    overlaps = [(o["span"]["start_ms"], o["span"]["end_ms"]) for o in expected["overlaps"]]
    assert spans[OutlineIssueKind.GAP] == gaps
    assert spans[OutlineIssueKind.OVERLAP] == overlaps == [(1_191_000, 1_193_000)]
    overlap = next(i for i in outline.outline_issues if i.kind == OutlineIssueKind.OVERLAP)
    assert overlap.refs == ["U06-02", "U07-01"]
    assert any(i.code == "AXIS_UNIT_TIME_MISMATCH" for i in course.analyzed.cutlist.issues)

    report = (course.folder / "report.md").read_text(encoding="utf-8")
    section = report.split("## 大綱疑點", 1)[1].split("\n## ", 1)[0]
    for kind, items in (("gap", gaps), ("overlap", overlaps)):
        for a, b in items:
            assert re.search(rf"（{kind}）{re.escape(_clock(a))}–{re.escape(_clock(b))}", section), (kind, a, b)


def _assert_cuts_on_boundaries(course: common.Course) -> None:
    cutlist, groups = course.project.cutlist, course.groups
    assert cutlist is not None
    points = {
        "段落": [p for s in cutlist.segments for p in (s.effective.start_ms, s.effective.end_ms)],
        "空檔": [p for g in cutlist.gaps for p in (g.span.start_ms, g.span.end_ms)],
        "刪除": [p for r in cutlist.removals for p in (r.span.start_ms, r.span.end_ms)],
        "精華": [p for h in course.project.highlights.candidates for p in (h.effective.start_ms, h.effective.end_ms)],
    }
    for spec in course.specs.values():
        points[spec.key] = [p for piece in spec.pieces for p in (piece.planned_start_ms, piece.src_end_ms)]
    for name, values in points.items():
        assert values, name
        assert snap.assert_no_mid_cue(values, groups) == [], f"{name} 的切點落在句子中間"


def test_acceptance3_all_cut_points_on_cue_boundaries(course: common.Course) -> None:
    _assert_cuts_on_boundaries(course)
    groups = course.groups
    for spec in course.specs.values():
        leadin = [
            p
            for p in spec.pieces
            if any(g.end_ms <= p.planned_start_ms and p.src_start_ms < g.end_ms for g in groups)
        ]
        if spec.encode == EncodeMode.REENCODE:
            assert all(p.src_start_ms == p.planned_start_ms for p in spec.pieces), spec.key
        # copy 模式帶到前一句的片段一定要列出（R1）
        assert bool(leadin) == any("帶到前一句" in w for w in spec.warnings), (spec.key, leadin, spec.warnings)


def test_acceptance4_copy_length_and_content(course: common.Course, source_video: common.SourceCache) -> None:
    worst = 0
    copies = [s for s in course.specs.values() if s.encode == EncodeMode.COPY and s.key in course.results]
    assert len(copies) == len(course.results) - 1  # 精華以外
    for spec in copies:
        # 對位本身就驗證：每段內容一格不缺、沒有重複或多餘（頂多尾端數格）
        output = common.inspect_output(course, spec.key, source_video)
        result = course.results[spec.key]
        assert output.streams == ["video", "audio"]
        assert abs(output.duration_ms - result.duration_ms) <= 50
        assert result.duration_error_ms == result.duration_ms - spec.expected_duration_ms
        assert all(p.tail_frames <= common.COPY_TAIL_FRAMES for p in output.pieces)
        # 渲染器回報的片段位置要和畫面上量到的一致（下面的長度比較才有意義）
        for piece in output.pieces:
            reported = [m for m in result.measured if abs(m.src_start_ms - piece.first_ms) <= 50]
            assert reported, (spec.key, piece)
            assert abs(reported[0].out_offset_ms / 1000 - piece.offset_s) <= 0.1, (spec.key, piece, reported[0])
        # 驗收 4（契約 2.2.1）：和實測片段的長度總和比 ±2 秒
        total = max(m.out_offset_ms + m.out_dur_ms for m in result.measured)
        assert abs(output.duration_ms - total) <= common.COPY_TOLERANCE_MS, (spec.key, output.duration_ms, total)
        # 和剪輯清單的規劃長度比：不可以變短，每段最多多出尾端那幾格
        extra = output.duration_ms - spec.expected_duration_ms
        assert -common.FRAME_MS <= extra <= len(output.pieces) * common.COPY_TAIL_FRAMES * common.FRAME_MS
        worst = max(worst, extra)
    print(f"{course.variant}：copy 成品比規劃長度最多多 {worst} ms")


@pytest.mark.parametrize("course", ["gop1"], indirect=True)
@pytest.mark.xfail(
    strict=True,
    reason="PLAN §8 原文是「輸出長度和 expected 比 ±2 秒」；10fps 合成片 copy 模式每段多約 0.45 秒，"
    "段數多的精簡版會超過（契約 2.2.1 改為和實測片段總和比）",
)
def test_acceptance4_copy_length_against_plan_literal(course: common.Course, source_video: common.SourceCache) -> None:
    spec = course.specs["condensed"]
    output = common.inspect_output(course, "condensed", source_video)
    assert len(spec.pieces) >= 5
    assert abs(output.duration_ms - spec.expected_duration_ms) <= common.COPY_TOLERANCE_MS


def test_acceptance5_subtitles_synced_and_nothing_left_over(
    course: common.Course, source_video: common.SourceCache
) -> None:
    """每一支：逐字字幕和剪輯清單完全一致、和畫面與聲音差 100ms 內，被剪掉的句子沒有字幕；
    聲音也不殘留（copy 模式容許片段尾端 0.5 秒，見下一個測試）。"""
    worst = 0.0
    for key in course.results:
        output = common.inspect_output(course, key, source_video)
        worst = max(worst, common.check_subtitles(course, key, output))
        copy = course.specs[key].encode == EncodeMode.COPY
        common.check_no_stray_sound(course, key, output, common.COPY_TAIL_SOUND_S if copy else 0.0)
    print(f"{course.variant}：字幕同步最大誤差 {worst * 1000:.0f} ms")


@pytest.mark.parametrize("course", ["gop1"], indirect=True)
@pytest.mark.xfail(
    strict=True,
    reason="產品問題：copy 模式的片段在規劃終點後仍帶約 0.4–0.47 秒聲音（10fps、B-frame）。終點緊貼下一句時，"
    "被刪掉那一句的開頭聽得到（字幕沒有殘留）",
)
def test_acceptance5_copy_no_sound_after_cut(course: common.Course, source_video: common.SourceCache) -> None:
    output = common.inspect_output(course, "condensed", source_video)
    leaked = common.leaked_after_cut(course, "condensed", output)
    assert set(leaked) & set(common.removed_cues(course))  # 確實有緊貼著刪除句子的切點
    print(f"被刪句子聽得到的秒數：{leaked}")
    assert max(leaked.values()) <= common.SYNC_S


def test_acceptance5_removed_sentences_are_gone(course: common.Course) -> None:
    """精簡版不含審核後刪掉的句子；copy 模式做不到的刪除必須全部列在警告與報告裡。"""
    spec = course.specs["condensed"]
    removed = common.removed_cues(course)
    assert len(set(removed.values())) >= 12  # 口誤、重複、離題與兩個刪除的空檔
    present = {cue.id: removed[cue.id] for _, cue in common.kept_cues(course, spec) if cue.id in removed}
    if "condensed" in course.results:  # 實際輸出的字幕就是上面推得的那些
        out_cues, _ = read_srt(common.file_of(course.results["condensed"], FileKind.SPEECH_SRT))
        assert len(out_cues) == len(common.kept_cues(course, spec))
    if course.variant == "gop8":
        # GOP 8 秒：很多刪除找不到關鍵影格，只能保留，但一定要講清楚
        assert spec.copy_ineffective_count > 0 and present
        assert any("刪除未生效" in w for w in spec.warnings)
        assert any("建議改用重新編碼" in w for w in spec.warnings)
        listed = common.report_ineffective_ids(course)
        assert set(present.values()) <= listed, f"沒有列出的殘留：{set(present.values()) - listed}"
    else:
        assert spec.copy_ineffective_count == 0
        assert present == {}

    # 刪掉的空檔不會出現在任何單元或主軸短片
    gap_cues = {cue for cue, origin in removed.items() if origin.startswith("G")}
    for key, other in course.specs.items():
        if key.startswith(("unit:", "axis:")):  # 所有規劃出來的短片，含這次沒有輸出的
            assert not gap_cues & {c.id for _, c in common.kept_cues(course, other)}, key


@pytest.mark.parametrize("course", ["gop8"], indirect=True)
def test_reencode_length_cuts_and_subtitles(reencoded: common.Course, source_video: common.SourceCache) -> None:
    """驗收 3、4、5（重新編碼）：格數 ±1、切點在字幕邊界、刪掉的句子一句都不留（字幕與聲音）。"""
    assert set(reencoded.results) == set(common.REENCODE_KEYS)
    _assert_cuts_on_boundaries(reencoded)
    for key in common.REENCODE_KEYS:
        spec = reencoded.specs[key]
        assert spec.encode == EncodeMode.REENCODE and spec.copy_ineffective_count == 0
        output = common.inspect_output(reencoded, key, source_video)  # 內含格數 ±1 與頭尾影格比對
        assert output.streams == ["video", "audio"]
        common.check_subtitles(reencoded, key, output)
        common.check_no_stray_sound(reencoded, key, output, 0.0)
        leaked = common.leaked_after_cut(reencoded, key, output)
        assert leaked and max(leaked.values()) <= common.SYNC_S, leaked
    removed = common.removed_cues(reencoded)
    assert not removed.keys() & {c.id for _, c in common.kept_cues(reencoded, reencoded.specs["condensed"])}
