"""專案相關端點（T24 擁有）：health、env、project/new|open|save、project、recent、pick、upload、reveal。

規格見 docs/api.md「專案」。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()
