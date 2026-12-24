"""媒體端點（T24 擁有）：``/media/video``（Range）、``/api/peaks``、``/api/cues``。規格見 docs/api.md「媒體」。"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()
