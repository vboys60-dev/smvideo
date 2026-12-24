"""smartcut 命令列介面（T00 建立 stub，T30 實作各子命令）。

子命令與參數在這裡凍結；T30 只需要實作各 ``_cmd_*`` 函式。
匯入本模組不得載入 FastAPI 或其他重量級套件，``smartcut --help`` 要能立即回應。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from smartcut import __version__

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_IMPLEMENTED = 3

LLM_TASKS = ("match", "typos", "disfluency", "highlights")


def _not_implemented(name: str) -> Callable[[argparse.Namespace], int]:
    def _run(args: argparse.Namespace) -> int:
        print(f"smartcut {name}：尚未實作（T30）。", file=sys.stderr)
        return EXIT_NOT_IMPLEMENTED

    return _run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smartcut",
        description="課程影片智能剪片工具：依大綱與逐字稿產生剪輯清單，在 GUI 確認後輸出章節短片、精簡版與重點精華。",
    )
    parser.add_argument("--version", action="version", version=f"smartcut {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<子命令>")

    p = sub.add_parser("gui", help="開啟 GUI（啟動本機伺服器並開啟瀏覽器）")
    p.add_argument("project", nargs="?", help="要開啟的專案檔（選用）")
    p.add_argument("--port", type=int, default=0, help="埠號，0 表示自動選擇（預設 0）")
    p.set_defaults(func=_not_implemented("gui"))

    p = sub.add_parser("serve", help="只啟動本機伺服器（給 Electron 等宿主程式使用）")
    p.add_argument("--port", type=int, default=0, help="埠號，0 表示自動選擇（預設 0）")
    p.add_argument("--no-browser", action="store_true", help="不要自動開啟瀏覽器")
    p.add_argument("--project", help="啟動時開啟的專案檔")
    p.set_defaults(func=_not_implemented("serve"))

    p = sub.add_parser("analyze", help="分析影片、逐字稿與大綱，產生剪輯清單（專案檔）")
    p.add_argument("video", help="影片檔（mp4／mov／mkv…）")
    p.add_argument("--srt", required=True, help="逐字稿 SRT")
    p.add_argument("--outline", required=True, help="課程大綱 .docx")
    p.add_argument("--out", help="輸出資料夾（預設：影片旁的 <影片名>_剪輯輸出/）")
    p.set_defaults(func=_not_implemented("analyze"))

    p = sub.add_parser("render", help="依專案設定輸出影片與字幕（需要先確認剪輯清單）")
    p.add_argument("project", help="專案檔 project.smartcut.json")
    p.add_argument("--only", nargs="+", metavar="KEY", help="只輸出這些 render key（例如 unit:U01 condensed）")
    p.add_argument("--yes", action="store_true", help="略過確認詢問（批次處理用；會記錄確認時間）")
    p.set_defaults(func=_not_implemented("render"))

    p = sub.add_parser("check", help="檢查 ffmpeg／ffprobe 與可用編碼器，缺少時印出安裝說明")
    p.set_defaults(func=_not_implemented("check"))

    p = sub.add_parser("export-csv", help="匯出剪輯清單 CSV（可用 Excel 修改後匯回）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--out", help="CSV 路徑（預設：輸出資料夾內的 cutlist.csv）")
    p.set_defaults(func=_not_implemented("export-csv"))

    p = sub.add_parser("import-csv", help="匯回修改過的剪輯清單 CSV，並列出差異")
    p.add_argument("project", help="專案檔")
    p.add_argument("csv", help="CSV 檔")
    p.add_argument("--dry-run", action="store_true", help="只列出差異，不寫回專案")
    p.set_defaults(func=_not_implemented("import-csv"))

    p = sub.add_parser("llm-export", help="匯出給 Claude Code 分析的 prompt 與資料（路徑 B）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--task", required=True, choices=LLM_TASKS, help="分析任務")
    p.add_argument("--out", default="llm", help="輸出資料夾（預設 llm/）")
    p.set_defaults(func=_not_implemented("llm-export"))

    p = sub.add_parser("llm-import", help="匯入 LLM 分析結果 JSON，成為待接受的建議")
    p.add_argument("project", help="專案檔")
    p.add_argument("result", help="結果 JSON 檔")
    p.set_defaults(func=_not_implemented("llm-import"))

    p = sub.add_parser("llm-run", help="直接呼叫 Claude API 分析（路徑 C，需要 smartcut[llm] 與金鑰）")
    p.add_argument("project", help="專案檔")
    p.add_argument("--task", required=True, choices=LLM_TASKS, help="分析任務")
    p.add_argument("--model", help="模型（預設：專案設定的 settings.llm.model）")
    p.add_argument("--yes", action="store_true", help="略過送出前的字元數確認")
    p.set_defaults(func=_not_implemented("llm-run"))

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return EXIT_USAGE
    return int(func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
