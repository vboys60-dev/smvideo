"""T23 渲染器驗收（PLAN T23、§8 驗收 4、5）。

- 快速測試（預設執行）：在暫存資料夾產生 40 秒的「標記」影片（左上角白色方塊＋同時的 1kHz 嗶聲，
  方法同 docs/spike-ffmpeg.md），每個嗶聲是一則字幕。檢查長度、串流、外掛 SRT 同步、
  被刪區段沒有殘留字幕、A/V 同步、標題字軌、取消、失敗與編碼器退回。
- 慢速測試（``pytest -m slow tests/integration/test_render.py``）：35 分鐘的合成課程影片
  （``tests/fixtures/gen/make_all.py``）四種變體、多段 copy 與重新編碼。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path

import pytest

from smartcut.core import pipeline
from smartcut.core import render as render_mod
from smartcut.core import runner
from smartcut.core.cache import fingerprint
from smartcut.core.ffbin import find_ffmpeg
from smartcut.core.keyframes import list_frame_times_us, list_keyframes
from smartcut.core.models import (
    CourseInfo,
    Cue,
    Cutlist,
    EncodeMode,
    EnvReport,
    FileKind,
    Flag,
    Inputs,
    Item,
    MediaInfo,
    OutlineInput,
    OutlineSource,
    OutlineTree,
    Piece,
    PieceLabels,
    Product,
    Project,
    RenderSpec,
    RenderStatus,
    ReviewState,
    Segment,
    Span,
    SrtInput,
    SubtitleSpec,
    TitleLevel,
    TitleMode,
    TypoCandidate,
    TypoDecision,
    TypoSource,
    Unit,
    VideoEncoder,
    VideoInput,
)
from smartcut.core.naming import SPEECH_SRT_SUFFIX, TITLE_SRT_SUFFIX
from smartcut.core.progress import CancelToken, Progress
from smartcut.core.project_io import compute_confirm_hash
from smartcut.core.render import EncoderChoice, RenderContext, estimate_render_seconds, render, select_encoder
from smartcut.core.srt import read_srt, write_srt

pytestmark = pytest.mark.ffmpeg

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(os.environ.get("SMARTCUT_FIXTURES") or REPO / ".fixtures_cache")

SYNC_TOLERANCE_S = 0.100  # 驗收 5
AV_TOLERANCE_S = 0.035  # 約 1 格（30fps）的量測解析度

# 標記：每 51 格出現一次，持續 9 格（29.97fps：1.7017 秒一次、0.3003 秒長）
FPS = (30000, 1001)
MARK_PERIOD = 51
MARK_ON = 9
MEDIA_S = 40


@pytest.fixture(autouse=True)
def slow_only_when_asked(request: pytest.FixtureRequest) -> None:
    """``slow`` 測試只在 ``-m slow`` 時執行，讓一般的 ``pytest -q`` 保持在 1 分鐘內。"""
    if request.node.get_closest_marker("slow") and "slow" not in (request.config.getoption("-m") or ""):
        pytest.skip("大型影片測試：用 -m slow 執行")


# ---------------------------------------------------------------------------------------------
# 量測工具
# ---------------------------------------------------------------------------------------------


def ff(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-y", "-loglevel", "error", *args],
        check=True,
        capture_output=True,
        text=True,
    )


def hardware_encode_works() -> bool:
    """獨立試編碼（不經過 ``ffbin``）：這台機器的 ffmpeg 現在能不能用 videotoolbox。"""
    cmd = [str(find_ffmpeg().ffmpeg), "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1",
           "-pix_fmt", "yuv420p", "-c:v", "h264_videotoolbox", "-b:v", "1M", "-f", "null", "-"]  # fmt: skip
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode == 0


def ffprobe_json(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return json.loads(out)


def count_video_packets(path: Path) -> int:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
         "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return int(out.strip())


def audio_onsets(path: Path, noise: str = "-30dB", d: float = 0.05) -> list[float]:
    """silencedetect 的 silence_end＝聲音開始的時間（加 -copyts，才是檔案時間軸）。"""
    err = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-copyts", "-i", str(path), "-map", "0:a:0", "-vn",
         "-af", f"silencedetect=noise={noise}:d={d}", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    ).stderr  # fmt: skip
    return [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", err)]


def video_onsets(path: Path) -> list[float]:
    """左上角方塊由黑變白的時間（檔案時間軸）。"""
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-copyts", "-i", str(path), "-map", "0:v:0", "-an",
         "-vf", "crop=20:20:20:20,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:file=-",
         "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    onsets, prev, t = [], False, None
    for line in out.splitlines():
        m = re.search(r"pts_time:(-?[\d.]+)", line)
        if m:
            t = float(m.group(1))
        elif line.startswith("lavfi.signalstats.YAVG=") and t is not None:
            on = float(line.split("=", 1)[1]) > 128
            if on and not prev:
                onsets.append(t)
            prev = on
    return onsets


def nearest(values: list[float], x: float) -> float:
    return min((abs(v - x) for v in values), default=float("inf"))


# ---------------------------------------------------------------------------------------------
# 測試素材
# ---------------------------------------------------------------------------------------------


@dataclass
class Media:
    path: Path
    cues: list[Cue]
    keyframes: list[int]
    frames_us: list[int]


def _mark_time_s(n: int) -> float:
    return n * FPS[1] / FPS[0]


def make_marker_media(path: Path, acodec: list[str], gop: int = 60, bf: int = 2) -> Media:
    period = f"({MARK_PERIOD}*{FPS[1]}/{FPS[0]})"
    on = f"({MARK_ON}*{FPS[1]}/{FPS[0]})"
    tone = f"if(lt(mod(t,{period}),{on}),0.5*sin(2*PI*1000*t),0)"
    ff(
        "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS[0]}/{FPS[1]}:d={MEDIA_S}",
        "-f", "lavfi", "-i", f"aevalsrc='{tone}':s=48000:d={MEDIA_S}",
        "-vf", "drawbox=x=10:y=10:w=40:h=40:color=black:t=fill,"
               f"drawbox=x=10:y=10:w=40:h=40:color=white:t=fill:enable='lt(mod(n,{MARK_PERIOD}),{MARK_ON})'",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-bf", str(bf),
        *acodec, "-shortest", str(path),
    )  # fmt: skip
    cues = []
    n, k = 0, 1
    while _mark_time_s(n + MARK_ON) < MEDIA_S - 0.5:
        start = round(_mark_time_s(n) * 1000)
        end = round(_mark_time_s(n + MARK_ON) * 1000)
        cues.append(Cue(id=f"C{k:04d}", srt_index=k, start_ms=start, end_ms=end, text=f"第{k}句"))
        n += MARK_PERIOD
        k += 1
    return Media(path, cues, list_keyframes(path), list_frame_times_us(path))


@pytest.fixture(scope="module")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("render_media")


@pytest.fixture(scope="module")
def mp4(media_dir: Path) -> Media:
    return make_marker_media(media_dir / "marks.mp4", ["-c:a", "aac", "-b:a", "128k"])


@pytest.fixture(scope="module")
def mkv(media_dir: Path) -> Media:
    return make_marker_media(media_dir / "marks.mkv", ["-c:a", "aac", "-b:a", "128k"])


@pytest.fixture(scope="module")
def mpegts(media_dir: Path) -> Media:
    return make_marker_media(media_dir / "marks.ts", ["-c:a", "aac", "-b:a", "128k"])


@pytest.fixture(scope="module")
def pcm_mov(media_dir: Path) -> Media:
    return make_marker_media(media_dir / "marks_pcm.mov", ["-c:a", "pcm_s16le"])


# ---------------------------------------------------------------------------------------------
# 專案與規劃（手動建構；T21 規劃器平行開發中）
# ---------------------------------------------------------------------------------------------

OUTLINE = OutlineTree(
    parser_version="test",
    source=OutlineSource(path="/x.docx", sha1="0", parsed_at="2026-12-24T00:00:00+08:00"),
    course=CourseInfo(title="測試課程", date_text="2026 年 12 月 24 日"),
    units=[
        Unit(id="U01", no=1, title="第一個單元", items=[Item(id="U01-01", no=1, title="細項甲")]),
        Unit(id="U02", no=2, title="第二個單元", items=[Item(id="U02-01", no=1, title="細項乙")]),
        Unit(id="U03", no=3, title="第三個單元", items=[Item(id="U03-01", no=1, title="細項丙")]),
    ],
)


def make_project(video: Path, out_dir: Path, segments: list[Segment] | None = None, **settings) -> Project:
    project = Project(
        app_version="test",
        id="00000000-0000-4000-8000-000000000000",
        name="render test",
        created_at="2026-12-24T00:00:00+08:00",
        updated_at="2026-12-24T00:00:00+08:00",
        inputs=Inputs(
            video=VideoInput(path=str(video)), srt=SrtInput(path="/x.srt"), outline=OutlineInput(path="/x.docx")
        ),
        output_dir=str(out_dir),
        media=MediaInfo(
            duration_ms=MEDIA_S * 1000,
            fps_num=FPS[0],
            fps_den=FPS[1],
            width=320,
            height=180,
            vcodec="h264",
            acodec="aac",
        ),
        outline=OUTLINE if segments is not None else None,
        cutlist=Cutlist(
            generator_version="t", generated_at="2026-12-24T00:00:00+08:00", params_hash="0", segments=segments
        )
        if segments is not None
        else None,
    )
    for key, value in settings.items():
        section, _, name = key.partition("__")
        setattr(getattr(project.settings, section) if section != "outputs" else project.outputs, name, value)
    return project


def make_spec(
    media: Media, spans: list[tuple[int, int]], encode: EncodeMode, labels: list[PieceLabels] | None = None,
    origins: list[list[str]] | None = None, stem: str = "輸出 'test'", **subtitle,
) -> RenderSpec:  # fmt: skip
    """像 T21 一樣：copy 模式把起點調整到不大於規劃起點的最大關鍵影格。"""
    pieces = []
    for i, (a, b) in enumerate(spans):
        start = a
        if encode == EncodeMode.COPY:
            start = media.keyframes[bisect_right(media.keyframes, a) - 1]
        pieces.append(
            Piece(
                src_start_ms=start,
                src_end_ms=b,
                planned_start_ms=a,
                labels=labels[i] if labels else PieceLabels(),
                origin_ids=origins[i] if origins else [],
            )  # fmt: skip
        )
    return RenderSpec(
        key="condensed",
        product=Product.CONDENSED,
        display_title="測試",
        filename_stem=stem,
        subdir="成品",
        encode=encode,
        pieces=pieces,
        expected_duration_ms=sum(p.src_end_ms - p.src_start_ms for p in pieces),
        subtitle=SubtitleSpec(**subtitle),
    )


def make_ctx(project: Project, cues: list[Cue], out_dir: Path, key: str = "condensed", **kw) -> RenderContext:
    return RenderContext(
        project=project,
        cues=cues,
        bins=find_ffmpeg(),
        output_dir=out_dir,
        work_dir=out_dir / ".work" / key.replace(":", "_"),
        **kw,
    )


def gap_spans(cues: list[Cue], picks: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """``picks`` 是 (第一句索引, 最後一句索引)；起點在前一句之後的空白中、終點在最後一句之後的空白中。"""
    spans = []
    for first, last in picks:
        a = max(0, cues[first].start_ms - 300)
        b = cues[last].end_ms + 500
        spans.append((a, b))
    return spans


def expected_texts(cues: list[Cue], spans: list[tuple[int, int]]) -> list[str]:
    return [c.text for a, b in spans for c in cues if a <= c.start_ms and c.end_ms <= b]


# ---------------------------------------------------------------------------------------------
# 共用檢查
# ---------------------------------------------------------------------------------------------


def check_output(
    result, spec: RenderSpec, out_dir: Path, media: Media, spans, *, planned_duration: bool = True
) -> dict:
    assert result.status == RenderStatus.DONE, result.error
    video = Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO))
    speech = Path(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT))
    title = Path(next(f.path for f in result.files if f.kind == FileKind.TITLE_SRT))
    assert video.name == f"{spec.filename_stem}.mp4" and video.parent == out_dir / spec.subdir
    assert (
        speech.name == f"{spec.filename_stem}{SPEECH_SRT_SUFFIX}"
        and title.name == f"{spec.filename_stem}{TITLE_SRT_SUFFIX}"
    )
    # 工作資料夾已清理；輸出資料夾只有這次的產物
    assert not (out_dir / ".work").exists()
    assert sorted(p.name for p in (out_dir / spec.subdir).iterdir()) == sorted(Path(f.path).name for f in result.files)

    # 只有一條視訊、一條音訊
    data = ffprobe_json(video)
    kinds = [s["codec_type"] for s in data["streams"]]
    assert kinds == ["video", "audio"]
    assert (
        round(float(data["format"]["duration"]) * 1000) == pytest.approx(result.duration_ms, abs=50)
        or spec.encode == "reencode"
    )

    # 長度：copy ±2 秒；重新編碼 ±1 格
    if spec.encode == EncodeMode.COPY:
        assert abs(result.duration_error_ms) <= 2000 or not planned_duration
    else:
        expected_frames = sum(
            bisect_left(media.frames_us, p.src_end_ms * 1000) - bisect_left(media.frames_us, p.src_start_ms * 1000)
            for p in spec.pieces
        )
        assert abs(count_video_packets(video) - expected_frames) <= 1

    # 外掛 SRT：UTF-8、CRLF；被刪區段沒有殘留字幕；每則字幕的起點和聲音同步
    raw = speech.read_bytes()
    assert b"\r\n" in raw and b"\n\n" not in raw.replace(b"\r\n", b"")
    out_cues, encoding = read_srt(speech)
    assert encoding == "utf-8"
    assert [c.text for c in out_cues] == expected_texts(media.cues, spans)
    sound = audio_onsets(video)
    sync = [nearest(sound, c.start_ms / 1000) for c in out_cues]
    assert max(sync) <= SYNC_TOLERANCE_S, sync

    # A/V 同步：每個畫面標記都有同時出現的聲音標記
    # 片段開頭若剛好在標記中間（copy 的 lead-in），畫面與聲音都是被截斷的，不算真正的標記起點
    starts = [
        m.out_offset_ms / 1000 for m in result.measured if m.src_start_ms in {p.src_start_ms for p in spec.pieces}
    ]
    marks = [t for t in video_onsets(video) if nearest(starts, t) > 0.2]
    av = [nearest(sound, t) for t in marks]
    assert len(marks) >= len(out_cues) - 1
    assert max(av) <= AV_TOLERANCE_S, av
    return {
        "sync_max_ms": round(max(sync) * 1000, 1),
        "av_max_ms": round(max(av) * 1000, 1),
        "video": video,
        "title": title,
    }


# ---------------------------------------------------------------------------------------------
# 快速測試
# ---------------------------------------------------------------------------------------------

PICKS = [(1, 4), (8, 11), (17, 20)]  # 三段，中間的句子都是被刪掉的


@pytest.mark.parametrize("encode", [EncodeMode.COPY, EncodeMode.REENCODE])
def test_mp4_three_pieces(mp4: Media, tmp_path: Path, encode: EncodeMode) -> None:
    out = tmp_path / "out"
    spans = gap_spans(mp4.cues, PICKS)
    spec = make_spec(mp4, spans, encode)
    events: list[Progress] = []
    project = make_project(mp4.path, out, encode__video_encoder=VideoEncoder.LIBX264)
    result = render(spec, make_ctx(project, mp4.cues, out), events.append)
    stats = check_output(result, spec, out, mp4, spans)
    print(encode, stats)
    assert result.encoder == ("copy" if encode == EncodeMode.COPY else "libx264")
    # 進度：遞增、最後是 1、帶 key
    fractions = [e.fraction for e in events]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert all(e.key == "condensed" for e in events)
    # MeasuredPiece：依實測長度連續排列，第一段從 0 附近開始
    measured = result.measured
    assert len(measured) == 3 and measured[0].out_offset_ms < 100
    for prev, cur in zip(measured, measured[1:]):
        assert abs(prev.out_offset_ms + prev.out_dur_ms - cur.out_offset_ms) <= 70


def test_auto_encoder_matches_hardware(mp4: Media, tmp_path: Path) -> None:
    """預設（auto）真的渲染一次：硬體能用就用 videotoolbox，不能用就是 libx264，兩種結果都要正確。"""
    out = tmp_path / "out"
    spans = gap_spans(mp4.cues, [(1, 3), (9, 11)])
    spec = make_spec(mp4, spans, EncodeMode.REENCODE)
    result = render(spec, make_ctx(make_project(mp4.path, out), mp4.cues, out))
    check_output(result, spec, out, mp4, spans)
    assert result.encoder == ("h264_videotoolbox" if hardware_encode_works() else "libx264"), result.warnings


def test_mkv_bframes_copy_lands_on_keyframe(mkv: Media, tmp_path: Path) -> None:
    """mkv 有 B-frame：ffmpeg 的 dts 啟發式會把 seek 往前移 3/23 秒，要補回來才不會切到前一個關鍵影格。"""
    out = tmp_path / "out"
    spans = gap_spans(mkv.cues, PICKS)
    spec = make_spec(mkv, spans, EncodeMode.COPY)
    result = render(spec, make_ctx(make_project(mkv.path, out), mkv.cues, out))
    stats = check_output(result, spec, out, mkv, spans)
    print(stats)
    assert not [w for w in result.warnings if "關鍵影格" in w], result.warnings
    # 每段長度 ≈ b − kf ＋ 片尾 0.1～0.2 秒；落到前一個關鍵影格會多 2 秒
    assert 0 < result.duration_error_ms < 3 * 400


def test_mkv_without_heuristic_slips_and_is_corrected(
    mkv: Media, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """拿掉 3/23 秒補償時確實會切到前一個關鍵影格；渲染器依實測長度找出實際起點，字幕仍同步。"""
    monkeypatch.setattr(render_mod, "DTS_HEURISTIC_S", 0.0)
    out = tmp_path / "out"
    spans = gap_spans(mkv.cues, PICKS)
    spec = make_spec(mkv, spans, EncodeMode.COPY)
    result = render(spec, make_ctx(make_project(mkv.path, out), mkv.cues, out))
    assert [w for w in result.warnings if "實際從" in w]
    check_output(result, spec, out, mkv, spans, planned_duration=False)


def test_titles_follow_segment_boundaries(mp4: Media, tmp_path: Path) -> None:
    """一個 Piece 橫跨兩個單元：MeasuredPiece 依段落邊界細分，標題在單元交界處換。"""
    cues = mp4.cues
    s1 = Span(start_ms=cues[1].start_ms - 300, end_ms=cues[3].end_ms + 300)
    s2 = Span(start_ms=s1.end_ms, end_ms=cues[6].end_ms + 500)
    s3 = Span(start_ms=cues[12].start_ms - 300, end_ms=cues[14].end_ms + 500)
    segments = [
        Segment(id="S0001", unit_id="U01", item_id="U01-01", outline=s1, snapped=s1),
        Segment(id="S0002", unit_id="U02", item_id="U02-01", outline=s2, snapped=s2),
        Segment(id="S0003", unit_id="U03", item_id="U03-01", outline=s3, snapped=s3),
    ]
    spans = [(s1.start_ms, s2.end_ms), (s3.start_ms, s3.end_ms)]
    out = tmp_path / "out"
    spec = make_spec(
        mp4, spans, EncodeMode.COPY,
        labels=[PieceLabels(unit_id="U01", item_id="U01-01"), PieceLabels(unit_id="U03", item_id="U03-01")],
        origins=[["S0001", "S0002"], ["S0003"]],
        title_levels=[TitleLevel.COURSE, TitleLevel.UNIT, TitleLevel.ITEM], title_mode=TitleMode.PERSIST, ass=True,
    )  # fmt: skip
    project = make_project(mp4.path, out, segments=segments)
    result = render(spec, make_ctx(project, cues, out))
    stats = check_output(result, spec, out, mp4, spans)
    assert [m.labels.unit_id for m in result.measured] == ["U01", "U02", "U03"]
    titles, _ = read_srt(stats["title"])
    assert [t.text.splitlines()[-2:] for t in titles] == [
        ["第一單元：第一個單元", "細項甲"], ["第二單元：第二個單元", "細項乙"], ["第三單元：第三個單元", "細項丙"],
    ]  # fmt: skip
    assert titles[0].text.startswith("測試課程")
    # 第二則標題在 U02 的第一句之前出現（輸出時間）
    speech, _ = read_srt(Path(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT)))
    first_u2 = next(c for c in speech if c.text == cues[4].text)
    assert 0 < first_u2.start_ms - titles[1].start_ms <= 1500
    assert titles[1].start_ms == titles[0].end_ms
    ass = Path(next(f.path for f in result.files if f.kind == FileKind.ASS))
    assert ass.read_text(encoding="utf-8-sig").count("Dialogue:") == len(titles) + len(speech)


def test_typo_fix_bom_and_single_piece(mp4: Media, tmp_path: Path) -> None:
    out = tmp_path / "out"
    spans = gap_spans(mp4.cues, [(2, 5)])
    spec = make_spec(mp4, spans, EncodeMode.COPY)
    project = make_project(mp4.path, out, outputs__srt_bom=True)
    project.typos = [
        TypoCandidate(id="T001", cue_id="C0003", char_start=0, char_end=1, original="第", source=TypoSource.DICT,
                      decision=TypoDecision.FIXED, fixed_text="弟"),
    ]  # fmt: skip
    result = render(spec, make_ctx(project, mp4.cues, out))
    assert result.status == RenderStatus.DONE, result.error
    speech = Path(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT))
    assert speech.read_bytes().startswith(b"\xef\xbb\xbf")
    texts = [c.text for c in read_srt(speech)[0]]
    assert texts == ["弟3句", "第4句", "第5句", "第6句"]
    assert len(result.measured) == 1 and abs(result.duration_error_ms) < 400


def test_cancel_leaves_nothing(mp4: Media, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out"
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.REENCODE)
    token = CancelToken()
    seen: list[Progress] = []
    encoders: list[subprocess.Popen] = []
    real_run, real_popen = render_mod.run_ffmpeg, subprocess.Popen

    def spy(cmd, *args, **kwargs):
        proc = real_popen(cmd, *args, **kwargs)
        if "-progress" in cmd:  # run_ffmpeg 開的（不含 ffprobe）
            encoders.append(proc)
        return proc

    def throttled(args, total_ms, on_progress, cancel):
        """第一段加 ``-re``（約 6 秒才編得完），收到 ffmpeg 的第一次進度就取消：一定是在編碼途中。"""
        at = args.index("-i")

        def cancel_on_first(p: Progress) -> None:
            on_progress(p)
            token.cancel()

        return real_run([*args[:at], "-re", *args[at:]], total_ms, cancel_on_first, cancel)

    monkeypatch.setattr(runner.subprocess, "Popen", spy)
    monkeypatch.setattr(render_mod, "run_ffmpeg", throttled)
    project = make_project(mp4.path, out, encode__video_encoder=VideoEncoder.LIBX264)
    result = render(spec, make_ctx(project, mp4.cues, out), seen.append, token)
    assert result.status == RenderStatus.CANCELLED and result.files == []
    assert seen and seen[-1].fraction < 0.9
    assert not (out / ".work").exists()
    assert not (out / spec.subdir).exists() or list((out / spec.subdir).iterdir()) == []
    # 只開過第一段的 ffmpeg，而且是被中止的（SIGTERM 時 ffmpeg 回 255），不是自然跑完
    assert [Path(p.args[-1]).name for p in encoders] == ["p001.mp4"]
    assert encoders[0].poll() is not None and encoders[0].returncode != 0


def test_cancel_before_start(mp4: Media, tmp_path: Path) -> None:
    out = tmp_path / "out"
    token = CancelToken()
    token.cancel()
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY)
    result = render(spec, make_ctx(make_project(mp4.path, out), mp4.cues, out), None, token)
    assert result.status == RenderStatus.CANCELLED
    assert not out.exists() or not any(out.rglob("*.*"))


def test_failures_are_reported_not_raised(mp4: Media, tmp_path: Path) -> None:
    out = tmp_path / "out"
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY)
    missing = make_project(tmp_path / "沒有這個檔.mp4", out)
    result = render(spec, make_ctx(missing, mp4.cues, out))
    assert result.status == RenderStatus.FAILED and "找不到來源影片" in (result.error or "")
    assert not (out / ".work").exists()

    empty = spec.model_copy(update={"pieces": []})
    result = render(empty, make_ctx(make_project(mp4.path, out), mp4.cues, out))
    assert result.status == RenderStatus.FAILED and "沒有任何片段" in (result.error or "")

    # ffmpeg 失敗（編碼器不存在、也沒有退回）：不留下任何檔案
    bad = EncoderChoice("h264_videotoolbox", ("-c:v", "no_such_encoder"))
    spec_re = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.REENCODE)
    result = render(spec_re, make_ctx(make_project(mp4.path, out), mp4.cues, out, encoder=bad))
    assert result.status == RenderStatus.FAILED and "ffmpeg" in (result.error or "")
    assert not any(out.rglob("*.mp4"))


@pytest.mark.parametrize("fail_at", ["p001.mp4", "p002.mp4"])
def test_encoder_fallback_at_runtime(
    mp4: Media, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: str
) -> None:
    """首選編碼器在第一段或第二段失敗：清掉已完成的片段，整支從第一段用退回的編碼器重做。"""
    out = tmp_path / "out"
    x264 = EncoderChoice("libx264", ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "30"))
    # 名稱是硬體編碼器、實際用 libx264（crf 40），任何機器都能編碼；只有 fail_at 那段換成不存在的編碼器
    first = EncoderChoice("h264_videotoolbox", ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "40"), fallback=x264)
    calls: list[tuple[str, str, list[str]]] = []  # (輸出檔, crf, 開始前已存在的片段)
    real = render_mod.run_ffmpeg

    def flaky(args, *rest, **kwargs):
        target = Path(args[-1])
        if "-crf" in args:
            crf = args[args.index("-crf") + 1]
            calls.append((target.name, crf, sorted(p.name for p in target.parent.glob("p*.mp4"))))
            if crf == "40" and target.name == fail_at:
                args = ["no_such_encoder" if a == "libx264" else a for a in args]
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(render_mod, "run_ffmpeg", flaky)
    spans = gap_spans(mp4.cues, [(1, 3), (9, 11)])
    spec = make_spec(mp4, spans, EncodeMode.REENCODE)
    result = render(spec, make_ctx(make_project(mp4.path, out), mp4.cues, out, encoder=first))
    before = [("p001.mp4", "40", [])] + ([("p002.mp4", "40", ["p001.mp4"])] if fail_at == "p002.mp4" else [])
    assert calls == [*before, ("p001.mp4", "30", []), ("p002.mp4", "30", ["p001.mp4"])]
    assert result.encoder == "libx264"
    assert any("改用 libx264" in w for w in result.warnings)
    check_output(result, spec, out, mp4, spans)


def test_select_encoder_and_estimate(mp4: Media, tmp_path: Path) -> None:
    assert select_encoder(EnvReport(videotoolbox_ok=False)).name == "libx264"
    assert select_encoder(EnvReport(videotoolbox_ok=False)).args == (
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
    )
    vt = select_encoder(EnvReport(videotoolbox_ok=True))
    chain = []
    while vt:
        chain.append((vt.name, vt.args[2]))
        vt = vt.fallback
    assert chain == [("h264_videotoolbox", "-q:v"), ("h264_videotoolbox", "-b:v"), ("libx264", "-preset")]
    assert select_encoder(EnvReport(videotoolbox_ok=True), "libx264").name == "libx264"
    assert select_encoder(EnvReport(videotoolbox_ok=False), "h264_videotoolbox").name == "libx264"
    with pytest.raises(ValueError):
        select_encoder(EnvReport(), "nvenc")

    # 設定套用：crf／preset、明確的 videotoolbox 位元率
    from smartcut.core.models import EncodeSettings

    settings = EncodeSettings(x264_crf=23, x264_preset="fast", vt_bitrate="8M")
    configured = render_mod._configure(select_encoder(EnvReport(videotoolbox_ok=True)), settings, 2_000_000)
    assert configured.args == ("-c:v", "h264_videotoolbox", "-b:v", "8M", "-profile:v", "high")
    assert configured.fallback.args == ("-c:v", "libx264", "-preset", "fast", "-crf", "23")
    auto = render_mod._configure(select_encoder(EnvReport(videotoolbox_ok=True)), EncodeSettings(), 10_000_000)
    assert auto.args[2] == "-q:v" and auto.fallback.args[3] == "10000000"

    project = make_project(mp4.path, tmp_path)
    ctx = make_ctx(project, mp4.cues, tmp_path)
    copy_spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY)
    re_spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.REENCODE)
    copy_s = estimate_render_seconds(copy_spec, ctx)
    re_s = estimate_render_seconds(re_spec, ctx)
    assert 0 < copy_s < re_s
    ctx.benchmark_speed = 1.0
    assert estimate_render_seconds(re_spec, ctx) == pytest.approx(
        sum(p.src_end_ms - p.src_start_ms for p in re_spec.pieces) / 1000 + 3 * 0.5, abs=1
    )
    speed = render_mod.benchmark_speed(mp4.path, select_encoder(EnvReport()), seconds=2)
    assert speed > 0.5


# ---------------------------------------------------------------------------------------------
# 慢速測試：PCM mov、35 分鐘合成課程影片
# ---------------------------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("encode", [EncodeMode.COPY, EncodeMode.REENCODE])
def test_pcm_mov(pcm_mov: Media, tmp_path: Path, encode: EncodeMode) -> None:
    out = tmp_path / "out"
    spans = gap_spans(pcm_mov.cues, PICKS)
    spec = make_spec(pcm_mov, spans, encode)
    result = render(spec, make_ctx(make_project(pcm_mov.path, out), pcm_mov.cues, out))
    stats = check_output(result, spec, out, pcm_mov, spans)
    print(encode, stats)
    if encode == EncodeMode.COPY:
        assert any("轉成 AAC" in w for w in result.warnings)


@pytest.mark.slow
@pytest.mark.parametrize("encode", [EncodeMode.COPY, EncodeMode.REENCODE])
def test_mkv_reencode_and_copy_sync(mkv: Media, tmp_path: Path, encode: EncodeMode) -> None:
    out = tmp_path / "out"
    spans = gap_spans(mkv.cues, [(1, 3), (5, 7), (10, 12), (15, 17), (19, 20)])
    spec = make_spec(mkv, spans, encode)
    result = render(spec, make_ctx(make_project(mkv.path, out), mkv.cues, out))
    print(encode, check_output(result, spec, out, mkv, spans))


def fixture_media(name: str) -> Path:
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"缺少 {path}，先執行 tests/fixtures/gen/make_all.py")
    return path


def lesson_spans(cues: list[Cue], gop_ms: int, count: int = 20, length_ms: int = 45_000) -> list[tuple[int, int]]:
    """在 35 分鐘裡挑 ``count`` 段，每段約 ``length_ms``，頭尾都在句間空白的中點（空白至少 400ms），
    段與段之間至少隔 ``gop_ms + 2`` 秒（copy 模式才不會因找不到關鍵影格而要合併）。"""
    cuts = [(a.end_ms + b.start_ms) // 2 for a, b in zip(cues, cues[1:]) if b.start_ms - a.end_ms >= 400]
    stride = 2_100_000 // count
    spans: list[tuple[int, int]] = []
    for k in range(count):
        a = next((x for x in cuts if x >= k * stride + 2000), None)
        if a is None:
            break
        b = max((x for x in cuts if a + 10_000 <= x <= a + length_ms), default=None)
        if b is None or (spans and a - spans[-1][1] < gop_ms + 2000):
            continue
        spans.append((a, b))
    return spans


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "gop_ms", "encode"),
    [
        ("lesson_gop1.mp4", 1000, EncodeMode.COPY),
        ("lesson_gop8.mp4", 8000, EncodeMode.COPY),
        ("lesson_pcm.mov", 1000, EncodeMode.COPY),
        ("lesson.mkv", 1000, EncodeMode.COPY),
        ("lesson_gop1.mp4", 1000, EncodeMode.REENCODE),
        ("lesson.mkv", 1000, EncodeMode.REENCODE),
    ],
)
def test_lesson_fixture(name: str, gop_ms: int, encode: EncodeMode, tmp_path: Path) -> None:
    path = fixture_media(name)
    source_cues, _ = read_srt(fixture_media("transcript.srt"))
    cues = [c.model_copy(update={"text": c.id}) for c in source_cues]  # 文字唯一，才能逐句對回來源
    media = Media(path, cues, list_keyframes(path), list_frame_times_us(path) if encode == EncodeMode.REENCODE else [])
    spans = lesson_spans(cues, gop_ms)
    assert len(spans) >= 15
    out = tmp_path / "out"
    spec = make_spec(media, spans, encode, stem="lesson")
    project = make_project(path, out)
    project.media = MediaInfo(duration_ms=2_100_000, fps_num=10, width=640, height=360, vcodec="h264", acodec="aac")
    result = render(spec, make_ctx(project, cues, out))
    assert result.status == RenderStatus.DONE, result.error
    video = Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO))
    data = ffprobe_json(video)
    assert [s["codec_type"] for s in data["streams"]] == ["video", "audio"]

    if encode == EncodeMode.COPY:
        # 和各段實測長度總和比（render 內部 ±2 秒）；和規劃長度的差＝每段固定多出的片尾
        # 每段多出 B-frame 延遲＋片尾 2～3 格（10fps 時約 0.4～0.5 秒），所以只能和實測值比
        assert 0 <= result.duration_error_ms <= 6 * 100 * len(spans)
        mapped_end = max(m.out_offset_ms + m.out_dur_ms for m in result.measured)
        print(f"{name}: 輸出長度 − 實測片段對應的終點 = {result.duration_ms - mapped_end} ms")
        assert abs(result.duration_ms - mapped_end) <= 2000
    else:
        expected_frames = sum(
            bisect_left(media.frames_us, p.src_end_ms * 1000) - bisect_left(media.frames_us, p.src_start_ms * 1000)
            for p in spec.pieces
        )
        assert abs(count_video_packets(video) - expected_frames) <= 1

    speech = Path(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT))
    out_cues, _ = read_srt(speech)
    kept = {c.id for a, b in spans for c in cues if a <= c.start_ms and c.end_ms <= b}
    assert {c.text for c in out_cues} == kept  # 被刪的句子一句都沒有
    by_id = {c.id: c for c in cues}
    sound = audio_onsets(video, noise="-40dB", d=0.1)
    errors = []
    for c in out_cues:
        src = by_id[c.text]
        prev = cues[cues.index(src) - 1] if cues.index(src) else None
        if prev is not None and src.start_ms - prev.end_ms < 200:
            continue  # 首尾相接的句子之間沒有靜音，量不到起點
        errors.append(nearest(sound, c.start_ms / 1000))
    print(
        f"{name} {encode}: {len(spans)} 段, duration_ms={result.duration_ms}, "
        f"duration_error_ms={result.duration_error_ms}, "
        f"字幕同步最大誤差 {max(errors) * 1000:.1f} ms（{len(errors)} 句）"
    )
    assert len(errors) > 100
    assert max(errors) <= SYNC_TOLERANCE_S


# ---------------------------------------------------------------------------------------------
# MeasuredPiece 依段落邊界細分（不需要 ffmpeg；用 contracts/examples 的範例資料）
# ---------------------------------------------------------------------------------------------


def test_subdivide_example_specs(example_project: Project, example_specs: list[RenderSpec]) -> None:
    by_key = {s.key: s for s in example_specs}
    for spec in example_specs:
        for piece in spec.pieces:
            parts = render_mod._subdivide(piece, piece.src_start_ms, piece.src_end_ms, example_project, spec.product)
            assert parts[0][0] == piece.src_start_ms and parts[-1][1] == piece.src_end_ms
            assert all(a[1] == b[0] for a, b in zip(parts, parts[1:]))  # 連續、不重疊
            assert all(a[2] != b[2] for a, b in zip(parts, parts[1:]))  # 相鄰的 labels 不同
            if spec.product == Product.UNIT_CLIPS:
                assert {lab.unit_id for _, _, lab in parts} == {spec.key.split(":")[1]}
            if spec.product == Product.AXIS_CLIPS:
                assert {lab.axis_id for _, _, lab in parts} == {spec.key.split(":")[1]}
            if spec.product == Product.HIGHLIGHTS:
                assert [lab.unit_id for _, _, lab in parts] == [piece.labels.unit_id]

    # 精簡版的一個 Piece 橫跨第三到第九單元（規劃器只在 origin_ids 列了第一段）
    condensed = by_key["condensed"].pieces[2]
    parts = render_mod._subdivide(
        condensed, condensed.src_start_ms, condensed.src_end_ms, example_project, Product.CONDENSED
    )
    units = [lab.unit_id for _, _, lab in parts]
    assert list(dict.fromkeys(units)) == ["U03", "U04", "U05", "U06", "U07", "U08", "U09"]
    # 單元一的第二段橫跨四個細項
    unit1 = by_key["unit:U01"].pieces[1]
    parts = render_mod._subdivide(unit1, unit1.src_start_ms, unit1.src_end_ms, example_project, Product.UNIT_CLIPS)
    assert [lab.item_id for _, _, lab in parts] == ["U01-02", "U01-03", "U01-01", "U01-04"]
    # 主軸短片頭尾只帶到鄰近單元一點點（< 2.5 秒）時不另外分出來
    axis = by_key["axis:A01"].pieces[2]
    parts = render_mod._subdivide(axis, axis.src_start_ms, axis.src_end_ms, example_project, Product.AXIS_CLIPS)
    assert {lab.unit_id for _, _, lab in parts} == {"U09"}
    # 沒有 cutlist 時沿用 Piece 的 labels
    bare = example_project.model_copy(update={"cutlist": None})
    assert render_mod._subdivide(unit1, unit1.src_start_ms, unit1.src_end_ms, bare, Product.UNIT_CLIPS) == [
        (unit1.src_start_ms, unit1.src_end_ms, unit1.labels)
    ]


def test_subdivide_keeps_highlight_axis(example_project: Project) -> None:
    """精華的主軸標題要留到標題字軌；copy 模式合併片段時，每個候選各用自己的主軸。"""
    segments = [s for s in example_project.cutlist.segments if s.axis_ids]
    a = segments[0]
    b = next(s for s in segments if s.axis_ids[0] != a.axis_ids[0])
    base = example_project.highlights.candidates[0]
    first, second = (
        base.model_copy(update={"id": i, "unit_id": s.unit_id, "item_id": s.item_id, "span": s.effective, "user": None})
        for i, s in (("H901", a), ("H902", b))
    )
    example_project.highlights.candidates = [first, second]
    lo, hi = min(a.effective.start_ms, b.effective.start_ms), max(a.effective.end_ms, b.effective.end_ms)
    piece = Piece(
        src_start_ms=lo, src_end_ms=hi, planned_start_ms=lo, origin_ids=["H901", "H902"],
        labels=PieceLabels(axis_id=a.axis_ids[0], unit_id=a.unit_id, item_id=a.item_id),
    )  # fmt: skip
    parts = render_mod._subdivide(piece, lo, hi, example_project, Product.HIGHLIGHTS)
    assert [lab.axis_id for _, _, lab in parts] == [a.axis_ids[0], b.axis_ids[0]]


@pytest.mark.slow
def test_example_specs_on_lesson(
    example_project: Project, example_specs: list[RenderSpec], example_cues, tmp_path: Path
) -> None:
    """contracts/examples 的 RenderSpec（單元、主軸、精簡版 copy；精華重新編碼）套在 35 分鐘合成影片上。"""
    path = fixture_media("lesson_gop1.mp4")
    project = example_project.model_copy(deep=True)
    st = path.stat()  # 範例專案記錄的是別支影片：路徑與來源指紋要一起換，輸出後的來源檢查才有效
    project.inputs.video = VideoInput(
        path=str(path), size=st.st_size, mtime_ns=st.st_mtime_ns, fingerprint=fingerprint(path)
    )
    out = tmp_path / "out"
    limit = 2_100_000
    for spec in example_specs:
        pieces = [
            p.model_copy(update={"src_end_ms": min(p.src_end_ms, limit)}) for p in spec.pieces if p.src_start_ms < limit
        ]
        spec = spec.model_copy(
            update={"pieces": pieces, "expected_duration_ms": sum(p.src_end_ms - p.src_start_ms for p in pieces)}
        )
        result = render(spec, make_ctx(project, example_cues, out, key=spec.key))
        assert result.status == RenderStatus.DONE, (spec.key, result.error)
        video = Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO))
        assert [s["codec_type"] for s in ffprobe_json(video)["streams"]] == ["video", "audio"]
        titles, _ = read_srt(Path(next(f.path for f in result.files if f.kind == FileKind.TITLE_SRT)))
        speech, _ = read_srt(Path(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT)))
        assert titles and speech
        assert speech[-1].end_ms <= result.duration_ms
        units = list(dict.fromkeys(m.labels.unit_id for m in result.measured if m.labels.unit_id))
        print(
            spec.key,
            spec.encode,
            f"{result.duration_ms / 1000:.1f}s",
            "error",
            result.duration_error_ms,
            units,
            len(titles),
            "titles",
        )
        if spec.key == "condensed":
            assert units == ["U01", "U02", "U03", "U04", "U05", "U06", "U07", "U08", "U09", "U10"]


@pytest.mark.slow
@pytest.mark.parametrize("encode", [EncodeMode.COPY, EncodeMode.REENCODE])
def test_mpegts_source(mpegts: Media, tmp_path: Path, encode: EncodeMode) -> None:
    """MPEG-TS（format.start_time 約 1.4 秒、有 B-frame）：媒體時間軸與 dts 啟發式補償都要對。"""
    out = tmp_path / "out"
    spans = gap_spans(mpegts.cues, PICKS)
    spec = make_spec(mpegts, spans, encode)
    result = render(spec, make_ctx(make_project(mpegts.path, out), mpegts.cues, out))
    print(encode, check_output(result, spec, out, mpegts, spans))
    assert not [w for w in result.warnings if "關鍵影格" in w], result.warnings


# ---------------------------------------------------------------------------------------------
# P1：暫存清理與覆寫來源
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["dotdot", "work_link", "key_link", "root"])
def test_unsafe_work_dir_is_never_deleted(mp4: Media, tmp_path: Path, case: str) -> None:
    out, victim = tmp_path / "out", tmp_path / "victim"
    (victim / "condensed").mkdir(parents=True)
    keep = [victim / "keep.txt", victim / "condensed" / "keep.txt"]
    out.mkdir()
    ctx = make_ctx(make_project(mp4.path, out), mp4.cues, out)
    if case == "dotdot":
        ctx.work_dir = out / ".work" / "unit_" / ".." / ".." / ".." / "victim"
    elif case == "work_link":
        (out / ".work").symlink_to(victim, target_is_directory=True)
    elif case == "key_link":
        (out / ".work").mkdir()
        (out / ".work" / "condensed").symlink_to(victim, target_is_directory=True)
    else:
        ctx.work_dir = out / ".work"
        (out / ".work").mkdir()
        keep.append(out / ".work" / "other.txt")
    for path in keep:
        path.write_text("keep")
    result = render(make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY), ctx)
    assert all(path.read_text() == "keep" for path in keep)
    assert result.status == RenderStatus.FAILED and "暫存資料夾" in (result.error or "")


@pytest.mark.parametrize("kind", ["video", "video_link", "srt"])
def test_refuses_to_overwrite_input(mp4: Media, tmp_path: Path, kind: str) -> None:
    out = tmp_path / "out"
    folder = out / "成品"
    folder.mkdir(parents=True)
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY, stem="課程")
    project = make_project(mp4.path, out)
    if kind == "srt":
        target = folder / f"課程{SPEECH_SRT_SUFFIX}"
        target.write_text("原始字幕", encoding="utf-8")
        project.inputs.srt.path = str(target)
    else:
        target = folder / "課程.mp4"
        shutil.copyfile(mp4.path, target)
        project.inputs.video.path = str(target)
        if kind == "video_link":  # 專案記錄的是指向同一個檔案的符號連結，路徑字串不同
            link = tmp_path / "別名.mp4"
            link.symlink_to(target)
            project.inputs.video.path = str(link)
    before = target.read_bytes()
    result = render(spec, make_ctx(project, mp4.cues, out))
    assert target.read_bytes() == before
    assert result.status == RenderStatus.FAILED and "覆寫來源檔" in (result.error or "")
    assert [p.name for p in folder.iterdir()] == [target.name]


def test_input_appearing_during_render_is_not_overwritten(monkeypatch, mp4: Media, tmp_path: Path) -> None:
    """開始時沒有相撞，搬檔前才相撞：一個檔案都不搬。"""
    out = tmp_path / "out"
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY, stem="課程")
    project = make_project(mp4.path, out)
    target = out / "成品" / f"課程{SPEECH_SRT_SUFFIX}"
    project.inputs.srt.path = str(target)
    original = render_mod._Job._verify

    def late(self, *args):
        target.parent.mkdir(parents=True)
        target.write_text("原始字幕", encoding="utf-8")
        return original(self, *args)

    monkeypatch.setattr(render_mod._Job, "_verify", late)
    result = render(spec, make_ctx(project, mp4.cues, out))
    assert result.status == RenderStatus.FAILED and target.read_text(encoding="utf-8") == "原始字幕"
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def _confirmed_render_project(mp4: Media, video: Path, srt: Path, outline: Path, out: Path) -> Project:
    span = Span(start_ms=mp4.cues[1].start_ms - 300, end_ms=mp4.cues[3].end_ms + 300)
    segments = [Segment(id="S0001", unit_id="U01", item_id="U01-01", outline=span, snapped=span)]
    project = make_project(video, out, segments=segments)
    project.inputs.srt.path = str(srt)
    project.inputs.outline.path = str(outline)
    pipeline.load_cues(project)
    review = ReviewState(confirmed_at="2026-12-24T00:00:00+08:00", confirmed_hash=compute_confirm_hash(project))
    return project.model_copy(update={"review": review})


@pytest.mark.parametrize("kind", ["video", "srt", "outline"])
def test_render_all_refuses_input_inside_work_dir(mp4: Media, tmp_path: Path, kind: str) -> None:
    out = tmp_path / "out"
    work = out / ".work"
    work.mkdir(parents=True)
    src = tmp_path / "src"
    src.mkdir()
    video = src / "source.mp4"
    srt = src / "sub.srt"
    outline = src / "outline.docx"
    shutil.copyfile(mp4.path, video)
    write_srt(mp4.cues, srt)
    outline.write_bytes(b"outline-content")

    if kind == "video":
        target = work / "source.mp4"
        video.rename(target)
        video = target
    elif kind == "srt":
        target = work / "sub.srt"
        srt.rename(target)
        srt = target
    else:
        target = work / "outline.docx"
        outline.rename(target)
        outline = target

    before = target.read_bytes()
    project = _confirmed_render_project(mp4, video, srt, outline, out)
    with pytest.raises(ValueError, match="暫存資料夾"):
        pipeline.render_all(project, ["unit:U01"])
    assert target.is_file() and target.read_bytes() == before


def test_render_all_refuses_input_inside_work_dir_different_case(mp4: Media, tmp_path: Path) -> None:
    probe = tmp_path / "case_probe"
    probe.write_text("x")
    if not (tmp_path / "CASE_PROBE").exists():
        pytest.skip("檔案系統區分大小寫")

    out = tmp_path / "out"
    work = out / ".work"
    work.mkdir(parents=True)
    src = tmp_path / "src"
    src.mkdir()
    target = work / "source.mp4"
    srt = src / "sub.srt"
    outline = src / "outline.docx"
    shutil.copyfile(mp4.path, target)
    write_srt(mp4.cues, srt)
    outline.write_bytes(b"outline-content")

    before = target.read_bytes()
    video_upper_work = out / ".WORK" / "source.mp4"
    project = _confirmed_render_project(mp4, video_upper_work, srt, outline, out)
    with pytest.raises(ValueError, match="暫存資料夾"):
        pipeline.render_all(project, ["unit:U01"])
    assert target.is_file() and target.read_bytes() == before


@pytest.mark.parametrize("kind", ["video", "srt", "outline"])
def test_render_all_refuses_input_symlink_into_work_dir(mp4: Media, tmp_path: Path, kind: str) -> None:
    out = tmp_path / "out"
    work = out / ".work"
    work.mkdir(parents=True)
    src = tmp_path / "src"
    src.mkdir()
    video = src / "source.mp4"
    srt = src / "sub.srt"
    outline = src / "outline.docx"
    shutil.copyfile(mp4.path, video)
    write_srt(mp4.cues, srt)
    outline.write_bytes(b"outline-content")

    if kind == "video":
        target = work / "source.mp4"
        video.rename(target)
        link = src / "alias.mp4"
        link.symlink_to(target)
        video = link
    elif kind == "srt":
        target = work / "sub.srt"
        srt.rename(target)
        link = src / "alias.srt"
        link.symlink_to(target)
        srt = link
    else:
        target = work / "outline.docx"
        outline.rename(target)
        link = src / "alias.docx"
        link.symlink_to(target)
        outline = link

    before = target.read_bytes()
    project = _confirmed_render_project(mp4, video, srt, outline, out)
    with pytest.raises(ValueError, match="暫存資料夾"):
        pipeline.render_all(project, ["unit:U01"])
    assert target.is_file() and target.read_bytes() == before
    assert link.is_symlink()


@pytest.mark.parametrize("where", ["outside", "output_dir"])
def test_render_all_allows_input_outside_work_dir(mp4: Media, tmp_path: Path, where: str) -> None:
    out = tmp_path / "out"
    src = tmp_path / "src" if where == "outside" else out
    src.mkdir(parents=True, exist_ok=True)
    video = src / "source.mp4"
    srt = src / "sub.srt"
    outline = src / "outline.docx"
    shutil.copyfile(mp4.path, video)
    write_srt(mp4.cues, srt)
    outline.write_bytes(b"outline-content")
    before = (video.read_bytes(), srt.read_bytes(), outline.read_bytes())

    project = _confirmed_render_project(mp4, video, srt, outline, out)
    results = pipeline.render_all(project, ["unit:U01"])
    assert [r.status for r in results] == [RenderStatus.DONE], [r.error for r in results]
    assert (video.read_bytes(), srt.read_bytes(), outline.read_bytes()) == before
    assert not (out / ".work").exists()


# ---------------------------------------------------------------------------------------------
# open-GOP 來源：起點落在關鍵影格的先行影格時，不可以少格
# ---------------------------------------------------------------------------------------------

OPEN_GOP = 28


def has_encoder(name: str) -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return re.search(rf"\s{name}\s", out) is not None


def make_open_gop(path: Path, vcodec: str, vfr: bool = False) -> Media:
    """open-GOP 短片。每格是純色，亮度隨影格編號變化（35 格一輪），所以從輸出可以認出是來源的哪一格。"""
    params = f"open-gop=1:keyint={OPEN_GOP}:min-keyint={OPEN_GOP}:scenecut=0:bframes=4:b-adapt=0"
    drop = ",select='not(eq(mod(n,7),3))'" if vfr else ""
    ff(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=12", "-f", "lavfi", "-i", "sine=440:r=48000:d=12",
        "-vf", f"geq=lum='20+6*mod(N,35)':cb=128:cr=128{drop}", *(["-fps_mode", "vfr"] if vfr else []),
        "-c:v", vcodec, "-preset", "ultrafast" if vcodec == "libx265" else "veryfast",
        *(["-x265-params", f"log-level=error:{params}", "-tag:v", "hvc1"] if vcodec == "libx265"
          else ["-x264-params", params]),
        "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
    )  # fmt: skip
    return Media(path, [], list_keyframes(path), list_frame_times_us(path))


def frame_levels(path: Path) -> list[int]:
    """每一格的亮度（一格一個 byte）。"""
    return list(subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough",
         "-vf", "scale=1:1", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
        check=True, capture_output=True,
    ).stdout)  # fmt: skip


@pytest.mark.parametrize(
    ("vcodec", "vfr", "encoder"),
    [
        ("libx265", False, VideoEncoder.LIBX264),
        ("libx265", False, VideoEncoder.H264_VIDEOTOOLBOX),
        ("libx265", True, VideoEncoder.LIBX264),
        ("libx264", False, VideoEncoder.LIBX264),
    ],
)
def test_open_gop_reencode_keeps_every_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vcodec: str, vfr: bool, encoder: VideoEncoder
) -> None:
    if not has_encoder(vcodec):
        pytest.skip(f"ffmpeg 沒有 {vcodec}")
    if encoder == VideoEncoder.H264_VIDEOTOOLBOX and not hardware_encode_works():
        pytest.skip("沒有可用的 videotoolbox")
    media = make_open_gop(tmp_path / "open_gop.mp4", vcodec, vfr)
    frames, total = media.frames_us, len(media.frames_us)
    keys = [bisect_left(frames, k * 1000 - 500) for k in media.keyframes]
    # 影片開頭、起點不到 16 格、關鍵影格前 0–4 格、片尾
    ranges = [(0, 6), (9, 19), *((keys[n + 1] - n, keys[n + 1] - n + 20) for n in range(5)), (total - 10, total)]
    spans = [(frames[a] // 1000, frames[b] // 1000 if b < total else frames[-1] // 1000 + 34) for a, b in ranges]

    pieces: list[tuple[int, int | None]] = []  # 每段（預期格數, 實際格數）
    real = render_mod._Job._encode_all

    def spy(self, *args):
        cuts = real(self, *args)
        pieces[:] = [(c.frames, c.m.v_frames) for c in cuts]
        return cuts

    monkeypatch.setattr(render_mod._Job, "_encode_all", spy)
    out = tmp_path / "out"
    spec = make_spec(media, spans, EncodeMode.REENCODE)
    result = render(spec, make_ctx(make_project(media.path, out, encode__video_encoder=encoder), [], out))

    assert result.status == RenderStatus.DONE, result.error
    assert result.encoder == encoder.value
    assert pieces == [(b - a, b - a) for a, b in ranges]
    video = Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO))
    assert count_video_packets(video) == sum(b - a for a, b in ranges)
    # 只比格數不夠：開頭少一格、結尾多一格時格數相同，所以逐格比對內容
    source, got = frame_levels(media.path), frame_levels(video)
    want = [source[i] for a, b in ranges for i in range(a, b)]
    assert len(got) == len(want)
    assert [i for i, (x, y) in enumerate(zip(got, want)) if abs(x - y) > 3] == []


@pytest.mark.parametrize(("frames", "ok"), [(98, False), (99, True), (100, True), (101, True), (102, False)])
def test_reencode_frame_tolerance_is_one(mp4: Media, tmp_path: Path, frames: int, ok: bool) -> None:
    """總格數的容許誤差維持 ±1 格。"""
    spec = make_spec(mp4, [(0, 3337)], EncodeMode.REENCODE)
    job = render_mod._Job(spec, make_ctx(make_project(mp4.path, tmp_path), [], tmp_path), None, None)
    cut = render_mod._Cut(spec.pieces[0], tmp_path / "p001.mp4", 0, 0, 3_337_000, frames=100)
    final = render_mod._Measured(3_337_000, 0, 3_337_000, frames, n_video=1, n_audio=1, n_other=0)
    assert (job._verify([cut], final, True)[2] is None) is ok


def test_reencode_mapping_keeps_the_end_of_each_piece(mp4: Media, tmp_path: Path) -> None:
    """最終影片的起始偏移只影響位置，不可以縮短每一段的字幕範圍。"""
    spec = make_spec(mp4, [(0, 1000), (1000, 2000)], EncodeMode.REENCODE)
    job = render_mod._Job(spec, make_ctx(make_project(mp4.path, tmp_path), [], tmp_path), None, None)
    piece = render_mod._Measured(1_000_000, 0, 1_000_000, 30, n_video=1, n_audio=1, n_other=0)
    cuts = [
        render_mod._Cut(p, tmp_path / "p.mp4", p.src_start_ms * 1000, p.src_start_ms * 1000, p.src_end_ms * 1000, frames=30, m=piece)
        for p in spec.pieces
    ]
    final = render_mod._Measured(2_067_000, 67_000, 2_000_000, 60, n_video=1, n_audio=1, n_other=0)
    _, speech = job._mappings(cuts, final)
    assert [(s.src_start_ms, s.src_end_ms, s.out_offset_ms) for s in speech] == [(0, 1000, 67), (1000, 2000, 1067)]


# ---------------------------------------------------------------------------------------------
# 99 段上限、輸出檔保護、孤兒段落、舊 ASS、封面圖
# ---------------------------------------------------------------------------------------------


def test_copy_with_more_than_98_pieces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每段一個 ``between()``：超過 98 項的一長串相加 ffmpeg 解析不了。"""
    video = tmp_path / "long.mp4"
    ff(
        "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=112", "-f", "lavfi", "-i", "sine=440:r=48000:d=112",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-bf", "2", "-b_strategy", "0",
        "-c:a", "aac", "-b:a", "64k", str(video),
    )  # fmt: skip
    media = Media(video, [], list_keyframes(video), [])
    filters: list[list[str]] = []
    real = render_mod._Job._lead_audio_filter

    def spy(self, *args):
        filters.append(real(self, *args))
        return filters[-1]

    monkeypatch.setattr(render_mod._Job, "_lead_audio_filter", spy)
    out = tmp_path / "out"
    spec = make_spec(media, [(k * 1000, k * 1000 + 500) for k in range(110)], EncodeMode.COPY)
    result = render(spec, make_ctx(make_project(video, out), [], out))
    assert filters and filters[0][1].count("between(") >= 99
    assert result.status == RenderStatus.DONE, result.error


@pytest.mark.parametrize("count", [1, 2, 3, 98, 99, 220])
def test_balanced_sum(count: int) -> None:
    terms = [f"x{i}" for i in range(count)]
    expr = render_mod._balanced_sum(terms)
    assert re.findall(r"x\d+", expr) == terms and expr.count("+") == count - 1
    depth = deepest = 0
    for ch in expr:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        deepest = max(deepest, depth)
    assert depth == 0 and deepest <= 9


def test_source_video_maps_skip_cover_art(
    mp4: Media, mpegts: Media, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``0:v:0`` 可能選到封面圖；所有讀來源的指令都要用 ``0:V:0``。"""
    calls: list[list[str]] = []
    real = render_mod.run_ffmpeg

    def spy(args, *rest, **kwargs):
        calls.append(list(args))
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(render_mod, "run_ffmpeg", spy)

    def source_maps() -> list[str]:
        """每個讀來源的 ffmpeg 指令的第一個 ``-map``（串接指令除外）。"""
        maps = [a[a.index("-map") + 1] for a in calls if "concat" not in a]
        calls.clear()
        return maps

    for name, media, encode, expected in (
        ("remux", mpegts, EncodeMode.COPY, 2),  # 轉容器一次＋切一段
        ("copy", mp4, EncodeMode.COPY, 1),
        ("reencode", mp4, EncodeMode.REENCODE, 1),
    ):
        out = tmp_path / name
        project = make_project(media.path, out, encode__video_encoder=VideoEncoder.LIBX264)
        result = render(make_spec(media, gap_spans(media.cues, [(1, 3)]), encode), make_ctx(project, media.cues, out))
        assert result.status == RenderStatus.DONE, result.error
        assert source_maps() == ["0:V:0"] * expected, name
    render_mod.benchmark_speed(mp4.path, select_encoder(EnvReport()), seconds=1)
    assert source_maps() == ["0:V:0"]


@pytest.mark.parametrize("kind", ["video", "srt"])
def test_failed_name_never_overwrites_input(
    mp4: Media, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """驗證未通過時改用的檔名剛好是來源檔：一個檔案都不搬。"""
    out = tmp_path / "out"
    folder = out / "成品"
    folder.mkdir(parents=True)
    project = make_project(mp4.path, out)
    if kind == "video":
        target = folder / f"課程{render_mod.FAILED_SUFFIX}.mp4"
        shutil.copyfile(mp4.path, target)
        project.inputs.video.path = str(target)
    else:
        target = folder / f"課程{render_mod.FAILED_SUFFIX}{SPEECH_SRT_SUFFIX}"
        target.write_text("原始字幕", encoding="utf-8")
        project.inputs.srt.path = str(target)
    before = target.read_bytes()
    monkeypatch.setattr(render_mod._Job, "_verify", lambda self, *args: (0, 0, "測試用的失敗"))
    spec = make_spec(mp4, gap_spans(mp4.cues, PICKS), EncodeMode.COPY, stem="課程")
    result = render(spec, make_ctx(project, mp4.cues, out))
    assert target.read_bytes() == before
    assert result.status == RenderStatus.FAILED and "覆寫來源檔" in (result.error or "")
    assert [p.name for p in folder.iterdir()] == [target.name]


def test_orphan_segment_does_not_label_pieces(mp4: Media, tmp_path: Path) -> None:
    whole = Span(start_ms=0, end_ms=20_000)
    middle = Span(start_ms=5_000, end_ms=12_000)
    segments = [
        Segment(id="S0001", unit_id="U01", item_id="U01-01", outline=whole, snapped=whole),
        Segment(id="S0002", unit_id="U02", item_id="U02-01", outline=middle, snapped=middle, flags=[Flag.ORPHAN]),
    ]
    project = make_project(mp4.path, tmp_path, segments=segments)
    for origins in (["S0001"], ["S0001", "S0002"]):
        piece = Piece(
            src_start_ms=0, src_end_ms=20_000, planned_start_ms=0, origin_ids=origins,
            labels=PieceLabels(unit_id="U01", item_id="U01-01"),
        )  # fmt: skip
        spans = render_mod._label_spans(piece, project, Product.CONDENSED)
        assert [lab.unit_id for _, _, lab, _ in spans] == ["U01"]
        parts = render_mod._subdivide(piece, 0, 20_000, project, Product.CONDENSED)
        assert [lab.unit_id for _, _, lab in parts] == ["U01"]


@pytest.mark.parametrize("ass", [False, True])
def test_stale_ass_is_reported_not_deleted(mp4: Media, tmp_path: Path, ass: bool) -> None:
    out = tmp_path / "out"
    old = out / "成品" / "課程.ass"
    old.parent.mkdir(parents=True)
    old.write_text("舊的 ASS", encoding="utf-8")
    spec = make_spec(mp4, gap_spans(mp4.cues, [(1, 3)]), EncodeMode.COPY, stem="課程", ass=ass)
    result = render(spec, make_ctx(make_project(mp4.path, out), mp4.cues, out))
    assert result.status == RenderStatus.DONE, result.error
    warned = [w for w in result.warnings if "課程.ass" in w]
    if ass:
        assert not warned
    else:
        assert warned and old.read_text(encoding="utf-8") == "舊的 ASS"
