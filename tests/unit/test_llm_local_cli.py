"""T60a：訂閱版 CLI 的偵測與呼叫。全部用假的可執行檔，不呼叫任何模型。"""

from __future__ import annotations

import json
import os
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from smartcut import cli
from smartcut.core import srt
from smartcut.core.llm import local_cli
from smartcut.core.llm.importer import UNDETERMINED
from smartcut.core.models import LlmTask
from smartcut.core.progress import Cancelled, CancelToken
from smartcut.core.project_io import load_project, save_project

pytestmark = pytest.mark.skipif(os.name != "posix", reason="假執行檔用 shebang，僅限 POSIX")

# 假 CLI：記錄收到的參數、環境、工作目錄與 stdin；行為由 FAKE_MODE 控制。
_COMMON = """
import json, os, subprocess, sys, time

args = sys.argv[1:]
LOG = {log!r}
MODE = os.environ.get("FAKE_MODE", "ok")

def record():
    stdin = sys.stdin.read()
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"args": args, "env": dict(os.environ), "cwd": os.getcwd(),
                             "ls": os.listdir("."), "stdin": stdin}}) + "\\n")
    with open(LOG, encoding="utf-8") as f:
        return stdin, sum(1 for _ in f)

def reply(stdin):
    data = json.loads(stdin[stdin.index('{{"format"'):])
    chunk = data["chunks"][0]
    items = [{{"segment_id": s["segment_id"], "verdict": "match", "best_span": None, "reason": "內容符合",
              "evidence_cue_ids": [c["id"] for c in chunk["cues"]
                                   if c["start_ms"] < s["end_ms"] and c["end_ms"] > s["start_ms"]][:1],
              "confidence": 0.9}} for s in chunk["segments"]]
    text = json.dumps({{"task": data["task"], "items": items}}, ensure_ascii=False)
    return "```json\\n" + text + "\\n```"

def behave(call):
    if MODE == "sleep":
        child = subprocess.Popen(["sleep", "60"])
        open(LOG + ".child", "w").write(str(child.pid))
        time.sleep(60)
    if MODE == "fail" or (MODE == "fail-second" and call >= 2):
        sys.stderr.write("ERROR: not logged in\\n")
        sys.exit(1)
"""

_CLAUDE = """
HELP = os.environ.get("FAKE_HELP") or (
    "--tools --strict-mcp-config --setting-sources --system-prompt --permission-mode --output-format "
    "--model --effort --safe-mode --restricted --disable-slash-commands --no-chrome --no-session-persistence")
if args == ["--version"]:
    print("9.9.9 (Fake Claude)")
elif args == ["--help"]:
    print(HELP)
else:
    stdin, call = record()
    behave(call)
    text = "抱歉，我不確定" if MODE == "garbage" else reply(stdin)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": MODE == "is-error", "result": text}))
"""

_CODEX = """
FLAGS = ("--sandbox --disable --web-search --config --ignore-user-config --ignore-rules --ephemeral "
         "--skip-git-repo-check --output-last-message --model --effort --no-subagents")
CATALOG = {"models": [
    {"slug": "fake-big", "visibility": "list", "description": "Most capable model.",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "max"}]},
    {"slug": "fake-small", "visibility": "list", "description": "Fast and affordable model.",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}]},
    {"slug": "fake-hidden", "visibility": "hide", "description": "internal"},
]}
if args == ["--version"]:
    print("codex-cli 9.9.9")
elif args == ["exec", "--help"]:
    print(FLAGS)
elif args == ["features", "list"]:
    print("shell_tool   stable   true")
    print(os.environ.get("FAKE_FEATURE", "code_mode_host") + "   stable   true")
    print("apps   stable   true")
    print("plugins   removed   false")
elif args == ["debug", "models", "--bundled"]:
    print(json.dumps(CATALOG))
else:
    stdin, call = record()
    behave(call)
    open(args[args.index("--output-last-message") + 1], "w", encoding="utf-8").write(reply(stdin))
"""


class Fakes:
    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        self.root = root

    def add(self, name: str, body: str) -> None:
        path = self.bin / name
        head = f"#!{sys.executable}\n" + _COMMON.format(log=str(self.root / f"{name}.log"))
        path.write_text(head + textwrap.dedent(body), encoding="utf-8")
        path.chmod(0o755)

    def calls(self, name: str) -> list[dict]:
        log = self.root / f"{name}.log"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    @property
    def dirs(self) -> list[str]:
        return [str(self.bin)]


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    f = Fakes(tmp_path)
    f.add("claude", _CLAUDE)
    f.add("codex", _CODEX)
    f.add("agy", 'print("1.0.0") if args == ["--version"] else sys.exit(3)\n')
    monkeypatch.setattr(local_cli, "search_dirs", lambda: f.dirs)
    return f


@pytest.fixture
def project(example_project, example_cues, monkeypatch):
    example_project.suggestions = []
    monkeypatch.setattr(srt, "read_srt", lambda path: (example_cues, "utf-8"))
    return example_project


def _run(project, cues, tool="claude", **kwargs):
    return local_cli.run_task(project, cues, LlmTask.MATCH, local_cli.detect(tool), **kwargs)


# -- 偵測 ------------------------------------------------------------------


def test_detect_all(fakes):
    claude, codex, agy = local_cli.detect_all()
    assert claude.auto and claude.version == "9.9.9 (Fake Claude)"
    assert claude.path == str(fakes.bin / "claude")
    assert (claude.default_model, claude.default_effort) == ("sonnet", "medium")
    assert codex.auto and (codex.default_model, codex.default_effort) == ("fake-small", "medium")
    assert [m.name for m in codex.models] == ["fake-big", "fake-small"]
    assert codex.disable_features == ("shell_tool", "code_mode_host", "apps")
    assert not agy.auto and agy.version == "1.0.0" and "llm-export" in agy.reason
    assert not any(fakes.calls(n) for n in local_cli.TOOL_NAMES)  # 偵測不送任何內容


def test_not_installed(tmp_path):
    info = local_cli.detect("claude", [str(tmp_path)])
    assert info.path is None and not info.auto and "未安裝" in info.reason
    with pytest.raises(local_cli.LocalCliError):
        local_cli.choose_tool(None, [str(tmp_path)])


def test_relative_path_entries_are_ignored(monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([".", "bin", "/usr/bin"]))
    dirs = local_cli.search_dirs()
    assert "/usr/bin" in dirs and all(os.path.isabs(d) for d in dirs)


def test_missing_safety_flags_disables_auto_run(fakes, monkeypatch):
    monkeypatch.setenv("FAKE_HELP", "--model --output-format --allowed-tools")
    info = local_cli.detect("claude")
    assert not info.auto and "--tools" in info.reason
    assert local_cli.choose_tool().name == "codex"
    monkeypatch.setenv("FAKE_FEATURE", "something_else")
    assert "code_mode_host" in local_cli.detect("codex").reason
    with pytest.raises(local_cli.LocalCliError, match="沒有可以自動執行"):
        local_cli.choose_tool()


@pytest.mark.parametrize("model", ["--dangerously-skip-permissions", "-x", "", "a b", "a;rm", "a\n", "x" * 101])
def test_model_name_cannot_be_a_flag(fakes, model):
    with pytest.raises(local_cli.LocalCliError, match="模型名稱"):
        local_cli.resolve_choice(local_cli.detect("claude"), model)


def test_custom_model_and_effort(fakes):
    claude, codex = local_cli.detect("claude"), local_cli.detect("codex")
    assert local_cli.resolve_choice(claude, "my-model[1m]", "high") == ("my-model[1m]", "high")
    assert local_cli.resolve_choice(codex, "other", "max") == ("other", "max")
    with pytest.raises(local_cli.LocalCliError, match="檔位"):
        local_cli.resolve_choice(codex, "fake-small", "max")
    with pytest.raises(local_cli.LocalCliError, match="檔位"):
        local_cli.resolve_choice(claude, "sonnet", "--x")
    with pytest.raises(local_cli.LocalCliError, match="agy"):
        local_cli.choose_tool("agy")


# -- 呼叫 ------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_run_task_is_isolated(fakes, project, example_cues, monkeypatch, tool):
    for name in local_cli.SECRET_ENV_VARS:
        monkeypatch.setenv(name, "secret-value")
    monkeypatch.setenv("KEEP_ME", "1")
    before = project.model_dump(mode="json")

    report = _run(project, example_cues, tool)

    assert project.model_dump(mode="json") == before
    assert report.accepted and not report.rejected and not report.undetermined
    assert all(s.source == "llm" and s.status == "open" for s in report.accepted)
    calls = fakes.calls(tool)
    assert len(calls) == local_cli.estimate_chars(project, example_cues, LlmTask.MATCH)[0] > 1
    for call in calls:
        assert not local_cli.SECRET_ENV_VARS & set(call["env"]) and call["env"]["KEEP_ME"] == "1"
        assert call["ls"] == [] and not os.path.exists(call["cwd"])  # 空的暫存資料夾，用完刪除
        assert not any("這個法服" in a for a in call["args"])  # 字幕不放在參數裡
        assert "segment_id" in call["stdin"]
    args = calls[0]["args"]
    if tool == "claude":
        assert args[args.index("--tools") + 1] == "" and "--strict-mcp-config" in args
        assert args[args.index("--setting-sources") + 1] == "" and "--safe-mode" in args
        assert "--model=sonnet" in args and args[args.index("--effort") + 1] == "medium"
        assert "不得改寫" in args[args.index("--system-prompt") + 1]
        assert calls[0]["stdin"].startswith('{"format"')
    else:
        assert args[args.index("--sandbox") + 1] == "read-only" and args[-1] == "-"
        assert args[args.index("--web-search") + 1] == "disabled" and "--ignore-user-config" in args
        assert {"shell_tool", "code_mode_host"} <= {args[i + 1] for i, a in enumerate(args) if a == "--disable"}
        assert "--model=fake-small" in args
        assert "不得改寫" in calls[0]["stdin"]


def test_match_rejects_segment_from_another_chunk(fakes, project, example_cues, monkeypatch):
    def reply(info, model, effort, system, data, timeout, cancel):
        items = []
        if json.loads(data)["chunks"][0]["unit_id"] == "U01":
            items.append({
                "segment_id": "S0006",  # U02 未鎖定段落
                "verdict": "match",
                "best_span": None,
                "reason": "內容符合",
                "evidence_cue_ids": ["C0110"],
                "confidence": 0.9,
            })
        return json.dumps({"task": "match", "items": items})

    monkeypatch.setattr(local_cli, "call_cli", reply)
    report = _run(project, example_cues)
    assert not report.accepted
    assert [(r.id, r.field) for r in report.rejected] == [("S0006", "segment_id")]


@pytest.mark.parametrize("mode", ["fail", "is-error"])
def test_first_call_failure_raises(fakes, project, example_cues, monkeypatch, mode):
    monkeypatch.setenv("FAKE_MODE", mode)
    with pytest.raises(local_cli.LocalCliError, match="claude 執行失敗"):
        _run(project, example_cues)
    assert len(fakes.calls("claude")) == 1


def test_later_failure_keeps_results(fakes, project, example_cues, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "fail-second")
    report = _run(project, example_cues)
    assert report.accepted
    assert report.undetermined and all("not logged in" in r.reason for r in report.undetermined)
    assert len(fakes.calls("claude")) == 2  # 失敗後不再繼續呼叫


def test_garbage_reply_is_undetermined(fakes, project, example_cues, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "garbage")
    report = _run(project, example_cues)
    assert not report.accepted and report.undetermined
    assert all(r.reason.startswith(UNDETERMINED) for r in report.undetermined)


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        if os.path.isdir("/proc/self"):
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _wait_dead(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


def test_timeout_kills_the_process_tree(fakes, project, example_cues, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    info = local_cli.detect("claude")
    with pytest.raises(local_cli._Timeout):
        local_cli.call_cli(info, "sonnet", None, "s", "{}", timeout=1.5)
    assert _wait_dead(int((fakes.root / "claude.log.child").read_text()))
    monkeypatch.setattr(local_cli, "chunk_requests", lambda *a: [({"unit_id": "U01", "segments": [{"segment_id": "S0002"}]}, '{"format":1}')])
    report = local_cli.run_task(project, example_cues, LlmTask.MATCH, info, timeout=0.5)
    assert "超過" in report.undetermined[0].reason


def test_cancel_kills_the_process_tree(fakes, project, example_cues, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    info = local_cli.detect("claude")
    token = CancelToken()
    child = fakes.root / "claude.log.child"

    def cancel_when_started():
        while not (child.exists() and child.read_text()):
            time.sleep(0.02)
        token.cancel()

    threading.Thread(target=cancel_when_started, daemon=True).start()
    with pytest.raises(Cancelled):
        local_cli.run_task(project, example_cues, LlmTask.MATCH, info, timeout=30, cancel=token)
    assert _wait_dead(int(child.read_text()))


def test_extract_result():
    good = '{"task":"typos","items":[1]}'
    assert local_cli.extract_result(f"說明 {{不是 JSON}}\n```json\n{good}\n```", LlmTask.TYPOS) == [1]
    assert local_cli.extract_result('{"task":"match","items":[]}', LlmTask.TYPOS) is None
    assert local_cli.extract_result("{" * 100_000, LlmTask.TYPOS) is None


# -- 命令列 ----------------------------------------------------------------


@pytest.fixture
def project_file(tmp_path, example_project, example_cues):
    subtitles = tmp_path / "course.srt"
    srt.write_srt(example_cues, subtitles)
    example_project.suggestions = []
    example_project.inputs.srt = example_project.inputs.srt.model_copy(update={"path": str(subtitles), "sha1": None})
    path = tmp_path / "project.smartcut.json"
    save_project(example_project, path)
    return path


def test_cli_llm_tools(fakes, capsys):
    (fakes.bin / "agy").unlink()
    assert cli.main(["llm-tools"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "9.9.9 (Fake Claude)" in out and "模型 sonnet、檔位 medium" in out
    assert "fake-small" in out and "agy：未安裝" in out


def test_cli_llm_auto(fakes, project_file, capsys):
    assert cli.main(["llm-auto", str(project_file), "--task", "match", "--yes"]) == cli.EXIT_OK
    assert "待接受的建議" in capsys.readouterr().out
    project, _ = load_project(project_file)
    assert project.suggestions and all(s.status == "open" for s in project.suggestions)


def test_cli_llm_auto_needs_confirmation(fakes, project_file, monkeypatch, capsys):
    def no_input(*args):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)
    assert cli.main(["llm-auto", str(project_file), "--task", "match"]) == cli.EXIT_ERROR
    assert not fakes.calls("claude")
    assert "未送出" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("extra", "message"),
    [(["--tool", "agy"], "llm-export"), (["--model=--bare"], "模型名稱"), (["--effort", "huge"], "檔位")],
)
def test_cli_llm_auto_refuses(fakes, project_file, capsys, extra, message):
    assert cli.main(["llm-auto", str(project_file), "--task", "match", "--yes", *extra]) == cli.EXIT_ERROR
    assert message in capsys.readouterr().err
    assert not any(fakes.calls(n) for n in local_cli.TOOL_NAMES)
