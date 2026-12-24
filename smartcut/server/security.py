"""本機安全（T24 擁有，PLAN 3.14）。"""

from __future__ import annotations

import os
import secrets
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send

TOKEN_COOKIE = "smartcut_token"
TOKEN_HEADER = "X-Smartcut-Token"
TOKEN_QUERY = "token"

_OPEN_PATHS = frozenset({"/api/health"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def make_token() -> str:
    """``secrets.token_urlsafe(24)``。"""
    return secrets.token_urlsafe(24)


def _error(status: int, code: str, message: str) -> Response:
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


class _Guard:
    """純 ASGI 中介層（不包住回應本文，影片串流不受影響）。"""

    def __init__(self, app: "ASGIApp", token: str, port: int) -> None:
        self.app = app
        self.token = token.encode()
        self.hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})
        self.origins = frozenset(f"http://{host}" for host in self.hosts)

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        rejection = self._check(Request(scope))
        await (rejection or self.app)(scope, receive, send)

    def _valid(self, value: str | None) -> bool:
        return value is not None and secrets.compare_digest(value.encode("utf-8", "replace"), self.token)

    def _check(self, request: Request) -> Response | None:
        """回傳要直接送出的回應；None 表示放行。"""
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or hosts[0].lower() not in self.hosts:
            return _error(421, "BAD_HOST", "Host 不合法")
        if request.scope["path"] in _OPEN_PATHS:
            return None
        if request.method == "GET" and request.scope["path"] == "/":
            query = parse_qs(request.scope["query_string"].decode("latin-1"))
            if self._valid(query.get(TOKEN_QUERY, [None])[0]):
                response = RedirectResponse("/", status_code=302)
                response.set_cookie(
                    TOKEN_COOKIE, self.token.decode(), path="/", httponly=True, samesite="strict"
                )
                return response
        if self._valid(request.headers.get(TOKEN_HEADER)):
            return None
        if not self._valid(request.cookies.get(TOKEN_COOKIE)):
            return _error(401, "TOKEN_REQUIRED", "缺少或錯誤的 token，請用 smartcut 啟動時印出的網址重新開啟")
        # cookie 會由瀏覽器自動帶上，而且不分埠號：擋掉其他本機網頁發出的寫入請求
        origin = request.headers.get("origin")
        if request.method not in _SAFE_METHODS and origin is not None and origin.lower() not in self.origins:
            return _error(403, "BAD_ORIGIN", "不接受其他網站發出的請求")
        return None


def install(app: "FastAPI", token: str, port: int) -> None:
    """安裝中介層：Host 必須是 ``127.0.0.1:<port>`` 或 ``localhost:<port>``（否則 421）；
    token 可來自 cookie、header 或 ``?token=``（只限 ``GET /``，成功後設 cookie 並轉址去掉 query）；
    缺少或錯誤回 401。``/api/health`` 不需要 token。"""
    app.add_middleware(_Guard, token=token, port=port)


def check_path_allowed(path: str, allowed: set[str]) -> bool:
    """檔案相關端點只接受專案內登記的路徑，或原生對話框剛回傳的路徑。"""
    if not path or "\0" in path:
        return False
    target = os.path.realpath(path)
    return any(os.path.realpath(entry) == target for entry in allowed if entry)
