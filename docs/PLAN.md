# smartcut 課程影片智能剪片工具：實作計畫（草案 v0.2，待確認）

> v0.2 變更：新增第 6.0 節「模型分配」，每個任務標上 Opus／Sonnet／Haiku（effort 皆為 high），第 7.1 節的分波表加上模型。

> 依據：《課程影片智能剪片工具：需求說明》全文。
> 狀態：**這份是計畫，還沒有寫程式。** 請先看第 0 節和第 12 節的「待確認問題」，確認後才進入 Wave 0。
> 開發環境：Linux 容器（Python 3.13、ffmpeg 6.1）。目標機器：M5 MacBook Air 24GB、macOS。

---

## 0. 摘要與需要你提供的東西

### 0.1 一句話架構
Python 核心套件 `smartcut.core`（解析、對齊、剪輯清單、ffmpeg 輸出，純函式為主）
＋ FastAPI 本機伺服器 `smartcut.server`（REST、HTTP Range 串流、背景工作）
＋ 免建置的原生 JS 網頁 `smartcut/web`（wavesurfer.js 直接放在專案內，不經 npm）
＋ CLI `smartcut`（argparse），GUI 和 CLI 共用同一套核心。

### 0.2 需要你提供（越早越好）
| # | 項目 | 用途 | 沒有時的替代 |
|---|---|---|---|
| U1 | **範例大綱** `2026-12-21小法課程內容_心智圖修訂版-未審核.docx` | 驗收 1、2；確認心智圖是真表格還是文字方塊／SmartArt，有沒有「追蹤修訂」、自動編號 | 先用合成 docx（T01） |
| U2 | 同一堂課的**剪映 SRT** | 確認編碼、換行、句長、台語錯字樣態；調整啟發式門檻 | 合成 SRT（T01） |
| U3 | **5 到 10 分鐘的測試影片**，從原檔用 copy 切出，保留原始關鍵影格結構：`ffmpeg -ss 0 -t 600 -i 原檔.mp4 -c copy sample.mp4` | 驗證 copy 模式誤差、A/V 同步、mov_text 在 QuickTime 的顯示 | lavfi 合成影片 |
| U4 | 原始 2 小時檔的 `ffprobe -hide_banner 原檔.mp4` 輸出（文字即可） | 確認編碼、GOP、音訊格式（PCM 或 AAC）、是否 VFR | 假設 h264/AAC/30fps |
| U5 | 回答第 12 節的待確認問題 | 定義行為 | 照文中「預設」實作 |

### 0.3 拿到樣本以前怎麼做
T01 會產生**合成測試資料**：docx 照需求 4.3 描述的結構產生，刻意包含所有已知的難點（en dash、全形括號、多段時間、表格合併儲存格、自動編號、追蹤修訂、學生版編註、第六／七單元重疊 00:19:51–00:19:53、空檔）。影片用 ffmpeg lavfi 產生，每一句字幕對應一段音頻，方便自動驗證同步。拿到真實樣本後，T50 用真實檔案重跑驗收並微調門檻。

---

## 1. 技術選型

### 1.1 GUI：FastAPI＋本機網頁 vs Electron

| 面向 | FastAPI＋本機網頁（建議） | Electron |
|---|---|---|
| 依賴與體積 | 3 個執行期 Python 套件，約 15MB | Electron 約 200MB，加上 npm 生態；核心仍是 Python，等於要維護兩套執行環境 |
| 語言 | 後端只有 Python，前端原生 JS | Node 主行程＋Python 子行程，要處理 IPC 與行程生命週期 |
| 取得檔案路徑／拖放 | **瀏覽器拿不到拖放檔案的完整路徑**。解法：後端呼叫 macOS 原生選檔對話框（`osascript … choose file`）、貼上路徑；SRT／docx 可以拖放上傳內容 | `webUtils.getPathForFile` 直接拿到路徑，這是 Electron 最大的優勢 |
| 影片播放 | `<video>`＋後端 HTTP Range 串流 | 相同（自訂 protocol 或 localhost） |
| 波形 | wavesurfer.js v7＋預先算好的峰值資料 | 相同，和你既有的工具一致 |
| 系統整合 | Finder 顯示用 `open -R`；沒有 Dock／選單列 | 完整 |
| 開發與發佈 | 改完重新整理瀏覽器即可；`pipx`／`uv tool` 安裝 | 需要打包與 Gatekeeper 簽章 |
| CLI 共用 | 天生共用 | 要另外包裝 |

**建議：FastAPI＋本機網頁。** 同時為日後整合 Electron 預留路：
1. 後端的所有操作都是「以路徑為參數」的 REST/JSON，不依賴瀏覽器特有行為。
2. `smartcut serve --port 0 --no-browser` 啟動後在 stdout 印出 `SMARTCUT_READY port=<p> token=<t>`。Electron 主行程可以直接 spawn 它，用 BrowserWindow 載入 `http://127.0.0.1:<p>`。
3. 前端所有「宿主能力」（選檔、在 Finder 顯示、拖放取路徑）集中在 `web/js/host.js`。瀏覽器版呼叫後端，Electron 版之後可以換成 preload bridge，其他程式不用改。
4. 波形時間軸元件獨立成模組，可以搬進你既有的 Electron＋Wavesurfer 工具。

不考慮 Tkinter／Qt：影片播放和波形互動做起來比網頁困難，Qt 又太重。

### 1.2 依賴清單（最少化）
- **執行期**：`fastapi`（會一併帶入 starlette、pydantic v2）、`uvicorn`（不裝 `[standard]`）、`python-docx`（會帶入 lxml）。
- **選用 extra `smartcut[llm]`**：`anthropic`（官方 SDK，只在使用者主動啟用 API 分析時才 import）。
- **開發**：`pytest`、`httpx`（TestClient 需要）。
- **前端**：wavesurfer.js v7 的 ESM 檔，加上 regions／timeline 外掛，直接放在 `smartcut/web/vendor/`，附 BSD-3 授權檔。不用 npm，不用建置。
- **不需要**：python-multipart（上傳 SRT／docx 用原始 body，不用表單）、click、任何前端框架、資料庫。
- Python ≥ 3.11（容器內是 3.13；Mac 上用 `brew install python@3.13` 或 `uv`）。
- 外部程式：ffmpeg／ffprobe ≥ 6.0（見第 13 節）。

### 1.3 套件結構
```
smartcut/
  pyproject.toml                 # entry point: smartcut = smartcut.cli:main
  smartcut/
    __init__.py
    cli.py                       # argparse 子命令
    core/
      models.py                  # 所有資料契約（pydantic v2），Wave 0 凍結
      timecode.py                # ms <-> "HH:MM:SS,mmm" 等格式化
      timeparse.py  cnnum.py     # 大綱時間、中文數字
      docx_blocks.py outline_parser.py
      srt.py snap.py intervals.py retime.py
      textnorm.py similarity.py glossary.py match.py disfluency.py typos.py
      ffbin.py probe.py runner.py keyframes.py audio_scan.py cache.py
      cutlist.py highlights.py plan.py render.py
      titles.py subwriters.py naming.py chapters.py
      csvio.py reports.py project_io.py recent.py paths.py
      pipeline.py                # analyze()/render_all() 協調
      llm/ bundle.py schema.py importer.py client.py
    server/
      app.py jobs.py media.py security.py picker.py
      routes_project.py routes_media.py routes_edit.py routes_jobs.py routes_io.py
    web/
      index.html  css/app.css  css/views/*.css
      js/app.js store.js api.js mock_api.js host.js util/*.js components/*.js
      js/views/project.js outline.js timeline.js cutlist_table.js highlights.js subtitles.js render.js
      vendor/wavesurfer/…
  contracts/
    schemas/*.json               # 由 models.py 產生的 JSON Schema
    examples/project.example.json
  docs/ contracts.md api.md spike-ffmpeg.md contracts-changelog.md
  tests/ unit/… integration/… e2e/… fixtures/gen/… fixtures/expected/…
  spikes/
```

### 1.4 執行時的資料位置（macOS）
- 專案檔：`<影片名>_剪輯輸出/project.smartcut.json`，和輸出放在同一個資料夾。
- 快取：`~/Library/Caches/smartcut/<影片指紋>/`，存放 probe.json、keyframes.json、peaks.bin、silence-<參數雜湊>.json。指紋 = 檔案大小＋mtime＋前後各 1MB 的 sha1。
- 設定與詞庫：`~/Library/Application Support/smartcut/`，存放 recent.json、config.json、glossary.tsv（台語／口語↔書面語對照）、typo_dict.tsv（錯字詞庫）。
- 開發用的 Linux 環境走 XDG 路徑，集中在 `paths.py` 處理。

---

## 2. 資料模型（平行任務之間的契約）

規則：所有時間一律用**整數毫秒**，欄位以 `_ms` 結尾。所有 ID 都是穩定字串，重新分析時盡量沿用舊 ID。模型以 pydantic v2 定義在 `core/models.py`，並匯出成 `contracts/schemas/*.json`。

### 2.1 共用型別
```text
TimeRange   { start_ms:int, end_ms:int, raw:str|null }        # raw = 原文片段，例如 "00:00:38--00:01:52"
Span        { start_ms:int, end_ms:int }
SourceLoc   { kind:"paragraph"|"table_cell"|"textbox", block_index:int,
              table:int|null, row:int|null, col:int|null }
ParseWarning{ code:str, message:str, raw:str, loc:SourceLoc|null }
  code ∈ TIME_UNPARSED | RANGE_INVERTED | RANGE_OUT_OF_VIDEO | UNIT_DUPLICATE | UNIT_MISSING
       | ITEM_NO_TIME | AXIS_UNIT_UNKNOWN | AXIS_UNIT_TIME_MISMATCH | LONE_TIME_TOKEN
```

### 2.2 大綱樹 OutlineTree
```text
OutlineTree {
  parser_version:str, source:{path, sha1, parsed_at},
  course: { title:str|null, date_text:str|null, date_iso:str|null },   # 「小法課程｜學習心智圖大綱」「2026 年 12 月 21 日｜拜師座談」
  axes:  Axis[],          # 學習主軸 01..07
  units: Unit[],          # 第N單元 1..10
  review_notes: ReviewNote[],   # 「原稿複查」中的時間疑點
  outline_issues: OutlineIssue[],  # 大綱本身的重疊／空檔（排序後計算，驗收 2）
  warnings: ParseWarning[]
}
Axis   { id:"A01", no:1, title:"法服與派別規範", unit_nos:[1,4,9], ranges:TimeRange[],
         raw:str, loc:SourceLoc, edited:bool }
Unit   { id:"U01", no:1, title:str, range:TimeRange|null, core:str|null,
         items:Item[], raw:str, loc:SourceLoc, edited:bool }
Item   { id:"U01-01", no:1, title:"正規法服組成", desc:str, ranges:TimeRange[],
         student_note:str|null, raw:str, loc:SourceLoc, edited:bool }
ReviewNote   { text:str, ranges:TimeRange[], unit_no:int|null, item_no:int|null }
OutlineIssue { id:"O001", kind:"overlap"|"gap"|"axis_mismatch", span:Span,
               refs:[node_id...], message:str }
```
`edited=true` 代表使用者在 GUI 改過，重新解析時要保留，並提示「來源 docx 已變更」。

### 2.3 字幕句 Cue
```text
Cue { id:"C0001", srt_index:int, start_ms:int, end_ms:int, text:str }
SentenceGroup { start_ms, end_ms, cue_ids:[...] }   # 時間互相重疊或相接的 cue 合併成一組，作為「句子邊界」
```
Cue 不存進專案檔。每次開啟時從 SRT 重新讀取，並比對 sha1；SRT 變了要警告。錯字修正另外存成覆寫表。

### 2.4 剪輯清單 Cutlist
```text
Cutlist {
  generator_version:str, generated_at:str, params_hash:str,
  segments: Segment[],   # 內容段：大綱細項的每段時間範圍（沒有細項時用單元範圍），吸附後的結果
  gaps:     Gap[],       # 大綱沒涵蓋、而且含有字幕的區間
  removals: Removal[],   # 精簡版的刪除候選
  issues:   Issue[]      # 待確認、重疊處理、copy 模式限制等
}
Segment {
  id:"S0001", unit_id:"U01", item_id:"U01-01"|null, axis_ids:["A01"], range_index:int,
  outline: Span,             # 大綱原始時間
  snapped: Span,             # 吸附＋緩衝後
  user:    Span|null,        # 使用者手動調整；實際生效的範圍 = user ?? snapped
  cue_ids: [first,last]|null,
  flags:  Flag[],
  match:  MatchResult,
  overlap: [{ with:"S0002", original:Span, boundary_ms:int, assigned:"self"|"other" }],
  note:str, locked:bool      # locked = 使用者改過，重新分析時不覆蓋
}
Flag ∈ PENDING_REVIEW | OVERLAP_TRIMMED | STUDENT_NOTE | MISMATCH_SUSPECT | NO_CUES
     | OUT_OF_UNIT_RANGE | MID_CUE_MANUAL | COPY_LEADIN_SPEECH
MatchResult { verdict:"match"|"unknown"|"mismatch_suspect",
              score:float|null, method:"heuristic"|"llm"|"user",
              evidence:str, evidence_cue_ids:[...], suggestion_id:str|null }
Gap { id:"G001", span:Span, cue_ids:[...], text:str, prev_seg:id|null, next_seg:id|null,
      decision:"pending"|"merge_prev"|"merge_next"|"delete"|"standalone" }
Removal { id:"R0001", kind:"silence"|"restart"|"repeat"|"offtopic"|"manual",
          span:Span, cue_ids:[...], removed_text:str, reason:str,
          confidence:float, source:"silencedetect"|"heuristic"|"llm"|"user",
          decision:"pending"|"apply"|"reject" }
Issue { id:"I001", severity:"info"|"warn"|"pending", code:str, message:str, refs:[ids] }
```

### 2.5 專案檔 Project（版本化）
```text
Project {
  schema:"smartcut/project", version:1, app_version:str,
  id:uuid, name:str, created_at, updated_at,
  inputs: { video:{path, rel_path, size, mtime_ns, fingerprint},
            srt:{path, rel_path, sha1, encoding}, outline:{path, rel_path, sha1} },
  output_dir:str,
  media: { duration_ms, fps_num, fps_den, vfr:bool, width, height, vcodec, acodec,
           audio_rate, bitrate, gop_max_ms, gop_median_ms } | null,
  settings: Settings,
  outline: OutlineTree|null,
  cutlist: Cutlist|null,
  selections: { unit_clips:{node_id:bool}, axis_clips:{...}, condensed:{...}, highlights:{...} },
  highlights: { candidates: HighlightCandidate[], order:[ids] },
  typos: TypoCandidate[],
  student: { mode:"mark"|"cut"|"per_item", per_item:{ item_id:"keep"|"cut" } },
  outputs: { products:{ unit_clips:{enabled,encode}, axis_clips:{enabled,encode},
                        condensed:{enabled,encode}, highlights:{enabled,encode} },
             student_variant:bool, sidecar_srt:true, embed_mov_text:bool, ass:bool,
             filename_overrides:{ render_key:str } },
  suggestions: Suggestion[],      # LLM／啟發式建議，接受前不生效
  review: { confirmed_at:str|null, confirmed_hash:str|null },
  last_render: RenderResult[]
}
Settings {
  snap:{ pre_pad_ms:300, post_pad_ms:500, min_cue_keep_ms:300, snap_drag:true },
  silence:{ noise_db:-35, min_dur_ms:2000, keep_ms:500 },
  title_track:{ levels:["unit","item"], mode:"persist"|"first_n", first_n_ms:5000 },
  highlights:{ target_ms:420000, min_ms:300000, max_ms:600000, pool_factor:1.5 },
  heuristics:{ offtopic_keywords:[...], repeat_sim:0.6, repeat_window_ms:15000,
               unreviewed_policy:{ silence:"apply", restart:"keep", repeat:"keep", offtopic:"keep", gap:"keep" } },
  encode:{ video_encoder:"auto"|"h264_videotoolbox"|"libx264", vt_bitrate:"auto",
           x264_crf:20, audio_bitrate:"192k" }
}
HighlightCandidate { id:"H001", unit_id, item_id|null, span:Span, user:Span|null,
                     cue_ids:[first,last], score:float, reason:str, source:str, selected:bool }
TypoCandidate { id:"T001", cue_id, char_start:int, char_end:int, original:str,
                suggestion:str|null, reason:str, source:"dict"|"outline_near"|"llm",
                confidence:float, decision:"pending"|"fixed"|"ignored", fixed_text:str|null }
Suggestion { id, task:"match"|"typo"|"disfluency"|"highlight", target_id, payload:{...},
             evidence_cue_ids:[...], confidence, source:"llm"|"heuristic", status:"open"|"accepted"|"rejected" }
```
- **版本與遷移**：`version` 遞增時由 `project_io.migrate()` 依序執行 `v1→v2→…`。寫入採原子寫法（先寫暫存檔再 rename），並保留一份 `.bak`。
- **確認雜湊**：`confirmed_hash` = 所有影響輸出的欄位（cutlist 實際生效範圍與決定、selections、student、outputs、typos 修正、title 設定）正規化後的 sha1。輸出前會重新計算，不一致就要求重新確認。這是「未經確認不得輸出」的機制。

### 2.6 輸出規劃 RenderSpec（核心與渲染器之間的契約）
```text
RenderSpec {
  key:"unit:U01"|"axis:A03"|"condensed"|"highlights"  (學生版另加 ":student"),
  product:"unit_clips"|"axis_clips"|"condensed"|"highlights",
  display_title:str, filename_stem:str, subdir:str,
  encode:"copy"|"reencode",
  pieces: Piece[],
  expected_duration_ms:int, est_seconds:float|null,
  subtitle:{ sidecar_srt:bool, embed:bool, ass:bool, title_levels:[...], title_mode, first_n_ms },
  warnings:[str]       # 例如「copy 模式下有 12 處刪除因關鍵影格間距無法生效」
}
Piece { src_start_ms:int, src_end_ms:int,     # 規劃的切點（已依 copy 模式調整到關鍵影格）
        planned_start_ms:int,                 # 調整前、吸附後的起點
        labels:{ axis_id:str|null, unit_id:str, item_id:str|null },
        origin_ids:[segment/gap/candidate ids] }
RenderResult { key, status:"done"|"failed"|"cancelled", files:[{path,kind,size}],
               measured:[{src_start_ms, src_end_ms, out_offset_ms, out_dur_ms}],
               duration_ms, duration_error_ms, warnings:[...], error:str|null }
```

### 2.7 背景工作 Job
```text
Job { id, kind:"analyze"|"render"|"peaks"|"llm", status:"queued"|"running"|"done"|"failed"|"cancelled",
      progress:0..1, eta_s:float|null, message:str,
      children:[{ key, status, progress, eta_s }], error:str|null, started_at, finished_at }
```

### 2.8 REST API（docs/api.md 由 T00 凍結）
```
GET  /api/health                     GET  /api/env  (ffmpeg 版本、可用編碼器)
POST /api/project/new {video,srt,outline,output_dir}   POST /api/project/open {path}
GET  /api/project                    POST /api/project/save        GET /api/recent
POST /api/pick {kind:video|srt|docx|dir}  -> {path}    (macOS 原生對話框)
POST /api/upload?kind=srt|docx  (raw body)            POST /api/reveal {path}
GET  /media/video                    (HTTP Range)
GET  /api/peaks?pps=100|20|4|1       (application/octet-stream, Int8)
GET  /api/cues                       GET /api/plan  -> RenderSpec[]（含檔名與長度預估）
PATCH /api/outline/nodes/{id}        PATCH /api/segments/{id}      PATCH /api/gaps/{id}
PATCH /api/removals/{id}             POST  /api/removals  (手動新增)
PUT  /api/selections/{product}       PATCH /api/highlights/{id}    PUT /api/highlights/order
PATCH /api/typos/{id}                PUT  /api/settings            PUT /api/outputs
POST /api/suggestions/{id}/accept|reject
POST /api/analyze  -> Job            POST /api/confirm {hash}      POST /api/render {keys} -> Job
GET  /api/jobs/{id}                  POST /api/jobs/{id}/cancel
GET  /api/export/cutlist.csv         POST /api/import/cutlist.csv  -> 差異報告
GET  /api/llm/export?task=           POST /api/llm/import          POST /api/llm/run?task= -> Job
```
每個 PATCH 都回傳更新後的物件與受影響的長度預估。前端每 500ms 輪詢 Job 狀態，不用 SSE，比較簡單。

---

## 3. 關鍵演算法

### 3.1 大綱時間寬鬆解析（timeparse.py）
1. 先做 `unicodedata.normalize("NFKC")`：全形數字、全形冒號、全形括號會變成半形。
2. 時間 token：`(?:(\d{1,2})[:])?(\d{1,2})[:](\d{2})(?:[.,](\d{1,3}))?`，支援 `HH:MM:SS`、`H:MM:SS`、`MM:SS`、小數秒。
3. 區間分隔：`--`、`-`、`–`（en dash）、`—`、`~`、`〜`、`～`、`至`、`到`，前後允許任意空白。
4. 多段分隔：`、`、`；`、`;`、`，`、`,`、`／`、`/`、`及`、`和`。
5. 用 `TIME\s*SEP\s*TIME` 找出所有配對。沒有配對到的單獨時間記成 `LONE_TIME_TOKEN` 警告。起點大於終點記 `RANGE_INVERTED`。超過影片長度記 `RANGE_OUT_OF_VIDEO`。
6. 介面：`parse_time_ranges(text) -> tuple[list[TimeRange], list[ParseWarning]]`。

### 3.2 中文數字（cnnum.py）
支援 〇零一二兩三四五六七八九十百、廿、卅，以及阿拉伯數字和全形數字：`十→10`、`十一→11`、`二十→20`、`二十三→23`、`廿一→21`。介面：`cn_to_int(s) -> int|None`，範圍 0–999。

### 3.3 docx 掃描（docx_blocks.py＋outline_parser.py）
- **依文件順序走訪** `document.element.body` 的子元素：遇到 `w:p` 和 `w:tbl` 都要處理，表格要遞迴到儲存格內的段落和巢狀表格。合併儲存格在 python-docx 會重複回傳同一格，要用 `cell._tc` 去重。
- **自己擷取文字，不用 `Paragraph.text`**：已實測 python-docx 1.2 的 `Paragraph.text` **會漏掉追蹤修訂的插入文字**（`w:ins`）。檔名有「修訂版-未審核」，很可能帶有修訂標記。做法：用 xpath 收集段落內所有 `w:t`，排除 `w:del` 底下的內容，相當於「接受所有修訂」的檢視。
- **自動編號**：細項的「1.」可能是 Word 自動編號，不在文字裡。讀 `w:numPr`（numId／ilvl）自己計數，補上編號。
- **文字方塊**：額外掃描 `.//w:txbxContent//w:p`，以防心智圖是用文字方塊做的。
- 產出 `Block{text, loc, style, num_label}` 串流，交給狀態機解析：
  - 開頭：含「｜」與「大綱／心智圖」的標題列 → 課程名稱；`\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日` → 日期。
  - 心智圖表格：儲存格符合 `^\s*(0?\d|\d{2})\s+(.+)` → 主軸。`對應原課程[:：]\s*單元([一二…十\d、，,及和與]+)\s*[｜|]\s*(時間們)` → unit_nos 和 ranges。
  - 單元標題：`第\s*([一二…\d]+)\s*單元\s*[:：]\s*(.+?)\s*[（(]\s*(時間區間)\s*[)）]`。
  - 單元核心：`單元核心\s*[:：]\s*(.+)`。
  - 細項：`^(\d+)\s*[.、．]\s*(.+?)\s*[（(](時間們)[)）]\s*[:：]?\s*(.*)`，或是自動編號段落加上同樣的括號時間。
  - 學生版編註：`[［\[]\s*學生版編註\s*[:：](.+?)[］\]]`，掛到所在或前一個細項。
  - 區塊 C 的標題（核心科儀流程速記、對照表、原稿複查、修訂紀錄、課程總結）→ 停止解析細項。「原稿複查」內的時間另外存成 review_notes。
- **大綱層級的重疊與空檔**（驗收 2）：把所有細項範圍排序，屬於不同細項且有交集的 → overlap。`[0, 影片長度]` 扣掉所有細項與單元範圍的聯集 → gap（≥ 0.5 秒才列出）。主軸範圍和其對應單元範圍的聯集對不上 → `axis_mismatch`。

### 3.4 切點吸附（snap.py）
- 先把 cue 合併成 SentenceGroup（時間重疊或相接的 cue 視為同一句）。
- 起點 t：如果落在某句 g 中間（`g.start < t < g.end`），就吸附到 `g.start`；落在句間空白就維持 t。然後扣掉前緩衝：`s' = max(s - pre_pad, 前一句.end, 0)`，**緩衝不會吃進前一句**。
- 終點同理：句子中間就延到 `g.end`，然後加後緩衝，上限是下一句的 start。
- **不變式**（驗收 3）：每個切點 p 都滿足「不存在 g 使 `g.start < p < g.end`」。`assert_no_mid_cue(points, groups)` 提供給所有測試使用。
- GUI 拖曳時預設吸附到句子邊界。±0.1 秒微調如果進入句子內部，標 `MID_CUE_MANUAL`（紅色），並在報告列出。

### 3.5 重疊處理與空檔（cutlist.py）
- 吸附後依起點排序。相鄰兩段 A、B 屬於不同細項且 `A.end > B.start` 時，重疊區 R = [B.start, A.end]。
- R 內的每一句，判給**大綱原始範圍和它交集較多**的那段；平手判給較早的一段。分界點設在兩組句子之間空白的中點，A.end = B.start = 分界點（共用邊界不加緩衝）。結果記錄在 `overlap[]`，加上 `OVERLAP_TRIMMED` 旗標。
- 一段完全包含另一段，視為大綱可能有誤：不自動裁切，標 `PENDING_REVIEW`。
- 空檔：`[0, 長度]` 扣掉所有段落的聯集。含有字幕的空檔建成 Gap，附上字幕原文，decision 預設 `pending`。不含字幕、而且短於緩衝加 0.5 秒的空檔直接忽略（交給靜音處理）。

### 3.6 靜音偵測與峰值（audio_scan.py）
**一次解碼同時完成兩件事**：
```
ffmpeg -nostdin -hide_banner -i SRC -map 0:a:0 -vn \
  -af "silencedetect=noise=-35dB:d=2,aresample=8000,pan=mono|c0=c0" \
  -f s16le -acodec pcm_s16le pipe:1
```
- stdout 以 64KB 為單位串流讀取，每 80 個樣本（100 個峰值／秒）取 |max|，存成 Int8。另外降採樣出 20、4、1 個／秒。2 小時約 720KB，存成 `peaks.bin`。
- stderr 解析 `silence_start:`／`silence_end:`。
- 靜音轉成 Removal：`[s.start + keep/2, s.end - keep/2]`，保留 0.5 秒的呼吸空間。如果與句子內部重疊，就裁到句間空白；裁完不足 300ms 就捨棄。
- 只改靜音參數時，只重跑 silencedetect（加 `-f null -`），結果依參數雜湊快取。

### 3.7 關鍵影格與 copy 模式的實際切點（keyframes.py＋plan.py）
- 取得關鍵影格：`ffprobe -v error -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0 SRC`，篩選 flags 含 `K` 的封包。只讀封包、不解碼，結果快取。同時算出 GOP 的最大值和中位數，在報告裡顯示。
- **copy 模式的規劃**（plan.py）：
  1. 每個 piece 的實際起點 = 不大於規劃起點的最大關鍵影格 kf。如果 kf 早於前一句的 end（代表開頭會帶到上一句的尾巴），標 `COPY_LEADIN_SPEECH`，並記錄長度。
  2. 同一支輸出中，如果 `kf(a[i+1]) < b[i]`，表示兩段之間找不到關鍵影格，硬切會造成內容重複。此時**把兩段合併**，該 Removal 記為「copy 模式未生效」，數量顯示在 RenderSpec.warnings 和 GUI 上。
  3. `expected_duration_ms` 以調整後的 pieces 計算。
- **渲染後量測**（render.py）：每個 piece 切完後用 ffprobe 讀取實際的 start_time 和 duration，字幕時間依**實測值**重新計算。這比單純推算更可靠。
- 重新編碼模式不需要調整，切點精準到影格。

### 3.8 字幕重新計時（retime.py）
輸出時間軸上第 i 段的偏移 o_i = 前面各段實測長度的總和。對每個和 [a_i, b_i] 有交集的 cue：
`new_start = max(c.start, a_i) - a_i + o_i`，`new_end = min(c.end, b_i) - a_i + o_i`。
截斷後短於 `min_cue_keep_ms`（300ms）就捨棄。保證任何 cue 都不會跨到下一段。錯字修正會在這一步之前套用（只套 `decision=fixed` 的項目）。

### 3.9 課程標題字軌（titles.py）
- 每個 piece 帶有 labels（主軸、單元、細項）。依勾選的層級組成每一行：課程名稱＋日期（只在影片開頭）、主軸「01 法服與派別規範」、單元「第一單元：…」、細項。多行以換行合併成一則字幕。
- 標籤組合一變就開新的一則。`persist` 模式持續到下一次變化；`first_n` 模式顯示 min(N, 該段長度)。
- 主軸短片強制包含「主軸＋當下的原單元」兩行（需求 6.1）。

### 3.10 渲染（render.py）
所有指令都加 `-nostdin -hide_banner -progress pipe:1 -nostats`，確切參數以 T02 的驗證結果為準。

- **copy 片段**：
  ```
  ffmpeg -ss {kf_s} -i SRC -t {dur_s} -map 0:v:0 -map 0:a:0 -c copy \
    -avoid_negative_ts make_zero -map_metadata -1 work/p001.mp4
  ```
  如果來源音訊不能放進 mp4（例如 mov 裡的 PCM），改成 `-c:a aac -b:a 192k`，視訊仍維持 copy。
- **重新編碼片段**：
  ```
  ffmpeg -ss {start_s} -i SRC -t {dur_s} -map 0:v:0 -map 0:a:0 \
    -c:v h264_videotoolbox -b:v {約來源位元率} -pix_fmt yuv420p \
    -c:a aac -b:a 192k -ar 48000 -ac 2 work/p001.mp4
  ```
  失敗時改用 `-c:v libx264 -preset veryfast -crf 20`。所有片段參數相同，之後才能用 copy 串接。
- **串接＋封裝字幕**（一次完成）：
  ```
  ffmpeg -f concat -safe 0 -i work/list.txt -i work/title.srt -i work/speech.srt \
    -map 0:v -map 0:a -map 1:0 -map 2:0 -c:v copy -c:a copy -c:s mov_text \
    -metadata:s:s:0 language=zho -metadata:s:s:0 handler_name=課程標題 -metadata:s:s:0 title=課程標題 \
    -metadata:s:s:1 language=zho -metadata:s:s:1 handler_name=口語逐字稿 -metadata:s:s:1 title=口語逐字稿 \
    -disposition:s:0 0 -disposition:s:1 0 -movflags +faststart OUT.mp4
  ```
  只有一個 piece 時跳過 concat。
- **語言標籤（已在容器內實測）**：ffmpeg 的 mp4 muxer 只接受 ISO-639-2 三碼。`language=zho` 會正確寫入，`language=zh-Hant` 會**被丟掉，變成 und**。mp4 的 `elng`（BCP-47）延伸語言框 ffmpeg 不會寫。字軌名稱實際寫在 `handler_name`，ffprobe 可以讀到「課程標題」「口語逐字稿」；`title` 在 mp4 模式不會另外存。所以兩條字軌都標 `zho`，以 handler_name 區分。QuickTime 實際怎麼顯示，由 T02 和 T50 在 Mac 上確認（見第 12 節的 R3）。
- **外掛字幕**：`<stem>.標題.srt`、`<stem>.逐字.srt`，UTF-8，`\r\n` 換行。是否加 BOM 依剪映匯入測試的結果決定，可以設定。
- **ASS**：`<stem>.ass`，一個檔案內有兩種樣式：Title（Alignment 8，在上方）、Speech（Alignment 2，在下方），字型 PingFang TC，PlayRes 等於影片解析度。換行轉成 `\N`，跳脫 `{}`。
- **進度**：解析 `out_time_us`。總進度 = 已完成片段的長度加上目前片段的 out_time，再除以總長度。ETA 用滑動平均的 speed 計算。
- **時間預估**：每支來源影片用重新編碼跑一次 10 秒的基準測試並快取，得到 speed 倍數。預估 = 總長度 / speed ＋ 每段固定成本，在開始前顯示。
- **取消**：CancelToken。runner 每 200ms 檢查一次，收到取消就 `terminate()`，3 秒後還沒結束就 `kill()`，然後刪除未完成的輸出和 `.work/`。
- **輸出後驗證**：用 ffprobe 讀取輸出長度，和 expected 比較。copy 模式容許 ±2 秒，重新編碼容許 ±1 影格。超出就標成失敗或警告。

### 3.11 檔名淨化（naming.py）
- 先 NFC 正規化。
- 保留 Unicode 類別 L*（中英文字）、N*（數字），以及空格、`_`、`-`、`.`。
- 分隔類符號（`：｜／/\:`、`、`）換成 `_`。括號、引號和其他符號直接刪除。
- 連續的 `_` 或空格合併成一個；去掉頭尾的 `._ `。
- 長度上限 180 bytes（UTF-8），要預留 `.逐字.srt` 的空間。同一資料夾內重名就加 `_2`。
- 範例：`第一單元：法師正統法服與東南亞小法發展現況` → `01_第一單元_法師正統法服與東南亞小法發展現況`。
- 預設輸出結構（待確認 Q9）：
  ```
  <影片名>_剪輯輸出/
    單元/01_第一單元_….mp4  .標題.srt  .逐字.srt  (.ass)
    主軸/主軸01_法服與派別規範.mp4 …
    <影片名>_精簡版.mp4 …   <影片名>_重點精華.mp4 …
    學生版/…（剪掉模式時才有）
    chapters.txt  report.md  cutlist.json  cutlist.csv  project.smartcut.json
    .work/（暫存，完成後刪除）
  ```

### 3.12 HTTP Range 串流（server/media.py）
Starlette 0.39 起 FileResponse 支援 Range。T24 先用測試確認；如果版本不符，就自己寫約 50 行的 handler：解析 `bytes=a-b`，回 206、`Content-Range`、`Accept-Ranges: bytes`，以 1MB 為單位串流。只提供專案登記過的影片路徑。
- mkv 或瀏覽器不支援的容器：產生「預覽代理檔」`-c copy` remux 成 mp4，存在快取，速度很快。編碼本身也不支援時，才轉成 540p 代理檔（需要時間，GUI 會提示）。

### 3.13 背景工作（server/jobs.py）
- JobManager 用 ThreadPoolExecutor：分析類工作可以並行 2 個，渲染類一次只跑 1 個（ffmpeg 本身已經多執行緒）。
- 狀態全部在記憶體，完成後摘要寫入專案檔的 `last_render`。
- 分析工作的步驟與權重：probe 2%、解析大綱 3%、SRT 2%、關鍵影格 20%、音訊掃描 60%、建立剪輯清單 13%。

### 3.14 本機安全
- 只綁 `127.0.0.1`。
- 啟動時產生隨機 token，放在開啟的網址上，之後存成 cookie。每個 API 都檢查 token。
- 檢查 Host 必須是 `127.0.0.1:<port>` 或 `localhost:<port>`，防 DNS rebinding。
- 檔案相關端點只接受專案內的路徑，或由原生對話框剛回傳的路徑。

---

## 4. 語意判斷策略（5.3 內容比對、5.4 口誤／離題、6.2 錯字）

**總原則：工具不自己猜。** 任何判斷都只產生「標記」或「建議」，不會自動移動切點，也不會自動改字。證據不足時顯示「未判斷」；只有證據明確不符時才標「待確認」。

### 4.1 三條路徑
| 路徑 | 何時用 | 資料去向 |
|---|---|---|
| A. 內建啟發式（預設，全本機） | 每次分析自動執行 | 不離開本機 |
| B. 匯出提示 → 在 Claude Code 分析 → 匯入 JSON | 想要語意判斷、又想在 Claude Code 對話中逐步檢查 | 透過 Claude Code 送到 Anthropic |
| C. 選用的 Claude API 呼叫（opt-in） | 想在 GUI 按一個鍵完成 | 透過 API 送到 Anthropic |

注意：課程含有學生版刻意省略的危險操作細節。B、C 兩條路都會把字幕文字送到 Anthropic，需要你自己決定要不要用（Q7）。預設只有 A。

### 4.2 A：啟發式
- **正規化**：NFKC、去標點和空白，並依 `glossary.tsv` 把同義詞展開成同一組。例如「擲杯＝跋杯＝博杯＝卜杯」、台語與口語的詞對照到書面語。詞庫可以在 GUI 編輯，會隨使用逐漸累積。
- **比對分數**：從大綱細項（標題＋描述＋單元核心）抽出關鍵詞，也就是在大綱中出現、不是停用詞的 2 到 4 字詞。計算 (a) 關鍵詞在該段字幕的命中率，(b) 字元 bigram 的包含率。
- **判定**：
  - 分數高 → `match`。
  - 分數低、段落長度超過 30 秒，**而且**這些關鍵詞在其他時間明顯集中出現（找得到更好的位置）→ `mismatch_suspect`，加上 `PENDING_REVIEW`，並附上「最佳匹配位置」作為證據。
  - 其他情況 → `unknown`（灰色「未判斷」，不打擾使用者）。
  - 門檻在 T50 用真實樣本校正。
- **口誤重來／重複**（disfluency.py）：
  - 相鄰兩句間隔不到 3 秒，前一句正規化後是後一句的前綴，或 bigram Jaccard ≥ 0.6 → 建議刪除前一句，原因「口誤重來」。
  - 15 秒內出現相同的句子 → 「重複」。
  - 刪除範圍一律對齊到句子邊界。
- **離題／設備調整**：關鍵字清單可以設定，預設包含 開燈、關燈、麥克風、聽得到、聽得見、有沒有聲音、等一下、稍等、投影、電腦、測試、喂。命中後產生低信心建議，必須人工確認。
- **錯字候選**（typos.py）：
  1. `typo_dict.tsv` 錯字詞庫命中，信心高。GUI 修正時可以勾「加入詞庫」，詞庫會越用越準。
  2. **貼近大綱詞彙**：SRT 中和大綱專有名詞同長度、只差一個字，而且那個字不在大綱詞彙裡的子串，例如「法符」→「法服？」，信心中等。
  3. 限制：沒有語音資料，也不重新辨識，所以**台語同音字的召回率有限**。這一點要明白說清楚，靠詞庫累積和 LLM 路徑補強。
  4. 未經確認一律保留原字（需求 6.2）。
- **未審核的預設政策**：靜音預設套用；口誤、重複、離題、空檔未審核時預設保留。可以在設定改成「未審核一律套用」。報告會列出所有未審核項目。

### 4.3 B：匯出提示／匯入 JSON（Claude Code 內分析）
```
smartcut llm-export project.smartcut.json --task match|typos|disfluency|highlights --out llm/
#  產生 llm/<task>_prompt.md（指示＋輸出 JSON Schema＋規則：必須引用 cue id 作為證據、
#  不確定時回傳 "unknown"、不得改寫原文）與 llm/<task>_input.json（依單元分塊的資料）
# 在 Claude Code：「讀 llm/match_prompt.md，依指示分析 llm/match_input.json，寫出 llm/match_result.json」
smartcut llm-import project.smartcut.json llm/match_result.json
```
- 匯入時逐筆依 schema 驗證：不認得的 ID、超出範圍的時間、沒有附證據的項目都會被拒絕，並列出原因。
- 通過的項目變成 Suggestion（狀態 open），在 GUI 標成「LLM 建議」，接受後才生效。使用者改過（locked）的項目永遠不會被覆寫。

### 4.4 C：選用 API 呼叫
- 用 `pip install 'smartcut[llm]'` 安裝。金鑰從環境變數 `ANTHROPIC_API_KEY` 讀取（或官方 SDK 支援的其他憑證來源），沒有金鑰時 GUI 按鈕停用。
- 和 B 共用同一份 bundle 和 schema。使用官方 `anthropic` Python SDK 的 structured outputs（`output_config.format`，或 `client.messages.parse()`）。
- 模型可以設定，預設 `claude-opus-5-6`（這個模型需要 30 天資料保留，零資料保留的組織要改用 `claude-opus-5-5`）。effort 預設 medium，以單元為單位串流呼叫。
- 必須檢查 `stop_reason`：遇到 `refusal`（並啟用 server-side fallbacks）或 `schema_enforcement_failed` 時，該單元結果記為「未判斷」，不重試猜測。
- 背景 Job 執行，可以取消。GUI 會顯示將送出的字元數，讓使用者確認後才送出。

---

## 5. GUI 畫面草圖

共用頂列：`[專案] [大綱與選用] [時間軸] [精華] [字幕] [輸出]`，右側顯示專案名稱、儲存狀態、未處理的待確認數量。

### 5.1 專案頁
```
┌ smartcut ─[專案]─大綱與選用─時間軸─精華─字幕─輸出──────── 2026-12-21 小法課程  已儲存  待確認 7 ┐
│ ■ 新增 / 編輯專案                                                                             │
│  影片    [/Users/me/課程/1221課程.mp4                     ] [選擇…]  1.42 GB  2:13:05  1080p30 h264/aac │
│  逐字稿  [/Users/me/課程/1221課程.srt                     ] [選擇…]  1,832 句  UTF-8         │
│  大綱    [/Users/me/課程/2026-12-21小法課程內容_心智圖….docx] [選擇…]  10 單元 / 7 主軸        │
│  輸出到  [/Users/me/課程/1221課程_剪輯輸出/                 ] [選擇…]                          │
│  ┌──────────────────────────────────────────────────────────────────────────────────┐   │
│  │   把 SRT / docx 拖到這裡；影片請按「選擇…」或貼上路徑（瀏覽器限制）                  │   │
│  └──────────────────────────────────────────────────────────────────────────────────┘   │
│  [ 建立專案並分析 ]   [ 重新分析（保留我的修改） ]                                           │
│  分析中 ▓▓▓▓▓▓▓▓▓░░░░░ 64%  音訊掃描（波形＋靜音）  剩餘約 0:40   [取消]                       │
│                                                                                              │
│ ■ 最近專案                                                                                    │
│  2026-12-21 小法課程   …/1221課程_剪輯輸出/project.smartcut.json   12/24 10:03   [開啟]       │
│  2026-12-14 小法課程   …/1214課程_剪輯輸出/project.smartcut.json   12/17 21:40   [開啟]       │
│                                                                                              │
│ ■ 環境   ffmpeg 7.1 [OK]   ffprobe [OK]   h264_videotoolbox [OK]   libx264 [OK]               │
│ ■ 解析警告 (3)  ▸ 第 5 單元細項 3 找不到時間   ▸ 主軸 06 時間與單元範圍不一致  ▸ …             │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.2 大綱樹／內容選用
```
┌ 大綱與選用 ──────────────────────────────────────────────────────────────────────────────────┐
│ 檢視：(•) 單元→細項  ( ) 主軸→單元        篩選：[ ]待確認 [ ]學生版編註 [ ]重疊 [ ]空檔           │
│ ┌ 樹狀結構 ──────────────────────────────── 單元 主軸 精簡 精華 ┐┌ 節點詳情 ─────────────────────┐│
│ │ ▾ 小法課程｜學習心智圖大綱  2026/12/21                         ││ U01-01 正規法服組成             ││
│ │ ▾ 第一單元：法師正統法服與東南亞…  00:00:00–00:05:40 5:40      ││ 時間（可編輯）：                ││
│ │    [x] 1 正規法服組成  0:37+0:42  學生版        [x] [x] [x] [x] ││  [00:00:00]–[00:00:37]  [刪]   ││
│ │    [x] 2 東南亞現況    1:15       重疊          [x] [x] [x] [ ] ││  [00:02:20]–[00:03:02]  [刪]   ││
│ │    [x] 3 …            待確認                    [x] [x] [ ] [ ] ││  [+ 新增時間段]                 ││
│ │  ▸ 第二單元：…                                                  ││ 原文：1. 正規法服組成（00:00:00 ││
│ │  ▸ …                                                            ││  --00:00:37、00:02:20--…）：…  ││
│ │  ◇ 空檔 00:05:40–00:06:12（含 9 句字幕）  [併入前段▾]             ││ 學生版編註：［學生版編註：…］   ││
│ │  ◇ 重疊 第六/七單元 00:19:51–00:19:53 → 判給第六單元              ││ 比對：未判斷  分數 0.31        ││
│ └────────────────────────────────────────────────────────────────┘│ 字幕摘錄：「這個法服喔…」       ││
│                                                                    │ [播放此段] [標記已確認]         ││
│ 預估長度  單元短片 10 支 共 1:58:20 │ 主軸短片 7 支 共 1:41:05 │      └────────────────────────────┘│
│          精簡版 1:36:40 │ 精華 候選 10:30 / 目標 7:00                                            │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.3 時間軸＋剪輯清單
```
┌ 時間軸 ─ 目前輸出：[精簡版 ▾] ─────────────────────────────────────────────────────────────────┐
│ ┌──────────── 影片播放器（Range 串流）────────────┐  ┌ 字幕預覽（不燒錄）────────────────────┐ │
│ │                                                  │  │ 標題：第一單元：法師正統法服…         │ │
│ │                    ▶ 00:02:31.4                  │  │       正規法服組成                    │ │
│ │                                                  │  │ 逐字：這個法服喔，正規的要有…         │ │
│ └──────────────────────────────────────────────────┘  └───────────────────────────────────────┘ │
│ 縮放 [－]━━●━━━[＋]  00:00 ────────── 00:05 ────────── 00:10 ────────── 00:15 ───────────     │
│ 波形  ▁▃▅▇▅▃▁ ▁▂▅▇█▇▅▂▁   ▁▃▆▇▆▃▁▁▁▁▁▁▃▅▇▇▅▃▁ ▁▂▃▅▃▂▁                                        │
│ 區段  [██保留 U01-01██][░刪除 靜音░][▒待確認▒][▓空檔▓][██保留 U01-02████]                    │
│ 切點  [◀句] [-1s] [-0.1s]  起 00:02:20.000  [+0.1s] [+1s] [句▶]   終 00:03:02.500  [吸附 ✓]   │
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ 篩選 [全部▾] [ ]只看待確認 [ ]只看刪除 單元[全部▾]                    快捷鍵 空白 K D ← →    │
│ #   主軸 單元 細項          大綱時間            吸附後               長度  動作  原因    字幕摘要 │
│ S01 01   一   正規法服組成  00:00:00–00:00:37   00:00:00.0–00:00:37.9 0:38 保留  -       這個法服…│
│ R07 -    一   -             -                   00:00:41.2–00:00:44.0 0:03 刪除  靜音    (無)     │
│ R08 -    一   -             -                   00:01:03.1–00:01:06.0 0:03 待確認 口誤重來 「這個…這個…」│
│ G01 -    -    -             (空檔)              00:05:40.0–00:06:12.3 0:32 待定  空檔    開燈一下…│
│ …（虛擬捲動，可容納數千列）                                                                    │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.4 精華挑選
```
┌ 精華 ─ 目標 [7:00] (範圍 5:00–10:00)   已選 6:42  差距 -0:18  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓░  ─────────────────┐
│ [重新產生候選]  [用 LLM 建議候選…]                                                             │
│ ≡ 選  單元  細項           起訖                    長度  分數 理由                    預覽     │
│ ≡ [x] 一    正規法服組成   00:00:03.1–00:00:41.0   0:38  0.82 涵蓋單元核心「法服…」   [▶]      │
│ ≡ [x] 二    …              00:07:12.0–00:08:05.5   0:53  0.77 細項標題關鍵詞 4/5      [▶]      │
│ ≡ [ ] 二    …              00:09:40.2–00:10:21.0   0:41  0.61 …                       [▶]      │
│ ≡ [x] 三    …              …                                                                  │
│  ▸ 選取列：起 [◀句][-0.1][+0.1][句▶]  終 [◀句][-0.1][+0.1][句▶]  （拖曳 ≡ 排序）                │
│ 每單元覆蓋：一 ●  二 ●  三 ●  四 ○  五 ●  六 ●  七 ○  八 ●  九 ●  十 ●                         │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.5 字幕設定
```
┌ 字幕 ────────────────────────────────────────────────────────────────────────────────────────┐
│ ■ 字軌一「課程標題」                                                                          │
│   顯示層級  [x] 課程名稱＋日期（開頭）  [ ] 學習主軸  [x] 單元  [x] 細項                       │
│   顯示方式  ( ) 整段持續   (•) 段落開始時顯示 [5] 秒                                           │
│   ※ 主軸短片一律顯示「主軸＋當下原單元」                                                      │
│ ■ 字軌二「口語逐字稿」 錯字候選 (23)   篩選 [待處理▾]                                          │
│   句號   時間       原文片段            建議      來源       動作                              │
│   C0112  00:07:15  …穿上「法符」之後…   法服      大綱近似   [改成建議] [自行輸入…] [略過]      │
│   C0480  00:21:02  …「跋貝」的時候…     跋杯      詞庫       [改成建議] [自行輸入…] [略過] [x]加入詞庫│
│ ■ 輸出格式  [x] 外掛 SRT（必選）  [x] 封裝進 mp4（mov_text，zho）  [ ] ASS（標題在上、逐字在下） │
│ ■ 預覽  輸出 [第一單元 ▾]  片段 [U01-01 ▾]  [▶ 在播放器預覽兩條字軌]                           │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.6 輸出設定與執行
```
┌ 輸出 ────────────────────────────────────────────────────────────────────────────────────────┐
│ 成品            輸出  編碼                   數量  總長度   預估時間                           │
│ 單元短片        [x]   [copy ▾]               10    1:58:20  ~2 分                              │
│ 主軸短片        [x]   [copy ▾]               7     1:41:05  ~2 分                              │
│ 精簡版          [x]   [copy ▾]  ⚠ 12 處刪除因關鍵影格無法生效，建議改重新編碼                 │
│ 重點精華        [x]   [重新編碼 ▾] videotoolbox 1     6:42     ~1 分 30 秒                     │
│ 學生版編註  (•) 只標記  ( ) 剪掉（另出學生版）  ( ) 逐一決定 [設定 3 處…]                      │
│ 參數  靜音 [-35] dB [2.0] 秒 保留 [0.5] 秒   緩衝 前 [0.3] 後 [0.5] 秒   [重新套用]             │
│ 檔名預覽（可編輯）                                                                             │
│  單元/[01_第一單元_法師正統法服與東南亞小法發展現況].mp4   .標題.srt  .逐字.srt                │
│  …                                                                                            │
│ [x] 我已檢查剪輯清單（待確認 7 項將依預設政策處理並列入報告）   [ 確認並開始輸出 ]              │
│ 進度                                                                                           │
│  01_第一單元_…mp4   ▓▓▓▓▓▓▓▓▓▓ 完成   5:41   312 MB                                           │
│  02_第二單元_…mp4   ▓▓▓▓▓░░░░░ 52%    剩餘 0:12                                    [取消全部]  │
│ 結果  完成 9 / 失敗 0 / 取消 0                       [在 Finder 開啟輸出資料夾]  [開啟 report.md] │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 6. 任務拆解

規模：**S** 約 300 行以內、半個 session；**M** 300–800 行、一個 session；**L** 800–1500 行、一個長 session（必要時再拆）。

**共同規則**
- 每個任務只能修改「擁有檔案」列出的檔案，以及自己的測試檔。
- `core/models.py`、`docs/api.md`、`web/js/store.js`、`web/js/api.js` 是共用契約，改動要寫進 `docs/contracts-changelog.md`，由協調者合併並遞增 `CONTRACT_VERSION`。
- 每個任務在獨立分支或 worktree 進行，合併前必須通過 `pytest` 和自己的驗收項目。

### 6.0 模型分配

依任務的難易度、判斷力需求和出錯代價，把任務分配給三種模型；三者的 reasoning effort 都設為 high。

| 模型 | 任務數 | 分配原則 |
|---|---|---|
| **Opus（high）** | 9 | 契約設計、L 級整合、關鍵路徑、語意判斷、需要判讀實測結果或用真實樣本校正的任務 |
| **Sonnet（high）** | 14 | 規格完整的 M 級核心模組、前端架構與互動較多的畫面、測試實作 |
| **Haiku（high）** | 6 | S 級、介面和驗收都已寫死的任務（表單、匯出、文件、小模組） |

**升級規則**
- Haiku 任務連續 2 次沒通過自己的驗收項目，就改派 Sonnet（high）重做。
- Sonnet 任務如果需要改動共用契約，或連續 2 次沒通過驗收，就交給 Opus（high）處理。
- 所有修改共用契約（`core/models.py`、`docs/api.md`、`web/js/store.js`、`web/js/api.js`）的合併，都由 Opus（high）擔任協調者審核。

**派工方式**：每個任務開一個獨立的 session 或 subagent，並在呼叫時指定模型和 effort。例如 Agent 工具傳 `model: "haiku"`、`effort: "high"`，`isolation: "worktree"`。prompt 包含該任務的整節內容、擁有檔案和驗收標準。

| Wave | 任務 | 名稱 | 規模 | 模型 | 理由 |
|---|---|---|---|---|---|
| 0 | T00 | 專案骨架與資料契約 | M | **Opus（high）** | 所有平行任務共用的契約，設計錯誤代價最高 |
| 0 | T01 | 合成測試資料產生器 | M | **Sonnet（high）** | 規格明確但細節多（追蹤修訂 XML、lavfi 音頻排程） |
| 0 | T02 | ffmpeg | M | **Opus（high）** | 要判讀 ffmpeg 實測行為、權衡做法並寫成結論 |
| 1 | T10 | 大綱 | L | **Opus（high）** | 格式寬鬆、docx 結構未知，需要判斷力與防禦性設計 |
| 1 | T11 | SRT、吸附、區間運算、重新計時 | M | **Sonnet（high）** | 純函式＋property test，規格完整 |
| 1 | T12 | 媒體層（ffmpeg | M | **Sonnet（high）** | ffmpeg 封裝與取消，模式常見 |
| 1 | T13 | 字幕輸出、標題字軌、命名、章節 | M | **Sonnet（high）** | 規則明確的文字產物 |
| 1 | T14 | 文字啟發式（比對、口誤、離題、錯字） | M | **Opus（high）** | 中文／台語口語與書面語的語意判斷，最需要語言判斷力 |
| 1 | T15 | LLM | M | **Sonnet（high）** | schema 驗證與 SDK 串接，模式明確 |
| 1 | T16 | 前端殼層與 | M | **Sonnet（high）** | 前端架構與事件契約，影響 7 個畫面 |
| 1 | T17 | 專案檔存取與最近清單 | S | **Haiku（high）** | 小、規格完整、測試明確 |
| 2 | T20 | 剪輯清單建構器 | L | **Opus（high）** | L 級、整合多個模組，含重新分析合併與 locked 邏輯 |
| 2 | T21 | 輸出規劃器 | M | **Sonnet（high）** | 關鍵影格調整有細節，但規則已在第 3.7 節定好 |
| 2 | T22 | 精華候選產生 | S | **Sonnet（high）** | 評分與窗格演算法，規模小但需要判斷 |
| 2 | T23 | 渲染器 | L | **Opus（high）** | L 級、位於關鍵路徑、A/V 同步與封裝最容易出錯 |
| 2 | T24 | 後端伺服器 | M | **Sonnet（high）** | FastAPI 端點、Range、Job，模式常見 |
| 2 | T25 | 匯出與報告 | S | **Haiku（high）** | 欄位固定的匯出與報告 |
| 2 | T31 | GUI：專案頁 | S | **Haiku（high）** | 表單與進度條，S 級 |
| 2 | T32 | GUI：大綱樹／內容選用 | M | **Sonnet（high）** | 樹狀勾選＋即時預估＋編輯，互動較多 |
| 2 | T33 | GUI：播放器＋波形時間軸 | L | **Sonnet（high）** | L 級、效能要求高（2 小時、2000 區段） |
| 2 | T34 | GUI：剪輯清單表格＋篩選＋快捷鍵 | M | **Sonnet（high）** | 虛擬捲動與快捷鍵狀態 |
| 2 | T35 | GUI：精華挑選 | M | **Haiku（high）** | 清單、勾選、拖曳排序，規格明確 |
| 2 | T36 | GUI：字幕設定與錯字 | S | **Haiku（high）** | 設定表單與錯字表，S 級 |
| 2 | T37 | GUI：輸出設定與執行 | M | **Sonnet（high）** | 確認 hash 與 Job 流程，有防呆邏輯 |
| 3 | T30 | 管線協調與 | M | **Opus（high）** | 串接全部模組，位於關鍵路徑，要處理契約落差 |
| 3 | T40 | GUI | M | **Opus（high）** | 跨畫面整合與除錯，需要全局判斷 |
| 3 | T41 | 端到端自動驗收測試 | M | **Sonnet（high）** | 測試規格已在第 8 節定好 |
| 3 | T51 | 使用文件 | S | **Haiku（high）** | 文件撰寫 |
| 4 | T50 | Mac | M | **Opus（high）** | 用真實樣本校正門檻、修解析器，需要判斷與你協作 |

### Wave 0：凍結契約（3 個任務並行）

#### T00 專案骨架與資料契約　［M］　【Opus（high）】
- **目標**：建立套件骨架，凍結第 2 節的所有資料契約與 API。
- **範圍內**：pyproject（依賴、entry point、`[llm]` extra）；`core/models.py`（第 2 節全部型別、enum、預設值）；`core/timecode.py`；所有 core／server 模組的**函式簽名 stub**（docstring 寫明行為、`raise NotImplementedError`）；`contracts/schemas/*.json` 產生腳本；`contracts/examples/project.example.json`（手寫一份完整、通過驗證的範例，給前端 mock 用）；`docs/contracts.md`、`docs/api.md`、`docs/contracts-changelog.md`；pytest 設定；`tests/unit/test_models.py`。
- **範圍外**：任何商業邏輯。
- **擁有檔案**：`pyproject.toml`、`smartcut/core/models.py`、`smartcut/core/timecode.py`、所有 stub 檔的初版、`contracts/**`、`docs/contracts*.md`、`docs/api.md`、`tests/conftest.py`。
- **依賴**：無。
- **驗收**：`pip install -e .` 成功，`smartcut --help` 列出所有子命令（stub）；example JSON 能通過 `Project.model_validate`，round-trip 後內容相同；JSON Schema 產生成功；timecode 的格式化與解析有單元測試。

#### T01 合成測試資料產生器　［M］　【Sonnet（high）】
- **目標**：在拿到真實樣本前，提供可重現的 docx、SRT、影片與標準答案。
- **範圍內**：`tests/fixtures/gen/make_outline_docx.py`（python-docx 產生：10 單元、7 主軸、心智圖表格含合併儲存格、主軸 01 對應單元一、四、九的三段時間、細項多段時間用頓號分隔、en dash 前後空白、全形括號、`｜`、自動編號細項、追蹤修訂的 `w:ins`/`w:del`、學生版編註、第六／七單元重疊 00:19:51–00:19:53、刻意留空檔、區塊 C 含原稿複查時間疑點）；`make_srt.py`（依腳本產生 cue，含口誤重來、重複句、「開燈」「麥克風」、近似錯字「法符」）；`make_video.py`（呼叫 ffmpeg lavfi：testsrc2 畫面，每個 cue 對應一段固定頻率的音頻，cue 之間靜音，並插入 >2 秒的長靜音；輸出 GOP 1 秒和 GOP 8 秒兩種 mp4，以及 mov(PCM)、mkv 變體；預設 35 分鐘 640x360，另有 `--long 2h --hd` 給效能測試用）；`tests/fixtures/expected/*.json`（自訂的簡單格式，不依賴 models.py）。
- **範圍外**：解析器本身；把大型產物提交進 repo（只提交產生器，產物放在 `.fixtures_cache/`）。
- **擁有檔案**：`tests/fixtures/**`。
- **依賴**：無（與 T00 並行）。
- **驗收**：`python tests/fixtures/gen/make_all.py` 在 Linux 和 macOS 都能產生全部檔案；用 Word 或 LibreOffice 開 docx 正常；ffprobe 確認 GOP 符合設定；expected 與產生內容一致（產生器自己檢查）。

#### T02 ffmpeg 技術驗證（spike）　［M，一部分需要你的 Mac］　【Opus（high）】
- **目標**：在寫 renderer 之前，確認 copy 切點、串接、字幕封裝與硬體編碼的實際行為。
- **範圍內**：`spikes/*.py` 和 `docs/spike-ffmpeg.md`，記錄下列結論：(a) `-ss` 放在輸入前＋`-c copy` 時，實際起點是否等於不大於指定時間的最大關鍵影格，`-avoid_negative_ts make_zero` 與 edit list 的影響，A/V 起點差；(b) concat demuxer：比較「逐段切出檔案再串接」和「直接在原檔用 inpoint/outpoint」兩種做法的音畫同步與誤差，選定一種；(c) 兩條 mov_text 加上 `language=zho` 和 handler_name，在 **QuickTime 與 VLC** 的顯示和切換（Mac 上做，附 5 分鐘的檢查清單給你）；(d) `h264_videotoolbox` 的可用參數（位元率或品質模式）與失敗時的退回偵測；(e) `-progress` 解析；(f) silencedetect 和峰值單次 pass 的效能；(g) 外掛 SRT 匯入剪映（UTF-8 有無 BOM、CRLF）。
- **範圍外**：正式程式碼。
- **擁有檔案**：`spikes/**`、`docs/spike-ffmpeg.md`。
- **依賴**：T01 的影片產生器（可以先自己用 lavfi 指令代替）。
- **驗收**：文件裡每一項都有「採用的指令＋實測數據＋結論」，T23 照文件實作；Mac 部分完成，或標記「等待使用者」並附上檢查清單。

### Wave 1：核心葉節點模組（8 個任務並行，只依賴 T00）

#### T10 大綱 docx 解析器　［L］　【Opus（high）】
- **目標**：docx → OutlineTree（第 3.1–3.3 節），並列出大綱層級的重疊與空檔。
- **範圍內**：`timeparse.py`、`cnnum.py`、`docx_blocks.py`（依序走訪、儲存格去重、巢狀表格、文字方塊、追蹤修訂、自動編號）、`outline_parser.py`（狀態機、warnings、outline_issues、review_notes）。
- **範圍外**：GUI 編輯、剪輯清單、SRT。
- **擁有檔案**：上述 4 個檔案；`tests/unit/test_timeparse.py`、`test_cnnum.py`、`test_outline_parser.py`。
- **介面**：`parse_time_ranges(text) -> (list[TimeRange], list[ParseWarning])`；`cn_to_int(s) -> int|None`；`iter_blocks(path) -> Iterator[Block]`；`parse_outline(path, video_duration_ms:int|None=None) -> OutlineTree`；`find_outline_issues(tree, duration_ms) -> list[OutlineIssue]`。
- **依賴**：T00；測試用 T01 的 fixture（可以先寫內嵌字串測試）。
- **驗收**：所有時間格式各至少 3 個正例和反例；中文數字 0–99；合成 docx 解析出 10 單元、7 主軸、所有細項的全部時間段（含多段），與 expected 完全相同；追蹤修訂的插入文字有讀到、刪除文字被排除；第六／七單元的重疊和設計好的空檔都出現在 outline_issues。

#### T11 SRT、吸附、區間運算、重新計時　［M］　【Sonnet（high）】
- **目標**：所有和字幕時間軸有關的純函式。
- **範圍內**：`srt.py`（讀取時自動偵測 utf-8、utf-8-sig、utf-16、cp950；容忍格式錯誤；寫出）、`snap.py`（SentenceGroup、snap_start/snap_end、緩衝、`assert_no_mid_cue`、上一句／下一句邊界查詢）、`intervals.py`（聯集、差集、交集、合併、重疊偵測）、`retime.py`（含錯字覆寫的套用）。
- **範圍外**：ffmpeg、大綱語意。
- **擁有檔案**：上述 4 個檔案與 `tests/unit/test_srt.py`、`test_snap.py`、`test_intervals.py`、`test_retime.py`。
- **介面**：`read_srt(path) -> (list[Cue], encoding)`；`write_srt(cues, path, bom=False, crlf=True)`；`build_groups(cues) -> list[SentenceGroup]`；`snap_span(span, groups, pre_ms, post_ms) -> Span`；`neighbor_boundary(t, groups, direction) -> int`；`assert_no_mid_cue(points, groups) -> list[int]`（回傳違規的點）；`retime_cues(cues, measured_pieces, min_keep_ms, overrides) -> list[Cue]`。
- **依賴**：T00。
- **驗收**：用 property test（隨機產生 cue 和 span）驗證吸附後的切點永遠不在句子中間；緩衝不吃進相鄰句；重新計時後沒有 cue 跨段、也沒有 cue 落在刪除區；cp950 與 BOM 檔案都能讀。

#### T12 媒體層（ffmpeg 封裝、probe、關鍵影格、音訊掃描、快取）　［M］　【Sonnet（high）】
- **目標**：所有和 ffmpeg／ffprobe 的互動集中在這一層，並支援進度回報和取消。
- **範圍內**：`ffbin.py`（找執行檔、檢查版本、偵測編碼器、試跑 1 秒 videotoolbox）、`probe.py`、`runner.py`（subprocess、`-progress` 解析、CancelToken、stderr 尾端保留）、`keyframes.py`、`audio_scan.py`（第 3.6 節）、`cache.py`（指紋、快取目錄）。
- **範圍外**：渲染流程、剪輯邏輯。
- **擁有檔案**：上述 6 個檔案與 `tests/integration/test_media_*.py`。
- **介面**：`find_ffmpeg() -> FFBins`；`env_report() -> dict`；`probe(path) -> MediaInfo`；`run_ffmpeg(args, total_ms, on_progress, cancel) -> RunResult`；`list_keyframes(path, cache) -> list[int]`；`scan_audio(path, silence_params, cache, on_progress, cancel) -> (PeaksFile, list[Span])`；`detect_silence(path, params, cache, …) -> list[Span]`。
- **依賴**：T00（執行參數可參考 T02 的進度，但本任務不必等 T02）。
- **驗收**：合成影片的關鍵影格與 GOP 設定一致；偵測到的靜音和產生器設計的位置相差 ≤ 50ms；峰值檔大小等於「長度×100 bytes」（誤差 1%）；取消後 2 秒內子行程結束；Python 處理 35 分鐘影片時 RSS 增加不到 100MB。

#### T13 字幕輸出、標題字軌、命名、章節　［M］　【Sonnet（high）】
- **目標**：依輸出時間軸產生各種文字產物（純函式）。
- **範圍內**：`titles.py`（第 3.9 節）、`subwriters.py`（ASS 雙樣式、SRT 寫出交給 T11 的函式）、`naming.py`（第 3.11 節、各 render key 的預設檔名與子資料夾）、`chapters.py`（YouTube 章節：第一個必須是 00:00、每章至少 10 秒、太短就合併；精簡版與原始版兩種）。
- **範圍外**：ffmpeg 呼叫。
- **擁有檔案**：上述 4 個檔案與對應的測試。
- **介面**：`build_title_cues(measured_pieces, outline, settings, product) -> list[Cue]`；`write_ass(title_cues, speech_cues, path, width, height)`；`sanitize(name) -> str`；`default_filename(spec_key, outline, video_stem) -> (subdir, stem)`；`build_chapters(measured_pieces|spans, outline) -> str`。
- **依賴**：T00。
- **驗收**：檔名淨化有 30 組以上的測試案例，含需求 7.6 的範例；persist 與 first_n 兩種模式、多層級換行合併、主軸短片強制兩行都有測試；ASS 檔可以被 `ffmpeg -i x.ass -f null -` 正常讀取。

#### T14 文字啟發式（比對、口誤、離題、錯字）　［M］　【Opus（high）】
- **目標**：第 4.2 節的所有本機判斷。
- **範圍內**：`textnorm.py`、`similarity.py`、`glossary.py`（讀寫 TSV）、`match.py`、`disfluency.py`、`typos.py`，以及預設的詞庫和關鍵字清單（`smartcut/data/*.tsv`）。
- **範圍外**：LLM、時間吸附（只能使用 T11 公開的介面）。
- **擁有檔案**：上述檔案、`smartcut/data/**`、對應的測試。
- **介面**：`judge_match(item_text, cues_in_span, all_cues, glossary) -> MatchResult`；`detect_restarts(cues, settings) -> list[Removal]`；`detect_offtopic(cues, settings) -> list[Removal]`；`find_typo_candidates(cues, outline, glossary, typo_dict) -> list[TypoCandidate]`；`extract_keyterms(outline) -> list[str]`。
- **依賴**：T00。
- **驗收**：合成 SRT 中設計的口誤、重複、離題全部被列出，誤報不超過 1 處；「法符」被列為「法服」的候選；故意錯置的段落（大綱說擲杯、字幕講別的）被判為 `mismatch_suspect`；內容無關但沒有明確證據的情況判為 `unknown`；所有輸出都附帶原因和字幕原文。

#### T15 LLM 橋接（匯出／匯入／選用 API）　［M］　【Sonnet（high）】
- **目標**：第 4.3、4.4 節。
- **範圍內**：`llm/schema.py`（各 task 的結果 JSON Schema）、`llm/bundle.py`（產生 prompt.md 與 input.json，依單元分塊）、`llm/importer.py`（驗證後轉成 Suggestion，不覆寫 locked 項目）、`llm/client.py`（延遲載入 anthropic SDK、structured outputs、處理 stop_reason、可取消）。
- **範圍外**：GUI 按鈕（屬於 T32／T35）、CLI 接線（屬於 T30）。
- **擁有檔案**：`smartcut/core/llm/**`、`tests/unit/test_llm_*.py`。
- **介面**：`export_bundle(project, cues, task, out_dir) -> list[Path]`；`import_result(project, path) -> ImportReport`；`run_task(project, cues, task, model, cancel, on_progress) -> ImportReport`。
- **依賴**：T00。
- **驗收**：用手寫的結果 JSON 匯入，包含不存在的 ID、缺少證據、時間越界等壞資料，壞的項目被拒絕並附原因；client 用 mock 測試 refusal 與 schema 失敗都回到「未判斷」；沒有安裝 anthropic 時其他功能照常運作。

#### T16 前端殼層與 mock　［M］　【Sonnet（high）】
- **目標**：讓 7 個 GUI 畫面任務可以並行開發。
- **範圍內**：`index.html`（分頁框架）、`css/app.css`（設計變數、版面）、`js/app.js`（路由、分頁切換、每個 view 的 `mount(el, ctx)`／`unmount()` 生命週期）、`js/store.js`（狀態與事件：`project:loaded`、`project:changed`、`selection:changed`、`playhead:changed`、`job:update`、`activeProduct:changed`）、`js/api.js`（真實 API）、`js/mock_api.js`（以 example JSON 模擬，網址加 `?mock=1` 啟用）、`js/host.js`、`js/util/time.js`、`components/`（toast、modal、progress、checkbox-tree 基礎元件）、vendored wavesurfer 與授權檔。
- **範圍外**：各畫面的內容。
- **擁有檔案**：上述檔案（`views/*` 除外）。
- **介面**：`docs/frontend.md` 寫明 store API、事件名稱、view 介面、CSS 命名規則（`.v-<view>-*`）。
- **依賴**：T00（API 與 example JSON）。
- **驗收**：`python -m http.server` 開啟 `?mock=1`，6 個分頁都能切換，並各顯示一個 placeholder；store 事件有簡單的瀏覽器端測試頁 `web/test.html`。

#### T17 專案檔存取與最近清單　［S］　【Haiku（high）】
- **目標**：專案檔的持久化與版本遷移。
- **範圍內**：`project_io.py`（load/save 原子寫入、`.bak`、遷移鏈、同時存絕對路徑和相對路徑、偵測輸入檔變動、`compute_confirm_hash`）、`recent.py`、`paths.py`。
- **範圍外**：伺服器端點。
- **擁有檔案**：上述 3 個檔案與測試。
- **介面**：`load_project(path) -> (Project, list[Warning])`；`save_project(project, path)`；`compute_confirm_hash(project) -> str`；`recent_list()`、`recent_add(path)`。
- **依賴**：T00。
- **驗收**：存檔後讀回完全相同；寫入中途被中斷不會毀損原檔；整個專案資料夾搬家後，靠相對路徑仍能找到輸入檔；對影響輸出的欄位做任何修改，hash 都會改變，修改無關欄位（例如 UI 狀態）則不變。

### Wave 2：核心整合＋GUI 畫面（最多 13 個任務並行）

#### T20 剪輯清單建構器　［L］　【Opus（high）】
- **目標**：OutlineTree＋Cues＋靜音＋啟發式結果 → Cutlist（第 3.4、3.5 節）。
- **範圍內**：`cutlist.py`：逐一細項時間段產生 Segment（沒有細項時用單元範圍）、吸附、重疊處理、空檔、Removal 彙整（靜音、口誤、離題）、學生版旗標、比對結果、Issues；**重新分析時合併**（沿用舊 ID，locked 項目不變，被刪除的節點標為孤兒）。
- **範圍外**：各輸出產品的規劃、渲染。
- **擁有檔案**：`smartcut/core/cutlist.py`、`tests/unit/test_cutlist.py`。
- **介面**：`build_cutlist(outline, cues, media, silences, settings, prev:Cutlist|None) -> Cutlist`；`apply_edit(cutlist, op) -> Cutlist`（調整切點、改決定，供伺服器使用）。
- **依賴**：T11、T14（T10 只需要 models）。
- **驗收**：用合成資料時，所有切點都通過 `assert_no_mid_cue`；第六／七單元重疊被分到一邊並註明；空檔含字幕原文；每個 Removal 都有原因和原文；手動調整後重新分析，修改仍在。

#### T21 輸出規劃器　［M］　【Sonnet（high）】
- **目標**：Project → `list[RenderSpec]`。
- **範圍內**：`plan.py`：單元短片（勾選細項時間的聯集，依時間排序，套用空檔併入決定）、主軸短片（主軸時間段依時間順序串接，標註當下所屬單元）、精簡版（全長扣掉生效的刪除）、精華（依排序）、學生版變體、copy 模式的關鍵影格調整與「刪除無法生效」的偵測（第 3.7 節）、預估長度。
- **範圍外**：實際執行 ffmpeg。
- **擁有檔案**：`smartcut/core/plan.py`、測試。
- **介面**：`plan_outputs(project, cues, keyframes) -> list[RenderSpec]`；`estimate_lengths(project) -> dict[product, ms]`（給大綱畫面即時顯示）。
- **依賴**：T11、T13（命名）。
- **驗收**：GOP 8 秒的 fixture 中，copy 模式的刪除被正確合併並產生警告；任何 RenderSpec 內的 pieces 都不重疊、依序排列；學生版「剪掉」模式確實扣除該細項的時間；大綱畫面所需的即時預估在 10 單元的資料下少於 50ms。

#### T22 精華候選產生　［S］　【Sonnet（high）】
- **目標**：第 5.5 節。
- **範圍內**：`highlights.py`：依單元長度比例分配目標，用連續句子組成 20–90 秒的候選窗，以單元核心和細項標題的相似度評分，候選總長約為目標的 1.5 倍，每段頭尾都對齊句子邊界。
- **擁有檔案**：`smartcut/core/highlights.py`、測試。
- **介面**：`build_highlight_candidates(outline, cutlist, cues, settings) -> list[HighlightCandidate]`。
- **依賴**：T11、T14。
- **驗收**：候選總長在目標的 1.4–1.6 倍之間；每個單元至少一個候選（該單元有字幕時）；頭尾都通過 `assert_no_mid_cue`。

#### T23 渲染器　［L，位於關鍵路徑］　【Opus（high）】
- **目標**：執行 RenderSpec，產出影片、字幕與封裝（第 3.10 節）。
- **範圍內**：`render.py`：建立暫存目錄、切出各片段（copy 或重新編碼）、量測實際長度、串接、重新計時逐字字軌（T11）、產生標題字軌（T13）、外掛 SRT 和 ASS、mov_text 封裝、輸出後驗證長度、清理、進度與 ETA、取消；編碼器選擇（auto → videotoolbox → libx264）；基準測試預估；來源音訊不相容時的處理。
- **範圍外**：規劃（T21）、Job 管理（T24）。
- **擁有檔案**：`smartcut/core/render.py`、`tests/integration/test_render.py`。
- **介面**：`render(spec, ctx:RenderContext, on_progress, cancel) -> RenderResult`；`estimate_render_seconds(spec, ctx) -> float`；`select_encoder(env) -> EncoderChoice`。
- **依賴**：T02（採用其結論）、T11、T12、T13。
- **驗收**：合成影片在 copy 與重新編碼兩種模式下長度誤差符合 ±2 秒／±1 影格；用 ffprobe 看得到兩條 mov_text、`language=zho`、handler_name 正確；被刪的區段沒有殘留字幕；同步測試通過（第 8 節驗收 5 的方法）；取消後不留下未完成的檔案。

#### T24 後端伺服器　［M］　【Sonnet（high）】
- **目標**：第 2.8、3.12–3.14 節。
- **範圍內**：`server/app.py`（啟動、靜態檔、開啟瀏覽器、READY 輸出）、`jobs.py`、`media.py`（Range、預覽代理檔）、`security.py`、`picker.py`（osascript；Linux 退回手動輸入）、`routes_*.py`（所有端點，分析與渲染透過注入的 `PipelineFacade` 呼叫，在 T30 完成前用 stub）、自動存檔（debounce 1 秒）。
- **範圍外**：核心演算法、前端。
- **擁有檔案**：`smartcut/server/**`、`tests/integration/test_server_*.py`。
- **依賴**：T12（峰值、probe）、T17。
- **驗收**：Range 測試（206、Content-Range、跨 chunk 邊界、超出範圍回 416）；Job 進度與取消；token 與 Host 檢查；開啟 35 分鐘專案時伺服器 RSS 小於 200MB；所有端點都有 TestClient 測試（使用 stub facade）。

#### T25 匯出與報告　［S］　【Haiku（high）】
- **目標**：第 7.5 節的 cutlist.json／csv、report.md、chapters.txt。
- **範圍內**：`csvio.py`（UTF-8 BOM、CRLF、固定欄位；匯入時依 ID 比對，只套用可編輯欄位，時間解析寬鬆，因為 Excel 可能改寫成 `1:02.5` 這類格式；產生差異報告）、`reports.py`（各段長度、刪除總時間、待確認、大綱疑點、copy 模式未生效的刪除、錯字修正數、`MID_CUE_MANUAL` 清單）。
- **擁有檔案**：`csvio.py`、`reports.py`、測試。
- **介面**：`export_csv(cutlist, outline, path)`；`import_csv(project, path) -> (Project, DiffReport)`；`write_report(project, results, path)`；`write_chapters(results, outline, path)`。
- **依賴**：T11、T13。
- **驗收**：CSV 經過「匯出 → 模擬 Excel 改寫時間格式 → 匯入」後結果正確；非法的修改被列出並拒絕；report.md 包含上述所有區段。

#### T31 GUI：專案頁　［S］　【Haiku（high）】
- **範圍內**：`views/project.js`、`css/views/project.css`：輸入路徑、選檔按鈕、SRT／docx 拖放上傳、建立／開啟／重新分析、分析進度與取消、最近專案、環境檢查、解析警告。
- **依賴**：T16。　**驗收**：在 mock 模式下完整操作；進度條會更新；取消按鈕會呼叫 API。

#### T32 GUI：大綱樹／內容選用　［M］　【Sonnet（high）】
- **範圍內**：`views/outline.js`：樹狀結構（主軸→單元→細項或單元→細項，兩種檢視）、四種輸出各自的勾選欄、標示（待確認、學生版、重疊、空檔）、節點詳情編輯（標題、時間段增刪改）、空檔決定、即時預估長度（呼叫 `/api/plan` 並做 debounce）、比對結果與 LLM 建議的接受／拒絕。
- **依賴**：T16。　**驗收**：勾選後 300ms 內更新預估；時間編輯會即時驗證格式；mock 資料的 10 個單元、7 個主軸都能正確顯示。

#### T33 GUI：播放器＋波形時間軸　［L］　【Sonnet（high）】
- **範圍內**：`views/timeline.js`、`components/player.js`、`components/segment_layer.js`：`<video>`（Range）、wavesurfer（`media` 綁定影片、匯入 peaks、縮放、捲動）、區段色塊層（只畫可見範圍，數量多時用自製的 canvas 或 DOM 疊層，不用 Regions 外掛）、拖曳邊緣（預設吸附）、微調按鈕、兩條字幕的即時預覽、目前輸出的切換。
- **依賴**：T16。　**驗收**：mock 2 小時加 2000 個區段時，捲動與縮放保持流暢（目標 ≥ 50fps）；點區段會讓播放器跳到該處；拖曳後透過 API 送出新的切點。

#### T34 GUI：剪輯清單表格＋篩選＋快捷鍵　［M］　【Sonnet（high）】
- **範圍內**：`views/cutlist_table.js`、`util/keyboard.js`：需求 8.3 的欄位、虛擬捲動、篩選（待確認、刪除、單元）、快捷鍵（空白、K、D、←、→）、和時間軸共用選取狀態（透過 store 事件）、批次決定。
- **依賴**：T16。　**驗收**：5000 列仍然流暢；K／D 會呼叫正確的 API（依列的類型：Segment 改勾選、Gap 改決定、Removal 改決定）；在輸入框中打字時快捷鍵不觸發。

#### T35 GUI：精華挑選　［M］　【Haiku（high）】
- **範圍內**：`views/highlights.js`：候選清單、勾選、預覽、前後切點微調、拖曳排序、總長和目標差距、各單元覆蓋情況、重新產生候選。
- **依賴**：T16。　**驗收**：排序與勾選會正確寫回；總長即時更新。

#### T36 GUI：字幕設定與錯字　［S］　【Haiku（high）】
- **範圍內**：`views/subtitles.js`：標題層級與顯示模式、錯字候選表（改成建議、自行輸入、略過、加入詞庫）、輸出格式勾選、預覽（跳到時間軸畫面並指定片段）。
- **依賴**：T16。　**驗收**：所有設定寫回 API；錯字的決定在表格中即時反映。

#### T37 GUI：輸出設定與執行　［M］　【Sonnet（high）】
- **範圍內**：`views/render.js`：成品勾選、編碼模式、copy 限制警告、學生版三種模式（逐一決定時開啟對話框）、參數設定、可編輯的檔名預覽、確認核取方塊（含未處理項目摘要）、每支影片的進度與 ETA、取消、結果列表、在 Finder 開啟。
- **依賴**：T16。　**驗收**：未勾確認時無法開始；hash 不一致時要求重新確認；mock Job 的進度和取消流程完整。

### Wave 3：整合

#### T30 管線協調與 CLI　［M，位於關鍵路徑］　【Opus（high）】
- **目標**：把所有核心模組串起來，讓 CLI 能跑完整個流程，並把伺服器接上真實的管線。
- **範圍內**：`pipeline.py`（`analyze(project, on_progress, cancel)`、`render_all(project, keys, …)`、`PipelineFacade` 實作）；`cli.py`：`gui`、`serve [--port --no-browser]`、`analyze 影片 --srt --outline [--out]`、`render 專案檔 [--only key…] [--yes]`（沒有確認時印出摘要並詢問 y/N，`--yes` 讓批次處理略過詢問，但會記錄確認時間）、`check`、`export-csv`、`import-csv`、`llm-export`、`llm-import`、`llm-run`。
- **擁有檔案**：`pipeline.py`、`cli.py`、`server/app.py` 中注入 facade 的那一行、`tests/integration/test_pipeline.py`。
- **依賴**：T10、T12、T15、T17、T20、T21、T22、T23、T24、T25。
- **驗收**：用合成資料執行 `smartcut analyze … && smartcut render … --yes`，產出全部成品；`smartcut check` 在沒有 ffmpeg 時印出安裝說明。

#### T40 GUI 與後端整合　［M］　【Opus（high）】
- **範圍內**：關閉 mock，逐一修正 7 個畫面和真實 API 的落差；跨畫面流程（大綱勾選 → 時間軸 → 輸出）；修正 store 和 api 的契約落差（需記錄到 changelog）；`docs/manual-test.md` 手動測試清單。
- **依賴**：T30、T31–T37。
- **驗收**：照手動測試清單在合成專案上跑完整流程；修改切點和勾選後重新輸出，結果有反映修改；關閉再開啟，修改仍在。

#### T41 端到端自動驗收測試　［M］　【Sonnet（high）】
- **範圍內**：`tests/e2e/`：在合成影片上執行分析 → 程式化確認 → 渲染，自動檢查驗收 2、3、4、5、7（方法見第 8 節）；GOP 8 秒的邊界案例；mov／PCM 與 mkv 來源。
- **依賴**：T30（與 T40 並行）。
- **驗收**：`pytest tests/e2e -m e2e` 全部通過，在 Linux 容器內 10 分鐘內跑完。

#### T51 使用文件　［S］　【Haiku（high）】
- **範圍內**：README（安裝：brew ffmpeg、Python、`pipx install` 或 `uv tool install`；工作流程；CLI；LLM 選用功能；疑難排解）。
- **依賴**：T30（可以和 T40、T41 並行）。

### Wave 4：實機驗收

#### T50 Mac 實機驗收與校正（需要你參與）　［M］　【Opus（high）】
- **範圍內**：用 U1–U4 的真實樣本跑驗收 1–8；校正啟發式門檻和詞庫；QuickTime／VLC 字軌切換；剪映匯入外掛 SRT；videotoolbox 速度與畫質；2 小時、1GB 檔案的記憶體與流暢度量測（Activity Monitor：伺服器和瀏覽器分頁）；根據真實 docx 修正解析器（修改會回到 T10 的檔案，由本任務負責修補）。
- **依賴**：T40、T41（解析器部分在拿到 U1 後就可以提前做）。
- **驗收**：第 8 節的所有項目都通過，或列出明確的例外並經你同意。

---

## 7. 並行圖、依賴 DAG、關鍵路徑

### 7.1 Wave 一覽
| Wave | 可同時進行的任務〔模型〕 | 前置條件 | 備註 |
|---|---|---|---|
| 0 | T00〔Opus〕 ∥ T01〔Sonnet〕 ∥ T02〔Opus〕 | 無 | T02 的 Mac 部分可以延後補上，只有 T23 需要等它 |
| 1 | T10〔Opus〕 ∥ T11〔Sonnet〕 ∥ T12〔Sonnet〕 ∥ T13〔Sonnet〕 ∥ T14〔Opus〕 ∥ T15〔Sonnet〕 ∥ T16〔Sonnet〕 ∥ T17〔Haiku〕 | T00（T10 的完整測試需要 T01） | 8 個互不相干的葉節點模組；Opus 2、Sonnet 5、Haiku 1 |
| 2a 核心 | T20〔Opus〕 ∥ T21〔Sonnet〕 ∥ T22〔Sonnet〕 ∥ T23〔Opus〕 ∥ T24〔Sonnet〕 ∥ T25〔Haiku〕 | 各自的 Wave 1 依賴；T23 還需要 T02 | Opus 2、Sonnet 3、Haiku 1 |
| 2b GUI | T31〔Haiku〕 ∥ T32〔Sonnet〕 ∥ T33〔Sonnet〕 ∥ T34〔Sonnet〕 ∥ T35〔Haiku〕 ∥ T36〔Haiku〕 ∥ T37〔Sonnet〕 | 只需要 T16 | 用 mock 開發，不必等後端；Sonnet 4、Haiku 3 |
| 3 | T30〔Opus〕 → 然後 T40〔Opus〕 ∥ T41〔Sonnet〕 ∥ T51〔Haiku〕 | T30 需要 Wave 2 的核心任務與 T24；T40 需要 T30 和 T31–T37 | |
| 4 | T50〔Opus〕 | T40、T41 | 需要你的 Mac 與樣本 |

說明：
- 同一個 Wave 內，任務可以依依賴提早開始。例如 T11 和 T14 一完成，T20 就能動工，不必等整個 Wave 1 結束。
- 如果同時能開的 session 只有 3 到 5 個，先排關鍵路徑上的任務（T12 → T23），其次是 T11、T14、T20，GUI 畫面最後排。
- 用量控制：Opus 任務集中在關鍵路徑和契約，同一時間最多開 2 到 3 個 Opus session；Haiku 任務可以大量並行。

### 7.2 依賴 DAG
```mermaid
flowchart LR
  T00 --> T10 & T11 & T12 & T13 & T14 & T15 & T16 & T17
  T01 -.fixture.-> T10
  T01 -.fixture.-> T41
  T02 --> T23
  T11 --> T20 & T21 & T22 & T23 & T25
  T14 --> T20 & T22
  T13 --> T21 & T23 & T25
  T12 --> T23 & T24
  T17 --> T24
  T16 --> T31 & T32 & T33 & T34 & T35 & T36 & T37
  T10 & T12 & T15 & T17 & T20 & T21 & T22 & T23 & T24 & T25 --> T30
  T30 --> T40 & T41 & T51
  T31 & T32 & T33 & T34 & T35 & T36 & T37 --> T40
  T40 & T41 --> T50
```

### 7.3 關鍵路徑
**T00 → T12 → T23 → T30 → T40 → T50**（T02 必須在 T23 開始前完成）。
- 規模合計約 M＋M＋L＋M＋M＋M。
- 次關鍵路徑：T00 → T11 → T20 → T30（M＋M＋L＋M），和主路徑長度接近，T20 和 T23 要同時開工。
- 縮短方法：T02 在 Wave 0 就開始；T23 可以先做重新編碼路徑（行為確定），copy 路徑等 T02 結論出來再補。

---

## 8. 驗收項目對照（需求第 9 節）

| # | 驗收項目 | 負責任務 | 測試方法 |
|---|---|---|---|
| 1 | 範例 docx 讀出 10 單元、7 主軸、每個細項的所有時間（含多段） | T10、T50 | 合成 docx：與 expected JSON 逐欄比對（自動）。真實 docx：GUI 樹狀圖逐項核對，並在 T50 把核對結果寫成真實檔案的回歸測試 |
| 2 | 大綱已知的重疊與空檔都有列出 | T10、T20、T25 | outline_issues 包含第六／七單元 00:19:51–00:19:53 以及設計好的空檔（自動）；report.md 中有這些項目（自動） |
| 3 | 所有切點都在 SRT 字幕邊界上 | T11、T20、T21、T41 | `assert_no_mid_cue` 套用到所有 Segment、Removal、Highlight 與 RenderSpec 的規劃切點（自動）；property test；copy 模式的帶入片段另外以 `COPY_LEADIN_SPEECH` 列出（說明見 R1） |
| 4 | 輸出長度與剪輯清單一致（copy ±2 秒、重新編碼 ±1 影格） | T23、T41 | 用 ffprobe 量輸出長度和 expected 比較；重新編碼另外取輸出影格的 framemd5，和來源對應時間前後一格比對（自動） |
| 5 | 字幕和畫面、語音同步；被剪掉的段落沒有殘留字幕 | T11、T23、T41 | 合成影片的每一句都對應一段音頻：在輸出上跑 silencedetect 取得聲音開始的時間，和重新計時後的 cue 起點比較，誤差 ≤ 100ms（自動）。檢查逐字 SRT 中沒有任何 cue 落在刪除區（自動） |
| 6 | QuickTime／VLC 可以看到並切換兩條字軌；外掛 SRT 能匯入剪映 | T02、T23、T50 | ffprobe 檢查字軌數、語言、handler_name（自動）；QuickTime、VLC、剪映實際操作（手動，附檢查清單） |
| 7 | GUI 修改後重新輸出有反映修改；關掉再開，修改仍在 | T17、T24、T40、T41 | API 層級：修改 → 存檔 → 重新載入 → 重新規劃，檢查 RenderSpec 有反映修改（自動）；GUI 流程照手動測試清單 |
| 8 | 1GB 以上、2 小時的影片 GUI 操作流暢、記憶體合理 | T12、T24、T33、T34、T50 | 自動：Range 回應確實是分段傳送；峰值檔約 720KB；伺服器 RSS 小於 300MB。手動（Mac）：2 小時檔案的縮放、捲動、拖曳，Activity Monitor 中瀏覽器分頁小於 1GB |

---

## 9. 測試策略摘要
- **單元測試**：每個 Wave 1 任務自己負責，以純函式為主，不需要 ffmpeg。
- **整合測試**：T12、T23、T24 需要 ffmpeg，使用 35 分鐘、640x360 的合成影片（產生約 1 分鐘）。
- **E2E 測試**：T41，用 pytest marker `e2e` 區分。
- **前端**：不引入測試框架。T16 提供 `web/test.html` 做 store 和工具函式的簡單斷言；T40 用手動測試清單。
- **CI**：本 repo 先不設，`make test` 或 `pytest -q` 即可。

---

## 10. 風險

| # | 風險 | 影響 | 對策 |
|---|---|---|---|
| R1 | copy 模式起點只能落在關鍵影格。GOP 長的時候，片頭會帶到上一句的尾巴，精簡版的很多刪除也會因為找不到關鍵影格而失效 | 驗收 3、4 的實際觀感 | 起點選擇不大於規劃起點的最大關鍵影格；失效的刪除合併並在 GUI／報告中明白列出；GUI 建議精簡版改用重新編碼（Q5） |
| R2 | copy 片段的音訊和視訊起點不同（A/V 偏移），串接後累積誤差 | 驗收 5 | T02 實測並選定做法；渲染後逐段量測，以實測值計時；E2E 同步測試 |
| R3 | mp4 的語言標籤無法寫 `zh-Hant`（已實測會被丟掉），QuickTime 可能把兩條都顯示成「中文」，不一定顯示 handler_name | 驗收 6 | 都標 `zho` 並寫 handler_name；T02／T50 在 Mac 上確認；不行時的替代方案：(a) 輸出 .mov（mov 模式會寫字軌名稱），(b) 只依賴外掛 SRT。需要你決定（Q8） |
| R4 | 剪映匯入 SRT 對 BOM、換行、空白行可能很挑 | 驗收 6 | 輸出選項可調；T50 實測後決定預設值 |
| R5 | 台語同音字錯字偵測能力有限（不做語音辨識、沒有語音特徵） | 錯字清單召回率低 | 明確告知；用錯字詞庫累積、大綱詞彙近似比對、選用 LLM 補強；永遠不自動修改 |
| R6 | 範例 docx 的實際結構未知（SmartArt 或圖片心智圖、追蹤修訂、自動編號） | 驗收 1 | 已預先處理追蹤修訂（實測 python-docx 會漏掉插入文字）、自動編號、文字方塊；如果心智圖是圖片，主軸資料要改從其他區塊取得，或在 GUI 手動輸入 → 需要 U1 |
| R7 | 2 小時影片下 wavesurfer 加上數千個區段的效能 | 驗收 8 | 峰值預先算好並分級；區段層自己畫、只畫可見範圍；T33 有效能驗收標準 |
| R8 | mkv、HEVC、PCM 音訊等來源格式，瀏覽器播不了或 mp4 裝不下 | 預覽與輸出 | 預覽代理檔；PCM 轉 AAC（視訊仍 copy） |
| R9 | VFR（手機錄影）時「±1 影格」的定義不清楚 | 驗收 4 | probe 時偵測 VFR 並警告；重新編碼保留來源時間戳 |
| R10 | 瀏覽器拿不到拖放影片的路徑 | 使用體驗 | 原生選檔對話框＋貼上路徑；日後 Electron 版解決 |
| R11 | 送 LLM 的內容包含學生版刻意省略的危險細節 | 隱私與安全 | 預設只用本機啟發式；送出前顯示資料量並要求確認 |

---

## 11. 待確認問題（請逐項回覆，或回覆「照預設」）

| # | 問題 | 預設 |
|---|---|---|
| Q1 | **單元短片的內容**用「單元標題上的時間範圍」，還是「勾選細項時間的聯集」？（例：第一單元細項 1 是 00:00:00–00:00:37 和 00:02:20–00:03:02，中間的時間屬於細項 2） | 細項時間的聯集，依時間排序；單元沒有細項時才用單元範圍 |
| Q2 | 重疊的分配規則：判給大綱範圍覆蓋較多的那段，平手判給較早的一段。可以嗎？ | 可以 |
| Q3 | 大綱空檔未決定時：精簡版保留、章節短片不納入？ | 是 |
| Q4 | 口誤、重複、離題未審核時：精簡版**保留**（要你按 D 才刪）；長靜音自動刪除？ | 是 |
| Q5 | 精簡版預設 copy（需求寫的）。但刪除點很多，GOP 長時許多刪除會失效。要不要改成預設重新編碼？ | 依需求維持 copy，但當失效的刪除超過 10% 時 GUI 會提示 |
| Q6 | 學生版「剪掉」模式：另外輸出一套加上 `_學生版` 的檔案，還是取代一般版？ | 另外輸出到 `學生版/` 子資料夾 |
| Q7 | 是否允許把字幕文字送到 Claude（路徑 B 或 C）？要不要預設停用 C？ | B 可用；C 預設停用，需要手動開啟並設定金鑰 |
| Q8 | 如果 QuickTime 無法區分兩條字軌的名稱，可以接受改輸出 .mov，或只依賴外掛 SRT 嗎？ | 先確認 mp4 的顯示結果再決定 |
| Q9 | 輸出要分子資料夾（單元／主軸／學生版），還是全部放在同一層？主軸短片檔名用 `主軸01_法服與派別規範.mp4` 可以嗎？ | 分子資料夾；主軸檔名如上 |
| Q10 | 精華預設目標長度：7 分鐘（範圍 5–10 分鐘）？ | 7 分鐘 |
| Q11 | 主要使用哪個瀏覽器？（Chrome 對 HEVC 與 mkv 的支援較好，Safari 也可以） | Chrome |
| Q12 | 標題字軌預設顯示的層級：單元＋細項、只在段落開始顯示 5 秒？ | 是 |
| Q13 | SRT 是繁體還是簡體？（如果是簡體，大綱比對需要繁簡轉換，可能要多一個依賴） | 繁體，不做轉換 |
| Q14 | 嵌入字軌時不要設為預設顯示，避免播放器自動顯示字幕？ | 是 |

---

## 12. 在 macOS 檢查與安裝 ffmpeg
```bash
which ffmpeg ffprobe            # 有沒有安裝
ffmpeg -version | head -1       # 版本最好 ≥ 6.0
ffmpeg -hide_banner -encoders | grep -E "h264_videotoolbox|libx264| aac"
# 硬體編碼試跑（不會產生檔案）：
ffmpeg -hide_banner -f lavfi -i testsrc=d=1 -c:v h264_videotoolbox -f null - && echo "videotoolbox OK"
```
沒有安裝時：
```bash
# 1. 沒有 Homebrew 的話，先依 https://brew.sh 的指示安裝
# 2. 安裝 ffmpeg（含 ffprobe、videotoolbox、libx264）
brew install ffmpeg
# 3. Python（如果系統版本低於 3.11）
brew install python@3.13
```
T30 完成後，`smartcut check` 會自動做上面這些檢查，並在缺少時印出安裝指令。GUI 專案頁也會顯示環境檢查的結果。

---

## 13. 進入開發的條件
1. 你確認第 1 節的技術選型（FastAPI＋本機網頁）。
2. 你回覆第 11 節的 Q1–Q14（或回覆「照預設」）。
3. 盡量提供 U1（docx）和 U3（測試影片）；沒有也可以先用合成資料開始 Wave 0 和 Wave 1。
4. 確認後依序進行：Wave 0（T00、T01、T02 並行）→ 凍結契約 → Wave 1 開始並行。

---

### 實作的關鍵檔案
- smartcut/smartcut/core/models.py（所有平行任務共用的契約，Wave 0 凍結）
- smartcut/smartcut/core/outline_parser.py（以及 docx_blocks.py、timeparse.py；驗收 1、2）
- smartcut/smartcut/core/cutlist.py（吸附、重疊、空檔、刪除彙整；驗收 3）
- smartcut/smartcut/core/plan.py（RenderSpec 與 copy 模式關鍵影格調整）
- smartcut/smartcut/core/render.py（ffmpeg 輸出、字幕重新計時與 mov_text 封裝；位於關鍵路徑，驗收 4、5、6）

