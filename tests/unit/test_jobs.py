"""JobManager：已結束工作的淘汰與閉包釋放。"""

from __future__ import annotations

import gc
import threading
import time
import weakref

import pytest

from smartcut.core.models import JobKind, JobStatus
from smartcut.server import jobs as jobs_module
from smartcut.server.jobs import JobManager


@pytest.fixture
def manager():
    jobs = JobManager()
    yield jobs
    jobs.shutdown(wait=True)


def _wait_done(manager: JobManager, job_id: str) -> None:
    deadline = time.monotonic() + 5
    while manager.get(job_id).status != JobStatus.DONE:
        assert time.monotonic() < deadline, manager.get(job_id)
        time.sleep(0.005)


def _quick(on_progress, cancel):
    return None


def test_old_finished_jobs_are_dropped(manager):
    release = threading.Event()

    def blocked(on_progress, cancel):
        release.wait(5)

    stuck = manager.submit(JobKind.RENDER, blocked)  # 最早送出、最晚結束
    finished = []
    for _ in range(jobs_module.MAX_FINISHED + 5):
        finished.append(manager.submit(JobKind.ANALYZE, _quick).id)
        _wait_done(manager, finished[-1])

    probe = manager.submit(JobKind.ANALYZE, blocked)
    assert manager.get(stuck.id).status != JobStatus.DONE
    with pytest.raises(KeyError):
        manager.get(finished[0])
    assert sum(j.status == JobStatus.DONE for j in manager.list()) == jobs_module.MAX_FINISHED

    release.set()
    _wait_done(manager, stuck.id)
    _wait_done(manager, probe.id)
    manager.submit(JobKind.ANALYZE, _quick)
    assert manager.get(stuck.id).status == JobStatus.DONE  # 依結束時間淘汰，剛結束的還查得到


def test_finished_job_releases_closure(manager):
    class Payload:
        pass

    def make():
        payload = Payload()

        def fn(on_progress, cancel):
            assert payload

        return fn, weakref.ref(payload)

    fn, ref = make()
    job = manager.submit(JobKind.ANALYZE, fn)
    del fn
    _wait_done(manager, job.id)
    deadline = time.monotonic() + 5
    while ref() is not None:
        assert time.monotonic() < deadline, "工作結束後閉包仍抓著快照"
        gc.collect()
        time.sleep(0.005)
