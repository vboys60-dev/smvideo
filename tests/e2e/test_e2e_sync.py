"""驗收 5 的畫面／聲音／字幕同步：40 秒的「標記」影片走完整管線（PLAN 風險 R2）。

合成課程影片的畫面沒有和語音對應的標記，這裡另外用左上角白色方塊＋同時的嗶聲（方法同 T23），
涵蓋 GOP 2 秒與 8 秒的 mp4、PCM mov、mkv；copy 與重新編碼。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from smartcut.core import cutlist as cutlist_mod
from smartcut.core import pipeline, project_io
from smartcut.core.models import (
    Cue,
    EncodeMode,
    FileKind,
    GapDecision,
    Product,
    Project,
    RemovalAddOp,
    RemovalCreate,
    RenderStatus,
    ReviewState,
    Span,
)
from smartcut.core.srt import read_srt, write_srt
from test_pipeline import write_outline
from test_render import audio_onsets, make_marker_media, nearest, video_onsets

pytestmark = [pytest.mark.e2e, pytest.mark.ffmpeg]

AV_S = 0.035  # 畫面標記和嗶聲（約 1 格）
SYNC_S = 0.100  # 驗收 5
KEYS = ["unit:U01", "unit:U03", "condensed"]
AAC = ["-c:a", "aac", "-b:a", "128k"]
SOURCES = {
    "mp4_gop2s": ("課程.mp4", AAC, 60),
    "mp4_gop8s": ("課程.mp4", AAC, 240),
    "pcm_mov": ("課程.mov", ["-c:a", "pcm_s16le"], 60),
    "mkv": ("課程.mkv", AAC, 60),
}
REMOVED = 6  # 手動刪除的那一句（0 起算）
MIN_KEEP_MS = 200  # 標記只有 300ms，正好卡在預設門檻上（mkv 起點差 21ms 就會被捨棄），放寬到 200


@dataclass
class Marked:
    name: str
    project: Project
    cues: list[Cue]


@pytest.fixture(scope="module", params=list(SOURCES))
def marked(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Marked:
    """分析好、審核過（空檔刪除＋手動刪掉一句）的標記影片專案。"""
    filename, acodec, gop = SOURCES[request.param]
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SMARTCUT_HOME", str(tmp_path_factory.mktemp("sync_home")))
        folder = tmp_path_factory.mktemp(f"sync_{request.param}")
        media = make_marker_media(folder / filename, acodec, gop=gop)
        cues = media.cues  # 文字是「第 k 句」，每句唯一
        write_srt(cues, folder / "字幕.srt")
        write_outline(folder / "大綱.docx")
        project = pipeline.create_project(media.path, folder / "字幕.srt", folder / "大綱.docx", folder / "輸出")
        project = pipeline.analyze(project)
    assert project.cutlist is not None
    project.settings.snap.min_cue_keep_ms = MIN_KEEP_MS
    for gap in project.cutlist.gaps:
        gap.decision = GapDecision.DELETE
    span = Span(start_ms=cues[REMOVED - 1].end_ms + 200, end_ms=cues[REMOVED + 1].start_ms - 200)
    project.cutlist = cutlist_mod.apply_edit(project.cutlist, RemovalAddOp(create=RemovalCreate(span=span)))
    return Marked(request.param, project, cues)


@pytest.mark.parametrize("encode", [EncodeMode.COPY, EncodeMode.REENCODE])
def test_picture_sound_and_subtitles_in_sync(
    marked: Marked, encode: EncodeMode, tmp_path: Path, smartcut_home: Path
) -> None:
    project = marked.project.model_copy(deep=True)
    project.output_dir = str(tmp_path / "out")
    for product in Product:
        project.outputs.products[product].encode = encode
    project.review = ReviewState(
        confirmed_at="2026-12-24T00:00:00+08:00", confirmed_hash=project_io.compute_confirm_hash(project)
    )
    specs = {s.key: s for s in pipeline.plan(project)}
    results = pipeline.render_all(project, KEYS)
    assert [r.status for r in results] == [RenderStatus.DONE] * len(KEYS), [r.error for r in results]

    for result in results:
        spec = specs[result.key]
        video = Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO))
        speech = read_srt(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT))[0]
        expected = [
            c.text
            for p in spec.pieces
            for c in marked.cues
            if min(c.end_ms, p.src_end_ms) - max(c.start_ms, p.planned_start_ms) >= MIN_KEEP_MS
        ]
        assert [c.text for c in speech] == expected and speech, result.key

        sound, picture = audio_onsets(video), video_onsets(video)
        # 影片開頭的第一個聲音沒有「靜音結束」事件可量，略過
        for cue in speech:
            if cue.start_ms > 300:
                assert nearest(sound, cue.start_ms / 1000) <= SYNC_S, (result.key, cue, sound)
                assert nearest(picture, cue.start_ms / 1000) <= SYNC_S, (result.key, cue, picture)
        # 片段開頭剛好在標記中間（copy 的 lead-in）時，畫面和聲音都是截斷的，不是真正的標記起點
        starts = [m.out_offset_ms / 1000 for m in result.measured]
        marks = [t for t in picture if t > 0.3 and nearest(starts, t) > 0.2]
        av = [nearest(sound, t) for t in marks]
        assert len(marks) >= len(speech) - 2 * len(spec.pieces)
        assert av and max(av) <= AV_S, (result.key, av)

    condensed = specs["condensed"]
    out_cues = read_srt(next(f.path for f in results[-1].files if f.kind == FileKind.SPEECH_SRT))[0]
    texts = {c.text for c in out_cues}
    if encode == EncodeMode.REENCODE or condensed.copy_ineffective_count == 0:
        assert marked.cues[REMOVED].text not in texts  # 手動刪掉的那一句不見了
    else:
        assert any("刪除未生效" in w for w in condensed.warnings)
    assert {marked.cues[REMOVED - 1].text, marked.cues[REMOVED + 1].text} <= texts
