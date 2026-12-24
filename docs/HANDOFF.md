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
- Linux 沒有 `h264_videotoolbox`，硬體編碼與剪映匯入 SRT 都要在使用者的 Mac 上驗證（T02、T50）。
- 使用者決定**不把字軌封裝進 mp4**：字幕只輸出外掛 SRT（可選 ASS），契約 2.0.0 已刪除相關欄位。

## 6. 給新 session 的開場 prompt（可直接貼上）
```
請讀 docs/HANDOFF.md 和 docs/PLAN.md（smartcut 課程影片智能剪片工具）。
目前規劃完成、尚未寫程式。先向我確認 HANDOFF 第 2 節的待確認事項，
確認後依 PLAN 第 6.0 節的模型分配，以 worktree 並行執行 Wave 0（T00、T01、T02）。
```

## Wave 1 完成後給 Wave 2 的注意事項（協調者整理）

Wave 1（T10–T17）已合併，契約 2.1.0（見 `docs/contracts-changelog.md`）。開工前請先讀這節。

- **T20 剪輯清單**：`groups` 一律用 `snap.build_groups` 的輸出；`snap_span` 傳 `limit_ms=影片長度`；`assert_no_mid_cue` 回傳違規清單、不丟例外；`neighbor_boundary` 沒有邊界時回傳 None。
  `detect_restarts` 與 `detect_offtopic` 的 Removal ID 各自從 R0001 起算，會撞號，要重新編號。`mismatch_suspect` 的 `PENDING_REVIEW`／`MISMATCH_SUSPECT` 旗標由 T20 加。
  建議 `item_text = title + "\n" + desc + "\n" + unit.core`，同一份 `all_cues` 重複傳給 `judge_match`（有快取）。
- **T21 規劃**：`naming.default_filename` 的學生版子資料夾固定「學生版」，`StudentSettings.variant_subdir` 改過時要自行替換；同資料夾重名呼叫 `naming.dedupe`；`filename_overrides` 要先過 `sanitize`。
- **T23 渲染器（關鍵路徑）**：
  - 指令照 `docs/spike-ffmpeg.md` 第 10 節；不封裝字軌，只 map 影像與聲音。
  - `MeasuredPiece` 的填法寫在 `models.py` docstring；Piece 橫跨多個單元時，依段落邊界細分 MeasuredPiece 再交給 `build_title_cues`、`build_chapters`。
  - **mkv 等非 mp4／mov 來源**：有 B-frame 時 `-ss kf+0.001` 會切到前一個關鍵影格，實測要約 kf+0.14 秒（或先 remux 成 mp4）。mp4／mov 用 kf+0.001 正常。ts 沒測過。
  - `run_ffmpeg` 取消時丟 `Cancelled`（`exc.result` 是 RunResult），輸出檔由呼叫端刪除；覆寫要自己加 `-y`；影格時間用 `keyframes.list_frame_times_us`（**微秒**）。
  - 媒體時間軸 = pts − format.start_time（mkv 差 21ms）。
  - copy 輸出比 Σ(b−kf) 長，驗證要和實測片段長度總和比，不要和規劃長度比。
- **T24 伺服器**：`audio_scan.load_peaks(cache)` 只讀快取，回 None 才開 peaks 工作；`probe` 不存在丟 FileNotFoundError、讀不了丟 ValueError；`read_srt` 丟 `SrtError`；LLM 的 ValueError→400、`LlmUnavailable`→412（`api_enabled=false` 先回 403）。
  專案搬家後以專案檔所在資料夾為準，不要信任 `output_dir`。補上兩個缺口：`GET /api/project` 回傳專案檔路徑、儲存 `project.ui` 的端點。
- **T25 匯出**：YouTube 至少 3 章才會啟用章節，`build_chapters` 不強制；`chapters.txt` 要放精簡版與原始版兩段時由呼叫端加標題。
- **T30**：`probe` 不填 `gop_*`，用 `gop_stats(list_keyframes(...))` 補；`scan_audio` 回傳的靜音還沒扣 `keep_ms`。LLM `accepted` 由呼叫端加入 `project.suggestions`。
- **GUI（T31–T37）**：先讀 `docs/frontend.md`。只改自己的 view、`css/views/<view>.css` 與 PLAN 指定的新檔。模擬模式：在 repo 根目錄執行 `python -m http.server`，開 `/smartcut/web/?mock=1`。
  「未判斷」（`ImportReport.undetermined`）和資料錯誤（`rejected`）分開顯示。範例資料的 S0017 刻意標成 mismatch_suspect 供畫面展示，內容和判斷不一致是已知的。
- **T50 校正**：T10 的時間格式與 T14 的門檻都是依合成資料推測，用真實樣本校正；videotoolbox 成功路徑只在 Mac 上驗得到。
