"""伺服器測試共用（本檔沒有測試）：stub facade、尚未實作的核心模組替身、測試專案與 TestClient。

``cutlist``／``highlights``／``csvio`` 由 T20／T22／T25 實作；這裡用最小替身，只讓伺服器的行為可以獨立驗證。
"""

from __future__ import annotations

import csv
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from smartcut.core import csvio
from smartcut.core import cutlist as cutlist_mod
from smartcut.core import highlights as highlights_mod
from smartcut.core import pipeline as pipeline_mod
from smartcut.core.audio_scan import PeaksFile
from smartcut.core.models import (
    Cue,
    DiffReport,
    EnvReport,
    FieldChange,
    FileKind,
    Flag,
    HighlightCandidate,
    Issue,
    MatchMethod,
    OutputFile,
    Product,
    ProductEstimate,
    Project,
    Removal,
    RenderResult,
    RenderSpec,
    RenderStatus,
)
from smartcut.core.progress import Cancelled, Progress
from smartcut.core.project_io import save_project
from smartcut.core.snap import assert_no_mid_cue, build_groups
from smartcut.core.srt import read_srt, write_srt
from smartcut.server.app import create_app

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"
PORT = 8765
TOKEN = "test-token-abcdefghijklmnop"
BASE_URL = f"http://127.0.0.1:{PORT}"
TERMINAL = {"done", "failed", "cancelled"}


def example(name: str) -> Any:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Stub facade
# ---------------------------------------------------------------------------


class StubFacade:
    """``PipelineFacade`` 的測試替身。``gate`` 清掉時，分析與輸出會停在中途，用來測進度與取消。"""

    def __init__(self, work: Path) -> None:
        self.work = work
        self.gate = threading.Event()
        self.gate.set()
        self.fail_keys: set[str] = set()
        self.gate_after: int | None = None  # 輸出完第幾支之後停住
        self.raise_on_cancel = False  # 取消時直接丟 Cancelled、不回傳部分結果
        self.analyze_error: str | None = None
        self.peaks_calls = 0
        self.render_keys: list | None = None
        self.analyzed_snapshot: Project | None = None

    def env(self) -> EnvReport:
        return EnvReport(platform="test", python="3")

    def load_cues(self, project: Project) -> list[Cue]:
        path = Path(project.inputs.srt.path)
        cues, encoding = read_srt(path)
        digest = hashlib.sha1(path.read_bytes()).hexdigest()
        if digest != project.inputs.srt.sha1:
            project.inputs.srt.sha1 = digest
            project.inputs.srt.encoding = encoding
        return cues

    def analyze(self, project, on_progress, cancel) -> Project:
        self.analyzed_snapshot = project
        on_progress(Progress(0.25, "掃描關鍵影格"))
        while not self.gate.wait(0.01):
            cancel.raise_if_cancelled()
        cancel.raise_if_cancelled()
        if self.analyze_error:
            raise RuntimeError(self.analyze_error)
        on_progress(Progress(0.9, "建立剪輯清單"))
        base = Project.model_validate(example("project.example.json"))
        return project.model_copy(
            update={"media": base.media, "outline": base.outline, "cutlist": base.cutlist,
                    "highlights": base.highlights, "typos": base.typos}
        )  # fmt: skip

    def plan(self, project: Project) -> list[RenderSpec]:
        specs = [RenderSpec.model_validate(s) for s in example("render_specs.example.json")]
        return [s for s in specs if project.outputs.products[s.product].enabled]

    def estimate(self, project: Project):
        kept = [s for s in project.cutlist.segments if project.selections.condensed.get(s.unit_id, True)]
        total = sum(s.effective.duration_ms for s in kept)
        return {p: ProductEstimate(count=1, total_ms=total) for p in Product}

    def peaks(self, project: Project, on_progress=None, cancel=None) -> PeaksFile:
        self.peaks_calls += 1
        duration = project.media.duration_ms
        files = {}
        self.work.mkdir(parents=True, exist_ok=True)
        for pps in (100, 20, 4, 1):
            files[pps] = self.work / f"peaks-{pps}.bin"
            files[pps].write_bytes(bytes([pps % 128]) * -(-duration * pps // 1000))
        return PeaksFile(duration_ms=duration, files=files)

    def render(self, project, keys, on_progress, cancel) -> list[RenderResult]:
        self.render_keys = keys
        specs = [s for s in self.plan(project) if keys is None or s.key in keys]
        results = []
        out = Path(project.output_dir)
        for index, spec in enumerate(specs):
            if self.gate_after == index:
                self.gate.clear()
            on_progress(Progress(0.5, f"輸出 {spec.key}", key=spec.key))
            while not self.gate.wait(0.01) and not cancel.is_cancelled:
                pass
            if cancel.is_cancelled:
                if self.raise_on_cancel:
                    raise Cancelled()
                results.append(RenderResult(key=spec.key, status=RenderStatus.CANCELLED))
                continue
            if spec.key in self.fail_keys:
                results.append(RenderResult(key=spec.key, status=RenderStatus.FAILED, error="磁碟已滿"))
                continue
            on_progress(Progress(1.0, key=spec.key))
            video = out / f"{spec.filename_stem}.mp4"
            video.write_bytes(b"mp4")
            report = out / "report.md"
            report.write_text("# 報告\n", encoding="utf-8")
            results.append(
                RenderResult(
                    key=spec.key,
                    status=RenderStatus.DONE,
                    files=[
                        OutputFile(path=str(video), kind=FileKind.VIDEO, size=3),
                        OutputFile(path=str(report), kind=FileKind.REPORT, size=9),
                    ],
                    duration_ms=spec.expected_duration_ms,
                )
            )
        return results


# ---------------------------------------------------------------------------
# 核心模組替身
# ---------------------------------------------------------------------------


def fake_apply_edit(cutlist, op):
    """T20 ``apply_edit`` 的最小替身（找不到 ID 一樣丟 KeyError）。"""
    out = cutlist.model_copy(deep=True)
    if op.kind == "removal_add":
        number = max(int(r.id[1:]) for r in out.removals) + 1
        create = op.create
        out.removals.append(
            Removal(id=f"R{number:04d}", kind=create.kind, span=create.span, reason=create.reason,
                    source="user", decision=create.decision)
        )  # fmt: skip
        return out
    items = {"segment": out.segments, "gap": out.gaps, "removal": out.removals}[op.kind]
    target = {x.id: x for x in items}[op.target_id]
    fields = op.patch.model_fields_set
    for name in fields - {"verdict"}:
        setattr(target, name, getattr(op.patch, name))
    if op.kind == "segment":
        if "user" in fields and "locked" not in fields:
            target.locked = op.patch.user is not None
        if "verdict" in fields:
            target.match = target.match.model_copy(update={"verdict": op.patch.verdict, "method": MatchMethod.USER})
            if op.patch.verdict == "match":
                out.issues = [i for i in out.issues if not (i.code == "MISMATCH_SUSPECT" and target.id in i.refs)]
                target.flags = [f for f in target.flags if f not in ("MISMATCH_SUSPECT", "PENDING_REVIEW")]
    if op.kind == "gap":
        out.issues = [i for i in out.issues if not (i.code == "GAP_PENDING" and target.id in i.refs)]
        if target.decision == "pending":
            out.issues.append(Issue(id="I900", severity="pending", code="GAP_PENDING", message="空檔", refs=[target.id]))
    return out


def fake_refresh_with_cues(cutlist, cues):
    """T20 ``refresh_with_cues`` 的最小替身。"""
    out = cutlist.model_copy(deep=True)
    groups = build_groups(cues)

    def inside(span):
        return [c for c in cues if c.start_ms < span.end_ms and c.end_ms > span.start_ms]

    for segment in out.segments:
        found = inside(segment.effective)
        segment.cue_ids = (found[0].id, found[-1].id) if found else None
        flags = [f for f in segment.flags if f != "MID_CUE_MANUAL"]
        out.issues = [i for i in out.issues if not (i.code == "MID_CUE_MANUAL" and segment.id in i.refs)]
        if segment.user and assert_no_mid_cue([segment.user.start_ms, segment.user.end_ms], groups):
            flags.append(Flag.MID_CUE_MANUAL)
            out.issues.append(
                Issue(id=f"I{800 + len(out.issues)}", severity="warn", code="MID_CUE_MANUAL",
                      message="切在句子中間", refs=[segment.id])
            )  # fmt: skip
        segment.flags = flags
    for removal in out.removals:
        found = inside(removal.span)
        removal.cue_ids = [c.id for c in found]
        removal.removed_text = "\n".join(c.text for c in found)
    return out


def fake_build_cutlist(outline, cues, media, silences, settings, prev=None, *, glossary=None):
    out = prev.model_copy(deep=True)
    out.params_hash = f"rebuilt-{len(silences)}"
    return out


def fake_build_highlights(outline, cutlist, cues, settings, snap=None):
    return [
        HighlightCandidate(id="H001", unit_id="U01", span={"start_ms": 39000, "end_ms": 60000},
                           cue_ids=(cues[0].id, cues[1].id), reason="新產生", selected=True)
    ]  # fmt: skip


def fake_export_csv(cutlist, outline, path) -> None:
    rows = [["id", "note"], *[[s.id, s.note] for s in cutlist.segments]]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh, lineterminator="\r\n").writerows(rows)


def fake_import_csv(project, path, dry_run=False):
    """只支援 ``id,note`` 與 ``id,start_ms,end_ms``。"""
    updated = project.model_copy(deep=True)
    segments = {s.id: s for s in updated.cutlist.segments}
    report = DiffReport(applied=not dry_run)
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            segment = segments.get(row["id"])
            if segment is None:
                report.unknown_ids.append(row["id"])
            elif row.get("start_ms"):
                segment.user = {"start_ms": int(row["start_ms"]), "end_ms": int(row["end_ms"])}
                report.changed.append(FieldChange(id=segment.id, field="start", new=row["start_ms"]))
            elif row.get("note") is not None and row["note"] != segment.note:
                report.changed.append(FieldChange(id=segment.id, field="note", old=segment.note, new=row["note"]))
                segment.note = row["note"]
    return (project if dry_run else updated), report


# ---------------------------------------------------------------------------
# 測試專案與 fixture
# ---------------------------------------------------------------------------


def make_project(folder: Path, video_bytes: int = 4096) -> Path:
    """在 ``folder`` 建立輸入檔與約 37 分鐘的範例專案，回傳專案檔路徑。"""
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "小法課程.mp4"
    with open(video, "wb") as fh:
        fh.truncate(video_bytes)  # 稀疏檔
    srt = folder / "小法課程.srt"
    write_srt([Cue.model_validate(c) for c in example("cues.example.json")], srt)
    outline = folder / "大綱.docx"
    outline.write_bytes(b"docx")

    data = example("project.example.json")
    data["inputs"] = {
        "video": {"path": str(video), "size": video_bytes},
        "srt": {"path": str(srt), "sha1": hashlib.sha1(srt.read_bytes()).hexdigest()},
        "outline": {"path": str(outline), "sha1": hashlib.sha1(b"docx").hexdigest()},
    }
    data["output_dir"] = str(folder / "輸出")
    data["review"] = {"confirmed_at": None, "confirmed_hash": None}
    path = folder / "輸出" / "project.smartcut.json"
    save_project(Project.model_validate(data), path)
    return path


def make_client(facade, token: str | None = TOKEN) -> TestClient:
    headers = {"X-Smartcut-Token": token} if token else {}
    return TestClient(create_app(facade, TOKEN, PORT), base_url=BASE_URL, headers=headers)


def wait_job(client: TestClient, job_id: str, *, until=TERMINAL, timeout: float = 10) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in until:
            return job
        assert time.monotonic() < deadline, f"工作沒有結束：{job}"
        time.sleep(0.01)


def read_project(path: Path) -> Project:
    return Project.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture
def fake_core(monkeypatch):
    monkeypatch.setattr(cutlist_mod, "apply_edit", fake_apply_edit)
    # T20 合併前 refresh_with_cues 還不存在
    monkeypatch.setattr(cutlist_mod, "refresh_with_cues", fake_refresh_with_cues, raising=False)
    monkeypatch.setattr(cutlist_mod, "build_cutlist", fake_build_cutlist)
    monkeypatch.setattr(highlights_mod, "build_highlight_candidates", fake_build_highlights)
    monkeypatch.setattr(pipeline_mod, "build_highlight_candidates", fake_build_highlights)
    monkeypatch.setattr(csvio, "export_csv", fake_export_csv)
    monkeypatch.setattr(csvio, "import_csv", fake_import_csv)


@pytest.fixture
def facade(tmp_path) -> StubFacade:
    return StubFacade(tmp_path / "stub_work")


@pytest.fixture
def client(facade, fake_core):
    """還沒開啟專案的伺服器。"""
    with make_client(facade) as test_client:
        yield test_client
        facade.gate.set()


@pytest.fixture
def project_path(tmp_path) -> Path:
    return make_project(tmp_path / "課程")


@pytest.fixture
def opened(client, project_path) -> TestClient:
    """已開啟範例專案的伺服器。"""
    response = client.post("/api/project/open", json={"path": str(project_path)})
    assert response.status_code == 200, response.text
    return client
