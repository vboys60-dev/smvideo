# 剩餘六項修復計畫（#11、#12、#19、#20、M4、M6）

基準：`main` 的 `fd40602`。行號以此為準，請用函式名定位。

## 0. 查證結果

六項都成立。

| 編號 | 查證方式 | 結果 |
|---|---|---|
| #11 | 暫存資料夾實跑 | `match_input.json`、`cutlist.csv`、`chapters.txt`、`report.md` 四個都會寫穿符號連結，蓋掉目標檔 |
| #12 | 實跑 | 帶 cookie、`Origin` 為別的埠號，`GET /api/llm/export` 回 200 並寫出 2 個檔 |
| #19 | 實跑（假的 `run_task` 在回傳前取消） | 工作狀態 `done`，建議多 1 筆 |
| #20 | 讀碼＋實跑 | 沒有淘汰。另外，**直接淘汰會讓 `GET /api/peaks` 丟 `KeyError`**，要一起處理（見 C） |
| M4 | 讀碼 | `plan._Planner.highlights` 只看候選的 `selected`。大綱勾選只影響 `allowed_segments`（自動挑選與 LLM 送出範圍） |
| M6 | ffmpeg 實跑 | mkv(HEVC) → mp4 `-c copy` 得到 `hev1`，加 `-tag:v hvc1` 得到 `hvc1`。h264 加這個標籤會失敗，所以要先判斷編碼。Safari 是否真的無畫面未驗證 |

## 1. 批次與檔案

A、B、C、D 同時開工，檔案互不重疊。E 在四批合併後才做。

| 批次 | 項目 | 程式 | 測試 |
|---|---|---|---|
| **A** | #11 | `smartcut/core/llm/bundle.py`、`smartcut/core/csvio.py`、`smartcut/core/reports.py` | `tests/unit/test_llm_bundle.py`、`test_csvio.py`、`test_reports.py` |
| **B** | #12、#19、M4 | `smartcut/server/routes_io.py`、`smartcut/web/js/api.js`、`smartcut/web/js/views/outline.js` | `tests/integration/test_server_io.py`、`smartcut/web/test.html` |
| **C** | #20 | `smartcut/server/jobs.py`、`smartcut/server/routes_media.py` | `tests/unit/test_jobs.py`（新檔）、`tests/integration/test_server_jobs.py` |
| **D** | M6 | `smartcut/server/media.py` | `tests/integration/test_server_media.py` |
| **E**（收尾） | 契約與文件 | `smartcut/core/models.py`（只改版本號）、`contracts/schemas/*`（重新產生） | `docs/api.md`、`docs/contracts.md`、`docs/contracts-changelog.md`、`docs/manual-test.md`、`docs/PLAN.md`、`docs/HANDOFF.md` |

- #12、#19 都改 `routes_io.py`；#12、M4 都改 `test.html`，所以三項放同一批。
- C 的 peaks 測試放 `test_server_jobs.py`，不要放 `test_server_media.py`（D 的檔案）。
- 合併順序：**A → D → C → B → E**。A–D 之間順序不影響結果，B 放後面是因為它改了端點，和 E 的文件間隔最短。
- A–D 不得改 `docs/`、`contracts/`、`models.py`、`mock_api.js`。

## 2. 各項改法

### A：#11 匯出跟隨符號連結

**現況**：`bundle.export_bundle`、`reports.write_report`（空結果與正常兩個出口）、`reports.write_chapters` 用 `Path.write_text`，`csvio.export_csv` 用 `open(path, "w")`，都會跟著連結寫。影片、SRT、ASS 先寫進 `.work` 再 `os.replace`，`cutlist.json` 已用原子寫入，不受影響。

**改法**：改用現有的 `project_io.atomic_write_text`。`os.replace` 換掉的是連結本身，中斷時也不會留下半個檔。

- `bundle`、`reports`：共 5 處 `X.write_text(文字, encoding="utf-8")` → `atomic_write_text(Path(X), 文字)`。
- `csvio.export_csv`：先寫進 `io.StringIO(newline="")`，最後 `atomic_write_text(Path(path), "\ufeff" + buf.getvalue())`。已比對過，輸出位元組和現在完全相同（BOM、CRLF）。

**已知的副作用（接受，E 寫進變更紀錄）**

- 這些檔案的權限會從 0644 變成 0600，和現有的專案檔、`cutlist.json` 相同。
- CLI `export-csv --out` 指向符號連結時，會換成一般檔案，不再寫到連結目標；`--out /dev/stdout` 不能再用。

**不做**：`llm/` 或輸出資料夾本身是連結時照舊跟隨，這是正常用法（例如放外接硬碟）。

**測試**：三個測試檔各加一個。目標檔是指向 `victim` 的符號連結，匯出後斷言 `victim` 內容不變、目標不再是連結、內容正確。`write_report` 的兩個出口都要測。

**契約**：不動端點。

### B1：#12 LLM 匯出改 POST

**現況**：`routes_io.llm_export` 是 `@router.get`，`security._Guard` 對 GET 不檢查 `Origin`。`improvement-plan.md` #4 已決定改 POST。

**改法**

- `routes_io.py`：`@router.get` → `@router.post`，查詢參數與回應不變，不保留 GET。
- `api.js`：`llmExport` 的 `get(` → `post(`。
- `mock_api.js` 不用改（方法名與回傳相同）。

**測試**（`test_server_io.py`）

- 既有 `test_llm_export`、`test_llm_bad_task`、`test_io_without_project` 改用 POST。
- 新增 `test_llm_export_rejects_get_and_other_origin`：
  - GET 回 **404**（靜態檔掛載會接手，不是 405），而且 `llm/` 沒有產生。
  - 用 cookie（不帶 `X-Smartcut-Token`）加 `Origin: http://127.0.0.1:9999` 的 POST 回 403 `BAD_ORIGIN`，也沒有寫檔。
- `test.html`「api.js：請求格式與錯誤轉換」加一筆：`llmExport("match")` 送出 `POST /api/llm/export?task=match`。

**契約**：端點方法改變，屬 major（見 E）。

### B2：#19 取消後仍寫入建議

**現況**：`routes_io.llm_run` 內的 `run()` 取得 `state.lock` 後直接呼叫 `_add_suggestions`。`routes_cli._cli_job` 同位置已有檢查。取消端點也持有 `state.lock`，所以在鎖內檢查就沒有空窗。

**改法**：`with state.lock:` 內第一行加 `cancel.raise_if_cancelled()`。不抽共用函式。

**測試**：`test_llm_run_cancelled_before_commit`。假的 `run_task` 先呼叫 `cancel.cancel()` 再回傳一筆 accepted，斷言工作為 `cancelled`、`suggestions` 不變。

**不做**：CLI 的 `llm-run`／`llm-auto` 在最後一塊完成到存檔之間按 Ctrl-C，也有毫秒級的同類空窗。不在本項範圍。

**契約**：API 不變，行為改為符合既有說明。

### B3：M4「納入成品」文案

**現況**：`outline.js` 的 `renderNodeDetail` 把四種成品都列在「納入成品」下。精華的勾選只決定候選範圍，已勾選的候選照樣輸出。下方預估列的「候選」也只算勾選範圍內的，所以會出現「已選」大於「候選」。

**改法**（只改 `outline.js` 文字，不動 `store.js` 的 `PRODUCT_LABELS`，它在別處是成品名稱）

1. `renderNodeDetail`：精華標籤的文字改成 `精華候選範圍 ✓／✗`，加 `title`：「只決定自動挑選與 LLM 分析的範圍。要放進成品的片段在『精華』分頁勾選。」其他三種維持 `${PRODUCT_LABELS} ✓／✗`，保留 `data-product`。精華標籤移到「納入成品」那一列之外，另起一列。
2. 樹狀清單欄名（`columns`）：精華那欄改為「精華候選」。
3. `renderEstimates`：「候選」→「勾選範圍內候選」。

**測試**（`test.html`）：仿照「輸出畫面」的測試掛上大綱頁，取消一個單元的精華勾選並選取它，斷言：

- 「納入成品」那一列沒有 `[data-product="highlights"]`。
- 精華標籤是「精華候選範圍 ✗」。
- 欄名有「精華候選」。

另外用瀏覽器看一次欄寬，確認四個字沒有擠壞。

**契約**：不動。

### C：#20 工作紀錄不淘汰

**現況**：`JobManager._entries` 只增不減，`_Entry.fn` 的閉包一直抓著專案與字幕快照。每次編輯的 `has_active_job` 都會深複製全部紀錄。

**改法**（`jobs.py`）

- 新增 `MAX_FINISHED = 20`。`_Entry.fn` 型別改 `JobFn | None`，新增 `finished: float = 0.0`。
- `_finish`：`entry.fn = None`、`entry.finished = time.monotonic()`。
- `submit` 在鎖內、加入新工作之前淘汰：

```python
done = sorted((e for e in self._entries.values() if e.job.status in _TERMINAL), key=lambda e: e.finished)
for old in done[:-MAX_FINISHED]:
    del self._entries[old.job.id]
```

要依**結束時間**排，不能依加入順序。否則跑很久的輸出一結束就是最舊的，前端還沒輪詢到就 404，畫面會顯示失敗。

**改法**（`routes_media._peaks_job`，必要）：`state.peaks_jobs` 存的 ID 可能已被淘汰，`state.jobs.get(job_id)` 會丟 `KeyError`。接住它，當作沒有進行中的工作，往下開新的。

前端不用改。`GET /api/jobs/{id}` 找不到回 404 是既有行為。

**測試**

- `test_jobs.py::test_old_finished_jobs_are_dropped`：先放一個卡住的工作，再跑完 `MAX_FINISHED + 5` 個。斷言卡住的還在、最早結束的 `get` 丟 `KeyError`、已結束的筆數不超過上限（新工作送出後再數）。放行卡住的工作，再送一個新的，剛結束的那個仍查得到。
- `test_jobs.py::test_finished_job_releases_closure`：閉包抓一個物件，用 `weakref` 確認工作結束後會被回收（`gc.collect()` 加短暫等待）。
- `test_server_jobs.py::test_peaks_restarts_after_job_record_dropped`：peaks 跑完後清掉 `state.jobs._entries` 與 `peaks_memo`，再 `GET /api/peaks?pps=20` 要回 202。現在會丟 `KeyError`。

**契約**：不改端點，E 在 `api.md` 註明只保留最近 20 個已結束的工作。

### D：M6 HEVC 預覽漏 hvc1

**現況**：`media.preview_path` 的兩次 `_remux`（全部 copy、聲音轉 AAC）都沒加標籤。`render.py`、`pipeline._render_sources` 都有。

**改法**（只改 `media.py`）

- 確定快取不存在、要產生時才呼叫 `probe(video_path)`，不要放在快取檢查之前（每個 Range 請求都會進來）。`tag = ["-tag:v", "hvc1"] if vcodec == "hevc" else []`，兩次 `_remux` 都帶上。
- **舊快取也要失效**：已產生的 `preview.mp4` 仍是 `hev1`，只加標籤對現有使用者無效。`PREVIEW_NAME` 改成 `"preview-2.mp4"`，新檔換上後刪掉同資料夾的 `preview.mp4`（`missing_ok=True`）。代價是每支 mkv 類影片重轉一次預覽。

**測試**（`test_server_media.py`，標 `ffmpeg`）

- `test_preview_path_tags_hevc_as_hvc1`：用 libx265 產生 mkv，聲音分 `aac` 與 `pcm_s16le`（涵蓋兩次 `_remux`）。用 ffprobe 查 `codec_tag_string == "hvc1"`。沒有 libx265 就略過。
- 同一測試先在快取放假的 `preview.mp4`，斷言沒有被沿用，而且已刪除。
- 既有 `test_preview_path_remuxes_mkv` 的檔名改比對 `media.PREVIEW_NAME`。這個測試同時確認 h264 沒有被加錯標籤。

**不做**：首次轉檔會同步等待；來源本來就是 `hev1` 的 mp4／mov 直接播放原檔。兩者都不在本項範圍。

**契約**：不動。

### E：契約與文件（A–D 合併後，單一批次）

1. `models.py`：`CONTRACT_VERSION` 3.3.1 → **4.0.0**。`contracts.md` 規定刪除端點為 major。`PROJECT_SCHEMA_VERSION` 維持 1，舊專案檔不受影響。
2. 執行 `python contracts/generate_schemas.py`，應只有版本號變動；再跑 `--check`。
3. `contracts-changelog.md` 最上面新增 `## 4.0.0`（`test_models.py` 會檢查）：匯出改 POST、取消後不寫入、工作紀錄保留 20 個、匯出改原子寫入與兩項副作用、HEVC 預覽標籤、大綱頁文案。
4. `api.md`：開頭版本號（現在還停在 3.3.0）、`/api/llm/export` 改 POST、`/api/jobs` 註明保留數量。
5. `contracts.md` 開頭版本號；`PLAN.md` 第 282 行 GET → POST。
6. `manual-test.md`：第 2 節加一列「取消某單元的精華候選 → 顯示精華候選範圍 ✗，已勾選的精華不受影響」。
7. `HANDOFF.md`：第 1 節版本與測試數字；第 5 節刪掉這六項，保留未驗證事項（Safari 實際播放）。

## 3. 給實作者的共同說明

- 先讀 `docs/HANDOFF.md` 與本文件自己那一批。只改該批列出的檔案，不加依賴、不順手重構。
- 先寫測試並確認會失敗，再改程式。每批一個 commit。
- worktree 沒有 `.venv` 與 `.fixtures_cache`，用主 repo 的，並加 `PYTHONPATH=.`，否則會測到主 repo 的程式：

```
MAIN=/Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo
PYTHONPATH=. SMARTCUT_FIXTURES=$MAIN/.fixtures_cache $MAIN/.venv/bin/python -m pytest -q tests/unit tests/integration
```

- B 另外要在 worktree 根目錄開 `python -m http.server`，瀏覽器跑 `/smartcut/web/test.html`，全部通過。四批並行時各用不同埠號。
- 全部合併後（E 完成）再跑一次 unit＋integration、e2e、`test.html`。使用者確認後才 push。

## 4. 需要使用者拍板

只有一項：

- **M4 用詞**：建議「精華候選範圍」（詳情）與「精華候選」（欄名）。另一個選擇是只加說明、欄名維持「重點精華」，改動較小，但勾選欄仍可能誤會。

其他都有既定規則或決定可依循：改 POST 是 `improvement-plan.md` #4，版本號依 `contracts.md`，保留 20 個工作是內部預設值，之後改一個常數即可。

## 5. 整合 Codex（gpt-6.2-sol）規劃後的補充

- 批次 C 可改 `smartcut/server/routes_jobs.py`、`smartcut/server/state.py`：淘汰後要確認「排隊中就被取消的輸出」仍能補齊結果與回應；沒有問題就不改。
