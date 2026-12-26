"""JobManager 與 analyze／render／jobs 端點：進度、取消、失敗。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from smartcut.core.models import JobKind, JobStatus
from smartcut.core.progress import Cancelled, Progress
from smartcut.server.jobs import JobFailed, JobManager
from test_server_support import (  # noqa: F401
    client,
    facade,
    fake_core,
    opened,
    project_path,
    read_project,
    wait_job,
)


def _wait(manager: JobManager, job_id: str, *states: JobStatus):
    deadline = time.monotonic() + 5
    while (job := manager.get(job_id)).status not in states:
        assert time.monotonic() < deadline, job
        time.sleep(0.005)
    return job


@pytest.fixture
def manager():
    jobs = JobManager()
    yield jobs
    jobs.shutdown(wait=True)


def _blocking(release: threading.Event, started: threading.Event | None = None):
    def fn(on_progress, cancel):
        if started:
            started.set()
        while not release.wait(0.005):
            cancel.raise_if_cancelled()
        return {"ok": True}

    return fn


def test_manager_progress_and_result(manager):
    release, reported = threading.Event(), threading.Event()

    def fn(on_progress, cancel):
        on_progress(Progress(0.5, "一半"))
        on_progress(Progress(0.2, "子步驟"))  # 整體進度不倒退
        reported.set()
        release.wait(5)
        return {"answer": 42}

    job = manager.submit(JobKind.ANALYZE, fn)
    assert job.status == JobStatus.QUEUED and job.progress == 0
    assert reported.wait(5)
    running = manager.get(job.id)
    assert (running.status, running.progress, running.message) == (JobStatus.RUNNING, 0.5, "子步驟")
    assert running.started_at and running.finished_at is None and running.eta_s is not None
    release.set()
    done = _wait(manager, job.id, JobStatus.DONE)
    assert (done.progress, done.eta_s, done.result) == (1.0, 0.0, {"answer": 42})
    assert done.finished_at


def test_manager_children_progress(manager):
    release, reported = threading.Event(), threading.Event()

    def fn(on_progress, cancel):
        on_progress(Progress(1.0, key="a"))
        on_progress(Progress(0.5, key="b", eta_s=3.0))
        reported.set()
        release.wait(5)

    job = manager.submit(JobKind.RENDER, fn, children=["a", "b"])
    assert reported.wait(5)
    running = manager.get(job.id)
    assert running.progress == pytest.approx(0.75)
    assert [(c.key, c.status, c.progress, c.eta_s) for c in running.children] == [
        ("a", JobStatus.DONE, 1.0, 0.0),
        ("b", JobStatus.RUNNING, 0.5, 3.0),
    ]
    release.set()
    done = _wait(manager, job.id, JobStatus.DONE)
    assert all(c.status == JobStatus.DONE and c.progress == 1 for c in done.children)


def test_manager_cancel_running_and_queued(manager):
    release = threading.Event()
    started = threading.Event()
    first = manager.submit(JobKind.RENDER, _blocking(release, started))
    ran = []
    queued = manager.submit(JobKind.RENDER, lambda p, c: ran.append(1), children=["x"])
    assert started.wait(5)
    assert manager.get(queued.id).status == JobStatus.QUEUED  # 渲染一次只跑一個

    cancelled = manager.cancel(queued.id)
    assert cancelled.status == JobStatus.CANCELLED and cancelled.children[0].status == JobStatus.CANCELLED
    manager.cancel(first.id)
    assert _wait(manager, first.id, JobStatus.CANCELLED).finished_at
    assert ran == []
    assert manager.cancel(first.id).status == JobStatus.CANCELLED  # 重複取消沒有副作用
    assert [j.id for j in manager.list()] == [queued.id, first.id]  # 新到舊


def test_manager_two_analyze_workers(manager):
    release = threading.Event()
    jobs = [manager.submit(k, _blocking(release)) for k in (JobKind.ANALYZE, JobKind.PEAKS, JobKind.LLM)]
    for job in jobs[:2]:
        _wait(manager, job.id, JobStatus.RUNNING)
    time.sleep(0.05)
    assert manager.get(jobs[2].id).status == JobStatus.QUEUED
    release.set()
    for job in jobs:
        _wait(manager, job.id, JobStatus.DONE)


def test_manager_failures(manager):
    def boom(on_progress, cancel):
        raise RuntimeError("壞掉了")

    def partial(on_progress, cancel):
        raise JobFailed("一支失敗", {"results": []})

    def cancelled(on_progress, cancel):
        raise Cancelled()

    job = _wait(manager, manager.submit(JobKind.ANALYZE, boom).id, JobStatus.FAILED)
    assert job.error == "壞掉了" and job.result is None
    job = _wait(manager, manager.submit(JobKind.ANALYZE, partial).id, JobStatus.FAILED)
    assert job.error == "一支失敗" and job.result == {"results": []}
    _wait(manager, manager.submit(JobKind.ANALYZE, cancelled).id, JobStatus.CANCELLED)
    with pytest.raises(KeyError):
        manager.get("nope")
    with pytest.raises(KeyError):
        manager.cancel("nope")


# ---------------------------------------------------------------------------
# /api/analyze
# ---------------------------------------------------------------------------


def test_analyze_progress_then_updates_project(opened, facade, project_path):  # noqa: F811
    opened.put("/api/project/ui", json={"tab": "timeline"})
    facade.gate.clear()
    response = opened.post("/api/analyze", json={"keep_edits": True})
    assert response.status_code == 202
    job = response.json()
    assert job["kind"] == "analyze"
    running = wait_job(opened, job["id"], until={"running"})
    deadline = time.monotonic() + 5
    while running["progress"] < 0.25:
        assert time.monotonic() < deadline
        running = opened.get(f"/api/jobs/{job['id']}").json()
    assert running["message"] == "掃描關鍵影格"
    assert [j["id"] for j in opened.get("/api/jobs").json()] == [job["id"]]

    # 分析中：不能編輯、不能再分析、不能換專案；ui 照樣可以存
    for method, url, body in (
        ("patch", "/api/segments/S0001", {"note": "x"}),
        ("put", "/api/settings", opened.get("/api/project").json()["settings"]),
        ("post", "/api/analyze", {}),
        ("post", "/api/render", {}),
        ("get", "/api/estimates", None),
        ("get", "/api/plan", None),
        ("get", "/api/review", None),
        ("post", "/api/project/open", {"path": str(project_path)}),
    ):
        kwargs = {} if body is None else {"json": body}
        blocked = getattr(opened, method)(url, **kwargs)
        assert blocked.status_code == 409, (url, blocked.text)
        assert blocked.json()["detail"]["code"] == "JOB_RUNNING"
    assert opened.put("/api/project/ui", json={"tab": "outline"}).status_code == 200

    facade.gate.set()
    done = wait_job(opened, job["id"])
    assert done["status"] == "done" and done["result"] == {"project_updated": True}
    saved = read_project(project_path)  # 分析完成立即存檔
    assert saved.ui == {"tab": "outline"}
    assert saved.review.confirmed_hash is None
    assert saved.output_dir == str(project_path.parent)


@pytest.mark.parametrize("keep", [True, False])
def test_analyze_keep_edits(opened, facade, keep):  # noqa: F811
    job = opened.post("/api/analyze", json={"keep_edits": keep}).json()
    wait_job(opened, job["id"])
    snapshot = facade.analyzed_snapshot
    assert (snapshot.cutlist is not None) is keep
    assert bool(snapshot.typos) is keep
    assert snapshot.selections is not None


def test_analyze_cancel(opened, facade, project_path):  # noqa: F811
    before = project_path.read_bytes()
    facade.gate.clear()
    job = opened.post("/api/analyze").json()
    wait_job(opened, job["id"], until={"running"})
    assert opened.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert wait_job(opened, job["id"])["status"] == "cancelled"
    assert project_path.read_bytes() == before
    assert opened.get("/api/estimates").status_code == 200


def test_analyze_failure_keeps_project(opened, facade):  # noqa: F811
    facade.analyze_error = "大綱讀不了"
    before = opened.get("/api/project").json()
    job = wait_job(opened, opened.post("/api/analyze").json()["id"])
    assert job["status"] == "failed" and job["error"] == "大綱讀不了"
    assert opened.get("/api/project").json() == before


def test_analyze_preserves_last_render_written_during_analyze(opened, facade, project_path):  # noqa: F811
    from smartcut.core.models import RenderResult, RenderStatus
    from smartcut.server.routes_jobs import _save_results

    facade.gate.clear()
    response = opened.post("/api/analyze", json={"keep_edits": True})
    assert response.status_code == 202
    job = response.json()
    wait_job(opened, job["id"], until={"running"})

    new_results = [RenderResult(key="condensed", status=RenderStatus.DONE, duration_ms=12345)]
    server = opened.app.state.server
    _save_results(server, new_results, server.generation)
    assert read_project(project_path).last_render == new_results

    facade.gate.set()
    done = wait_job(opened, job["id"])
    assert done["status"] == "done"
    assert read_project(project_path).last_render == new_results
    assert opened.get("/api/project").json()["last_render"][0]["duration_ms"] == 12345


def test_analyze_missing_input(opened, project_path):  # noqa: F811
    (project_path.parent.parent / "大綱.docx").unlink()
    response = opened.post("/api/analyze")
    assert response.status_code == 400 and response.json()["detail"]["code"] == "INPUT_NOT_FOUND"


def test_analyze_and_render_without_project(client):  # noqa: F811
    for url in ("/api/analyze", "/api/render"):
        assert client.post(url, json={}).json()["detail"]["code"] == "NO_PROJECT"
    assert client.get("/api/jobs").json() == []
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.post("/api/jobs/nope/cancel").status_code == 404


def test_peaks_restarts_after_job_record_dropped(opened):  # noqa: F811
    first = opened.get("/api/peaks?pps=20").json()
    wait_job(opened, first["id"])
    state = opened.app.state.server
    state.jobs._entries.clear()  # 模擬紀錄被淘汰
    state.peaks_memo.clear()
    response = opened.get("/api/peaks?pps=20")
    assert response.status_code == 202 and response.json()["id"] != first["id"]
    assert wait_job(opened, response.json()["id"])["status"] == "done"


# ---------------------------------------------------------------------------
# /api/render
# ---------------------------------------------------------------------------


def _confirm(api) -> None:
    current = api.get("/api/review").json()["current_hash"]
    assert api.post("/api/confirm", json={"hash": current}).status_code == 200


def _plan_keys(api) -> list[str]:
    return [s["key"] for s in api.get("/api/plan").json()]


def test_render_requires_confirmation(opened):  # noqa: F811
    response = opened.post("/api/render", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFIRM_REQUIRED"
    _confirm(opened)
    opened.patch("/api/segments/S0001", json={"user": {"start_ms": 39000, "end_ms": 45000}})
    response = opened.post("/api/render", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "CONFIRM_REQUIRED"


def test_render_requires_reconfirm_when_srt_changes(opened, project_path):  # noqa: F811
    _confirm(opened)
    srt = project_path.parent.parent / "小法課程.srt"
    srt.write_bytes(srt.read_bytes() + "\r\n9999\r\n00:36:00,000 --> 00:36:01,000\r\n新增\r\n".encode())
    assert opened.post("/api/render", json={}).json()["detail"]["code"] == "REANALYZE_REQUIRED"


def test_render_refused_when_file_changed_on_disk(opened, project_path):  # noqa: F811
    _confirm(opened)
    assert opened.post("/api/project/save").status_code == 200
    project_path.write_bytes(project_path.read_bytes() + b"\n")  # 別的程式改過專案檔
    response = opened.post("/api/render", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "PROJECT_CHANGED_ON_DISK"
    assert opened.get("/api/jobs").json() == []


def test_render_refused_when_reanalysis_needed(opened):  # noqa: F811
    _confirm(opened)
    settings = opened.get("/api/project").json()["settings"]
    settings["silence"]["noise_db"] = -40
    assert opened.put("/api/settings", json=settings).json()["reanalyze_needed"] is True
    response = opened.post("/api/render", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "REANALYZE_REQUIRED"
    assert opened.get("/api/jobs").json() == []


@pytest.mark.parametrize("ending", ["done", "cancelled"])
def test_analyze_refused_while_rendering(opened, facade, ending):  # noqa: F811
    def refused() -> None:
        response = opened.post("/api/analyze", json={})
        assert response.status_code == 409 and response.json()["detail"]["code"] == "JOB_RUNNING"
        assert "輸出還在執行" in response.json()["detail"]["message"]

    _confirm(opened)
    state = opened.app.state.server
    release = threading.Event()
    state.jobs._render.submit(release.wait, 5)  # 佔住渲染執行緒，工作停在排隊中
    facade.gate_after = 0
    try:
        job = opened.post("/api/render", json={}).json()
        assert opened.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"
        refused()
    finally:
        release.set()
    wait_job(opened, job["id"], until={"running"})
    refused()
    if ending == "cancelled":
        opened.post(f"/api/jobs/{job['id']}/cancel")
    else:
        deadline = time.monotonic() + 5
        while facade.gate.is_set():  # 等 stub 停在第一支，再放行
            assert time.monotonic() < deadline
            time.sleep(0.01)
        facade.gate_after = None
        facade.gate.set()
    assert wait_job(opened, job["id"])["status"] == ending
    facade.gate.set()
    assert opened.post("/api/analyze", json={}).status_code == 202


def test_render_all_enabled_products(opened, facade, project_path):  # noqa: F811
    outputs = opened.get("/api/project").json()["outputs"]
    outputs["products"]["axis_clips"]["enabled"] = False
    opened.put("/api/outputs", json=outputs)
    _confirm(opened)
    keys = _plan_keys(opened)
    assert keys and not any(k.startswith("axis:") for k in keys)

    response = opened.post("/api/render", json={})  # 沒有 keys＝全部已啟用的成品
    assert response.status_code == 202
    job = response.json()
    assert job["kind"] == "render" and [c["key"] for c in job["children"]] == keys
    done = wait_job(opened, job["id"])
    assert done["status"] == "done" and facade.render_keys is None
    assert [r["key"] for r in done["result"]["results"]] == keys
    assert all(c["status"] == "done" and c["progress"] == 1 for c in done["children"])
    project = read_project(project_path)
    assert [r.key for r in project.last_render] == keys
    assert any(f.kind == "report" for f in project.last_render[0].files)
    # 輸出結果不影響確認
    assert opened.get("/api/review").json()["up_to_date"] is True


def test_render_selected_keys_and_bad_keys(opened, facade):  # noqa: F811
    _confirm(opened)
    keys = _plan_keys(opened)[:2]
    job = wait_job(opened, opened.post("/api/render", json={"keys": keys}).json()["id"])
    assert facade.render_keys == keys and [r["key"] for r in job["result"]["results"]] == keys
    for bad in (["unit:U99"], []):
        response = opened.post("/api/render", json={"keys": bad})
        assert response.status_code == 400, response.text


@pytest.mark.parametrize("raises", [False, True])
def test_render_cancel_keeps_results(opened, facade, project_path, raises):  # noqa: F811
    _confirm(opened)
    keys = _plan_keys(opened)
    facade.gate_after, facade.raise_on_cancel = 1, raises  # 第一支完成、第二支進行中
    job = opened.post("/api/render", json={}).json()
    deadline = time.monotonic() + 5
    while (state := opened.get(f"/api/jobs/{job['id']}").json())["children"][1]["status"] != "running":
        assert time.monotonic() < deadline, state
        time.sleep(0.01)
    assert state["children"][0]["status"] == "done"
    assert state["children"][1] == {**state["children"][1], "status": "running", "progress": 0.5}

    again = opened.post("/api/render", json={})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "JOB_RUNNING"
    assert opened.post("/api/project/open", json={"path": str(project_path)}).status_code == 409
    # 輸出中仍可編輯（工作拿的是快照）
    assert opened.patch("/api/segments/S0001", json={"note": "輸出中"}).status_code == 200

    opened.post(f"/api/jobs/{job['id']}/cancel")
    final = wait_job(opened, job["id"])
    expected = ["done"] + ["cancelled"] * (len(keys) - 1)
    assert final["status"] == "cancelled"
    assert [r["status"] for r in final["result"]["results"]] == expected
    assert [c["status"] for c in final["children"]] == expected
    project = read_project(project_path)
    assert [(r.key, r.status) for r in project.last_render] == list(zip(keys, expected))
    assert project.cutlist.segments[0].note == "輸出中"


def test_render_cancel_while_queued_still_has_results(opened, project_path):  # noqa: F811
    _confirm(opened)
    keys = _plan_keys(opened)
    state = opened.app.state.server
    for _ in range(25):  # 超過保留數量，淘汰之後仍要能補上結果
        done = state.jobs.submit(JobKind.ANALYZE, lambda on_progress, cancel: None)
        wait_job(opened, done.id)
    release = threading.Event()
    state.jobs._render.submit(release.wait, 5)  # 佔住唯一的渲染執行緒
    try:
        job = opened.post("/api/render", json={}).json()
        cancelled = opened.post(f"/api/jobs/{job['id']}/cancel").json()
    finally:
        release.set()
    assert cancelled["status"] == "cancelled"
    assert [r["status"] for r in cancelled["result"]["results"]] == ["cancelled"] * len(keys)
    assert [r.key for r in read_project(project_path).last_render] == keys


def test_render_partial_failure(opened, facade, project_path):  # noqa: F811
    _confirm(opened)
    keys = _plan_keys(opened)
    facade.fail_keys = {keys[1]}
    job = wait_job(opened, opened.post("/api/render", json={}).json()["id"])
    assert job["status"] == "failed" and keys[1] in job["error"] and "磁碟已滿" in job["error"]
    assert [r["status"] for r in job["result"]["results"]][:3] == ["done", "failed", "done"]
    assert [c["status"] for c in job["children"]][:3] == ["done", "failed", "done"]
    assert read_project(project_path).last_render[1].error == "磁碟已滿"


def test_render_missing_video(opened, project_path):  # noqa: F811
    _confirm(opened)
    (project_path.parent.parent / "小法課程.mp4").unlink()
    response = opened.post("/api/render", json={})
    assert response.status_code == 400 and response.json()["detail"]["code"] == "INPUT_NOT_FOUND"


def test_render_outputs_go_next_to_project_file(opened, facade, project_path):  # noqa: F811
    _confirm(opened)
    job = wait_job(opened, opened.post("/api/render", json={}).json()["id"])
    for result in job["result"]["results"]:
        assert all(Path(f["path"]).parent == project_path.parent for f in result["files"])


def test_render_refused_when_video_replaced(opened, project_path):  # noqa: F811
    _confirm(opened)
    video = project_path.parent.parent / "小法課程.mp4"
    video.write_bytes(b"x" * (video.stat().st_size + 1))
    response = opened.post("/api/render", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "INPUT_CHANGED"
    assert "重新分析" in response.json()["detail"]["message"]


def test_partial_render_merges_last_render_and_keeps_job_result_scoped(opened, project_path):  # noqa: F811
    _confirm(opened)
    for key, expected_last in (
        ("condensed", ["condensed"]),
        ("unit:U01", ["condensed", "unit:U01"]),
        ("unit:U06", ["condensed", "unit:U01", "unit:U06"]),
    ):
        job = wait_job(opened, opened.post("/api/render", json={"keys": [key]}).json()["id"])
        assert job["status"] == "done"
        assert [r["key"] for r in job["result"]["results"]] == [key]
        assert [r.key for r in read_project(project_path).last_render] == expected_last


@pytest.mark.parametrize("mode", ["running", "running_raises", "queued"])
def test_render_cancel_overwrites_previous_done_in_last_render(opened, facade, project_path, mode):  # noqa: F811
    _confirm(opened)
    assert wait_job(opened, opened.post("/api/render", json={"keys": ["condensed"]}).json()["id"])["status"] == "done"
    assert wait_job(opened, opened.post("/api/render", json={"keys": ["unit:U01"]}).json()["id"])["status"] == "done"

    if mode == "queued":
        state = opened.app.state.server
        release = threading.Event()
        state.jobs._render.submit(release.wait, 5)
        try:
            job = opened.post("/api/render", json={"keys": ["condensed"]}).json()
            final = opened.post(f"/api/jobs/{job['id']}/cancel").json()
        finally:
            release.set()
    else:
        facade.gate_after = 0
        facade.raise_on_cancel = mode == "running_raises"
        job = opened.post("/api/render", json={"keys": ["condensed"]}).json()
        deadline = time.monotonic() + 5
        while opened.get(f"/api/jobs/{job['id']}").json()["children"][0]["status"] != "running":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        opened.post(f"/api/jobs/{job['id']}/cancel")
        final = wait_job(opened, job["id"])

    assert final["status"] == "cancelled"
    assert [(r["key"], r["status"]) for r in final["result"]["results"]] == [("condensed", "cancelled")]
    saved = read_project(project_path)
    assert [(r.key, r.status) for r in saved.last_render] == [("unit:U01", "done"), ("condensed", "cancelled")]
