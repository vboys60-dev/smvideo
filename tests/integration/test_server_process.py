"""真正啟動 ``serve()``（stub facade）：READY 行、Ctrl-C 存檔、35 分鐘專案的記憶體用量。"""

from __future__ import annotations

import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from test_server_support import make_project, read_project

REPO = Path(__file__).resolve().parents[2]
RSS_LIMIT_KB = 200 * 1024
VIDEO_BYTES = 600 * 1024 * 1024  # 稀疏檔；大小接近 35 分鐘的課程影片合成資料

LAUNCHER = """
import sys, tempfile
from pathlib import Path
sys.path.insert(0, "tests/integration")
import test_server_support as support
from smartcut.server import app
app._make_facade = lambda: support.StubFacade(Path(tempfile.mkdtemp()))
app.serve(port=0, open_browser=False, project_path=sys.argv[1])
"""

pytestmark = pytest.mark.skipif(os.name != "posix", reason="需要 POSIX 訊號")


class Server:
    def __init__(self, project: Path) -> None:
        env = {**os.environ, "PYTHONPATH": str(REPO)}
        self.process = subprocess.Popen(
            [sys.executable, "-c", LAUNCHER, str(project)],
            cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )  # fmt: skip
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: lines.put(self.process.stdout.readline()), daemon=True).start()
        ready = lines.get(timeout=30)
        match = re.fullmatch(r"SMARTCUT_READY port=(\d+) token=([\w-]+)\n", ready)
        assert match, repr(ready)
        self.port, self.token = int(match[1]), match[2]
        self.url = f"http://127.0.0.1:{self.port}"

    def memory_kb(self, field: str) -> int:
        status = Path(f"/proc/{self.process.pid}/status").read_text()
        return int(re.search(rf"^{field}:\s+(\d+) kB", status, re.M)[1])

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                raise


@pytest.fixture
def running(tmp_path):
    project = make_project(tmp_path / "課程", video_bytes=VIDEO_BYTES)
    server = Server(project)
    yield server, project
    server.stop()


def test_serve_opens_project_and_flushes_on_ctrl_c(running):
    server, project = running
    with httpx.Client(base_url=server.url, trust_env=False) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/project").status_code == 401
        page = client.get(f"/?token={server.token}", follow_redirects=True)
        assert page.status_code == 200 and "smartcut" in page.text
        assert client.get("/api/project").json()["name"]  # project_path 在啟動時已開啟
        assert client.put("/api/project/ui", json={"last": "ctrl-c"}).status_code == 200
    server.stop()  # debounce 還沒到就結束
    assert read_project(project).ui == {"last": "ctrl-c"}


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="用 /proc 量記憶體")
def test_rss_under_200mb_with_long_project(running):
    server, _ = running
    headers = {"X-Smartcut-Token": server.token}
    with httpx.Client(base_url=server.url, headers=headers, timeout=60, trust_env=False) as client:
        project = client.get("/api/project").json()
        assert project["media"]["duration_ms"] >= 35 * 60 * 1000
        assert len(client.get("/api/cues").json()) > 500
        for url in ("/api/estimates", "/api/plan", "/api/review"):
            assert client.get(url).status_code == 200
        job = client.get("/api/peaks?pps=100").json()
        deadline = time.monotonic() + 20
        while client.get(f"/api/jobs/{job['id']}").json()["status"] != "done":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        for pps in (100, 20, 4, 1):
            assert client.get(f"/api/peaks?pps={pps}").status_code == 200
        with client.stream("GET", "/media/video", headers={"Range": "bytes=0-"}) as response:
            assert response.status_code == 206
            received = sum(len(chunk) for chunk in response.iter_bytes(1024 * 1024))
        assert received == VIDEO_BYTES
        # 讀一半就中斷（拖動進度列時瀏覽器的行為）
        for start in range(0, 500, 100):
            with client.stream("GET", "/media/video", headers={"Range": f"bytes={start * 1024 * 1024}-"}) as response:
                next(response.iter_bytes(1024 * 1024))
        assert client.get("/api/health").status_code == 200
    peak = server.memory_kb("VmHWM")
    print(f"\n伺服器 RSS 峰值 {peak / 1024:.0f} MB")
    assert peak < RSS_LIMIT_KB
