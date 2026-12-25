"""輸出途中來源影片被改寫：這支輸出標為失敗，已搬出的檔案保留。

不跑 ffmpeg：以假的 ``_Job.run`` 模擬「輸出完成後來源被改」。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from smartcut.core import render as render_mod
from smartcut.core.cache import fingerprint
from smartcut.core.models import (
    EncodeMode,
    FileKind,
    OutputFile,
    Product,
    RenderResult,
    RenderSpec,
    RenderStatus,
    SubtitleSpec,
    VideoInput,
)


def _video_record(path: Path) -> VideoInput:
    st = path.stat()
    return VideoInput(path=str(path), size=st.st_size, mtime_ns=st.st_mtime_ns, fingerprint=fingerprint(path))


def _spec() -> RenderSpec:
    return RenderSpec(
        key="condensed",
        product=Product.CONDENSED,
        display_title="測試",
        filename_stem="輸出",
        subdir="成品",
        encode=EncodeMode.REENCODE,
        pieces=[],
        expected_duration_ms=0,
        subtitle=SubtitleSpec(),
    )


def _ctx(src: Path, out: Path) -> SimpleNamespace:
    project = SimpleNamespace(inputs=SimpleNamespace(video=_video_record(src)))
    return SimpleNamespace(project=project, cues=[], bins=None, output_dir=out, work_dir=out / ".work" / "condensed", extra={})


def _fake_done(out: Path, mutate):
    def run(self):
        mutate()
        target = out / "成品" / "輸出.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"video")
        return RenderResult(
            key="condensed", status=RenderStatus.DONE, files=[OutputFile(path=str(target), kind=FileKind.VIDEO, size=5)]
        )

    return run


def test_unchanged_source_keeps_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"A" * 4096)
    out = tmp_path / "out"
    monkeypatch.setattr(render_mod._Job, "run", _fake_done(out, lambda: None))
    result = render_mod.render(_spec(), _ctx(src, out))
    assert result.status == RenderStatus.DONE and result.error is None


def test_source_changed_during_render_fails_output_but_keeps_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"A" * 4096)
    out = tmp_path / "out"

    def mutate() -> None:
        src.write_bytes(b"B" * 4096)  # 內容改變（大小不變、mtime 會變，但指紋用記錄的 mtime 重算）

    monkeypatch.setattr(render_mod._Job, "run", _fake_done(out, mutate))
    result = render_mod.render(_spec(), _ctx(src, out))
    assert result.status == RenderStatus.FAILED
    assert result.error == render_mod.SOURCE_CHANGED_ERROR
    assert len(result.files) == 1 and Path(result.files[0].path).exists()


def test_source_missing_after_render_fails_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"A" * 4096)
    out = tmp_path / "out"
    monkeypatch.setattr(render_mod._Job, "run", _fake_done(out, lambda: src.unlink()))
    result = render_mod.render(_spec(), _ctx(src, out))
    assert result.status == RenderStatus.FAILED and result.error == render_mod.SOURCE_CHANGED_ERROR


def test_existing_failure_is_not_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"A" * 4096)
    out = tmp_path / "out"

    def run(self):
        src.write_bytes(b"B" * 4096)
        return RenderResult(key="condensed", status=RenderStatus.FAILED, error="驗證未通過")

    monkeypatch.setattr(render_mod._Job, "run", run)
    result = render_mod.render(_spec(), _ctx(src, out))
    assert result.status == RenderStatus.FAILED and result.error == "驗證未通過"
