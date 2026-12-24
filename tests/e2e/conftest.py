"""端到端驗收測試（PLAN T41）的共用設定。

``e2e`` marker 在 ``pyproject.toml`` 註冊，「沒有 ``-m e2e`` 就略過」由 ``tests/conftest.py`` 處理。
執行：``pytest tests/e2e -m e2e``（需要 ffmpeg；35 分鐘的合成影片在 ``.fixtures_cache/``，
先跑 ``python tests/fixtures/gen/make_all.py``，或用 ``SMARTCUT_FIXTURES`` 指定位置）。

整個合成課程「分析 → 審核 → CLI 確認並輸出」的結果由多個測試共用（session fixture）。
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import pytest

# 重用整合測試的工具（run_http_flow、write_outline、video_onsets、make_marker_media…）
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))

import e2e_common as common  # noqa: E402  （要在 sys.path 調整之後）


class Preparation:
    """這次要跑的各種來源在背景平行準備（分析 → 審核 → 輸出 → 量測成品），10 分鐘內才跑得完。"""

    def __init__(self, factory: pytest.TempPathFactory, variants: list[str], reencode: set[str]) -> None:
        self.cache = common.SourceCache()
        self.folders: list[Path] = []
        # 資料夾與略過判斷在主執行緒做
        jobs = []
        for variant in variants:
            folder = common.lesson_folder(factory.mktemp(f"e2e_{variant}"), variant)
            jobs.append((variant, folder, factory.mktemp(f"e2e_home_{variant}")))
            self.folders.append(folder)
        self.pool = ThreadPoolExecutor(4)
        self.courses: dict[str, Future] = {
            v: self.pool.submit(self._course, folder, v, home) for v, folder, home in jobs
        }
        self.reencoded: dict[str, Future] = {}
        for variant, _, home in jobs:
            if variant in reencode:
                out = factory.mktemp(f"e2e_re_{variant}")
                self.folders.append(out)
                self.reencoded[variant] = self.pool.submit(self._reencoded, variant, out, home)

    def _course(self, folder: Path, variant: str, home: Path) -> common.Course:
        course = common.run_course(folder, variant, home)
        common.probe_all(course, self.cache)
        return course

    def _reencoded(self, variant: str, out: Path, home: Path) -> common.Course:
        course = common.render_reencoded(self.courses[variant].result(), out, home)
        common.probe_all(course, self.cache)
        return course

    def close(self) -> None:
        self.pool.shutdown(cancel_futures=True)
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="session")
def preparation(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Preparation]:
    variants: dict[str, None] = {}
    reencode: set[str] = set()
    for item in request.session.items:
        callspec = getattr(item, "callspec", None)
        if callspec and "course" in callspec.params:
            variants[callspec.params["course"]] = None
            if "reencoded" in item.fixturenames:
                reencode.add(callspec.params["course"])
    with pytest.MonkeyPatch.context() as patch:
        # 主行程裡的 pipeline.plan 等也不可以碰到使用者的快取
        patch.setenv("SMARTCUT_HOME", str(tmp_path_factory.mktemp("e2e_home")))
        prepared = Preparation(tmp_path_factory, list(variants), reencode)
        try:
            yield prepared
        finally:
            prepared.close()


@pytest.fixture(scope="session", params=list(common.VARIANTS))
def course(request: pytest.FixtureRequest, preparation: Preparation) -> common.Course:
    """一種來源（GOP 1 秒／GOP 8 秒／PCM mov／mkv）的輸出結果。"""
    return preparation.courses[request.param].result()


@pytest.fixture(scope="session")
def reencoded(course: common.Course, preparation: Preparation) -> common.Course:
    """同一份審核結果改用重新編碼輸出精簡版（精華本來就重新編碼）。"""
    return preparation.reencoded[course.variant].result()


@pytest.fixture(scope="session")
def source_video(preparation: Preparation) -> common.SourceCache:
    """來源影片的逐格雜湊與縮小灰階畫面（每個來源只解碼一次）。"""
    return preparation.cache
