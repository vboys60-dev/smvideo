"""本機安全（T24 擁有，PLAN 3.14）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

TOKEN_COOKIE = "smartcut_token"
TOKEN_HEADER = "X-Smartcut-Token"
TOKEN_QUERY = "token"


def make_token() -> str:
    """``secrets.token_urlsafe(24)``。"""
    raise NotImplementedError("T24: make_token")


def install(app: "FastAPI", token: str, port: int) -> None:
    """安裝中介層：Host 必須是 ``127.0.0.1:<port>`` 或 ``localhost:<port>``（否則 421）；
    token 可來自 cookie、header 或 ``?token=``（只限 ``GET /``，成功後設 cookie 並轉址去掉 query）；
    缺少或錯誤回 401。``/api/health`` 不需要 token。"""
    raise NotImplementedError("T24: install")


def check_path_allowed(path: str, allowed: set[str]) -> bool:
    """檔案相關端點只接受專案內登記的路徑，或原生對話框剛回傳的路徑。"""
    raise NotImplementedError("T24: check_path_allowed")
