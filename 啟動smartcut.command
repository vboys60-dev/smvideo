#!/bin/bash
# 雙擊即可啟動 smartcut 的 GUI（原生視窗，不開瀏覽器）。關閉：關掉視窗，或在這個終端機視窗按 Ctrl-C。
set -u
REPO="$(cd "$(dirname "$0")" && pwd)"  # 這個檔案就放在專案根目錄
cd "$REPO" || { echo "找不到專案資料夾：$REPO"; read -r -p "按 Enter 關閉"; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "找不到 ffmpeg。請先在終端機執行：brew install ffmpeg"
  read -r -p "按 Enter 關閉"; exit 1
fi

if [ ! -x "$REPO/.venv/bin/smartcut" ]; then
  echo "第一次執行：建立環境並安裝 smartcut（需要一點時間）…"
  python3 -m venv "$REPO/.venv" && "$REPO/.venv/bin/pip" install -q -e "$REPO[desktop]" || {
    echo "安裝失敗，請把上面的錯誤訊息回報給 Claude。"
    read -r -p "按 Enter 關閉"; exit 1
  }
fi

"$REPO/.venv/bin/smartcut" gui --window
echo "smartcut 已結束。"
read -r -p "按 Enter 關閉視窗"
