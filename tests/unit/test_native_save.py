"""NativeApi.save_file：補副檔名撞名不覆寫、完整檔名照常覆寫、取消回傳 None。"""

from __future__ import annotations

import base64
import sys
import types
from pathlib import Path

import pytest

from smartcut.server.native import NativeApi


class FakeWindow:
    def __init__(self, chosen):
        self.chosen = chosen

    def create_file_dialog(self, *_args, **_kwargs):
        return self.chosen


@pytest.fixture
def fake_webview(monkeypatch: pytest.MonkeyPatch):
    module = types.ModuleType("webview")
    module.FileDialog = types.SimpleNamespace(SAVE="save")
    monkeypatch.setitem(sys.modules, "webview", module)


def _api(chosen) -> NativeApi:
    api = NativeApi()
    api.window = FakeWindow(chosen)
    return api


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def test_appended_suffix_collision_raises_and_keeps_original(tmp_path: Path, fake_webview) -> None:
    existing = tmp_path / "out.csv"
    existing.write_bytes(b"old")
    api = _api(str(tmp_path / "out"))  # 對話框沒附副檔名，程式補上 .csv 後撞到既有檔案
    with pytest.raises(FileExistsError, match="out.csv 已經存在，沒有覆寫"):
        api.save_file(_b64(b"new"), "匯出.csv")
    assert existing.read_bytes() == b"old"


def test_full_filename_chosen_overwrites(tmp_path: Path, fake_webview) -> None:
    existing = tmp_path / "out.csv"
    existing.write_bytes(b"old")
    api = _api(str(existing))  # 使用者在對話框直接選了完整檔名（系統已問過是否取代）
    assert api.save_file(_b64(b"new"), "out.csv") == str(existing)
    assert existing.read_bytes() == b"new"


def test_appended_suffix_writes_when_free(tmp_path: Path, fake_webview) -> None:
    api = _api(str(tmp_path / "out"))
    assert api.save_file(_b64(b"data"), "匯出.csv") == str(tmp_path / "out.csv")
    assert (tmp_path / "out.csv").read_bytes() == b"data"


def test_cancel_returns_none(tmp_path: Path, fake_webview) -> None:
    assert _api(None).save_file(_b64(b"x"), "a.csv") is None
    assert _api([]).save_file(_b64(b"x"), "a.csv") is None
    assert list(tmp_path.iterdir()) == []
