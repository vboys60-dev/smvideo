"""找出 ffmpeg／ffprobe 並檢查環境（T12 擁有）。"""

from __future__ import annotations

import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from smartcut.core.models import BinaryInfo, EnvReport

MIN_FFMPEG_MAJOR = 6

INSTALL_HINT_MACOS = (
    "找不到 ffmpeg。請先安裝 Homebrew（https://brew.sh），再執行：\n"
    "  brew install ffmpeg\n"
    "安裝後重新開啟終端機，執行 `smartcut check` 確認。"
)

_FALLBACK_DIRS: tuple[str, ...] = ("/opt/homebrew/bin", "/usr/local/bin")
_QUERY_TIMEOUT_S = 30.0
_REPORTED_ENCODERS: tuple[str, ...] = ("h264_videotoolbox", "libx264", "aac")


class FFmpegNotFound(RuntimeError):
    """找不到 ffmpeg 或 ffprobe。訊息附 ``INSTALL_HINT_MACOS``。"""


@dataclass(frozen=True, slots=True)
class FFBins:
    ffmpeg: Path
    ffprobe: Path
    version: str  # 例如 "6.1.1"
    encoders: frozenset[str] = field(default_factory=frozenset)  # 例如 {"libx264", "aac", "h264_videotoolbox"}


def _locate(name: str, env_var: str) -> Path | None:
    """找一個執行檔。環境變數有設定時只認它（指錯了就視為找不到，不偷偷改用別的版本）。"""
    override = os.environ.get(env_var)
    if override:
        found = shutil.which(override)
        return Path(found) if found else None
    if getattr(sys, "frozen", False):  # smartcut.app 自帶的版本優先於系統上的
        found = shutil.which(os.path.join(sys._MEIPASS, name))
        if found:
            return Path(found)
    found = shutil.which(name)
    if found:
        return Path(found)
    for directory in _FALLBACK_DIRS:
        found = shutil.which(os.path.join(directory, name))
        if found:
            return Path(found)
    return None


def _missing_message(name: str, env_var: str) -> str:
    override = os.environ.get(env_var)
    if override:
        return f"環境變數 {env_var} 指向的檔案不存在或無法執行：{override}\n{INSTALL_HINT_MACOS}"
    if name == "ffmpeg":
        return INSTALL_HINT_MACOS
    return f"找不到 {name}。\n{INSTALL_HINT_MACOS}"


def _query(binary: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            [str(binary), "-hide_banner", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_QUERY_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FFmpegNotFound(f"無法執行 {binary}：{exc}\n{INSTALL_HINT_MACOS}") from exc
    if proc.returncode != 0:
        raise FFmpegNotFound(f"無法執行 {binary}（結束碼 {proc.returncode}）。\n{INSTALL_HINT_MACOS}")
    return proc.stdout


def _parse_version(text: str) -> str:
    m = re.search(r"version\s+(\S+)", text)
    if not m:
        return "unknown"
    token = m.group(1)
    # 發行版版本：6.1.1-3ubuntu5、n6.1；開發版（N-113000-g...）無法比較，原樣保留
    num = re.match(r"n?(\d+(?:\.\d+)*)", token)
    return num.group(1) if num else token


def _parse_encoders(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"^ [VAS][A-Z.]{5} ([^\s=]+)", text, flags=re.MULTILINE))


@lru_cache(maxsize=8)
def _load_bins(ffmpeg: Path, ffprobe: Path) -> FFBins:
    version = _parse_version(_query(ffmpeg, "-version"))
    encoders = _parse_encoders(_query(ffmpeg, "-encoders"))
    return FFBins(ffmpeg=ffmpeg, ffprobe=ffprobe, version=version, encoders=encoders)


def find_ffmpeg() -> FFBins:
    """依序找 ``SMARTCUT_FFMPEG``／``SMARTCUT_FFPROBE`` 環境變數、app 內附的（只限打包版）、``PATH``、
    ``/opt/homebrew/bin``、``/usr/local/bin``。

    找到後讀版本與 ``-encoders`` 清單（結果在行程內快取）。找不到時丟 ``FFmpegNotFound``。
    環境變數有設定時只使用它指定的檔案。不檢查最低版本（由 ``env_report`` 回報）。
    """
    ffmpeg = _locate("ffmpeg", "SMARTCUT_FFMPEG")
    if ffmpeg is None:
        raise FFmpegNotFound(_missing_message("ffmpeg", "SMARTCUT_FFMPEG"))
    ffprobe = _locate("ffprobe", "SMARTCUT_FFPROBE")
    if ffprobe is None:
        raise FFmpegNotFound(_missing_message("ffprobe", "SMARTCUT_FFPROBE"))
    return _load_bins(ffmpeg, ffprobe)


@lru_cache(maxsize=8)
def _videotoolbox_trial(ffmpeg: Path, version: str) -> bool:
    cmd = [
        str(ffmpeg), "-nostdin", "-hide_banner", "-v", "error",
        "-f", "lavfi", "-i", "color=black:s=1280x720:r=30:d=1",
        "-pix_fmt", "yuv420p", "-c:v", "h264_videotoolbox", "-b:v", "2M",
        "-f", "null", "-",
    ]  # fmt: skip
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=_QUERY_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def videotoolbox_works(bins: FFBins) -> bool:
    """試跑 1 秒 ``h264_videotoolbox``（``-f lavfi -i color=…:d=1 … -f null -``），成功回傳 True。結果快取。

    ``-encoders`` 清單裡沒有這個編碼器時直接回傳 False。
    """
    if bins.encoders and "h264_videotoolbox" not in bins.encoders:
        return False
    return _videotoolbox_trial(bins.ffmpeg, bins.version)


def _binary_info(path: Path | None) -> BinaryInfo:
    if path is None:
        return BinaryInfo()
    try:
        version = _parse_version(_query(path, "-version"))
    except FFmpegNotFound:
        return BinaryInfo(path=str(path))
    major = re.match(r"(\d+)\.", f"{version}.")
    ok = major is None or int(major.group(1)) >= MIN_FFMPEG_MAJOR
    return BinaryInfo(path=str(path), version=version, ok=ok)


def env_report() -> EnvReport:
    """環境檢查（``GET /api/env``、``smartcut check``）。找不到 ffmpeg 時不丟例外，``install_hint`` 填入說明。"""
    ffmpeg = _binary_info(_locate("ffmpeg", "SMARTCUT_FFMPEG"))
    ffprobe = _binary_info(_locate("ffprobe", "SMARTCUT_FFPROBE"))
    encoders = dict.fromkeys(_REPORTED_ENCODERS, False)
    vt_ok = False
    try:
        bins = find_ffmpeg()
    except FFmpegNotFound:
        pass
    else:
        encoders = {name: name in bins.encoders for name in _REPORTED_ENCODERS}
        vt_ok = videotoolbox_works(bins)

    hint = None
    if not (ffmpeg.ok and ffprobe.ok):
        if ffmpeg.version or ffprobe.version:
            hint = (
                f"ffmpeg／ffprobe 不完整或版本過舊（需要 {MIN_FFMPEG_MAJOR} 以上）。"
                "macOS 請執行 `brew upgrade ffmpeg`，再執行 `smartcut check` 確認。"
            )
        else:
            hint = INSTALL_HINT_MACOS

    return EnvReport(
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        encoders=encoders,
        videotoolbox_ok=vt_ok,
        platform=platform.platform(),
        python=platform.python_version(),
        llm_sdk_installed=importlib.util.find_spec("anthropic") is not None,
        llm_key_present=any(os.environ.get(v) for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")),
        install_hint=hint,
    )
