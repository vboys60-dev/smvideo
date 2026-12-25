# #07、#13、#14 修復計畫

基準：`main` 的 `9748380`。行號以這個 commit 為準，改動後會位移，請用函式名稱定位。

## 0. 給實作者的說明

- 三項問題都已用測試重現，**目前仍存在**。
- 只做本文件列的事。不加依賴、不加抽象層、不順手重構。先讀 `docs/HANDOFF.md` 第 2 節，那裡的決定不可推翻。
- 順序：#07 → #14 → #13（#13 的匯入檢查依賴 #14 修好的匯出範圍）。每項一個 commit，契約與文件放在最後一個 commit。不要 push。
- 已做過原型：`/private/tmp/claude-501/s/963291730551/scratchpad/fix-07-13-14.patch`，含程式、前端與測試，可在 repo 根目錄 `git apply`。這是暫存檔，不在時照本文件重寫。套用後仍要讀過 diff、跑驗收，並補上 patch **沒有**的第 4 節（契約與文件）。
- 原型結果：unit＋integration 1380 通過、22 略過；新增或修改的 8 個測試在修復前全部失敗。e2e 35 通過、1 xfail。前端只做過語法檢查，**沒有在瀏覽器驗證**。

## 1. #07 精華主軸標題遺失

### 根因

- 規劃器有算出主軸（`core/plan.py:313-314`），但渲染時 `core/render.py:473` 的 `_label_spans` 用候選重建 labels，只填 `unit_id`、`item_id`，蓋掉了 `piece.labels` 的主軸。標題字軌收到的主軸永遠是空的，勾選「學習主軸」層級時精華不顯示主軸。
- 時間軸的標題預覽有同樣的遺漏：`web/js/views/timeline.js:244`。
- `plan._axis_of`（`:327`）會先濾掉沒有主軸的段落，再取第一個碰到的。候選大半在沒有主軸的段落時，會標成隔壁的主軸。渲染一直丟掉主軸，所以過去看不到這個錯；修好 `render.py` 之後就會顯示出來，要一起修。

不能只在 `render.py` 補 `axis_id=piece.labels.axis_id`：copy 模式會把相近的候選合併成一個 Piece，labels 只留第一個候選的，第二個候選會標錯主軸。

### 改法

1. `core/plan.py`：刪除 `_Planner._axis_of`，改成模組層級函式（放在 `_Planner` 之前），並匯入 `HighlightCandidate`：

   ```python
   def highlight_labels(candidate: HighlightCandidate, segments: Sequence[Segment]) -> PieceLabels:
       """精華候選的標題標籤。主軸取同細項（沒有細項時同單元）中重疊最多的段落；都不重疊時取最近的。"""
       span = candidate.effective
       own = [
           s
           for s in segments
           if Flag.ORPHAN not in s.flags
           and (s.item_id == candidate.item_id if candidate.item_id else s.unit_id == candidate.unit_id)
       ]
       best = max(
           own,
           key=lambda s: min(s.effective.end_ms, span.end_ms) - max(s.effective.start_ms, span.start_ms),
           default=None,
       )
       axis_id = best.axis_ids[0] if best and best.axis_ids else None
       return PieceLabels(axis_id=axis_id, unit_id=candidate.unit_id, item_id=candidate.item_id)
   ```

2. `_Planner.highlights`：`labels = highlight_labels(candidate, self.cutlist.segments)`。
3. `core/render.py` 的 `_label_spans`：候選分支改用 `highlight_labels(cand, cutlist.segments if cutlist else [])`。`plan.py` 沒有匯入 `render.py`，不會循環匯入。
4. `web/js/views/timeline.js` 的 `buildModel`：精華項目的 `labels` 加上 `axis`，規則同上。段落與候選的範圍都要用 `spanOf(...)`，拖曳中的切點才會即時反映。

### 測試

- `tests/integration/test_render.py::test_subdivide_keeps_highlight_axis`：一個 Piece 含兩個不同主軸的候選，`_subdivide` 兩段各有正確主軸（不需要 ffmpeg）。
- `tests/unit/test_plan.py::test_highlight_axis_comes_from_the_most_overlapping_segment`：沒有細項的候選，大半在有主軸的段落時取該主軸，大半在沒有主軸的段落時為 `None`。

### 相容性

- 不改專案檔。已輸出的精華標題 SRT 不會自動更新，要重新輸出。
- 預設標題層級是「單元＋細項」，沒勾「學習主軸」的使用者看不到差別。

### 驗收

- 標題層級勾「學習主軸」後，精華的 `.標題.srt` 有主軸行，換主軸時跟著換。
- 時間軸選「精華」時，標題預覽與輸出一致。

## 2. #14 取消勾選的主軸仍送進 LLM

### 根因

`core/llm/bundle.py:204` 的 `_highlight_chunks` 自己判斷勾選，只看單元和細項，不看主軸。同樣的規則在 `core/pipeline.py:557` 的 `_allowed_segments` 已經有完整版本（本機精華候選用的就是它）。匯出檔、Claude API、訂閱版 CLI、送出前的字數預估全部經過 `build_input`，所以修這一處就夠。

### 改法

1. `core/pipeline.py`：`_allowed_segments` 改名為 `allowed_segments`（定義＋`merge_highlights` 一處呼叫）。
2. `core/llm/bundle.py`：匯入 `allowed_segments`，`_highlight_chunks` 改成：
   - `cutlist` 為 `None` 時丟 `ValueError`（與 `_match_chunks` 相同，API 回 400），刪掉「沒有剪輯清單時用大綱時間」的分支。正常流程的大綱和剪輯清單一起產生，走不到那裡。
   - 字幕範圍＝`allowed` 中該單元段落的 `effective`。
   - `items` 排除「有段落，但段落全部被排除」的細項，細項標題與說明才不會送出。沒有段落的細項（大綱缺時間）照舊依勾選列出。

   ```python
   selected = project.selections.highlights
   allowed = allowed_segments(project.cutlist, project.selections)
   dropped = {s.item_id for s in project.cutlist.segments} - {s.item_id for s in allowed}
   for unit in project.outline.units:
       spans = [s.effective for s in allowed if s.unit_id == unit.id]
       inside = [c for c in cues if any(_overlaps(c, s.start_ms, s.end_ms) for s in spans)]
       if not inside:
           continue
       items = [i for i in unit.items if selected.get(i.id, True) and i.id not in dropped]
       # chunks.append(...) 照舊
   ```

不改 `match`、`typos`、`disfluency`：它們處理整支影片，供四種成品共用，不受 `selections.highlights` 限制（單元與細項現在也一樣）。`typos` 的 `terms` 含主軸標題，是用詞參考，保留。

### 測試

`tests/unit/test_llm_bundle.py::test_highlights_leave_out_unselected_axes`：取消一個主軸後，只屬於它的細項不在 `items`，送出的字幕剛好等於其餘段落涵蓋的字幕。

### 相容性

不改專案檔。

### 驗收

- 取消主軸後，`highlights_input.json` 沒有該主軸獨有的細項標題與字幕，預估字數變少。
- 同時屬於兩個主軸、只取消其中一個的段落仍會送出（與輸出規劃一致）。

## 3. #13 LLM 匯入與接受建議

### 根因

**A. 匯入時沒有檢查對象是否送出過**

- `core/llm/importer.py:167` 的 `_check_scope` 只查 `segment_id`、`unit_id` 和字幕，不查 `removal_id`、`candidate_id`。
- 手動匯入結果檔（GUI 與 `llm-import`）呼叫 `importer.add(item)` 時沒有傳 `scope`（`:416`），完全不檢查。
- `_disfluency`（`:301`）只確認 `removal_id` 存在且未決定，不查種類，也不查時間是否對得上（錯字那邊有查）。

結果：建議可以指到從未送出的靜音候選，或把 10 分處的刪除候選搬到 50 分處；取消勾選的單元仍可匯入精華建議。

**B. 接受時不看使用者後來的決定**

匯入時有檢查「使用者已決定」，但接受時（`server/edits.py`）沒有再查一次。建議產生之後才做的決定會被蓋掉：

- `_accept_disfluency`（`:372`）：一律設成 `APPLY`，已拒絕的刪除候選會變成刪除；以字幕為目標時，會另建一筆範圍相同的刪除。
- `_accept_typo`（`:335`）：一律覆寫 `decision`、`fixed_text`，已略過或自行輸入的錯字會被改掉。
- `_accept_match`（`:307`）：只查 `locked`，不查使用者手動標記的比對結果（`method=user`）。
- `routes_edit.accept_suggestion`（`:276`）：已拒絕的建議仍可接受（例如另一個分頁的舊畫面）。

### 改法

**A. 匯入（`core/llm/`）**

1. `bundle.py` 新增 `removal_open(removal) -> bool`：種類是 restart／repeat／offtopic、`decision` 為 pending、`source` 不是 user。`_disfluency_chunks` 改用它。這是「可送出」與「可被建議改動」的共同規則，B 也用。
2. `importer.py`：
   - `Scope` 加 classmethod `of(chunks)`：從 chunks 收集所有字幕 ID，以及 `segment_id`、`unit_id`、`candidate_id`、`removal_id`。
   - `add(item, scope)` 的 `scope` 改為必填。`_check_scope` 移到 `handler(item)` **之後**、`_accept` 之前，既有較明確的原因（不認得的 ID、已鎖定、未判斷）才會優先回報。
   - `_check_scope` 四種 ID 都查。項目有 `start_ms` 時（口誤、精華），範圍碰到的字幕也必須都送出過，否則拒絕。這同時擋下跨過「取消勾選細項」的精華片段。
   - `_disfluency`：有 `removal_id` 而且建議時間和該候選不重疊時拒絕（`start_ms`）。
   - `import_result_data`：以 `Scope.of(build_input(project, cues, task)["chunks"])` 建立範圍。`match` 將字幕 ID 範圍擴至專案全部字幕，再傳給每一筆。GUI 與 CLI 匯入都經過這裡。
3. `client.py` 刪除 `_scope`，`local_cli.py` 刪除自組的 `Scope(...)`，都改用 `Scope.of([chunk])`。兩邊的 `_targets` 保留（標記未判斷時要用）。

手動匯入的目標以匯入當下可送出的範圍為準，匯出後才取消勾選的精華內容仍會被拒絕。`match` 手動匯入的證據可引用專案全部字幕，仍須通過時間驗證，因此其他單元的段落在匯出後被確認或鎖定時，相關字幕仍可作為證據。

**B. 接受（`server/`）**：全部回 `409 CONFLICT`，專案不變，建議維持待處理。

1. `edits._accept_match`：`segment.locked or segment.match.method == MatchMethod.USER`。
2. `edits._accept_typo`：在字幕原文檢查之後，同一句中任何已決定（非 pending）、而且是目標本身或位置重疊的錯字存在時，拒絕。
3. `edits._accept_disfluency`，在建立或修改之前：
   - 任何 `not removal_open(r)`、而且是目標本身或範圍與建議相同的候選存在時，拒絕。
   - 目標是 `R…` 而且時間不重疊時，拒絕。這擋下修復前已存進專案檔的錯誤建議。
4. `routes_edit.accept_suggestion`：`status == REJECTED` 時拒絕，與「已接受不可改為拒絕」對稱。

**前端**

- `views/outline.js` 的 `suggestionCard`：`locked` 加上 `seg?.match.method === "user"`，兩處提示文字改為「段落已手動鎖定或由你標記過…」。其他 409 由既有錯誤提示顯示。
- `mock_api.js` 的 `acceptSuggestion`：同步「已拒絕」與 `method === "user"` 兩個條件。

### 測試

| 檔案 | 測試 | 內容 |
|---|---|---|
| `test_llm_importer.py` | `test_disfluency_cannot_touch_unsent_or_unrelated_removals` | 靜音候選、時間不重疊的候選被拒絕；正常的通過 |
| `test_llm_importer.py` | `test_highlights_outside_the_selection_are_rejected` | 取消單元或細項後，同一筆精華建議被拒絕 |
| `test_llm_client.py` | 修改 `test_ids_outside_the_request_are_rejected` | 已鎖定的段落現在列在 `skipped_locked`，改為斷言 `== ["S0001"]` |
| `test_server_edit.py` | `test_old_suggestion_does_not_override_user_decisions` | 已拒絕的刪除、已略過的錯字（各測候選與字幕兩種目標）、使用者標記的段落、靜音候選、時間不重疊的候選都回 409，剪輯清單與錯字不變 |
| `test_server_edit.py` | 修改 `test_reject_suggestion` | 拒絕後再接受回 409 |

### 相容性

- 不改專案檔欄位。舊專案裡待處理的建議照常可接受，只有會推翻決定或對象不合理的才擋下。已接受過的結果不回溯修改。
- 想套用被擋下的建議：先把刪除候選「重設待定」或把錯字「還原待處理」，再按接受。改過範圍的刪除候選，以及手動標記過的比對結果無法還原，只能直接手動修改。
- 行為變嚴：API／CLI 分析的口誤或精華建議，範圍若含沒送給模型的字幕，現在會被拒絕並列出原因。

### 不做

- 接受精華建議時，不檢查單元後來是否取消勾選。`selections.highlights` 只限制候選產生，使用者按接受就是明確選用。
- 不比對「範圍相近但不相同」的已拒絕候選；沿用匯入時的完全相同規則。

## 4. 契約與文件（patch 未含）

沒有新增或刪改任何模型欄位、端點、錯誤碼，`PROJECT_SCHEMA_VERSION` 維持 1。屬於修正，版本升為 **3.3.1**。

1. `core/models.py:24`：`CONTRACT_VERSION = "3.3.1"`。
2. 執行 `.venv/bin/python contracts/generate_schemas.py`。diff 應只有版本號，有其他差異就是改錯了。
3. `docs/contracts-changelog.md` 最上面新增 `## 3.3.1（2026-12-25，…）`（`test_models.py` 會檢查），寫入：
   - 精華片段的 `MeasuredPiece.labels` 帶 `axis_id`，主軸取重疊最多的段落。
   - `highlights` 的 LLM 輸入依主軸勾選排除內容，沒有剪輯清單時回 400。
   - LLM 匯入驗證目標與字幕範圍，手動匯入 `match` 時可引用專案全部字幕作為證據。
   - 接受建議時，對象已由使用者決定、不可由建議更改、時間不重疊，或建議已拒絕，都回 `409 CONFLICT`。
4. `docs/contracts.md`：第 3 行版本號；4.4 的 Selections 補「`highlights` 也限制送給 LLM 的內容，含主軸」；Suggestion.payload 補接受時的 409 條件。
5. `docs/api.md`：`/api/suggestions/{id}/accept`、`/api/llm/import`、`/api/llm/export` 三列補上述語意。

`docs/HANDOFF.md` 由協調者在驗收後更新。

## 5. 最終驗收

在 repo 根目錄執行。若在 worktree，要另設 `SMARTCUT_FIXTURES=<主 repo>/.fixtures_cache`，並用主 repo 的 `.venv/bin/python`。

```
export PYTHONPATH=.
.venv/bin/python -m pytest -q tests/unit/test_plan.py tests/unit/test_llm_bundle.py tests/unit/test_llm_importer.py tests/unit/test_llm_client.py tests/unit/test_llm_local_cli.py tests/integration/test_render.py tests/integration/test_server_edit.py
.venv/bin/python -m pytest -q tests/unit tests/integration
.venv/bin/python -m pytest -q tests/e2e -m e2e
.venv/bin/python contracts/generate_schemas.py --check
git diff --check
```

- 先只套用測試、不套用程式，確認上面列的 8 個測試會失敗。
- 執行 `python -m http.server 8000`，開 `http://127.0.0.1:8000/smartcut/web/test.html`，全部通過。
- 開 `http://127.0.0.1:8000/smartcut/web/?mock=1`：字幕分頁勾「學習主軸」，時間軸選「精華」，標題預覽有主軸行。

## 6. 需要使用者拍板的事項

沒有。已採用的預設：舊建議和使用者的決定衝突時直接擋下（409），不另外跳出確認。這與現有「段落已鎖定」的處理一致。
