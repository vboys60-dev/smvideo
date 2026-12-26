# smartcut 架構與關鍵演算法

> 需求見 `requirements.md`，型別與語意見 `contracts.md`，端點見 `api.md`，ffmpeg 實測見 `spike-ffmpeg.md`，現況與待辦見 `HANDOFF.md`。
> 程式與測試的 `PLAN x.y`、`Qn`、`Rn`、`Tnn` 指本文件的章節與代號，改版時保留編號（沒有第 7、9 節）。
> 原始實作計畫（任務拆解、GUI 草圖）：`git show fa8fc58:docs/PLAN.md`。

## 1. 技術選型

### 1.1 GUI
FastAPI＋本機網頁（原生 JS），不用 Electron：依賴少、核心本來就是 Python、GUI 與 CLI 天生共用。代價是瀏覽器拿不到拖放檔案的完整路徑，所以由後端開 macOS 原生選檔對話框，或貼上路徑；SRT／docx 可拖放上傳內容。`gui --window` 可用 pywebview 開原生視窗（選用 `smartcut[desktop]`）。

為日後整合 Electron 保留：後端操作一律是以路徑為參數的 REST；`serve --port 0 --no-browser` 就緒時印 `SMARTCUT_READY port=<p> token=<t>`；前端的宿主能力（選檔、Finder、拖放取路徑）集中在 `web/js/host.js`。

### 1.2 依賴
- 執行期：`fastapi`（含 pydantic v2）、`uvicorn`（不裝 `[standard]`）、`python-docx`。
- 選用：`smartcut[llm]`（`anthropic`，用到才 import）、`smartcut[desktop]`。開發：`pytest`、`httpx`、`hypothesis`。
- 前端：wavesurfer.js 放在 `smartcut/web/vendor/`，不用 npm、不建置。不需要 python-multipart（上傳用原始 body）、click、前端框架、資料庫。
- Python ≥ 3.11；ffmpeg／ffprobe ≥ 6（`smartcut check` 檢查，安裝見 README）。

### 1.3 套件結構
repo 根目錄就是專案根目錄。
- `smartcut/cli.py`：子命令。
- `smartcut/core/`：解析、對齊、剪輯清單、規劃、渲染、LLM 橋接（`llm/`）；GUI 與 CLI 共用。`models.py` 是資料契約，`pipeline.py` 協調分析與輸出。模組清單見 `contracts.md` 第 6 節。
- `smartcut/server/`：REST、Range 串流、背景工作、本機安全。
- `smartcut/web/`：前端（見 `frontend.md`）。`smartcut/data/`：停用詞、同義詞、錯字詞庫。
- `contracts/`：JSON Schema（由 `generate_schemas.py` 產生，不手改）與範例。

### 1.4 執行時的資料位置（`core/paths.py`）
- 專案檔：`<影片名>_剪輯輸出/project.smartcut.json`，和輸出同一資料夾。
- 快取 `~/Library/Caches/smartcut/<影片指紋>/`：關鍵影格（`keyframes.json`）、所有影格時間（`packets.json`）、峰值、`silence-<參數雜湊>.json`、編碼速度（`bench-*.json`、`render-speed.json`）、預覽代理檔。指紋＝sha1(大小＋mtime_ns＋前後各 1MB)；和專案記錄比對時用記錄的 `mtime_ns` 重算，只改時間戳不算換檔。
- 設定與詞庫 `~/Library/Application Support/smartcut/`：`glossary.tsv`、`typo_dict.tsv` 等。
- Linux 走 XDG；`SMARTCUT_HOME` 可覆寫快取與設定位置（測試用）。

## 2. 資料模型

權威來源是 `core/models.py`（pydantic v2），語意與 ID 格式見 `contracts.md`。共同規則：時間一律整數毫秒（`_ms`）；ID 是穩定字串，重新分析時沿用；Cue 不存進專案檔，每次從 SRT 讀取並比對 sha1，錯字修正另存覆寫表。

主要物件：`OutlineTree`、`Cue`／`SentenceGroup`、`Cutlist`（`Segment`、`Gap`、`Removal`、`Issue`）、`Project`、`RenderSpec`／`Piece`／`RenderResult`／`MeasuredPiece`、`Job`。

### 2.5 專案檔（`core/project_io.py`）
- 版本化：`version` 遞增時由 `migrate()` 依序遷移（目前只有 1）；比程式新的檔案拒絕開啟。模型禁止未知欄位，新增欄位後舊版程式打不開新檔。
- 原子寫入（暫存檔＋rename），覆寫前留 `.bak`。專案檔被外部改過時不覆寫（見 `api.md` 1.2）。
- 確認機制：`confirmed_hash = compute_confirm_hash(project)`，涵蓋所有影響輸出的欄位（範圍見其 docstring）。輸出前重算，不一致要重新確認。
- 主軸與單元 ID 必須是 `[AU]` 加至少兩位數字（會變成暫存資料夾名稱）。
- 主要預設值：緩衝前 300／後 500 ms、`min_cue_keep_ms` 300；靜音 -35 dB、≥ 2 秒、保留 0.5 秒；標題 單元＋細項、開頭 5 秒；精華目標 7 分鐘（5–10，候選池 1.5 倍）；`repeat_sim` 0.6、重複窗 15 秒、口誤間隔 3 秒；未審核政策 靜音 apply、口誤／重複／離題／空檔 keep；編碼 auto（VT，退回 libx264 veryfast CRF 20）、AAC 192k、copy 失效刪除警告比例 10%；LLM API 與 CLI 都預設停用。

## 3. 關鍵演算法

### 3.1 大綱時間寬鬆解析（`timeparse.py`）
NFKC 後比對（`raw` 保留原文）。接受 `H:MM:SS`、`M:SS`、小數秒；區間分隔 `-- - – — ~ 〜 ～ 至 到`；多段用頓號、分號、逗號、斜線、及、和。異常記 `ParseWarning`（`LONE_TIME_TOKEN`、`RANGE_INVERTED`、`TIME_UNPARSED`、超出影片長度）。不支援「1 分 20 秒」寫法。

### 3.2 中文數字（`cnnum.py`）
`cn_to_int`：〇零一二兩三…十百廿卅、大寫數字、全形與阿拉伯數字、逐位寫法。

### 3.3 docx 解析（`docx_blocks.py`、`outline_parser.py`）
- 依文件順序走訪段落與表格（含巢狀、合併儲存格去重）及文字方塊。
- **不用 `Paragraph.text`**：它會漏掉追蹤修訂的插入文字。取所有 `w:t`、排除 `w:del`。
- Word 自動編號讀 `w:numPr` 自行計數。
- 狀態機 `head → body → tail`（核心科儀、對照表、原稿複查等區塊不再解析細項；沒有標題樣式時只認「以關鍵字開頭且非編號細項」的段落，tail 中被略過的編號＋時間行要警告）。詳細比對規則見 `outline_parser.py` docstring。
- 大綱疑點：不同細項重疊 → overlap；影片長度扣掉細項與單元聯集後 ≥ 0.5 秒 → gap；主軸超出對應單元 → `axis_mismatch`。
- 重新分析時節點編號位移，依 ID＋原文、原文、標題、時間配對，把舊決定搬到新 ID（`pipeline.analyze`）。

### 3.4 切點吸附（`snap.py`）
- 時間重疊的 cue 合併成 `SentenceGroup`（一句）；首尾相接各算一句。
- 起點在句中移到句首，再扣前緩衝，不吃進前一句；終點同理延到句尾加後緩衝，不超過下一句開頭。
- 不變式（驗收 3）：切點不落在任何句子中間（`assert_no_mid_cue`）；唯一例外是字幕比影片長時終點停在片尾。
- GUI 拖曳預設吸附；手動微調進入句中時標 `MID_CUE_MANUAL` 並列入報告。

### 3.5 重疊與空檔（`cutlist.py`）
- 吸附後相鄰兩段重疊：區內的句子判給大綱原始範圍交集較多的一段（平手給較早者），分界在兩組句子間空白的中點，記 `OVERLAP_TRIMMED`。一段完全包含另一段時不裁，標待確認。三段以上交疊無法分配時記 `OVERLAP_UNRESOLVED`。
- 空檔＝`[0, 長度]` 扣掉段落實際生效範圍（`user ?? snapped`）；含字幕者建 `Gap`（預設 pending）；沒字幕的交給靜音處理。前後緩衝加 0.5 秒以下的空檔忽略。
- 靜音刪除：扣掉保留空間與句子後不足 300 ms 捨棄。

### 3.6 靜音與峰值（`audio_scan.py`）
一次解碼完成：`-copyts … -af "silencedetect=noise=-35dB:d=2,aresample=8000:async=1" -ac 1 -f s16le`。
- stdout 每 80 樣本取 |max| 存 Int8（100/秒），另降採樣 20、4、1（`peaks-<pps>.bin`，2 小時約 720KB）。
- stderr 解析 `silence_start`／`silence_end`。**ffmpeg 版本不同前綴不同**（`[silencedetect` 或 `[Parsed_silencedetect`），FFmpeg 9 曾因此靜音永遠 0 段。
- 只改靜音參數時只重跑 silencedetect（`-f null -`）。

### 3.7 關鍵影格與 copy 模式（`keyframes.py`、`plan.py`）
- 用 ffprobe 只讀封包取關鍵影格與所有影格時間，快取。
- copy 規劃：實際起點＝不大於規劃起點的最大關鍵影格；早於前一句結尾時警告開頭帶到上一句。調整後重疊或相接的片段合併，沒生效的刪除列在 `RenderSpec.warnings`。關鍵影格可能帶回學生版剪除內容、或精華已套用的刪除時，該支改用重新編碼。
- 學生版切點（含片尾多帶的幾格，取 max(300 ms, 4 格)）可能帶回剪掉的內容時，該支改用重新編碼。
- 重新編碼模式切點精準到影格。實際長度一律渲染後實測。

### 3.8 字幕重新計時（`retime.py`）
依 `MeasuredPiece` 實測值換算（公式見 `spike-ffmpeg.md` 10.4），cue 截在片段內、不跨段，短於 `min_cue_keep_ms` 捨棄。錯字修正（`decision=fixed`）先套用。

### 3.9 標題字軌（`titles.py`）
依勾選層級把課程名稱＋日期（只在開頭）、主軸、單元、細項合成一則；標籤組合改變就開新的一則；`persist` 持續到下次變化，`first_n` 顯示 min(N, 段長)。主軸短片強制含主軸與當下單元。

### 3.10 渲染（`render.py`）
指令與實測常數以 `spike-ffmpeg.md` 第 10 節為準；流程見 `render.py` docstring。重點：
- 逐段切片到 `.work/smartcut-<隨機>/`，copy 串接；全部成功才搬到輸出資料夾。結束、取消或失敗只刪自己的資料夾（`.work` 空了才移除）。
- 字幕只輸出外掛 `<stem>.標題.srt`、`<stem>.逐字.srt`（UTF-8、無 BOM、CRLF，可設定）與選用 `<stem>.ass`（Title 上、Speech 下，PingFang TC）。**不封裝字軌、不燒錄。**
- 進度用 `out_time_us`；每 200ms 檢查取消，取消先 SIGTERM、逾時 SIGKILL，未完成檔一律刪除。
- 時間預估用 10 秒基準測試（快取）。
- 驗證：copy 和各段實測長度總和比 ±2 秒；重新編碼比影格數 ±1。未通過或來源中途被改，改名「（驗證未通過）」，不覆寫正式檔。
- 輸出前拒絕：來源影片已換、目的地等於任何輸入檔（`samefile`）、輸入檔位於 `.work` 之下、字幕換過未重新分析；同一輸出資料夾用 `flock` 限一個輸出。

### 3.11 檔名（`naming.py`）
NFC；只留文字、數字、空格、`_-.`；分隔符號換 `_`，其他符號刪除；上限 180 bytes；重名（不分大小寫）加 `_2`。
```
<影片名>_剪輯輸出/
  單元/01_第一單元_….mp4 .標題.srt .逐字.srt (.ass)
  主軸/主軸01_….mp4 …
  <影片名>_精簡版.mp4、<影片名>_重點精華.mp4 …
  學生版/…（剪掉模式才有）
  chapters.txt  report.md  cutlist.json  cutlist.csv  project.smartcut.json  .work/
```

### 3.12 Range 串流與預覽代理（`server/media.py`）
`Range` 回 206，1MB 分段；只提供專案登記的影片。`.mp4 .m4v .mov .webm` 直接播原檔；其他容器 `-c copy` remux 成快取中的 `preview-2.mp4`（HEVC 標 `hvc1`；聲音放不進 mp4 時轉 AAC）。沒有 540p 轉檔代理。

### 3.13 背景工作（`server/jobs.py`）
分析類（analyze／peaks／llm）最多並行 2，渲染一次 1；狀態在記憶體，只留最近 20 個已結束的工作；前端每 500 ms 輪詢。分析進度權重：probe 2%、大綱 3%、SRT 2%、關鍵影格 20%、音訊 60%、剪輯清單 13%。

### 3.14 本機安全（`server/security.py`）
只綁 `127.0.0.1`；啟動時產生 token（網址帶入後轉 cookie）；檢查 Host（防 DNS rebinding）；cookie 驗證的寫入請求檢查 Origin（所以會改狀態或寫檔的端點一律非 GET）；檔案端點只接受登記過的路徑。

## 4. 語意判斷（內容比對、口誤／離題、錯字）

**原則：工具不自己猜。** 只產生標記或建議，不自動移動切點、不自動改字；證據不足顯示「未判斷」，證據明確不符才標「待確認」。

### 4.1 路徑
| 路徑 | 說明 | 資料去向 |
|---|---|---|
| A 啟發式（預設） | 每次分析自動執行 | 全本機 |
| B 匯出提示→AI 分析→匯入 JSON | `llm-export`／`llm-import` | 送到使用者用的 AI 服務 |
| C Claude API（opt-in） | `llm-run`／GUI | Anthropic |
| D 訂閱版 CLI（opt-in） | `llm-auto`／GUI，claude／codex | 該 CLI 的服務商 |

字幕含學生版刻意省略的危險細節，B／C／D 會送出內容，預設只有 A。

### 4.2 啟發式（`textnorm`、`match`、`disfluency`、`typos`；門檻見各模組常數與 docstring，尚未用真實樣本系統校正）
- 正規化（只供比對）：NFKC、小寫、去標點空白、`glossary.tsv` 同義詞展開。不做繁簡轉換。
- 比對：大綱關鍵詞命中率與 bigram 包含率。高分 → `match`；低分、超過 30 秒**且**關鍵詞明顯集中在別處 → `mismatch_suspect`＋最佳位置；其他 → `unknown`。
- 口誤重來（刪前句）、重複（刪後句）、離題關鍵字（低信心，一定要人工確認）。
- 錯字：`typo_dict.tsv`，或與大綱專有名詞只差一字（限制見 R5）。

### 4.3 匯出／匯入（`core/llm/`）
匯出 `<task>_prompt.md`（指示、輸出 schema、必須引用 cue id、不確定回 unknown、不改原文）與 `<task>_input.json`（依單元分塊）。匯入逐筆驗證：不認得的 ID、超出送出範圍、沒有證據的項目拒絕並列原因。通過者成為 Suggestion，接受後才生效；使用者已決定或鎖定的項目不被覆寫。

### 4.4 Claude API（`llm/client.py`）
金鑰用 `ANTHROPIC_API_KEY`（SDK 支援的憑證），沒有就停用。和 B 共用 bundle 與 schema，structured outputs、依單元串流。模型預設 `claude-opus-5-6`、effort medium；啟用 server-side fallbacks（不支援時關閉）；拒答或 schema 失敗記「未判斷」，不重試猜測。送出前顯示字元數並確認。

## 5. GUI

分頁：專案、大綱與選用、時間軸、精華、字幕、輸出。介面慣例見 `frontend.md`，操作驗收見 `manual-test.md`。

### 5.2 大綱與選用
樹狀結構（主軸→單元→細項，或單元→細項），四種成品各一欄勾選（精華欄是「精華候選」），標示待確認、學生版、重疊、空檔；右側節點詳情可改標題與時間段、接受或拒絕 LLM 建議；下方即時預估各成品長度。大綱顯示必須可核對、解析錯可直接修改。

## 6. 任務代號

程式註解裡的 `Tnn` 是實作時的分工代號；各代號的模組與介面見 `contracts.md` 第 6 節（名稱凍結在 `tests/unit/test_skeleton.py`）。該表沒有的：T01 合成測試資料（`tests/fixtures/`）、T02 ffmpeg 驗證（`spike-ffmpeg.md`）、T31–T37 各畫面（`web/js/views/`）、T40 前後端整合（`manual-test.md`）、T41 端到端測試（`tests/e2e/`）、T50 Mac 實機驗收、T51 README、T60 訂閱版 CLI（a：`llm/local_cli.py`；b：`server/routes_cli.py` 與畫面）。

## 8. 驗收對照（需求第 9 節）

| # | 項目 | 方法 |
|---|---|---|
| 1 | docx 讀出 10 單元、7 主軸、所有時間（含多段） | 合成 docx 對 expected JSON；真實 docx 在 GUI 核對 |
| 2 | 列出大綱重疊與空檔 | `outline_issues` 含第六／七單元 00:19:51–00:19:53 與設計的空檔；report.md 列出 |
| 3 | 切點都在字幕邊界 | `assert_no_mid_cue` 套所有段落、刪除、精華、RenderSpec；copy 帶入上一句另以警告列出（R1） |
| 4 | 輸出長度一致：copy ±2 秒、重新編碼 ±1 影格 | ffprobe 量測；重新編碼原訂以 framemd5 比對來源影格。e2e 實作改用的方法見 `tests/e2e/e2e_common.py`；10fps 合成片 copy 與 expected 比超過 ±2 秒是 xfail |
| 5 | 字幕和畫面、語音同步；刪除段沒有殘留字幕 | 合成影片每句對應音頻，silencedetect 對 cue 起點 ≤ 100 ms |
| 6 | 外掛 SRT 能匯入剪映、VLC 能載入（不封裝字軌） | 格式自動檢查；實機手動 |
| 7 | GUI 修改後重新輸出有反映；關掉再開仍在 | API 層自動測試＋`manual-test.md` |
| 8 | 2 小時、1GB 以上影片流暢、記憶體合理 | Range 分段、峰值檔約 720KB；Mac 上手動量測（未做）；合格標準：伺服器 RSS < 300MB、瀏覽器分頁 < 1GB |

## 10. 風險與限制

| # | 內容 |
|---|---|
| R1 | copy 起點只能落在關鍵影格：GOP 長時帶到上一句尾巴、許多刪除失效。對策：合併並列出，建議改重新編碼 |
| R2 | copy 片段音訊與視訊起點不同，串接可能累積偏移。對策：`spike-ffmpeg.md` 的指令、逐段實測、e2e 同步測試 |
| R4 | 剪映對 BOM／換行可能挑剔：預設 UTF-8、無 BOM、CRLF 已實測可匯入 |
| R5 | 沒有語音辨識，台語同音錯字召回率有限；靠詞庫累積與 LLM 補強，永不自動改字 |
| R8 | mkv、HEVC、PCM 等：瀏覽器用預覽代理，PCM 轉 AAC（視訊仍 copy） |
| R9 | VFR 來源的「±1 影格」定義不清：probe 只標記 `media.vfr`，目前沒有警告；重新編碼用 `-fps_mode passthrough` 保留來源時間戳 |
| R11 | 送 LLM 的內容含學生版省略的危險細節：預設本機啟發式，送出前確認 |

## 11. 已確認的預設（Q1–Q14）

使用者確認全部照預設，契約位置見 `contracts.md` 第 5 節。Q1 單元短片＝勾選細項時間聯集（無細項才用單元範圍）；Q2 重疊判給覆蓋多者，平手給早者；Q3 空檔未決定：精簡版保留、章節不納入；Q4 口誤／重複／離題未審核保留，靜音自動刪；Q5 精簡版維持 copy，失效刪除 > 10% 提示；Q6 學生版另出到 `學生版/`；Q7 路徑 B 可用、API 預設停用；Q9 分子資料夾；Q10 精華 7 分鐘（5–10）；Q11 主要瀏覽器 Chrome；Q12 標題單元＋細項、顯示 5 秒；Q13 SRT 為繁體不轉換；Q8、Q14 取消（不封裝字軌）。
