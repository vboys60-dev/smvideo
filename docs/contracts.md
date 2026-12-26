# smartcut 資料契約

> 契約版本：**5.0.0**（`smartcut.core.models.CONTRACT_VERSION`）；專案檔結構版本：**1**（`PROJECT_SCHEMA_VERSION`）。
> 權威來源是 `smartcut/core/models.py`；本文件說明語意與共同規則。JSON Schema 在 `contracts/schemas/`，
> 由 `python contracts/generate_schemas.py` 產生。變更紀錄見 `docs/contracts-changelog.md`，REST API 見 `docs/api.md`。

## 1. 修改規則

- `core/models.py`、`docs/api.md`、`web/js/store.js`、`web/js/api.js` 是共用契約。任何變更都要寫進
  `docs/contracts-changelog.md`，由協調者（Opus）審核合併並遞增 `CONTRACT_VERSION`（新增欄位＝minor，
  改名、刪除、改語意＝major，只改說明＝patch）。
- 會改變專案檔結構的變更另外遞增 `PROJECT_SCHEMA_VERSION`，並在 `project_io.migrate()` 加上遷移步驟。
- 改完 models.py 必須重新產生 `contracts/schemas/`，並讓 `contracts/examples/*.json` 繼續通過驗證
  （`pytest tests/unit/test_models.py tests/unit/test_schemas.py`）。

## 2. 共同約定

| 項目 | 約定 |
|---|---|
| 時間 | 一律**整數毫秒**，欄位以 `_ms` 結尾，非負。區間是半開區間 `[start_ms, end_ms)`，`end_ms >= start_ms`（建構時驗證）。 |
| 時間戳記 | `*_at` 欄位是含時區的 ISO 8601 字串，例如 `2026-12-24T10:03:00+08:00`。 |
| ID | 穩定字串（見第 3 節）。重新分析時盡量沿用舊 ID。 |
| 未知欄位 | 一律拒絕（`extra="forbid"`）。LLM 匯入、CSV 匯回、API 請求都因此能抓到打錯的欄位。 |
| 別名 | 序列化一律用別名：`Project.schema`（Python 端 `schema_`）、`OverlapInfo.with`（Python 端 `with_`）。建構時兩種名稱都接受。 |
| enum | 全部是 `StrEnum`，JSON 中就是字串；Python 端可以直接和字串比較。 |
| 指定時驗證 | `validate_assignment=True`：`seg.user = Span(...)` 也會驗證。要一次改多個互相牽制的欄位時用 `model_copy(update=...)`。 |
| 序列化 | `model_dump(mode="json")` 的結果就是專案檔內容；寫檔用 `ensure_ascii=False, indent=2`。 |
| 文字 | 使用者看得到的字串（reason、message、evidence、警告）一律繁體中文。 |
| 字幕原文 | 任何模組都**不得**改寫 `Cue.text`；只有 `decision=fixed` 的錯字修正會在輸出時套用（需求 6.2）。 |

## 3. ID 格式

| 物件 | 格式 | 範例 | 產生者 |
|---|---|---|---|
| 主軸 Axis | `A` + 兩位數主軸編號 | `A01` | T10 |
| 單元 Unit | `U` + 兩位數單元編號 | `U07` | T10 |
| 細項 Item | `<單元ID>-` + 兩位數細項編號 | `U01-02` | T10 |
| 大綱問題 OutlineIssue | `O` + 三位數 | `O002` | T10 |
| 字幕 Cue | `C` + 四位數（依讀入順序，從 1 起，超過 9999 時自然變長） | `C0123` | T11 |
| 標題字幕 | `T` + 四位數 | `T0001` | T13 |
| Segment | `S` + 四位數（依時間排序） | `S0018` | T20 |
| Gap | `G` + 三位數 | `G001` | T20 |
| Removal | `R` + 四位數 | `R0005` | T20（T14 的暫用 ID 由 T20 重新編號） |
| Issue | `I` + 三位數 | `I002` | T20 |
| HighlightCandidate | `H` + 三位數 | `H004` | T22 |
| TypoCandidate | `T` + 三位數 | `T001` | T14 |
| Suggestion | `SG` + 三位數 | `SG001` | T15／T14 |
| RenderSpec.key | `unit:<U>`、`axis:<A>`、`condensed`、`highlights`，學生版加 `:student` | `unit:U08:student` | T21 |
| Job | 不透明字串（uuid4 hex） | | T24 |
| Project.id | uuid4 字串 | | T17／T30 |

「大綱節點 ID」（NodeId）指主軸、單元、細項三種 ID。

## 4. 模型語意

### 4.1 大綱樹 OutlineTree（2.2）
- `Unit.range` 是單元標題上的時間；`Item.ranges` 依原文順序，可以多段；`Axis.ranges` 依原文順序。
- `TimeRange.raw` 是原文片段；使用者在 GUI 新增的範圍 `raw=null`。起點大於終點的原文**不建** TimeRange，改記 `RANGE_INVERTED`。
- `Item.student_note` 是「［學生版編註：…］」的內文，不含括號與前綴。
- `edited=true`：使用者在 GUI 改過；重新解析時沿用改過的欄位，有改過的節點而來源 docx 又變了會記 `OUTLINE_SOURCE_CHANGED`。新大綱裡已沒有的節點不放回大綱（改過的也一樣），只在 `OUTLINE_NODE_LOST` 列出、改過的標「（你改過）」。例外：docx 有變、使用者的細項沒有 `student_note` 而新版有，採用新版編註並記 `STUDENT_NOTE_ADOPTED`（docx 沒變時，`null` 代表使用者清掉的，照舊沿用）。
- `outline_issues`（驗收 2）：`overlap` 是不同細項的範圍有交集；`gap` 是 `[0, 影片長度]` 未被任何細項或單元範圍涵蓋、≥ 0.5 秒的區間；
  `axis_mismatch` 是主軸範圍有一部分**超出**其對應單元範圍的聯集（主軸只涵蓋單元的一部分是正常的，例如主軸 01 只取第一單元的 00:00:38–00:01:52）。
- `SourceLoc.block_index` 等於 `docx_blocks.iter_blocks()` 產出的 Block 流水號（從 0 起）。

### 4.2 字幕 Cue（2.3）
- **不存進專案檔**。每次開啟從 SRT 重新讀取，以 `inputs.srt.sha1` 判斷是否變更。
- `text` 保留原文；多行以 `\n` 串接。`TypoCandidate.char_start/char_end` 是這個字串的 Python 索引。
- `SentenceGroup`：時間重疊（`next.start_ms < cur.end_ms`）的 cue 才合併成一組，首尾相接各自成組；是吸附用的「句子邊界」。

### 4.3 剪輯清單 Cutlist（2.4）
- **Segment**：`outline` 是大綱原始時間，`snapped` 是吸附＋緩衝＋重疊分配後的自動結果，`user` 是使用者手動調整；
  **實際生效範圍 `effective = user ?? snapped`**（`Segment.effective` 屬性）。`locked=true` 的 Segment 重新分析時不覆蓋。
  重新分析時若大綱節點 ID 位移，勾選、學生版決定、段落與檔名設定會跟著內容換成新 ID，並清空 `last_render`；若大綱時間改變，非啟發式 `match` 會重算並記 `MATCH_RESET`（info）。
- `range_index` 對應 `Item.ranges[range_index]`；細項沒有時間、改用單元範圍時為 0、`item_id=null`。
- `cue_ids` 是實際生效範圍內第一句與最後一句的 cue ID；範圍內沒有字幕時為 null（並加 `NO_CUES`）。
- **重疊**：吸附後相鄰兩段（不同細項）`A.end > B.start` 時，重疊區內的句子判給大綱原始範圍交集較多的一段，平手判給較早的一段（Q2）。
  分界點是兩組句子之間空白的中點，`A.snapped.end_ms == B.snapped.start_ms == boundary_ms`（共用邊界不加緩衝）。
  兩段都加 `OVERLAP_TRIMMED`，各自在 `overlap[]` 記一筆：`with` 是另一段的 ID、`original` 是裁切前的重疊區、`assigned` 是重疊區句子判給誰（`self`＝本段）。
  若重疊區內**沒有任何字幕**（只是兩邊的緩衝相碰），直接取中點，不加旗標、不記 `overlap`。
  一段完全包含另一段時不裁切，標 `PENDING_REVIEW`。大綱本身的重疊（OutlineIssue）另外在 `issues` 記一筆 `OVERLAP_ASSIGNED`。
- **Gap**：以 `effective`（使用者手動調整優先，否則 `snapped`）計算的空白中含有字幕者。重新分析或重算時，若空白範圍超出舊 Gap 範圍（新露出字幕），舊 `decision` 重設為 `pending` 並記 `GAP_RESET`（info）。
- **改切點之後的重算**：修改段落 `user` 或 `locked`（單筆或批次），或 CSV 匯入改到段落起訖時，更新 `cue_ids` 並重算空檔。此時若有未鎖定、非 `ORPHAN` 的段落，其 `outline` 已和目前大綱時間不同（解除鎖定後才發現過期），而且這些段落都沒有 `user`，就用快取的靜音結果重建整份剪輯清單與精華候選。過期段落仍帶 `user`、或沒有靜音快取時，只做欄位與空檔更新並設 `reanalyze_needed`；字幕讀不到時連空檔也不重算，直接設 `reanalyze_needed`。設旗標時同時作廢確認。

  `decision` 的意義：

  | decision | 章節短片（單元／主軸） | 精簡版 |
  |---|---|---|
  | `pending` | 不納入（Q3） | 依 `unreviewed_policy.gap`（預設 keep＝保留） |
  | `merge_prev` | 併入 `prev_seg` 所屬的單元／主軸短片 | 保留 |
  | `merge_next` | 併入 `next_seg` 所屬的單元／主軸短片 | 保留 |
  | `standalone` | 不併入任何章節短片 | 保留 |
  | `delete` | 不納入 | 刪除 |

- **Removal**：精簡版的刪除候選。`span` 對齊句子邊界（靜音裁到句間空白）。是否生效：

  | decision | 結果 |
  |---|---|
  | `apply` | 刪除 |
  | `reject` | 保留 |
  | `pending` | 依 `settings.heuristics.unreviewed_policy[kind]`；預設 silence=apply，restart／repeat／offtopic=keep（Q4）；`manual` 一律視為 apply |

  使用者手動新增的 Removal：`kind=manual`、`source=user`、預設 `decision=apply`。修改既有 Removal 的範圍後 `source` 亦會設為 `user`；接受 AI 口誤建議後 `source=llm`。`source` 為 `user` 或 `llm`、`kind=manual`、或 `decision` 不是 `pending` 的候選，重新分析時保留。
- **Issue.code** 建議值（自由字串，GUI 以 code 決定圖示）：`OVERLAP_ASSIGNED`、`MISMATCH_SUSPECT`、`ITEM_NO_TIME`、`GAP_PENDING`、
  `AXIS_UNIT_TIME_MISMATCH`、`MID_CUE_MANUAL`、`NO_CUES`、`OUT_OF_UNIT_RANGE`、`ORPHAN`、`COPY_REMOVAL_INEFFECTIVE`、`REVIEW_NOTE`、`GAP_RESET`、
  `OUTLINE_IDS_MOVED`、`OUTLINE_MATCH_UNSURE`、`OUTLINE_NODE_LOST`、`MATCH_RESET`、`STUDENT_NOTE_ADOPTED`、`SUGGESTION_STALE`。
  `severity=pending` 的數量就是 GUI 頂列的「待確認」。
- **Flag** `ORPHAN`：重新分析後對應的大綱節點已不存在，舊 Segment 保留並標示。它不作為任何成品的段落來源（不輸出成單元或主軸短片，精華與標題標籤不取它；精簡版仍含這段內容），`report.md` 的段落統計也不算；學生版要剪的細項仍照剪。

### 4.4 專案檔 Project（2.5）
- `inputs.*.path` 是絕對路徑，`rel_path` 是相對於**專案檔所在資料夾**的路徑（不同磁碟時為 null）。找不到絕對路徑時改用 rel_path（`INPUT_RELOCATED`）。
- `inputs.srt`／`inputs.outline` 位於上傳快取（`<cache_root>/uploads/`）時，伺服器（GUI）建立或開啟專案會複製到 `<輸出資料夾>/來源/` 並改指過去；同名但內容不同改用 `名稱 (2)`…，不覆蓋，快取原檔不動。開啟時複製失敗不擋開啟；成功或失敗都在 `warnings` 列 `INPUT_RELOCATED`。
- `media` 是 `probe()` 的結果；`gop_*` 在關鍵影格掃描後才填。
- **Selections**：`{節點ID: bool}`，**不在表內的節點視為 true**。單元或主軸為 false 時其下全部排除；細項是最小單位。
  `highlights` 限制候選範圍與送給 LLM 的細項及字幕。單元或細項取消勾選時排除該段落，段落若有所屬主軸且全部取消勾選也會排除。有段落的細項若全數排除，也不送出標題與說明。實際精華片段由 `HighlightCandidate.selected` 決定。
- **HighlightsState**：`effective = user ?? span`；`order` 是串接順序，只含想輸出的候選 ID；`selected=true` 但不在 `order` 的，依時間排在最後。
  輸出與預估長度都扣掉 `decision=apply` 的 Removal（`pending` 一律不扣，含依政策預設套用者與手動刪除）；整段被扣光時於 `RenderSpec.warnings` 提示。精華設為 copy 時，只有在有已套用的刪除、而且關鍵影格切點可能帶回其內容或沒有關鍵影格資料時，才改用重新編碼（沒有已套用的刪除時，缺關鍵影格仍是 copy，只警告）。重新分析發現節點已不存在時，相關的非啟發式或調整過切點的已勾選候選改為未勾選。
- **TypoCandidate**：只有 `decision=fixed` 而且 `fixed_text` 不是 null 時才套用；`text[char_start:char_end] != original`（原文已變）時略過。
- **StudentSettings**：`mark` 只標記；`cut` 剪掉所有有 `student_note` 的細項，以及 `per_item` 為 `cut` 但已不在大綱的細項（GUI 看不到也無法取消）；`per_item` 依 `per_item[item_id]`（未列入者視為 keep）。重新分析時，找不到且有編註的舊細項會記成 `per_item=cut`（`cut` 模式一律記，其他模式只在還沒有決定時記）。
  `cut`／`per_item` 時另外輸出一套到 `variant_subdir`（預設「學生版」）子資料夾，一般版照常輸出（Q6），此時 `outputs.student_variant=true`。
  學生版剪除細項時，段落的實際範圍（`effective`）和自動範圍（`snapped`）相同才一併剪掉與相鄰段落的重疊區（調過又調回原位視同沒調過）。`per_item` 模式下，已不在大綱而標 `cut` 的細項，若有大綱時間相同且細項選 `keep` 的現有段落，該段不剪。細項缺時間剪不到、尚未逐一決定或無編註卻被剪時於 `RenderSpec.warnings` 提示；copy 模式片尾貼近剪除區時改用重新編碼。
  已知限制：`per_item` 選了 `keep`、節點遺失後才改成 `cut` 模式，仍會保留。
- **Outputs**：`products` 一定包含四種成品、依固定順序（缺少的自動補預設）。`sidecar_srt` 固定 true。
  `filename_overrides` 的 key 是 RenderSpec.key，值是檔名主幹（不含副檔名，仍會經過 `naming.sanitize`）。
- **Suggestion.payload**（依 `task`）：
  - `match`：`{verdict, best_span?:Span, reason}`，target 是 Segment ID。接受後把 Segment.match 改成該結果（`method=llm`）。
  - `typo`：`{suggestion, char_start, char_end, original, reason}`（位置一定有填），target 是 TypoCandidate ID（或 `cue_id` 新增候選時為 cue ID）。
  - `disfluency`：`{kind, span, reason}`，target 是 Removal ID 或 cue ID；接受後新增或更新 Removal。
  - `highlight`：`{span, reason, score}`，target 是單元 ID；接受後新增 HighlightCandidate（`source=llm`），範圍吸附到句子邊界並加前後緩衝，`item_id` 取同單元重疊最多的段落；單元已不在大綱回 409。
  - 各種 payload 可另含 `cues_sha1`：匯入時由 `llm.schema.cue_signature` 依證據 cue 與 `span` 範圍內 cue 的 ID、時間、文字計算（不在模型的結果 schema 裡）。接受時簽章和目前字幕不符回 409；`source=llm` 而沒有簽章（舊版匯入）也回 409。重新分析時，`status=open` 的 LLM 建議若沒有簽章或不符就移除並記 `SUGGESTION_STALE`。簽章依匯入當下的字幕計算，`llm-export` 之後換過字幕要重新匯出。
  - 接受已拒絕的建議會回 `409 CONFLICT`。比對段落已鎖定或 `method=user`、錯字原文已變更或同句的目標／重疊錯字已決定，也會回 409。
  - 口誤建議的目標或同範圍刪除候選若已決定、`source=user` 或種類不是口誤／重複／離題，接受時回 409。指定刪除候選的建議須與候選時間重疊，否則回 409。
  - LLM task 名稱（CLI `--task`）與 Suggestion.task 的對應：`match→match`、`typos→typo`、`disfluency→disfluency`、`highlights→highlight`（`llm/schema.py: TASK_TO_SUGGESTION`）。
- **ReviewState**：`confirmed_hash` 由 `project_io.compute_confirm_hash()` 計算（涵蓋範圍見該函式 docstring；含段落的 `user` 有無、`locked`、`snapped` 等影響學生版的欄位）。輸出前重新計算，不一致就要求重新確認（「未經確認不得輸出」）。字幕檔換過時，`render_all` 與 CLI 拒絕輸出。
- **存檔保護**：專案檔被外部程式改過時，伺服器存檔不覆寫，改另存為 `project.smartcut.未存的修改.json`，確認與輸出回 `409 PROJECT_CHANGED_ON_DISK`。只改 `ui`、或開啟時搬移來源檔的存檔不更新 `.bak`。CSV 匯入拒絕有改動且起訖相同的零長度範圍。
- `ui`：純介面狀態（目前分頁、縮放等），不影響輸出、不計入確認 hash；內容由前端自訂。

### 4.5 輸出規劃 RenderSpec／RenderResult（2.6）
- `pieces` 不重疊；單元、主軸、精簡版依時間排序，精華依 `highlights.order`。
- `Piece.src_*` 是實際切點（copy 模式已調整到關鍵影格），`planned_start_ms` 是調整前、吸附後的起點。`labels.unit_id` 在精簡版的空檔片段為 null。
- `expected_duration_ms = Σ(src_end_ms - src_start_ms)`。
- `RenderResult.measured` 是渲染後實測的對應（`MeasuredPiece`，帶 `labels`），字幕重新計時與章節都用它。
  精華的 `labels.axis_id` 取各候選同細項（無細項時取同單元）中重疊最多的段落的第一個主軸。都不重疊時取最近的段落。
  原始影片版章節用恆等映射（`out_offset_ms = src_start_ms`）。
- `duration_error_ms` = 實際長度 − expected（可為負），僅供參考。copy 的判準是和各段實測長度總和比 ±2000（copy 每段固定多出 B-frame 延遲與片尾 2～3 格，片段多時和規劃長度的差一定超過 2 秒）；重新編碼以影格數 ±1 判定。
- 驗證未通過或輸出途中來源影片被改時，影片與字幕改名為 `<檔名>（驗證未通過）.*` 而不覆寫正式檔（`RenderResult.files` 指向新檔名）；任何目的地（含這個另名）等於輸入檔就整支拒絕。同一輸出資料夾同時只能有一個輸出執行。暫存在 `<output_dir>/.work/smartcut-<隨機>/`，結束只刪這個資料夾（取得鎖時順便清掉先前當掉留下的），`.work` 空了才移除。

### 4.6 背景工作 Job（2.7）
`progress` 0–1；`children` 是多支輸出時各 RenderSpec 的進度；`result` 在完成後放摘要（analyze：`{"project_updated": true}`；render：`{"results": RenderResult[]}`；llm：ImportReport）。前端每 500ms 輪詢。

## 5. Q1–Q14 預設在契約中的位置

| # | 預設 | 契約位置 |
|---|---|---|
| Q1 | 單元短片＝勾選細項時間的聯集；沒有細項才用單元範圍 | 行為：`plan.plan_outputs` |
| Q2 | 重疊判給覆蓋較多的一段，平手給較早的 | 行為：`cutlist.build_cutlist`；紀錄：`Segment.overlap` |
| Q3 | 空檔未決定：精簡版保留、章節不納入 | `UnreviewedPolicy.gap = keep`；第 4.3 節表格 |
| Q4 | 口誤／重複／離題未審核保留；靜音自動刪 | `UnreviewedPolicy`（silence=apply，其餘 keep） |
| Q5 | 精簡版維持 copy；失效刪除 > 10% 時提示 | `Outputs.products.condensed.encode = copy`、`EncodeSettings.copy_ineffective_warn_ratio = 0.10` |
| Q6 | 學生版另外輸出到 `學生版/` | `StudentSettings.variant_subdir = "學生版"` |
| Q7 | 路徑 B 可用；C 預設停用 | `LlmSettings.api_enabled = false` |
| Q8 | 已取消：不封裝字軌，影片一律 mp4 | 無 |
| Q9 | 分子資料夾；主軸檔名 `主軸01_…` | `Outputs.use_subdirs = true`；`naming.default_filename` |
| Q10 | 精華目標 7 分鐘（5–10） | `HighlightSettings` 420000／300000／600000 |
| Q11 | 主要瀏覽器 Chrome | 無（前端測試基準） |
| Q12 | 標題：單元＋細項，開始時顯示 5 秒 | `TitleTrackSettings` levels=[unit,item]、mode=first_n、first_n_ms=5000 |
| Q13 | SRT 為繁體，不做轉換 | 無（不引入轉換依賴） |
| Q14 | 已取消：不封裝字軌 | 無 |

## 6. 模組與介面

函式行為見各模組 docstring。要改簽名時依第 1 節的規則提出；名稱清單在 `tests/unit/test_skeleton.py::INTERFACES` 凍結。

| 模組 | 任務 | 主要介面 |
|---|---|---|
| `core/models.py`、`core/timecode.py`、`core/progress.py` | T00 | 已實作 |
| `core/timeparse.py`、`cnnum.py`、`docx_blocks.py`、`outline_parser.py` | T10 | `parse_time_ranges`、`cn_to_int`、`iter_blocks`／`Block`、`parse_outline`、`find_outline_issues` |
| `core/srt.py`、`snap.py`、`intervals.py`、`retime.py` | T11 | `read_srt`、`write_srt`、`build_groups`、`snap_start`／`snap_end`／`snap_span`、`assert_no_mid_cue`、區間運算、`apply_typo_fixes`、`retime_cues` |
| `core/ffbin.py`、`probe.py`、`runner.py`、`keyframes.py`、`audio_scan.py`、`cache.py` | T12 | `find_ffmpeg`／`FFBins`、`env_report`、`probe`、`run_ffmpeg`／`RunResult`、`list_keyframes`、`gop_stats`、`scan_audio`／`PeaksFile`、`detect_silence`、`fingerprint`、`cache_for`／`Cache`、`params_hash` |
| `core/titles.py`、`subwriters.py`、`naming.py`、`chapters.py` | T13 | `build_title_cues`、`write_ass`、`sanitize`、`default_filename`、`dedupe`、`build_chapters` |
| `core/textnorm.py`、`similarity.py`、`glossary.py`、`match.py`、`disfluency.py`、`typos.py`、`smartcut/data/` | T14 | `normalize`、`Glossary`、`judge_match`、`extract_keyterms`、`detect_restarts`、`detect_offtopic`、`find_typo_candidates` |
| `core/llm/` | T15 | `result_schema`、`export_bundle`、`import_result`、`import_result_data`、`run_task` |
| `web/`（views 除外）、`docs/frontend.md` | T16 | store／api／mock（mock 讀 `contracts/examples/*.json`） |
| `core/project_io.py`、`recent.py`、`paths.py` | T17 | `load_project`、`save_project`、`migrate`、`compute_confirm_hash`、`recent_list`、`recent_add`、路徑函式 |
| `core/cutlist.py` | T20 | `build_cutlist`、`apply_edit(cutlist, EditOp)` |
| `core/plan.py` | T21 | `plan_outputs`、`estimate_lengths -> LengthEstimates` |
| `core/highlights.py` | T22 | `build_highlight_candidates` |
| `core/render.py` | T23 | `render`、`estimate_render_seconds`、`select_encoder`、`RenderContext`、`EncoderChoice` |
| `server/**` | T24 | `create_app`、`serve`、`JobManager`、`range_response`、`security.install`、`picker.pick` |
| `core/csvio.py`、`reports.py` | T25 | `export_csv`、`import_csv`、`write_report`、`write_chapters` |
| `core/pipeline.py`、`cli.py` | T30 | `analyze`、`render_all`、`PipelineFacade`（Protocol）、`DefaultFacade`、各子命令 |

### 6.1 共用的執行期型別（非 pydantic）
- `progress.CancelToken`（`runner` 再匯出）、`progress.Cancelled`、`progress.Progress`、`ProgressCallback = Callable[[Progress], None]`、`progress.scaled()`：所有長時間函式的 `on_progress`／`cancel` 參數都用這組型別。`on_progress`、`cancel` 都可以是 None。
- 長時間函式偵測到取消時丟 `Cancelled`（`render()` 例外：回傳 `status=cancelled`）。
- `docx_blocks.Block`、`ffbin.FFBins`、`runner.RunResult`、`audio_scan.PeaksFile`、`cache.Cache`、`glossary.Glossary`／`TypoDict`、`render.RenderContext`／`EncoderChoice` 都是 dataclass，定義在各自的模組。
- `pipeline.PipelineFacade` 是伺服器與管線之間的 Protocol；伺服器測試用 stub 實作。

## 7. 範例檔（`contracts/examples/`）

| 檔案 | 內容 |
|---|---|
| `project.example.json` | 完整的 Project：10 單元、7 主軸（主軸 01 對應單元一、四、九三段時間）、多段時間細項、第六／七單元重疊 00:19:51–00:19:53（OutlineIssue、`overlap[]`、Issue）、兩個空檔（一個待決定、一個已刪除）、學生版編註（U08-02）、細項缺時間（U05-03）、主軸時間超出單元（A06）、原稿複查、各種 Removal（靜音／口誤／重複／離題／手動，pending／apply／reject）、手動調整切點（含 `MID_CUE_MANUAL`）、比對結果三種 verdict、12 個精華候選（總長約目標的 1.5 倍）、錯字候選（已修正／待處理／略過）、LLM 建議、一筆輸出結果。 |
| `cues.example.json` | 與上者一致的 622 句字幕（`GET /api/cues` 的 mock 資料）。所有範例切點都落在這些句子的邊界上（`MID_CUE_MANUAL` 除外）。 |
| `render_specs.example.json` | `GET /api/plan` 的 mock 資料：單元、主軸、精簡版、精華各數支（GOP 2 秒的關鍵影格調整）。 |

範例的內容一致性由 `tests/unit/test_models.py` 檢查（參照完整性、切點在句子邊界、round-trip 完全相同）。
