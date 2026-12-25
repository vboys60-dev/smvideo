"""``--window`` 模式給前端呼叫的原生能力（pywebview js_api）。

WKWebView 不處理 ``<a download>``，匯出會把視窗導到 CSV 文字。這裡改用原生存檔對話框。
只暴露 ``save_file``；前端只在 pywebview 環境才會呼叫它。
"""

from __future__ import annotations

import base64
from pathlib import Path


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
        if path.suffix.lower() != Path(name).suffix.lower():
            path = path.with_name(path.name + Path(name).suffix)  # macOS 對話框可能不附副檔名
        path.write_bytes(base64.b64decode(data_b64))
        return str(path)
