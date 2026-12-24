# smvideo（smartcut）交接說明（Handoff）

> 給下一個接手的 session／agent。先讀完這份，再讀 `PLAN.md`（v0.3）與 `docs/contracts-changelog.md`。

## 1. 目前狀態（2026-12-24）
- **Wave 0、1、2 已完成並合併到 main**（PR #2、#3、#4）。
- **Wave 3 進行中**，分支 `claude/wave3`（已推送，**尚未開 PR**），契約 **2.3.0**。最近一次 `pytest -q`：1233 passed、21 skipped（約 2 分鐘）。
  | 任務 | 狀態 |
  |---|---|
  | T30 管線串接與 CLI | 已合併；`-m slow tests/integration/test_pipeline.py` 2 passed |
  | T40 GUI 與後端整合 | 已合併（`docs/manual-test.md` 是手動測試清單） |
  | T51 使用文件 | 已合併（README） |
  | T60a 一鍵呼叫訂閱版 CLI（核心＋`llm-tools`／`llm-auto`） | 已合併 |
  | T41 端到端測試 | **執行中**，只寫 `tests/e2e/`，未 commit |
  | T60b 一鍵呼叫的伺服器與畫面 | **執行中**，未 commit；授權它改 `LlmSettings`、升契約 2.4.0 |
  - 執行中任務的 worktree 在 `.claude/worktrees/`（T41＝`agent-ab308ef671691bb24`，T60b＝`agent-af88f70b9119ea8e9`），分支名 `claude/wave3-t41`、`claude/wave3-t60b`。
    **容器被回收時未推送的部分會遺失**，需照 PLAN 第 6 節的 T41、T60 重做。
- **下一步**：
  1. T41、T60b 回報後：檢查改動範圍、合併進 `claude/wave3`、跑全套與慢速／e2e 測試、推送。
  2. 開 Wave 3 的 PR（`gh api repos/vboys60-dev/smvideo/pulls`，GraphQL 不能用），**等使用者同意再合併**。
  3. Wave 4：T50 在使用者的 Mac 上實機驗收。
- **需求原文**：`docs/requirements.md`。**計畫**：`docs/PLAN.md`（含 Wave 3 追加的 T60）。

## 2. 使用者已確認的決定
- 技術選型：FastAPI＋本機網頁（原生 JS，wavesurfer.js 7.12.12 放在 `smartcut/web/vendor/`）。
- Q1–Q14 照預設；Q8、Q14 因下一點取消。
- **不把字軌封裝進 mp4**：字幕只輸出外掛 `….標題.srt`、`….逐字.srt`（可選 `.ass`），輸出影片只含影音（契約 2.0.0）。
- 模型分配照 PLAN 第 6.0 節，effort 一律 high。
- 每一波完成後開 PR，**使用者說要合併才合併**。
- 使用者是**訂閱方案**：要能用訂閱帳號接 claude／codex／agy，可選工具、模型、檔位（T60）。
- 未經使用者在 GUI 確認，不得輸出影片（T37 已做：確認核取方塊＋確認 hash）。

## 3. 還沒有的東西（等使用者提供）
- **已收到**：真實大綱 docx（2026-12-21 拜師座談，00:35:18，10 單元、7 主軸），只在原 session 的上傳區，**沒有放進 repo**（私人教材，不要 commit）。
  解析器已能讀出全部單元、細項、主軸與 4 則學生版編註；「原稿複查」表格內的時間備註沒讀到（排在單元之前），留到 T50。
- 樣本 U2–U4 仍缺：同一堂課的剪映 SRT、5–10 分鐘 copy 切出的測試影片、原始影片的 `ffprobe` 輸出。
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
Wave 0–2 已合併到 main；Wave 3 在分支 claude/wave3，依 HANDOFF 第 1 節確認 T41、T60b 的狀態
（沒有推送的話依 PLAN 重做），合併後開 Wave 3 的 PR 給我看，我同意才合併。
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
- **T23 已完成**（分支 `claude/wave2-t23`），呼叫端要配合的事見下方「T23 完成報告摘要」的「給 Wave 3」。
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

## T23 完成報告摘要（協調者已複驗並接受）

**驗收（T23 自己回報，全部 PASS）**
1. 長度：copy（35 分鐘合成片 gop1／gop8／pcm.mov／mkv）和各段實測長度總和的差 0 ms；和規劃長度 Σ(b−kf) 比每段多約 0.45 秒（10fps）／0.16 秒（30fps），屬 B-frame 延遲與片尾影格，和 spike 一致。重新編碼影格數 ±1 以內。
2. 輸出只有一條影像、一條聲音；render 內部也會驗證，不符回 failed。
3. 外掛 SRT 同步：字幕起點和實測聲音起點最大誤差 copy 41 ms（ts）、其他 ≤21 ms；重新編碼 ≤23 ms（門檻 100 ms）。
4. 被刪區段沒有殘留字幕（以唯一 ID 比對集合）。
5. 白色方塊＋嗶聲同步測試：A/V 偏移最大 1.7 ms（容許 35 ms）。
6. 取消與失敗：回 cancelled／failed、不丟例外、不留檔，沒有殘留的 ffmpeg 程序。

**偏離 PLAN 的決定（檢查時要決定是否接受）**
1. mkv 等非 mov 容器有 B-frame 時，`-ss` 加 3/23 秒（0.1304，來自 ffmpeg 的 seek 啟發式），不是先前寫的約 0.14 秒；`-t` 用 `b − ss`。另有安全網：實測長度比 `b−kf` 多 0.5 秒以上時，用關鍵影格找出實際起點、重新計時字幕並加警告。
2. mpegts／mpeg 來源先無損轉成 `work_dir/source.mp4` 再切（不轉會掉片段開頭約 2 秒）。代價是每支輸出都複製一次來源。
3. 只有一段時仍跑串接（PLAN 原寫跳過），讓 faststart 與時間對應一致。
4. 輸出後驗證：copy 以「和實測片段總和 ±2 秒」判失敗；`duration_error_ms` 照契約填「實際 − expected」，超過只警告。重新編碼以影格數 ±1 判定。驗證失敗時保留檔案供檢查，但 `status=failed`。
5. labels 細分：`origin_ids` 優先，另採重疊的 Segment（單元短片只採同單元）；短於 2.5 秒的邊角併入相鄰部分；空檔沿用前一段 labels。
6. videotoolbox 退回鏈：`-q:v 65` → `-b:v`（auto 時取 max(來源位元率, 4M)）→ libx264。成功路徑只能在 Mac 驗。
7. 產物先寫 `work_dir`，全部成功才 `os.replace` 到 `output_dir/subdir`；`work_dir` 不可以是輸出資料夾或其上層。
8. `RenderContext.extra` 可選 key：`keyframes_ms`、`frame_times_us`、`cache`、`source`。另新增公開 helper `render.benchmark_speed()`。

**契約文件請求（已處理，契約 2.2.1）**：`docs/contracts.md` §4.5「copy 容許 ±2000」改為「和實測片段總和比 ±2000；`duration_error_ms` 和規劃長度的差僅供參考」。

**給 Wave 3**
- **T30**：`work_dir` 用 `<output_dir>/.work/<key>`（key 的 `:` 要換掉）；render 只在 `.work` 為空時刪它，全部輸出完由 T30 刪除。`run_ffmpeg` 用 `find_ffmpeg()` 而非 `ctx.bins`。ts 來源可由 T30 先轉一次，再用 `extra["source"]`＋對應 `keyframes_ms`／`frame_times_us` 傳入。基準測試用 `render.benchmark_speed(src, encoder, cache)`。
- **T21（後續可調）**：copy 的 expected_duration 要預留每段固定多出量（約 3～5 格）；`origin_ids` 最好列齊 Piece 涵蓋的所有 Segment。
- **T25**：`RenderResult.measured` 已細分，可直接給 `build_chapters`。
- **T41**：可重用測試檔的 `video_onsets`／`audio_onsets`／`make_marker_media`；mkv／ts 來源的 AAC priming 讓聲音比 SRT 晚約 21 ms，是來源性質。
- **T50（Mac）**：確認 videotoolbox `-q:v 65` 與退回鏈；確認 Homebrew ffmpeg 的 3/23 秒啟發式是否相同（不同時安全網會警告）；校正 `estimate_render_seconds` 的經驗常數。

## Wave 3 摘要（協調者整理）

**還沒實測（要如實告訴使用者）**
- 任何真的模型呼叫都沒做過：`claude` 只確認參數可解析（訂閱登入、回覆格式待第一次真跑確認）；`codex` 只用假端點測過；`agy` 因沒有停用工具的方法，不自動執行。
- Claude API 路徑沒打過真的 API。
- Mac：videotoolbox、瀏覽器開啟、Finder 顯示、播放器看字幕同步。

**待使用者決定**
- GUI 沒有 CSV 匯出／匯入按鈕（端點與 `api.js` 已有，目前只能用 CLI）。已詢問，尚未回覆。

**已知缺口**
- 取消勾選的成品，上次輸出的檔案不會刪除。
- `llm-export --out` 預設是目前資料夾的 `llm/`，不是專案輸出資料夾。
- 大清單（2000 段）改單一切點約 0.6 秒（core 的 `refresh_with_cues`）；建議日後在 core 提供 `apply_edits`。
- `list_keyframes`、`benchmark_speed` 沒有取消參數。
- 全套 `pytest -q` 超過 1 分鐘的目標（約 2 分鐘），可再把慢的測試標 `slow`。
- 沒做 540p 預覽代理檔；多實例共用 cookie 名稱；`refresh_with_cues` 不更新 `NO_CUES`。
