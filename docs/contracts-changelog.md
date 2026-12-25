# 資料契約變更紀錄

> 共用契約：`smartcut/core/models.py`、`docs/api.md`、`web/js/store.js`、`web/js/api.js`。
> 每次變更新增一節（最新的在最上面），寫明變更內容、原因、影響的任務。由協調者（Opus）審核並遞增 `CONTRACT_VERSION`。
> 版本規則：新增欄位或端點＝minor；改名、刪除、改語意＝major；只改說明＝patch。
> 舊版節只留摘要，完整內容：`git show fa8fc58:docs/contracts-changelog.md`。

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

`PROJECT_SCHEMA_VERSION` 維持 1。精華 `MeasuredPiece.labels` 帶 `axis_id`；`highlights` 的 LLM 輸入依單元、細項與主軸勾選過濾（缺剪輯清單回 400）；LLM 匯入依實際送出範圍驗證；接受建議時對象已由使用者決定、不可更改、時間不重疊或已拒絕回 `409 CONFLICT`。

## 3.3.0（2026-12-25，審查問題修復：大綱對應、學生版、編輯與輸出／存檔保護）

`PROJECT_SCHEMA_VERSION` 維持 1。新增 `GET /api/project/status`、選用 header `X-Project-Id`（`409 PROJECT_MISMATCH`）、Issue code `OUTLINE_IDS_MOVED`／`OUTLINE_MATCH_UNSURE`／`OUTLINE_NODE_LOST`／`MATCH_RESET`。重新分析時勾選與決定跟著內容換 ID；學生版重疊區一律剪掉並可改用重新編碼；改段落 `user` 立即重算空檔；驗證失敗的輸出改名；專案檔被外部修改時不覆寫。

## 3.2.0（2026-12-25，需要重新分析的狀態存進專案檔）

`Project.reanalyze_needed`（預設 false，不計入確認 hash）、錯誤碼 `409 REANALYZE_REQUIRED`；為真時作廢舊確認、CLI `render` 含 `--yes` 一律拒絕，只有分析成功才清除。用 3.2.0 起存過的專案檔，舊版程式打不開。

## 3.1.0（2026-12-25，切換專案前自動存檔失敗保護）

`NewProjectRequest`／`OpenProjectRequest` 新增 `discard_unsaved`；自動存檔失敗回 `500 SAVE_FAILED` 且不切換。補記（不升版）：確認 hash 對 `edited=true` 節點納入有無 `student_note` 與主軸 `unit_nos`。

## 3.0.0（2026-12-25，空檔改用 effective 範圍）

語意改變：Gap 以 `user ?? snapped` 扣除；重新分析時空白超出舊範圍就把 decision 重設 `pending` 並記 `GAP_RESET`。

## 2.5.0（2026-12-25，P1 修正：輸出安全與來源檢查）

`409 INPUT_CHANGED`（來源影片換過，早於確認 hash 檢查）；輸出不得覆寫任一輸入檔；手動存檔失敗回 `500 SAVE_FAILED`；開啟專案時檢查單元／主軸 ID 格式；孤立代理字元的 LLM 建議拒絕。

## 2.4.0（2026-12-24，訂閱版 CLI 一鍵分析）

`LlmSettings` 新增 `cli_enabled`、`cli_tool`、`cli_model`、`cli_effort`；新增 `/api/llm/tools`、`/api/llm/tools/rescan`、`/api/llm/cli/estimate`、`/api/llm/cli/run`；LLM 工作中 `POST /api/analyze` 回 409。

## 2.3.0（2026-12-24）

`POST /api/cutlist/batch`；`api.js` 的 `getOpenProject`、`putProjectUi`、`batchCutlist`；`store.isIncluded` 改為考慮主軸（只看勾選表用 `isNodeChecked`）。

## 2.2.1（2026-12-24）

只改說明：copy 長度判準改為和各段實測長度總和比 ±2000ms。

## 2.2.0（2026-12-24）

`RenderSpec.removal_count`、`copy_ineffective_count`、`EnvReport.can_reveal`、`PUT /api/project/ui`、`X-Project-Path`；精華預設各單元先各勾一段最高分；學生版 copy 可能改用重新編碼。

## 2.1.0（2026-12-24）

`ImportReport.undetermined`；確認 hash 納入輸入檔內容（不含路徑與 mtime）；`MeasuredPiece` 跨單元由渲染器細分；前端 `store.js`／`api.js` 第一版。

## 2.0.0（2026-12-24，使用者決定不封裝字軌）

刪除 `Outputs.embed_mov_text`、`container`、`subtitle_default_track`、`SubtitleSpec.embed`。

## 1.0.0（2026-12-24，凍結）

初版。當時的決定與新增型別：`git show fa8fc58:docs/contracts-changelog.md`；現行語意見 `contracts.md`。
