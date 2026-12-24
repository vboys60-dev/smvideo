"""pytest 共用設定（T00）。

- ``smartcut_home``（autouse）：把 ``SMARTCUT_HOME`` 指到暫存資料夾，測試不會碰到使用者的快取與設定。
- ``ffmpeg`` marker：沒有 ffmpeg／ffprobe 時自動略過。
- ``e2e`` marker：只有用 ``-m e2e`` 明確指定時才執行。
- 範例資料 fixture：``example_project_data``（dict）、``example_project``（Project）、``example_cues``、``example_specs``。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "contracts" / "examples"
SCHEMAS_DIR = REPO_ROOT / "contracts" / "schemas"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    has_ffmpeg = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    markexpr = config.getoption("-m") or ""
    skip_ffmpeg = pytest.mark.skip(reason="需要 ffmpeg／ffprobe")
    skip_e2e = pytest.mark.skip(reason="e2e 測試只在 -m e2e 時執行")
    for item in items:
        if "ffmpeg" in item.keywords and not has_ffmpeg:
            item.add_marker(skip_ffmpeg)
        if "e2e" in item.keywords and "e2e" not in markexpr:
            item.add_marker(skip_e2e)


@pytest.fixture(autouse=True)
def smartcut_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path_factory.mktemp("smartcut_home")
    monkeypatch.setenv("SMARTCUT_HOME", str(home))
    return home


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


def _load(name: str) -> Any:
    return json.loads((EXAMPLES_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture
def example_project_data() -> dict[str, Any]:
    """``contracts/examples/project.example.json`` 的原始 dict（每次都是新的副本）。"""
    return _load("project.example.json")


@pytest.fixture
def example_project(example_project_data: dict[str, Any]):
    from smartcut.core.models import Project

    return Project.model_validate(example_project_data)


@pytest.fixture
def example_cues():
    from smartcut.core.models import Cue

    return [Cue.model_validate(c) for c in _load("cues.example.json")]


@pytest.fixture
def example_specs():
    from smartcut.core.models import RenderSpec

    return [RenderSpec.model_validate(s) for s in _load("render_specs.example.json")]
