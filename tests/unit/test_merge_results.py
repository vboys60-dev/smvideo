"""pipeline.merge_results 的單元測試。"""

from __future__ import annotations

from pathlib import Path

from smartcut.core import pipeline
from smartcut.core.models import FileKind, OutputFile, RenderResult, RenderStatus


def _done(key: str, video: Path) -> RenderResult:
    return RenderResult(
        key=key,
        status=RenderStatus.DONE,
        files=[OutputFile(path=str(video), kind=FileKind.VIDEO, size=3)],
    )


def test_merge_results_keeps_valid_earlier_and_overrides_current(tmp_path: Path) -> None:
    condensed_mp4 = tmp_path / "condensed.mp4"
    u01_mp4 = tmp_path / "u01.mp4"
    u02_mp4 = tmp_path / "u02.mp4"
    for p in (condensed_mp4, u01_mp4, u02_mp4):
        p.write_bytes(b"mp4")

    prev = [_done("condensed", condensed_mp4), _done("unit:U01", u01_mp4)]
    updated_u01 = _done("unit:U01", u01_mp4).model_copy(update={"duration_ms": 9999})
    curr = [updated_u01, _done("unit:U02", u02_mp4)]

    merged = pipeline.merge_results(prev, curr)

    assert [r.key for r in merged] == ["condensed", "unit:U01", "unit:U02"]
    assert merged[1].duration_ms == 9999
    # 不修改傳入清單
    assert [r.key for r in prev] == ["condensed", "unit:U01"]
    assert [r.key for r in curr] == ["unit:U01", "unit:U02"]


def test_merge_results_drops_missing_files_and_non_done_earlier(tmp_path: Path) -> None:
    kept_mp4 = tmp_path / "kept.mp4"
    kept_mp4.write_bytes(b"mp4")
    missing_mp4 = tmp_path / "missing.mp4"
    new_mp4 = tmp_path / "new.mp4"
    new_mp4.write_bytes(b"mp4")

    prev = [
        _done("unit:U01", missing_mp4),
        RenderResult(key="unit:U02", status=RenderStatus.FAILED, error="boom"),
        RenderResult(key="unit:U03", status=RenderStatus.CANCELLED),
        _done("condensed", kept_mp4),
    ]
    merged = pipeline.merge_results(prev, [_done("unit:U04", new_mp4)])

    assert [(r.key, r.status) for r in merged] == [
        ("condensed", RenderStatus.DONE),
        ("unit:U04", RenderStatus.DONE),
    ]


def test_merge_results_cancelled_or_failed_overrides_previous_done(tmp_path: Path) -> None:
    condensed_mp4 = tmp_path / "condensed.mp4"
    u01_mp4 = tmp_path / "u01.mp4"
    u02_mp4 = tmp_path / "u02.mp4"
    for p in (condensed_mp4, u01_mp4, u02_mp4):
        p.write_bytes(b"mp4")

    prev = [_done("condensed", condensed_mp4), _done("unit:U01", u01_mp4), _done("unit:U02", u02_mp4)]
    curr = [
        RenderResult(key="condensed", status=RenderStatus.CANCELLED),
        RenderResult(key="unit:U02", status=RenderStatus.FAILED, error="磁碟已滿"),
    ]

    merged = pipeline.merge_results(prev, curr)

    assert [(r.key, r.status) for r in merged] == [
        ("unit:U01", RenderStatus.DONE),
        ("condensed", RenderStatus.CANCELLED),
        ("unit:U02", RenderStatus.FAILED),
    ]
