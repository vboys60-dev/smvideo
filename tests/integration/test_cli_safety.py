"""CLI 寫檔保護與提示、伺服器磁碟檢查（T05）。不需要 ffmpeg。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from smartcut import cli
from smartcut.core import pipeline, project_io
from smartcut.core.llm import importer
from smartcut.core.models import ImportReport, LlmTask, RenderResult, RenderSpec, RenderStatus, Suggestion
from smartcut.server.state import ServerState
from test_server_support import example, make_project, read_project

SPECS = [RenderSpec.model_validate(s) for s in example("render_specs.example.json")]
KEY = SPECS[0].key


@pytest.fixture
def path(tmp_path) -> Path:
    return make_project(tmp_path / "課程")


@pytest.fixture
def rendered(monkeypatch) -> list:
    """stub 掉規劃與輸出；回傳每次呼叫輸出時的 keys。"""
    calls: list = []

    def render_all(project, keys=None, on_progress=None, cancel=None):
        calls.append(keys)
        return [
            RenderResult(key=s.key, status=RenderStatus.DONE, warnings=[*s.warnings, "執行時的警告"])
            for s in pipeline.select_specs(pipeline.plan(project), keys)
        ]

    monkeypatch.setattr(pipeline, "plan", lambda project: [s.model_copy(deep=True) for s in SPECS])
    monkeypatch.setattr(pipeline, "render_all", render_all)
    return calls


def edit(path: Path, **fields) -> bytes:
    """模擬別的程式改寫專案檔，回傳寫入的內容。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path.read_bytes()


def llm_report(monkeypatch, during=lambda: None) -> None:
    """``llm-import`` 回傳一筆通過驗證的建議；``during`` 模擬分析期間發生的事。"""
    suggestion = Suggestion(id="SG001", task="match", target_id="S0001", source="llm")

    def import_result(project, result):
        during()
        return ImportReport(task=LlmTask.MATCH, total=1, accepted=[suggestion])

    monkeypatch.setattr(importer, "import_result", import_result)


@pytest.mark.parametrize("flags", [[], ["--yes"], ["confirmed"]])
def test_render_aborts_when_project_changed_while_asking(monkeypatch, path, rendered, capsys, flags):
    if flags == ["confirmed"]:
        flags = []
        assert cli.main(["render", str(path), "--yes"]) == cli.EXIT_OK
        rendered.clear()
    written: list[bytes] = []

    def change() -> None:
        written.append(edit(path, name="GUI 改過的名稱"))

    plan = pipeline.plan
    asks = not flags and not read_project(path).review.confirmed_hash
    if asks:
        monkeypatch.setattr("builtins.input", lambda: change() or "y")
    else:  # 不會詢問：在載入後、輸出前改
        monkeypatch.setattr(pipeline, "plan", lambda project: change() or plan(project))
    assert cli.main(["render", str(path), *flags]) == cli.EXIT_ERROR
    assert path.read_bytes() == written[0]
    assert not rendered
    assert "等待期間被修改過" in capsys.readouterr().err

    monkeypatch.setattr(pipeline, "plan", plan)
    monkeypatch.setattr("builtins.input", lambda: "y")
    assert cli.main(["render", str(path)]) == cli.EXIT_OK
    saved = read_project(path)
    assert rendered and saved.review.confirmed_at and saved.last_render
    assert saved.name == "GUI 改過的名稱"


def test_export_csv_never_overwrites_inputs_or_project(path, tmp_path):
    project = read_project(path)
    project_io.save_project(project, path)  # 產生 .bak
    video = Path(project.inputs.video.path)
    link = tmp_path / "連結.csv"
    os.link(video, link)
    targets = [Path(project.inputs.srt.path), path, path.with_name(path.name + ".bak"), link]
    for target in targets:
        before = target.read_bytes()
        assert cli.main(["export-csv", str(path), "--out", str(target)]) == cli.EXIT_ERROR, target
        assert target.read_bytes() == before, target
    assert os.path.samefile(link, video)

    sheet = tmp_path / "新資料夾" / "清單.csv"
    assert cli.main(["export-csv", str(path), "--out", str(sheet)]) == cli.EXIT_OK
    assert sheet.read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("swap", ["id", "srt", None])
def test_llm_result_rejected_after_project_or_srt_swap(monkeypatch, path, capsys, swap):
    srt = Path(read_project(path).inputs.srt.path)
    before = len(read_project(path).suggestions)
    written = [path.read_bytes()]

    def during() -> None:
        if swap == "id":
            written[0] = edit(path, id="另一個專案")
        elif swap == "srt":
            with srt.open("a", encoding="utf-8") as fh:
                fh.write("\n\n99\n01:00:00,000 --> 01:00:01,000\n新增的一句\n")

    llm_report(monkeypatch, during)
    code = cli.main(["llm-import", str(path), "result.json"])
    if swap is None:
        assert code == cli.EXIT_OK and len(read_project(path).suggestions) == before + 1
    else:
        assert code == cli.EXIT_ERROR and path.read_bytes() == written[0]
        assert "建議沒有寫入" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["render", "llm"])
@pytest.mark.parametrize("times", [1, 99])
def test_result_write_back_retries_when_project_changes(monkeypatch, path, rendered, capsys, command, times):
    armed: list[bool] = []
    written: list[bytes] = []
    load = project_io.load_project

    def load_then_change(target):
        result = load(target)
        if armed and len(written) < times:  # 重讀之後、存檔之前，檔案又被改
            written.append(edit(path, ui={"external": len(written) + 1}))
        return result

    monkeypatch.setattr(project_io, "load_project", load_then_change)
    before = len(read_project(path).suggestions)
    if command == "render":
        render_all = pipeline.render_all
        monkeypatch.setattr(pipeline, "render_all", lambda *a: armed.append(True) or render_all(*a))
        code = cli.main(["render", str(path), "--yes"])
    else:
        llm_report(monkeypatch, lambda: armed.append(True))
        code = cli.main(["llm-import", str(path), "result.json"])
    err = capsys.readouterr().err
    saved = read_project(path)

    if times == 1:
        assert code == cli.EXIT_OK and saved.ui == {"external": 1}
        assert saved.last_render if command == "render" else len(saved.suggestions) == before + 1
        return
    assert len(written) == 3 and path.read_bytes() == written[-1]
    if command == "render":
        assert code == cli.EXIT_OK and "影片已輸出，但專案檔沒有更新輸出紀錄" in err
    else:
        assert code == cli.EXIT_ERROR and "建議沒有寫入" in err


def test_render_prints_result_warnings_once(monkeypatch, path, rendered, capsys):
    spec = SPECS[0].model_copy(update={"warnings": ["規劃時的警告"]})
    monkeypatch.setattr(pipeline, "plan", lambda project: [spec.model_copy(deep=True)])
    for _ in range(2):  # 第一次會印摘要，第二次已確認、不印摘要
        assert cli.main(["render", str(path), "--yes"]) == cli.EXIT_OK
        out = capsys.readouterr().out
        assert out.count("    注意：規劃時的警告") == 1
        assert out.count("    注意：執行時的警告") == 1


def test_only_explains_project_wide_confirmation(monkeypatch, path, rendered, capsys):
    monkeypatch.setattr("builtins.input", lambda: "n")
    notice = f"注意：這次確認適用整個專案（共 {len(SPECS)} 支），之後不加 --only 也會直接輸出其他成品。"
    assert cli.main(["render", str(path), "--only", KEY]) == cli.EXIT_ERROR
    out = capsys.readouterr().out
    assert out.index(notice) < out.index("[y/N]")
    assert cli.main(["render", str(path)]) == cli.EXIT_ERROR
    assert "適用整個專案" not in capsys.readouterr().out


def test_ensure_current_on_disk(path):
    state = ServerState(facade=None, jobs=None)
    state.open(read_project(path), path)
    state.commit(state.draft(), save_now=True)
    state.ensure_current_on_disk()
    edit(path, name="CLI 改過的名稱")
    with pytest.raises(HTTPException) as caught:
        state.ensure_current_on_disk()
    assert caught.value.status_code == 409
    assert caught.value.detail["code"] == "PROJECT_CHANGED_ON_DISK"
