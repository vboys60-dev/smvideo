"""T14 測試用：從合成資料產生器與標準答案直接建出 Cue 與 OutlineTree。

不經過 T10（docx 解析）與 T11（SRT 讀取），讓文字啟發式的測試不依賴平行開發中的模組。
Cue 由 ``tests/fixtures/gen/scenario.py`` 直接產生（和 ``make_all.py --skip-video`` 寫出的 SRT 相同）。
"""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

from smartcut.core.models import (
    Axis,
    CourseInfo,
    Cue,
    Item,
    OutlineSource,
    OutlineTree,
    TimeRange,
    Unit,
)

REPO = Path(__file__).resolve().parents[2]
GEN_DIR = REPO / "tests" / "fixtures" / "gen"
EXPECTED_DIR = REPO / "tests" / "fixtures" / "expected"


def expected(name: str) -> dict:
    return json.loads((EXPECTED_DIR / f"{name}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _scenario_cues() -> tuple[Cue, ...]:
    if str(GEN_DIR) not in sys.path:
        sys.path.insert(0, str(GEN_DIR))
    import scenario  # type: ignore[import-not-found]

    raw = scenario.build_cues()
    return tuple(
        Cue(id=f"C{c.index:04d}", srt_index=c.index, start_ms=c.start_ms, end_ms=c.end_ms, text=c.text) for c in raw
    )


def synthetic_cues() -> list[Cue]:
    cues = list(_scenario_cues())
    assert len(cues) == expected("transcript")["cue_count"]
    return cues


def _tr(r: dict) -> TimeRange:
    return TimeRange(start_ms=r["start_ms"], end_ms=r["end_ms"], raw=r.get("raw"))


@lru_cache(maxsize=1)
def _outline() -> OutlineTree:
    data = expected("outline")
    units = []
    for u in data["units"]:
        items = [
            Item(
                id=f"U{u['no']:02d}-{it['no']:02d}",
                no=it["no"],
                title=it["title"],
                desc=it["desc"],
                ranges=[_tr(r) for r in it["ranges"]],
                student_note=it["student_note"],
            )
            for it in u["items"]
        ]
        units.append(
            Unit(id=f"U{u['no']:02d}", no=u["no"], title=u["title"], range=_tr(u["range"]), core=u["core"], items=items)
        )
    axes = [
        Axis(id=f"A{a['no']:02d}", no=a["no"], title=a["title"], unit_nos=a["unit_nos"], ranges=[_tr(r) for r in a["ranges"]])
        for a in data["axes"]
    ]
    return OutlineTree(
        parser_version="fixture",
        source=OutlineSource(path="outline.docx", sha1="0" * 40, parsed_at="2026-12-21T00:00:00+08:00"),
        course=CourseInfo(**data["course"]),
        axes=axes,
        units=units,
    )


def synthetic_outline() -> OutlineTree:
    return _outline().model_copy(deep=True)


def item_text(unit: Unit, item: Item) -> str:
    """T20 呼叫 ``judge_match`` 時的 item_text：細項標題＋描述＋單元核心。"""
    return "\n".join(t for t in (item.title, item.desc, unit.core or "") if t)


def cues_in(cues: list[Cue], start_ms: int, end_ms: int) -> list[Cue]:
    """和 [start_ms, end_ms) 有交集的 cue（近似 T20 吸附後的範圍）。"""
    return [c for c in cues if c.end_ms > start_ms and c.start_ms < end_ms]
