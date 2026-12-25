"""伺服器啟動（T24 擁有；``create_app`` 中注入 facade 的那一行由 T30 修改）。"""

from __future__ import annotations

import logging
import mimetypes
import socket
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 避免 `smartcut --help` 時載入 FastAPI
    from fastapi import FastAPI

    from smartcut.core.pipeline import PipelineFacade

READY_LINE = "SMARTCUT_READY port={port} token={token}"
"""``serve`` 就緒時印到 stdout 的一行（給 Electron 等宿主程式讀取）。"""

HOST = "127.0.0.1"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

log = logging.getLogger("smartcut.server")


def create_app(facade: "PipelineFacade", token: str, port: int) -> "FastAPI":
    """建立 FastAPI app：掛上 ``security`` 中介層（token、Host 檢查）、所有 ``routes_*`` 路由、
    ``/media/video``、靜態檔 ``smartcut/web/``（``/`` 回 index.html）、JobManager 與自動存檔（debounce 1 秒）。"""
    from fastapi import Depends, FastAPI, Request
    from fastapi.responses import JSONResponse
    from fastapi.staticfiles import StaticFiles

    from smartcut.core.ffbin import FFmpegNotFound
    from smartcut.core.llm.client import LlmUnavailable
    from smartcut.core.runner import FFmpegError
    from smartcut.core.srt import SrtError
    from smartcut.server import routes_cli, routes_edit, routes_io, routes_jobs, routes_media, routes_project, security
    from smartcut.server.common import check_project_id
    from smartcut.server.jobs import JobManager
    from smartcut.server.state import ServerState

    state = ServerState(facade, JobManager())

    @asynccontextmanager
    async def lifespan(app: "FastAPI"):
        try:
            yield
        finally:
            state.close()

    # 內建的 /docs 會從 CDN 載入資源，關掉
    app = FastAPI(title="smartcut", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.server = state

    def handler(status: int, code: str):
        def handle(request: Request, exc: Exception) -> JSONResponse:
            if status >= 500:
                log.error("%s %s 失敗", request.method, request.url.path, exc_info=exc)
            return JSONResponse({"detail": {"code": code, "message": str(exc)}}, status_code=status)

        return handle

    # Starlette 依例外的 MRO 找處理器，子類別（SrtError）優先於 ValueError
    for exception, status, code in (
        (SrtError, 400, "BAD_REQUEST"),
        (ValueError, 400, "BAD_REQUEST"),
        (FileNotFoundError, 404, "NOT_FOUND"),
        (LlmUnavailable, 412, "LLM_UNAVAILABLE"),
        (NotImplementedError, 501, "NOT_IMPLEMENTED"),
        (FFmpegNotFound, 500, "FFMPEG_NOT_FOUND"),
        (FFmpegError, 500, "FFMPEG_ERROR"),
    ):
        app.add_exception_handler(exception, handler(status, code))

    for module in (routes_project, routes_media, routes_edit, routes_jobs, routes_io, routes_cli):
        app.include_router(module.router, dependencies=[Depends(check_project_id)])

    mimetypes.add_type("text/javascript", ".js")  # ES module 需要正確的型別
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    security.install(app, token, port)
    return app


def _make_facade() -> "PipelineFacade":
    from smartcut.core.pipeline import DefaultFacade

    return DefaultFacade()


def serve(
    port: int = 0,
    open_browser: bool = True,
    project_path: str | None = None,
    window: bool = False,
) -> None:
    """只綁 ``127.0.0.1``；``port=0`` 時自動選可用埠。產生 token，印出 ``READY_LINE``，
    ``open_browser`` 時開啟 ``http://127.0.0.1:<port>/?token=<token>``。
    ``window`` 時改用 pywebview 開原生視窗（需要 ``smartcut[desktop]``；沒裝就退回瀏覽器）。
    阻塞直到 Ctrl-C 或關閉視窗。"""
    import importlib.util

    import uvicorn

    from smartcut.server import security
    from smartcut.server.routes_project import open_project_file

    if window and importlib.util.find_spec("webview") is None:
        print("未安裝 pywebview，改用瀏覽器開啟（安裝：pip install 'smartcut[desktop]'）", file=sys.stderr, flush=True)
        window = False

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        port = sock.getsockname()[1]
        token = security.make_token()
        app = create_app(_make_facade(), token, port)
        if project_path:
            try:
                open_project_file(app.state.server, project_path)
            except Exception as exc:  # 開不起來仍然啟動，使用者可以在專案頁重選
                message = getattr(exc, "detail", None)
                message = message["message"] if isinstance(message, dict) else str(exc)
                print(f"無法開啟專案：{message}", file=sys.stderr, flush=True)

        ready = threading.Event()
        url = f"http://{HOST}:{port}/?token={token}"

        class Server(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                if not self.started:
                    return
                print(READY_LINE.format(port=port, token=token), flush=True)
                if window:
                    ready.set()
                    return
                print(f"請在瀏覽器開啟 {url}（按 Ctrl-C 結束）", file=sys.stderr, flush=True)
                if open_browser:
                    threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

        # access_log 會把網址上的 token 寫出來，關掉
        config = uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=2)
        server = Server(config)
        try:
            if not window:
                server.run(sockets=[sock])
            else:
                # pywebview 必須在主執行緒；伺服器改到背景執行緒
                thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                thread.start()
                while not ready.wait(0.1) and thread.is_alive():
                    pass
                if ready.is_set():
                    import webview

                    from smartcut.server.native import NativeApi, ask_quit, confirm_and_shutdown

                    native = NativeApi()
                    native.window = webview.create_window("smartcut", url, width=1280, height=860, js_api=native)
                    native.window.events.closing += lambda: confirm_and_shutdown(app.state.server, ask_quit)
                    webview.start()  # 阻塞直到視窗關閉
                server.should_exit = True
                thread.join(timeout=5)
        except KeyboardInterrupt:
            pass
        finally:
            app.state.server.close()
    finally:
        sock.close()
