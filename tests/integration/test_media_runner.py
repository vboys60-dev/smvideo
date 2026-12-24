"""T12：run_ffmpeg 的進度解析、錯誤與取消。"""

from __future__ import annotations

import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from smartcut.core import runner
from smartcut.core.progress import Cancelled, CancelToken, Progress
from smartcut.core.runner import FFmpegError, run_ffmpeg

pytestmark = pytest.mark.ffmpeg

# 以即時速度讀取的長輸入，不取消的話要跑 60 秒
ENDLESS = ["-re", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=60", "-f", "null", "-"]


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen]:
    """記錄 runner 開出的子行程，用來確認取消後它們真的結束了。"""
    started: list[subprocess.Popen] = []
    real = subprocess.Popen

    def spy(*args, **kwargs):
        proc = real(*args, **kwargs)
        started.append(proc)
        return proc

    monkeypatch.setattr(runner.subprocess, "Popen", spy)
    return started


def test_progress_parser_handles_na_and_negative() -> None:
    events: list[Progress] = []
    parser = runner._ProgressParser(10_000, events.append)
    block = b"out_time_us=-66733\nout_time_ms=-66733\nspeed=N/A\nprogress=continue\nout_time_us=25"
    parser.feed(block)
    parser.feed(b"00000\nspeed=2.5x\nprogress=continue\nout_time_us=N/A\nprogress=continue\n")
    parser.feed(b"out_time_us=99000000\nspeed=1.2e+03x\nprogress=end\n")
    assert [e.out_time_ms for e in events] == [0, 2500, 2500, 99000]
    assert events[0].fraction == 0 and events[0].speed is None and events[0].eta_s is None
    assert events[1].fraction == 0.25 and events[1].eta_s == 3.0
    assert events[3].fraction == 1.0 and events[3].speed == 1200


def test_run_success_reports_progress(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    events: list[Progress] = []
    result = run_ffmpeg(
        ["-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=3", "-c:v", "libx264", str(out)],
        3000,
        events.append,
    )
    assert result.returncode == 0 and not result.cancelled and result.elapsed_s > 0
    assert out.stat().st_size > 0
    assert events[-1].fraction == 1.0
    assert events[-2].out_time_ms > 2500
    assert all(0 <= e.fraction <= 1 for e in events)


def test_run_without_total_keeps_fraction_zero() -> None:
    events: list[Progress] = []
    run_ffmpeg(["-f", "lavfi", "-i", "sine=duration=1", "-f", "null", "-"], None, events.append)
    assert events and all(e.fraction == 0 for e in events)


def test_failure(tmp_path: Path) -> None:
    args = ["-i", str(tmp_path / "missing.mp4"), "-f", "null", "-"]
    with pytest.raises(FFmpegError, match="missing.mp4") as info:
        run_ffmpeg(args, None)
    assert info.value.result.returncode != 0
    assert run_ffmpeg(args, None, check=False).returncode != 0


def test_stderr_tail_is_bounded() -> None:
    result = run_ffmpeg(
        ["-v", "info", "-f", "lavfi", "-i", "sine=duration=2", "-af", "ashowinfo", "-f", "null", "-"], None
    )
    assert len(result.stderr_tail.splitlines()) == runner.STDERR_TAIL_LINES


def test_cancel_before_start(processes: list) -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        run_ffmpeg(ENDLESS, None, cancel=token)
    assert not processes


def test_cancel_stops_process_within_2s(processes: list) -> None:
    token = CancelToken()
    cancelled_at: list[float] = []

    def cancel() -> None:
        cancelled_at.append(time.monotonic())
        token.cancel()

    timer = threading.Timer(1.0, cancel)
    timer.start()
    try:
        with pytest.raises(Cancelled) as info:
            run_ffmpeg(ENDLESS, 60_000, cancel=token)
    finally:
        timer.cancel()
    assert time.monotonic() - cancelled_at[0] < 2.0
    assert [p.poll() is not None for p in processes] == [True]
    assert info.value.result.cancelled  # type: ignore[attr-defined]


def test_cancel_kills_process_that_ignores_sigterm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, processes: list
) -> None:
    fake = tmp_path / "ffmpeg"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import signal, sys, time\n"
        "if '-version' in sys.argv: print('ffmpeg version 6.1'); sys.exit()\n"
        "if '-encoders' in sys.argv: sys.exit()\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print('out_time_us=1000\\nprogress=continue', flush=True)\n"
        "time.sleep(60)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("SMARTCUT_FFMPEG", str(fake))
    monkeypatch.setattr(runner, "TERMINATE_GRACE_S", 0.5)
    token = CancelToken()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        run_ffmpeg([], 1000, lambda _: token.cancel(), cancel=token)
    assert time.monotonic() - started < 5
    assert processes[-1].returncode == -9


def test_callback_error_does_not_leave_process(processes: list) -> None:
    def boom(_: Progress) -> None:
        raise KeyError("boom")

    with pytest.raises(KeyError):
        run_ffmpeg(ENDLESS, 60_000, boom)
    assert processes[-1].poll() is not None
