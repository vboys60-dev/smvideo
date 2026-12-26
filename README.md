# smartcut：課程影片智能剪片工具

輸入一堂課的**影片**、**逐字稿（SRT）**和**課程大綱（.docx）**，程式會先產生剪輯清單。你在介面上檢查並確認後，才會輸出：

- **章節短片**：依單元切，或依學習主軸切（一個主軸對應多段時間時，會依時間順序串接）
- **精簡版**：整堂課去掉空檔、重複、離題和口誤重說的部分
- **重點精華**：從各單元挑出核心段落，串成一支

每支影片旁邊會有外掛字幕檔（SRT）。字幕**不燒進畫面**，也**不封裝進 mp4**。mp4 只含影像和聲音。

流程分兩階段：先分析、產生剪輯清單，確認後才輸出影片。沒有確認的剪輯清單不會輸出影片。

## 使用前須知

- 下面的指令是在 Linux 環境用合成影片驗證的；程式另已在 Mac（M5）上跑過測試與實際教材輸出。尚未完成的 Mac 驗收項目見 [docs/HANDOFF.md](docs/HANDOFF.md) 第 5 節。
- 硬體編碼：會不會用 `h264_videotoolbox`，請以 `smartcut check` 最後的「硬體編碼（videotoolbox）試跑」為準。

## 1. 安裝

### 1.1 安裝 ffmpeg

如果還沒有 Homebrew，先到 https://brew.sh 依指示安裝，然後執行：

```
brew install ffmpeg
```

smartcut 需要 ffmpeg 6 以上。版本太舊時用 `brew upgrade ffmpeg` 升級。Apple Silicon 的 Homebrew 安裝在 `/opt/homebrew/bin`，smartcut 會自動去那裡找，不一定要把它加入 PATH。

### 1.2 Python 版本

smartcut 需要 **Python 3.11 以上**（以專案的 `pyproject.toml` 為準）。用下面的 uv 安裝時，uv 可以替你準備合適的 Python。若用 pipx，請先確認 `python3 --version` 是 3.11 以上。

### 1.3 安裝 smartcut

smartcut 目前還沒有發佈到 PyPI。請先取得原始碼資料夾（含 `pyproject.toml` 的那一層），下面的 `/路徑/smvideo` 請換成你的資料夾位置。

**方式 A：uv（建議）**

```
brew install uv
uv tool install /路徑/smvideo
```

**方式 B：pipx**

```
brew install pipx
pipx ensurepath
pipx install /路徑/smvideo
```

`pipx ensurepath` 之後要重新開啟終端機。

需要 Claude API 選用功能時，安裝時加上 `[llm]`（見第 4 節）：

```
uv tool install "/路徑/smvideo[llm]"
```

用 pipx 加 `[llm]` 的寫法尚未測試，失敗時請改用 uv。

### 1.4 確認安裝

```
smartcut --version
smartcut check
```

`smartcut check` 會列出 ffmpeg、ffprobe、可用的編碼器、Python 版本，以及 Claude API 選用功能的狀態。看到「環境檢查通過。」就可以開始用了。沒有安裝 `[llm]` 或沒有 API 金鑰，不影響一般流程。

### 1.5 更新

```
uv tool install --force /路徑/smvideo
```

**更新後請注意**

- **每個現有專案要重新確認一次**：新版改了確認的涵蓋範圍，第一次輸出前請在「輸出」分頁重新勾選確認（CLI `render` 會再問一次）。已輸出的影片不受影響。建議更新前先複製一份課程專案資料夾。
- **精華會扣掉已套用的刪除**：你在精華範圍內按過「套用」的刪除，下次輸出時精華會跟著變短；待定的刪除不扣。精華設成 copy 時，為了不帶回這些內容，可能改用重新編碼。
- **舊版匯入、還沒處理的 AI 建議不能再接受**：按「接受」會被擋下，重新分析時移除；需要的話重新執行 AI 分析。已接受、已拒絕的不受影響。
- **拖放的字幕、大綱會複製到輸出資料夾的 `來源/`**：舊專案的字幕、大綱如果還只在快取，第一次用新版 GUI 開啟時也會搬過去。
- **出現「需要重新分析」時，請重新分析一次**：改了分析參數，或改了大綱時間、學生版編註、主軸對應的單元但沒有靜音快取時，會出現這個提示（有靜音快取時會直接重建剪輯清單，不會出現）；提示會存在專案檔，重新分析成功前不能確認輸出（GUI 與 CLI 的 `render` 含 `--yes` 都會擋下，先前已確認的狀態也會作廢）。在「專案」分頁按「重新分析（保留我的修改）」（或重新執行 `smartcut analyze`），完成後再確認一次才能輸出。若讀不到字幕，即使有靜音快取也會出現這個提示。
- **新版存過的專案，舊版打不開**：舊專案可直接用新版開啟（缺欄位視為不需重新分析，先前遺失的舊提示無法補回）；但用契約 3.2.0 起的版本存過的專案檔（即使是 `false`），更舊的程式都打不開（GUI 回 `422 INVALID_PROJECT`，舊版 CLI 對同一資料夾執行 `analyze` 時會改名保留後另建新檔）。
- **曾用 FFmpeg 9 分析、而且靜音是 0 段的專案，請重新分析**：舊版在 FFmpeg 9 上偵測不到靜音，見第 5 節。

### 1.6 打包成獨立的 macOS app（選用）

不想在別台電腦安裝 Python 和 ffmpeg 時，可以打包成 `smartcut.app`（雙擊開啟原生視窗，內含 ffmpeg 與 ffprobe）。建置的電腦需要 Homebrew 的 `python@3.15` 與 `ffmpeg`，以及網路（下載打包工具）：

```
brew install python@3.15 ffmpeg
packaging/build.sh            # 產出 dist/smartcut.app；可加參數指定輸出資料夾
```

- **適用機器**：Apple Silicon，而且 macOS 版本不低於建置結束時印出的版本（Homebrew 的函式庫決定；在 macOS 26 上建置就需要 26 以上）。
- **傳給別台 Mac**：用 `ditto -c -k --keepParent dist/smartcut.app smartcut.zip` 壓縮後傳送。
- **第一次開啟**：app 只有本機 ad-hoc 簽章、沒有經過 Apple 公證，下載或 AirDrop 收到後會被 Gatekeeper 擋下。先雙擊一次，再到「系統設定 > 隱私權與安全性」按「仍要打開」；或在終端機執行 `xattr -dr com.apple.quarantine /Applications/smartcut.app`。
- **檔案權限**：第一次讀寫「桌面」「文件」「下載項目」或外接磁碟時，macOS 會詢問，請按「允許」。重新建置過的 app 可能要再允許一次。
- **LLM 分析**：`claude`／`codex` 不在 app 裡，使用那台電腦上安裝並登入的版本。Claude API（路徑 C）不包含在 app 裡。
- **結束**：關閉視窗或 ⌘Q 時，如果還有分析、輸出或 LLM 工作會先詢問。
- **記錄檔**：`~/Library/Logs/smartcut.log`。

**散布條件**：app 內的 ffmpeg 是 Homebrew 的 GPL 建置版本（GPLv3 以上，含 libx264、libx265）。自己使用沒有額外義務；**把 app 交給別人就是散布 GPL 軟體**，要保留 app 內 `Contents/Resources/licenses/` 的授權文字，並同時提供對應版本的原始碼或書面提供承諾（GPLv3 第 6 節）。各元件的版本與原始碼網址在該資料夾的 `sbom.spdx.json`，說明見 [packaging/LICENSES-NOTICE.txt](packaging/LICENSES-NOTICE.txt)。

## 2. 工作流程

### 事前準備三個檔案

1. **影片**：mp4、mov、mkv 等常見格式
2. **逐字稿**：SRT 格式（通常由剪映匯出）。程式直接使用字幕的時間碼，不會重新做語音辨識
3. **課程大綱**：.docx，含學習主軸、單元、細項和它們的時間範圍

### 步驟 1：分析

```
smartcut analyze "/路徑/影片.mp4" --srt "/路徑/逐字稿.srt" --outline "/路徑/大綱.docx"
```

- 預設輸出資料夾是影片旁邊的 `<影片名>_剪輯輸出/`。想換位置時加上 `--out "/路徑/輸出資料夾"`。
- 分析完成後，輸出資料夾裡會有 `project.smartcut.json`，這就是**專案檔**，之後的步驟都用它。
- 測試用的 35 分鐘合成影片，在 Linux 容器上約 10 秒。真實影片和 Mac 上的時間會不同。
- 同一個輸出資料夾，用同一組檔案重新分析時，會**保留你先前在 GUI 做的修改**。例外：大綱 Word 裡已經刪掉的主軸、單元、細項，即使你改過也不放回大綱，只在提示中列出（改過的標「（你改過）」）。資料夾裡如果是別的專案，舊的專案檔會改名保留，不會被覆蓋。

分析結束時會列出還需要處理的項目數量，例如待確認的問題、未決定的空檔、未審核的刪除候選。

### 步驟 2：在 GUI 檢查與確認

```
smartcut gui "/路徑/輸出資料夾/project.smartcut.json"
```

這個指令會在你的電腦上啟動本機伺服器，並在瀏覽器開啟介面。終端機會顯示 `http://127.0.0.1:<埠號>/?token=…` 的網址。瀏覽器沒有自動開啟時，請把這個網址貼到瀏覽器。工作時請保持終端機開著，按 Ctrl-C 結束。

GUI 的分頁如下：

| 分頁 | 用途 |
|---|---|
| 專案 | 建立新專案（選影片、逐字稿、大綱），或開啟既有的專案檔 |
| 大綱與選用 | 檢視大綱樹狀結構，檢查內容比對；用訂閱版 CLI 一鍵分析，查看和匯入 LLM 建議 |
| 時間軸 | 剪輯清單。逐段決定保留或刪除，處理待確認的問題與空檔 |
| 精華 | 挑選重點精華的段落 |
| 字幕 | 字幕標題的顯示方式、錯字候選 |
| 輸出 | 選擇要輸出的成品與編碼方式，勾選確認後開始輸出 |

### 步驟 3：輸出

在 GUI 的「輸出」分頁勾選確認，再按「確認並開始輸出」。

也可以用命令列：

```
smartcut render "/路徑/輸出資料夾/project.smartcut.json"
```

如果剪輯清單還沒確認，命令列會先列出將輸出的項目，再問 `確認以上內容並開始輸出？ [y/N]`。只有輸入 `y` 才會開始。

`--yes` 會略過這個問題，並直接記錄為已確認。只有在你已經在 GUI 檢查過，或要批次處理時才使用。

沒有處理完的項目會依照預設規則輸出。命令列在開始前會列出這些項目。

### 步驟 4：查看結果

輸出資料夾的內容類似下面這樣（以下是測試時的實際檔案）：

```
輸出資料夾/
├── 單元/
│   ├── 02_第二單元_拜師禮儀與師承倫理.mp4
│   ├── 02_第二單元_拜師禮儀與師承倫理.標題.srt
│   └── 02_第二單元_拜師禮儀與師承倫理.逐字.srt
├── 主軸/                          （學習主軸短片，檔名如「主軸02_…」）
├── lesson_gop1_精簡版.mp4         （精簡版，連同它的兩份 SRT）
├── lesson_gop1_重點精華.mp4       （重點精華，連同它的兩份 SRT）
├── chapters.txt                   （YouTube 章節格式的時間軸）
├── report.md                      （本次處理的摘要）
├── cutlist.json                   （完整剪輯清單）
├── cutlist.csv                    （剪輯清單，可用 Excel 修改後匯回）
└── project.smartcut.json          （專案檔）
```

- **`.標題.srt`**：課程標題字幕（課程名稱、主軸、單元、細項）
- **`.逐字.srt`**：口語逐字稿字幕，依剪輯結果重新計時
- **`.ass`**：只有在 GUI 的輸出設定中勾選後才會產生。方便之後用其他軟體燒錄，指定字幕位置
- **章節短片與精簡版**預設用「不重新編碼」（copy）輸出，速度快。切點落在關鍵影格，可能和設定的位置差一兩秒。輸出時會在「注意」中列出受影響的片段
- **重點精華**預設重新編碼，切點精準到影格，速度較慢。在測試環境中，約 7 分鐘的重點精華用 libx264 花了約 26 秒
- 學生版（若在 GUI 啟用）會放在 `學生版/` 子資料夾，不會取代一般版

## 3. CLI 指令參考

所有子命令都可以加 `--help` 看完整說明。

```
smartcut --version
smartcut <子命令> --help
```

| 子命令 | 用途 | 主要參數 |
|---|---|---|
| `gui` | 開啟 GUI（啟動本機伺服器並開啟瀏覽器） | `[專案檔]`（選用）、`--port`（埠號，預設 0 表示自動選擇） |
| `serve` | 只啟動本機伺服器，給其他程式使用 | `--port`、`--no-browser`（不開瀏覽器）、`--project`（啟動時開啟的專案檔） |
| `analyze` | 分析影片、逐字稿和大綱，產生專案檔 | `影片`（必填）、`--srt`（必填）、`--outline`（必填）、`--out`（輸出資料夾） |
| `render` | 依專案設定輸出影片與字幕，需要先確認 | `專案檔`（必填）、`--only KEY [KEY …]`（只輸出指定項目）、`--yes`（略過確認詢問） |
| `check` | 檢查 ffmpeg、ffprobe、編碼器與 Claude API 選用功能 | 無 |
| `export-csv` | 匯出剪輯清單 CSV | `專案檔`（必填）、`--out`（CSV 路徑，預設為輸出資料夾內的 `cutlist.csv`） |
| `import-csv` | 匯回修改過的 CSV，並列出差異 | `專案檔`、`CSV 檔`（皆必填）、`--dry-run`（只列出差異，不寫回） |
| `llm-export` | 匯出給 Claude Code 等 AI 分析用的提示與資料（路徑 B） | `專案檔`、`--task`（必填）、`--out`（預設 `llm`） |
| `llm-import` | 匯入 AI 分析結果 JSON，成為待接受的建議 | `專案檔`、`結果 JSON 檔`（皆必填） |
| `llm-run` | 直接呼叫 Claude API 分析（路徑 C） | `專案檔`、`--task`（必填）、`--model`、`--yes` |

範例：

```
# 只輸出第二單元和精簡版
smartcut render "/路徑/輸出資料夾/project.smartcut.json" --only unit:U02 condensed

# 匯出 CSV，用 Excel 修改後先預覽差異，再寫回專案
smartcut export-csv "/路徑/輸出資料夾/project.smartcut.json" --out "/路徑/cutlist.csv"
smartcut import-csv "/路徑/輸出資料夾/project.smartcut.json" "/路徑/cutlist.csv" --dry-run
```

`--only` 可用的輸出代號：

- `unit:U01`、`unit:U02`…：單元短片
- `axis:A01`、`axis:A02`…：學習主軸短片
- `condensed`：精簡版
- `highlights`：重點精華
- 代號後面加 `:student`（例如 `unit:U01:student`）：學生版。只有在 GUI 啟用學生版輸出後才會出現在清單中

不知道代號時，執行 `smartcut render 專案檔`（不加 `--only`），會列出所有項目，之後直接按 Enter 取消。輸入錯誤的代號時，錯誤訊息也會列出可用的代號。

**結束代碼**：`0` 成功；`1` 一般錯誤（包括沒有確認）；`2` 指令用法錯誤；`130` 被取消。

## 4. LLM 選用功能

smartcut 不需要 LLM 也能完整運作。LLM 只提供額外建議：內容比對、字幕錯字、口誤與離題、重點精華候選。**所有 LLM 結果都只是「待接受的建議」，在 GUI 接受後才會生效。**

| 任務（`--task`） | 用途 |
|---|---|
| `match` | 內容比對：確認大綱細項的時間範圍內，字幕是否真的在講這個細項 |
| `typos` | 字幕錯字：找出語音辨識錯誤，特別是科儀名詞與同音字 |
| `disfluency` | 口誤、重複、離題：可以從精簡版刪掉的部分 |
| `highlights` | 重點精華的候選段落 |

### 路徑 B：用 Claude Code 或其他 AI 手動分析（不需要 API 金鑰）

1. 匯出分析用的提示與資料：

   ```
   smartcut llm-export "/路徑/輸出資料夾/project.smartcut.json" --task match --out "/路徑/llm"
   ```

   `--out` 沒有指定時，會寫到目前所在資料夾底下的 `llm/`，建議每次都指定。會產生 `match_prompt.md`（指示與輸出格式）和 `match_input.json`（依單元分塊的字幕與大綱）。

2. 在 Claude Code 中要求它讀取這兩個檔案，依指示分析，並把結果寫成 `match_result.json`。

3. 匯入結果：

   ```
   smartcut llm-import "/路徑/輸出資料夾/project.smartcut.json" "/路徑/llm/match_result.json"
   ```

   匯入後會列出共幾筆、幾筆成為待接受的建議、幾筆被拒絕或未判斷。在 GUI 的「大綱與選用」分頁接受或拒絕。

匯出之後如果換過字幕檔，請從第 1 步重新匯出再分析：程式無法發現結果是依舊字幕產生的。

### 路徑 C：直接呼叫 Claude API（預設停用，會產生費用）

1. 安裝時要加上 `[llm]`（見 1.3）。
2. 在終端機設定金鑰（不要把金鑰寫進檔案或這份說明）：

   ```
   export ANTHROPIC_API_KEY=你的金鑰
   ```

3. 啟用專案的 API 分析：在 GUI「大綱與選用」分頁右側「用 LLM 分析」打開 Claude API 開關（預設關閉）。
4. 執行：

   ```
   smartcut llm-run "/路徑/輸出資料夾/project.smartcut.json" --task match
   ```

執行前會顯示將送出的字元數，你確認後才會送出。送出的內容包括字幕與大綱。模型預設由專案檔的 `settings.llm.model` 決定，可以用 `--model` 暫時改用其他模型。

### 路徑 D：呼叫已登入的訂閱版 CLI（一鍵完成，不需要 API 金鑰）

先在終端機安裝並登入 CLI（Claude Code 或 OpenAI Codex）。之後可以在 GUI 操作，也可以用指令。

**在 GUI**：

1. 到「大綱與選用」分頁右側的「用 LLM 分析」，選分析「項目」。
2. 勾選「使用本機的訂閱版 AI CLI 分析」（預設關閉）。會列出偵測到的 CLI；不支援的會說明原因。剛安裝好 CLI 時按「重新掃描」。
3. 選工具、模型（也可以自行輸入）與檔位。
4. 按「用訂閱版 CLI 分析…」，確認工具、模型、呼叫次數、字元數和內容會送到哪個服務商後才送出。
5. 進度條可以取消（取消後不會新增任何建議）。完成後建議出現在上方清單，逐一接受或拒絕；錯字建議在「字幕」分頁。

**用指令**：

```
smartcut llm-tools
smartcut llm-auto "/路徑/輸出資料夾/project.smartcut.json" --task match
```

`llm-tools` 列出偵測到的 CLI、版本、可選的模型與檔位。`llm-auto` 依單元逐次呼叫 CLI，送出前會顯示工具、模型、次數與字元數，你確認後才會送出；結果和路徑 B 一樣經過驗證，成為待接受的建議。用量算在你登入 CLI 的帳號上，字幕與大綱會送到該 CLI 的服務商（claude 是 Anthropic，codex 是 OpenAI）。

| 參數 | 說明 |
|---|---|
| `--tool` | `claude` 或 `codex`。預設依序挑第一個可用的 |
| `--model` | 別名或完整模型名稱。claude 預設 `sonnet`；codex 預設使用它清單中標示為平價的模型，找不到時必須指定。不需要用最高階的模型 |
| `--effort` | 檔位，預設 `medium`。可用的值依工具與模型而定 |
| `--timeout` | 每個單元的逾時秒數，預設 600 |
| `--yes` | 略過送出前的確認 |

| 工具 | 自動分析 |
|---|---|
| `claude` | 支援。停用所有工具、MCP、自訂設定與外掛 |
| `codex` | 支援。唯讀沙箱、不讀使用者設定檔，停用執行指令、網頁搜尋、外掛與子代理 |
| `agy` | 不支援：找不到可靠的方法停用它的工具，請用路徑 B（`llm-export`／`llm-import`） |

**尚未實測**：`claude` 與 `codex` 都還沒有做過真實的模型呼叫（只用假的 CLI 或假端點測過）。第一次使用請先拿小的教材試跑。

安全措施：字幕與大綱視為不受信任的資料。CLI 一律在空的暫存資料夾執行，資料從標準輸入送入；執行時會從環境變數移除 `ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN`、`OPENAI_API_KEY`、`CODEX_API_KEY`、`GEMINI_API_KEY`、`GOOGLE_API_KEY`，避免改用按量計費的 API。如果你的 CLI 本身是用 API 金鑰登入，仍然會按 API 計費。CLI 版本缺少停用工具所需的參數時，smartcut 會拒絕自動執行。

按 Ctrl-C 可以取消；取消時已完成單元的結果也不會保留，已用掉的訂閱用量不會退回。某個單元逾時或回覆格式不對時，該單元列為「未判斷」，其他單元照常處理。

## 5. 疑難排解

| 現象 | 原因與處理 |
|---|---|
| 執行 `smartcut` 時出現 `command not found` | 工具的安裝路徑還沒加入 PATH。uv 執行 `uv tool update-shell`；pipx 執行 `pipx ensurepath`。然後重新開啟終端機 |
| `smartcut check` 顯示 ffmpeg 找不到 | 執行 `brew install ffmpeg`。如果你設定過環境變數 `SMARTCUT_FFMPEG` 或 `SMARTCUT_FFPROBE`，程式只會使用它指定的檔案，路徑錯了就找不到，不會改用其他版本。確認變數指向正確的檔案，或取消設定 |
| `smartcut check` 顯示版本過舊 | 執行 `brew upgrade ffmpeg`，需要 6 以上 |
| 硬體編碼「無法使用」 | 程式會自動改用 libx264，輸出結果不受影響，只是速度可能不同 |
| 「找不到影片檔／字幕檔／大綱檔」 | 檢查路徑是否正確。路徑含空格時要用引號包起來 |
| 「專案還沒有分析過，沒有剪輯清單」 | 先執行 `smartcut analyze`，或在 GUI 按「分析」 |
| 「剪輯清單尚未確認」 | 在 GUI 的「輸出」分頁勾選確認；或在命令列按 `y` |
| 「確認後又有修改」 | 修改過的內容需要重新確認。在 GUI 再確認一次，或重新執行 `render` 並按 `y` |
| 用 FFmpeg 9 分析過，但剪輯清單裡沒有任何靜音刪除（0 段） | 舊版在 FFmpeg 9 上偵測不到靜音，也不會顯示錯誤。更新 smartcut 後，在「專案」分頁按「重新分析（保留我的修改）」，再確認一次。重新分析後仍是 0 段，表示影片可能真的沒有符合條件的靜音 |
| 「沒有這些輸出項目」 | `--only` 的代號拼錯了。錯誤訊息會列出可用的代號 |
| 命令列出現「CSV 寫不出來」之類的警告 | 通常是 `cutlist.csv` 正被 Excel 開著。關閉 Excel 後重新輸出，或重新執行 `export-csv` |
| 按 Ctrl-C | 第一次會取消，停止 ffmpeg 並清除暫存檔；再按一次會強制結束 |
| 輸出的檔名有 `_2` | 同一次輸出的檔名重複才會自動加上 `_2`；重新輸出會覆寫同名檔案；驗證沒通過的檔案另存為「（驗證未通過）」 |
| `report.md` 列出大綱的「時間疑點」 | 大綱本身有時間重疊或未涵蓋的空檔是正常的，可以參考但不必全部修正 |
| 瀏覽器沒有自動開啟 | 複製終端機顯示的 `http://127.0.0.1:…` 網址，貼到瀏覽器 |
| 「這個專案沒有啟用 Claude API 分析」 | 在 GUI「大綱與選用」分頁右側「用 LLM 分析」打開 Claude API 開關 |
| 「沒有可以自動分析的 CLI」 | 安裝並登入 Claude Code 或 Codex，再按「重新掃描」；或改用匯出提示檔（路徑 B） |
| 「找不到 Claude API 金鑰」 | 在終端機設定 `ANTHROPIC_API_KEY`，見第 4 節 |
| 「anthropic 套件版本過舊」或「未安裝」 | 用 `uv tool install --force "/路徑/smvideo[llm]"` 重新安裝 |

## 6. 檔案位置

- **拖放進來的字幕與大綱**：建立或開啟專案時複製到輸出資料夾的 `來源/`，清理快取不會影響專案。
- **專案檔與輸出**：都在輸出資料夾裡。輸出時會用到輸出資料夾裡的 `.work` 暫存資料夾
- **快取**（macOS）：`~/Library/Caches/smartcut`
- **自訂詞庫**（macOS）：`~/Library/Application Support/smartcut/`，可放 `glossary.tsv`（同義詞）與 `typo_dict.tsv`（錯字詞庫）

## 開發文件

- 需求：[docs/requirements.md](docs/requirements.md)
- 架構與演算法：[docs/PLAN.md](docs/PLAN.md)
- 交接說明：[docs/HANDOFF.md](docs/HANDOFF.md)
