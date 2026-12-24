"""CSV 匯出匯入與 LLM 端點。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from smartcut.core.llm import client as llm_client
from smartcut.core.models import ImportReport, Suggestion
from test_server_support import (  # noqa: F401
    client,
    example,
    facade,
    fake_core,
    opened,
    project_path,
    wait_job,
)


def test_export_csv(opened):  # noqa: F811
    response = opened.get("/api/export/cutlist.csv")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == "attachment; filename*=UTF-8''cutlist.csv"
    assert response.content.startswith(b"\xef\xbb\xbfid,note\r\n")


def _csv(text: str) -> dict:
    return {"content": text.encode("utf-8-sig"), "headers": {"Content-Type": "text/csv"}}


def test_import_csv_dry_run_then_apply(opened):  # noqa: F811
    request = _csv("id,note\r\nS0001,從 Excel 改的\r\nS9999,x\r\n")
    before = opened.get("/api/project").json()["cutlist"]["segments"][0]["note"]
    report = opened.post("/api/import/cutlist.csv?dry_run=1", **request).json()
    assert report["applied"] is False and report["unknown_ids"] == ["S9999"]
    assert [c["id"] for c in report["changed"]] == ["S0001"]
    assert opened.get("/api/project").json()["cutlist"]["segments"][0]["note"] == before
    report = opened.post("/api/import/cutlist.csv?dry_run=0", **request).json()
    assert report["applied"] is True
    assert opened.get("/api/project").json()["cutlist"]["segments"][0]["note"] == "從 Excel 改的"
    assert opened.post("/api/import/cutlist.csv?dry_run=2", **request).status_code == 400


def test_import_csv_marks_mid_cue(opened):  # noqa: F811
    cue = example("cues.example.json")[50]
    text = f"id,start_ms,end_ms\r\nS0001,{cue['start_ms'] + 100},{cue['start_ms'] + 60000}\r\n"
    assert opened.post("/api/import/cutlist.csv", **_csv(text)).json()["applied"] is True
    segment = opened.get("/api/project").json()["cutlist"]["segments"][0]
    assert "MID_CUE_MANUAL" in segment["flags"]


@pytest.mark.parametrize("task", ["match", "typos", "disfluency", "highlights"])
def test_llm_export(opened, project_path, task):  # noqa: F811
    response = opened.get(f"/api/llm/export?task={task}")
    assert response.status_code == 200, response.text
    paths = [Path(p) for p in response.json()["paths"]]
    assert [p.name for p in paths] == [f"{task}_prompt.md", f"{task}_input.json"]
    assert all(p.is_file() and p.parent == project_path.parent / "llm" for p in paths)


def test_llm_bad_task(opened):  # noqa: F811
    for url in ("/api/llm/export?task=x", "/api/llm/estimate?task=x"):
        response = opened.get(url)
        assert response.status_code == 400 and response.json()["detail"]["code"] == "BAD_REQUEST"
    assert opened.post("/api/llm/run?task=x").status_code == 400


def _result(project: dict) -> dict:
    segment = next(s for s in project["cutlist"]["segments"] if not s["locked"] and s["cue_ids"])
    return {
        "task": "match",
        "items": [
            {"segment_id": segment["id"], "verdict": "match", "best_span": None,
             "evidence_cue_ids": [segment["cue_ids"][0]], "confidence": 0.9, "reason": "一致"},
            {"segment_id": "S9999", "verdict": "match", "best_span": None,
             "evidence_cue_ids": [segment["cue_ids"][0]], "confidence": 0.9, "reason": "不存在"},
        ],
    }  # fmt: skip


def test_llm_import(opened):  # noqa: F811
    project = opened.get("/api/project").json()
    payload = json.dumps(_result(project), ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json"}
    response = opened.post("/api/llm/import", content=payload, headers=headers)
    assert response.status_code == 200, response.text
    report = ImportReport.model_validate(response.json())
    assert len(report.accepted) == 1 and len(report.rejected) == 1, report
    stored = opened.get("/api/project").json()["suggestions"]
    assert [s["id"] for s in stored] == [s["id"] for s in project["suggestions"]] + [report.accepted[0].id]
    # 再匯入一次：重複的不會再加
    again = ImportReport.model_validate(opened.post("/api/llm/import", content=payload, headers=headers).json())
    assert again.accepted == [] and len(opened.get("/api/project").json()["suggestions"]) == len(stored)


@pytest.mark.parametrize("payload", [b"{", b"[1]", b'{"task": "x", "items": []}', b"\xff"])
def test_llm_import_bad_body(opened, payload):  # noqa: F811
    response = opened.post("/api/llm/import", content=payload, headers={"Content-Type": "application/json"})
    assert response.status_code == 400 and response.json()["detail"]["code"] == "BAD_REQUEST"


def test_llm_estimate(opened):  # noqa: F811
    body = opened.get("/api/llm/estimate?task=match").json()
    assert body["chars"] > 1000 and body["model"] == opened.get("/api/project").json()["settings"]["llm"]["model"]


def _enable_llm(api) -> None:
    settings = api.get("/api/project").json()["settings"]
    settings["llm"]["api_enabled"] = True
    api.put("/api/settings", json=settings)


def test_llm_run_disabled_then_unavailable(opened, monkeypatch):  # noqa: F811
    response = opened.post("/api/llm/run?task=match")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "LLM_DISABLED"
    _enable_llm(opened)
    monkeypatch.setattr(llm_client, "sdk_available", lambda: False)
    response = opened.post("/api/llm/run?task=match")
    assert response.status_code == 412 and response.json()["detail"]["code"] == "LLM_UNAVAILABLE"
    monkeypatch.setattr(llm_client, "sdk_available", lambda: True)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert opened.post("/api/llm/run?task=match").status_code == 412


@pytest.fixture
def llm_ready(opened, monkeypatch):  # noqa: F811
    _enable_llm(opened)
    monkeypatch.setattr(llm_client, "sdk_available", lambda: True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    return opened


def test_llm_run_job(llm_ready, monkeypatch):
    def fake_run_task(project, cues, task, model=None, cancel=None, on_progress=None):
        # 刻意用已存在的 ID，伺服器要重新編號
        suggestion = Suggestion(id="SG001", task="match", target_id="S0002", source="llm",
                                payload={"verdict": "match", "reason": "ok"})  # fmt: skip
        return ImportReport(task=task, total=1, accepted=[suggestion])

    monkeypatch.setattr(llm_client, "run_task", fake_run_task)
    response = llm_ready.post("/api/llm/run?task=match")
    assert response.status_code == 202 and response.json()["kind"] == "llm"
    job = wait_job(llm_ready, response.json()["id"])
    assert job["status"] == "done", job
    report = ImportReport.model_validate(job["result"])
    ids = [s["id"] for s in llm_ready.get("/api/project").json()["suggestions"]]
    assert len(ids) == len(set(ids)) and report.accepted[0].id == ids[-1] != "SG001"


def test_llm_run_failure(llm_ready, monkeypatch):
    def fail(*args, **kwargs):
        raise llm_client.LlmUnavailable("金鑰無效")

    monkeypatch.setattr(llm_client, "run_task", fail)
    job = wait_job(llm_ready, llm_ready.post("/api/llm/run?task=match").json()["id"])
    assert job["status"] == "failed" and job["error"] == "金鑰無效"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("get", "/api/export/cutlist.csv"),
        ("post", "/api/import/cutlist.csv"),
        ("get", "/api/llm/export?task=match"),
        ("post", "/api/llm/import"),
        ("get", "/api/llm/estimate?task=match"),
        ("post", "/api/llm/run?task=match"),
    ],
)
def test_io_without_project(client, method, url):  # noqa: F811
    body = {"content": b'{"task": "match", "items": []}'} if method == "post" else {}
    response = client.request(method.upper(), url, **body)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "NO_PROJECT"
