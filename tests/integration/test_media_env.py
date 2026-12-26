"""T12：找 ffmpeg、環境檢查、指紋與快取、參數雜湊。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from smartcut.core import cache as cache_mod
from smartcut.core import ffbin
from smartcut.core.cache import FINGERPRINT_EDGE_BYTES, Cache, cache_for, fingerprint, params_hash
from smartcut.core.ffbin import FFmpegNotFound, env_report, find_ffmpeg, videotoolbox_works
from smartcut.core.models import SilenceSettings
from test_render import hardware_encode_works

pytestmark = pytest.mark.ffmpeg


def test_find_ffmpeg_reads_version_and_encoders() -> None:
    bins = find_ffmpeg()
    assert bins.ffmpeg.is_file() and bins.ffprobe.is_file()
    assert int(bins.version.split(".")[0]) >= ffbin.MIN_FFMPEG_MAJOR
    assert {"libx264", "aac"} <= bins.encoders
    assert find_ffmpeg() is bins  # 行程內快取


@pytest.mark.parametrize(("code", "works"), [(0, True), (1, False)])
def test_videotoolbox_follows_trial_exit_code(tmp_path: Path, code: int, works: bool) -> None:
    fake, log = tmp_path / "ffmpeg", tmp_path / "args.txt"  # 每個案例的路徑不同，不會共用試跑快取
    fake.write_text(f"#!/bin/sh\necho \"$*\" > '{log}'\nexit {code}\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    assert videotoolbox_works(ffbin.FFBins(fake, fake, "7.0", frozenset({"h264_videotoolbox"}))) is works
    assert "-c:v h264_videotoolbox" in log.read_text()  # 真的跑過試編碼，不是執行失敗才回 False


def test_videotoolbox_trial_encode() -> None:
    real = find_ffmpeg()
    listed = ffbin.FFBins(real.ffmpeg, real.ffprobe, real.version, real.encoders | {"h264_videotoolbox"})
    # 清單裡有不代表能用：和獨立試編碼的實際結果比對，不能用的機器要回 False（不略過）
    assert videotoolbox_works(listed) == hardware_encode_works()


@pytest.mark.parametrize(
    ("line", "version"),
    [
        ("ffmpeg version 6.1.1-3ubuntu5 Copyright", "6.1.1"),
        ("ffmpeg version n7.0 Copyright", "7.0"),
        ("ffmpeg version N-113000-gabc Copyright", "N-113000-gabc"),
    ],
)
def test_parse_version(line: str, version: str) -> None:
    assert ffbin._parse_version(line) == version


def test_env_report() -> None:
    report = env_report()
    assert report.ffmpeg.ok and report.ffprobe.ok
    assert report.encoders["libx264"] and report.encoders["aac"]
    assert report.videotoolbox_ok == videotoolbox_works(find_ffmpeg())
    assert report.install_hint is None
    assert report.python and report.platform


def test_missing_ffmpeg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SMARTCUT_FFMPEG", str(tmp_path / "nope"))
    with pytest.raises(FFmpegNotFound, match="brew install ffmpeg"):
        find_ffmpeg()
    report = env_report()
    assert not report.ffmpeg.ok and report.ffmpeg.path is None
    assert "brew" in (report.install_hint or "")
    assert not any(report.encoders.values()) and not report.videotoolbox_ok


def test_frozen_app_prefers_bundled_ffmpeg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("ffmpeg", "ffprobe"):
        fake = tmp_path / name
        fake.write_text(f"#!/bin/sh\necho '{name} version 9.9'\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.delenv("SMARTCUT_FFMPEG", raising=False)
    monkeypatch.delenv("SMARTCUT_FFPROBE", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    bins = find_ffmpeg()
    assert (bins.ffmpeg, bins.ffprobe) == (tmp_path / "ffmpeg", tmp_path / "ffprobe")


def test_old_ffmpeg_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\necho 'ffmpeg version 4.4.2 Copyright'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("SMARTCUT_FFMPEG", str(fake))
    report = env_report()
    assert report.ffmpeg.version == "4.4.2" and not report.ffmpeg.ok
    assert "upgrade" in (report.install_hint or "")


def test_fingerprint(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    data = bytearray(os.urandom(3 * FINGERPRINT_EDGE_BYTES))
    big.write_bytes(data)
    mtime = big.stat().st_mtime_ns
    first = fingerprint(big)
    assert first == fingerprint(big) and len(first) == 40

    def rewrite(position: int) -> str:
        changed = bytearray(data)
        changed[position] ^= 0xFF
        big.write_bytes(changed)
        os.utime(big, ns=(mtime, mtime))
        return fingerprint(big)

    assert rewrite(0) != first
    assert rewrite(len(data) - 1) != first
    assert rewrite(len(data) // 2) == first  # 中段不讀
    big.write_bytes(data)
    os.utime(big, ns=(mtime, mtime + 1_000_000))
    assert fingerprint(big) != first

    small = tmp_path / "small.bin"
    small.write_bytes(b"abc")
    assert len(fingerprint(small)) == 40


def test_cache(tmp_path: Path, smartcut_home: Path) -> None:
    video = tmp_path / "影片 檔.mp4"
    video.write_bytes(b"x" * 100)
    cache = cache_for(video)
    assert cache.dir.is_dir() and cache.dir.name == fingerprint(video)
    assert cache.dir.is_relative_to(smartcut_home)

    assert cache.get_json("a.json") is None
    cache.put_json("a.json", {"中文": [1, 2]})
    assert cache.get_json("a.json") == {"中文": [1, 2]}
    cache.path("a.json").write_text("{壞掉", encoding="utf-8")
    assert cache.get_json("a.json") is None
    assert [p.name for p in cache.dir.iterdir()] == ["a.json"]  # 沒有殘留暫存檔
    for bad in ("../x", "a/b", "", ".."):
        with pytest.raises(ValueError):
            cache.path(bad)


def test_failed_write_keeps_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = Cache(tmp_path)
    cache.put_json("a.json", 1)

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(cache_mod.os, "replace", fail)
    with pytest.raises(OSError):
        cache.put_json("a.json", 2)
    assert cache.get_json("a.json") == 1
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]


def test_params_hash() -> None:
    assert params_hash({"a": 1, "b": [2.0]}) == params_hash({"b": [2], "a": 1})
    assert params_hash(SilenceSettings()) == params_hash(SilenceSettings().model_dump())
    assert params_hash(SilenceSettings()) != params_hash(SilenceSettings(noise_db=-40))
    assert len(params_hash([])) == 12
    with pytest.raises(TypeError):
        params_hash(object())


def test_auth_token_counts_as_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token-for-test")
    assert env_report().llm_key_present is True
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN")
    assert env_report().llm_key_present is False
