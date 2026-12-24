"""各 ``routes_*`` 共用的錯誤格式、序列化與依賴（T24 擁有）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from smartcut.server.state import ServerState


def api_error(status: int, code: str, message: str) -> HTTPException:
    """docs/api.md 1.2 的應用層錯誤：``{"detail": {"code": …, "message": …}}``。"""
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def to_json(value: Any) -> Any:
    """把契約模型（含清單、dict）轉成 JSON 值；模型一律用別名。"""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    return value


def reply(value: Any, status: int = 200, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(to_json(value), status_code=status, headers=headers)


def _get_state(request: Request) -> ServerState:
    return request.app.state.server


State = Annotated[ServerState, Depends(_get_state)]
