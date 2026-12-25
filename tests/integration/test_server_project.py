"""health、env、project/*、recent、pick、upload、reveal 與自動存檔。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from smartcut.core.paths import cache_root
from smartcut.core.project_io import compute_confirm_hash, save_project
from smartcut.server import picker
from test_server_support import (  # noqa: F401
    client,
    facade,
    fake_core,
    make_project,
    opened,
    project_path,
    read_project,
)


def _code(response) -> str:
    return response.json()["detail"]["code"]


@pytest.mark.parametrize(("platform", "expected"), [("darwin", True), ("linux", False)])
def test_env_has_can_reveal(client, monkeypatch, platform, expected):  # noqa: F811
    monkeypatch.setattr("sys.platform", platform)
    body = client.get("/api/env").json()
    assert body["platform"] == "test" and body["can_reveal"] is expected


@pytest.mark.parametrize(("method", "url"), [("get", "/api/project"), ("post", "/api/project/save")])
def test_no_project(client, method, url):  # noqa: F811
    response = getattr(client, method)(url)
    assert response.status_code == 404 and _code(response) == "NO_PROJECT"


def test_ui_no_project(client):  # noqa: F811
    response = client.put("/api/project/ui", json={})
    assert response.status_code == 404 and _code(response) == "NO_PROJECT"


def test_open_and_get_project_with_path_header(client, project_path):  # noqa: F811
    opened_response = client.post("/api/project/open", json={"path": str(project_path)})
    body = opened_response.json()
    assert body["path"] == str(project_path) and body["warnings"] == []
    response = client.get("/api/project")
    assert response.json() == body["project"]
    assert response.json()["schema"] == "smartcut/project"
    header = response.headers["x-project-path"]
    assert header.isascii() and unquote(header) == str(project_path)
    recent = client.get("/api/recent").json()
    assert [r["path"] for r in recent] == [str(project_path)]


def test_open_moved_project_uses_its_folder(client, tmp_path):  # noqa: F811
    original = make_project(tmp_path / "舊位置")
    shutil.move(tmp_path / "舊位置", tmp_path / "新位置")
    moved = tmp_path / "新位置" / "輸出" / original.name
    body = client.post("/api/project/open", json={"path": str(moved)}).json()
    assert body["project"]["output_dir"] == str(moved.parent)
    assert body["project"]["inputs"]["video"]["path"] == str(tmp_path / "新位置" / "小法課程.mp4")
    assert {w["code"] for w in body["warnings"]} == {"INPUT_RELOCATED"}


def test_open_errors(client, tmp_path):  # noqa: F811
    response = client.post("/api/project/open", json={"path": str(tmp_path / "none.json")})
    assert response.status_code == 404 and _code(response) == "NOT_FOUND"
    for name, text in [("bad.json", "{"), ("other.json", '{"a": 1}'), ("new.json", '{"version": 99}')]:
        (tmp_path / name).write_text(text, encoding="utf-8")
        response = client.post("/api/project/open", json={"path": str(tmp_path / name)})
        assert response.status_code == 422 and _code(response) == "INVALID_PROJECT", name
    assert client.post("/api/project/open", json={}).status_code == 422


def test_autosave_is_debounced(opened, project_path):  # noqa: F811
    before = project_path.read_bytes()
    opened.patch("/api/segments/S0001", json={"note": "一"})
    time.sleep(0.5)
    opened.patch("/api/segments/S0001", json={"note": "二"})  # 重新計時
    time.sleep(0.6)
    assert project_path.read_bytes() == before, "debounce 期間不應該寫檔"
    time.sleep(0.8)
    saved = read_project(project_path)
    assert saved.cutlist.segments[0].note == "二"
    assert saved.updated_at != json.loads(before)["updated_at"]


def test_save_now_and_flush_on_shutdown(client, project_path):  # noqa: F811
    client.post("/api/project/open", json={"path": str(project_path)})
    client.patch("/api/segments/S0001", json={"note": "立即"})
    body = client.post("/api/project/save").json()
    assert body["path"] == str(project_path) and body["saved_at"]
    assert read_project(project_path).cutlist.segments[0].note == "立即"
    client.patch("/api/segments/S0001", json={"note": "結束前"})
    client.app.state.server.close()
    assert read_project(project_path).cutlist.segments[0].note == "結束前"


def test_switching_project_flushes_previous(opened, project_path, tmp_path):  # noqa: F811
    opened.patch("/api/segments/S0001", json={"note": "換專案前"})
    other = make_project(tmp_path / "另一個")
    opened.post("/api/project/open", json={"path": str(other)})
    assert read_project(project_path).cutlist.segments[0].note == "換專案前"
    # 重新開啟同一個檔案不會讀到舊內容
    opened.patch("/api/segments/S0001", json={"note": "再開"})
    again = opened.post("/api/project/open", json={"path": str(other)}).json()
    assert again["project"]["cutlist"]["segments"][0]["note"] == "再開"


def test_put_ui_does_not_change_confirm_hash(opened, project_path):  # noqa: F811
    current = opened.get("/api/review").json()["current_hash"]
    opened.post("/api/confirm", json={"hash": current})
    ui = {"tab": "timeline", "zoom": 4.5, "展開": ["U01"]}
    response = opened.put("/api/project/ui", json=ui)
    assert response.status_code == 200
    body = response.json()
    assert body["item"] == ui and body["estimates"] and body["reanalyze_needed"] is False
    review = opened.get("/api/review").json()
    assert review["up_to_date"] is True and review["current_hash"] == current
    opened.post("/api/project/save")
    saved = read_project(project_path)
    assert saved.ui == ui and compute_confirm_hash(saved) == current
    assert opened.put("/api/project/ui", json=[1]).status_code == 422
    for bad in (b'{"a": NaN}', json.dumps({"a": "x" * 300_000}).encode()):
        response = opened.put("/api/project/ui", content=bad, headers={"Content-Type": "application/json"})
        assert response.status_code in (400, 422), response.text
    assert opened.get("/api/project").json()["ui"] == ui


# ---------------------------------------------------------------------------
# 建立專案
# ---------------------------------------------------------------------------


@pytest.fixture
def inputs(tmp_path):
    folder = tmp_path / "新課程"
    folder.mkdir()
    video = folder / "課.mp4"
    subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=128x72:d=2:r=10",
         "-c:v", "libx264", str(video)],
        check=True,
    )  # fmt: skip
    srt = folder / "課.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n大家好\n", encoding="utf-8")
    outline = folder / "綱.docx"
    outline.write_bytes(b"docx")
    return {"video": str(video), "srt": str(srt), "outline": str(outline)}


@pytest.mark.ffmpeg
def test_new_project(client, inputs):  # noqa: F811
    response = client.post("/api/project/new", json={**inputs, "output_dir": None, "name": None})
    assert response.status_code == 200, response.text
    body = response.json()
    project = body["project"]
    path = Path(body["path"])
    assert path == Path(inputs["video"]).parent / "課_剪輯輸出" / "project.smartcut.json"
    assert path.is_file() and project["output_dir"] == str(path.parent)
    assert project["name"] == "課" and project["outline"] is None and project["cutlist"] is None
    assert project["media"]["duration_ms"] == 2000 and project["media"]["width"] == 128
    assert project["inputs"]["srt"]["sha1"] == hashlib.sha1(Path(inputs["srt"]).read_bytes()).hexdigest()
    assert project["inputs"]["video"]["fingerprint"]
    assert client.get("/api/recent").json()[0]["path"] == str(path)
    # 尚未分析：預估全部是 0，剪輯清單相關端點回 404
    assert client.get("/api/estimates").json()["condensed"] == {"count": 0, "total_ms": 0}
    for url in ("/api/plan", "/api/export/cutlist.csv"):
        assert client.get(url).status_code == 404
    assert client.post("/api/render", json={}).json()["detail"]["code"] == "CONFIRM_REQUIRED"


@pytest.mark.ffmpeg
def test_new_project_keeps_existing_project_file(client, inputs, tmp_path):  # noqa: F811
    request = {**inputs, "output_dir": str(tmp_path / "out"), "name": "第一次"}
    client.post("/api/project/new", json=request)
    client.post("/api/project/new", json={**request, "name": "第二次"})
    files = sorted((tmp_path / "out").glob("project.smartcut*.json"))
    assert len(files) == 2
    assert {json.loads(f.read_text(encoding="utf-8"))["name"] for f in files} == {"第一次", "第二次"}


@pytest.mark.ffmpeg
def test_new_project_errors(client, inputs, tmp_path):  # noqa: F811
    response = client.post("/api/project/new", json={**inputs, "srt": str(tmp_path / "no.srt")})
    assert response.status_code == 400 and _code(response) == "INPUT_NOT_FOUND"
    response = client.post("/api/project/new", json={**inputs, "video": inputs["outline"]})
    assert response.status_code == 400 and _code(response) == "BAD_REQUEST"
    bad = tmp_path / "bad.srt"
    bad.write_bytes(b"\x81\x39\xff\xff\xfe")
    response = client.post("/api/project/new", json={**inputs, "srt": str(bad)})
    assert response.status_code == 400 and _code(response) == "BAD_REQUEST"
    response = client.post("/api/project/new", json={**inputs, "output_dir": inputs["srt"]})
    assert response.status_code == 400 and _code(response) == "BAD_REQUEST"
    assert client.get("/api/project").status_code == 404


# ---------------------------------------------------------------------------
# pick／upload／reveal
# ---------------------------------------------------------------------------


def test_pick_unsupported(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr("sys.platform", "linux")
    response = client.post("/api/pick", json={"kind": "video"})
    assert response.status_code == 501 and _code(response) == "PICKER_UNSUPPORTED"
    assert client.post("/api/pick", json={"kind": "exe"}).status_code == 422


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "expected"),
    [(0, "/Users/a/課 程/\n", "", "/Users/a/課 程"), (1, "", "execution error: User canceled. (-128)", None)],
)
def test_pick_on_macos(client, monkeypatch, tmp_path, returncode, stdout, stderr, expected):  # noqa: F811
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(picker.subprocess, "run", fake_run)
    response = client.post("/api/pick", json={"kind": "dir", "start_dir": str(tmp_path)})
    assert response.status_code == 200 and response.json() == {"path": expected}
    assert seen[0][0] == "osascript" and seen[0][-1] == str(tmp_path)
    assert any("choose folder" in part for part in seen[0])


def test_upload(client):  # noqa: F811
    data = "1\n00:00:00,000 --> 00:00:01,000\n好\n".encode()
    headers = {"Content-Type": "application/octet-stream", "X-Filename": quote("../../逐字 稿.srt", safe="")}
    response = client.post("/api/upload?kind=srt", content=data, headers=headers)
    assert response.status_code == 200, response.text
    path = Path(response.json()["path"])
    assert path == cache_root() / "uploads" / hashlib.sha1(data).hexdigest() / "逐字 稿.srt"
    assert path.read_bytes() == data and list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize(("kind", "name"), [("video", "a.mp4"), ("srt", "a.docx"), ("srt", ".srt"), ("docx", "")])
def test_upload_rejected(client, kind, name):  # noqa: F811
    response = client.post(f"/api/upload?kind={kind}", content=b"x", headers={"X-Filename": name})
    assert response.status_code == 400 and _code(response) == "BAD_REQUEST"


@pytest.fixture
def revealed(monkeypatch):
    calls = []
    monkeypatch.setattr(picker, "reveal", calls.append)
    return calls


def test_reveal_allows_output_and_inputs(opened, project_path, revealed):  # noqa: F811
    out = project_path.parent
    (out / "單元").mkdir()
    allowed = [out, project_path, out / "report.md", out / "單元" / "01.mp4",
               out.parent / "小法課程.mp4", out.parent / "小法課程.srt", out.parent / "大綱.docx"]  # fmt: skip
    for path in allowed:
        response = opened.post("/api/reveal", json={"path": str(path)})
        assert response.status_code == 200 and response.json() == {"ok": True}, path
    assert revealed == [str(p) for p in allowed]


def test_reveal_rejects_everything_else(opened, project_path, revealed, tmp_path):  # noqa: F811
    out = project_path.parent
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    (out / "link").symlink_to(secret)
    for path in (secret, out / "link", out / ".." / ".." / "secret.txt", out.parent, Path("/etc/passwd"),
                 Path(str(out) + "-other"), ""):  # fmt: skip
        response = opened.post("/api/reveal", json={"path": str(path)})
        assert response.status_code == 403 and _code(response) == "PATH_NOT_ALLOWED", path
    assert revealed == []


def test_reveal_missing_and_no_project(client, project_path):  # noqa: F811
    response = client.post("/api/reveal", json={"path": str(project_path)})
    assert response.status_code == 404 and _code(response) == "NO_PROJECT"
    client.post("/api/project/open", json={"path": str(project_path)})
    response = client.post("/api/reveal", json={"path": str(project_path.parent / "沒有.mp4")})
    assert response.status_code == 404 and _code(response) == "NOT_FOUND"


def test_reveal_commands(monkeypatch, tmp_path):
    target = tmp_path / "a.mp4"
    target.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(picker.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr("sys.platform", "darwin")
    picker.reveal(str(target))
    assert calls == [["open", "-R", str(target)]]

    class FakeProcess:
        def __init__(self, cmd, **kwargs):
            calls.append(cmd)

        def wait(self):
            return 0

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(picker.shutil, "which", lambda name: "/usr/bin/xdg-open")
    monkeypatch.setattr(picker.subprocess, "Popen", FakeProcess)
    picker.reveal(str(target))
    assert calls[-1] == ["/usr/bin/xdg-open", str(tmp_path)]
    monkeypatch.setattr(picker.shutil, "which", lambda name: None)
    with pytest.raises(picker.PickerUnsupported):
        picker.reveal(str(target))


# ---------------------------------------------------------------------------
# 無法存檔的文字與自動存檔失敗
# ---------------------------------------------------------------------------


def _post_raw(api, method, url, body):
    """httpx 的 json= 會因為 surrogate 編碼失敗，改送 \\ud800 跳脫字元。"""
    return api.request(method, url, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})


def test_edit_with_lone_surrogate_is_rejected_and_project_unchanged(opened, project_path):  # noqa: F811
    before = opened.get("/api/project").json()
    unit = before["outline"]["units"][0]["id"]
    for method, url, body in (
        ("PATCH", f"/api/outline/nodes/{unit}", {"title": "壞\ud800"}),
        ("PATCH", "/api/segments/S0001", {"note": "壞\ud800"}),
        ("PUT", "/api/student", {**before["student"], "variant_subdir": "壞\ud800"}),
    ):
        response = _post_raw(opened, method, url, body)
        assert response.status_code == 400 and "無法存檔的字元" in response.json()["detail"]["message"], response.text
    assert opened.get("/api/project").json() == before
    opened.patch("/api/segments/S0001", json={"note": "正常"})
    assert opened.post("/api/project/save").status_code == 200
    assert read_project(project_path).cutlist.segments[0].note == "正常"


@pytest.mark.ffmpeg
def test_new_project_with_lone_surrogate_name_keeps_existing_file(client, inputs, tmp_path):  # noqa: F811
    request = {**inputs, "output_dir": str(tmp_path / "out"), "name": "第一次"}
    path = Path(client.post("/api/project/new", json=request).json()["path"])
    before = path.read_bytes()
    response = _post_raw(client, "POST", "/api/project/new", {**request, "name": "壞\ud800"})
    assert response.status_code == 400 and "無法存檔的字元" in response.json()["detail"]["message"]
    assert path.read_bytes() == before and len(list(path.parent.glob("project.smartcut*.json"))) == 1


def test_autosave_survives_value_error(opened, project_path, monkeypatch, caplog):  # noqa: F811
    from smartcut.server import state as state_mod

    server = opened.app.state.server
    server.autosave_delay = 60  # 不讓計時器介入，直接呼叫
    opened.patch("/api/segments/S0001", json={"note": "未存"})
    original = state_mod.save_project

    def broken(*args):
        raise ValueError("模擬無法序列化")

    monkeypatch.setattr(state_mod, "save_project", broken)
    server._autosave()  # 不丟例外
    assert "自動存檔失敗" in caplog.text
    response = opened.post("/api/project/save")
    assert response.status_code == 500 and _code(response) == "SAVE_FAILED"
    with pytest.raises(ValueError):  # 換專案前的 flush 照樣擋下，不靜默丟掉修改
        server.flush()

    monkeypatch.setattr(state_mod, "save_project", original)
    server.flush()  # 修改還在，恢復後可以存
    assert read_project(project_path).cutlist.segments[0].note == "未存"


@pytest.mark.parametrize(
    "exc",
    [FileNotFoundError("模擬目錄消失"), OSError("模擬磁碟已滿"), ValueError("模擬無法序列化")],
)
def test_open_save_failed_preserves_project_and_allows_discard(
    opened, project_path, tmp_path, monkeypatch, exc  # noqa: F811
):
    from smartcut.server import state as state_mod

    server = opened.app.state.server
    server.autosave_delay = 60
    original_id = opened.get("/api/project").json()["id"]
    opened.patch("/api/segments/S0001", json={"note": "未存修改"})
    other = make_project(tmp_path / "另一個")

    def broken(*args):
        raise exc

    monkeypatch.setattr(state_mod, "save_project", broken)

    # 預設（discard_unsaved=False）：自動存檔失敗應回 500 SAVE_FAILED，不切換專案
    response = opened.post("/api/project/open", json={"path": str(other)})
    assert response.status_code == 500 and _code(response) == "SAVE_FAILED", response.text
    current = opened.get("/api/project").json()
    assert current["id"] == original_id
    assert current["cutlist"]["segments"][0]["note"] == "未存修改"
    assert server._dirty is True

    # 帶 discard_unsaved=True：跳過 flush，成功切換到另一個專案
    response = opened.post("/api/project/open", json={"path": str(other), "discard_unsaved": True})
    assert response.status_code == 200, response.text
    assert response.json()["path"] == str(other)
    assert opened.get("/api/project").json()["output_dir"] == str(other.parent)
    assert server._dirty is False
    assert read_project(project_path).cutlist.segments[0].note != "未存修改"


@pytest.mark.ffmpeg
def test_new_project_save_failed_preserves_project_and_allows_discard(
    opened, project_path, inputs, tmp_path, monkeypatch  # noqa: F811
):
    from smartcut.server import state as state_mod

    server = opened.app.state.server
    server.autosave_delay = 60
    original_id = opened.get("/api/project").json()["id"]
    opened.patch("/api/segments/S0001", json={"note": "未存修改"})

    def broken(*args):
        raise OSError("模擬寫入失敗")

    monkeypatch.setattr(state_mod, "save_project", broken)

    out_dir = tmp_path / "新輸出"
    request = {**inputs, "output_dir": str(out_dir), "name": "新專案"}
    response = opened.post("/api/project/new", json=request)
    assert response.status_code == 500 and _code(response) == "SAVE_FAILED", response.text
    assert not out_dir.exists()
    current = opened.get("/api/project").json()
    assert current["id"] == original_id
    assert current["cutlist"]["segments"][0]["note"] == "未存修改"
    assert server._dirty is True

    response = opened.post("/api/project/new", json={**request, "discard_unsaved": True})
    assert response.status_code == 200, response.text
    assert response.json()["project"]["name"] == "新專案"
    assert opened.get("/api/project").json()["name"] == "新專案"
    assert server._dirty is False


@pytest.mark.parametrize("exc", [OSError("模擬磁碟失敗"), ValueError("模擬序列化失敗")])
def test_close_swallows_flush_errors(opened, monkeypatch, caplog, exc):  # noqa: F811
    from smartcut.server import state as state_mod

    server = opened.app.state.server
    server.autosave_delay = 60
    opened.patch("/api/segments/S0001", json={"note": "關閉前未存"})

    def broken(*args):
        raise exc

    monkeypatch.setattr(state_mod, "save_project", broken)
    with caplog.at_level("ERROR", logger="smartcut.server"):
        server.close()  # 不得拋出例外
    assert "存檔失敗" in caplog.text


def test_external_change_is_not_overwritten(opened, project_path):  # noqa: F811
    other = read_project(project_path)
    other.cutlist.segments[0].note = "CLI 改的"
    save_project(other, project_path)
    assert opened.put("/api/project/ui", json={"tab": "x"}).status_code == 200
    assert opened.post("/api/project/save").status_code == 500
    assert read_project(project_path).cutlist.segments[0].note == "CLI 改的"
    status = opened.get("/api/project/status").json()
    assert status["changed_on_disk"] and status["dirty"] and "其他程式" in status["save_error"]
    aside = project_path.with_name("project.smartcut.未存的修改.json")
    assert read_project(aside).ui == {"tab": "x"}
    assert opened.post("/api/project/open", json={"path": str(project_path), "discard_unsaved": True}).status_code == 200
    status = opened.get("/api/project/status").json()
    assert not (status["changed_on_disk"] or status["dirty"] or status["save_error"])
    assert opened.get("/api/project").json()["cutlist"]["segments"][0]["note"] == "CLI 改的"


def test_status_reports_changed_outline(opened, tmp_path):  # noqa: F811
    server = opened.app.state.server
    path = tmp_path / "大綱.docx"
    path.write_bytes(b"new")
    draft = server.draft()
    draft.inputs.outline.path, draft.inputs.outline.sha1 = str(path), "0" * 40
    server.commit(draft)
    (warning,) = [w for w in opened.get("/api/project/status").json()["warnings"] if w["path"] == str(path)]
    assert warning["code"] == "INPUT_CHANGED" and "舊版大綱" in warning["message"]


def test_requests_for_another_project_are_rejected(opened):  # noqa: F811
    current = opened.get("/api/project").json()["id"]
    body = {"note": "x"}
    segment = opened.get("/api/project").json()["cutlist"]["segments"][0]["id"]
    url = f"/api/segments/{segment}"
    response = opened.patch(url, json=body, headers={"X-Project-Id": "other"})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "PROJECT_MISMATCH"
    assert opened.patch(url, json=body, headers={"X-Project-Id": current}).status_code == 200
    assert opened.patch(url, json=body).status_code == 200  # 沒帶 header 的呼叫端照舊
