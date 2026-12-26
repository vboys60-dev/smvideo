"""專案檔存取與版本遷移（T17 擁有，PLAN 2.5）。"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from datetime import datetime
from os import PathLike
from pathlib import Path
from typing import Any

from smartcut.core.models import (
    PROJECT_SCHEMA_VERSION,
    Flag,
    Project,
    ProjectWarning,
    ProjectWarningCode,
    Span,
    VideoInput,
)

PROJECT_FILENAME = "project.smartcut.json"

_PATH_NODE_ID = re.compile(r"[AU][0-9]{2,}")
"""主軸與單元的 ID 格式（docs/contracts.md 第 3 節）。這兩種 ID 會進 ``RenderSpec.key``，再變成暫存資料夾名稱。"""

_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}
"""遷移鏈。``_MIGRATIONS[n]`` 把第 n 版的資料轉成第 n+1 版。目前專案檔只有第 1 版，因此沒有任何步驟。"""


# ---------------------------------------------------------------------------
# 讀取與儲存
# ---------------------------------------------------------------------------


def load_project(path: str | PathLike[str]) -> tuple[Project, list[ProjectWarning]]:
    """讀取專案檔：``migrate()`` → ``Project.model_validate`` → 解析輸入檔位置。

    輸入檔先用絕對路徑找，找不到改用相對於專案檔的 ``rel_path``（警告 ``INPUT_RELOCATED``，並更新 path）；
    都找不到記 ``INPUT_MISSING``。sha1／指紋不同記 ``INPUT_CHANGED``。不丟例外，除非檔案不是合法專案。
    """
    project_path = Path(os.path.abspath(path))
    raw = json.loads(project_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError(f"專案檔不是 JSON 物件：{project_path}")

    data, warnings = migrate(raw)
    project = Project.model_validate(data)
    ensure_serializable(project)
    if project.outline is not None:
        for node in (*project.outline.axes, *project.outline.units):
            if not _PATH_NODE_ID.fullmatch(node.id):
                raise ValueError(f"大綱節點的 ID 不合法：{node.id!r}")
    base_dir = project_path.parent

    video = project.inputs.video
    found = _locate_input("影片", video.path, video.rel_path, base_dir, warnings)
    if found is not None:
        video.path = str(found)
        if video_changed(video):
            warnings.append(_changed_warning("影片", found))

    for label, inp in (("字幕", project.inputs.srt), ("大綱", project.inputs.outline)):
        found = _locate_input(label, inp.path, inp.rel_path, base_dir, warnings)
        if found is not None:
            inp.path = str(found)
            if inp.sha1 is not None and _file_sha1(found) != inp.sha1:
                warnings.append(_changed_warning(label, found))

    return project, warnings


def ensure_serializable(project: Project) -> None:
    """專案裡有寫不進 UTF-8 專案檔的文字（不成對的 surrogate）時丟 ValueError。"""
    try:
        project.model_dump_json()
    except ValueError as exc:
        raise ValueError("內容含有無法存檔的字元（不成對的 surrogate），請移除後再試") from exc


def save_project(project: Project, path: str | PathLike[str], *, backup: bool = True) -> None:
    """原子寫入（先寫同資料夾的暫存檔再 ``os.replace``），``backup=True`` 時覆寫前把舊檔複製成 ``<path>.bak``。

    更新 ``updated_at``，並在輸入檔存在或 ``rel_path`` 尚為 None 時重算 ``path`` 與 ``rel_path``（否則保留原值）；
    JSON 以 UTF-8、``ensure_ascii=False``、縮排 2 寫出。
    """
    target = Path(os.path.abspath(path))
    target.parent.mkdir(parents=True, exist_ok=True)

    project.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    for inp in (project.inputs.video, project.inputs.srt, project.inputs.outline):
        if os.path.isfile(inp.path) or inp.rel_path is None:
            inp.path = os.path.abspath(inp.path)
            inp.rel_path = _relpath_or_none(inp.path, target.parent)

    text = json.dumps(project.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(target, text, backup=backup)


def atomic_write_text(target: Path, text: str, *, backup: bool = False) -> None:
    """寫入暫存檔、fsync、再 ``os.replace`` 換掉目標檔。失敗時目標檔保持原樣，暫存檔會被刪除。

    ``backup=True`` 時，覆寫前先把既有檔案複製成 ``<target>.bak``。
    """
    target = Path(target)
    data = text.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if backup and target.exists():
            _write_backup(target)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _fsync_dir(target.parent)


def file_stamp(path: str | PathLike[str]) -> tuple[int, int] | None:
    """檔案的 ``(mtime_ns, 大小)``，用來判斷是否被別的程式改過；檔案不存在時回傳 None。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def outline_warning(project: Project) -> ProjectWarning | None:
    """磁碟上的大綱 docx 和分析時不同時的警告（輸出仍使用專案裡已解析的大綱）。"""
    inp = project.inputs.outline
    if inp.sha1 is None or not os.path.isfile(inp.path):
        return None
    try:
        if _file_sha1(Path(inp.path)) == inp.sha1:
            return None
    except OSError:
        return ProjectWarning(
            code=ProjectWarningCode.INPUT_CHANGED, message="無法讀取大綱檔，無法確認是否有變更", path=inp.path
        )
    return _changed_warning("大綱", Path(inp.path))


def _write_backup(target: Path) -> None:
    bak = target.with_name(target.name + ".bak")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{bak.name}.", suffix=".tmp", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with open(target, "rb") as src, os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp, bak)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _fsync_dir(folder: Path) -> None:
    """盡力而為：讓 rename 落到磁碟；某些平台不支援對資料夾 fsync，失敗就忽略。"""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _relpath_or_none(path: str, base: Path) -> str | None:
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # Windows 不同磁碟機
        return None


# ---------------------------------------------------------------------------
# 輸入檔定位與變動偵測
# ---------------------------------------------------------------------------


def _locate_input(
    label: str,
    path: str,
    rel_path: str | None,
    base_dir: Path,
    warnings: list[ProjectWarning],
) -> Path | None:
    absolute = Path(path) if os.path.isabs(path) else base_dir / path
    if absolute.is_file():
        return Path(os.path.normpath(absolute))
    if rel_path:
        relocated = Path(os.path.normpath(base_dir / rel_path))
        if relocated.is_file():
            warnings.append(
                ProjectWarning(
                    code=ProjectWarningCode.INPUT_RELOCATED,
                    message=f"{label}的原始路徑找不到，已改用專案檔旁的相對路徑：{relocated}",
                    path=str(relocated),
                )
            )
            return relocated
    warnings.append(
        ProjectWarning(
            code=ProjectWarningCode.INPUT_MISSING,
            message=f"找不到{label}檔：{path}",
            path=path,
        )
    )
    return None


def _changed_warning(label: str, found: Path) -> ProjectWarning:
    return ProjectWarning(
        code=ProjectWarningCode.INPUT_CHANGED,
        message=(
            f"大綱檔內容已變更，目前的剪輯清單與輸出仍使用上次分析時的舊版大綱；要套用新內容請重新分析：{found}"
            if label == "大綱"
            else f"{label}檔內容與專案記錄不同（可能已被修改），請重新分析並確認：{found}"
        ),
        path=str(found),
    )


def video_changed(video: VideoInput) -> bool:
    """影片內容（大小、前後各 1MB）是否和專案記錄不同；檔案要存在。

    指紋的公式含 mtime，所以代入**記錄的** ``mtime_ns`` 重算：只改時間戳記（複製、搬家、touch）不算變更。
    """
    path = Path(video.path)
    if video.fingerprint is not None and video.mtime_ns is not None:
        return _file_fingerprint(path, video.mtime_ns) != video.fingerprint
    if video.size is not None:
        return path.stat().st_size != video.size
    return False


def _file_fingerprint(path: Path, mtime_ns: int | None = None) -> str:
    """指紋與快取共用同一個定義（``cache.fingerprint``）。"""
    from smartcut.core.cache import fingerprint

    return fingerprint(path, mtime_ns)


def _file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 版本遷移
# ---------------------------------------------------------------------------


def migrate(data: dict[str, Any]) -> tuple[dict[str, Any], list[ProjectWarning]]:
    """依序執行 v1→v2→… 的遷移，直到 ``PROJECT_SCHEMA_VERSION``。比目前版本新的檔案丟 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("專案檔內容必須是 JSON 物件")
    version = data.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError(f"專案檔的版本號不合法：{version!r}")
    if version > PROJECT_SCHEMA_VERSION:
        raise ValueError(
            f"專案檔版本 {version} 比這個版本的 smartcut 支援的版本 {PROJECT_SCHEMA_VERSION} 新，請升級 smartcut"
        )
    if version == PROJECT_SCHEMA_VERSION:
        return copy.deepcopy(data), []

    original = version
    result = copy.deepcopy(data)
    while version < PROJECT_SCHEMA_VERSION:
        step = _MIGRATIONS.get(version)
        if step is None:
            raise ValueError(f"缺少第 {version} 版到第 {version + 1} 版的遷移步驟")
        result = step(result)
        version += 1
        result["version"] = version
    warnings = [
        ProjectWarning(
            code=ProjectWarningCode.MIGRATED,
            message=f"專案檔已從第 {original} 版遷移到第 {PROJECT_SCHEMA_VERSION} 版",
        )
    ]
    return result, warnings


# ---------------------------------------------------------------------------
# 確認雜湊
# ---------------------------------------------------------------------------


def compute_confirm_hash(project: Project) -> str:
    """確認雜湊：所有影響輸出的欄位正規化後的 sha1 hex。

    包含：cutlist 各項的實際生效範圍與決定（Segment.effective、Gap.decision、Removal.span／decision）、
    Segment 影響學生版的欄位（有無手動範圍、locked、snapped、outline、range_index、overlap 的 original、是否 ORPHAN）、
    selections、highlights（selected、effective、order）、student、outputs、typos 的修正
    （decision、fixed_text）、settings 中影響輸出的部分（snap、silence、title_track、encode、heuristics.unreviewed_policy）、
    outline 中使用者改過的標題、時間、主軸對應的單元（unit_nos）與有無學生版編註（student_note），
    以及輸入檔內容（影片大小、SRT 與大綱的 sha1；換掉輸入檔要重新確認）。
    **不包含** ui、review、last_render、updated_at、suggestions、輸入檔路徑與 mtime（搬家或複製不會讓確認失效）。

    正規化：``selections`` 中等於 true 的項目與未列入者等價（都是包含），只保留 false；
    ``student.per_item`` 同理省略 keep；但有大綱已不存在的細項設為 cut 時，keep 會影響學生版規劃，要一併納入。
    """
    payload = {
        "cutlist": _cutlist_part(project),
        "selections": _selections_part(project),
        "highlights": _highlights_part(project),
        "student": _student_part(project),
        "outputs": project.outputs.model_dump(mode="json"),
        "typos": [
            {
                "id": t.id,
                "cue_id": t.cue_id,
                "char_start": t.char_start,
                "char_end": t.char_end,
                "original": t.original,
                "decision": str(t.decision),
                "fixed_text": t.fixed_text,
            }
            for t in project.typos
        ],
        "settings": {
            "snap": project.settings.snap.model_dump(mode="json"),
            "silence": project.settings.silence.model_dump(mode="json"),
            "title_track": project.settings.title_track.model_dump(mode="json"),
            "encode": project.settings.encode.model_dump(mode="json"),
            "unreviewed_policy": project.settings.heuristics.unreviewed_policy.model_dump(mode="json"),
        },
        "outline": _outline_part(project),
        "inputs": {
            "video_size": project.inputs.video.size,
            "srt_sha1": project.inputs.srt.sha1,
            "outline_sha1": project.inputs.outline.sha1,
        },
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _span(span: Span | None) -> list[int] | None:
    return None if span is None else [span.start_ms, span.end_ms]


def _cutlist_part(project: Project) -> dict[str, Any] | None:
    cutlist = project.cutlist
    if cutlist is None:
        return None
    return {
        "segments": [
            {
                "id": s.id,
                "unit_id": s.unit_id,
                "item_id": s.item_id,
                "axis_ids": list(s.axis_ids),
                "effective": _span(s.effective),
                "user": s.user is not None,
                "locked": s.locked,
                "snapped": _span(s.snapped),
                "outline": _span(s.outline),
                "range_index": s.range_index,
                "overlap": [_span(o.original) for o in s.overlap],
                "orphan": Flag.ORPHAN in s.flags,
            }
            for s in cutlist.segments
        ],
        "gaps": [{"id": g.id, "span": _span(g.span), "decision": str(g.decision)} for g in cutlist.gaps],
        "removals": [
            {
                "id": r.id,
                "kind": str(r.kind),
                "span": _span(r.span),
                "decision": str(r.decision),
            }
            for r in cutlist.removals
        ],
    }


def _selections_part(project: Project) -> dict[str, dict[str, bool]]:
    sel = project.selections
    return {
        name: {k: False for k, v in getattr(sel, name).items() if v is False}
        for name in ("unit_clips", "axis_clips", "condensed", "highlights")
    }


def _highlights_part(project: Project) -> dict[str, Any]:
    state = project.highlights
    return {
        "candidates": [{"id": c.id, "selected": c.selected, "effective": _span(c.effective)} for c in state.candidates],
        "order": list(state.order),
    }


def _student_part(project: Project) -> dict[str, Any]:
    student = project.student
    data = student.model_dump(mode="json")
    items = {i.id for u in project.outline.units for i in u.items} if project.outline else set()
    lost_cut = any(str(v) == "cut" and k not in items for k, v in student.per_item.items())
    data["per_item"] = {k: str(v) for k, v in student.per_item.items() if lost_cut or str(v) != "keep"}
    return data


def _outline_part(project: Project) -> dict[str, Any] | None:
    outline = project.outline
    if outline is None:
        return None
    return {
        "axes": [
            {
                "id": a.id,
                "title": a.title,
                "ranges": [_span(r) for r in a.ranges],
                "unit_nos": sorted(set(a.unit_nos)),  # 只看包含哪些單元，順序與重複不影響輸出
            }
            for a in outline.axes
            if a.edited
        ],
        "units": [{"id": u.id, "title": u.title, "range": _span(u.range)} for u in outline.units if u.edited],
        "items": [
            {
                "id": i.id,
                "title": i.title,
                "ranges": [_span(r) for r in i.ranges],
                "student_note": i.student_note is not None,
            }
            for u in outline.units
            for i in u.items
            if i.edited
        ],
    }
