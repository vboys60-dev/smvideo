"""媒體端點（T24 擁有）：``/media/video``（Range）、``/api/peaks``、``/api/cues``。規格見 docs/api.md「媒體」。"""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from smartcut.core.audio_scan import PEAK_LEVELS, PeaksFile, load_peaks
from smartcut.core.cache import cache_for
from smartcut.core.models import JobKind, JobStatus, Project
from smartcut.core.progress import CancelToken, ProgressCallback
from smartcut.core.retime import apply_typo_fixes
from smartcut.server import media
from smartcut.server.common import State, api_error, reply
from smartcut.server.state import ServerState

router = APIRouter()


def _video_file(project: Project) -> Path:
    video = Path(project.inputs.video.path)
    if not video.is_file():
        raise api_error(404, "NOT_FOUND", f"找不到影片檔：{video}")
    return video


@router.get("/media/video")
def video(request: Request, state: State):
    path = media.preview_path(_video_file(state.require()))
    media_type = "video/webm" if path.suffix.lower() == ".webm" else "video/mp4"
    return media.range_response(request, path, media_type)


def _peaks_job(state: ServerState, key: str, snapshot: Project):
    """同一支影片只開一個 peaks 工作；回傳進行中的或新開的。"""
    with state.lock:
        with suppress(KeyError):  # 沒開過，或紀錄已淘汰（早就結束了）
            job = state.jobs.get(state.peaks_jobs.get(key, ""))
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                return job

        def run(on_progress: ProgressCallback, cancel: CancelToken) -> dict[str, Any]:
            cancel.raise_if_cancelled()
            state.peaks_memo[key] = state.facade.peaks(snapshot, on_progress, cancel)
            return {"duration_ms": state.peaks_memo[key].duration_ms}

        job = state.jobs.submit(JobKind.PEAKS, run)
        state.peaks_jobs[key] = job.id
        return job


def _ready_peaks(state: ServerState, key: str, video_path: Path) -> PeaksFile | None:
    peaks = load_peaks(cache_for(video_path))
    if peaks is None:
        peaks = state.peaks_memo.get(key)
    if peaks is None or not all(os.path.isfile(p) for p in peaks.files.values()):
        return None
    return peaks


@router.get("/api/peaks")
def peaks(pps: int, state: State):
    if pps not in PEAK_LEVELS:
        raise api_error(400, "BAD_REQUEST", f"pps 只能是 {'、'.join(map(str, PEAK_LEVELS))}")
    with state.lock:
        project = state.require()
    video_path = _video_file(project)
    key = cache_for(video_path).dir.name
    ready = _ready_peaks(state, key, video_path)
    if ready is None:
        return reply(_peaks_job(state, key, project.model_copy(deep=True)), status=202)
    data = ready.read(pps)
    headers = {"X-Peaks-Pps": str(pps), "X-Duration-Ms": str(ready.duration_ms), "X-Peaks-Count": str(len(data))}
    return Response(data, media_type="application/octet-stream", headers=headers)


@router.get("/api/cues")
def cues(state: State, fixed: int = 0):
    if fixed not in (0, 1):
        raise api_error(400, "BAD_REQUEST", "fixed 只能是 0 或 1")
    with state.lock:
        loaded = state.load_cues()
        if fixed:
            loaded = apply_typo_fixes(loaded, state.require().typos)
    return reply(loaded)
