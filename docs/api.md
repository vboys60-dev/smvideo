# smartcut 本機 REST API

> 契約版本 **5.0.0**。型別名稱都是 `smartcut/core/models.py` 的模型，JSON Schema 在 `contracts/schemas/<型別>.json`。
> 伺服器（T24）照本文件實作；前端（T16 的 `web/js/api.js` 與 `mock_api.js`）照本文件呼叫。修改規則見 `docs/contracts.md` 第 1 節。

## 1. 共同規則

### 1.1 連線與安全（PLAN 3.14）
- 只綁 `127.0.0.1`。`smartcut serve --port 0 --no-browser` 就緒時在 stdout 印一行 `SMARTCUT_READY port=<p> token=<t>`。
- **Host 檢查**：`Host` 必須是 `127.0.0.1:<port>` 或 `localhost:<port>`，否則回 `421`（防 DNS rebinding）。
- **Token**：啟動時產生隨機 token。瀏覽器開啟 `http://127.0.0.1:<port>/?token=<t>`；伺服器驗證後設定 cookie
  `smartcut_token`（`HttpOnly; SameSite=Strict; Path=/`）並 302 轉址到 `/`。之後每個請求以下列任一方式帶 token：
  cookie `smartcut_token`、header `X-Smartcut-Token`（Electron 等宿主程式用）。`?token=` 只在 `GET /` 有效。
  缺少或錯誤回 `401`。例外：`GET /api/health` 不需要 token。
- **檔案路徑**：`/api/project/open`、`/api/project/new` 的輸入只接受原生對話框剛回傳的路徑、`/api/upload` 回傳的路徑、
  最近清單裡的路徑，或使用者在專案頁手動輸入的路徑。`/api/reveal` 只接受 `output_dir`（含其下的檔案）、專案檔與三個輸入檔
  （v2.2.0 收緊）。其他回 `403 PATH_NOT_ALLOWED`。`/media/video` 只提供目前專案登記的影片。

### 1.2 格式
- 請求與回應本文都是 `application/json; charset=utf-8`（另有說明者除外）。時間一律整數毫秒。
- **錯誤**：應用層錯誤回 `{"detail": {"code": "<錯誤碼>", "message": "<繁體中文說明>"}}`；
  請求格式錯誤回 FastAPI 預設的 `422 {"detail": [...]}`。常見錯誤碼：

  | HTTP | code | 意義 |
  |---|---|---|
  | 400 | `BAD_REQUEST` | 參數不合法（例如 pps 不在 100、20、4、1） |
  | 400 | `INPUT_NOT_FOUND` | 新專案的輸入檔不存在 |
  | 401 | `TOKEN_REQUIRED` | 缺少或錯誤的 token |
  | 403 | `PATH_NOT_ALLOWED` | 路徑未登記 |
  | 403 | `LLM_DISABLED` | `settings.llm.api_enabled=false`，或訂閱版 CLI 的 `cli_enabled=false` |
  | 404 | `NO_PROJECT` | 還沒有開啟專案 |
  | 404 | `NOT_FOUND` | ID 或檔案不存在 |
  | 409 | `CONFIRM_REQUIRED` | 尚未確認，或確認後又有修改（hash 不一致） |
  | 409 | `HASH_MISMATCH` | `POST /api/confirm` 送的 hash 不是目前的 hash |
  | 409 | `REANALYZE_REQUIRED` | `POST /api/confirm`、`POST /api/render`（v5.0.0）：字幕、大綱或分析參數改過、剪輯清單尚未重建，須先重新分析（v3.2.0） |
  | 409 | `PROJECT_MISMATCH` | 請求帶的 `X-Project-Id` 與伺服器目前開啟的專案不同（另一個分頁換了專案）（v3.3.0） |
  | 409 | `INPUT_CHANGED` | 來源影片內容與分析時不同（v2.5.0）。須重新分析並確認後再輸出 |
  | 409 | `JOB_RUNNING` | 已有同類工作在執行（分析中不能編輯剪輯清單、渲染中不能再開渲染或重新分析） |
  | 409 | `PROJECT_CHANGED_ON_DISK` | `POST /api/confirm`、`POST /api/render`：專案檔被其他程式改過，須先重新載入（v5.0.0） |
  | 500 | `PICKER_FAILED` | 選檔對話框或「在 Finder 顯示」執行失敗（v5.0.0） |
  | 412 | `LLM_UNAVAILABLE` | 沒有安裝 `smartcut[llm]` 或沒有金鑰；或指定的 CLI 未安裝、不支援自動執行 |
  | 416 | — | Range 超出檔案範圍 |
  | 421 | — | Host 不合法 |
  | 422 | `INVALID_PROJECT` | 專案檔格式錯誤或版本過新 |
  | 501 | `PICKER_UNSUPPORTED` | 目前平台沒有原生選檔對話框 |
  | 403 | `BAD_ORIGIN` | 以 cookie 驗證的寫入請求帶了其他來源的 `Origin`（v2.2.0） |
  | 409 | `CONFLICT` | 目標已鎖定、建議無法套用（v2.2.0），或錯字和已修正的範圍重疊（v5.0.0） |
  | 413 | `TOO_LARGE` | 本文太大（例如 `project.ui` 超過 256 KB）（v2.2.0） |
  | 421 | `BAD_HOST` | Host 不合法（v2.2.0 起附上 code） |
  | 500 | `SAVE_FAILED` | 專案檔寫入失敗（v2.2.0；v3.1.0 起切換專案前自動存檔失敗也會回傳） |
  | 500 | `FFMPEG_NOT_FOUND`／`FFMPEG_ERROR` | 找不到 ffmpeg，或 ffmpeg 執行失敗（v2.2.0） |
  | 501 | `NOT_IMPLEMENTED` | 管線尚未接上（開發中）（v2.2.0） |

- **編輯回應**：所有修改專案的 PATCH／PUT／POST 端點都回 `EditResponse`：
  `{"item": <更新後的物件>, "estimates": LengthEstimates, "reanalyze_needed": bool}`。
  回應中的 `reanalyze_needed` 只表示**這次編輯**是否需要重新分析；專案的累積狀態記在 `Project.reanalyze_needed`（v3.2.0）。
  `estimates` 是 `{"unit_clips": {"count", "total_ms"}, "axis_clips": …, "condensed": …, "highlights": …}`。
- **PATCH 語意**：只套用請求本文中**有出現**的欄位；明確送 `null` 代表清除（例如 `SegmentPatch.user: null` 清除手動調整）。
- **專案一致檢查（選用）**：請求可帶 header `X-Project-Id: <project.id>`；若與目前開啟專案的 `id` 不同，回 `409 PROJECT_MISMATCH`（v3.3.0）。未帶 header 的呼叫端照舊。
- **自動存檔**：每次成功修改後 debounce 1 秒寫入專案檔，並更新 `updated_at`。若磁碟上的專案檔已被外部程式修改，則不覆寫，將記憶體中的修改另存為 `project.smartcut.未存的修改.json` 並記錄存檔錯誤（v3.3.0，可透過 `GET /api/project/status` 查詢）。
- **確認失效**：任何會改變 `compute_confirm_hash()` 結果的修改，都會讓 `GET /api/review` 的 `up_to_date` 變成 false。
- **輪詢**：背景工作不用 SSE，前端每 500ms 輪詢 `GET /api/jobs/{id}`。

### 1.3 靜態檔
`GET /` 回 `smartcut/web/index.html`；其餘網頁資源以根路徑提供（`/css/app.css`、`/js/app.js`、`/vendor/wavesurfer/…`），
index.html 一律用相對路徑引用。

## 2. 專案

| 方法 | 路徑 | 請求 | 回應 | 說明 |
|---|---|---|---|---|
| GET | `/api/health` | — | `{"ok": true, "version": str, "contract_version": str}` | 不需要 token |
| GET | `/api/env` | — | `EnvReport` | ffmpeg／ffprobe 版本、可用編碼器、videotoolbox 試跑、LLM SDK 與金鑰是否存在、`can_reveal` |
| POST | `/api/project/new` | `NewProjectRequest` | `ProjectOpened` | 建立專案（尚未分析：`outline`、`cutlist` 為 null），寫入專案檔並加入最近清單。上傳快取裡的字幕、大綱會先複製到 `<output_dir>/來源/` 並改指過去。讀不到字幕或大綱、或輸出資料夾寫不進去回 `400 BAD_REQUEST`。之後前端呼叫 `POST /api/analyze`。原專案有未存修改時先自動存檔，失敗回 `500 SAVE_FAILED` 且不切換；帶 `discard_unsaved=true` 可跳過存檔（v3.1.0） |
| POST | `/api/project/open` | `OpenProjectRequest` | `ProjectOpened` | 開啟專案檔；`warnings` 列出輸入檔搬移、變更、遷移等。字幕、大綱仍在上傳快取時複製到 `來源/` 並立即存檔（不更新 `.bak`）；複製失敗不擋開啟，列在 `warnings`。原專案有未存修改時先自動存檔，失敗回 `500 SAVE_FAILED` 且不切換；帶 `discard_unsaved=true` 可跳過存檔（v3.1.0） |
| GET | `/api/project` | — | `Project` | 目前專案；header `X-Project-Path` 是專案檔路徑（UTF-8 百分比編碼，用 `decodeURIComponent` 解開）（v2.2.0） |
| GET | `/api/project/status` | — | `{"dirty": bool, "save_error": str\|null, "changed_on_disk": bool, "warnings": ProjectWarning[]}` | 存檔是否待寫入／失敗、專案檔是否被外部程式改過，以及目前仍有效的警告（含即時比對大綱 docx 變更）（v3.3.0） |
| PUT | `/api/project/ui` | JSON 物件（≤ 256 KB） | `EditResponse`（`item` = ui） | 取代 `project.ui`；分析中也可以；不影響確認 hash（v2.2.0）；只有這種變更時不更新 `.bak`（v5.0.0） |
| POST | `/api/project/save` | — | `SavedResponse` | 立即存檔（平常靠自動存檔） |
| GET | `/api/recent` | — | `RecentEntry[]` | 新到舊 |
| POST | `/api/pick` | `PickRequest` | `PathResponse` | macOS 原生對話框；使用者取消時 `path=null`；非 macOS 回 501；對話框執行失敗回 `500 PICKER_FAILED` |
| POST | `/api/upload?kind=srt\|docx` | 原始檔案內容（`application/octet-stream`），header `X-Filename`（URL 編碼的原檔名） | `PathResponse` | 拖放上傳 SRT／docx，存到 `<cache_root>/uploads/<sha1>/<檔名>`，回傳可用於 `/api/project/new` 的路徑。這裡只存快取；建立或開啟專案時才複製到 `<output_dir>/來源/` |
| POST | `/api/reveal` | `{"path": str}` | `{"ok": true}` | 在 Finder 顯示；執行失敗回 `500 PICKER_FAILED` |

## 3. 媒體

| 方法 | 路徑 | 請求 | 回應 | 說明 |
|---|---|---|---|---|
| GET | `/media/video` | header `Range: bytes=a-b`（選用） | `206`（有 Range）或 `200`，影片位元組 | PLAN 3.12。`Accept-Ranges: bytes`、`Content-Range`、以 1MB 為單位串流；超出範圍 `416`。瀏覽器不支援的容器（mkv）改提供快取中的 remux 預覽代理檔 |
| GET | `/api/peaks?pps=100\|20\|4\|1` | — | `application/octet-stream`：Int8 陣列（值 0–127） | 第 k 個值涵蓋 `[k·1000/pps, (k+1)·1000/pps)` ms。header：`X-Peaks-Pps`、`X-Duration-Ms`、`X-Peaks-Count`。峰值還沒算好時回 `202` 與 `Job`（kind=peaks），前端輪詢完成後重試 |
| GET | `/api/cues?fixed=0\|1` | — | `Cue[]` | 原始字幕；`fixed=1` 時套用 `decision=fixed` 的錯字修正（預覽用） |

## 4. 編輯

所有端點在分析工作執行中回 `409 JOB_RUNNING`。

| 方法 | 路徑 | 請求 | `EditResponse.item` | 說明 |
|---|---|---|---|---|
| PATCH | `/api/outline/nodes/{node_id}` | `OutlineNodePatch` | `Axis`／`Unit`／`Item` | 設 `edited=true`。改到時間相關欄位（`range`、`ranges`、`unit_nos`、`student_note`）且專案已有 cutlist 時，伺服器以快取的靜音結果重建 cutlist（`build_cutlist(prev=舊 cutlist)`）；若沒有靜音快取，或讀不到字幕，則 `reanalyze_needed=true`，並將 `Project.reanalyze_needed` 設為 `true` 存進專案、同時作廢舊確認（清空 `review`）（v3.2.0）。只改標題等非時間欄位不會設旗標 |
| PATCH | `/api/segments/{id}` | `SegmentPatch` | `Segment` | 改 `user` 時自動 `locked=true` 並立即重算空檔（`GAP_RESET` 規則不變，v3.3.0）；切點落在句子中間時加 `MID_CUE_MANUAL`；`verdict` 送出時 `match.method=user`。改 `user` 或 `locked` 後，若解除鎖定的段落大綱時間已過期，可能重建整份清單，或回 `reanalyze_needed=true`（讀不到字幕也是；contracts.md 4.3，v5.0.0） |
| PATCH | `/api/gaps/{id}` | `GapPatch` | `Gap` | |
| PATCH | `/api/removals/{id}` | `RemovalPatch` | `Removal` | 範圍改變時設 `source=user`（重新分析時保留，v3.3.0） |
| POST | `/api/removals` | `RemovalCreate` | `Removal`（201） | 手動新增刪除 |
| POST | `/api/cutlist/batch` | `{"ops": EditOp[]}`（1–50000 筆） | `EditResponse`（item 是整份 `Cutlist`） | 批次修改，全有全無；找不到 ID 404，內容不合法 400／422，分析中 409 `JOB_RUNNING`（v2.3.0）。含段落 `user`／`locked` 時的重建與 `reanalyze_needed` 同 `PATCH /api/segments/{id}` |
| PUT | `/api/selections/{product}` | `{節點ID: bool}`（整份取代該成品的勾選表） | `Selections` | `product` ∈ unit_clips、axis_clips、condensed、highlights |
| PATCH | `/api/highlights/{id}` | `HighlightPatch` | `HighlightCandidate` | 勾選或調整切點 |
| PUT | `/api/highlights/order` | `OrderRequest` | `EditResponse` | 拖曳排序（v2.2.0 更正：和其他修改端點一樣回 `EditResponse`） |
| POST | `/api/highlights/regenerate` | — | `EditResponse` | 重新產生候選（保留 `source=user` 與使用者調整過的候選） |
| PATCH | `/api/typos/{id}` | `TypoPatch` | `TypoCandidate` | `decision=fixed` 且沒有 `fixed_text` 時用 `suggestion`；`add_to_dict=true` 時寫入錯字詞庫。修正範圍和同一句另一筆已修正的錯字重疊回 `409 CONFLICT`（v5.0.0） |
| PUT | `/api/settings` | `Settings` | `Settings` | 改了 `silence`、`snap` 或 `heuristics`（`unreviewed_policy` 除外）時 `reanalyze_needed=true`，並將 `Project.reanalyze_needed` 設為 `true` 存進專案、同時作廢舊確認（清空 `review`）（v3.2.0） |
| PUT | `/api/outputs` | `Outputs` | `Outputs` | 成品勾選、編碼模式、字幕格式、檔名覆寫 |
| PUT | `/api/student` | `StudentSettings` | `StudentSettings` | 學生版三種模式與逐一決定 |
| POST | `/api/suggestions/{id}/accept` | — | `Suggestion` | 套用建議。建議已拒絕、目標已鎖定或由使用者決定、刪除候選不可更改或時間不重疊、字幕已改變（`cues_sha1` 不符）、LLM 建議沒有簽章、精華建議的單元已不在大綱時回 `409 CONFLICT`（細節見 contracts.md 4.4） |
| POST | `/api/suggestions/{id}/reject` | — | `Suggestion` | |
| GET | `/api/estimates` | — | `LengthEstimates` | 即時預估（不考慮關鍵影格），大綱畫面用；精華扣掉已套用的刪除與重疊 |
| GET | `/api/plan` | — | `RenderSpec[]` | 完整規劃（含關鍵影格調整、檔名、預估秒數、warnings） |
| GET | `/api/review` | — | `ReviewStatus` | 目前 hash、確認狀態與未處理項目數 |
| POST | `/api/confirm` | `ConfirmRequest` | `ReviewStatus` | 專案檔被其他程式改過先回 `409 PROJECT_CHANGED_ON_DISK`（v5.0.0）；若 `Project.reanalyze_needed=true` 回 `409 REANALYZE_REQUIRED`（v3.2.0）；再比對前端從 `/api/review` 取得的 `current_hash`，不一致回 `409 HASH_MISMATCH`。成功時寫入 `review.confirmed_at/confirmed_hash` |

## 5. 背景工作

| 方法 | 路徑 | 請求 | 回應 | 說明 |
|---|---|---|---|---|
| POST | `/api/analyze` | `AnalyzeRequest` | `Job`（202） | 步驟權重：probe 2%、大綱 3%、SRT 2%、關鍵影格 20%、音訊掃描 60%、剪輯清單 13%。大綱節點 ID 位移時，勾選、學生版決定、段落與檔名設定跟著內容換 ID 並清空 `last_render`（v3.3.0）。完成後專案已更新，`review` 清空；成功時清除 `reanalyze_needed` 並移除 `INPUT_CHANGED` 警告（v3.3.0），失敗或取消保持原狀（v3.2.0）。分析、LLM 或輸出工作執行中回 `409 JOB_RUNNING`（LLM 部分 v2.4.0，輸出部分 v5.0.0）。沒有簽章或字幕簽章不符的未處理 LLM 建議會移除（`SUGGESTION_STALE`） |
| POST | `/api/render` | `RenderRequest` | `Job`（202） | 專案檔被其他程式改過回 `409 PROJECT_CHANGED_ON_DISK`；接著檢查字幕是否變更（變更時設 `reanalyze_needed` 並作廢確認，v3.3.0）、`reanalyze_needed`（回 `409 REANALYZE_REQUIRED`，v5.0.0）與確認 hash（不一致回 `409 CONFIRM_REQUIRED`），再檢查來源影片是否與分析時相同（不同回 `409 INPUT_CHANGED`，v2.5.0）。同一輸出資料夾同時只能有一個輸出；驗證失敗或來源中途被改的檔案改名為「（驗證未通過）」而不覆寫正式檔（v3.3.0）。`children` 是各 RenderSpec.key。完成後 `result.results` 是 `RenderResult[]`，並依 key 合併寫入 `project.last_render`（部分輸出會保留先前仍有效的紀錄，依 key 覆蓋，非整份取代） |
| GET | `/api/jobs` | — | `Job[]` | 新到舊。已結束的工作只保留最近 20 個（依結束時間），更早的查詢回 404（v4.0.0） |
| GET | `/api/jobs/{id}` | — | `Job` | 每 500ms 輪詢 |
| POST | `/api/jobs/{id}/cancel` | — | `Job` | 設定取消；子行程在 2 秒內結束，未完成的輸出會刪除 |

## 6. 匯出匯入與 LLM

| 方法 | 路徑 | 請求 | 回應 | 說明 |
|---|---|---|---|---|
| GET | `/api/export/cutlist.csv` | — | `text/csv; charset=utf-8`（UTF-8 BOM、CRLF），`Content-Disposition: attachment; filename*=UTF-8''cutlist.csv` | 欄位見 `csvio.CSV_COLUMNS` |
| POST | `/api/import/cutlist.csv?dry_run=0\|1` | CSV 原始內容（`text/csv`） | `DiffReport` | 依 ID 比對、只套用可編輯欄位；拒絕有改動且起訖相同的零長度範圍，套用後重算空檔（v3.3.0）；改到段落起訖時的重建與 `reanalyze_needed` 同 `PATCH /api/segments/{id}`（回應仍是 `DiffReport`，旗標從專案讀）；`dry_run=1` 只回報差異 |
| POST | `/api/llm/export?task=match\|typos\|disfluency\|highlights` | — | `{"paths": [str, …]}` | 寫到 `<output_dir>/llm/`（路徑 B），回傳 prompt.md 與 input.json 的路徑。`highlights` 依單元、細項與主軸勾選過濾內容，缺少剪輯清單時回 `400 BAD_REQUEST`（v4.0.0 起由 GET 改為 POST） |
| POST | `/api/llm/import` | 結果 JSON 原始內容 | `ImportReport` | 依匯入當下可送出的範圍驗證目標、引用字幕及建議時間涵蓋的字幕。`match` 的字幕範圍為專案全部字幕，證據仍須與目標段落重疊，`mismatch_suspect` 也可用與 `best_span` 重疊的證據。口誤與精華建議的起訖必須是某一句字幕的起點／終點。通過驗證的項目加入 `project.suggestions`（status=open），payload 帶 `cues_sha1`（依匯入當下的字幕；匯出後換過字幕要重新匯出） |
| GET | `/api/llm/estimate?task=…` | — | `{"chars": int, "model": str}` | 路徑 C 送出前顯示資料量讓使用者確認 |
| POST | `/api/llm/run?task=…` | — | `Job`（202，kind=llm） | 路徑 C；`api_enabled=false` 回 403、沒有 SDK 或金鑰回 412。完成後 `result` 是 `ImportReport` |
| GET | `/api/llm/tools` | — | `{"tools": CliTool[]}` | 路徑 D：本機的訂閱版 CLI。第一次呼叫時偵測（只跑版本、說明、清單子命令），之後用快取（v2.4.0） |
| POST | `/api/llm/tools/rescan` | — | `{"tools": CliTool[]}` | 重新偵測（v2.4.0） |
| GET | `/api/llm/cli/estimate?task=…&tool=…&model=…&effort=…` | — | `{"tool", "provider", "model", "effort", "calls", "chars"}` | 送出前確認用；`model`、`effort` 省略時用該工具的預設值，回傳實際會用的值（`effort` 可能是 null）。不送出任何內容（v2.4.0） |
| POST | `/api/llm/cli/run?task=…&tool=…&model=…&effort=…` | — | `Job`（202，kind=llm） | 依單元逐次呼叫 CLI。`cli_enabled=false` 回 403；CLI 未安裝或不支援回 412；模型名稱或檔位不合法回 400；已有 LLM 工作回 409。可用 `/api/jobs/{id}/cancel` 取消（不會新增任何建議）。完成後 `result` 是 `ImportReport`，建議已加入專案（v2.4.0） |

`CliTool`：`{"name": "claude"|"codex"|"agy", "provider": str, "installed": bool, "path": str|null, "version": str|null,
"auto": bool, "reason": str, "models": [{"name", "note", "efforts": str[]}], "models_note": str, "efforts": str[],
"default_model": str|null, "default_effort": str|null}`。`auto=false` 時 `reason` 說明原因。
路徑 D 的端點只接受工具名稱、模型與檔位；執行檔路徑一律由伺服器偵測，模型與檔位一律經 `local_cli.resolve_choice` 驗證。

## 7. 前端 mock 對照

`web/js/mock_api.js`（`?mock=1`）以 `contracts/examples/` 模擬：`GET /api/project` → `project.example.json`；
`GET /api/cues` → `cues.example.json`；`GET /api/plan` → `render_specs.example.json`；其餘端點在記憶體中修改這份專案並回傳 `EditResponse`。
Job 以計時器模擬進度。mock 不檢查 token。
