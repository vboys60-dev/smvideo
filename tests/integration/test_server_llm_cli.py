"""訂閱版 CLI 端點（T60b）。全部用假的可執行檔，不呼叫任何模型。"""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from smartcut.core.llm import local_cli
from test_server_support import (  # noqa: F401
    client,
    example,
    facade,
    fake_core,
    opened,
    project_path,
    wait_job,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="假執行檔用 shebang，僅限 POSIX")

# 假 claude：FAKE_MODE 控制行為（檔案內容，因為子行程啟動後才讀）。
_FAKE = """
import json, os, sys, time

args = sys.argv[1:]
ROOT = {root!r}
mode_file = os.path.join(ROOT, "mode")
MODE = open(mode_file).read() if os.path.exists(mode_file) else "ok"
if args == ["--version"]:
    print("9.9.9 (Fake Claude)")
elif args == ["--help"]:
    print("--tools --strict-mcp-config --setting-sources --system-prompt --permission-mode "
          "--output-format --model --effort")
else:
    stdin = sys.stdin.read()
    with open(os.path.join(ROOT, "calls"), "a", encoding="utf-8") as f:
        f.write(json.dumps({{"args": args, "stdin": stdin}}) + "\\n")
    if MODE == "sleep":
        open(os.path.join(ROOT, "pid"), "w").write(str(os.getpid()))
        time.sleep(60)
    if MODE == "fail":
        sys.stderr.write("ERROR: not logged in\\n")
        sys.exit(1)
    data = json.loads(stdin)
    chunk = data["chunks"][0]
    items = [{{"segment_id": s["segment_id"], "verdict": "match", "best_span": None, "reason": "內容符合",
              "evidence_cue_ids": [c["id"] for c in chunk["cues"]
                                   if c["start_ms"] < s["end_ms"] and c["end_ms"] > s["start_ms"]][:1],
              "confidence": 0.9}} for s in chunk["segments"]]
    result = json.dumps({{"task": data["task"], "items": items}}, ensure_ascii=False)
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": result}}))
"""


class Fake:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()

    def add(self, name: str, body: str) -> Path:
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
        path.chmod(0o755)
        return path

    def mode(self, value: str) -> None:
        (self.root / "mode").write_text(value)

    def calls(self) -> list[dict]:
        log = self.root / "calls"
        return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


@pytest.fixture
def fake(tmp_path, monkeypatch) -> Fake:
    """只讓偵測看得到這個資料夾：不會碰到電腦上真正的 CLI。"""
    fake = Fake(tmp_path)
    monkeypatch.setattr(local_cli, "search_dirs", lambda: [str(fake.bin)])
    fake.add("claude", _FAKE.format(root=str(tmp_path)))
    fake.add("agy", 'import sys\nprint("1.0.0")\n')
    return fake


def _enable(client) -> None:
    settings = client.get("/api/project").json()["settings"]
    settings["llm"]["cli_enabled"] = True
    assert client.put("/api/settings", json=settings).status_code == 200


def _run(client, query="task=match&tool=claude"):
    return client.post(f"/api/llm/cli/run?{query}")


def _error(response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]["code"]


def _wait_file(path: Path) -> str:
    deadline = time.monotonic() + 10
    while not (path.exists() and path.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return path.read_text()


def test_old_project_file_opens(client, project_path):  # noqa: F811
    data = json.loads(project_path.read_text(encoding="utf-8"))
    for name in ("cli_enabled", "cli_tool", "cli_model", "cli_effort"):
        del data["settings"]["llm"][name]  # 2.3.0 以前存的專案檔
    project_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    response = client.post("/api/project/open", json={"path": str(project_path)})
    assert response.status_code == 200, response.text
    llm = response.json()["project"]["settings"]["llm"]
    assert (llm["cli_enabled"], llm["cli_tool"], llm["cli_model"], llm["cli_effort"]) == (False, None, None, None)


def test_tools_are_cached_until_rescan(opened, fake, monkeypatch):  # noqa: F811
    scans = []
    real = local_cli.detect_all
    monkeypatch.setattr(local_cli, "detect_all", lambda: scans.append(1) or real())

    tools = {t["name"]: t for t in opened.get("/api/llm/tools").json()["tools"]}
    assert tools["claude"]["auto"] and tools["claude"]["provider"] == "Anthropic"
    assert tools["claude"]["path"] == str(fake.bin / "claude")
    assert [m["name"] for m in tools["claude"]["models"]][0] == "sonnet"
    assert tools["claude"]["default_model"] == "sonnet" and tools["claude"]["default_effort"] == "medium"
    assert tools["agy"]["installed"] and not tools["agy"]["auto"] and tools["agy"]["reason"]
    assert not tools["codex"]["installed"] and "未安裝" in tools["codex"]["reason"]
    opened.get("/api/llm/tools")
    assert len(scans) == 1

    (fake.bin / "claude").unlink()
    assert opened.get("/api/llm/tools").json()["tools"][0]["installed"]  # 快取
    assert not opened.post("/api/llm/tools/rescan").json()["tools"][0]["installed"]
    assert len(scans) == 2
    assert fake.calls() == []  # 偵測不送任何內容


def test_no_cli_installed(opened, fake):  # noqa: F811
    for path in fake.bin.iterdir():
        path.unlink()
    assert not any(t["installed"] for t in opened.get("/api/llm/tools").json()["tools"])
    _enable(opened)
    response = _run(opened)
    assert _error(response) == (412, "LLM_UNAVAILABLE") and "未安裝" in response.json()["detail"]["message"]


def test_estimate(opened, fake):  # noqa: F811
    body = opened.get("/api/llm/cli/estimate?task=match&tool=claude").json()
    assert (body["tool"], body["provider"], body["model"], body["effort"]) == ("claude", "Anthropic", "sonnet", "medium")
    assert body["calls"] > 1 and body["chars"] > 1000
    body = opened.get("/api/llm/cli/estimate?task=match&tool=claude&model=my-model&effort=high").json()
    assert (body["model"], body["effort"]) == ("my-model", "high")
    assert fake.calls() == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("task=match&tool=claude&model=--dangerously-skip-permissions", (400, "BAD_REQUEST")),
        ("task=match&tool=claude&model=a%20b", (400, "BAD_REQUEST")),
        ("task=match&tool=claude&effort=huge", (400, "BAD_REQUEST")),
        ("task=nope&tool=claude", (400, "BAD_REQUEST")),
        ("task=match&tool=/bin/sh", (400, "BAD_REQUEST")),
        ("task=match&tool=agy", (412, "LLM_UNAVAILABLE")),
        ("task=match&tool=codex", (412, "LLM_UNAVAILABLE")),
    ],
)
def test_bad_choices_send_nothing(opened, fake, query, expected):  # noqa: F811
    _enable(opened)
    assert _error(_run(opened, query)) == expected
    assert _error(opened.get(f"/api/llm/cli/estimate?{query}")) == expected
    assert fake.calls() == []


def test_disabled_by_default(opened, fake):  # noqa: F811
    assert _error(_run(opened)) == (403, "LLM_DISABLED")
    assert fake.calls() == []


def test_run_adds_suggestions(opened, fake):  # noqa: F811
    _enable(opened)
    before = opened.get("/api/project").json()
    # 前端給的路徑不會被使用
    response = _run(opened, "task=match&tool=claude&model=haiku&effort=low&path=/bin/false")
    assert response.status_code == 202, response.text
    assert response.json()["kind"] == "llm"
    job = wait_job(opened, response.json()["id"])
    assert job["status"] == "done", job
    assert job["result"]["accepted"] and job["result"]["task"] == "match"
    after = opened.get("/api/project").json()
    assert len(after["suggestions"]) == len(before["suggestions"]) + len(job["result"]["accepted"])
    assert after["cutlist"] == before["cutlist"]  # 只新增建議
    args = fake.calls()[0]["args"]
    assert "--model=haiku" in args and args[args.index("--effort") + 1] == "low"


def test_cli_failure_is_reported(opened, fake):  # noqa: F811
    _enable(opened)
    fake.mode("fail")
    job = wait_job(opened, _run(opened).json()["id"])
    assert job["status"] == "failed" and "not logged in" in job["error"]


def test_cancel_and_conflicts(opened, fake):  # noqa: F811
    _enable(opened)
    fake.mode("sleep")
    suggestions = opened.get("/api/project").json()["suggestions"]
    job = _run(opened).json()
    pid = int(_wait_file(fake.root / "pid"))
    assert _error(_run(opened)) == (409, "JOB_RUNNING")
    assert _error(opened.post("/api/analyze")) == (409, "JOB_RUNNING")
    assert opened.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert wait_job(opened, job["id"])["status"] == "cancelled"
    with pytest.raises(ProcessLookupError):  # 子行程已結束並回收
        os.kill(pid, 0)
    assert opened.get("/api/project").json()["suggestions"] == suggestions
