# smvideo（smartcut）交接說明（Handoff）

> 給下一個接手的 session／agent。先讀完這份，再讀 `PLAN.md`（v0.3）與 `docs/contracts-changelog.md`。

## 1. 目前狀態（2026-12-24）
- **Wave 0–3 與聲音殘留修正全部合併到 main**（PR #2–#7；最後一次 `4a291c4`），契約 **2.4.0**。目前沒有進行中的任務。
  測試：`pytest -q` 1248 passed、57 skipped；`-m "slow or e2e"` 56 passed、1 xfailed（約 13–16 分鐘）。
- **T41 找到的問題**（第 1 項已修，其餘未修）：
  1. （已修，PR #7）原回報「片段尾端聽得到被刪句子」是量測誤判；實際殘留是每段開頭早於第一個畫面的 Δ 秒聲音（B-frame），已在串接時丟掉。
     未處理：copy 模式從關鍵影格到規劃起點之間仍有聲音（規劃時會警告），是否靜音由使用者決定。每個接點本來就有短暫的聲音時間戳空隙，T50 在 Mac 播放器上確認不會造成不同步。
  2. GOP 8 秒時精簡版 22 處刪除有 10 處未生效（約 36.8 秒保留），警告與 report.md 有列；開頭最多提早 7.4 秒。
  3. PLAN §8 的長度判準原文（和 expected 比 ±2 秒）不成立，實作照契約 2.2.1。
  4. `COPY_LEADIN_SPEECH` 旗標沒有設到段落上，只有文字警告。
- **下一步**：
  1. 向使用者取得第 3 節的樣本與 Mac 檢查結果。
  2. Wave 4：T50 在使用者的 Mac 上實機驗收。
- e2e 需要 `.fixtures_cache/`（或設 `SMARTCUT_FIXTURES`），缺少時整組略過而不是失敗；產生方式見第 6 節。
- **需求原文**：`docs/requirements.md`。**計畫**：`docs/PLAN.md`。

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
- **2026-12-25 已收到**（私人教材，放在 `~/Desktop/小法課程/2026-12-21-拜師/`，不要放進 repo）：主影片 `12月21日-小法拜師-小法知識教授師父分享.mp4`（35:21.9，HEVC 1080p30）、同一堂課的 SRT `12月22日-拜師-1_繁體.srt`（1012 句，檔名日期與內容不符）、大綱 docx。另有 `12月21日-拜師.mp4`（9:54，可能是 5–10 分鐘測試影片，待確認）。
- 樣本 U2–U4 的分開切片仍缺；`ffprobe` 已用主影片取得（見第 8 節）。
- Mac 檢查結果見第 8 節。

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
Wave 0–3 與聲音修正已合併到 main。下一步是 T50，先向我要 HANDOFF 第 3 節缺的樣本與 Mac 檢查結果。
```

## 8. T50 Mac 實機驗收進度（2026-12-25）

- **環境**：macOS 26.6.2、arm64、ffmpeg 9.0.2（Homebrew）。`spikes/mac/mac_check.sh` 已跑完，結果在 `spikes/.out/mac/mac_check_result.txt`（gitignored）。
- **videotoolbox**：`h264_videotoolbox`、`hevc_videotoolbox` 可用。10 秒 1080p 約 1.2 秒，libx264 veryfast 約 0.6 秒。位元率：`-q:v 65` 約 8.3 Mbps，`-b:v 6M` 約 6.0 Mbps，`-q:v 55` 約 6.0 Mbps。畫質還沒比較。
- **切段長度**：copy 切段＋concat 57.54 秒（預期約 57）；重新編碼 42.02 秒（預期約 42.07）。兩者都在 ±2 秒內。
- **爆音（通過）**：使用者在 Mac 上聽過重新編碼版約 13 秒的接點（靜音接上 1 kHz 音調），沒有啪一聲。另外的接點（重新編碼約 29 秒、copy 版約 18 秒與 39 秒）還沒有明確回報。
- **剪映匯入外掛 SRT（通過）**：`12月22日-拜師-1_繁體.srt` 匯入剪映後字幕無亂碼、時間對得上、沒有報錯。SRT 維持預設 UTF-8、不加 BOM、CRLF。
- **影音同步（待確認）**：copy 版影像起點 0.067 秒（2 影格）晚於聲音，還沒在播放器確認是否會被察覺。
- **大綱（待決定）**：原稿解析出 10 單元、7 主軸，有 O001–O007 的重疊與空檔（例如第一單元細項 1 與 3 重疊 28 秒、00:35:18 之後沒有涵蓋），另有主軸 06 的時間警告。要決定是修原稿，還是讓程式照原樣處理。「原稿複查」表格的時間備註還沒讀到。
- **還沒做**：QuickTime／VLC 播放接點與 VLC 載入外掛 SRT；videotoolbox 與 libx264 的畫質比較；2 小時、1GB 的記憶體與流暢度量測（Activity Monitor）。

## 9. 交接（2026-12-25 晚）

### 分支與 PR
- `claude/handoff-t50-mac`：本節與第 8 節。**PR #9**，等使用者確認是否合併。
- `claude/pywebview-window`（從 main 切出）：`gui --window` 用 pywebview 開原生視窗，選用套件 `smartcut[desktop]`，沒裝時退回瀏覽器。**PR #10**，等使用者確認是否合併。
- repo 根目錄的 `啟動smartcut.command` 是未追蹤檔，**不要 commit**。它會在 `.venv` 安裝 `smartcut[desktop]`，然後執行 `smartcut gui --window`。使用者已確認可以執行。

### 測試狀態
- （已過時）當時紀錄的 15 失敗已不存在：`b119a0b` 時 `tests/unit tests/integration` 實跑為 1305 通過、0 失敗、22 略過；合併後 main `731b240` 實跑為 1326 通過、0 失敗、22 略過（見第 11 節）。
- 「`pytest -q` 1248 passed」是 Linux 容器的舊紀錄，不適用於 Mac。

### 外部審查（只看了部分程式）
- **Gemini（`agy --model gemini-4-neon-high`）**：輸入被截斷，`smartcut/core/llm/bundle.py` 之後全部沒有看到。結論「目前不能簽核」。
- **Opus（`agy --model claude-opus-5-5-high`）**：逐項檢查了 Gemini 的報告，結論如下：
  - #2 分界點不在重疊區內：照設計做的，不是缺陷。Gemini 建議的修法會違反設計。
  - #1 空檔用 `snapped`：設計文件就是這樣寫的，問題是沒考慮鎖定段落重新分析的情境。「靜默遺失」是誇大。
  - #5 `gui --window`：大致不成立，報告建議的 `open_browser=not args.window` 會破壞退回瀏覽器的流程。
  - #4 keyframes：GUI 無法取消、沒有逾時是真的；CLI 第二次 Ctrl-C 可以中止。
  - #3、#6–#9：片段中沒有程式碼，只能當作待驗證。
- **Opus 指出、報告沒提的三點（都還沒驗證）**：
  1. 不相鄰段落的重疊可能沒被處理（例如 a 包含 b，c 與 a 重疊，只檢查相鄰配對）。
  2. 裁切後可能出現沒有字幕或長度為零的段落；橫跨 `r_lo`／`r_hi` 的句子群組會被當成「沒有字幕」。
  3. 關鍵影格時間四捨五入到毫秒（`keys.add(round(us / 1000))`），copy 切點可能早到前一個關鍵影格。需要 29.97fps 實測。

### agy 使用注意
- headless 模式遇到工具權限要求會自動拒絕，產生空輸出。`--sandbox`、`--settings` 的 allow 規則都沒有解決。
- 有效做法：把原始碼用 stdin 傳入（`cat bundle | agy --model … --mode plan --print-timeout 0 --output-format text`），提示開頭寫「不要使用任何工具，下方已提供完整原始碼」。注意不要在管線後面加 `</dev/null`，否則 stdin 會被蓋掉。
- 單一 argv 有大小限制，大型 bundle 要用 stdin。

### 下一步（依優先順序）
1. 為 `_resolve_pair` 與不相鄰重疊寫屬性測試（hypothesis），檢查排序、互不重疊、聯集不變、分界點不落在句子內部。
2. 用 29.97fps 影片實測 copy 切點的 pts 是否對準關鍵影格。
3. 第二批審查：送出剩餘模組（`server/`、`render.py`、`pipeline.py`、`runner.py`、`project_io.py`、`llm/`、`srt.py`、`outline`）。不要照 Gemini 的修法改 #2 與 #5。
4. 與使用者決定 #1（空檔用 `snapped` 還是 `effective`）的產品行為。
5. ~~查 Mac 上 15 個失敗測試的原因。~~（已結案：`b119a0b` 時 `tests/unit tests/integration` 為 0 失敗，見第 11 節。）
6. `keyframes._scan_packets` 加逾時與取消（審查 #4）。
7. T50 剩下的項目：QuickTime／VLC 播放與 VLC 載入外掛 SRT、大綱 O001–O007 的處理方式、videotoolbox 與 libx264 的畫質比較、2 小時 1GB 記憶體量測、copy 版 0.067 秒影音偏移是否會被察覺。

## 10. 交接（2026-12-25 P1 修正、契約 2.5.0、殘留問題 1）

**已合併**
- PR #15（`claude/fix-work-input-overlap`）已合併到 main（`b6263ca`）：殘留問題 1 已修。來源影片、字幕或大綱位於 `.work` 之下（一般檔案或指向其中的連結）時，`render_all` 會在 rmtree 之前拒絕，錯誤訊息為中文。比對以 `samefile` 進行，不比字串，避免 macOS 大小寫與 Unicode 繞過。無權限目錄改用 `os.path.exists`，不會拋 PermissionError。驗收：Opus 第一輪「需修正」（字串比對可繞過）→ agy 改 samefile → Opus 第二輪「通過」→ 一行修正（`os.path.exists`）→ 全套 15 失敗（與基準相同）、1278 通過。
- PR #14（`claude/p1-fixes`）已合併到 main（`b44498d`），包含兩個 commit：
  - `1f56e3c` P1 修正：#6 暫存清理路徑檢查與 ID 驗證；#7 `samefile` 比對輸入與輸出；#8 來源換檔後拒絕輸出（以記錄的 `mtime_ns` 重算指紋）；#12 孤立代理字元入口拒絕、可序列化檢查、autosave 攔 ValueError、手動存檔回 `500 SAVE_FAILED`。Opus 驗收的 `.work/source.mp4` 符號連結覆寫與建議項也已補上。
  - `d752ec4` 契約 2.5.0：`CONTRACT_VERSION` 2.5.0，新增 `POST /api/render` 的 `409 INPUT_CHANGED`，40 個 schema 僅版本號變動，changelog 與 `docs/api.md` 已更新。
- 測試：原紀錄之 15 failed 已過時（`b119a0b` 時 `tests/unit tests/integration` 實跑為 1305 passed、0 failed、22 skipped；合併後 main `731b240` 實跑為 1326 passed、0 failed、22 skipped；見第 11 節）。

**未完成**
- 殘留問題 1 的剩餘風險（低）：來源經過 `.work` 內的符號連結再指向外部，不會被擋；來源檔安全，但連結會斷。NFD、firmlink、權限情況與 Windows、網路磁碟沒有自動測試。
- 殘留問題 2、3（很低）：最後一支輸出途中換片不會被發現；`.work/source.mp4` 為資料夾時丟 PermissionError。
- 端到端（slow/e2e）與合成影片驗收、GUI 收到 409 的畫面、Linux、Windows、ruff 未跑。

**PR 狀態**
- PR #11（啟動檔）：已關閉，遠端分支已刪除。啟動檔現在在 `自動剪片/`，repo 外。
- PR #12（空檔 effective）、PR #13（GUI CSV 按鈕）：仍開著，未合併。#13 未在瀏覽器實測。

**agy 與 Opus 的使用規則**
- 「Opus」指 Claude Code 的 Opus（子代理 model: opus），不是 agy 的 claude-opus。先前 agy 的 Opus 審查結論已由 Claude Code Opus 重審，以重審結果為準。
- agy neon 只在 headless 模式下可用；prompt 放在 `--print` 後面，不要在管線後加 `</dev/null`。agy 的 Opus 額度已用盡（重置約 104 小時後）。
- Codex MCP 連線失敗，改用 Bash 的 `codex exec`（指令結尾加 `</dev/null`）。

**agy 外部 CLI 的決定**
- smartcut 目前不呼叫 agy。使用者決定「加上明確選用模式」，但需先完成實測：web、mcp、子代理、hooks 的阻擋尚未驗證。deny 規則名稱格式錯誤不會有警告，只能靠實測確認。

**下一步建議**
1. 處理殘留問題 2、3（需先決定：最後一支輸出途中換片是否要偵測；`.work/source.mp4` 為資料夾的情況是否要拒絕）。
2. 審閱 PR #12、#13。

## 11. 交接（2026-12-25 晚：PR #12／#13 合併、agy 維持不支援）

> 第 9 節的「PR #9、#10 等確認合併」與「PR #12、#13 未合併」已過時。以本節為準。

**目前狀態**
- `main` 含 `76b1ac5`（確認 hash 納入主軸 `unit_nos`、升級說明）與其後的文件 commit；之前的批次一、E、A 與審查後小修（`b3bbfef`）都已合併。沒有開著的 PR。
- 已合併：PR #9、#10（第 9 節）、#12（空檔 effective，`63fc52e`）、#13（CSV 按鈕，`998be69`）、#14、#15（第 10 節）。
- 契約版本 **3.2.0**（`CONTRACT_VERSION`；3.1.0 為切換專案前自動存檔失敗保護與 `discard_unsaved`，3.2.0 新增 `Project.reanalyze_needed` 存進專案檔與確認／輸出阻擋，見 `docs/contracts-changelog.md`）。
- **確認 hash**：已納入編輯過細項的 `student_note` 有無與編輯過主軸的 `unit_nos`。契約不升版。編輯過這些節點的已確認專案，更新後要重新確認一次（README 第 1.5 節）。

**今天的決定與結果**
- **空檔範圍**：用 `effective`。空檔範圍擴大時，舊決定重設為待定並記 `GAP_RESET`（info）。已合併（PR #12）。
- **大綱 O001–O007**：不改原稿，程式照原樣處理。
- **來源中途換檔**：決定「輸出完再檢查一次，變更就標該支失敗」。**已實作**（`render.py` 的 `_check_source_after`，commit `72263b4`），未做真實 ffmpeg 的端到端測試。
- **`.work/source.mp4` 為資料夾**：不處理。
- **匯入 CSV（PR #13）**：前端改傳原始 File，修正 Big5 亂碼。瀏覽器實測通過（預覽 1 項變更、0 列退回；套用後備註寫入）。
- **`--window` 匯出（PR #13）**：WKWebView 不處理 `<a download>`，改用 pywebview 原生存檔對話框（`smartcut/server/native.py`，`js_api`）。手動測試：按儲存寫出正確檔案（與匯出位元組相同，有 BOM）；按取消不寫檔、無錯誤。`SAVE_DIALOG` 已改為 `FileDialog.SAVE`。
- **agy**：**維持不支援**（路徑 B）。實測結論：有效的 deny 動作為 `command`、`write_file`、`read_file`、`read_url`、`mcp`；工具清單名稱（如 `run_command`、`search_web`）無效，會被忽略。以有效動作全部封鎖後，shell、寫檔、讀檔、網址、子代理、編輯工具皆被擋，但 `search_web` 仍會執行，無法達成全部封鎖。記錄於 `docs/improvement-plan.md`（commit `f0014b8`）。
- **「需要重新分析」旗標存進專案檔（契約 3.2.0，`claude/reanalyze-flag`）**：`Project.reanalyze_needed`（預設 `false`）存進專案檔；大綱（無靜音快取）或分析參數（`silence`、`heuristics`，排除即時套用的 `unreviewed_policy`）修改時設為 `true` 並作廢舊確認（避免不影響確認 hash 的修改直接繞過確認輸出）；`POST /api/confirm` 回 `409 REANALYZE_REQUIRED`，CLI `render`（含 `--yes`）拒絕輸出；僅分析成功並套用後清除。相容性：舊專案可直接開啟（缺欄位視為 `false`），但用 3.2.0 存過的專案檔（即使是 `false`），舊版程式都打不開（GUI 回 `422 INVALID_PROJECT`，舊版 CLI `analyze` 改名保留後另建新檔）。已知限制：
  - `settings.snap`（前後緩衝）也影響剪輯清單，但現有邏輯不把它列為需要重新分析。GUI 的「套用並重新分析」會接著跑分析，只有分析失敗、取消或直接呼叫 API 時有落差；是否納入由使用者決定。
  - 換掉 SRT 檔會讓確認失效，但不設這個旗標，維持現況。

**測試狀態（Mac）**
- `tests/unit tests/integration`：`b119a0b` 時實跑為 1305 通過、0 失敗、22 略過；合併後 main `731b240` 實跑為 1326 通過、0 失敗、22 略過；先前紀錄的 15 個失敗已不存在）。e2e（`-m e2e`）：35 通過、1 xfail。
- `76b1ac5` 實跑：`tests/unit tests/integration` 1329 通過、0 失敗、22 略過；`-m e2e` 35 通過、1 xfail。
- `claude/reanalyze-flag`（`b8a9699`）實跑：`tests/unit tests/integration` 1340 通過、0 失敗、22 略過；`-m e2e` 35 通過、1 xfail；`test.html` 36 通過、0 失敗；`generate_schemas.py --check` 40 個檔案最新。
- `-m slow`：`b3bbfef` 實跑為 20 通過、0 失敗、1 略過，71 秒。略過的是 `tests/integration/test_pipeline.py:814`，需要 Linux 的 `/proc`，Mac 上沒有。
- （先前紀錄的 15 個失敗已過時並結案。）
- 單元與整合測試的指令需要 `SMARTCUT_FIXTURES` 指向 `.fixtures_cache`（或在 repo 根目錄存在）。`.fixtures_cache` 由 `tests/fixtures/gen/make_all.py` 產生，已 gitignore。

**待辦（依優先順序，2026-12-25 更新）**
1. **真實 ffmpeg 的端到端測試**：輸出途中改來源，確認該支標為失敗、檔案保留。目前只有模擬測試（`tests/unit/test_render_source_check.py`，實作於 `72263b4`）。
2. ~~**查 Mac 上 15 個既有失敗的根因**~~（已結案：`b119a0b` 時 `tests/unit tests/integration` 實跑為 1305 通過、0 失敗、22 略過；合併後 main `731b240` 實跑為 1326 通過、0 失敗、22 略過）。
3. **T50 剩餘項目**：QuickTime 與 VLC 播放接點、VLC 載入外掛 SRT、videotoolbox 與 libx264 畫質比較、2 小時 1GB 記憶體量測、copy 版約 0.067 秒的影音偏移是否會被察覺。
4. **改善計劃 #6–#12**（`docs/improvement-plan.md` 第二節）：尚未逐項核對是否已完成。
5. **第 9 節第 1、2、6 項仍有效**：`_resolve_pair` 屬性測試、29.97fps 實測、`keyframes._scan_packets` 逾時與取消。

**已完成或已決定不做（不再列入待辦）**
- 第 10 節的殘留問題 2（最後一支輸出途中換片）：已於 `72263b4` 實作。
- 第 10 節的殘留問題 3（`.work/source.mp4` 為資料夾）：決定不處理。
- agy 明確選用模式：決定維持不支援（`f0014b8`）。

**環境與注意事項**
- 在 Codex MCP 連線失敗時，改用 Bash 的 `codex exec`（結尾加 `</dev/null`）。本次未使用。
- agy 的實測消耗了使用者的 agy 額度（數次呼叫）。agy 不支援後不需要再呼叫。
- `啟動smartcut.command` 是未追蹤檔，不要 commit（第 9 節）。
- 測試用的合成專案與腳本放在 scratch 目錄（`$TMPDIR/csvcheck`、`$TMPDIR/agy-lab`），不在 repo 內。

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

## 12. 交接（2026-12-25 深夜：本輪修復合併與未完成事項）

### 12.1 目前狀態
- 分支 `main`，與 `origin/main` 同步於 `99a2bef`。工作區乾淨，沒有殘留 worktree 或 impl 分支。
- 契約：`CONTRACT_VERSION` 3.2.0，`PROJECT_SCHEMA_VERSION` 1。舊版程式打不開 3.2.0 的專案（`extra_forbidden`），README 與 changelog 已說明。
- 測試基準（目前）：
  - unit＋integration：1351 通過、1 略過（`99a2bef` 後，`-m "not slow and not e2e"`）
  - e2e：35 通過、1 xfail
  - slow：20 通過、1 略過（略過的是需要 Linux `/proc` 的記憶體測試，Mac 上未驗證）
  - 前端 `smartcut/web/test.html`：38 通過
  - `contracts/generate_schemas.py --check`：OK，40 個檔案皆為最新

### 12.2 本輪合併的項目（新到舊）
- `99a2bef` 「需要重新分析」補兩個觸發條件：`settings.snap` 算進分析參數（`routes_edit._analysis_params`）；專案已有剪輯清單時換了 SRT，設旗標並清掉舊確認（`state.load_cues`）。新增 2 個測試。已 push 到 `origin/main`。
- `0daeda1` 精華少 2 格（項目 1）：根因是 open-GOP 來源切片時，`-ss` 跳到較晚的關鍵影格。`_encode_all` 改為兩段式 seek，輸入端提早 16 格（`REENCODE_PREROLL_FRAMES`），輸出端精確裁切。真實專案以 h264_videotoolbox 與 libx264 重跑，皆為 12641 格，狀態 done。±1 容許值、`_verify`、copy 模式都未改。
- `1b3307c`、`9459212` 「需要重新分析」的低嚴重度修正：render.js 收到 `REANALYZE_REQUIRED` 時先取消勾選再重新載入，畫面只顯示「需要先重新分析」；README 補上學生版編註與「讀不到字幕」兩種觸發條件。
- `aead83f`、`b8a9699` 「需要重新分析」旗標（項目 2，契約 3.2.0）：旗標存進專案檔。設定與大綱編輯時設旗標；只有分析成功套用才清除；一般編輯、失敗或取消都不清。`/api/confirm` 與 CLI 自動確認回 409 `REANALYZE_REQUIRED`。改分析參數時會清空舊確認，使 `/api/render` 也被擋下。
- `f3d7a8b` mock 修正（項目 4、5）：mock 的取消結果寫入工作所屬的專案，不再寫入目前專案；test.html 新增合併測試。
- 之前已合併的批次一、E、A：見 §9、§10、§11。

### 12.3 尚未完成／需要注意
- **已完成（2026-12-25 20:08）**：小法拜師專案的精華已重新輸出，狀態 done，影片 12641 格（ffprobe 確認），無警告。輸出在專案的 `_剪輯輸出/` 資料夾。
- **已確認（2026-12-25）**：小法拜師的單元片段是 copy 模式，不經過重新編碼，不受 1 格誤差影響；10 支片段的格數與剪輯清單預期（×30 fps）相符。精簡版與 axis 片段在此專案停用。不需要重出。
- **已解決**：`settings.snap` 與換 SRT 檔現在會設旗標（`99a2bef`）。
- **文件條件**：`docs/api.md` 第 94 行已補齊（`0327b1f`）；本檔 §11 的觸發條件仍只寫「沒有快取」。
- **本檔 §11 的測試數字與 main 版本已過時**：目前 unit＋integration 為 1351，main 為 `99a2bef`。
- **copy 模式多段串接（小法拜師已確認正常，2026-12-25）**：10 支單元片段 ffmpeg 整支解碼無錯誤；18 個接點在 QuickTime 播放，使用者確認正常。此前簡化指令看到的 `Could not find ref with POC` 在本案成品未重現；其他來源影片未驗證。
- **mock 的 `patchOutlineNode`**：不模擬「沒有靜音快取或讀不到字幕」的情況，與伺服器有既有差異。
- **mock 的順序斷言**：「通用重新載入訊息不會短暫出現」尚未用 MutationObserver 之類的方式斷言。
- **GUI 測試的副作用**：先前用系統層級按鍵測試時，剪貼簿被覆寫，部分按鍵可能送到其他 app。需要使用者自行檢查。
- **診斷素材**：`diag_frames/`、`real_vt/` 在 `/private/tmp` 與專案上層資料夾搜尋不到（原因未查證），無需刪除。
- **伺服器記憶體測試**：Mac 上未驗證。

### 12.4 工具與流程備註
- Codex：MCP 連線失敗，改用 Bash `codex exec -m gpt-6.1-sol --sandbox read-only "…" </dev/null`。
- agy：需 `--dangerously-skip-permissions`（已獲使用者授權）。提示用 `--print="$(cat …)"` 傳入，輸出在程序結束時才寫入，啟動的背景通知不代表完成。
- Opus：指 Claude Code 的 opus 子代理（`model: opus`、`effort: high`）。
- Sonnet：用於低嚴重度修正，與 agy 同樣走獨立 worktree 與分支。
- Git 身分：機器未設定，commit 用 `git -c user.name=李安時 -c user.email=lianshi@MacBook-AIR.local`，結尾 `Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>`。
- 工作流程：Opus 規劃或寫規格 → agy／Sonnet 實作（獨立 worktree 與分支）→ Opus 驗收 → fast-forward 合併到本機 main → 使用者確認後才 push。
- 只有使用者能拍板的項目才列出選項，Opus 給建議。

### 12.5 建議的下一步
1. ✅ 小法拜師專案的精華已重出（12641 格、done）。
2. ⬜ `docs/api.md` 第 94 行已修（`0327b1f`）；§11 的觸發條件描述與測試數字仍未改。
3. ✅ `settings.snap` 已納入旗標（`99a2bef`）。
4. ✅ copy 模式接點已用 QuickTime 確認正常，不另立項目。
5. ✅ 診斷素材已找不到，無需處理。
6. ✅ 章節（單元片段）已確認沒有 1 格誤差，不需重出。
