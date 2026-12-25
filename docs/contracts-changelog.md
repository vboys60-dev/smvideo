# 資料契約變更紀錄

> 共用契約：`smartcut/core/models.py`、`docs/api.md`、`web/js/store.js`、`web/js/api.js`。
> 每次變更新增一節（最新的在最上面），寫明變更內容、原因、影響的任務。由協調者（Opus）審核並遞增 `CONTRACT_VERSION`。
> 版本規則：新增欄位或端點＝minor；改名、刪除、改語意＝major；只改說明＝patch。

## 4.0.0（2026-12-25，剩餘六項修復：匯出、取消、工作紀錄、HEVC 預覽、大綱頁文案）

`GET /api/llm/export` 移除，依版本規則屬 major。沒有新增或刪改任何模型欄位，`PROJECT_SCHEMA_VERSION` 維持 1，舊專案檔不受影響。

**端點**

- `GET /api/llm/export` 改為 `POST /api/llm/export`，查詢參數與回應不變，不保留 GET。POST 會檢查 `Origin`。前端 `api.js` 的 `llmExport` 已跟著改。

**行為**

- `POST /api/llm/run` 的工作在寫入建議前若已取消，不寫入任何建議，工作狀態為 `cancelled`。
- 背景工作紀錄只保留最近 20 個已結束的（依結束時間），超過的在送出新工作時刪除，之後 `GET /api/jobs/{id}` 回 404。排隊中與執行中的工作不受影響。
- `match_input.json` 等 LLM 匯出檔、`cutlist.csv`、`chapters.txt`、`report.md` 改用原子寫入，目標是符號連結時換掉連結本身，不再寫進連結指向的檔案。`llm/` 或輸出資料夾本身是連結時照舊跟隨。
- 原子寫入的兩項副作用：
  - 上述匯出檔的權限由 0644 變成 0600，與專案檔、`cutlist.json` 相同。
  - CLI `export-csv --out` 指向符號連結時會換成一般檔案，不再寫到連結目標；`--out /dev/stdout` 不能再用。
- HEVC 來源的預覽代理檔標記 `hvc1`。快取檔名改為 `preview-2.mp4`，舊的 `preview.mp4` 不再沿用，非 mp4／mov／webm 的影片會重轉一次預覽。
- 大綱頁的精華勾選改稱「精華候選範圍」（欄名「精華候選」）：它只決定自動挑選與 LLM 分析的範圍，不影響已勾選的精華片段。

**補記：移除沒有使用者的內部函式**（不改 `models.py`、`api.md`、`store.js`、`api.js`，不升版，不重產 schema）

- 移除只有測試在用的 `similarity.jaccard`／`containment`／`is_prefix_restart`、`intervals.merge_close`／`find_overlaps`、`snap.neighbor_boundary`、`timeparse.has_time_token`、`glossary.save_glossary`／`default_offtopic_keywords`、`Glossary.canonical`／`expand`，以及 `smartcut/data/offtopic_keywords.tsv`（預設值仍是 `models.DEFAULT_OFFTOPIC_KEYWORDS`）。
- `contracts.md` 第 6 節的介面表與 `tests/unit/test_skeleton.py::INTERFACES` 已同步。

## 3.3.1（2026-12-25，修正精華主軸標題與 LLM 建議範圍）

修正既有行為，`PROJECT_SCHEMA_VERSION` 維持 1。

- 精華的 `MeasuredPiece.labels` 帶出 `axis_id`。每個候選各自取同細項（無細項時取同單元）中重疊最多的段落作為主軸來源，標題預覽與輸出採同一規則。
- `highlights` 的 LLM 輸入依單元、細項與主軸勾選過濾字幕與細項；缺少剪輯清單時回 `400 BAD_REQUEST`。
- 自動呼叫 LLM 時，每塊結果依該塊實際送出的目標與字幕驗證。手動匯入以當下可送出的範圍為準，`match` 可引用專案全部字幕作為證據，仍須通過時間驗證。
- 接受建議時，若對象已由使用者決定、屬於不可更改的刪除候選、刪除候選與建議時間不重疊，或建議已被拒絕，回 `409 CONFLICT`。

## 3.3.0（2026-12-25，審查問題修復：大綱對應、學生版、編輯與輸出／存檔保護）

新增端點、選用 header、錯誤碼與 Issue code，並更新多項既有語意；沒有新增或刪改任何模型欄位，`PROJECT_SCHEMA_VERSION` 維持 1，與 3.2.0 的專案檔完全互通。

**端點、header 與錯誤碼（`docs/api.md`）**

- **新端點 `GET /api/project/status`**：回傳 `{"dirty": bool, "save_error": str | null, "changed_on_disk": bool, "warnings": ProjectWarning[]}`（一般 dict，不新增模型），即時檢查大綱 docx 是否變更與專案檔是否被外部程式修改。
- **新 header `X-Project-Id`（選用）與錯誤碼 `409 PROJECT_MISMATCH`**：請求帶 `X-Project-Id` 且與伺服器目前開啟專案的 `id` 不同時回 `409 PROJECT_MISMATCH`；未帶 header 的呼叫端維持原狀。

**新 Issue code（`docs/contracts.md`）**

- `Issue.code` 建議值新增：`OUTLINE_IDS_MOVED`、`OUTLINE_MATCH_UNSURE`、`OUTLINE_NODE_LOST`、`MATCH_RESET`。

**語意變更**

- **重新分析**：docx 節點編號位移時，舊專案的勾選、學生版逐一決定、段落、精華候選與檔名設定跟著內容換成新 ID，並清空 `last_render`；大綱時間改變時重設非啟發式 `match` 並記 `MATCH_RESET`。
- **學生版**：有學生版編註的細項與相鄰段落重疊時，重疊區在學生版一律剪掉（一般版分配規則不變）；細項缺時間剪不到、尚未逐一決定、或無編註卻被剪時加入 `RenderSpec.warnings`；copy 模式片尾貼近剪除區時改用重新編碼。
- **編輯**：修改段落 `user` 會立即重算空檔（沿用既有決定與 `GAP_RESET` 規則）；修改刪除候選範圍後設 `source=user`；CSV 匯入拒絕有改動且起訖相同的零長度範圍。
- **輸出**：驗證未通過或輸出途中來源影片被改時，影片與字幕改名為「`<檔名>（驗證未通過）.*`」而不覆寫正式檔；字幕換過時 `render_all` 與 CLI 拒絕輸出；同一輸出資料夾同時只能有一個輸出工作執行。
- **存檔**：專案檔被外部程式（如 CLI）修改後，伺服器存檔不覆寫，另存成 `project.smartcut.未存的修改.json` 並回報存檔錯誤；CLI 輸出與匯入建議前會重讀專案檔合併寫回，避免覆寫 GUI 修改。

**`contracts/`**：`generate_schemas.py` 重新產生，40 個 schema 僅 `x-contract-version` 改為 `3.3.0`、`index.json` 的 `contract_version` 改為 `3.3.0`，無其他結構變動。

## 3.2.0（2026-12-25，需要重新分析的狀態存進專案檔）

新增欄位與錯誤碼，沒有刪改既有欄位或端點，所以是 minor。`PROJECT_SCHEMA_VERSION` 維持 1，不寫遷移。

**`models.py`**

- `Project` 新增 `reanalyze_needed: bool = False`：大綱或分析參數改過、剪輯清單尚未重建的狀態，存進專案檔，預設 `false`。不計入 `compute_confirm_hash`，也不放進 `project.ui`。
- `contracts/examples/project.example.json` 補上 `"reanalyze_needed": false`。

**設定、清除與作廢舊確認**

- 透過伺服器編輯大綱或設定且本次編輯需要重新分析時，設 `project.reanalyze_needed = true` 並清空 `project.review`。
- 作廢舊確認的原因：部分觸發重新分析的修改（例如 `heuristics.repeat_sim` 或已編輯細項只改 `student_note` 文字）不改變確認 hash；若不清空舊確認，已確認的專案仍可直接呼叫 `POST /api/render` 或 CLI `render` 輸出舊結果。清空後既有的確認檢查會直接擋下（`/api/render` 回 `409 CONFIRM_REQUIRED`）。
- `PUT /api/settings` 判斷是否需要重新分析時排除 `heuristics.unreviewed_policy`（它在規劃時即時套用，與 `cutlist.py` 的 `params_hash` 一致）。
- `EditResponse.reanalyze_needed` 的語意不變，仍代表「這一次編輯」是否觸發重新分析；專案的累積狀態以 `Project.reanalyze_needed` 為準。
- 只有分析成功並套用後才清除為 `false`（`pipeline.analyze` 與 `POST /api/analyze` 完成套用處）。一般編輯、分析失敗、分析取消，以及把設定改回原值都不清除。

**端點與 CLI**

- **`POST /api/confirm`**：`project.reanalyze_needed` 為 `true` 時回 `409 REANALYZE_REQUIRED`（新增錯誤碼），早於 `HASH_MISMATCH` 檢查。
- **CLI `smartcut render`**：`project.reanalyze_needed` 為 `true` 時一律拒絕輸出（包含 `--yes`），且不改動專案檔。

**前端（`web/js/store.js`、`web/js/views/render.js`、`web/js/mock_api.js`）**

- `store.js` 載入或同步專案時以 `project.reanalyze_needed` 為準；`render.js` 在旗標為真時阻止確認並顯示更新後的提示文字；`mock_api.js` 同步後端行為。

**相容性**

- 舊專案檔可直接開啟，缺 `reanalyze_needed` 欄位視為 `false`（先前遺失的未重新分析提示無法補回）。
- 模型禁止未知欄位，存檔又一定寫出 `reanalyze_needed`，因此**用 3.2.0 存過的專案檔（即使是 `false`），舊版程式都打不開**：舊版 GUI 回 `422 INVALID_PROJECT`；舊版 CLI 對同一資料夾執行 `analyze` 時會把它當成別的專案，改名保留後另建新檔。做法與 2.4.0 新增 `LlmSettings` 欄位時相同，不遞增 `PROJECT_SCHEMA_VERSION`。

**`contracts/`**：`generate_schemas.py` 重新產生，`Project.json`、`ProjectOpened.json` 新增 `reanalyze_needed`，40 個 schema 的 `x-contract-version` 與 `index.json` 的 `contract_version` 改為 `3.2.0`。

## 3.1.0（2026-12-25，切換專案前自動存檔失敗保護與放棄未存修改選項）

新增請求欄位，沒有刪改既有欄位或端點，所以是 minor。

**`models.py`**

- `NewProjectRequest`、`OpenProjectRequest` 新增 `discard_unsaved: bool = False`。為 `true` 時，切換專案前跳過自動存檔（放棄目前專案未存的修改）。

**端點**（`docs/api.md` 第 1.2 節與第 2 節）

- **`POST /api/project/new`**、**`POST /api/project/open`**：目前專案有未存修改且 `discard_unsaved=false` 時，切換前會先存檔；存檔失敗（`OSError`、`ValueError`）回 `500 SAVE_FAILED`，原專案與未存修改保持不變。

**`web/js/api.js`**（`mock_api.js` 同步）、**`web/js/store.js`**

- `openProject(path, { discardUnsaved = false })` 支援傳入 `discardUnsaved`（為 `true` 時請求本文帶 `discard_unsaved: true`）。`newProject(request)` 直接透傳 `request.discard_unsaved`。

**`contracts/`**：`generate_schemas.py` 重新產生，`NewProjectRequest.json`、`OpenProjectRequest.json` 新增 `discard_unsaved`，40 個 schema 的 `x-contract-version` 與 `index.json` 的 `contract_version` 改為 `3.1.0`。

**補記：確認 hash 的涵蓋範圍**（沒有欄位或端點變更，不升版，不重產 schema）

- `compute_confirm_hash` 對使用者編輯過（`edited=true`）的節點多納入兩項：細項有無 `student_note`（只看有無，不看文字），以及主軸的 `unit_nos`（不看順序與重複）。
- 原因：這兩項會影響輸出，但原本不直接計入 hash。`student_note` 的有無不在 cutlist 的 hash 範圍內；`unit_nos` 在沒有靜音快取時不會重建 cutlist。兩種情況下，舊的確認都會繼續有效。
- 影響：編輯過細項或主軸的已確認專案，更新後要重新確認一次；沒有編輯過的專案 hash 不變。

## 3.0.0（2026-12-25，PR #12 空檔改用 effective 範圍）

語意改變（Gap 的計算依據、重新分析時的 decision 行為），依版本規則為 major。沒有刪改欄位名稱。

- **`cutlist.py` / `docs/contracts.md`**：Gap 的空白改以 `effective`（使用者手動調整優先，否則 `snapped`）扣除。
  手動縮短段落後露出的字幕，會依新範圍重新判斷，不再沿用舊的字幕邊界。
- **重設規則**：重新分析時，若空白範圍超出舊 Gap 範圍，舊 `decision` 重設為 `pending`，並記一筆 info Issue `GAP_RESET`（refs 為該 Gap id）。
  空白範圍未擴大時，舊決定照常保留。
- `Issue.code` 建議值新增 `GAP_RESET`。
- `CONTRACT_VERSION` 2.5.0 → 3.0.0；40 個 schema 僅版本號變動（`generate_schemas.py --check` 通過）。

## 2.5.0（2026-12-25，P1 修正：輸出安全與來源檢查）

新增錯誤碼與行為檢查，沒有刪改既有欄位或端點，所以是 minor。`models.py` 欄位沒有變更；schema 檔只有版本號改動。

**端點**（`docs/api.md` 第 5 節與第 6 節）

- **`POST /api/render`**：來源影片的內容或大小與專案記錄不同時，回 `409 INPUT_CHANGED`（新增）。檢查早於確認 hash，因此即使已確認也會被擋。重新分析會更新記錄並清除確認。
- 渲染時若輸出會覆寫任一輸入檔（影片、字幕、大綱、清單檔），該支輸出標為 `failed`，其餘照常輸出。
- 手動存檔寫入失敗回 `500 SAVE_FAILED`（既有錯誤碼，本版起涵蓋所有手動存檔路徑）。

**行為**

- 開啟專案時，單元與主軸 ID 必須是 `U`／`A` 加至少兩位數字（`project_io.py` 的 `_PATH_NODE_ID`）。解析器只產生這種格式，舊專案不受影響。
- 來源指紋以專案記錄的 `mtime_ns` 重算後比對，不因目前檔案 mtime 改變而誤判。
- LLM 匯入時，含孤立代理字元（無法 UTF-8 編碼的文字）的建議會被拒絕，回傳 `rejected` 並附繁體中文理由，`field` 為 `null`，不再回 400。

**`contracts/`**：`generate_schemas.py` 重新產生，40 個 schema 的 `x-contract-version` 與 `index.json` 的 `contract_version` 改為 `2.5.0`。

## 2.4.0（2026-12-24，T60b 訂閱版 CLI 一鍵分析）

新增欄位與端點，沒有刪改既有欄位，所以是 minor。

**`models.py`**

- `LlmSettings` 新增 `cli_enabled=false`、`cli_tool=null`、`cli_model=null`、`cli_effort=null`。舊專案檔可以直接開啟。
  這幾個欄位不影響確認 hash。注意：用 2.4.0 存過的專案檔，舊版程式打不開（模型禁止未知欄位）。
- `contracts/examples/project.example.json` 的 `settings.llm` 補上這四個預設值。

**端點**（`docs/api.md` 第 6 節）

- `GET /api/llm/tools`、`POST /api/llm/tools/rescan`：本機偵測到的 CLI（伺服器快取）。
- `GET /api/llm/cli/estimate`、`POST /api/llm/cli/run`：估算呼叫次數與字元數、以背景工作（kind=llm）執行。
  只接受工具名稱、模型、檔位，不接受執行檔路徑。`cli_enabled=false` 時 run 回 403 `LLM_DISABLED`。
- **行為改變**：`POST /api/analyze` 在 LLM 工作執行中回 409 `JOB_RUNNING`（原本會讓分析結果蓋掉剛加入的建議）。

**`web/js/api.js`**（`mock_api.js` 同步）：`llmTools()`、`llmRescanTools()`、`llmCliEstimate(task, choice)`、`llmCliRun(task, choice)`，
`choice = {tool, model, effort}`。

**`web/js/store.js`**：`startLlmCli(task, choice)`。`project.ui.llm_report` 多一個 `via`（用什麼跑的）。

## 2.3.0（2026-12-24，T40 合併，協調者審核）

新增一個端點、數個前端方法；`models.py` 沒有欄位變更。`isIncluded` 的行為改成和規劃器一致，
視為修正錯誤（不是改契約語意），所以是 minor。

**端點**

- **`POST /api/cutlist/batch`**：一次套用多筆剪輯清單修改（多選後按 K／D 原本逐列送 PATCH，大清單很慢）。
  Body `{"ops": EditOp[]}`（1–50000 筆，型別同 `cutlist.apply_edit`），回 `EditResponse`，`item` 是整份 `Cutlist`。
  任何一筆失敗就全部不套用：找不到 ID 是 404，內容不合法是 400／422，分析中是 409 `JOB_RUNNING`。

**`web/js/api.js`**（`mock_api.js` 同步）

- 新增 `getOpenProject()` → `{path, project}`（讀 `X-Project-Path`）、`putProjectUi(ui)`、`batchCutlist(ops)`。

**`web/js/store.js`**

- 新增 `applyEdits(ops)`、`updateUi(mutate)`、`saveUiNow()`（關閉頁面時用）；`flush()` 也會送出還沒存的介面狀態。
- 新增 helper `isSegmentIncluded`、`isNodeChecked`、`isAxisBlocked`。
- **改語意**：`isIncluded(project, product, nodeId)` 現在考慮主軸勾選，和規劃器一致。只要勾選表本身的值時改用 `isNodeChecked`。
- `patchHighlight` 會同時更新 `highlights.order`（規則同伺服器：新勾選的排最後，取消的移除），畫面不必再另外送 order。
- `projectPath` 啟動時就有值；換專案時清掉上一個專案已結束的工作與警告。

**`project.ui` 的鍵**（自由格式，不影響確認 hash）：`last_tab`、`active_product`、`outline_view`、
`timeline {zoom_pps, scroll_ms, playhead_ms, snap}`、`llm_report`。說明見 `docs/frontend.md` §4.4。

## 2.2.1（2026-12-24，T23 合併，協調者審核）

只改說明，沒有欄位變更，所以是 patch。

- **copy 長度判準**（T23 請求）：`docs/contracts.md` §4.5 改成「和各段實測長度總和比 ±2000」。
  `duration_error_ms` 仍填「實際 − expected」，只供參考；實測 copy 每段固定多出約 0.16 秒（30fps）／0.45 秒（10fps）。
- **render 新增公開 helper `benchmark_speed(src, encoder, cache)`**；`RenderContext.extra` 可選 key：`keyframes_ms`、`frame_times_us`、`cache`、`source`。

## 2.2.0（2026-12-24，Wave 2 合併，協調者審核）

新增欄位、端點與說明，沒有刪改既有欄位，所以是 minor。

- **`RenderSpec.removal_count`、`copy_ineffective_count`**（T37 請求）：規劃要刪的區間數，以及 copy 模式因關鍵影格沒有生效的數量。
  輸出畫面改用這兩個欄位，不再解析警告文字（原本前端比對「無法生效」，規劃器寫的是「未生效」，一直對不上）。
- **`EnvReport.can_reveal`**（T24、T37）：只有 macOS 為 true。
- **`build_highlight_candidates(..., snap=None)`**（T22 請求）：傳入專案的 `settings.snap`，使用者改過的前後緩衝也套用到精華。
- **精華預設勾選**（協調者決定，依需求 5.5「從各單元挑核心段落」）：先從各單元各勾一段最高分的（第一輪總長不超過目標），再依分數補足。
  合成課程 7 分鐘目標時涵蓋的單元從 7 個增加到至少 8 個。
- **`audio_scan.load_silence(cache, params)`**：公開只讀快取的靜音區間（T24 請求）。
- **`docs/api.md`**（T24 請求）：`GET /api/project` 的 `X-Project-Path` header、`PUT /api/project/ui`、`can_reveal`、
  `/api/reveal` 的路徑限制、新的錯誤碼；`PUT /api/highlights/order` 與 `POST /api/highlights/regenerate` 更正為回 `EditResponse`。
- **`Issue.code` 新增**（T20，code 是自由字串，這裡只是記錄）：`OVERLAP_CONTAINED`、`OVERLAP_UNRESOLVED`（待確認）、
  `OVERLAP_LOCKED`、`GAP_NO_CUES`、`GAP_DROPPED`、`LOCKED_OUTLINE_CHANGED`；`ORPHAN` 為 warn（不是待確認）。
- **學生版可能改用重新編碼**（T21）：copy 切點會把剪掉的內容帶回來時，該支 `RenderSpec.encode` 會是 `reencode`，和 `outputs.products` 的設定不同，並附警告。
- **伺服器每次 `apply_edit` 後呼叫 `cutlist.refresh_with_cues`**（T20），更新 `MID_CUE_MANUAL`、`cue_ids` 與刪除原文。
- **尚未處理，交給 Wave 3**：前端讀 `X-Project-Path` 與呼叫 `PUT /api/project/ui`（T40）；`PipelineFacade.peaks` 沒有進度與取消（T30）；
  預覽代理檔的 540p 轉檔（PLAN 3.12）；多個實例共用 cookie 名稱；`refresh_with_cues` 不更新 `NO_CUES` 旗標。

## 2.1.0（2026-12-24，Wave 1 合併，協調者審核）

新增欄位與說明，沒有刪改既有欄位，所以是 minor。

- **`ImportReport.undetermined`**（T15 請求）：「未判斷」的項目（模型拒答、輸出被截斷、格式不符、單一單元連線失敗）
  另外列在這裡，不再混在 `rejected`。`rejected` 只放資料錯誤。GUI 要分開顯示。
- **`compute_confirm_hash` 納入輸入檔內容**（T17 提出、協調者決定）：影片大小、SRT 與大綱的 sha1。
  確認後換掉輸入檔就要重新確認；路徑與 mtime 不納入，搬家或複製資料夾不會讓確認失效。
- **檔案指紋只有一個定義**：`project_io` 改用 `cache.fingerprint`（T12），兩邊原本的公式有細微差異。
- **`MeasuredPiece` 填法**（T11、T13 提出）寫進 docstring：`out_offset_ms = O_i + Δ_i`、`out_dur_ms = D_i − Δ_i`，O_i 用實測長度加總。
  一個 Piece 橫跨多個單元時，**由渲染器（T23）把 MeasuredPiece 依段落邊界細分**，不在 Piece 加欄位。
- **`docs/contracts.md` 4.4**：typo 建議的 payload 是 `{suggestion, char_start, char_end, original, reason}`。
- **`pyproject.toml`**：`[llm]` 的 anthropic 下限改為 `>=0.108`（舊版不支援 `output_config`、`fallbacks`）。
- **前端共用契約第一版**（T16）：`smartcut/web/js/store.js`、`api.js`，說明在 `docs/frontend.md`。
  事件除了 PLAN 列的 6 個，另有 `estimates:changed`、`save:changed`、`player:command`。
- **已知缺口，Wave 2 處理**：`GET /api/project` 沒有回傳專案檔路徑（重新整理後前端拿不到）；沒有端點儲存 `project.ui`（T24、T31）。

## 2.0.0（2026-12-24，Wave 0 合併，使用者決定）

使用者決定**不把字軌封裝進 mp4**。字幕一律輸出外掛檔（`….標題.srt`、`….逐字.srt`，可選 `.ass`），輸出影片只含影音。刪除欄位，所以是 major。

- 刪除 `Outputs.embed_mov_text`、`Outputs.container`（影片一律 mp4）、`Outputs.subtitle_default_track`。
- 刪除 `SubtitleSpec.embed`。
- Q8、Q14 取消；T02 的 (c) 取消；T23 不做 mov_text 封裝，ffmpeg 只 map 影像與聲音。
- 影響任務：T23（渲染器）、T25（匯出）、T36（字幕設定畫面）、T37（輸出畫面）、T41、T50。

## 1.0.0（2026-12-24，T00，Wave 0 凍結）

初版。依 PLAN v0.2 第 2 節建立全部型別；使用者已確認 FastAPI＋本機網頁，以及 Q1–Q14 全部照預設（見 `docs/contracts.md` 第 5 節）。

### PLAN 第 2 節沒寫清楚或互相矛盾之處，T00 的決定

1. **套件位置**：PLAN 1.3 畫的是 `smartcut/pyproject.toml` 加 `smartcut/smartcut/…`。本 repo 根目錄就是專案根目錄，
   所以是 `pyproject.toml`、`smartcut/core/…`、`contracts/`、`tests/` 都在 repo 根目錄。
2. **時間戳記用字串**：`*_at`、`Project.id` 用 `str`（ISO 8601／uuid4），不用 `datetime`／`UUID`，確保 round-trip 逐字相同。
3. **嚴格模型**：所有模型 `extra="forbid"`、`validate_assignment=True`，並以別名序列化（需要 pydantic ≥ 2.11）。
4. **Span／TimeRange 驗證**：非負、`end_ms >= start_ms`。起點大於終點的大綱原文不建 TimeRange，只記 `RANGE_INVERTED`。
5. **`OverlapInfo.with`**：`with` 是 Python 保留字，欄位名為 `with_`，JSON 一律是 `with`。`assigned` 定義為「重疊區的句子判給誰」（`self`＝本段）；
   `original` 是裁切前的重疊區；`Segment.snapped` 是重疊分配**之後**的結果。
6. **只有緩衝相碰的重疊**（重疊區內沒有字幕）直接取中點，不加 `OVERLAP_TRIMMED`、不記 `overlap`。有字幕的重疊（包括細項邊界切在句子中間造成的）都照 PLAN 3.5 處理並加旗標；
   大綱本身的重疊另外記 Issue `OVERLAP_ASSIGNED`。
7. **Gap 以 `snapped` 計算**：使用者事後調整 `user` 不會產生新的 Gap。各 decision 對章節短片與精簡版的影響見 contracts.md 4.3（`standalone` = 精簡版保留、不併入任何章節短片）。
8. **`axis_mismatch` 的定義**：主軸範圍有一部分超出其對應單元範圍的聯集（主軸只涵蓋單元的一部分是正常的，需求本身的例子就是如此）。
9. **Selections**：不在表內的節點視為 true（預設全選）。
10. **`Piece.labels.unit_id` 可為 null**：精簡版的空檔片段不屬於任何單元。
11. **`assert_no_mid_cue` 不丟例外**：沿用 PLAN 的名稱，但回傳違規切點清單。`neighbor_boundary` 沒有邊界時回傳 None。
12. **LLM task 名稱**：CLI／bundle 用複數（`typos`、`highlights`，`LlmTask`），Suggestion 用單數（`typo`、`highlight`，`SuggestionTask`），兩者照 PLAN 保留，對應表在 `llm/schema.py: TASK_TO_SUGGESTION`。
13. **`import_result` 不修改 project**：回傳的 `ImportReport.accepted` 由呼叫端加入 `project.suggestions`。
14. **`build_chapters` 只收 `MeasuredPiece`**：原始影片版用恆等映射（`out_offset_ms = src_start_ms`），不另外接受 Span。
15. **`estimate_lengths` 回傳 `LengthEstimates`**（`{product: {count, total_ms}}`），不是單純的毫秒數，因為 GUI 要顯示「10 支 共 1:58:20」。
16. **`env_report` 回傳 `EnvReport` 模型**（PLAN 寫 dict）。
17. **`build_cutlist` 增加關鍵字參數 `glossary`**（比對需要詞庫；None 時讀預設）。
18. **`retime_cues` 的 `overrides` 是 `TypoCandidate` 清單**，另提供 `apply_typo_fixes()`；輸出 cue 另外不超過該段實測長度。

### PLAN 第 2 節以外新增的欄位與型別

| 位置 | 新增 | 原因 |
|---|---|---|
| `Flag` | `ORPHAN` | T20「被刪除的節點標為孤兒」需要旗標 |
| `HeuristicsSettings` | `restart_max_gap_ms=3000` | PLAN 4.2 的「間隔不到 3 秒」改成可設定 |
| `EncodeSettings` | `x264_preset="veryfast"`、`copy_ineffective_warn_ratio=0.10` | 需求 7.3 的退回參數；Q5 的 10% 門檻 |
| `Settings` | `llm: LlmSettings{api_enabled=false, model="claude-opus-5-6", effort="medium"}` | Q7、PLAN 4.4 |
| `StudentSettings` | `variant_subdir="學生版"` | Q6 |
| `Outputs` | `container="mp4"`、`subtitle_default_track=false`、`srt_bom=false`、`srt_crlf=true`、`use_subdirs=true` | Q8、Q14、PLAN 3.10（BOM 可設定）、Q9 |
| `MediaInfo` | `audio_channels`、`format_name`；`acodec`、`audio_rate`、`bitrate`、`gop_*` 可為 null | 沒有音軌、mkv／mov 判斷 |
| `VideoInput` 等 | `rel_path`、`size`、`sha1`、`fingerprint`、`encoding` 可為 null | 建立專案時尚未計算 |
| `MeasuredPiece` | `labels` | 標題字軌與章節需要知道每段屬於哪個節點 |
| `RenderSpec` | `student: bool` | 不必解析 key 就能分辨學生版 |
| `RenderResult` | `encoder`、`finished_at` | 報告與 GUI 顯示 |
| `FileKind` | enum（video、title_srt、speech_srt、ass、chapters、report、cutlist_json、cutlist_csv） | PLAN 只寫 `kind` |
| `Job` | `result` | 完成後的摘要（ImportReport、RenderResult 清單） |
| `Project` | `ui: dict` | 純介面狀態，不計入確認 hash（T17 驗收提到） |
| 新型別 | `ProjectWarning`、`RecentEntry`、`EnvReport`、`BinaryInfo`、`ProductEstimate`／`LengthEstimates`、`LlmTask`、`ImportReport`、`RejectedItem`、`DiffReport`、`FieldChange` | 模組介面與 API 回應需要固定格式 |
| 新型別（API） | `OutlineNodePatch`、`SegmentPatch`、`GapPatch`、`RemovalPatch`、`RemovalCreate`、`HighlightPatch`、`TypoPatch`、`EditOp`（`SegmentEditOp`／`GapEditOp`／`RemovalEditOp`／`RemovalAddOp`）、`NewProjectRequest`、`OpenProjectRequest`、`ProjectOpened`、`SavedResponse`、`PickRequest`、`PathResponse`、`AnalyzeRequest`、`RenderRequest`、`ConfirmRequest`、`OrderRequest`、`ReviewStatus`、`PendingCounts`、`EditResponse` | docs/api.md 的請求與回應本文 |
| `core/progress.py` | `CancelToken`、`Cancelled`、`Progress`、`ProgressCallback`、`scaled()`（已實作；`runner` 再匯出 `CancelToken`） | 所有長時間函式共用，不能等 T12 |

### PLAN 2.8 以外新增的端點

`GET /api/estimates`、`GET /api/review`、`PUT /api/student`、`POST /api/highlights/regenerate`、`GET /api/jobs`、
`GET /api/llm/estimate`；`/api/cues?fixed=`、`/api/import/cutlist.csv?dry_run=` 參數；`/api/peaks` 未就緒時回 202＋Job。
原因：確認流程需要先取得目前 hash；學生版設定是 Project 的頂層欄位；精華畫面要「重新產生候選」；路徑 C 送出前要顯示字元數。
