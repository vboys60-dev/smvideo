# smvideo（smartcut）交接說明（Handoff）

> 給下一個接手的 session／agent。先讀完這份，再讀 `PLAN.md`。

## 1. 目前狀態（2026-12-24）
- **階段**：規劃完成，**尚未寫任何程式**。
- **計畫檔**：`PLAN.md`（草案 v0.2）。v0.2 在 v0.1 上加了模型分配：第 6.0 節的分配表與升級規則、每個任務標題後的【模型】、第 7.1 節分波表裡的〔模型〕。
- **需求原文**：`docs/requirements.md`（使用者上傳的《智能剪片工具需求說明.md》）。
- **位置**：`vboys60-dev/smvideo` repo 的 `docs/`。

## 2. 使用者尚未確認的事項（開工前必須先問）
1. **技術選型**：FastAPI＋本機網頁（PLAN 第 1 節），或改用 Electron。
2. **待確認問題 Q1–Q14**（PLAN 第 11 節）：使用者可以逐題回覆，或回覆「照預設」。
3. **模型分配**（PLAN 第 6.0 節）：使用者是否接受。
4. **樣本檔案 U1–U4**（PLAN 第 0.2 節）：
   - U1：範例大綱 docx（`2026-12-21小法課程內容_心智圖修訂版-未審核.docx`）
   - U2：剪映 SRT
   - U3：用 copy 切出的 5 到 10 分鐘測試影片
   - U4：原始影片的 `ffprobe` 輸出

   目前**都還沒提供**；沒有的話，先用 T01 的合成資料開始。

> 需求第 1 節明訂：**實作計畫經使用者確認後，才能開始寫程式**；而且未經使用者在 GUI 上確認，不得輸出影片。

## 3. 使用者偏好
- 介面與文件一律用**繁體中文**。
- 輕量、依賴少，不引入大型框架。
- 目標機器：M5 MacBook Air，24GB RAM，macOS；ffmpeg 用 Homebrew 安裝。
- 派工時要**依任務難度指定模型**：Opus、Sonnet、Haiku，effort 一律 high（PLAN 第 6.0 節）。
- 每個任務都要有明確邊界（可修改的檔案、介面、驗收標準），可以並行的任務要明確列出。

## 4. 確認後的開工步驟
1. repo `vboys60-dev/smvideo` 已建立，文件放在 `docs/`。
2. **Wave 0**，三個任務並行，每個任務用一個 worktree 或 session：
   - T00 專案骨架與資料契約：Opus，effort high
   - T01 合成測試資料產生器：Sonnet，effort high
   - T02 ffmpeg 技術驗證：Opus，effort high；Mac 部分附檢查清單，交給使用者實測
3. T00 合併後凍結資料契約，接著開 **Wave 1** 的 8 個任務並行（PLAN 第 7.1 節）。
4. 派工 prompt 包含三部分：
   - 該任務在 PLAN 第 6 節的整節內容
   - 共同規則：只改「擁有檔案」裡列出的檔案；修改共用契約要記錄到 changelog
   - 驗收標準：通過後才能合併
5. 關鍵路徑：T00 → T12 → T23 → T30 → T40 → T50，優先排程。

## 5. 環境備註
- 開發容器：Linux、Python 3.13、ffmpeg 在 `/usr/local/bin/ffmpeg`。
- Linux 沒有 `h264_videotoolbox`，硬體編碼與 QuickTime 字軌顯示都要在使用者的 Mac 上驗證（T02、T50）。
- 已知限制（PLAN R3）：mp4 的字幕語言寫不進 `zh-Hant`，改標 `zho` 並寫入 handler_name。

## 6. 給新 session 的開場 prompt（可直接貼上）
```
請讀 docs/HANDOFF.md 和 docs/PLAN.md（smartcut 課程影片智能剪片工具）。
目前規劃完成、尚未寫程式。先向我確認 HANDOFF 第 2 節的待確認事項，
確認後依 PLAN 第 6.0 節的模型分配，以 worktree 並行執行 Wave 0（T00、T01、T02）。
```
