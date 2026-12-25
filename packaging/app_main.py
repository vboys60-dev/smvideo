"""smartcut.app 的進入點。

不帶參數（Finder 開啟）＝ ``smartcut gui --window``，stderr 寫到 ``~/Library/Logs/smartcut.log``。
帶參數＝一般 CLI（例如 ``smartcut.app/Contents/MacOS/smartcut check``），用來檢查打包結果。
"""

import os
import sys
from pathlib import Path

from smartcut.cli import main

LOG_LIMIT = 5_000_000


def _log_to_file() -> None:
    # 只接 stderr：stdout 的就緒行帶有 token，不能寫進 log（Finder 開啟時 stdout 是 /dev/null）
    path = Path.home() / "Library" / "Logs" / "smartcut.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "w" if path.exists() and path.stat().st_size > LOG_LIMIT else "a"
    log = open(path, mode, encoding="utf-8", buffering=1)
    os.dup2(log.fileno(), 2)
    sys.stderr = log


args = sys.argv[1:]
if not args:
    _log_to_file()
sys.exit(main(args or ["gui", "--window"]))
