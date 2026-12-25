# 審查問題修復計畫（前 5 項）

基準：`main` 的 `23a4f40`。行號以這個 commit 為準，前面的批次會讓行號位移，請用函式名稱定位。

## 0. 給實作者的說明

- 先讀 `docs/HANDOFF.md`（第 2 節的決定不可推翻）和本文件，不需要其他背景。
- 分 5 批，**依序執行，不可平行**：多個批次會改同一個檔案（`pipeline.py`、`plan.py`、`cutlist.py`、`cli.py`、`edits.py`）。每批一個 commit，全部測試通過才進下一批。
- 只做本文件列的事。不加依賴、不加抽象層、不順手重構。
- **批次 1–4 有做過原型**：每批的 patch 含程式與測試，在 `/private/tmp/claude-501/s/714275624665/scratchpad/opus/patches/batch1.patch`…`batch4.patch`，可依序 `git apply`。patch 是暫存檔，不在時照本文件重寫即可。套用後仍要自己讀過 diff、跑驗收，並補上 patch **沒有**的部分（標「patch 未含」）。
- **批次 5（前端）沒有原型**，要自己寫。

使用者已決定：

| 項目 | 決定 |
|---|---|
| 範圍 | 前 5 項全修：A、M5、#02、#01、D、#04、M1、M2、M3、#05、#06、#08、#09、#10、M8、B、#15、#16、#17、M7 |
| D 重疊 | 有學生版編註的細項和相鄰段落重疊時，重疊區在**學生版一律剪掉**。一般版的分配規則不變 |
| M1 大綱 docx 被改 | 只保留並顯示警告，註明「仍使用舊版大綱」。**不禁止輸出**，也不讓確認失效 |

不在範圍：M4、M6、#03、#07、#11–#14、#18–#21、C。（#18「存檔失敗看不到」會因 B 需要的狀態端點一併解決。）

每批的共同驗收（repo 根目錄）：

```
.venv/bin/python -m pytest -q tests/unit tests/integration
```

## 批次 1：大綱對應與學生版（A、M5、M2、#02、#01、D）

檔案：`core/pipeline.py`、`core/outline_parser.py`、`core/cutlist.py`、`core/plan.py`、`server/edits.py`、`server/routes_jobs.py`

### 1.1 A：docx 編號位移後，決定套到別的細項

**問題**：細項 ID 是單元內編號（`U05-03`）。docx 前面插入一項後重新分析，勾選、學生版逐一決定、鎖定段落都照舊 ID 沿用，套到別的內容，而且沒有警告。

**改法**：`pipeline.analyze`（`:277`）在 `_merge_outline`（`:309`）**之前**，把舊專案裡的節點 ID 換成新大綱的 ID。後面照 ID 沿用的程式都不用改。

1. `outline_parser._strip_enum`（`:127`）改名為 `strip_enum`，給 pipeline 用。
2. 新增 `_match_nodes(old, new) -> (ids, unsure)`：依序用下列條件配對，每一步只接受**兩邊都唯一**的，配到的就移除：
   1. ID 與 `raw` 都相同
   2. `strip_enum(raw)` 相同（GUI 改過標題的節點，`raw` 仍是 docx 原文）
   3. `one_line(title)` 相同
   4. 時間範圍完全相同
   5. ID 相同，記入 `unsure`
3. 新增 `_remap_outline_ids(project, new) -> [(code, message, refs)]`，原地修改 `analyze` 裡的複本：
   - 先配主軸和單元，再在配對到的單元內配細項。
   - 配不到的舊節點改用 91 起的編號（`U05-91`），新節點才不會撿到它的決定。它的段落會照原規則變成 `ORPHAN`。
   - 要換 ID 的地方：`outline` 節點的 `id`／`no`、`Axis.unit_nos`、`selections` 四張表、`student.per_item`、`outputs.filename_overrides`（key 的第二段）、`cutlist.segments` 的 `unit_id`／`item_id`／`axis_ids`、`highlights.candidates` 的 `unit_id`／`item_id`、`task=highlight` 的 `suggestions.target_id`。
   - 有任何 ID 改變時清空 `last_render`（舊 key 與章節標籤都不再對應）。
   - `unsure` 的細項若 `per_item` 是 `keep`，刪掉該筆，讓學生版重新提醒。
4. 結果用 `_add_issue`（WARN）寫進剪輯清單，新 code：`OUTLINE_IDS_MOVED`、`OUTLINE_MATCH_UNSURE`、`OUTLINE_NODE_LOST`。不用 PENDING，因為使用者沒有辦法消掉它。
5. `routes_jobs._analyze_job`（`:58`）會把 `last_render` 寫回舊值，要改成：

```python
"last_render": [] if snapshot.last_render and not result.last_render else current.last_render,
```

**測試**：`tests/integration/test_pipeline.py::test_reanalyze_follows_items_when_docx_numbers_shift`。在第一單元前面插入細項並刪掉第二單元，確認 `per_item`、`selections`、`filename_overrides`、鎖定段落都跟著內容走，且有 `OUTLINE_IDS_MOVED`、`OUTLINE_NODE_LOST`。docx 沒改時再分析一次，三種 code 都不出現。

### 1.2 M5：時間改了，仍沿用舊的內容比對結果

- `cutlist._build_segments`（`:633`）：只有舊段落的 `outline` 起訖和新的相同，才沿用非 HEURISTIC 的 `match`。否則重新 `judge_match`，並記 INFO issue `MATCH_RESET`（refs＝段落 ID）。
- `edits.patch_outline_node`（`:169` 重建 cutlist 之後）：`project.highlights.candidates` 不是空的就 `project.highlights = merge_highlights(project, cues)`。

**測試**：`test_cutlist.py::test_judged_match_is_reset_when_outline_time_changes`。

### 1.3 M2：說明句含「對照表」就截斷大綱

- `outline_parser._is_tail_heading`（`:428`）：有標題樣式時維持現狀。沒有標題樣式時，只認「不是編號細項」而且「以關鍵字**開頭**」的段落。
- `_process`（`:530`）在 tail 階段、不是原稿複查時，遇到「有編號而且有時間」的行就 `st.warn`。沿用 `ParseWarningCode.LONE_TIME_TOKEN`，**不新增 enum 值**（新增會改 schema，而且舊版打不開）。

**測試**：`test_outline_parser.py::test_plain_sentence_with_tail_keyword_does_not_end_the_outline`。

### 1.4 #02、D：學生版沒剪到

`plan.py` 的 `_Planner.student_cut`（`:350`），對每個要剪的細項段落：

- `seg.user is None` 時，另外剪掉 `seg.overlap[].original`（D）。使用者手動調過範圍時，照使用者的範圍。
- `seg.locked` 而且大綱時間已和 `seg.outline` 不同時，另外剪掉 `self.snapped(新時間)`。

新增 `self.cut_notes: list[(unit_id, 說明)]`，涵蓋三種情況：

| 情況 | 說明文字要點 |
|---|---|
| 要剪但沒有段落也沒有時間 | 「學生版沒有剪掉…：大綱沒有時間」 |
| 有編註，但逐一決定裡沒有這一項 | 「學生版保留了…：還沒決定」 |
| 被剪掉但沒有編註 | 「…請核對是否選錯」 |

`plan_outputs` 的 `emit`（`:603`）把它們放在學生版 `spec.warnings` 最前面，單元短片只放自己單元的。輸出頁和 CLI 已經會顯示 `spec.warnings`，不擋輸出。

### 1.5 #01：學生版 copy 片尾多帶幾格

`plan._pieces`（`:501-506`）判斷是否碰到 `planner.cut` 時，把每段終點加上 `_copy_tail_ms(project)` 再取交集。長度是 `max(300, 4 格)` 毫秒。碰到就改用重新編碼（現有的退回機制）。

**測試**（`test_plan.py`）：

- 新增 `test_student_warns_when_annotated_item_cannot_be_cut`、`test_student_per_item_warns_about_undecided_and_unannotated`、`test_student_cut_takes_whole_overlap`、`test_student_cut_adds_new_time_of_locked_segment`。
- 修改 `test_student_copy_falls_back_to_reencode_when_keyframe_would_leak`（`:464`）：切點剛好在關鍵影格時，預期由 COPY 改成 REENCODE。這是刻意的行為改變。

## 批次 2：手動剪輯與字幕（#05、#06、#08、#09、#10、M8 後端）

檔案：`core/cutlist.py`、`core/csvio.py`、`core/disfluency.py`、`core/render.py`、`core/plan.py`、`server/edits.py`、`server/routes_edit.py`、`server/routes_io.py`、`cli.py`

| 編號 | 位置 | 改法 |
|---|---|---|
| #05 | `cutlist.py` 新增 `rebuild_gaps(cutlist, outline, cues, media, settings)` | 直接呼叫既有的 `_build_gaps(segments, …, prev=自己)`，沿用舊決定與 `GAP_RESET` 規則。移除舊的 `GAP_PENDING`、`GAP_NO_CUES` issue 再重建，既有 `GAP_PENDING` 沿用原 issue ID |
| #05 | `edits.py` 新增同名薄包裝；`routes_edit.patch_segment`（`:101`）、`edits.apply_edits`（`:250`）、`routes_io._import_csv`（`:80`）、`cli._cmd_import_csv`（`:378`） | **只在段落 `user` 有改時**重算（CSV 匯入一律重算）。不要放進 `refresh_cues`，否則改刪除候選也會重算 |
| #09 | `cutlist._edit_removal`（`:1033`） | 範圍真的改變時設 `source=USER`，`decision` 不動。`_merge_removals` 本來就會保留 USER |
| #09 | `cutlist._merge_removals.find_old`（`:550`） | 「取交集最大者」也適用於 `source=USER` 的舊候選，否則自動偵測的原範圍會再出現一筆 |
| #08 | `disfluency.detect_restarts`（`:135`） | 迴圈開頭改成 `if i in found or i + 1 in found: continue` |
| #08 | `cutlist._heuristic_removals`（`:504`） | 句子組擴大後，若把「重講的那一句」也包進來，就放棄這筆候選。判斷用新的 `disfluency.same_sentence(a, b)`（前綴，或相似度 ≥ 0.6） |
| #06 | `render._mappings`（`:890`） | `span_us = max(0, cut.m.duration_us - cut.m.v_start_us)`，只扣**該段自己**的起始偏移。`base_us` 不變。patch 未含：同步更新 `docs/spike-ffmpeg.md` 10.4「有效範圍」那一行 |
| #10 | `csvio.import_csv`（`:296`） | 時間有改而且 `end == start` 也拒絕。沒改到的既有零長度段落不拒絕 |
| #10 | `csvio.import_csv`（`:335-364`） | 改呼叫 `cutlist._edit_segment`／`_edit_gap`／`_edit_removal`，不再直接寫欄位。這三個函式原地修改，不會每列複製整份清單 |
| M8 | `plan._Planner.highlights`（`:319`） | 手動切點落在句子中間時，加一則 note：「精華片段 H003 的切點落在句子中間」 |

**測試**：

- `test_cutlist.py`：`test_rebuild_gaps_follows_manual_segment_range`、`test_edited_removal_range_survives_reanalysis`、`test_retake_touching_the_first_take_is_not_removed_with_it`
- `test_disfluency.py::test_similar_pair_keeps_one_sentence`
- `test_csvio.py::test_import_rejects_empty_range_and_clears_gap_issue`
- `test_plan.py::test_highlight_cut_inside_sentence_is_reported`
- `test_render.py::test_reencode_mapping_keeps_the_end_of_each_piece`
- 修改 `test_server_edit.py::test_batch_edit_equals_single_edits`：比較時忽略 issue 的 ID 與順序（逐筆送出時中途也會重算），內容仍要相同。

**已知取捨**：字幕首尾相接時，相鄰重講句不再自動列為候選（以前會建議兩句一起刪），使用者可手動新增刪除。

## 批次 3：換字幕、輸出保護（#04、#16、#17、M7）

檔案：`core/pipeline.py`、`core/render.py`、`core/reports.py`、`cli.py`、`README.md`

| 編號 | 位置 | 改法 |
|---|---|---|
| #04 | `pipeline.load_cues`（`:223`） | 字幕 sha1 和記錄不同、而且已有 `cutlist` 時，原地設 `reanalyze_needed=True`、`review=ReviewState()` |
| #04 | `pipeline.render_all`（`:655`） | 讀完字幕後，`reanalyze_needed` 為真就丟 `ConfirmRequired`（文字寫明要重新分析） |
| #04 | `cli._cmd_render`（`:303-305`） | `_cues_of()` 移到旗標檢查**之前**。`--yes` 不能略過，也不寫回專案檔 |
| #16 | `pipeline` 新增 `_lock_output(folder) -> int \| None`；`render_all`（`:675`、`:707`） | 對輸出資料夾本身做 `fcntl.flock(LOCK_EX \| LOCK_NB)`，不產生鎖檔，程式當掉會自動釋放。被占用時丟 `ValueError`。沒有 `fcntl` 或檔案系統不支援時不擋。有鎖之後 `.work` 不必改成每次獨立目錄 |
| #17 | `render._Job.run`（`:1029-1051`） | 驗證失敗，或輸出途中來源影片被改時，影片與字幕都改名為 `<檔名>（驗證未通過）.*`，不覆寫正式檔。`RenderResult.files` 指向新檔名 |
| #17 | `render._check_source_after`（`:1113`） | 把「來源是否改過」抽成 `_source_changed(ctx)`，和 `run()` 共用。原本的檢查保留 |
| M7 | `pipeline._write_summaries`（`:780`）、`reports._condensed`（`:149`） | 都加上 `r.status == RenderStatus.DONE` |
| #17 | `README.md:319`（patch 未含） | 改成：同一次輸出的檔名重複才會加 `_2`；重新輸出會覆寫同名檔案；驗證沒通過的檔案另存為「（驗證未通過）」 |

**測試**（`test_pipeline.py`）：`test_cli_render_refuses_after_srt_swap`（連跑兩次都要擋）、`test_render_all_refuses_when_folder_is_being_rendered`、`test_failed_output_keeps_previous_file_and_chapters`。

**不做**：輸出資料夾裡「其他來源的同名檔」自動編號。預設每支影片有自己的輸出資料夾，撞名少見。

## 批次 4：存檔保護與契約（B、#15、M1 後端）

檔案：`core/project_io.py`、`server/state.py`、`server/common.py`、`server/app.py`、`server/routes_project.py`、`server/routes_jobs.py`、`cli.py`、`core/models.py`（只改版本號）、`contracts/`、`docs/`

### 4.1 B：GUI 與 CLI 互相覆寫

- `project_io` 新增 `file_stamp(path) -> (mtime_ns, size) | None`。
- `ServerState`：`open()` 與每次存檔後記下 `_stamp`。`save_now()`（`:157`）和 `_autosave()`（`:173`）共用新的 `_write()`：
  - 磁碟上的 stamp 和記錄不同時**不覆寫**。GUI 這邊的版本另存成 `project.smartcut.未存的修改.json`，再丟 `OSError`。
  - 任何失敗都把訊息存進 `_save_error`，成功時清掉。
  - 既有呼叫端都已攔 `OSError`，`SAVE_FAILED` 與 `discard_unsaved` 流程不用改。
- CLI：
  - `_cmd_render`（`:325`）：輸出完重新讀取專案檔，只更新 `last_render`。
  - `_store_suggestions`（`:389`）：加到重新讀取的專案檔上，`SG` 編號接在現有最大值後面。
  - `_cmd_analyze`（`:250`）：分析期間專案檔被改過時，也走既有的「改名保留」。

### 4.2 M1：大綱被改的警告

- `ServerState.open()` 多收 `warnings` 並保存，`open_project_file`（`routes_project.py:100`）傳入。這樣 `serve(project_path=…)` 開啟時的警告就不會遺失。
- 分析成功後（`routes_jobs._analyze_job`）移除 `INPUT_CHANGED` 類警告。
- `project_io.outline_warning(project)`：每次即時比對 docx 的 sha1。
- `_changed_warning`（`:203`）的大綱文字改為「大綱檔內容已變更，目前的剪輯清單與輸出仍使用上次分析時的舊版大綱；要套用新內容請重新分析」。CLI 會自動顯示同一句。
- 新端點 `GET /api/project/status`，回傳一般 dict（不新增模型）：

```json
{"dirty": false, "save_error": null, "changed_on_disk": false, "warnings": []}
```

### 4.3 #15：另一個分頁換了專案

- `server/common.py` 新增依賴 `check_project_id`：請求帶 `X-Project-Id`、而且和目前專案的 `id` 不同時，回 `409 PROJECT_MISMATCH`。沒帶 header 的呼叫端照舊。
- `app.py:78` 的 `include_router` 全部掛上這個依賴。

### 4.4 契約（patch 未含）

**這是唯一需要改契約的批次**，涵蓋批次 1–5 的全部變動。沒有新增或刪改任何模型欄位，`PROJECT_SCHEMA_VERSION` 維持 1，和 3.2.0 的專案檔互通。

1. `models.py:24`：`CONTRACT_VERSION = "3.3.0"`
2. 執行 `.venv/bin/python contracts/generate_schemas.py`。預期 diff 只有版本號；出現其他差異就是改錯了。
3. `docs/contracts-changelog.md` 最上面新增 `## 3.3.0` 一節，寫入下列內容，並同步 `docs/api.md` 與 `docs/contracts.md`：

| 類別 | 內容 |
|---|---|
| 新端點 | `GET /api/project/status` |
| 新 header、錯誤碼 | `X-Project-Id`（選用）、`409 PROJECT_MISMATCH` |
| 新 Issue code | `OUTLINE_IDS_MOVED`、`OUTLINE_MATCH_UNSURE`、`OUTLINE_NODE_LOST`、`MATCH_RESET` |
| 語意：重新分析 | 節點 ID 位移時，勾選、學生版決定、段落與檔名設定跟著內容換 ID，並清空 `last_render` |
| 語意：學生版 | 重疊區一律剪掉；剪不到或未決定時加 `warnings`；片尾貼近剪除區時改用重新編碼 |
| 語意：編輯 | 改段落 `user` 會立即重算空檔（`GAP_RESET` 規則不變）；改刪除候選範圍後 `source=user`；CSV 拒絕零長度範圍 |
| 語意：輸出 | 驗證失敗的檔案改名為「（驗證未通過）」；字幕換過時 `render_all` 與 CLI 拒絕輸出；同一輸出資料夾同時只能有一個輸出 |
| 語意：存檔 | 專案檔被外部改過時不覆寫，另存 `project.smartcut.未存的修改.json` |

**測試**：

- `test_server_project.py`：`test_external_change_is_not_overwritten`、`test_status_reports_changed_outline`、`test_requests_for_another_project_are_rejected`
- `test_pipeline.py::test_cli_render_keeps_edits_saved_meanwhile`

**額外驗收**：`.venv/bin/python contracts/generate_schemas.py --check`

## 批次 5：前端（B、#15、M1、M3、M8）

檔案：`web/js/api.js`、`web/js/mock_api.js`、`web/js/store.js`、`web/js/app.js`、`web/js/views/{project,render,highlights}.js`、`web/test.html`、`docs/frontend.md`

1. **`api.js`**
   - 加 `setProjectId(id)`，存在閉包變數。
   - `send()` 有值時帶 `X-Project-Id`，但 `newProject`、`openProject`、`getOpenProject` **不帶**（它們就是用來換專案的）。
   - 加 `getProjectStatus: () => get("/api/project/status")`。
2. **`mock_api.js`**：加同名的 `setProjectId() {}` 和 `getProjectStatus()`（回傳全部正常的值）。`test.html` 會檢查兩邊方法名稱一致。
3. **`store.js`**
   - `setProject()`（`:281`）在 `api.getCues()` 之前呼叫 `api.setProjectId(project?.id ?? null)`。
   - `loadCurrent()`（`:326`）：先 `setProjectId`，再用 `getProjectStatus().warnings` 取代現在的 `sameId ? state.warnings : []`。
   - 新增 `checkStatus()`：讀取 status，更新 `state.warnings` 與新欄位 `state.diskChanged`，有變化才發事件。`save_error` → `setSave("error", …)`（已是 error 時不重複提示）；`dirty` → 稍後再查；都沒有 → `setSave("saved")`。
   - `edit()`（`:385`）成功時改成 `setSave("sent")`，並在約 1.3 秒後 `checkStatus()`（後端延遲 1 秒存檔）。延遲做成 `createStore` 的選項，測試用短值。`saveUi()` 之後也要查。**不要延長 `"saving"`**，`cutlist_table.js:659,771` 用它暫停操作。
   - `sync()` 或 `checkStatus()` 收到 `PROJECT_MISMATCH` 時 `setSave("error", error)`，不要只寫 console。
4. **`app.js`**
   - `SAVE_TEXT`（`:19`）加 `sent: "儲存中…"`。
   - `renderStatus`（`:182`）在 `diskChanged` 時顯示「專案檔已被其他程式修改」與「重新載入」按鈕。按下後用 `confirmDialog` 說明未存的修改已另存一份，再呼叫 `store.openProject(projectPath, { discardUnsaved: true })`。
   - 視窗取得焦點時呼叫 `store.checkStatus()`，這樣在終端機跑完 CLI 回到 GUI 就會看到提示。
5. **`render.js`（M1）**：`renderConfirm`（`:807`）的 `notices` 加入 `state.warnings` 中 `code === "INPUT_CHANGED"` 的訊息。**不要放進 `blockers`**。載入輸出頁時先 `store.checkStatus()`。
6. **`project.js`（M3）**
   - `reanalyze()`（`:249`）：表單的影片、SRT、大綱路徑和目前專案不同時，不開始分析。用對話框說明：重新分析只會讀專案登記的檔案（列出路徑）；要換內容並保留修改，請用新檔覆蓋原檔再按重新分析。提供「還原表單」。
   - `create()`（`:214`）：已開啟專案、而且輸出資料夾相同時，先確認「會建立沒有修改的新專案，舊專案檔會改名保留」。
7. **`highlights.js`（M8）**：`:504` 改成 `computeNudge(span, key, action, buildGroups(cues), mediaMs)`，`buildGroups` 從 `components/segment_layer.js` 匯入。`fine±` 不變。

**測試（`web/test.html`）**

- 修改「project:changed：編輯後換新參照…」：`SAVE_CHANGED` 先是 `["saving", "sent"]`，之後才變成 `"saved"`。
- 新增：status 回傳 `save_error` 時顯示 error，而且不重複提示。
- 新增：status 回傳 `changed_on_disk` 時 `diskChanged` 為真。
- 新增：`api.js` 設定專案 ID 後，`patchSegment` 有帶 header，`openProject` 沒有帶。

**驗收**

1. repo 根目錄執行 `python -m http.server 8000`，開 `http://127.0.0.1:8000/smartcut/web/test.html`，全部通過（`window.testResults`）。
2. 用測試素材的複本開 GUI，手動確認：
   - 終端機執行 `llm-import` 或 `import-csv` 後回到 GUI，看到提示，重新載入後看得到新內容。
   - 開兩個分頁，一頁換專案，另一頁的修改被擋下並有提示。
   - 改 docx 後，專案頁與輸出頁都顯示「舊版大綱」警告，而且仍可輸出。
   - 表單換成別的 SRT 後按重新分析，不會開始分析。

## 最終驗收

```
.venv/bin/python -m pytest -q tests/unit tests/integration
.venv/bin/python -m pytest -q tests/e2e -m e2e
.venv/bin/python contracts/generate_schemas.py --check
git diff --check
```

全部通過後，由協調者更新 `docs/HANDOFF.md`（契約版本、測試數、待辦）。使用者確認後才 push。
