"""``--window`` 模式的原生能力。

- ``NativeApi``（pywebview js_api）：WKWebView 不處理 ``<a download>``，匯出會把視窗導到 CSV 文字，
  改用原生存檔對話框。只暴露 ``save_file``；前端只在 pywebview 環境才會呼叫它。
- ``confirm_and_shutdown``／``ask_quit``：關閉視窗與 ⌘Q 的收尾。
"""

from __future__ import annotations

import base64
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from smartcut.core.models import JobKind

if TYPE_CHECKING:
    from smartcut.server.state import ServerState

QUIT_PROMPT = "還有分析、輸出或 LLM 工作在進行中，現在結束會取消它們。確定要結束嗎？"


def confirm_and_shutdown(state: "ServerState", ask: Callable[[str], bool]) -> bool:
    """pywebview 的 ``closing`` 事件（關閉鈕與 ⌘Q 都會經過）。回傳 False 代表不要關。

    ⌘Q（``terminate:``）會直接結束行程，``webview.start()`` 之後的程式不會執行，所以收尾要在這裡做完。
    peaks（波形快取）下次開啟會重算，不算要詢問的工作。
    """
    if state.has_active_job(JobKind.ANALYZE, JobKind.RENDER, JobKind.LLM) and not ask(QUIT_PROMPT):
        return False
    state.close()  # 先取消工作並存檔：下面的等待可能很久，使用者強制結束時修改已經寫出
    state.jobs.shutdown(wait=True)
    state.close()  # 存下工作結束時寫回的結果
    return True


def ask_quit(message: str) -> bool:
    """在主執行緒直接跳確認框。

    不能用 ``window.create_confirmation_dialog``：它把對話框排到主執行緒後等結果，
    而 ``closing`` 本身就在主執行緒上，會死鎖。
    """
    if sys.platform != "darwin":
        return True
    from webview.platforms.cocoa import BrowserView

    # 第一顆按鈕的快捷鍵是 Return，所以放安全的那個，免得打字中誤按就取消工作
    return not BrowserView.display_confirmation_dialog("繼續工作", "結束", message)


class NativeApi:
    def __init__(self) -> None:
        self.window = None  # 建立視窗後由 serve() 設定

    def save_file(self, data_b64: str, filename: str) -> str | None:
        """跳出存檔對話框，把 base64 內容寫入使用者選的路徑；取消回傳 None。"""
        import webview

        if self.window is None:
            raise RuntimeError("視窗尚未就緒")
        # 檔名只取最後一段，避免前端傳入路徑
        name = Path(filename).name or "export.bin"
        chosen = self.window.create_file_dialog(webview.FileDialog.SAVE,save_filename=name, file_types=("CSV (*.csv)",) if name.lower().endswith(".csv") else ())
        if not chosen:
            return None
        path = Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
        data = base64.b64decode(data_b64)
        if path.suffix.lower() != Path(name).suffix.lower():
            path = path.with_name(path.name + Path(name).suffix)  # macOS 對話框可能不附副檔名
            try:  # 程式自己補的副檔名撞到既有檔案時不覆寫；檢查與建立同一步
                with path.open("xb") as f:
                    f.write(data)
            except FileExistsError:
                raise FileExistsError(f"{path.name} 已經存在，沒有覆寫；請換一個檔名，或在對話框直接選取原檔") from None
        else:  # 使用者在對話框選了完整檔名，系統已問過是否取代
            path.write_bytes(data)
        return str(path)
