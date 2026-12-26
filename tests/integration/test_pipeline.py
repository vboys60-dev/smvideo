"""T30 管線與 CLI（PLAN T30 驗收）。

- 快速測試（預設執行）：40 秒的標記影片＋三個單元的小大綱，跑真正的分析、輸出、CLI 與 HTTP 流程。
- 慢速測試（``pytest -m slow tests/integration/test_pipeline.py``）：35 分鐘的合成課程影片跑完整 CLI，
  以及接上真實管線後的伺服器記憶體用量。需要 ``.fixtures_cache/``（``tests/fixtures/gen/make_all.py``）。
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import docx
import httpx
import pytest
from fastapi.testclient import TestClient

from smartcut import cli
from smartcut.core import audio_scan, pipeline
from smartcut.core.cache import cache_for
from smartcut.core.llm.importer import import_result_data
from smartcut.core.llm.schema import CUES_KEY, cue_signature
from smartcut.core.models import (
    CandidateSource,
    Decision,
    EncodeMode,
    FileKind,
    Flag,
    GapDecision,
    HighlightCandidate,
    IssueSeverity,
    LlmTask,
    Product,
    Project,
    RenderResult,
    RenderStatus,
    ReviewState,
    Span,
    StudentItemChoice,
    StudentMode,
    Suggestion,
    SuggestionSource,
    SuggestionStatus,
    SuggestionTask,
    TypoDecision,
)
from smartcut.core.project_io import compute_confirm_hash, load_project, save_project
from smartcut.core.progress import Cancelled, CancelToken, Progress
from smartcut.core.srt import read_srt, write_srt
from smartcut.server import app as app_mod
from test_render import MEDIA_S, audio_onsets, ff, hardware_encode_works, make_marker_media, nearest

pytestmark = pytest.mark.ffmpeg

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(os.environ.get("SMARTCUT_FIXTURES") or REPO / ".fixtures_cache")

TEXTS = [
    "今天先講法服的組成", "法服分成法衣和法帽", "穿法符之前要先洗手", "再來說明派別的差別",
    "不同派別法服的顏色不同", "拜師要準備束脩和帖子", "拜師的帖子要親手寫", "師父收帖之後才算拜師",
    "師承的倫理要記得", "拜師之後不可以隨便改派", "法器要先淨過才能用", "擲杯要連續三次聖杯",
]  # fmt: skip


@pytest.fixture(autouse=True)
def slow_only_when_asked(request: pytest.FixtureRequest) -> None:
    if request.node.get_closest_marker("slow") and "slow" not in (request.config.getoption("-m") or ""):
        pytest.skip("大型影片測試：用 -m slow 執行")


# ---------------------------------------------------------------------------
# 測試素材
# ---------------------------------------------------------------------------


def write_outline(path: Path, first_title: str = "法服的組成與派別") -> None:
    document = docx.Document()
    for line in (
        "小法課程｜學習心智圖大綱",
        "2026 年 12 月 24 日｜測試",
        f"第一單元：{first_title}（00:00:00--00:00:13）",
        "單元核心：法服的組成與派別差異",
        "1. 法服組成（00:00:00--00:00:06）：法衣、法帽與穿戴前的準備",
        "2. 派別差異（00:00:06--00:00:13）：不同派別法服的顏色",
        "第二單元：拜師禮儀（00:00:13--00:00:27）",
        "單元核心：拜師的帖子與師承倫理",
        "1. 拜師準備（00:00:13--00:00:27）：束脩、帖子與師承倫理",
        "第三單元：法器與擲杯（00:00:30--00:00:39）",
        "單元核心：法器使用前要淨過，擲杯要三次聖杯",
        "1. 法器與擲杯（00:00:30--00:00:39）：淨法器與聖杯",
    ):
        document.add_paragraph(line)
    document.save(str(path))


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """影片、字幕、大綱的原始檔（各測試複製一份）。"""
    folder = tmp_path_factory.mktemp("t30_source")
    media = make_marker_media(folder / "課程.mp4", ["-c:a", "aac", "-b:a", "128k"])
    cues = [c.model_copy(update={"text": TEXTS[n % len(TEXTS)]}) for n, c in enumerate(media.cues)]
    write_srt(cues, folder / "字幕.srt")
    write_outline(folder / "大綱.docx")
    return folder


@pytest.fixture
def course(source: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(source, tmp_path / "課程資料夾"))


def new_project(folder: Path, video: str = "課程.mp4") -> Project:
    return pipeline.create_project(folder / video, folder / "字幕.srt", folder / "大綱.docx", folder / "輸出")


@pytest.fixture(scope="module")
def scan_cache(source: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """分析過一次的影片快取：不測掃描本身的測試直接沿用，省下重複解碼與測速。"""
    home = tmp_path_factory.mktemp("t30_cache")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SMARTCUT_HOME", str(home))
        pipeline.analyze(new_project(source))
    return home


@pytest.fixture
def warm(course: Path, scan_cache: Path) -> None:
    shutil.copytree(scan_cache, os.environ["SMARTCUT_HOME"], dirs_exist_ok=True)
    assert cache_for(course / "課程.mp4").get_json("render-speed.json")


@pytest.fixture
def analyzed(course: Path, warm: None) -> Project:
    return pipeline.analyze(new_project(course))


def confirm(project: Project) -> Project:
    review = ReviewState(confirmed_at="2026-12-24T00:00:00+08:00", confirmed_hash=compute_confirm_hash(project))
    return project.model_copy(update={"review": review})


def analyze_args(folder: Path) -> list[str]:
    return ["analyze", str(folder / "課程.mp4"), "--srt", str(folder / "字幕.srt"),
            "--outline", str(folder / "大綱.docx"), "--out", str(folder / "輸出")]  # fmt: skip


@pytest.fixture
def project_file(course: Path, warm: None, capsys: pytest.CaptureFixture[str]) -> Path:
    """用 CLI 分析好的專案檔。"""
    assert cli.main(analyze_args(course)) == cli.EXIT_OK
    capsys.readouterr()
    return course / "輸出" / "project.smartcut.json"


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------


def test_analyze_fills_project_without_touching_input(monkeypatch, course: Path) -> None:
    project = new_project(course)
    project.review = ReviewState(confirmed_at="x", confirmed_hash="y")
    project.settings.silence.min_dur_ms = 1000  # 標記影片的空白約 1.4 秒
    before = project.model_dump()
    received = []
    original = pipeline.build_cutlist

    def spy(outline, cues, media, silences, *args, **kwargs):
        received.append(silences)
        return original(outline, cues, media, silences, *args, **kwargs)

    monkeypatch.setattr(pipeline, "build_cutlist", spy)
    events: list[Progress] = []
    result = pipeline.analyze(project, events.append, CancelToken())

    assert project.model_dump() == before
    assert [u.id for u in result.outline.units] == ["U01", "U02", "U03"]
    assert len(result.cutlist.segments) == 4
    assert result.media.gop_max_ms and result.media.gop_median_ms
    assert result.inputs.video.fingerprint and result.inputs.srt.sha1 and result.inputs.outline.sha1
    assert result.highlights.candidates
    assert result.highlights.order == [c.id for c in result.highlights.candidates if c.selected]
    assert any(t.original.startswith("法符") for t in result.typos)
    assert result.review == ReviewState()
    # 交給 build_cutlist 的是還沒扣 keep_ms 的原始靜音（由它扣，只扣一次）
    raw = audio_scan.load_silence(cache_for(project.inputs.video.path), project.settings.silence)
    assert raw and received == [raw]

    fractions = [e.fraction for e in events]
    assert fractions == sorted(fractions) and fractions[0] == 0 and fractions[-1] == 1
    messages = list(dict.fromkeys(e.message for e in events))
    assert messages[:2] == ["讀取影片資訊", "解析大綱"] and "音訊掃描（波形＋靜音）" in messages


def test_analyze_errors_are_readable(course: Path) -> None:
    project = new_project(course)
    (course / "字幕.srt").write_text("沒有時間碼\n", encoding="utf-8")
    with pytest.raises(ValueError, match="沒有任何可用的字幕"):
        pipeline.analyze(project)
    (course / "大綱.docx").unlink()
    with pytest.raises(FileNotFoundError, match="找不到大綱檔"):
        pipeline.analyze(project)


@pytest.mark.parametrize("message", ["掃描關鍵影格", "音訊掃描（波形＋靜音）", "測試編碼速度"])
def test_analyze_cancel(course: Path, message: str) -> None:
    cancel = CancelToken()

    def on_progress(p: Progress) -> None:
        if p.message == message:
            cancel.cancel()

    with pytest.raises(Cancelled):
        pipeline.analyze(new_project(course), on_progress, cancel)
    assert not (course / "輸出").exists()


def test_cancel_does_not_wait_for_uninterruptible_step() -> None:
    cancel = CancelToken()
    release = threading.Event()
    threading.Timer(0.1, cancel.cancel).start()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        pipeline._interruptible(lambda: release.wait(5), cancel)
    release.set()
    assert time.monotonic() - started < 2
    with pytest.raises(ZeroDivisionError):
        pipeline._interruptible(lambda: 1 // 0, CancelToken())


def test_reanalyze_keeps_user_edits(course: Path, analyzed: Project) -> None:
    project = analyzed.model_copy(deep=True)
    segment = project.cutlist.segments[1]
    segment.user, segment.locked = Span(start_ms=7000, end_ms=12000), True
    project.cutlist.gaps[0].decision = GapDecision.MERGE_PREV
    typo = next(t for t in project.typos if t.original.startswith("法符"))
    typo.decision, typo.fixed_text = TypoDecision.FIXED, "法服"
    unit = project.outline.units[1]
    unit.title, unit.edited = "我改的標題", True
    write_outline(course / "大綱.docx", "新的第一單元標題")  # docx 也換了

    result = pipeline.analyze(project)
    again = next(s for s in result.cutlist.segments if s.id == segment.id)
    assert again.locked and again.user == segment.user
    # 使用者縮小鎖定段落後會多出新的空檔（字幕露出來），所以用空檔範圍找回原來那個，而不是依索引
    original = next(g for g in result.cutlist.gaps if g.span == project.cutlist.gaps[0].span)
    assert original.decision == GapDecision.MERGE_PREV
    assert next(t for t in result.typos if t.id == typo.id).fixed_text == "法服"
    assert [u.title for u in result.outline.units[:2]] == ["新的第一單元標題", "我改的標題"]
    assert result.outline.units[1].edited and not result.outline.units[0].edited
    issue = next(i for i in result.cutlist.issues if i.code == "OUTLINE_SOURCE_CHANGED")
    assert issue.refs == ["U02"] and issue.severity == IssueSeverity.WARN
    assert len({i.id for i in result.cutlist.issues}) == len(result.cutlist.issues)


def test_merge_outline_drops_edited_nodes_missing_from_new_docx(example_project: Project) -> None:
    old = example_project.outline.model_copy(deep=True)
    for nodes in (old.axes, old.units, [i for u in old.units for i in u.items]):
        for node in nodes:
            node.edited = False
    old.units[2].items[1].title, old.units[2].items[1].edited = "改過的細項", True
    old.units[0].title, old.units[0].edited = "改過的單元", True
    new = old.model_copy(deep=True)
    for nodes in (new.units, [i for u in new.units for i in u.items]):
        for node in nodes:
            node.edited = False
    removed = new.units.pop(2)
    merged, ids, adopted = pipeline._merge_outline(old, new, 2_220_000)
    assert ids == [old.units[0].id] and adopted == []
    assert removed.id not in [u.id for u in merged.units]
    assert merged.units[0].title == "改過的單元"
    # 沒有改過任何東西：直接用新的
    old.units[2].items[1].edited = old.units[0].edited = False
    assert pipeline._merge_outline(old, new, None) == (new, [], [])


def edit_outline(course: Path, change) -> None:
    """``change`` 收 docx 各段文字、回傳新的各段文字。"""
    lines = [p.text for p in docx.Document(str(course / "大綱.docx")).paragraphs]
    document = docx.Document()
    for line in change(lines):
        document.add_paragraph(line)
    document.save(str(course / "大綱.docx"))


def add_note(lines: list[str]) -> list[str]:
    at = next(i for i, t in enumerate(lines) if t.startswith("1. 法服組成"))
    return [*lines[: at + 1], "［學生版編註：這段是私下的話，不公開］", *lines[at + 1 :]]


def test_reanalyze_adopts_new_student_note(course: Path, analyzed: Project) -> None:
    project = analyzed.model_copy(deep=True)
    item = project.outline.units[0].items[0]
    assert item.student_note is None
    item.title, item.edited = "我改的細項", True
    project.student.mode = StudentMode.CUT
    project.outputs.student_variant = True
    edit_outline(course, add_note)

    result = pipeline.analyze(project)
    merged = result.outline.units[0].items[0]
    assert merged.title == "我改的細項" and merged.edited
    assert merged.student_note and "私下的話" in merged.student_note
    issue = next(i for i in result.cutlist.issues if i.code == "STUDENT_NOTE_ADOPTED")
    assert issue.refs == [merged.id] and "我改的細項" in issue.message
    specs = {s.key: s for s in pipeline.plan(result)}
    length = {k: sum(p.src_end_ms - p.src_start_ms for p in specs[k].pieces) for k in ("unit:U01", "unit:U01:student")}
    assert length["unit:U01:student"] < length["unit:U01"]


def test_reanalyze_keeps_cleared_student_note_when_docx_unchanged(course: Path, analyzed: Project) -> None:
    edit_outline(course, add_note)
    project = pipeline.analyze(analyzed)
    item = project.outline.units[0].items[0]
    assert item.student_note is not None
    item.student_note, item.edited = None, True  # GUI 清空編註

    result = pipeline.analyze(project)
    assert result.outline.units[0].items[0].student_note is None
    assert "STUDENT_NOTE_ADOPTED" not in {i.code for i in result.cutlist.issues}


@pytest.mark.parametrize("change", ["delete", "move"])
def test_reanalyze_student_cut_keeps_lost_edited_item_cut(
    course: Path, analyzed: Project, change: str
) -> None:
    _check_lost_student_item(course, analyzed, change)


def test_reanalyze_student_cut_keeps_lost_unedited_item_cut(course: Path, analyzed: Project) -> None:
    _check_lost_student_item(course, analyzed, "delete", edited=False)


def test_reanalyze_student_cut_keeps_legacy_lost_item_cut(course: Path, analyzed: Project) -> None:
    _check_lost_student_item(course, analyzed, "delete", legacy_id=True)


def test_reanalyze_student_cut_overrides_stale_keep(course: Path, analyzed: Project) -> None:
    _check_lost_student_item(course, analyzed, "delete", choice=StudentItemChoice.KEEP)


@pytest.mark.parametrize("legacy_id", [False, True])
def test_reanalyze_student_per_item_preserves_keep(course: Path, analyzed: Project, legacy_id: bool) -> None:
    _check_lost_student_item(
        course, analyzed, "delete", legacy_id=legacy_id,
        mode=StudentMode.PER_ITEM, choice=StudentItemChoice.KEEP,
    )


def _check_lost_student_item(
    course: Path, analyzed: Project, change: str, *, legacy_id: bool = False,
    mode: StudentMode = StudentMode.CUT, choice: StudentItemChoice | None = None, edited: bool = True,
) -> None:
    edit_outline(course, add_note)
    project = pipeline.analyze(analyzed)
    item = project.outline.units[0].items[0]
    assert item.student_note is not None
    if edited:
        item.title, item.edited = "我只改了標題", True
    assert item.edited is edited
    original = next(s.effective for s in project.cutlist.segments if s.item_id == item.id)
    if legacy_id:
        old_id = item.id
        item.id, item.no = "U01-91", 91  # 舊版曾把消失的節點放回大綱
        for segment in project.cutlist.segments:
            if segment.item_id == old_id:
                segment.item_id = item.id
    project.student.mode = mode
    project.outputs.student_variant = True
    assert project.student.per_item == {}
    if choice is not None:
        project.student.per_item[item.id] = choice
    cues = pipeline.load_cues(project)
    project.highlights.candidates = [HighlightCandidate(
        id="H900", unit_id="U01",  # 不掛細項：掛在消失的細項上會被取消勾選
        span=Span(start_ms=0, end_ms=39_000), cue_ids=(cues[0].id, cues[-1].id),
        source=CandidateSource.USER, selected=True,
    )]
    project.highlights.order = ["H900"]

    def revise(lines: list[str]) -> list[str]:
        at = next(i for i, t in enumerate(lines) if t.startswith("1. 法服組成"))
        removed = lines[at : at + 2]  # 細項及其學生版編註一起刪除或搬移
        assert "學生版編註" in removed[1]
        remaining = lines[:at] + lines[at + 2 :]
        if change == "move":
            to = next(i for i, t in enumerate(remaining) if t.startswith("第三單元"))
            moved = removed[0].replace("1.", "2.", 1).replace("00:00:00--00:00:06", "00:00:20--00:00:25")
            remaining[to:to] = [moved, removed[1]]  # 搬到第二單元的新時間，舊區間仍須剪掉
        return remaining

    edit_outline(course, revise)
    result = project
    for _ in range(2):
        result = pipeline.analyze(result)
        assert all(i.title != item.title for u in result.outline.units for i in u.items)
        if change == "move":
            assert result.outline.units[1].items[1].student_note is not None
        orphans = [s for s in result.cutlist.segments if s.item_id == "U01-91"]
        assert orphans and all(Flag.ORPHAN in s.flags for s in orphans)
        specs = {s.key: s for s in pipeline.plan(result)}
        students = [s for s in specs.values() if s.student]
        assert {s.product for s in students} >= {Product.UNIT_CLIPS, Product.CONDENSED, Product.HIGHLIGHTS}
        keep = mode == StudentMode.PER_ITEM and choice == StudentItemChoice.KEEP
        if keep:
            for key in ("condensed:student", "highlights:student"):
                assert any(
                    p.src_start_ms < original.end_ms and p.src_end_ms > original.start_ms
                    for p in specs[key].pieces
                ), key
        else:
            for spec in students:
                assert all(
                    p.src_end_ms <= original.start_ms or p.src_start_ms >= original.end_ms
                    for p in spec.pieces
                ), spec.key
        expected = StudentItemChoice.KEEP if keep else StudentItemChoice.CUT
        assert result.student.per_item == {"U01-91": expected}
        # 一般版仍可保留原內容，避免因測試素材本身沒有這段而誤判通過。
        for key in ("condensed", "highlights"):
            assert any(
                p.src_start_ms < original.end_ms and p.src_end_ms > original.start_ms
                for p in specs[key].pieces
            )


@pytest.mark.parametrize("change", ["restore", "move"])
def test_reanalyze_student_keep_applies_after_item_returns(course: Path, analyzed: Project, change: str) -> None:
    """有編註的細項從 Word 刪掉後又放回（原處或別的單元、時間相同），選「保留」要算數。"""
    edit_outline(course, add_note)
    project = pipeline.analyze(analyzed)
    project.student.mode = StudentMode.PER_ITEM
    project.outputs.student_variant = True
    original = next(s.effective for s in project.cutlist.segments if s.item_id == "U01-01")
    block: list[str] = []

    def remove(lines: list[str]) -> list[str]:
        at = next(i for i, t in enumerate(lines) if t.startswith("1. 法服組成"))
        block.extend(lines[at : at + 2])
        return lines[:at] + lines[at + 2 :]

    def put_back(lines: list[str]) -> list[str]:
        if change == "restore":
            at = next(i for i, t in enumerate(lines) if t.startswith("2. 派別差異"))
            return lines[:at] + block + lines[at:]
        at = next(i for i, t in enumerate(lines) if t.startswith("第三單元"))
        return lines[:at] + [block[0].replace("1.", "2.", 1), block[1]] + lines[at:]

    edit_outline(course, remove)
    project = pipeline.analyze(project)
    assert project.student.per_item == {"U01-91": StudentItemChoice.CUT}
    edit_outline(course, put_back)
    project = pipeline.analyze(project)
    back = next(i for u in project.outline.units for i in u.items if i.title == "法服組成")

    def included() -> dict[str, bool]:
        return {
            s.key: any(p.src_start_ms < original.end_ms and p.src_end_ms > original.start_ms for p in s.pieces)
            for s in pipeline.plan(project)
            if s.student
        }

    assert not included()["condensed:student"]  # 還沒選「保留」：照剪
    project.student.per_item[back.id] = StudentItemChoice.KEEP
    unit_key = "unit:U01:student" if change == "restore" else "unit:U02:student"
    result = included()
    assert result[unit_key] and result["condensed:student"]
    for spec in pipeline.plan(project):
        if spec.student and spec.product == Product.HIGHLIGHTS:
            normal = next(s for s in pipeline.plan(project) if s.key == "highlights")
            assert [(p.src_start_ms, p.src_end_ms) for p in spec.pieces] == [(p.src_start_ms, p.src_end_ms) for p in normal.pieces]


def test_reanalyze_unchecks_accepted_highlight_of_deleted_item(course: Path, analyzed: Project) -> None:
    """接受 AI 精華建議 → 從 Word 刪掉該細項 → 重新分析：候選取消勾選、精華不含那段。"""
    project = analyzed.model_copy(deep=True)
    project.highlights.candidates, project.highlights.order = [], []
    cues = pipeline.load_cues(project)
    span = {"start_ms": cues[0].start_ms, "end_ms": cues[0].end_ms}
    project.suggestions = [
        Suggestion(
            id="SG900", source=SuggestionSource.LLM, task=SuggestionTask.HIGHLIGHT, target_id="U01",
            payload={"span": span, "reason": "精彩", CUES_KEY: cue_signature(cues, [], {"span": span})},
        )
    ]  # fmt: skip
    path = course / "輸出" / "project.smartcut.json"
    save_project(project, path)
    headers = {"X-Smartcut-Token": "t"}
    with TestClient(app_mod.create_app(app_mod._make_facade(), "t", 8000), base_url="http://127.0.0.1:8000", headers=headers) as client:
        assert client.post("/api/project/open", json={"path": str(path)}).status_code == 200
        response = client.post("/api/suggestions/SG900/accept")
        assert response.status_code == 200, response.text
        project = client.app.state.server.require().model_copy(deep=True)
    (accepted,) = project.highlights.candidates
    assert accepted.selected and accepted.item_id == "U01-01"

    def overlaps(result: Project) -> bool:
        return any(
            p.src_start_ms < accepted.effective.end_ms and p.src_end_ms > accepted.effective.start_ms
            for s in pipeline.plan(result) if s.product == Product.HIGHLIGHTS for p in s.pieces
        )  # fmt: skip

    assert overlaps(project)
    edit_outline(course, lambda lines: [t for t in lines if not t.startswith("1. 法服組成")])
    result = pipeline.analyze(project)
    assert not next(c for c in result.highlights.candidates if c.id == accepted.id).selected
    assert not overlaps(result)


def test_reanalyze_does_not_revive_deleted_unit(course: Path, analyzed: Project) -> None:
    project = analyzed.model_copy(deep=True)
    unit = project.outline.units[2]
    unit.title, unit.edited = "我改的單元", True
    unit.items[0].title, unit.items[0].edited = "我改的細項", True

    def drop(lines: list[str]) -> list[str]:
        return lines[: next(i for i, t in enumerate(lines) if t.startswith("第三單元"))]

    edit_outline(course, drop)
    result = pipeline.analyze(project)
    assert [u.id for u in result.outline.units] == ["U01", "U02"]
    assert "unit:U91" not in {s.key for s in pipeline.plan(result)}
    orphans = [s for s in result.cutlist.segments if s.unit_id == "U91"]
    assert orphans and all(Flag.ORPHAN in s.flags for s in orphans)
    lost = next(i for i in result.cutlist.issues if i.code == "OUTLINE_NODE_LOST")
    assert "「我改的單元」（你改過）" in lost.message
    assert lost.message.endswith("不會放回大綱，也不會輸出成單元或主軸短片；精簡版仍含這段內容")
    assert "OUTLINE_SOURCE_CHANGED" not in {i.code for i in result.cutlist.issues}

    again = pipeline.analyze(result)
    assert "OUTLINE_NODE_LOST" not in {i.code for i in again.cutlist.issues}
    assert [u.id for u in again.outline.units] == ["U01", "U02"]


@pytest.mark.parametrize("legacy_id", [False, True])
def test_reanalyze_unchecks_manual_highlights_of_lost_unit(course: Path, analyzed: Project, legacy_id: bool) -> None:
    """legacy_id：單元本來就是 91 號，再消失時 ID 全沒變，走提早返回那條路徑。"""
    project = analyzed.model_copy(deep=True)
    unit_id = "U03"
    if legacy_id:
        unit_id, unit = "U91", project.outline.units[2]
        unit.id, unit.no, unit.items[0].id = "U91", 91, "U91-01"
        for segment in project.cutlist.segments:
            if segment.unit_id == "U03":
                segment.unit_id, segment.item_id = "U91", "U91-01"
    cues = pipeline.load_cues(project)

    def candidate(number: int, start: int, **extra) -> HighlightCandidate:
        return HighlightCandidate(
            id=f"H90{number}", unit_id=unit_id, span=Span(start_ms=start, end_ms=start + 2000),
            cue_ids=(cues[0].id, cues[0].id), selected=True, **extra,
        )  # fmt: skip

    mine = [
        candidate(1, 30_000, source=CandidateSource.USER),
        candidate(2, 33_000, source=CandidateSource.LLM),
        candidate(3, 36_000, user=Span(start_ms=36_000, end_ms=38_500)),
    ]
    project.highlights.candidates = mine
    project.highlights.order = [c.id for c in mine]
    edit_outline(course, lambda lines: lines[: next(i for i, t in enumerate(lines) if t.startswith("第三單元"))])

    def exported(result: Project) -> set[str]:
        return {
            c.id
            for spec in pipeline.plan(result)
            if spec.product == Product.HIGHLIGHTS
            for p in spec.pieces
            for c in mine
            if p.src_start_ms < c.effective.end_ms and p.src_end_ms > c.effective.start_ms
        }

    result = pipeline.analyze(project)
    kept = {c.id: c for c in result.highlights.candidates}
    assert all(not kept[c.id].selected for c in mine)
    assert not set(result.highlights.order) & {c.id for c in mine}
    assert not exported(result)
    lost = next(i for i in result.cutlist.issues if i.code == "OUTLINE_NODE_LOST")
    assert lost.message.endswith("相關精華已取消勾選")

    for c in mine:
        kept[c.id].selected = True  # 手動勾回
    assert exported(result) == {c.id for c in mine}
    again = pipeline.analyze(result)  # 只在節點消失的當次取消
    assert all(c.selected for c in again.highlights.candidates if c.id in kept and c.id.startswith("H90"))
    assert exported(again) == {c.id for c in mine}


def test_reanalyze_drops_stale_suggestions(course: Path, analyzed: Project) -> None:
    project = analyzed.model_copy(deep=True)
    cues = pipeline.load_cues(project)
    cue = next(c for c in cues if "洗手" in c.text)
    data = {"task": "typos", "items": [{
        "cue_id": cue.id, "original": "洗手", "suggestion": "淨手", "reason": "測試",
        "evidence_cue_ids": [cue.id], "confidence": 0.7,
    }]}  # fmt: skip

    def imported(target: Project) -> Suggestion:
        report = import_result_data(target, LlmTask.TYPOS, data)
        assert len(report.accepted) == 1, report.rejected
        return report.accepted[0]

    signed = imported(project)
    other = {**signed.payload, "suggestion": "別詞"}  # 其他幾筆內容不同，重新匯入時不算重複
    unsigned = {k: v for k, v in other.items() if k != CUES_KEY}

    def variant(sid: str, **update) -> Suggestion:
        return signed.model_copy(update={"id": sid, **update})

    project.suggestions = [
        signed,
        variant("SG101", payload=unsigned),
        variant("SG102", status=SuggestionStatus.ACCEPTED, payload=other),
        variant("SG103", status=SuggestionStatus.REJECTED, payload=unsigned),
        variant("SG104", source=SuggestionSource.HEURISTIC, payload=unsigned),
    ]

    same = pipeline.analyze(project)  # 字幕沒變：有簽章的保留，沒有簽章的移除
    assert [s.id for s in same.suggestions] == [signed.id, "SG102", "SG103", "SG104"]
    issue = next(i for i in same.cutlist.issues if i.code == "SUGGESTION_STALE")
    assert issue.severity == IssueSeverity.WARN and "1 筆舊版匯入" in issue.message
    assert "字幕內容已變更" not in issue.message
    assert not import_result_data(same, LlmTask.TYPOS, data).accepted  # 還在就算重複

    write_srt([c.model_copy(update={"start_ms": c.start_ms + 500, "end_ms": c.end_ms + 500}) for c in cues], course / "字幕.srt")
    pipeline.load_cues(project)  # sha1 先被更新也一樣要移除
    moved = pipeline.analyze(project)
    assert [s.id for s in moved.suggestions] == ["SG102", "SG103", "SG104"]
    message = next(i for i in moved.cutlist.issues if i.code == "SUGGESTION_STALE").message
    assert "字幕內容已變更，1 筆未處理的 AI 建議已移除" in message
    assert "1 筆舊版匯入的 AI 建議無法確認" in message and message.endswith("需要的話請重新執行 AI 分析。")

    imported(moved)  # 移除的那筆可以重新匯入


def test_merge_typos_drops_decisions_that_no_longer_match(analyzed: Project, course: Path) -> None:
    cues = pipeline.load_cues(analyzed)
    typo = next(t for t in analyzed.typos if t.original.startswith("法符"))
    decided = typo.model_copy(update={"decision": TypoDecision.IGNORED})
    merged, dropped = pipeline._merge_typos([decided], analyzed.typos, cues)
    assert dropped == 0 and len(merged) == len(analyzed.typos)
    assert next(t for t in merged if t.id == typo.id).decision == TypoDecision.IGNORED
    changed = [c.model_copy(update={"text": "完全不同的內容"}) for c in cues]
    assert pipeline._merge_typos([decided], [], changed) == ([], 1)


# ---------------------------------------------------------------------------
# 精華候選
# ---------------------------------------------------------------------------


def test_highlights_respect_selection_and_snap(monkeypatch, example_project: Project, example_cues) -> None:
    calls = []
    original = pipeline.build_highlight_candidates

    def spy(outline, cutlist, cues, settings, snap=None):
        calls.append((cutlist, snap))
        return original(outline, cutlist, cues, settings, snap)

    monkeypatch.setattr(pipeline, "build_highlight_candidates", spy)
    example_project.highlights.candidates, example_project.highlights.order = [], []
    example_project.selections.highlights = {"U01": False, "U02-01": False}
    state = pipeline.merge_highlights(example_project, example_cues)
    cutlist, snap = calls[0]
    assert snap == example_project.settings.snap
    assert all(s.unit_id != "U01" and s.item_id != "U02-01" for s in cutlist.segments)
    assert state.candidates and all(c.unit_id != "U01" for c in state.candidates)
    assert [c.id for c in state.candidates] == [f"H{n:03d}" for n in range(1, len(state.candidates) + 1)]


def test_highlights_regenerate_keeps_user_work(example_project: Project, example_cues) -> None:
    project = example_project
    project.highlights.candidates, project.highlights.order = [], []
    project.highlights = pipeline.merge_highlights(project, example_cues)
    first, second, third = project.highlights.candidates[:3]
    first.user = Span(start_ms=first.span.start_ms + 1000, end_ms=first.span.end_ms)
    second.selected = not second.selected
    mine = HighlightCandidate(id="H900", unit_id="U05", span=Span(start_ms=1_000_000, end_ms=1_030_000),
                              cue_ids=("C0001", "C0002"), source=CandidateSource.USER, selected=True)  # fmt: skip
    project.highlights.candidates.append(mine)

    state = pipeline.merge_highlights(project, example_cues)
    by_id = {c.id: c for c in state.candidates}
    assert len(by_id) == len(state.candidates)
    assert by_id[first.id].user == first.user
    assert by_id[second.id].selected == second.selected and by_id[third.id].selected == third.selected
    assert by_id["H900"].selected and by_id["H900"].cue_ids != ("C0001", "C0002")  # 依字幕重新填
    assert set(state.order) == {c.id for c in state.candidates if c.selected}
    assert state.order == sorted(state.order, key=lambda i: by_id[i].effective.start_ms)  # 沒排過：依時間

    # 使用者排過順序：保留
    project.highlights = state.model_copy(update={"order": list(reversed(state.order))})
    assert pipeline.merge_highlights(project, example_cues).order == list(reversed(state.order))


# ---------------------------------------------------------------------------
# 字幕、規劃、峰值
# ---------------------------------------------------------------------------


def test_load_cues_tracks_srt_changes(course: Path, analyzed: Project) -> None:
    cues = pipeline.load_cues(analyzed)
    before = analyzed.inputs.srt.model_copy()
    assert pipeline.load_cues(analyzed) == cues and analyzed.inputs.srt == before
    project = confirm(analyzed)
    write_srt(cues[:-1], course / "字幕.srt")
    with pytest.raises(pipeline.ConfirmRequired):
        pipeline.render_all(project)
    assert project.inputs.srt == before  # render_all 不修改輸入
    assert len(pipeline.load_cues(project)) == len(cues) - 1
    assert project.inputs.srt.sha1 != before.sha1 and not pipeline.is_confirmed(project)


def test_plan_uses_keyframes_and_measured_speed(analyzed: Project) -> None:
    specs = pipeline.plan(analyzed)
    assert {s.key for s in specs} == {"unit:U01", "unit:U02", "unit:U03", "condensed", "highlights"}
    keyframes = set(pipeline.keyframes_mod.list_keyframes(analyzed.inputs.video.path))
    for spec in specs:
        assert spec.est_seconds and spec.est_seconds > 0
        if spec.encode == EncodeMode.COPY:
            assert all(p.src_start_ms in keyframes for p in spec.pieces)
            assert not any("沒有關鍵影格資料" in w for w in spec.warnings)

    cache = cache_for(analyzed.inputs.video.path)
    preferred = "h264_videotoolbox" if hardware_encode_works() else "libx264"  # 依實際硬體可用性決定預期值，不用被測函式
    assert cache.get_json("render-speed.json")[preferred] > 0

    def highlights_at(speed: float):
        cache.put_json("render-speed.json", {preferred: speed})
        return next(s for s in pipeline.plan(analyzed) if s.key == "highlights")

    slow, fast = highlights_at(0.5), highlights_at(5.0)
    assert slow.est_seconds > slow.expected_duration_ms / 1000 / 0.5
    assert 0 < fast.est_seconds < slow.est_seconds


def test_plan_without_analysis_or_video(course: Path, analyzed: Project) -> None:
    with pytest.raises(ValueError, match="尚未分析"):
        pipeline.plan(new_project(course))
    (course / "課程.mp4").unlink()
    specs = pipeline.plan(analyzed)
    assert any("沒有關鍵影格資料" in w for s in specs for w in s.warnings)


def test_peaks_progress_cancel_and_cache(course: Path) -> None:
    facade, project = pipeline.DefaultFacade(), new_project(course)
    cancel = CancelToken()
    cancel.cancel()
    with pytest.raises(Cancelled):
        facade.peaks(project, None, cancel)
    events: list[Progress] = []
    peaks = facade.peaks(project, events.append, CancelToken())
    assert events[-1].fraction == 1 and len(peaks.read(100)) == pytest.approx(MEDIA_S * 100, abs=5)
    assert audio_scan.load_peaks(cache_for(project.inputs.video.path)) == peaks
    assert facade.peaks(project) == peaks  # 伺服器目前的呼叫方式（沒有進度與取消）


def test_peaks_waits_for_running_scan(monkeypatch, course: Path) -> None:
    """分析正在掃描音訊時，峰值工作等它寫完快取，不再解碼一次；等待中也能取消。"""
    project, facade = new_project(course), pipeline.DefaultFacade()
    calls = []
    original = pipeline.scan_audio

    def counted(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(pipeline, "scan_audio", counted)
    cache = cache_for(project.inputs.video.path)
    results = []
    with pipeline._exclusive_scan(cache, None):
        cancel = CancelToken()
        threading.Timer(0.2, cancel.cancel).start()
        with pytest.raises(Cancelled):
            facade.peaks(project, None, cancel)
        thread = threading.Thread(target=lambda: results.append(facade.peaks(project)))
        thread.start()
        original(project.inputs.video.path, project.settings.silence, cache)
    thread.join(20)
    assert results and not calls


# ---------------------------------------------------------------------------
# 輸出
# ---------------------------------------------------------------------------


def test_render_all_requires_confirmation(analyzed: Project) -> None:
    with pytest.raises(pipeline.ConfirmRequired):
        pipeline.render_all(analyzed)
    confirmed = confirm(analyzed)
    with pytest.raises(ValueError, match="沒有這些輸出項目：unit:U99"):
        pipeline.render_all(confirmed, ["unit:U01", "unit:U99"])
    confirmed.settings.title_track.first_n_ms = 1  # 確認後又改
    with pytest.raises(pipeline.ConfirmRequired):
        pipeline.render_all(confirmed)


def test_render_progress_failure_and_summaries(monkeypatch, course: Path, analyzed: Project) -> None:
    original = pipeline.render

    def flaky(spec, ctx, on_progress, cancel):
        assert ctx.work_dir.name == spec.key.replace(":", "_")
        assert ctx.work_dir.parent.parent == course / "輸出" / ".work"
        assert ctx.work_dir.parent.name.startswith("smartcut-")
        if spec.key == "unit:U02":
            return RenderResult(key=spec.key, status=RenderStatus.FAILED, error="磁碟已滿")
        return original(spec, ctx, on_progress, cancel)

    monkeypatch.setattr(pipeline, "render", flaky)
    (course / "輸出" / "cutlist.csv").mkdir(parents=True)  # 寫不進去的檔案只加警告
    events: list[Progress] = []
    results = pipeline.render_all(confirm(analyzed), ["condensed", "unit:U02", "unit:U01"], events.append)
    assert [(r.key, r.status) for r in results] == [
        ("unit:U01", "done"), ("unit:U02", "failed"), ("condensed", "done")]  # fmt: skip
    per_key: dict[str, list[float]] = {}
    for event in events:
        assert event.key is not None  # 有 key 時是該支的比例
        per_key.setdefault(event.key, []).append(event.fraction)
    assert set(per_key) == {"unit:U01", "condensed"}
    assert all(v == sorted(v) and v[-1] == 1 for v in per_key.values())
    kinds = [f.kind for f in results[-1].files]
    assert {FileKind.CHAPTERS, FileKind.REPORT, FileKind.CUTLIST_JSON} <= set(kinds)
    assert FileKind.CUTLIST_CSV not in kinds and any("無法寫入 cutlist.csv" in w for w in results[-1].warnings)
    assert not (course / "輸出" / ".work").exists()


def test_partial_render_keeps_condensed_chapters(course: Path, analyzed: Project) -> None:
    project = confirm(analyzed)
    chapters = course / "輸出" / "chapters.txt"
    project.last_render = pipeline.render_all(project, ["condensed"])
    text = chapters.read_text(encoding="utf-8")
    assert "【精簡版】" in text
    pipeline.render_all(project, ["unit:U01"])  # last_render 還有精簡版
    assert chapters.read_text(encoding="utf-8") == text
    project.last_render = []
    pipeline.render_all(project, ["unit:U02"])  # 沒有實測值：保留原檔
    assert chapters.read_text(encoding="utf-8") == text


def test_render_cancel_returns_partial_results(course: Path, analyzed: Project) -> None:
    cancel = CancelToken()

    def on_progress(p: Progress) -> None:
        if p.key == "unit:U02":
            cancel.cancel()

    results = pipeline.render_all(confirm(analyzed), None, on_progress, cancel)
    assert [r.status for r in results] == ["done"] + ["cancelled"] * 4
    assert not (course / "輸出" / ".work").exists()
    assert len(list((course / "輸出").rglob("*.mp4"))) == 1


def test_mpegts_source_is_converted_once(monkeypatch, course: Path) -> None:
    ff("-i", str(course / "課程.mp4"), "-c", "copy", str(course / "課程.ts"))
    project = confirm(pipeline.analyze(new_project(course, "課程.ts")))
    converted = []
    original = pipeline.run_ffmpeg
    monkeypatch.setattr(pipeline, "run_ffmpeg", lambda *a, **k: converted.append(1) or original(*a, **k))
    specs = {s.key: s for s in pipeline.plan(project)}
    results = pipeline.render_all(project, ["unit:U01", "unit:U03", "condensed"])
    assert [r.status for r in results] == ["done"] * 3, [r.error for r in results]
    assert converted == [1]
    assert not any("無損轉成" in w for r in results for w in r.warnings)  # 渲染器沒有各自再轉
    for result in results:
        assert abs(result.duration_ms - specs[result.key].expected_duration_ms) < 1500
        onsets = audio_onsets(Path(next(f.path for f in result.files if f.kind == FileKind.VIDEO)))
        cues, _ = read_srt(next(f.path for f in result.files if f.kind == FileKind.SPEECH_SRT))
        assert cues and max(nearest(onsets, c.start_ms / 1000) for c in cues[1:]) <= 0.1

    # 轉換失敗時退回由每一支輸出各自轉換
    def broken(args, *rest):
        raise pipeline.FFmpegError("失敗", None)

    monkeypatch.setattr(pipeline, "run_ffmpeg", broken)
    results = pipeline.render_all(project, ["unit:U01", "unit:U03"])
    assert all(r.status == "done" and any("無損轉成" in w for w in r.warnings) for r in results)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_analyze_and_render(course: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """驗收：``smartcut analyze … && smartcut render … --yes`` 產出全部成品。"""
    assert cli.main(analyze_args(course)) == cli.EXIT_OK
    out, err = capsys.readouterr()
    path = course / "輸出" / "project.smartcut.json"
    assert "3 個單元" in out and str(path) in out and "音訊掃描" in err

    assert cli.main(["render", str(path), "--yes"]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert "5／5 支完成" in out and "--yes" in err
    project, warnings = load_project(path)
    assert not warnings and project.review.confirmed_at and pipeline.is_confirmed(project)
    assert [r.key for r in project.last_render] == [s.key for s in pipeline.plan(project)]
    for result in project.last_render:
        kinds = [f.kind for f in result.files]
        assert kinds[:3] == [FileKind.VIDEO, FileKind.TITLE_SRT, FileKind.SPEECH_SRT]
        assert all(Path(f.path).stat().st_size == f.size for f in result.files)
    folder = path.parent
    assert {"chapters.txt", "report.md", "cutlist.json", "cutlist.csv"} <= {p.name for p in folder.iterdir()}
    assert json.loads((folder / "cutlist.json").read_text(encoding="utf-8")) == project.cutlist.model_dump(mode="json")
    assert not (folder / ".work").exists()

    # 已確認而且沒再修改：不再詢問
    assert cli.main(["render", str(path), "--only", "unit:U02"]) == cli.EXIT_OK
    assert "1／1 支完成" in capsys.readouterr().out


def test_cli_partial_renders_merge_last_render_and_report(project_file: Path) -> None:
    assert cli.main(["render", str(project_file), "--yes", "--only", "condensed"]) == cli.EXIT_OK
    assert cli.main(["render", str(project_file), "--only", "unit:U01"]) == cli.EXIT_OK
    assert cli.main(["render", str(project_file), "--only", "unit:U02"]) == cli.EXIT_OK

    project, warnings = load_project(project_file)
    assert not warnings
    assert [(r.key, r.status) for r in project.last_render] == [
        ("condensed", "done"),
        ("unit:U01", "done"),
        ("unit:U02", "done"),
    ]
    report = (project_file.parent / "report.md").read_text(encoding="utf-8")
    for key in ("condensed", "unit:U01", "unit:U02"):
        assert f"| {key} |" in report


@pytest.mark.parametrize("answer", ["n", "", None])
def test_cli_render_asks_before_output(monkeypatch, project_file: Path, capsys, answer: str | None) -> None:
    def fake_input() -> str:
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    assert cli.main(["render", str(project_file)]) == cli.EXIT_ERROR
    out, err = capsys.readouterr()
    assert "condensed" in out and "[y/N]" in out and "未輸出" in err
    assert not list(project_file.parent.rglob("*.mp4"))
    assert load_project(project_file)[0].review.confirmed_at is None

    monkeypatch.setattr("builtins.input", lambda: "y")
    assert cli.main(["render", str(project_file), "--only", "unit:U01"]) == cli.EXIT_OK
    assert load_project(project_file)[0].review.confirmed_at


def test_cli_reanalyze_and_unrelated_project(course: Path, project_file: Path, capsys) -> None:
    project, _ = load_project(project_file)
    project.cutlist.gaps[0].decision = GapDecision.DELETE
    pipeline.project_io.save_project(project, project_file)
    assert cli.main(analyze_args(course)) == cli.EXIT_OK
    again, _ = load_project(project_file)
    assert again.id == project.id and again.cutlist.gaps[0].decision == GapDecision.DELETE

    # 同一個資料夾、不同的輸入檔：原專案改名保留
    shutil.copy(course / "字幕.srt", course / "另一份.srt")
    args = analyze_args(course)
    args[3] = str(course / "另一份.srt")
    assert cli.main(args) == cli.EXIT_OK
    assert load_project(project_file)[0].id != project.id
    backups = list(project_file.parent.glob("project.smartcut.*-*.json"))
    assert len(backups) == 1 and load_project(backups[0])[0].id == project.id


def test_cli_csv_round_trip(project_file: Path, tmp_path: Path, capsys) -> None:
    sheet = tmp_path / "表格" / "清單.csv"
    assert cli.main(["export-csv", str(project_file), "--out", str(sheet)]) == cli.EXIT_OK
    assert cli.main(["export-csv", str(project_file)]) == cli.EXIT_OK
    assert (project_file.parent / "cutlist.csv").read_bytes() == sheet.read_bytes()

    with sheet.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    next(r for r in rows if r["id"] == "S0002")["start"] = "00:00:07.000"
    with sheet.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    before = project_file.read_bytes()
    capsys.readouterr()
    assert cli.main(["import-csv", str(project_file), str(sheet), "--dry-run"]) == cli.EXIT_OK
    assert "沒有寫回" in capsys.readouterr().out and project_file.read_bytes() == before
    assert cli.main(["import-csv", str(project_file), str(sheet)]) == cli.EXIT_OK
    project, _ = load_project(project_file)
    segment = next(s for s in project.cutlist.segments if s.id == "S0002")
    assert segment.user.start_ms == 7000 and segment.locked
    # refresh_with_cues：7.0 秒落在第 5 句（6.8–7.1 秒）中間
    assert Flag.MID_CUE_MANUAL in segment.flags


def test_cli_llm_round_trip(project_file: Path, tmp_path: Path, capsys) -> None:
    folder = tmp_path / "llm"
    assert cli.main(["llm-export", str(project_file), "--task", "match", "--out", str(folder)]) == cli.EXIT_OK
    assert "llm-import" in capsys.readouterr().out
    data = json.loads((folder / "match_input.json").read_text(encoding="utf-8"))
    assert data["task"] == "match"
    project, _ = load_project(project_file)
    segment = project.cutlist.segments[0]
    good = {"segment_id": segment.id, "verdict": "match", "best_span": None, "reason": "內容相符",
            "evidence_cue_ids": [segment.cue_ids[0]], "confidence": 0.9}  # fmt: skip
    result = folder / "match_result.json"
    result.write_text(json.dumps({"task": "match", "items": [good, {**good, "segment_id": "S9999"}]}), encoding="utf-8")
    assert cli.main(["llm-import", str(project_file), str(result)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "1 筆成為待接受的建議" in out and "拒絕" in out
    assert [s.id for s in load_project(project_file)[0].suggestions] == ["SG001"]
    # 路徑 C 預設停用
    assert cli.main(["llm-run", str(project_file), "--task", "match", "--yes"]) == cli.EXIT_ERROR
    assert "沒有啟用" in capsys.readouterr().err


def test_cli_check(monkeypatch, capsys) -> None:
    assert cli.main(["check"]) == cli.EXIT_OK
    assert "環境檢查通過" in capsys.readouterr().out
    from smartcut.core import ffbin

    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(ffbin, "_FALLBACK_DIRS", ())
    assert cli.main(["check"]) == cli.EXIT_ERROR
    out = capsys.readouterr().out
    assert "ffmpeg：找不到" in out and "brew install ffmpeg" in out


def test_cli_errors(course: Path, tmp_path: Path, capsys) -> None:
    assert cli.main(["render", str(tmp_path / "沒有.json")]) == cli.EXIT_ERROR
    assert "找不到專案檔" in capsys.readouterr().err
    broken = tmp_path / "壞的.json"
    broken.write_text("{", encoding="utf-8")
    assert cli.main(["export-csv", str(broken)]) == cli.EXIT_ERROR
    assert "無法開啟專案檔" in capsys.readouterr().err
    assert cli.main(["analyze", "x.mp4", "--srt", "x.srt", "--outline", "x.docx"]) == cli.EXIT_ERROR
    assert "找不到影片檔" in capsys.readouterr().err
    path = tmp_path / "未分析" / "project.smartcut.json"
    pipeline.project_io.save_project(new_project(course), path)
    assert cli.main(["render", str(path), "--yes"]) == cli.EXIT_ERROR
    assert "還沒有分析過" in capsys.readouterr().err


def test_cli_ctrl_c_cancels_cleanly(project_file: Path) -> None:
    """輸出途中按 Ctrl-C：結束碼 130、不留暫存檔與 ffmpeg、已完成的結果有存檔。"""
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "smartcut", "render", str(project_file), "--yes"],
        cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    for line in process.stderr:
        if "unit:U02" in line:
            process.send_signal(signal.SIGINT)
            break
    out, _ = process.communicate(timeout=20)
    assert process.returncode == cli.EXIT_CANCELLED, out
    assert "[完成] unit:U01" in out and "[已取消]" in out
    assert not (project_file.parent / ".work").exists()
    assert load_project(project_file)[0].last_render[0].status == "done"


# ---------------------------------------------------------------------------
# 伺服器接上真實管線
# ---------------------------------------------------------------------------


def wait_job(client, job: dict, timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while job["status"] in ("queued", "running"):
        assert time.monotonic() < deadline, job
        time.sleep(0.05)
        job = client.get(f"/api/jobs/{job['id']}").json()
    return job


def run_http_flow(client, folder: Path, video: str, keys: list[str] | None) -> dict:
    """建立專案 → 分析 → 確認 → 輸出；回傳輸出工作。"""

    def ok(response) -> dict:
        assert response.status_code < 300, response.text
        return response.json()

    body = {"video": str(folder / video), "srt": str(folder / "字幕.srt"), "outline": str(folder / "大綱.docx"),
            "output_dir": str(folder / "HTTP輸出")}  # fmt: skip
    ok(client.post("/api/project/new", json=body))
    job = wait_job(client, ok(client.post("/api/analyze")))
    assert job["status"] == "done", job
    project = ok(client.get("/api/project"))
    assert project["outline"]["units"][0]["id"] == "U01" and project["media"]["gop_max_ms"]
    assert client.get("/api/peaks?pps=100").status_code == 200  # 分析已經寫好快取
    assert client.post("/api/render", json={}).json()["detail"]["code"] == "CONFIRM_REQUIRED"
    plan = ok(client.get("/api/plan"))
    assert all(s["est_seconds"] for s in plan)
    current = ok(client.get("/api/review"))["current_hash"]
    assert ok(client.post("/api/confirm", json={"hash": current}))["up_to_date"]
    return wait_job(client, ok(client.post("/api/render", json={"keys": keys})), timeout=300)


def test_server_uses_real_pipeline(course: Path) -> None:
    facade = app_mod._make_facade()
    assert type(facade) is pipeline.DefaultFacade and isinstance(facade, pipeline.PipelineFacade)
    headers = {"X-Smartcut-Token": "t"}
    with TestClient(app_mod.create_app(facade, "t", 8000), base_url="http://127.0.0.1:8000", headers=headers) as client:
        assert client.get("/api/env").json()["ffmpeg"]["ok"]
        job = run_http_flow(client, course, "課程.mp4", ["unit:U01", "unit:U02", "unit:U03", "condensed"])
        assert job["status"] == "done" and job["progress"] == 1
        results = job["result"]["results"]
        assert len(results) == 4
        assert all(Path(f["path"]).is_file() for r in results for f in r["files"])

        # SRT 換掉之後要重新確認
        cues, _ = read_srt(course / "字幕.srt")
        write_srt(cues[:-1], course / "字幕.srt")
        assert client.post("/api/render", json={}).json()["detail"]["code"] == "REANALYZE_REQUIRED"


def test_server_partial_renders_preserve_last_render_and_report(course: Path) -> None:
    facade = app_mod._make_facade()
    headers = {"X-Smartcut-Token": "t"}
    with TestClient(app_mod.create_app(facade, "t", 8000), base_url="http://127.0.0.1:8000", headers=headers) as client:
        first = run_http_flow(client, course, "課程.mp4", ["condensed"])
        assert first["status"] == "done"
        second = wait_job(client, client.post("/api/render", json={"keys": ["unit:U01"]}).json(), timeout=300)
        assert second["status"] == "done"
        third = wait_job(client, client.post("/api/render", json={"keys": ["unit:U02"]}).json(), timeout=300)
        assert third["status"] == "done"
        assert [r["key"] for r in third["result"]["results"]] == ["unit:U02"]

        api_last = client.get("/api/project").json()["last_render"]
        assert [(r["key"], r["status"]) for r in api_last] == [
            ("condensed", "done"),
            ("unit:U01", "done"),
            ("unit:U02", "done"),
        ]
        saved, warnings = load_project(course / "HTTP輸出" / "project.smartcut.json")
        assert not warnings
        assert [(r.key, r.status) for r in saved.last_render] == [
            ("condensed", "done"),
            ("unit:U01", "done"),
            ("unit:U02", "done"),
        ]
        report = (course / "HTTP輸出" / "report.md").read_text(encoding="utf-8")
        for key in ("condensed", "unit:U01", "unit:U02"):
            assert f"| {key} |" in report


# ---------------------------------------------------------------------------
# 35 分鐘合成課程影片
# ---------------------------------------------------------------------------


@pytest.fixture
def lesson(tmp_path: Path) -> Path:
    if not (FIXTURES / "lesson_gop1.mp4").is_file():
        pytest.skip("沒有合成影片：先執行 tests/fixtures/gen/make_all.py")
    folder = tmp_path / "課程"
    folder.mkdir()
    for name, target in (("lesson_gop1.mp4", "lesson.mp4"), ("transcript.srt", "字幕.srt"), ("outline.docx", "大綱.docx")):
        (folder / target).symlink_to(FIXTURES / name)
    return folder


@pytest.mark.slow
def test_full_lesson_cli(lesson: Path, capsys) -> None:
    out_dir = lesson / "輸出"
    args = ["--srt", str(lesson / "字幕.srt"), "--outline", str(lesson / "大綱.docx"), "--out", str(out_dir)]
    assert cli.main(["analyze", str(lesson / "lesson.mp4"), *args]) == cli.EXIT_OK
    assert cli.main(["render", str(out_dir / "project.smartcut.json"), "--yes"]) == cli.EXIT_OK
    assert "19／19 支完成" in capsys.readouterr().out
    project, _ = load_project(out_dir / "project.smartcut.json")
    counts = {p: sum(r.key.startswith(prefix) for r in project.last_render) for p, prefix in (
        (Product.UNIT_CLIPS, "unit:"), (Product.AXIS_CLIPS, "axis:"),
        (Product.CONDENSED, "condensed"), (Product.HIGHLIGHTS, "highlights"))}  # fmt: skip
    assert list(counts.values()) == [10, 7, 1, 1]
    assert len(list(out_dir.rglob("*.srt"))) == 38
    assert all(r.decision != Decision.REJECT for r in project.cutlist.removals)


@pytest.mark.slow
@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="需要 /proc")
def test_server_memory_with_real_pipeline(lesson: Path) -> None:
    """接上真實管線後，開 35 分鐘專案並跑完分析與輸出，伺服器記憶體峰值 200MB 以內。"""
    process = subprocess.Popen(
        [sys.executable, "-m", "smartcut", "serve", "--no-browser"],
        cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip
    try:
        port, token = re.fullmatch(r"SMARTCUT_READY port=(\d+) token=(\S+)\n", process.stdout.readline()).groups()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"X-Smartcut-Token": token},
                          trust_env=False, timeout=60) as client:  # fmt: skip
            job = run_http_flow(client, lesson, "lesson.mp4", ["unit:U01", "condensed", "highlights"])
            assert job["status"] == "done", job["error"]
        status = Path(f"/proc/{process.pid}/status").read_text()
        peak_kb = int(re.search(r"VmHWM:\s+(\d+)", status)[1])
        print(f"伺服器記憶體峰值 {peak_kb / 1024:.0f} MB")
        assert peak_kb < 200 * 1024
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(15)


# ---------------------------------------------------------------------------
# P1：不碰輸出資料夾外的檔案、不覆寫來源、影片換過要重新分析
# ---------------------------------------------------------------------------


def test_render_all_refuses_replaced_video(course: Path, analyzed: Project) -> None:
    video = course / "課程.mp4"
    project = confirm(analyzed)
    os.utime(video, ns=(1, 1))  # 只改時間戳記：照常輸出
    assert [r.status for r in pipeline.render_all(project, ["unit:U01"])] == ["done"]

    data = bytearray(video.read_bytes())
    data[-1] ^= 0xFF  # 大小不變
    video.write_bytes(data)
    with pytest.raises(ValueError, match="重新分析"):
        pipeline.render_all(project, ["unit:U02"])
    assert not list((course / "輸出").rglob("*U02*"))


def test_render_all_rejects_video_replaced_between_outputs(monkeypatch, course: Path, analyzed: Project) -> None:
    video = course / "課程.mp4"
    replacement = course / "新.mp4"
    ff("-i", str(video), "-c", "copy", "-metadata", "title=changed", str(replacement))
    project = confirm(analyzed)
    original = pipeline.render

    def replace_after_first(spec, ctx, on_progress, cancel):
        result = original(spec, ctx, on_progress, cancel)
        if spec.key == "unit:U01":
            os.replace(replacement, video)
        return result

    monkeypatch.setattr(pipeline, "render", replace_after_first)
    results = pipeline.render_all(project, ["unit:U01", "unit:U02"])
    assert [(r.key, r.status) for r in results] == [("unit:U01", "done"), ("unit:U02", "failed")]
    assert "重新分析" in (results[1].error or "")
    assert not list((course / "輸出").rglob("*U02*"))


def test_reanalysis_clears_confirmation_and_unblocks(course: Path, analyzed: Project) -> None:
    project = confirm(analyzed)
    ff("-i", str(course / "課程.mp4"), "-c", "copy", "-metadata", "title=changed", str(course / "新.mp4"))
    os.replace(course / "新.mp4", course / "課程.mp4")
    with pytest.raises(ValueError, match="重新分析"):
        pipeline.render_all(project, ["unit:U01"])
    project.reanalyze_needed = True
    again = pipeline.analyze(project)
    assert again.review.confirmed_hash is None and again.reanalyze_needed is False
    assert [r.status for r in pipeline.render_all(confirm(again), ["unit:U01"])] == ["done"]


def test_render_all_evil_unit_id_deletes_nothing_outside(course: Path, analyzed: Project) -> None:
    victim = course / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep")
    evil = "/../../../victim"  # 記憶體中的專案沒有經過 load_project 的 ID 檢查
    old = analyzed.outline.units[0].id
    analyzed.outline.units[0].id = evil
    for segment in analyzed.cutlist.segments:
        if segment.unit_id == old:
            segment.unit_id = evil
    results = pipeline.render_all(confirm(analyzed), [f"unit:{evil}"])
    assert (victim / "keep.txt").read_text() == "keep"
    assert [r.status for r in results] == ["failed"]


def test_render_all_refuses_symlinked_work_root(course: Path, analyzed: Project, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "source.mp4").write_text("keep")
    (course / "輸出").mkdir(exist_ok=True)
    (course / "輸出" / ".work").symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError, match="符號連結"):
        pipeline.render_all(confirm(analyzed), ["unit:U01", "unit:U02"])
    assert (victim / "source.mp4").read_text() == "keep"


def test_render_all_leaves_user_link_in_work_alone(course: Path) -> None:
    ts = course / "課程.ts"
    ff("-i", str(course / "課程.mp4"), "-c", "copy", str(ts))
    project = confirm(pipeline.analyze(new_project(course, "課程.ts")))
    before = ts.read_bytes()
    work = course / "輸出" / ".work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "source.mp4").symlink_to(ts)

    results = pipeline.render_all(project, ["unit:U01", "unit:U02"])
    assert (work / "source.mp4").is_symlink() and ts.read_bytes() == before
    assert [r.status for r in results] == ["done", "done"], [r.error for r in results]


def test_render_all_keeps_foreign_files_in_work(monkeypatch, course: Path, analyzed: Project) -> None:
    project = confirm(analyzed)
    work = course / "輸出" / ".work"
    foreign = [work / "別人的檔案", work / "smartcut" / "私人檔案", work / "smartcut-abc" / "內容"]
    for path in foreign:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep")

    def check() -> None:
        assert all(p.read_text() == "keep" for p in foreign)
        assert sorted(p.name for p in work.iterdir()) == ["smartcut", "smartcut-abc", "別人的檔案"]

    assert pipeline.render_all(project, ["unit:U01"])[0].status == RenderStatus.DONE
    check()

    def boom(*args):
        raise RuntimeError("失敗")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "render", boom)
        with pytest.raises(RuntimeError):
            pipeline.render_all(project, ["unit:U01"])
    check()

    cancel = CancelToken()
    results = pipeline.render_all(project, ["unit:U01"], lambda p: cancel.cancel(), cancel)
    assert results[0].status == RenderStatus.CANCELLED
    check()


@pytest.mark.parametrize("locked", [True, False])
def test_render_all_cleans_crashed_run_only_with_lock(
    monkeypatch, course: Path, analyzed: Project, tmp_path: Path, locked: bool
) -> None:
    project = confirm(analyzed)
    work = course / "輸出" / ".work"
    crashed = work / "smartcut-crashed"
    crashed.mkdir(parents=True)
    (crashed / ".smartcut-run").touch()
    (crashed / "source.mp4").write_text("殘留")
    outside = tmp_path / "別處"
    outside.mkdir()
    (outside / ".smartcut-run").touch()
    (work / "smartcut-link").symlink_to(outside, target_is_directory=True)
    if not locked:
        monkeypatch.setattr(pipeline, "_lock_output", lambda folder: None)

    assert pipeline.render_all(project, ["unit:U01"])[0].status == RenderStatus.DONE
    assert crashed.exists() is not locked
    assert (outside / ".smartcut-run").is_file() and (work / "smartcut-link").is_symlink()


def test_render_all_loads_cues_once(monkeypatch, analyzed: Project) -> None:
    project = confirm(analyzed)
    loaded, planned, rendered = [], [], []
    load, plan_outputs = pipeline.load_cues, pipeline.plan_outputs

    def counting(p):
        loaded.append(1)
        return load(p)

    def spy_plan(p, cues, keyframes):
        planned.append(cues)
        return plan_outputs(p, cues, keyframes)

    def fake_render(spec, ctx, on_progress, cancel):
        rendered.append(ctx.cues)
        return RenderResult(key=spec.key, status=RenderStatus.FAILED, error="測試")

    monkeypatch.setattr(pipeline, "load_cues", counting)
    monkeypatch.setattr(pipeline, "plan_outputs", spy_plan)
    monkeypatch.setattr(pipeline, "render", fake_render)
    pipeline.render_all(project, ["unit:U01", "unit:U02"])
    assert len(loaded) == 1
    assert len(rendered) == 2 and all(cues is planned[0] for cues in rendered)


def test_shared_remux_skips_cover_art(monkeypatch, example_project: Project, tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def capture(args, *rest):
        seen.append(args)
        raise pipeline.FFmpegError("攔截", None)

    monkeypatch.setattr(pipeline, "cache_for", lambda video: None)
    monkeypatch.setattr(pipeline.keyframes_mod, "list_keyframes", lambda *a: [])
    monkeypatch.setattr(pipeline, "run_ffmpeg", capture)
    example_project.media.format_name = "mpegts"
    pipeline._render_sources(example_project, tmp_path / "x.ts", [None, None], tmp_path, None, None)
    assert seen[0][seen[0].index("-map") + 1] == "0:V:0"


@pytest.mark.parametrize(
    ("field", "original", "summary"),
    [
        ("srt", "字幕.srt", "report.md"),
        ("outline", "大綱.docx", "cutlist.json"),
    ],
)
def test_render_all_never_overwrites_inputs(
    course: Path, analyzed: Project, field: str, original: str, summary: str
) -> None:
    """輸出資料夾就是來源資料夾：精簡版與影片同路徑、字幕或大綱與清單檔同路徑都不覆寫。"""
    target = course / summary
    (course / original).rename(target)
    getattr(analyzed.inputs, field).path = str(target)
    analyzed.output_dir = str(course)
    analyzed.outputs.filename_overrides["condensed"] = "課程"
    before = (course / "課程.mp4").read_bytes(), target.read_bytes()
    results = pipeline.render_all(confirm(analyzed), ["condensed", "unit:U01"])
    assert ((course / "課程.mp4").read_bytes(), target.read_bytes()) == before
    assert {r.key: r.status for r in results} == {"condensed": "failed", "unit:U01": "done"}
    assert any(summary in w and "覆寫來源檔" in w for r in results for w in r.warnings)


def test_reanalyze_follows_items_when_docx_numbers_shift(course: Path, analyzed: Project) -> None:
    """docx 在前面插入細項、刪掉一個單元後，勾選、學生版決定與手動切點要跟著內容走。"""
    project = analyzed.model_copy(deep=True)
    project.student.per_item = {"U01-02": StudentItemChoice.CUT}
    project.selections.condensed = {"U01-01": False, "U03": False}
    project.outputs.filename_overrides = {"unit:U03": "法器"}
    segment = next(s for s in project.cutlist.segments if s.item_id == "U01-02")
    segment.user, segment.locked = Span(start_ms=7000, end_ms=12000), True
    document = docx.Document(str(course / "大綱.docx"))
    lines = [p.text for p in document.paragraphs]
    at = next(i for i, t in enumerate(lines) if t.startswith("1. 法服組成"))
    lines[at : at + 2] = ["1. 開場（00:00:00--00:00:02）：問候", lines[at].replace("1.", "2.", 1), lines[at + 1].replace("2.", "3.", 1)]
    start = next(i for i, t in enumerate(lines) if t.startswith("第二單元"))
    end = next(i for i, t in enumerate(lines) if t.startswith("第三單元"))
    lines = lines[:start] + [t.replace("第三單元", "第二單元") for t in lines[end:]]
    changed = docx.Document()
    for line in lines:
        changed.add_paragraph(line)
    changed.save(str(course / "大綱.docx"))

    result = pipeline.analyze(project)
    assert result.student.per_item == {"U01-03": StudentItemChoice.CUT}
    assert result.selections.condensed == {"U01-02": False, "U02": False}
    assert result.outputs.filename_overrides == {"unit:U02": "法器"}
    moved = next(s for s in result.cutlist.segments if s.id == segment.id)
    assert (moved.item_id, moved.user) == ("U01-03", segment.user)
    assert next(s for s in result.cutlist.segments if s.item_id == "U01-01").user is None
    codes = {i.code for i in result.cutlist.issues}
    assert {"OUTLINE_IDS_MOVED", "OUTLINE_NODE_LOST"} <= codes
    # 沒有改 docx：什麼都不動
    again = pipeline.analyze(result)
    assert again.student.per_item == result.student.per_item
    assert not {"OUTLINE_IDS_MOVED", "OUTLINE_MATCH_UNSURE", "OUTLINE_NODE_LOST"} & {i.code for i in again.cutlist.issues}


def test_reanalyze_dropping_items_twice_does_not_reuse_lost_id(course: Path, analyzed: Project) -> None:
    """分兩次刪細項時，91 編號不可重用，否則先前被刪細項的「剪掉」會被後刪的「保留」蓋掉。"""
    project = analyzed.model_copy(deep=True)
    project.student.per_item = {"U01-01": StudentItemChoice.CUT, "U01-02": StudentItemChoice.KEEP}

    def drop(prefix: str) -> None:
        doc = docx.Document(str(course / "大綱.docx"))
        lines = [p.text for p in doc.paragraphs if not p.text.startswith(prefix)]
        changed = docx.Document()
        for line in lines:
            changed.add_paragraph(line)
        changed.save(str(course / "大綱.docx"))

    drop("1. 法服組成")
    first = pipeline.analyze(project)
    assert first.student.per_item == {"U01-91": StudentItemChoice.CUT, "U01-02": StudentItemChoice.KEEP}

    drop("2. 派別差異")
    second = pipeline.analyze(first)
    assert second.student.per_item == {"U01-91": StudentItemChoice.CUT, "U01-92": StudentItemChoice.KEEP}
    orphan_items = {s.item_id for s in second.cutlist.segments if Flag.ORPHAN in s.flags and s.unit_id == "U01"}
    assert orphan_items == {"U01-91", "U01-92"}


def test_cli_render_refuses_after_srt_swap(course: Path, project_file: Path, capsys) -> None:
    cues = pipeline.load_cues(load_project(project_file)[0])
    write_srt([c.model_copy(update={"start_ms": c.start_ms + 500, "end_ms": c.end_ms + 500}) for c in cues], course / "字幕.srt")
    before = project_file.read_bytes()
    for _ in range(2):  # 第二次也要擋
        assert cli.main(["render", str(project_file), "--yes"]) == cli.EXIT_ERROR
        assert "重新分析" in capsys.readouterr().err
    assert project_file.read_bytes() == before


def test_render_all_refuses_when_folder_is_being_rendered(course: Path, analyzed: Project) -> None:
    project = confirm(analyzed)
    out = Path(project.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    lock = pipeline._lock_output(out)
    if lock is None:
        pytest.skip("這個平台不支援資料夾鎖")
    try:
        with pytest.raises(ValueError, match="另一個輸出"):
            pipeline.render_all(project, ["unit:U01"])
    finally:
        os.close(lock)
    assert pipeline.render_all(project, ["unit:U01"])[0].status == RenderStatus.DONE


def test_failed_output_keeps_previous_file_and_chapters(monkeypatch, course: Path, analyzed: Project) -> None:
    from smartcut.core import render as render_mod

    project = confirm(analyzed)
    (good,) = pipeline.render_all(project, ["condensed"])
    video = Path(next(f.path for f in good.files if f.kind == "video"))
    chapters = Path(project.output_dir) / "chapters.txt"
    before, text = video.read_bytes(), chapters.read_text(encoding="utf-8")
    real = render_mod._Job._verify

    def broken(self, *args):
        duration, error, problem = real(self, *args)
        return duration, error, "測試用的失敗" if self.spec.key == "condensed" else problem

    monkeypatch.setattr(render_mod._Job, "_verify", broken)
    results = {r.key: r for r in pipeline.render_all(project, ["condensed", "unit:U01"])}
    failed = results["condensed"]
    assert failed.status == RenderStatus.FAILED and results["unit:U01"].status == RenderStatus.DONE
    assert video.read_bytes() == before and chapters.read_text(encoding="utf-8") == text
    assert all("驗證未通過" in Path(f.path).name and Path(f.path).is_file() for f in failed.files if f.kind != "report")


def test_cli_render_keeps_edits_saved_meanwhile(monkeypatch, project_file: Path) -> None:
    real = pipeline.render_all

    def slow(project, *args):
        results = real(project, *args)
        other, _ = load_project(project_file)  # 輸出期間 GUI 存了檔
        other.cutlist.segments[0].note = "GUI 改的"
        save_project(other, project_file)
        return results

    monkeypatch.setattr(pipeline, "render_all", slow)
    assert cli.main(["render", str(project_file), "--only", "unit:U01", "--yes"]) == cli.EXIT_OK
    saved, _ = load_project(project_file)
    assert saved.cutlist.segments[0].note == "GUI 改的" and saved.last_render[0].key == "unit:U01"
