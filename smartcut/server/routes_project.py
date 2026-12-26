"""專案相關端點（T24 擁有）：health、env、project/new|open|save、project、recent、pick、upload、reveal。

規格見 docs/api.md「專案」。
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from smartcut import __version__
from smartcut.core import paths
from smartcut.core.cache import fingerprint
from smartcut.core.ffbin import FFmpegNotFound
from smartcut.core.models import (
    CONTRACT_VERSION,
    EditResponse,
    Inputs,
    Model,
    NewProjectRequest,
    OpenProjectRequest,
    OutlineInput,
    PathResponse,
    PickRequest,
    Project,
    ProjectOpened,
    ProjectWarning,
    ProjectWarningCode,
    SavedResponse,
    SrtInput,
    VideoInput,
)
from smartcut.core.probe import probe
from smartcut.core.project_io import ensure_serializable, load_project, save_project
from smartcut.core.recent import recent_add, recent_list
from smartcut.core.srt import SrtError, read_srt
from smartcut.server import picker, security
from smartcut.server.common import State, api_error, reply, to_json
from smartcut.server.state import ServerState

router = APIRouter()
log = logging.getLogger("smartcut.server")

PROJECT_PATH_HEADER = "X-Project-Path"
"""``GET /api/project`` 回應的 header：專案檔路徑（UTF-8 百分比編碼，前端用 ``decodeURIComponent``）。"""

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_UI_BYTES = 256 * 1024
_MAX_NAME_BYTES = 200


class RevealRequest(Model):
    path: str


# ---------------------------------------------------------------------------
# 開啟與建立（serve(project_path=…) 也用）
# ---------------------------------------------------------------------------


def _remember(path: Path, name: str) -> None:
    try:
        recent_add(path, name)
    except OSError:  # 最近清單寫不進去不影響開啟專案
        log.warning("無法更新最近開啟清單", exc_info=True)


def _flush_before_switch(state: ServerState, *, discard_unsaved: bool = False) -> None:
    if discard_unsaved:
        return
    try:
        state.flush()
    except (OSError, ValueError) as exc:
        raise api_error(500, "SAVE_FAILED", f"切換專案前存檔失敗：{exc}") from exc


def _is_upload(path: str) -> bool:
    uploads = os.path.realpath(paths.cache_root() / "uploads")
    return Path(path).is_file() and Path(os.path.realpath(path)).is_relative_to(uploads)


def _copy_new(source: Path, folder: Path, name: str) -> Path:
    """複製到 ``folder/name``：同名且內容相同就直接用，不同就改用 ``(2)``、``(3)``…，絕不覆蓋。"""
    data = source.read_bytes()
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = os.path.splitext(name)
    for n in itertools.count(1):
        target = folder / (name if n == 1 else f"{stem} ({n}){suffix}")
        try:
            fh = open(target, "xb")
        except FileExistsError:
            if target.is_file() and target.read_bytes() == data:
                return target
            continue
        try:
            with fh:
                fh.write(data)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def _adopt_uploads(project: Project, folder: Path) -> bool:
    """只在上傳快取裡的字幕、大綱複製到 ``folder/來源`` 並改指過去（快取的原檔不動）；有搬回傳 True。
    兩個檔案各自獨立：一個失敗照樣處理另一個，最後才丟出 OSError。"""
    moved, failed = False, None
    for inp in (project.inputs.srt, project.inputs.outline):
        if not _is_upload(inp.path):
            continue
        try:
            inp.path = str(_copy_new(Path(inp.path), folder / "來源", Path(inp.path).name))
            moved = True
        except OSError as exc:
            failed = exc
    if failed is not None:
        raise failed
    return moved


def _adopt_on_open(project: Project, folder: Path, warnings: list[ProjectWarning]) -> bool:
    """``_adopt_uploads`` 並在 ``warnings`` 說明每個檔案的結果；複製失敗不擋開啟。有搬回傳 True。"""
    inputs = (("字幕", project.inputs.srt), ("大綱", project.inputs.outline))
    before = [inp.path for _, inp in inputs]
    try:
        _adopt_uploads(project, folder)
    except OSError:
        log.warning("無法把快取裡的來源檔複製到輸出資料夾", exc_info=True)
    moved = False
    for (label, inp), old in zip(inputs, before):
        if inp.path != old:
            moved = True
            # 載入時的警告跟著指到新路徑，狀態列才能照路徑取代它
            warnings[:] = [w.model_copy(update={"path": inp.path}) if w.path == old else w for w in warnings]
            message = f"{label}原本只在暫存快取，已複製到 {inp.path}"
        elif _is_upload(old):
            message = f"{label}原本只在暫存快取，沒有複製成功，清理快取後會找不到：{old}"
        else:
            continue
        warnings.append(ProjectWarning(code=ProjectWarningCode.INPUT_RELOCATED, message=message, path=inp.path))
    return moved


def open_project_file(state: ServerState, raw_path: str, *, discard_unsaved: bool = False) -> ProjectOpened:
    path = Path(os.path.abspath(os.path.expanduser(raw_path)))
    with state.lock:
        state.ensure_switchable()
        if not path.is_file():
            raise api_error(404, "NOT_FOUND", f"找不到專案檔：{path}")
        _flush_before_switch(state, discard_unsaved=discard_unsaved)  # 重新開啟同一個檔案時，先寫出尚未存的修改再讀
        try:
            project, warnings = load_project(path)
        except (ValueError, OSError) as exc:
            raise api_error(422, "INVALID_PROJECT", f"無法開啟專案檔：{exc}") from exc
        # 專案可能整個資料夾搬過：輸出一律以專案檔所在資料夾為準
        project.output_dir = str(path.parent)
        moved = _adopt_on_open(project, path.parent, warnings)
        state.open(project, path, warnings)
        if moved:
            state.commit(project, save_now=True, backup=False)  # 失敗走既有的「儲存失敗」顯示
        _remember(path, project.name)
        return ProjectOpened(path=str(path), project=state.require(), warnings=warnings)


def _input_file(label: str, raw_path: str) -> Path:
    path = Path(os.path.abspath(os.path.expanduser(raw_path))) if raw_path.strip() else None
    if path is None or not path.is_file():
        raise api_error(400, "INPUT_NOT_FOUND", f"找不到{label}檔：{raw_path}")
    return path


def _sha1(path: Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha1").hexdigest()


def _set_aside(project_path: Path) -> None:
    """同一個輸出資料夾已有專案時改名保留，不直接蓋掉使用者做過的修改。"""
    if not project_path.exists():
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    project_path.rename(project_path.with_name(f"{project_path.stem}.{stamp}{project_path.suffix}"))


def _build_project(request: NewProjectRequest) -> tuple[Project, Path]:
    video = _input_file("影片", request.video)
    srt = _input_file("字幕", request.srt)
    outline = _input_file("大綱", request.outline)
    try:
        media = probe(video)
    except FFmpegNotFound:
        media = None  # 分析時才會需要；GET /api/env 有安裝說明
    except ValueError as exc:
        raise api_error(400, "BAD_REQUEST", f"無法讀取影片：{exc}") from exc
    try:
        _, encoding = read_srt(srt)
        srt_sha1 = _sha1(srt)
    except SrtError as exc:
        raise api_error(400, "BAD_REQUEST", str(exc)) from exc
    except OSError as exc:
        raise api_error(400, "BAD_REQUEST", f"無法讀取字幕檔：{srt}（{exc.strerror}）") from exc
    try:
        outline_sha1 = _sha1(outline)
    except OSError as exc:
        raise api_error(400, "BAD_REQUEST", f"無法讀取大綱檔：{outline}（{exc.strerror}）") from exc

    raw_output = (request.output_dir or "").strip()
    if raw_output:
        output_dir = Path(os.path.abspath(os.path.expanduser(raw_output)))
    else:
        output_dir = paths.default_output_dir(video)
    stat = video.stat()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    project = Project(
        app_version=__version__,
        id=str(uuid.uuid4()),
        name=(request.name or "").strip() or video.stem,
        created_at=now,
        updated_at=now,
        inputs=Inputs(
            video=VideoInput(
                path=str(video), size=stat.st_size, mtime_ns=stat.st_mtime_ns, fingerprint=fingerprint(video)
            ),
            srt=SrtInput(path=str(srt), sha1=srt_sha1, encoding=encoding),
            outline=OutlineInput(path=str(outline), sha1=outline_sha1),
        ),
        output_dir=str(output_dir),
        media=media,
    )
    return project, paths.project_file(output_dir)


# ---------------------------------------------------------------------------
# 端點
# ---------------------------------------------------------------------------


@router.get("/api/health")
def health():
    return {"ok": True, "version": __version__, "contract_version": CONTRACT_VERSION}


@router.get("/api/env")
def env(state: State):
    # 只有 macOS 的前端顯示「在 Finder 顯示」
    report = state.facade.env().model_copy(update={"can_reveal": sys.platform == "darwin"})
    return to_json(report)


@router.post("/api/project/new")
def new_project(request: NewProjectRequest, state: State):
    with state.lock:
        state.ensure_switchable()
        project, path = _build_project(request)
        ensure_serializable(project)  # 要在 _set_aside 改名舊專案之前檢查
        _flush_before_switch(state, discard_unsaved=request.discard_unsaved)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _adopt_uploads(project, path.parent)  # 要在 _set_aside 之前：失敗時舊專案還沒被改名
            _set_aside(path)
            save_project(project, path)
        except OSError as exc:
            raise api_error(400, "BAD_REQUEST", f"無法寫入輸出資料夾：{exc}") from exc
        state.open(project, path)
        _remember(path, project.name)
        return reply(ProjectOpened(path=str(path), project=state.require()))


@router.post("/api/project/open")
def open_project(request: OpenProjectRequest, state: State):
    with state.lock:  # 序列化回應時專案不能被改
        return reply(open_project_file(state, request.path, discard_unsaved=request.discard_unsaved))


@router.get("/api/project")
def get_project(state: State):
    with state.lock:
        project = state.require()
        header = quote(str(state.require_path()), safe="")
        return reply(project, headers={PROJECT_PATH_HEADER: header})


@router.get("/api/project/status")
def get_status(state: State):
    return reply(state.status())


@router.put("/api/project/ui")
def put_project_ui(ui: dict[str, Any], state: State):
    """儲存 ``project.ui``（整份取代）。純介面狀態，不影響確認 hash，分析中也可以存。"""
    try:
        data = json.dumps(ui, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ValueError as exc:  # NaN、Infinity、不成對的 surrogate
        raise api_error(400, "BAD_REQUEST", "ui 只能包含合法的 JSON 值") from exc
    if len(data) > MAX_UI_BYTES:
        raise api_error(400, "BAD_REQUEST", "ui 資料太大")
    with state.lock:
        state.commit(state.require().model_copy(update={"ui": ui}), backup=False)
        return reply(EditResponse(item=ui, estimates=state.estimates()))


@router.post("/api/project/save")
def save(state: State):
    with state.lock:
        try:
            saved_at = state.save_now()
        except (OSError, ValueError) as exc:
            raise api_error(500, "SAVE_FAILED", f"存檔失敗：{exc}") from exc
        return reply(SavedResponse(path=str(state.require_path()), saved_at=saved_at))


@router.get("/api/recent")
def recent():
    return reply(recent_list())


@router.post("/api/pick")
def pick(request: PickRequest):
    try:
        path = picker.pick(request.kind, request.start_dir)
    except picker.PickerUnsupported as exc:
        raise api_error(501, "PICKER_UNSUPPORTED", str(exc)) from exc
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        raise api_error(500, "PICKER_FAILED", f"選檔對話框發生錯誤：{exc}") from exc
    return reply(PathResponse(path=path))


def _upload_name(header: str, kind: str) -> str:
    name = unquote(header).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    suffix = f".{kind}"
    if not name.lower().endswith(suffix) or len(name) == len(suffix):
        raise api_error(400, "BAD_REQUEST", f"X-Filename 必須是 {suffix} 檔名")
    stem = name[: -len(suffix)]
    while len(stem.encode("utf-8")) > _MAX_NAME_BYTES:
        stem = stem[:-1]
    return stem + name[-len(suffix) :]


def _store_upload(name: str, data: bytes) -> str:
    folder = paths.cache_root() / "uploads" / hashlib.sha1(data).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    fd, partial = tempfile.mkstemp(dir=folder, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(partial, target)
    finally:
        Path(partial).unlink(missing_ok=True)
    return str(target)


@router.post("/api/upload")
async def upload(kind: str, request: Request):
    if kind not in ("srt", "docx"):
        raise api_error(400, "BAD_REQUEST", "kind 只能是 srt 或 docx")
    name = _upload_name(request.headers.get("x-filename", ""), kind)
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_UPLOAD_BYTES:
            raise api_error(413, "TOO_LARGE", "檔案太大（上限 20MB）")
    path = await run_in_threadpool(_store_upload, name, bytes(data))
    return reply(PathResponse(path=path))


def path_allowed(state: ServerState, path: str) -> bool:
    """``/api/reveal`` 可以使用的路徑：輸出資料夾（含裡面的輸出檔、report.md）與專案登記的輸入檔、專案檔。
    其他一律拒絕（符號連結以實際指向的位置判斷）。"""
    with state.lock:
        project = state.require()
        inputs = project.inputs
        registered = {str(state.require_path()), inputs.video.path, inputs.srt.path, inputs.outline.path}
    if security.check_path_allowed(path, registered):
        return True
    return "\0" not in path and Path(os.path.realpath(path)).is_relative_to(os.path.realpath(project.output_dir))


@router.post("/api/reveal")
def reveal(request: RevealRequest, state: State):
    if not path_allowed(state, request.path):
        raise api_error(403, "PATH_NOT_ALLOWED", "這個路徑不屬於目前的專案")
    try:
        picker.reveal(request.path)
    except FileNotFoundError as exc:
        raise api_error(404, "NOT_FOUND", str(exc)) from exc
    except picker.PickerUnsupported as exc:
        raise api_error(501, "PICKER_UNSUPPORTED", str(exc)) from exc
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        raise api_error(500, "PICKER_FAILED", f"無法顯示檔案：{exc}") from exc
    return {"ok": True}
