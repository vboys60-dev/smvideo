# smvideo（smartcut）交接說明

> 給下一個接手的 session／agent。需求見 `requirements.md`，計畫見 `PLAN.md`，契約異動見 `contracts-changelog.md`。
> 更早的交接紀錄（Wave 1–3、T23、各次合併）已移除，需要時看 git 歷史（`git show 29d8d33:docs/HANDOFF.md`）。

## 1. 目前狀態（2026-12-25）

- 三方審查（Codex Astra 6.3、Opus、agy Carbon）的前 5 項修復已完成並合併到 `main`，規格在 `archive/review-fixes-plan.md`。
- #07、#13、#14 也已修復合併，規格在 `archive/fix-07-13-14-plan.md`。
- 剩餘六項（#11、#12、#19、#20、M4、M6）也已修復合併，規格在 `archive/fix-6-items-plan.md`。時間軸清單的精華勾選文案也改為「精華候選」（`3101cd3`）。
- 沒有進行中的任務；以上都已 push 到 `origin/main`，修復用的 worktree 與分支已清掉。
- 契約：`CONTRACT_VERSION` 4.0.0（`/api/llm/export` 改 POST），`PROJECT_SCHEMA_VERSION` 1（與 3.2.0 專案檔互通）。
- 死碼清理（不改產品行為）：刪掉只有測試在用的函式、`offtopic_keywords.tsv`、重複實作與 `spikes/`（要用時 `git checkout 3b234de -- spikes`），三份完成的修復計畫移到 `archive/`。
- 測試（Mac，清理後）：unit＋integration 1386 通過、22 略過（slow 與 `/proc`）；e2e 35 通過、1 xfail；slow 20 通過、1 略過；`smartcut/web/test.html` 44 通過。
- 小法拜師成品已用 3.3.1 重新輸出（2026-12-25 晚間）：11 支的影格數、長度與舊版相同，只有精華 `.標題.srt` 多了主軸行。之後把精華 H006 終點延到 10:38，只重出精華（7:08）。舊成品備份在輸出資料夾旁的 `…_修復前備份/`。
- copy 接點：使用者先前在 QuickTime 確認過 10 支單元片段的 18 個接點正常（重出後切點相同）。其他來源影片的 copy 接點未驗證。重出的精華沒有人播放確認過。
- 該專案沿用舊分析（早於 FFmpeg 9 靜音偵測修正）。重新分析會多出 4 個靜音刪除候選（只影響精簡版，未啟用），且確認狀態會作廢。
- 在 worktree 跑腳本（非 `-m`）要加 `PYTHONPATH=.`，否則 `.venv` 會匯入主 repo。

## 2. 使用者已確認的決定

- FastAPI＋本機網頁（原生 JS，wavesurfer.js 放在 `smartcut/web/vendor/`），不用 npm 建置、依賴要少。
- 字幕只輸出外掛 `.srt`（可選 `.ass`），不封裝進 mp4；SRT 為 UTF-8、無 BOM、CRLF。
- 未經使用者確認，不得輸出影片（確認核取方塊＋確認 hash）。
- 要能用訂閱帳號接 claude／codex，可選工具、模型、檔位。`agy` **維持不支援**（`search_web` 擋不掉，見 `improvement-plan.md`）。
- 空檔範圍用 `effective`；大綱 O001–O007 的重疊與空檔照原樣處理，不改原稿。
- `.work/source.mp4` 為資料夾的情況不處理。
- 有學生版編註的細項與相鄰段落重疊時，重疊區在學生版一律剪掉（一般版分配規則不變）。
- 大綱 docx 被改只警告「仍使用舊版大綱」，不禁止輸出。

## 3. 使用者偏好與工作流程

- 介面與文件用繁體中文；回報簡短，說清楚做了什麼、還沒做什麼。
- 只有使用者能拍板的項目才列選項，並給建議。
- 流程：Opus 規劃 → agy／Sonnet 實作（獨立 worktree 與分支）→ Opus 驗收 → fast-forward 合併 → **使用者確認後才 push**。
- 「Opus」指 Claude Code 的 opus 子代理（`effort: high`），不是 agy 的 claude-opus。
- 六項修復那輪使用者指定：Opus 與 Codex `gpt-6.2-sol` 並行獨立規劃，再整合；Sonnet（`effort: high`）分批並行實作。
- Codex：MCP 連線失敗時用 Bash `codex exec -m gpt-6.1-sol --sandbox read-only "…" </dev/null`。
- agy（開發用）：需 `--dangerously-skip-permissions`（已授權）；`--print="$(cat …)"`，輸出在程序結束時才寫入。
- Git 身分未設定：`git -c user.name=李安時 -c user.email=lianshi@MacBook-AIR.local commit`。

## 4. 環境與資料

- M5 MacBook Air、24GB、macOS；ffmpeg 9.0.2（Homebrew）；`h264_videotoolbox`、`libx264` 可用。
- 測試用 `.venv`；需要 `.fixtures_cache/`（`python tests/fixtures/gen/make_all.py` 產生）或設 `SMARTCUT_FIXTURES`，缺少時 e2e 整組略過。
- 前端模擬模式：repo 根目錄 `python -m http.server`，開 `/smartcut/web/?mock=1`。
- 私人教材在 `~/Desktop/小法課程/`，**不要放進 repo 或 commit**。
- 啟動檔在 repo 外（`自動剪片/`），不要 commit。
- mkv 等非 mov 容器有 B-frame 時，copy 切段的 `-ss` 有偏移修正，改 `render.py` 前先讀 `spike-ffmpeg.md`。

## 5. 未完成

**需使用者自行檢查**
- 先前 GUI 測試用系統層級按鍵，剪貼簿被覆寫，部分按鍵可能送到其他 app。

**已確認仍未做**
- 前端 mock 的 `patchOutlineNode` 不模擬「沒有靜音快取或讀不到字幕」。
- 「重新載入訊息不會短暫出現」沒有自動測試。
- Linux `/proc` 記憶體測試未在 Mac 驗證。
- HEVC 預覽代理檔（`hvc1`）使用者已同意結案：WKWebView（`--window` 使用的引擎）以合成 mkv 實測，`hvc1` 可播、`hev1` 不可播；聲音、拖曳與 Safari.app 未測。mp4／mov／m4v／webm 直接播原檔，不產生代理檔。
- CLI `llm-run`／`llm-auto` 在最後一塊完成到存檔之間按 Ctrl-C，建議仍可能寫入（毫秒級空窗）。

**審查發現、這次沒修**（編號見 `archive/review-fixes-plan.md`；原報告在暫存資料夾，未入庫）
- 同一空檔反覆調整會累積 `GAP_RESET` 提示；第二次存檔衝突會蓋掉第一份「未存的修改」。
- 未驗：網路磁碟／iCloud 的存檔保護、copy 片尾實際畫面、GUI 與 CLI 同時輸出。

**較早紀錄的待辦（未逐項核對現況，動手前先查）**
- 測試：`_resolve_pair` 與不相鄰段落重疊的屬性測試；29.97fps 的 copy 切點實測；輸出途中改來源的真實 ffmpeg 端到端測試。
- `keyframes._scan_packets` 加逾時與取消。
- `improvement-plan.md` 第二節 #6–#12。
- Mac 驗收剩餘：VLC 播放與載入外掛 SRT、videotoolbox 與 libx264 畫質比較、2 小時 1GB 記憶體量測、copy 版約 0.067 秒影音偏移是否可察覺。
- copy 模式從關鍵影格到規劃起點之間仍有聲音（只警告，是否靜音未決定）；`COPY_LEADIN_SPEECH` 旗標沒設到段落上。
- 真實模型呼叫（claude／codex／Claude API）沒有實測紀錄。
- 小缺口：取消勾選的成品不刪舊檔；大清單改單一切點約 0.6 秒；沒有 540p 預覽代理檔；多實例共用 cookie 名稱；`refresh_with_cues` 不更新 `NO_CUES`；來源經 `.work` 內符號連結指向外部時連結會斷。
