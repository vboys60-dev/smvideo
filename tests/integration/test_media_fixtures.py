"""T12 驗收：35 分鐘合成影片（``tests/fixtures/gen/make_all.py``）。

每個變體要解碼兩次、約 20 秒，所以預設不執行：``pytest -m slow tests/integration``。
資料夾預設是 ``.fixtures_cache/``，可用 ``SMARTCUT_FIXTURES`` 指定。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from smartcut.core import runner
from smartcut.core.audio_scan import scan_audio
from smartcut.core.cache import cache_for
from smartcut.core.keyframes import gop_stats, list_keyframes
from smartcut.core.models import SilenceSettings
from smartcut.core.probe import probe
from smartcut.core.progress import Cancelled, CancelToken, Progress

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(os.environ.get("SMARTCUT_FIXTURES") or REPO / ".fixtures_cache")
EXPECTED = json.loads((REPO / "tests/fixtures/expected/media.json").read_text(encoding="utf-8"))

pytestmark = [pytest.mark.ffmpeg, pytest.mark.slow]


@pytest.fixture(autouse=True)
def only_when_asked(request: pytest.FixtureRequest) -> None:
    if "slow" not in (request.config.getoption("-m") or ""):
        pytest.skip("大型影片測試：用 -m slow 執行")


def fixture_path(name: str) -> Path:
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"缺少 {path}，先執行 tests/fixtures/gen/make_all.py")
    return path


@pytest.mark.parametrize("variant", EXPECTED["variants"], ids=lambda v: v["file"])
def test_variant(variant: dict) -> None:
    path = fixture_path(variant["file"])
    info = probe(path)
    assert info.duration_ms == pytest.approx(EXPECTED["duration_ms"], abs=100)
    assert (info.width, info.height, info.fps_num / info.fps_den) == (640, 360, EXPECTED["fps"])
    assert (info.vcodec, info.acodec) == (variant["vcodec"], variant["acodec"])

    cache = cache_for(path)
    keys = list_keyframes(path, cache)
    gop = variant["gop_ms"]
    offset = keys[0]  # mkv 的 format.start_time 是 -0.021 秒，媒體時間軸整體平移
    assert 0 <= offset <= 25
    assert len(keys) == -(-EXPECTED["duration_ms"] // gop)
    assert all(abs(k - offset - i * gop) <= 2 for i, k in enumerate(keys))
    assert gop_stats(keys) == (gop, gop)

    peaks, silences = scan_audio(path, SilenceSettings(), cache)
    assert len(silences) == len(EXPECTED["silences"])
    tolerance = EXPECTED["silence_detect"]["tolerance_ms"]
    for found, expected in zip(silences, EXPECTED["silences"]):
        assert abs(found.start_ms - expected["start_ms"]) <= tolerance
        assert abs(found.end_ms - expected["end_ms"]) <= tolerance
    size = peaks.files[100].stat().st_size
    assert size == pytest.approx(info.duration_ms / 1000 * 100, rel=0.01)


def test_cancel_long_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    path = fixture_path("lesson_gop1.mp4")
    started: list[subprocess.Popen] = []
    real = subprocess.Popen
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1])
    token = CancelToken()
    at: list[float] = []

    def cancel_on_first(_: Progress) -> None:  # 讀到第一批 PCM 就會回報，此時整支還沒掃完
        if not at:
            at.append(time.monotonic())
            token.cancel()

    with pytest.raises(Cancelled) as info:
        scan_audio(path, SilenceSettings(), on_progress=cancel_on_first, cancel=token)
    assert time.monotonic() - at[0] < 2.0
    assert started[-1].poll() is not None
    assert info.value.result.returncode != 0  # 被中止，不是自然跑完


def test_memory_growth() -> None:
    """在乾淨的行程裡量，避免前面的測試墊高峰值 RSS。"""
    path = fixture_path("lesson_gop1.mp4")
    code = """
import resource, sys
from smartcut.core.audio_scan import scan_audio
from smartcut.core.cache import cache_for
from smartcut.core.keyframes import list_keyframes
from smartcut.core.models import SilenceSettings
from smartcut.core.probe import probe

def peak_mb():
    # Linux 的 ru_maxrss 會沿用 exec 前（pytest 行程）的峰值，要讀 VmHWM
    if sys.platform == "linux":
        status = open("/proc/self/status").read()
        return int(status.split("VmHWM:")[1].split()[0]) * 1024 / 1e6
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6

base = peak_mb()
probe(sys.argv[1])
cache = cache_for(sys.argv[1])
list_keyframes(sys.argv[1], cache)
scan_audio(sys.argv[1], SilenceSettings(), cache, lambda _: None)
print(peak_mb() - base)
"""
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    out = subprocess.run([sys.executable, "-c", code, str(path)], env=env, capture_output=True, text=True, check=True)
    growth = float(out.stdout)
    print(f"RSS 增加 {growth:.1f} MB")
    assert growth < 100
