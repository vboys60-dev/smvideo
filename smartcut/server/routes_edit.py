"""編輯端點（T24 擁有）：outline nodes、segments、gaps、removals、selections、highlights、typos、
settings、outputs、student、suggestions、plan、review、confirm。規格見 docs/api.md「編輯」。"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()
