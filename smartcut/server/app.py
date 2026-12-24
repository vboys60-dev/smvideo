"""伺服器啟動（T24 擁有；``create_app`` 中注入 facade 的那一行由 T30 修改）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 避免 `smartcut --help` 時載入 FastAPI
    from fastapi import FastAPI

    from smartcut.core.pipeline import PipelineFacade

READY_LINE = "SMARTCUT_READY port={port} token={token}"
"""``serve`` 就緒時印到 stdout 的一行（給 Electron 等宿主程式讀取）。"""


def create_app(facade: "PipelineFacade", token: str, port: int) -> "FastAPI":
    """建立 FastAPI app：掛上 ``security`` 中介層（token、Host 檢查）、所有 ``routes_*`` 路由、
    ``/media/video``、靜態檔 ``smartcut/web/``（``/`` 回 index.html）、JobManager 與自動存檔（debounce 1 秒）。"""
    raise NotImplementedError("T24: create_app")


def serve(port: int = 0, open_browser: bool = True, project_path: str | None = None) -> None:
    """只綁 ``127.0.0.1``；``port=0`` 時自動選可用埠。產生 token，印出 ``READY_LINE``，
    ``open_browser`` 時開啟 ``http://127.0.0.1:<port>/?token=<token>``。阻塞直到 Ctrl-C。"""
    raise NotImplementedError("T24: serve")
