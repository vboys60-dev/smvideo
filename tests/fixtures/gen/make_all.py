#!/usr/bin/env python3
"""一次產生所有合成測試資料（docx、SRT、影片）到 .fixtures_cache/，並逐項自我檢查。"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

try:
    import docx  # noqa: F401
except ImportError:
    sys.exit("缺少 python-docx，請先執行：python -m pip install python-docx")

import make_outline_docx
import make_srt
import make_video
from common import DEFAULT_CACHE_DIR, CheckFailed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="輸出資料夾")
    ap.add_argument("--update-expected", action="store_true",
                    help="改寫 tests/fixtures/expected/*.json（只在刻意修改情境時使用）")
    ap.add_argument("--skip-video", action="store_true", help="只產生 docx 與 SRT")
    make_video.add_video_args(ap)
    args = ap.parse_args()

    started = time.monotonic()
    try:
        print("大綱 docx")
        make_outline_docx.make(args.cache_dir, args.update_expected)
        print("逐字稿 SRT")
        make_srt.make(args.cache_dir, args.update_expected)
        if not args.skip_video:
            print("影片")
            make_video.make(args.cache_dir, args.update_expected, args.hd, args.fps, args.long_ms)
    except CheckFailed as exc:
        print(f"自我檢查失敗：{exc}", file=sys.stderr)
        return 1
    print(f"完成，耗時 {time.monotonic() - started:.0f} 秒；輸出在 {args.cache_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
