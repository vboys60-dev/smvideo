"""``--window`` 的關閉收尾（關閉鈕與 ⌘Q 共用的 ``closing`` 處理）。"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from smartcut.core.models import JobKind, JobStatus, Project
from smartcut.core.progress import Cancelled
from smartcut.server.jobs import JobManager
from smartcut.server.native import confirm_and_shutdown
from smartcut.server.state import ServerState

EXAMPLE = Path(__file__).resolve().parents[2] / "contracts" / "examples" / "project.example.json"


@pytest.fixture
def state(tmp_path):
    state = ServerState(None, JobManager(), autosave_delay=60)  # 自動存檔在測試中不會觸發
    state.open(Project.model_validate_json(EXAMPLE.read_text(encoding="utf-8")), tmp_path / "project.smartcut.json")
    yield state
    state.jobs.shutdown(wait=True)


def _edit(state: ServerState, mark: str) -> None:
    state.commit(state.require().model_copy(update={"ui": {"mark": mark}}))


def _saved(state: ServerState) -> str:
    return state.require_path().read_text(encoding="utf-8")


def _running(state: ServerState, kind: JobKind = JobKind.RENDER) -> str:
    started = threading.Event()

    def run(on_progress, cancel):
        started.set()
        cancel.wait(10)
        _edit(state, "written-on-cancel")
        raise Cancelled()

    job = state.jobs.submit(kind, run)
    assert started.wait(5)
    return job.id


def _refuse_to_ask(message: str) -> bool:
    raise AssertionError("沒有工作時不該詢問")


def test_idle_close_saves_without_asking(state):
    _edit(state, "pending-autosave")
    assert confirm_and_shutdown(state, _refuse_to_ask) is True
    assert "pending-autosave" in _saved(state)


def test_declined_close_keeps_job_running(state):
    job_id = _running(state)
    assert confirm_and_shutdown(state, lambda message: False) is False
    assert state.jobs.get(job_id).status == JobStatus.RUNNING


def test_confirmed_close_waits_for_job_and_saves_its_result(state):
    job_id = _running(state)
    assert confirm_and_shutdown(state, lambda message: True) is True
    assert state.jobs.get(job_id).status == JobStatus.CANCELLED
    assert "written-on-cancel" in _saved(state)


def test_peaks_job_does_not_ask(state):
    job_id = _running(state, JobKind.PEAKS)
    assert confirm_and_shutdown(state, _refuse_to_ask) is True
    assert state.jobs.get(job_id).status == JobStatus.CANCELLED
