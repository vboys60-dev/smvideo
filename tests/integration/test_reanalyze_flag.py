"""「需要重新分析」旗標：保存在專案檔，確認時擋下，分析成功才清除。"""

from __future__ import annotations

import json

import pytest

from smartcut import cli
from test_server_support import (  # noqa: F401
    client,
    facade,
    fake_core,
    opened,
    project_path,
    read_project,
    wait_job,
)


def _project(api) -> dict:
    return api.get("/api/project").json()


def _confirm(api):
    return api.post("/api/confirm", json={"hash": api.get("/api/review").json()["current_hash"]})


def _code(response) -> str:
    assert response.status_code == 409, response.text
    return response.json()["detail"]["code"]


def _change_setting(api, group: str = "silence", key: str = "noise_db", value=-40) -> dict:
    settings = _project(api)["settings"]
    settings[group][key] = value
    response = api.put("/api/settings", json=settings)
    assert response.status_code == 200, response.text
    return response.json()


def test_flag_survives_save_and_reopen(opened, project_path):  # noqa: F811
    assert _project(opened)["reanalyze_needed"] is False
    assert _change_setting(opened)["reanalyze_needed"] is True
    assert opened.post("/api/project/save").status_code == 200
    assert read_project(project_path).reanalyze_needed is True
    assert opened.post("/api/project/open", json={"path": str(project_path)}).json()["project"]["reanalyze_needed"] is True
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"


def test_outline_edit_without_silence_cache_sets_flag(opened):  # noqa: F811
    opened.patch("/api/outline/nodes/A01", json={"unit_nos": [1, 4]})
    assert _project(opened)["reanalyze_needed"] is True
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"


@pytest.mark.parametrize("change", ["heuristics", "student_note"])
def test_old_confirmation_is_dropped_even_when_hash_is_unchanged(opened, change):  # noqa: F811
    """這兩種修改不影響確認 hash；沒有作廢舊確認的話 /api/render 會直接放行。"""
    item = next(i for u in _project(opened)["outline"]["units"] for i in u["items"] if i["student_note"])
    url = f"/api/outline/nodes/{item['id']}"
    opened.patch(url, json={"title": item["title"] + "（改）"})  # 先設成 edited，之後的差異只來自編註文字
    assert _confirm(opened).status_code == 200
    before = opened.get("/api/review").json()["current_hash"]
    if change == "heuristics":
        _change_setting(opened, "heuristics", "repeat_sim", 0.9)
    else:
        opened.patch(url, json={"student_note": item["student_note"] + "改"})
    review = opened.get("/api/review").json()
    assert review["current_hash"] == before and review["up_to_date"] is False
    assert _code(opened.post("/api/render", json={})) == "REANALYZE_REQUIRED"
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"


def test_other_edits_keep_flag(opened):  # noqa: F811
    _change_setting(opened)
    project = _project(opened)
    assert opened.patch("/api/segments/S0001", json={"note": "x"}).json()["reanalyze_needed"] is False
    opened.patch("/api/outline/nodes/U01", json={"title": "新標題"})
    opened.put("/api/outputs", json=project["outputs"])
    opened.put("/api/settings", json=project["settings"])
    opened.put("/api/project/ui", json={"tab": "render"})
    assert _project(opened)["reanalyze_needed"] is True


def test_output_only_changes_do_not_block(opened):  # noqa: F811
    project = _project(opened)
    project["outputs"]["ass"] = True
    opened.put("/api/outputs", json=project["outputs"])
    _change_setting(opened, "title_track", "first_n_ms", 3000)
    policy = project["settings"]["heuristics"]["unreviewed_policy"]
    policy["restart"] = "keep" if policy["restart"] == "apply" else "apply"
    assert _change_setting(opened, "heuristics", "unreviewed_policy", policy)["reanalyze_needed"] is False
    assert _project(opened)["reanalyze_needed"] is False
    assert _confirm(opened).status_code == 200


def test_successful_analysis_clears_flag(opened, project_path):  # noqa: F811
    _change_setting(opened)
    assert wait_job(opened, opened.post("/api/analyze").json()["id"])["status"] == "done"
    assert read_project(project_path).reanalyze_needed is False
    assert _confirm(opened).status_code == 200


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_unsuccessful_analysis_keeps_flag(opened, facade, outcome):  # noqa: F811
    _change_setting(opened)
    if outcome == "failed":
        facade.analyze_error = "大綱讀不了"
        job = opened.post("/api/analyze").json()
    else:
        facade.gate.clear()
        job = opened.post("/api/analyze").json()
        wait_job(opened, job["id"], until={"running"})
        opened.post(f"/api/jobs/{job['id']}/cancel")
    assert wait_job(opened, job["id"])["status"] == outcome
    assert _project(opened)["reanalyze_needed"] is True
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"


def test_old_project_without_field_defaults_to_false(client, project_path):  # noqa: F811
    data = json.loads(project_path.read_text(encoding="utf-8"))
    del data["reanalyze_needed"]
    project_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    body = client.post("/api/project/open", json={"path": str(project_path)}).json()
    assert body["project"]["reanalyze_needed"] is False
    assert _confirm(client).status_code == 200


def test_cli_render_refuses_flagged_project(opened, project_path, capsys):  # noqa: F811
    _change_setting(opened)
    opened.post("/api/project/save")
    before = project_path.read_bytes()
    assert cli.main(["render", str(project_path), "--yes"]) == cli.EXIT_ERROR
    assert "重新分析" in capsys.readouterr().err
    assert project_path.read_bytes() == before


def test_snap_change_sets_flag(opened):  # noqa: F811
    settings = _project(opened)["settings"]
    settings["snap"]["pre_pad_ms"] += 100
    assert opened.put("/api/settings", json=settings).json()["reanalyze_needed"] is True
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"


def test_srt_change_sets_flag(opened):  # noqa: F811
    srt = _project(opened)["inputs"]["srt"]["path"]
    with open(srt, "a", encoding="utf-8") as fh:
        fh.write("\n\n99\n00:00:01,000 --> 00:00:02,000\n新增的一句\n")
    assert opened.get("/api/review").status_code == 200
    assert _project(opened)["reanalyze_needed"] is True
    assert _code(_confirm(opened)) == "REANALYZE_REQUIRED"
