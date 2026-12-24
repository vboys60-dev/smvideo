"""呼叫使用者電腦上已登入的訂閱版 LLM CLI（T60a）。

和路徑 B、C 用同一份指示、資料與驗證器（``bundle``、``importer``），依單元分塊逐次呼叫。

字幕與大綱是不受信任的資料，所以：

- 只自動執行能確認「停得掉工具」的 CLI（claude、codex）；缺少必要參數就不執行。
- 一律在空的暫存資料夾執行、資料走 stdin、不經過 shell。
- 子行程環境移除 API 金鑰，避免改用按量計費的 API。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from smartcut.core.llm.bundle import build_input, instructions
from smartcut.core.llm.importer import Importer, Scope
from smartcut.core.llm.schema import result_schema
from smartcut.core.models import Cue, ImportReport, LlmTask, Project
from smartcut.core.progress import Cancelled, CancelToken, Progress, ProgressCallback

TOOL_NAMES = ("claude", "codex", "agy")
DEFAULT_TIMEOUT = 600.0
"""每個單元一次呼叫的逾時秒數。"""
DEFAULT_EFFORT = "medium"
SECRET_ENV_VARS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    }
)

_PROBE_TIMEOUT = 20.0
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,99}")
_EFFORT_NAME = re.compile(r"[a-z]{1,16}")

# claude：``claude --help`` 列出的別名與檔位。CLI 不能列出模型，所以只提供常用別名。
_CLAUDE_MODELS = (
    ("sonnet", "預設"),
    ("haiku", "較快、用量較小；檔位可能不生效"),
    ("opus", "高階，用量大"),
    ("fable", "高階，用量大"),
)
_CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_CLAUDE_REQUIRED = (
    "--tools",
    "--strict-mcp-config",
    "--setting-sources",
    "--system-prompt",
    "--permission-mode",
    "--output-format",
    "--model",
)

_CODEX_REQUIRED = (
    "--sandbox",
    "--disable",
    "--web-search",
    "--config",
    "--ignore-user-config",
    "--ignore-rules",
    "--ephemeral",
    "--skip-git-repo-check",
    "--output-last-message",
    "--model",
)
# 停掉這兩項才能確定模型不能執行指令或程式；``codex features list`` 沒有它們就不執行。
_CODEX_REQUIRED_FEATURES = ("shell_tool", "code_mode_host")
_CODEX_DISABLE_FEATURES = (
    *_CODEX_REQUIRED_FEATURES,
    "unified_exec",
    "multi_agent",
    "multi_agent_v2",
    "apps",
    "plugins",
    "remote_plugin",
    "hooks",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "in_app_browser",
    "computer_use",
    "image_generation",
    "view_image",
    "goals",
    "sleep_tool",
    "tool_suggest",
    "skill_mcp_dependency_install",
    "shell_snapshot",
    "memories",
)

_AGY_REASON = (
    "官方文件沒有提供停用工具與 MCP 的參數（非互動模式仍可能自動執行部分動作），"
    "smartcut 不會自動執行它。請改用 smartcut llm-export／llm-import。"
)


class LocalCliError(RuntimeError):
    """找不到或不能安全執行 CLI、參數不合法，或 CLI 執行失敗。"""


class _Timeout(Exception):
    pass


@dataclass(frozen=True)
class ModelChoice:
    name: str
    note: str = ""
    efforts: tuple[str, ...] = ()
    """這個模型支援的檔位；空的表示沿用工具層級的清單。"""


@dataclass(frozen=True)
class ToolInfo:
    name: str
    path: str | None = None
    version: str | None = None
    auto: bool = False
    """能否由 smartcut 自動執行。"""
    reason: str = ""
    """不能自動執行的原因。"""
    models: tuple[ModelChoice, ...] = ()
    models_note: str = ""
    efforts: tuple[str, ...] = ()
    default_model: str | None = None
    default_effort: str | None = None
    flags: frozenset[str] = frozenset()
    """這個版本的 ``--help`` 有列出的參數。"""
    disable_features: tuple[str, ...] = ()
    """codex：要停用的功能（只列這個版本認得的）。"""


# ---------------------------------------------------------------------------
# 行程
# ---------------------------------------------------------------------------


def child_env(executable: str | None = None, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """子行程環境：移除 API 金鑰；執行檔不在 PATH 時把它的資料夾加進去（npm 版需要同資料夾的 node）。"""
    source = os.environ if environ is None else environ
    env = {k: v for k, v in source.items() if k.upper() not in SECRET_ENV_VARS}
    if executable is not None:
        folder = os.path.dirname(executable)
        paths = env.get("PATH", "")
        if folder not in paths.split(os.pathsep):
            env["PATH"] = f"{folder}{os.pathsep}{paths}" if paths else folder
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    """結束整個行程群組（CLI 會再開子行程，只殺父行程會留下它們）。"""
    if os.name != "posix":
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        return
    for sig, grace in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            break
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            proc.poll()  # 回收父行程，否則群組一直存在
            try:
                os.killpg(proc.pid, 0)
            except OSError:
                break
            time.sleep(0.02)
    proc.wait()


def _run(
    argv: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    stdin_text: str = "",
    timeout: float,
    cancel: CancelToken | None = None,
) -> tuple[int, str, str]:
    """執行並回傳 ``(結束碼, stdout, stderr)``。輸入輸出走匿名暫存檔，不會因管線塞滿而卡住。"""
    group: dict[str, Any] = (
        {"start_new_session": True} if os.name == "posix" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    )
    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
        fin.write(stdin_text.encode("utf-8"))
        fin.seek(0)
        try:
            proc = subprocess.Popen(
                list(argv), stdin=fin, stdout=fout, stderr=ferr, cwd=cwd, env=dict(env), shell=False, **group
            )
        except OSError as exc:
            raise LocalCliError(f"無法執行 {argv[0]}：{exc}") from exc
        try:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if cancel is not None and cancel.is_cancelled:
                    raise Cancelled()
                if time.monotonic() >= deadline:
                    raise _Timeout()
                time.sleep(0.05)
        finally:
            _kill_tree(proc)
        fout.seek(0)
        ferr.seek(0)
        return proc.returncode, fout.read().decode("utf-8", "replace"), ferr.read().decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# 偵測
# ---------------------------------------------------------------------------


def search_dirs() -> list[str]:
    """PATH 加上常見安裝位置。相對路徑一律略過，避免執行到目前資料夾裡的同名檔案。"""
    home = Path.home()
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    common = [
        home / ".local" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".bun" / "bin",
        home / ".volta" / "bin",
        home / ".yarn" / "bin",
        home / "Library" / "pnpm",
        *sorted((home / ".nvm" / "versions" / "node").glob("*/bin"), reverse=True),
    ]
    dirs += [str(d) for d in common]
    return [d for d in dict.fromkeys(dirs) if os.path.isabs(d)]


def find_executable(name: str, dirs: Sequence[str] | None = None) -> str | None:
    for folder in search_dirs() if dirs is None else dirs:
        found = shutil.which(name, path=folder)
        if found:
            return os.path.abspath(found)
    return None


def _probe(path: str, *args: str) -> str | None:
    """執行查詢用的子命令（版本、說明、清單；不呼叫模型），失敗回傳 None。"""
    with tempfile.TemporaryDirectory(prefix="smartcut-cli-") as cwd:
        try:
            code, out, _err = _run([path, *args], cwd=cwd, env=child_env(path), timeout=_PROBE_TIMEOUT)
        except (LocalCliError, _Timeout):
            return None
    return out if code == 0 else None


def _has_flag(help_text: str, flag: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text) is not None


def _flags(help_text: str) -> frozenset[str]:
    return frozenset(re.findall(r"(?<![\w-])--[a-z][a-z-]*", help_text))


def _claude_info(path: str, version: str | None) -> ToolInfo:
    help_text = _probe(path, "--help") or ""
    missing = [f for f in _CLAUDE_REQUIRED if not _has_flag(help_text, f)]
    effort_ok = _has_flag(help_text, "--effort")
    return ToolInfo(
        name="claude",
        path=path,
        version=version,
        auto=not missing,
        reason=""
        if not missing
        else f"這個版本缺少停用工具需要的參數（{'、'.join(missing)}），請更新 claude，或改用 llm-export／llm-import。",
        models=tuple(ModelChoice(n, note) for n, note in _CLAUDE_MODELS),
        models_note="以上是常用別名；也可以用 --model 自行輸入完整模型名稱。",
        efforts=_CLAUDE_EFFORTS if effort_ok else (),
        default_model="sonnet",
        default_effort=DEFAULT_EFFORT if effort_ok else None,
        flags=_flags(help_text),
    )


def _codex_catalog(path: str) -> list[tuple[ModelChoice, str]]:
    """``codex debug models --bundled``：CLI 內建的模型清單（離線）。回傳 ``(選項, 說明原文)``。"""
    out = _probe(path, "debug", "models", "--bundled")
    try:
        entries = json.loads(out or "")["models"]
        result = []
        for entry in entries:
            slug = entry["slug"]
            if entry.get("visibility") != "list" or not _MODEL_NAME.fullmatch(slug):
                continue
            efforts = tuple(
                e["effort"]
                for e in entry.get("supported_reasoning_levels") or []
                if _EFFORT_NAME.fullmatch(e.get("effort", ""))
            )
            text = _printable(str(entry.get("description") or ""))
            result.append((ModelChoice(slug, text, efforts), text))
        return result
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def _codex_info(path: str, version: str | None) -> ToolInfo:
    help_text = _probe(path, "exec", "--help") or ""
    features = {}
    for line in (_probe(path, "features", "list") or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-1] in ("true", "false"):
            features[parts[0]] = " ".join(parts[1:-1])
    usable = {name for name, stage in features.items() if stage != "removed"}
    missing = [f for f in _CODEX_REQUIRED if not _has_flag(help_text, f)]
    missing += [f"功能開關 {f}" for f in _CODEX_REQUIRED_FEATURES if f not in usable]
    catalog = _codex_catalog(path)
    # 預設挑清單裡標示為平價的模型，不沿用 codex 自己的預設（通常是最高階的）。
    default = next((c for c, text in catalog if "affordable" in text.lower()), None)
    efforts = tuple(dict.fromkeys(e for c, _ in catalog for e in c.efforts))
    default_effort = None
    if default is not None and (not default.efforts or DEFAULT_EFFORT in default.efforts):
        default_effort = DEFAULT_EFFORT
    return ToolInfo(
        name="codex",
        path=path,
        version=version,
        auto=not missing,
        reason=""
        if not missing
        else f"這個版本無法確認能停用工具（缺少 {'、'.join(missing)}），請更新 codex，或改用 llm-export／llm-import。",
        models=tuple(c for c, _ in catalog),
        models_note="清單來自 codex 內建的模型目錄，你的帳號不一定全部可用；也可以用 --model 自行輸入。"
        if catalog
        else "這個版本無法列出模型，請用 --model 指定。",
        efforts=efforts or ("low", "medium", "high"),
        default_model=default.name if default else None,
        default_effort=default_effort,
        flags=_flags(help_text),
        disable_features=tuple(f for f in _CODEX_DISABLE_FEATURES if f in usable),
    )


def _agy_info(path: str, version: str | None) -> ToolInfo:
    return ToolInfo(
        name="agy",
        path=path,
        version=version,
        auto=False,
        reason=_AGY_REASON,
        models_note="請在終端機執行 agy models 查看。",
        efforts=("low", "medium", "high", "xhigh", "max"),
    )


_DETECTORS = {"claude": _claude_info, "codex": _codex_info, "agy": _agy_info}


def detect(name: str, dirs: Sequence[str] | None = None) -> ToolInfo:
    """偵測一個 CLI。只執行版本、說明、清單類的子命令。"""
    if name not in TOOL_NAMES:
        raise LocalCliError(f"不支援的工具：{name}（可用：{'、'.join(TOOL_NAMES)}）")
    path = find_executable(name, dirs)
    if path is None:
        return ToolInfo(name=name, reason="找不到執行檔（未安裝）。")
    out = _probe(path, "--version")
    version = next((line.strip() for line in _printable(out or "").splitlines() if line.strip()), None)
    return _DETECTORS[name](path, version[:100] if version else None)


def detect_all(dirs: Sequence[str] | None = None) -> list[ToolInfo]:
    return [detect(name, dirs) for name in TOOL_NAMES]


def choose_tool(name: str | None = None, dirs: Sequence[str] | None = None) -> ToolInfo:
    """指定工具，或依序挑第一個能自動執行的。不能自動執行時丟 ``LocalCliError``。"""
    if name is not None:
        info = detect(name, dirs)
        if not info.auto:
            raise LocalCliError(f"無法用 {name} 自動分析：{info.reason}")
        return info
    reasons = []
    for candidate in ("claude", "codex"):
        info = detect(candidate, dirs)
        if info.auto:
            return info
        reasons.append(f"{candidate}：{info.reason}")
    raise LocalCliError("沒有可以自動執行的 CLI（" + "；".join(reasons) + "）。可改用 llm-export／llm-import。")


# ---------------------------------------------------------------------------
# 命令與輸出
# ---------------------------------------------------------------------------


def resolve_choice(info: ToolInfo, model: str | None = None, effort: str | None = None) -> tuple[str, str | None]:
    """套用預設值並驗證。回傳 ``(模型, 檔位)``；檔位 None 表示不指定。"""
    if not info.auto:
        raise LocalCliError(f"無法用 {info.name} 自動分析：{info.reason}")
    model = model if model is not None else info.default_model
    if model is None:
        raise LocalCliError(f"無法決定 {info.name} 的預設模型，請用 --model 指定（smartcut llm-tools 可查看清單）。")
    if not _MODEL_NAME.fullmatch(model):
        raise LocalCliError(f"模型名稱不合法：{model!r}（只能用英數字與 . _ : / - [ ]，且要以英數字開頭）")
    entry = next((m for m in info.models if m.name == model), None)
    allowed = entry.efforts if entry and entry.efforts else info.efforts
    if effort is None:
        effort = info.default_effort if info.default_effort in allowed else None
    elif not allowed:
        raise LocalCliError(f"{info.name} 這個版本不支援指定檔位。")
    elif effort not in allowed:
        raise LocalCliError(f"{info.name} 的模型 {model} 不支援檔位 {effort!r}（可用：{'、'.join(allowed)}）")
    return model, effort


def build_command(info: ToolInfo, model: str, effort: str | None, system: str, output_path: str) -> list[str]:
    """組出命令。``model``、``effort`` 要先經過 ``resolve_choice``；資料一律由 stdin 送入，不在參數裡。"""
    assert info.path is not None
    if info.name == "claude":
        argv = [info.path, "-p", "--tools", "", "--strict-mcp-config", "--setting-sources", ""]
        argv += ["--permission-mode", "dontAsk", "--output-format", "json", f"--model={model}"]
        optional = ("--safe-mode", "--restricted", "--disable-slash-commands", "--no-chrome", "--no-session-persistence")
        argv += [flag for flag in optional if flag in info.flags]
        if effort:
            argv += ["--effort", effort]
        return [*argv, "--system-prompt", system]
    if info.name == "codex":
        argv = [info.path, "exec", "--sandbox", "read-only", "--web-search", "disabled"]
        argv += ["--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules"]
        argv += [flag for flag in ("--no-subagents", "--no-read-memories") if flag in info.flags]
        for feature in info.disable_features:
            argv += ["--disable", feature]
        argv += ["--config", 'approval_policy="never"', "--config", "project_doc_max_bytes=0"]
        if effort:
            argv += ["--effort", effort] if "--effort" in info.flags else ["--config", f'model_reasoning_effort="{effort}"']
        return [*argv, f"--model={model}", "--output-last-message", output_path, "-"]
    raise LocalCliError(f"無法用 {info.name} 自動分析：{info.reason}")


def system_prompt(task: LlmTask) -> str:
    """和 ``llm-export``、API 路徑相同的指示，附上輸出格式。"""
    schema = json.dumps(result_schema(task), ensure_ascii=False, separators=(",", ":"))
    return (
        f"{instructions(task)}\n\n## 輸出 JSON Schema\n{schema}\n\n"
        "待分析的資料是接下來的 JSON。不要使用任何工具，直接回覆結果 JSON。"
    )


def extract_result(text: str, task: LlmTask) -> list[Any] | None:
    """從回覆裡取出最後一個符合 ``{"task": ..., "items": [...]}`` 的 JSON（容許前後有說明或程式碼框）。"""
    decoder = json.JSONDecoder()
    items = None
    pos = 0
    while (start := text.find("{", pos)) != -1:
        try:
            value, pos = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            pos = start + 1
            continue
        if isinstance(value, dict) and value.get("task") == task.value and isinstance(value.get("items"), list):
            items = value["items"]
    return items


def _printable(text: str) -> str:
    """去掉終端機控制字元（CLI 的訊息可能夾帶模型產生的文字）。"""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    return "".join(c for c in text if c in "\n\t" or c.isprintable())


def _tail(text: str) -> str:
    lines = [line.strip() for line in _printable(text).splitlines() if line.strip()]
    errors = [line for line in lines if "error" in line.lower()]
    return " / ".join((errors or lines)[-3:])[-500:]


def _claude_reply(code: int, stdout: str, stderr: str) -> str:
    try:
        data = json.loads(stdout)
        if isinstance(data, list):
            data = next(d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result")
        result = data.get("result")
        failed = bool(data.get("is_error")) or data.get("subtype", "success") != "success"
    except (ValueError, StopIteration, AttributeError):
        data, result, failed = None, None, True
    if code != 0 or failed or not isinstance(result, str):
        detail = _tail(result) if isinstance(result, str) and result else _tail(stderr or stdout)
        if data is not None and not detail:
            detail = str(data.get("subtype"))
        raise LocalCliError(f"claude 執行失敗（結束碼 {code}）：{detail or '沒有輸出'}")
    return result


def call_cli(
    info: ToolInfo,
    model: str,
    effort: str | None,
    system: str,
    data: str,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: CancelToken | None = None,
) -> str:
    """呼叫一次 CLI，回傳模型最後的回覆文字。逾時丟內部例外、取消丟 ``Cancelled``。"""
    with tempfile.TemporaryDirectory(prefix="smartcut-llm-") as root:
        work = os.path.join(root, "work")  # 保持空的，作為 CLI 的工作目錄
        os.mkdir(work)
        last = os.path.join(root, "reply.txt")
        argv = build_command(info, model, effort, system, last)
        # codex 沒有系統提示的參數，指示和資料一起走 stdin
        stdin_text = data if info.name == "claude" else f"{system}\n\n{data}\n"
        code, out, err = _run(
            argv, cwd=work, env=child_env(info.path), stdin_text=stdin_text, timeout=timeout, cancel=cancel
        )
        if info.name == "claude":
            return _claude_reply(code, out, err)
        if code != 0:
            raise LocalCliError(f"{info.name} 執行失敗（結束碼 {code}）：{_tail(err or out) or '沒有輸出'}")
        try:
            return Path(last).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise LocalCliError(f"{info.name} 沒有產生回覆檔") from exc


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------


def _requests(project: Project, cues: Sequence[Cue], task: LlmTask) -> list[tuple[dict[str, Any], str]]:
    """每個單元一筆 ``(chunk, 資料 JSON)``。"""
    data = build_input(project, cues, task)
    return [
        (chunk, json.dumps({**data, "chunks": [chunk]}, ensure_ascii=False, separators=(",", ":")))
        for chunk in data["chunks"]
    ]


def estimate_chars(project: Project, cues: Sequence[Cue], task: LlmTask) -> tuple[int, int]:
    """``(呼叫次數, 將送出的字元數)``，供送出前確認。不含 CLI 自己附加的內容。"""
    task = LlmTask(task)
    requests = _requests(project, cues, task)
    fixed = len(system_prompt(task))
    return len(requests), sum(fixed + len(data) for _, data in requests)


def _targets(task: LlmTask, chunk: dict[str, Any]) -> list[str | None]:
    if task is LlmTask.MATCH:
        return [s["segment_id"] for s in chunk["segments"]]
    return [chunk["unit_id"]]


def run_task(
    project: Project,
    cues: Sequence[Cue],
    task: LlmTask,
    info: ToolInfo,
    model: str | None = None,
    effort: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: CancelToken | None = None,
    on_progress: ProgressCallback | None = None,
) -> ImportReport:
    """以單元為單位呼叫 CLI，結果交給 ``importer`` 驗證。不修改 project。

    逾時或回覆不是指定的 JSON：該單元記為「未判斷」。CLI 本身失敗（未登入、模型不存在、用量上限…）：
    第一個單元就失敗丟 ``LocalCliError``；之後才失敗則保留已有結果，其餘單元記為「未判斷」。
    """
    task = LlmTask(task)
    model, effort = resolve_choice(info, model, effort)
    if not timeout > 0:
        raise LocalCliError("逾時秒數必須大於 0。")
    if cancel is not None:
        cancel.raise_if_cancelled()

    requests = _requests(project, cues, task)
    importer = Importer(project, task, cues)
    system = system_prompt(task)
    broken = None
    for i, (chunk, data) in enumerate(requests):
        if cancel is not None:
            cancel.raise_if_cancelled()
        if on_progress is not None:
            label = chunk["unit_id"] or "全部字幕"
            on_progress(Progress(i / len(requests), f"{info.name} 分析 {label}（{i + 1}/{len(requests)}）"))
        failure = broken
        items = None
        if failure is None:
            try:
                reply = call_cli(info, model, effort, system, data, timeout, cancel)
            except _Timeout:
                failure = f"超過 {timeout:g} 秒沒有回覆（可用 --timeout 放寬）"
            except LocalCliError as exc:
                if i == 0:
                    raise
                failure = broken = str(exc)
            else:
                items = extract_result(reply, task)
                if items is None:
                    failure = "回應不符合指定的 JSON 格式"
        if failure is not None:
            for target in _targets(task, chunk):
                importer.undetermined(target, failure)
            continue
        scope = Scope(
            cue_ids=frozenset(c["id"] for c in chunk["cues"]),
            target_ids=frozenset(t for t in _targets(task, chunk) if t is not None),
        )
        for item in items:
            importer.add(item, scope)

    if on_progress is not None:
        on_progress(Progress(1.0, f"{info.name} 分析完成"))
    return importer.report()
