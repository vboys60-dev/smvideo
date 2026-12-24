# smvideo（smartcut）交接說明（Handoff）

> 給下一個接手的 session／agent。先讀完這份，再讀 `PLAN.md`（v0.3）與 `docs/contracts-changelog.md`。

## 1. 目前狀態（2026-12-24）
- **Wave 0、Wave 1 已完成並合併到 main**（PR #2、#3）。
- **Wave 2：13 個任務完成 12 個**，合併在分支 `claude/wave2`（尚未開 PR），契約 **2.2.0**，`pytest -q` 1154 passed、6 skipped；
  6 個畫面在模擬模式下一起載入沒有 console 錯誤。
- **還沒完成：T23 渲染器**（Opus，關鍵路徑）。它在 worktree `.claude/worktrees/agent-a74505672221e578e` 裡工作，
  `smartcut/core/render.py` 已寫約 900 行、`tests/integration/test_render.py` 已開，**還沒 commit**。
  如果那個 worktree 不在了（容器回收），T23 要重做：照 PLAN 第 6 節 T23、`docs/spike-ffmpeg.md` 第 10 節，以及下面「給 Wave 3」一節的 T23 項。
- **下一步**：
  1. T23 完成後檢查驗收、合併進 `claude/wave2`，跑全套測試，開 PR（用 `gh api repos/vboys60-dev/smvideo/pulls`，GraphQL 不能用），等使用者同意再合併。
  2. 使用者同意後開始 **Wave 3**：先 T30（管線串接與 CLI，Opus），再 T40（GUI 整合，Opus）∥ T41（端到端測試，Sonnet）∥ T51（使用文件，Haiku）。
  3. Wave 4：T50 在使用者的 Mac 上實機驗收（需要使用者參與與真實樣本）。
- **需求原文**：`docs/requirements.md`。**計畫**：`docs/PLAN.md` v0.3。

## 2. 使用者已確認的決定
- 技術選型：FastAPI＋本機網頁（原生 JS，wavesurfer.js 7.12.12 放在 `smartcut/web/vendor/`）。
- Q1–Q14 照預設；Q8、Q14 因下一點取消。
- **不把字軌封裝進 mp4**：字幕只輸出外掛 `….標題.srt`、`….逐字.srt`（可選 `.ass`），輸出影片只含影音（契約 2.0.0）。
- 模型分配照 PLAN 第 6.0 節，effort 一律 high。
- 每一波完成後開 PR，**使用者說要合併才合併**。
- 未經使用者在 GUI 確認，不得輸出影片（T37 已做：確認核取方塊＋確認 hash）。

## 3. 還沒有的東西（等使用者提供）
- 樣本 U1–U4：真實大綱 docx、剪映 SRT、5–10 分鐘 copy 切出的測試影片、原始影片的 `ffprobe` 輸出。目前全部用 T01 的合成資料。
- Mac 檢查：`bash spikes/mac/mac_check.sh` 的結果檔、QuickTime／VLC 接點檢查、剪映匯入 SRT 檢查（見 `docs/spike-ffmpeg.md` 第 9 節）。
  SRT 目前預設 UTF-8、不加 BOM、CRLF，等剪映實測再定。

## 4. 使用者偏好
- 介面與文件一律用**繁體中文**；回報要簡短、說清楚做了什麼和還沒做什麼。
- 輕量、依賴少，不引入大型框架、不用 npm 建置。
- 目標機器：M5 MacBook Air，24GB RAM，macOS；ffmpeg 用 Homebrew 安裝。
- 派工要依任務難度指定模型（Opus、Sonnet、Haiku，effort high），每個任務要有明確邊界，可並行的要列出。

## 5. 協調方式（照目前做法延續）
- 每個任務一個 worktree agent，分支 `claude/waveN-tXX`，只改自己擁有的檔案，不改共用契約；需要改的寫在報告的「契約變更請求」，由協調者（Opus）審核後在合併時改。
- 共同規則範本：每波一份（Wave 2 的在協調者 scratchpad 的 `wave2-common.md`，內容即本節加上 PLAN 對應任務節）。
  重點：先讀本檔最後幾節的注意事項；用 `PYTHONPATH=. <venv>/bin/python -m pytest -q`；GUI 任務用 Playwright＋Chromium 驗證並截圖；
  大型影片測試標 slow；commit 結尾加 attribution 兩行；不 push。
- 合併時協調者：逐個在分支上重跑測試、確認只動擁有檔案、合併、處理契約請求（遞增 `CONTRACT_VERSION`、寫 changelog、重新產生 schema：`python contracts/generate_schemas.py`，再 `--check`）。
- commit 身分：`Claude <noreply@anthropic.com>`；PR 本文結尾加 Claude Code 產生標記與 session 連結；repo 內不寫模型 ID。

## 6. 環境備註
- 開發容器：Linux、Python 3.13、ffmpeg 6.1（`/usr/local/bin/ffmpeg` 是包住 `/usr/bin/ffmpeg` 的 wrapper）。
- 測試用 venv 不在 repo 裡；新容器要自己建：`python -m venv <dir> && <dir>/bin/pip install -e '.[dev]'`。
- Linux 沒有 `h264_videotoolbox`；硬體編碼、QuickTime 播放、剪映匯入都要在使用者的 Mac 上驗證（T50）。
- 合成測試資料：`python tests/fixtures/gen/make_all.py`（`--skip-video` 只產 docx／SRT）。

## 7. 給新 session 的開場 prompt（可直接貼上）
```
請讀 docs/HANDOFF.md、docs/PLAN.md、docs/contracts-changelog.md（smartcut 課程影片智能剪片工具）。
Wave 0、1 已合併；Wave 2 的 12 個任務在分支 claude/wave2，T23 渲染器尚未完成。
先確認 T23 的狀態（必要時依 HANDOFF 第 1 節重做），合併後開 Wave 2 的 PR 給我看；
我同意合併後，依 PLAN 第 6.0 節的模型分配開始 Wave 3（T30 → T40 ∥ T41 ∥ T51）。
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

## Wave 2 完成後給 Wave 3 的注意事項（協調者整理）

契約 2.2.0。開工前請先讀這節和上一節。

- **T30 管線串接**：
  - `build_cutlist` 的 `silences` 直接傳 `scan_audio` 的原始結果（不要先扣 `keep_ms`）；`probe` 不填 `gop_*`，用 `gop_stats(list_keyframes(...))` 補。
  - 伺服器每次 `apply_edit` 後呼叫 `cutlist.refresh_with_cues`（T24 已做）；CLI 的編輯路徑也要。
  - `build_highlight_candidates` 要傳 `snap=project.settings.snap`；呼叫前先濾掉 `selections.highlights` 未勾的段落；重新產生時保留 `source=user` 與手動調整過的候選並重新編號；`highlights.order` 由呼叫端設定。
  - `plan_outputs` 的 `keyframes` 傳毫秒清單；`est_seconds` 用 `render.estimate_render_seconds` 補；未分析時丟 ValueError。
  - `PipelineFacade.peaks` 目前沒有進度與取消（峰值工作停在 0%），要補；`peaks` 要寫入 `scan_audio` 的快取。
  - render 進度：有 `key` 時是該支的比例，沒有 key 是整體比例；取消時回傳部分結果，不要丟例外。
  - `load_cues` 在 SRT 檔變動時更新 `project.inputs.srt`（之後要重新確認）。伺服器會覆寫 analyze 回傳的 `ui`、`output_dir`、`review`。
  - `import_csv` 回傳新的 Project，呼叫端要存檔。LLM `accepted` 由呼叫端加入 `project.suggestions`。
  - `app._make_facade()` 已呼叫 `DefaultFacade()`，T30 實作它即可。
- **T23（若需重做）**：一律以 `spec.encode` 為準（學生版可能被規劃器改成重新編碼）；copy 的 `src_start_ms` 是關鍵影格、`planned_start_ms` 是原起點；
  mkv 等非 mp4／mov 來源的 copy 切點要約 kf+0.14 秒或先 remux；Piece 跨單元時依段落邊界細分 MeasuredPiece；擋掉輸出路徑等於來源影片的情況。
- **T40 GUI 整合**：
  - 前端讀 `GET /api/project` 的 `X-Project-Path`、用 `PUT /api/project/ui` 存分頁與縮放等介面狀態。
  - 「另外輸出 ASS」同時出現在字幕（T36）與輸出（T37）畫面，留一處。
  - 「直接呼叫 Claude API 分析」的按鈕還沒有任何畫面放（預設關閉的功能），放在大綱或字幕畫面。
  - `store.isIncluded` 沒考慮主軸取消勾選，規劃器有考慮，預估可能不同；改 store 的 helper。
  - `store.patchHighlight` 不更新 `highlights.order`（精華畫面目前自己送 order）。
  - 時間軸＋表格同頁：確認焦點在按鈕上按空白不會觸發兩次；1280×800 下表格有一部分在首屏以下，可壓縮。
  - 批次決定是 N 次 PATCH，幾千列會慢，可考慮批次端點。
  - LLM 匯入報告只存在記憶體，重新整理會消失。
  - 真實後端下再驗：學生版 spec、同名檔案、規劃警告、Range 串流、peaks。
- **其他已知缺口**：預覽代理檔沒做 540p 轉檔（PLAN 3.12）；多個實例共用 cookie 名稱 `smartcut_token`；`refresh_with_cues` 不更新 `NO_CUES` 旗標；
  T24 量到的記憶體 76MB 是用替代流程，接上真實管線後要重量；範例資料 S0017 刻意標 mismatch_suspect，和內容不一致是已知的。
- **T50 校正**：T10 時間格式、T14 錯字與比對門檻、T22 精華評分都是依合成資料推測；剪映 SRT 若大量首尾相接，精華候選可能超過 90 秒；Excel 的 CP950 行為只模擬過。
