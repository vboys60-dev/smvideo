# smvideo（smartcut）交接說明

> 給下一個接手的 session／agent。需求 `requirements.md`、架構 `PLAN.md`、契約 `contracts.md`／`api.md`、契約異動 `contracts-changelog.md`。
> 舊的交接、修復計畫（`docs/archive/`）與改善計劃已移除，需要時看 git 歷史：`git show fa8fc58:docs/<路徑>`。

## 1. 目前狀態（2026-12-26）

### 進行中：改 AI 大綱提示詞（等使用者同意動手）

- 起因：使用者實機跑 11-24（2026-12-26），大綱解析出 0 單元、0 段。原因是 docx 寫「單元一：」、時間換行、手打「•」細項，且摘要頁與詳細版都有單元標題。解析器本輪沒改過。使用者選擇改提示詞、不改程式。
- 已完成：`~/Desktop/小法課程/小法課程大綱文件規範_剪輯格式版.txt`（原檔未動；改寫 4.3、新增第十一節）。合成範例用現在的解析器讀取正確；沒有實際請外部 AI 產出。
- Opus high 審過，建議尚未套用。上一輪問「要我現在改嗎？」，使用者還沒回答（接著只說 handoff）。
  - **必改**：① 單元有帶時間的細項時，短片與精華只剪細項時段，11.3 要求細項時間相接、只有閒聊／等待／無聲可留空並列出（11-24 現有時間約 25%、1022 秒不在任何細項內）。② 「沒精確時間就寫一般段落」是錯的（無聲消失），改成「3. 標題（時間待確認）：」，會有 `ITEM_NO_TIME`。③ 單元內小標、表名含「對照表／課程總結／修訂紀錄／原稿複查／複查／核心科儀流程速記」會讓後面細項全部不收，要禁用。④ 單元內表格、文字方塊、Word 自動編號、「3、」「1）」會變假細項，底框口訣讀不到；條列只用「•」「（甲）」「①」。⑤ 「原稿複查後不列入剪輯」不正確：段落以「第一單元…」開頭會回到單元模式，改成每筆以「1. 」開頭。⑥ 學生版編註要同一段、用［］，換行或分段即失效；會剪掉整個細項，部分不公開要拆成獨立細項。⑦ 導覽總表、第一至第四章、細項內文一律寫「單元一」，不寫「第一單元」。
  - **可改**：單元核心與「單元核心：」同段且 1–2 句；細項可用 Heading 3 但要手打「1. 」；時間只用「–」；程式取第一個「含時間」的括號（不是第一組括號）；主軸寫「單元一、三」、一格一個、兩行同格、放第一個單元之前；主標題不寫日期、標題不用「｜」；5.2／7.4 提到第十一節；11.8 自我檢查回報單元數、細項數、無時間細項、未涵蓋時段。
  - 上次給的 11-24 改寫指令「時間戳記一律不改」**不要用**，要改成請 AI 補足細項時間涵蓋。
- 暫緩未做的另一條路：解析器認得「單元N：」與「•」，讀不到單元時明確提示（目前只顯示空清單）。

### 等實機驗收：第二次全專案審查的修正。三波全部完成、最終驗收通過，**已併入 main（未 push）**，等實機驗收

**現況（2026-12-26）**
- T01–T13 與驗收中加開的 T15、T16 都通過 Opus high 驗收，關卡 1、2 通過（分支 `fix/int`）；T14 與最終驗收（`fix-plan.md` §5.3、§5.5 共 38 列）也通過。使用者同意後已 fast-forward 到 `main`，**未 push**，使用者在用的 `smartcut.app` 沒更新。
- T14 在分支 `fix/t14`：契約 5.0.0、schema、mock、文件。
- `啟動smartcut.command` 直接跑 repo 程式（已是新版），`smartcut.app` 仍是舊版。開舊專案前先複製整個專案資料夾。
- push 要使用者同意（`main` 領先 `origin/main` 20 多個 commit）。使用者決定：小法 12-21 原專案先不重新分析，在複本上聽過新精華再決定。
- 關卡 2 實跑：pytest 1515 通過／58 略過（名單同基準）、e2e 35＋1 xfail、slow（render＋pipeline）14＋1 略過、schema OK、WEB 52。
- 關卡 3 實跑：pytest 1515 通過／58 略過（名單同基準）、e2e 35＋1 xfail、slow 20＋1 略過、schema OK、WEB 58；打包與失敗還原通過。
- 真實專案唯讀比對（12-21）：單元／主軸差幾秒；**重新分析後精華 428.3 → 378.0 秒、9 → 11 段**（原因是相接字幕各算一句）；不重新分析則不變。更新前先備份專案資料夾，要維持現有精華就不要重新分析。
- worktree 在 `../smvideo-wt/`：`int`、`t01`–`t16`、`_verify/`、`_jobs/`。

**下一步**
- push、換掉 `smartcut.app` 要使用者同意。使用者實機驗收（`manual-test.md` 第 9 節），完成後移除 worktree 與分支。
- 指派：編碼全部用 sonnet high（codex sol 額度用完，使用者 2026-12-26 改派）；Opus high 驗收。
- 提示裡寫明不可 `git stash`，反證用 `git archive HEAD` 解到暫存資料夾。

**尚存限制與待辦**
- 「逐一決定」選了保留、節點遺失後才改成 CUT，仍會保留。
- 兩個細項大綱時間完全相同時，刪掉選剪掉的那個會依另一個的保留輸出。
- 換字幕並重新分析後再還原鎖定段落，仍用舊切點（再分析一次即可）。
- 改大綱時間或還原過期切點重建清單時，`SUGGESTION_STALE`／`OUTLINE_NODE_LOST` 提示可能消失（讀碼推論）。
- 舊版沒有 `item_id` 的已接受 AI 精華，只刪細項時不會取消勾選。
- `build.sh` 還原用的 `mv` 若也失敗，舊版只剩 `.smartcut.app.old.*`，可加一行提示。
- 尚未做：使用者實機驗收（`manual-test.md` 第 9 節）。copy 長度警告寫「每段約多 0.1–0.2 秒」，10 fps 合成片實測約 0.5 秒。

**給使用者的提醒**
- 更新後每個舊專案要重新確認一次；使用前先備份課程專案資料夾（`fix-plan.md` §7）。
- 真實專案的大綱 docx 指向系統快取，清快取就讀不到；新版第一次開啟時會複製到輸出資料夾的 `來源/`。

**背景**：依據 `docs/review-report.md`。使用者拍板過：首尾相接字幕各算一句；Word 已刪的節點不放回大綱、只提示；切點調回原位時學生版重疊區照剪；精華扣掉親自套用的刪除；Claude API 路徑保留。規劃時延伸的兩項（「已刪不放回」也套用細項與主軸、精華 copy 可能帶回刪除內容時改重新編碼）使用者沒單獨回覆，隨開工照規劃書實作。規劃書定稿未再送 astra 覆審。

### 先前狀態

- 三方審查與後續 #07、#13、#14、#11、#12、#19、#20、M4、M6 修復都已合併並 push 到 `origin/main`。
- 上一版契約把 `/api/llm/export` 改成 POST；目前版本見 `contracts.md`，`PROJECT_SCHEMA_VERSION` 1。
- 死碼清理與文件壓縮已完成；`spikes/` 需要時 `git checkout 3b234de -- spikes`。
- 測試（Mac，app 打包後）：unit＋integration 1391 通過、22 略過（slow 與 `/proc`）；e2e 35 通過、1 xfail；slow 20 通過、1 略過；`smartcut/web/test.html` 44 通過。
- macOS app：`packaging/build.sh [輸出資料夾]`（PyInstaller 6.22.3、獨立 venv 在 `build/venv`、內含 ffmpeg／ffprobe、ad-hoc 簽章）。在 M5／macOS 26.6 上以 `sandbox-exec` 禁讀 `/opt/homebrew`、`/usr/local`、repo＋`env -i` 驗證過分析、輸出、GUI 啟動與存檔；結果見第 5 節的未驗證項目。`pywebview` 版本固定，因為關閉確認框用到它的 cocoa 內部函式 `BrowserView.display_confirmation_dialog`（升版要重測關閉鈕與 ⌘Q）。
- `--window` 的收尾在 `closing` 事件（`server/native.py` 的 `confirm_and_shutdown`）：⌘Q 不會執行 `webview.start()` 之後的程式。`closing` 裡不能用 `window.create_confirmation_dialog`（死鎖，已實測）。有分析／輸出／LLM 工作才詢問，peaks 不算。
- 小法拜師成品已用 3.3.1 重新輸出（2026-12-25 晚）：11 支影格數、長度與舊版相同，只有精華 `.標題.srt` 多主軸行；之後把精華 H006 終點延到 10:38 只重出精華（7:08），沒有人播放確認。舊成品備份在輸出資料夾旁的 `…_修復前備份/`。
- copy 接點：使用者在 QuickTime 確認過 10 支單元片段的 18 個接點（重出後切點相同）。其他來源影片未驗證。
- 該專案沿用舊分析（早於 FFmpeg 9 靜音偵測修正）。重新分析會多 4 個靜音刪除候選（只影響精簡版，未啟用），且確認會作廢。
- 在 worktree 跑腳本（非 `-m`）要加 `PYTHONPATH=.`，否則 `.venv` 會匯入主 repo。

## 2. 使用者已確認的決定

- FastAPI＋本機網頁（原生 JS、wavesurfer 放 `web/vendor/`），不用 npm 建置、依賴要少。
- 字幕只輸出外掛 `.srt`（可選 `.ass`），不封裝進 mp4；SRT UTF-8、無 BOM、CRLF。
- 未經確認（核取方塊＋確認 hash）不得輸出影片。待確認（PENDING）項目**不擋**輸出，照目前清單輸出並列在輸出頁。
- 要能用訂閱帳號接 claude／codex，可選工具、模型、檔位。
- 空檔範圍用 `effective`；大綱 O001–O007 的重疊與空檔照原樣處理，不改原稿。
- `.work/source.mp4` 為資料夾的情況不處理。
- 學生版編註細項與相鄰段落重疊時，重疊區在學生版一律剪掉（一般版分配不變）。
- 大綱 docx 被改只警告「仍使用舊版大綱」，不禁止輸出。
- 首尾相接的字幕各算一句（`SentenceGroup` 只合併時間重疊的）。
- Word 已刪、使用者改過的節點不放回大綱，只在 `OUTLINE_NODE_LOST` 標「（你改過）」。
- 切點調回原位視同沒調過：學生版重疊區照剪。
- 精華扣掉親自按「套用」的刪除；待定的不動。
- Claude API 路徑保留，不刪。
- **`agy` 維持不支援**（smartcut 不呼叫，只能走匯出／匯入）。原因（agy 1.6.4 實測）：`--settings` 的 deny 可擋寫檔、shell、讀檔，但 `search_web` 找不到有效規則名稱仍會執行；無效規則名稱不會警告，不能當 fail-closed；`--mode plan` 不給最終答案。`web_search`、`read_url`、`mcp`、子代理、hooks、deny/allow 優先序、字幕注入都未驗證。若日後要做：所有呼叫附靜態 deny、在空暫存目錄執行、版本精確白名單。

不可退步的行為：輸出目的地不得等於任何輸入檔；清理只限輸出下的 `.work`、單元 ID 入口驗證；來源影片換過要擋輸出（指紋以記錄的 `mtime_ns` 重算）；自動存檔失敗要看得見、阻擋切換專案但給放棄出口；拒絕孤立代理字元；改狀態或寫檔的 API 一律非 GET；背景工作寫回時保留目前的狀態欄位。

## 3. 使用者偏好與工作流程

- 介面與文件用繁體中文；回報簡短，說清楚做了什麼、還沒做什麼。
- 只有使用者能拍板的項目才列選項，並給建議。
- 流程：Opus 規劃 → agy／Sonnet 實作（獨立 worktree 與分支）→ Opus 驗收 → fast-forward 合併 → **使用者確認後才 push**。
- 「Opus」指 Claude Code 的 opus 子代理（`effort: high`），不是 agy 的 claude-opus。
- 六項修復那輪使用者指定：Opus 與 Codex `gpt-6.2-sol` 並行獨立規劃再整合，Sonnet（`effort: high`）分批並行實作。
- Codex：MCP 連線失敗時用 Bash `codex exec -m gpt-6.1-sol --sandbox read-only "…" </dev/null`。
- agy（開發用）：需 `--dangerously-skip-permissions`（已授權）；`--print="$(cat …)"`，輸出在程序結束時才寫入。
- Git 身分未設定：`git -c user.name=李安時 -c user.email=lianshi@MacBook-AIR.local commit`。

## 4. 環境與資料

- M5 MacBook Air、24GB、macOS；ffmpeg 9.0.2（Homebrew）；`h264_videotoolbox`、`libx264` 可用。
- 測試用 `.venv`；需要 `.fixtures_cache/`（`python tests/fixtures/gen/make_all.py` 產生）或設 `SMARTCUT_FIXTURES`，缺少時 e2e 整組略過。
- 前端模擬模式：repo 根目錄 `python -m http.server`，開 `/smartcut/web/?mock=1`。
- 私人教材在 `~/Desktop/小法課程/`，**不要放進 repo 或 commit**。
- 啟動檔在 repo 外（`自動剪片/`），不要 commit。
- mkv 等非 mov 容器有 B-frame 時 copy 的 `-ss` 有偏移修正，改 `render.py` 前先讀 `spike-ffmpeg.md`。

## 5. 未完成與未驗證

**需使用者自行檢查**
- 先前 GUI 測試用系統層級按鍵，剪貼簿被覆寫，部分按鍵可能送到其他 app。

**已確認仍未做**
- 前端 mock 的 `patchOutlineNode` 不模擬「沒有靜音快取或讀不到字幕」。
- 「重新載入訊息不會短暫出現」沒有自動測試。
- Linux `/proc` 記憶體測試未在 Mac 驗證。
- HEVC 預覽代理（`hvc1`）使用者同意結案：WKWebView（`--window` 引擎）以合成 mkv 實測 `hvc1` 可播、`hev1` 不可播；聲音、拖曳、Safari.app 未測。mp4／mov／m4v／webm 直接播原檔。
- CLI `llm-run`／`llm-auto` 在最後一塊完成到存檔之間按 Ctrl-C，建議仍可能寫入（毫秒級）。
- 真實模型呼叫（claude／codex／Claude API）沒有實測紀錄。

**第二次審查修正：尚未實機驗證**（步驟見 `manual-test.md` 第 9 節）
- 相接字幕新規則下的真實課程切點、精華扣除刪除後的接點聽感、100 段以上 copy 精簡版的 QuickTime 播放。
- 現有小法專案開啟後搬到 `來源/`、拖放建新專案。
- 精華頁「◀句／句▶」與字幕頁「加入詞庫」（只有讀碼與瀏覽器測試）。
- 重新打包的 app；（選用）訂閱版 CLI 跑精華看長度是否遵守。

**已知限制**
- 以前如果因封面圖產生過錯誤的預覽檔（`preview-2.mp4`），要刪掉該影片的快取資料夾才會重建。

**macOS app 未驗證**
- 沒在另一台乾淨的 Mac 上開過；Gatekeeper 放行步驟（README 1.6）沒有實際走過。
- TCC：沒測過從 Finder 開啟時，桌面／文件／下載／外接磁碟的授權提示，以及允許後 osascript 選檔與 ffmpeg 讀寫是否正常。
- 需要 macOS 26.0 以上（Homebrew bottle 的 `minos`）；要支援舊版得改用自行編譯或舊版的函式庫。
- 打包版裡的確認框只確認有跳出（`sample` 看到 `NSAlert runModal`），按鈕行為是用同一份原始碼以 `.venv` 開真視窗驗證。沒有人用滑鼠與鍵盤實際操作過 app。
- 沒測打包版的真實 LLM 呼叫、CSV 匯出存檔框。
- 結束時如果存檔失敗只寫 log，不會詢問（專案檔被外部改過時仍會另存「未存的修改」）。
- 分析中的關鍵影格掃描不能取消，確認結束後可能要等它跑完，視窗暫時沒有回應（修改已先存檔）。
- GPL 對應原始碼的提供方式尚未決定（要散布給別人前處理）。

**審查發現、沒修**（編號見 `git show fa8fc58:docs/archive/review-fixes-plan.md`）
- 同一空檔反覆調整會累積 `GAP_RESET` 提示；第二次存檔衝突會蓋掉第一份「未存的修改」。
- 未驗：網路磁碟／iCloud 的存檔保護、copy 片尾實際畫面、GUI 與 CLI 同時輸出。

**使用者已決定、尚未實作**
- 裁切後零字幕的段落要加 `PENDING_REVIEW`，`NO_CUES` issue 改為 pending（目前只有 `NO_CUES` warn）。

**較早的待辦（動手前先查現況）**
- `GET /api/plan`、`POST /api/render` 持 `state.lock`，對其他 API 的延遲未實測。
- 測試：`_resolve_pair` 與不相鄰重疊的屬性測試；29.97fps 與真實 mkv（B-frame）的 copy 切點實測；輸出途中改來源的真實 ffmpeg 端到端測試。
- `keyframes._scan_packets` 加逾時與取消。
- Mac 驗收剩餘：VLC 播放與載入外掛 SRT、videotoolbox 與 libx264 畫質比較、2 小時 1GB 記憶體量測、copy 版約 0.067 秒影音偏移是否可察覺。
- copy 模式關鍵影格到規劃起點之間仍有聲音（只警告，是否靜音未決定）；`COPY_LEADIN_SPEECH` 旗標沒設到段落上。
- 啟發式門檻（比對、口誤、錯字、精華評分）與時間預估常數尚未用真實樣本系統校正。
- 小缺口：取消勾選的成品不刪舊檔；大清單改單一切點約 0.6 秒；沒有 540p 預覽代理；多實例共用 cookie 名稱；`refresh_with_cues` 不更新 `NO_CUES`；來源經 `.work` 內符號連結指向外部時連結會斷；VFR 來源沒有警告；搬到輸出資料夾途中失敗時，已搬出的檔案不會列在 `RenderResult.files`，也不會清除（`render.py` 的 `_Job.run`）。
