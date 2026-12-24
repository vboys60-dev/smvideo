"""找出 ffmpeg／ffprobe 並檢查環境（T12 擁有）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from smartcut.core.models import EnvReport

MIN_FFMPEG_MAJOR = 6

INSTALL_HINT_MACOS = (
    "找不到 ffmpeg。請先安裝 Homebrew（https://brew.sh），再執行：\n"
    "  brew install ffmpeg\n"
    "安裝後重新開啟終端機，執行 `smartcut check` 確認。"
)


class FFmpegNotFound(RuntimeError):
    """找不到 ffmpeg 或 ffprobe。訊息附 ``INSTALL_HINT_MACOS``。"""


@dataclass(frozen=True, slots=True)
class FFBins:
    ffmpeg: Path
    ffprobe: Path
    version: str  # 例如 "6.1.1"
    encoders: frozenset[str] = field(default_factory=frozenset)  # 例如 {"libx264", "aac", "h264_videotoolbox"}


def find_ffmpeg() -> FFBins:
    """依序找 ``SMARTCUT_FFMPEG``／``SMARTCUT_FFPROBE`` 環境變數、``PATH``、``/opt/homebrew/bin``、``/usr/local/bin``。

    找到後讀版本與 ``-encoders`` 清單（結果在行程內快取）。找不到時丟 ``FFmpegNotFound``。
    """
    raise NotImplementedError("T12: find_ffmpeg")


def videotoolbox_works(bins: FFBins) -> bool:
    """試跑 1 秒 ``h264_videotoolbox``（``-f lavfi -i testsrc=d=1 … -f null -``），成功回傳 True。結果快取。"""
    raise NotImplementedError("T12: videotoolbox_works")


def env_report() -> EnvReport:
    """環境檢查（``GET /api/env``、``smartcut check``）。找不到 ffmpeg 時不丟例外，``install_hint`` 填入說明。"""
    raise NotImplementedError("T12: env_report")
