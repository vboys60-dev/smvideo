# smartcut 修正工作規劃書（Opus × Astra 定稿）

基準：`main` 499e115；pytest 1391 通過、58 略過。**狀態：第 1、2 波完成（含驗收中加開的 T15、T16），在 `fix/int` c268da4；第 3 波等使用者說開工。**
依據：審查報告 `docs/review-report.md` 必修 8 項＋順手修全部＋使用者已拍板的 D1–D5。不含第 5 節優化方向。

> 由 Opus 與 Astra 各自獨立寫草案，再由 Opus 逐點對照、讀碼裁決後合併。草案的分歧裁決在 §10，Astra 對合併稿的 26 點審查與處理在 §11。
> 風險較高的做法已在 scratchpad 的複本試過（沒有動專案），結果見 §9。

---

## 0. 摘要

- 38 個項目、14 張任務卡、3 波：第 1 波 9 張並行 → 第 2 波 4 張並行 → 第 3 波 1 張（契約、mock、文件統一收尾）。
- **專案檔結構不變**（`PROJECT_SCHEMA_VERSION` 維持 1，`models.py` 不加欄位），新舊版 app 都能開。契約語意有變，`CONTRACT_VERSION` 4.0.0 → 5.0.0，只在第 3 波改一次。
- 更新後**每個現有專案都要重新確認一次**（確認 hash 的內容變了）。這是必要的：D1、D3、D4 都會改變輸出內容，舊確認不該繼續有效。
- 不需要強制重新分析；但相接字幕的新規則要重新分析後才會套用到段落切點與刪除候選。

### 決定的落實方式

| 決定 | 落實 | 任務 |
|---|---|---|
| D1 首尾相接各算一句 | `<=` 改 `<`，前後端同步 | T04 |
| D2 docx 已刪、使用者改過的節點 | 不放回大綱；在既有提示 `OUTLINE_NODE_LOST` 標「（你改過）」。同一規則也套用到細項與主軸（同一段程式，只對單元例外反而要多寫） | T03 |
| D3 調回原位視同沒調過 | 學生版改用「實際範圍＝自動範圍」判斷，不看 `user` 是否存在 | T02 |
| D4 精華扣掉已套用的刪除 | 只扣 `decision == apply`；`pending` 一律不動（含「靜音預設套用」與待定的手動刪除）。精華設成 copy 時，該支改用重新編碼，只要關鍵影格或片尾可能帶回任何已套用刪除的內容就改 | T02、T13（畫面總長） |
| D5 Claude API 保留 | 不刪；只修 `ANTHROPIC_AUTH_TOKEN` 偵測 | T09 |

### 審查項目 → 任務（全部都有歸屬）

| 項目 | 任務 | 項目 | 任務 |
|---|---|---|---|
| 必修 1 copy 99 段 | T01 | S11 ORPHAN 污染標題 | T01 |
| 必修 2a 編註被蓋掉 | T03 | S12 重疊錯字 | T10 |
| 必修 2b hash／重疊區 | T02 | S13 LLM 刪除重設後消失 | T04 |
| 必修 2c 還原回到舊大綱 | T10 | S14 舊 `.ass` 警告 | T01 |
| 必修 3 拖放檔只在快取 | T12 | S15 LLM 切點、超大整數 | T06 |
| 必修 4 CLI／GUI 互蓋 | T05（CLI、共用檢查）、T10（confirm）、T11（render） | S16 精華微調不一致 | T13 |
| 必修 5 第 91 單元復活 | T03 | S17 CLI 不印警告 | T05 |
| 必修 6 加入詞庫 | T08 | S18 `--only` 確認說明 | T05 |
| 必修 7 字幕相接 | T04 | S19 render 先擋 `reanalyze_needed` | T11 |
| 必修 8a 精華長度 | T06 | S20 CSV 退回原因 | T08 |
| 必修 8b 緩衝與細項 | T10 | S21 選檔／大綱讀檔 500 | T12 |
| 必修 8c 過期建議 | T06（簽章）、T10（接受時擋）、T11（重新分析時移除） | S22 「建立失敗」誤報 | T08 |
| S1 字幕讀不到時改切點 | T10 | S23 `ANTHROPIC_AUTH_TOKEN` | T09 |
| S2 輸出中可重新分析 | T11、T08（按鈕） | S24 `0:v:0`→`0:V:0` | T01、T03、T09 |
| S3 `export-csv --out` 覆寫 | T05 | S25 `build.sh` 先驗證再換 | T09 |
| S4 失敗檔名再查 | T01 | S8 原生存檔框覆寫 | T09 |
| S5 整個 `.work` 被刪 | T03 | S9 `.bak` 被介面存檔洗掉 | T12 |
| S6 CLI LLM 寫回前比對 | T05 | S10 `report.md` 統計 | T07 |
| S7 SRT 讀兩次 | T03 | | |

---

## 1. 並行與串行

### 1.1 相依圖

```
第 1 波（9 張可並行，檔案不重疊）
  T01 輸出器   T02 規劃／hash   T03 重新分析   T04 句子規則   T05 CLI／磁碟檢查
  T06 LLM 匯入   T07 報告   T08 前端小修   T09 雜項
        ══ 關卡 1 ══
第 2 波（4 張可並行，檔案不重疊）
  T10 編輯端點            ← T02、T03、T04、T05、T06
  T11 工作端點＋過期建議  ← T03、T05、T06
  T12 專案／存檔          ← T02（同改 project_io.py 與其測試）、T05（同改 state.py）
  T13 精華頁              ← T02、T04（buildGroups 規則）、T08（同改 test.html）
        ══ 關卡 2 ══
第 3 波（單張）
  T14 契約、schema、mock、文件  ← 全部
        ══ 關卡 3（最終驗收）══ → 使用者同意 → 合併 main → 使用者同意 → push
```

- 可並行：同一波內任意兩張。**必須串行**：第 1 波 → 第 2 波 → T14。
- 機器只有一台：同時執行的編碼任務建議不超過 5 個，先開 T01、T02、T03、T04、T06（其他任務依賴或風險較高），再補 T05、T07、T08、T09。完整 pytest 同時最多跑 2 份。

### 1.2 檔案歸屬（同一波內不重疊；表外檔案一律唯讀）

| 任務 | 可寫的程式 | 可寫的測試／其他 |
|---|---|---|
| **第 1 波** | | |
| T01 | `smartcut/core/render.py` | `tests/integration/test_render.py` |
| T02 | `smartcut/core/plan.py`、`smartcut/core/project_io.py` | `tests/unit/test_plan.py`、`tests/unit/test_project_io.py`、`contracts/examples/render_specs.example.json` |
| T03 | `smartcut/core/pipeline.py` | `tests/integration/test_pipeline.py` |
| T04 | `smartcut/core/snap.py`、`smartcut/core/cutlist.py`、`smartcut/core/highlights.py`（只改說明文字）、`smartcut/web/components/segment_layer.js` | `tests/unit/test_snap.py`、`test_cutlist.py`、`test_highlights.py`、`test_srt.py` |
| T05 | `smartcut/cli.py`、`smartcut/server/state.py` | 新檔 `tests/integration/test_cli_safety.py` |
| T06 | `smartcut/core/llm/bundle.py`、`importer.py`、`schema.py` | `tests/unit/test_llm_bundle.py`、`test_llm_importer.py`、`test_llm_client.py`、`test_llm_local_cli.py` |
| T07 | `smartcut/core/reports.py` | `tests/unit/test_reports.py` |
| T08 | `smartcut/web/js/views/subtitles.js`、`cutlist_table.js`、`project.js` | `smartcut/web/test.html` |
| T09 | `smartcut/server/native.py`、`smartcut/server/media.py`、`smartcut/core/ffbin.py`、`packaging/build.sh` | **新檔** `tests/unit/test_native_save.py`；**既有檔，只追加** `tests/integration/test_media_env.py`、`test_server_media.py` |
| **第 2 波** | | |
| T10 | `smartcut/server/edits.py`、`routes_edit.py`、`routes_io.py` | `tests/integration/test_server_edit.py`、`test_server_io.py` |
| T11 | `smartcut/server/routes_jobs.py`、`smartcut/core/pipeline.py` | `tests/integration/test_server_jobs.py`、`test_reanalyze_flag.py`、`test_pipeline.py` |
| T12 | `smartcut/server/routes_project.py`、`state.py`、`smartcut/core/project_io.py` | `tests/integration/test_server_project.py`、`tests/unit/test_project_io.py` |
| T13 | `smartcut/web/js/views/highlights.js` | `smartcut/web/test.html` |
| **第 3 波** | | |
| T14 | `smartcut/core/models.py`（只改版本與說明）、`smartcut/web/js/mock_api.js` | `contracts/schemas/*`、`contracts/examples/project.example.json`、`docs/*`（`fix-plan.md`、`review-report.md` 除外）、`README.md`、`smartcut/web/test.html` |

任務需要改表外檔案時：停下來回報，由協調者決定，不可自行擴大。

### 1.3 指派一覽

> **2026-12-26 使用者改派：codex sol 額度用完，後續編碼全部由 sonnet high 進行。** 下表與 §2.2 中第 2、3 波的其他模型指派作廢；§5.4 改派 codex sol 的地方，改為另開一個全新的 sonnet high（不沿用舊對話）。Opus high 驗收不變。

| 模型 | 任務 | 理由 |
|---|---|---|
| codex sol | T10 | 編輯端點：跨函式、邊界多 |
| sonnet high | T01、T02、T03、T04、T05、T06、T11、T12、T14 | 需要理解契約與改既有測試的預期值，錯了會影響輸出內容或存檔；T01、T03、T06（ffmpeg、大綱合併、LLM 驗證）依使用者指定由 codex sol 改派 |
| haiku | T07、T09 | 各自獨立、每處數行、有明確對照 |
| agy neon high | T08、T13 | 只改前端、做法已寫死；不能自己跑測試，由協調者代跑 |

---

## 2. 隔離、合併與關卡

### 2.1 環境（協調者做，開工後）

**開工前先確認基準**（在主 repo，只讀；不符就先回報使用者，不開工）：
- 程式碼和 499e115 相同：`git diff --stat 499e115 -- . ':!docs/fix-plan.md' ':!docs/review-report.md'` 沒有輸出；`git status --short` 除了這兩份文件外是空的。
- `.venv/bin/python -m pytest -q -rs` 為 1391 通過、58 略過（把略過名單存檔，之後比對用）；`.venv/bin/python contracts/generate_schemas.py --check` 通過；WEB 44 通過。
- 把審查的重現腳本與本輪工具複製到 `$WT/_verify/`（暫存資料夾重開機可能被清掉）。

```bash
REPO=/Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo
WT=/Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo-wt      # repo 外，不會被 commit
git -C "$REPO" branch fix/int main                              # main 的程式碼須等於 499e115
git -C "$REPO" worktree add "$WT/int" fix/int
# 每張卡（第 2、3 波從「當時的」fix/int 開，不是從 main）
git -C "$REPO" worktree add -b fix/t01 "$WT/t01" fix/int
```

所有卡片的測試都用這個寫法（下文簡稱 **PYT**）：

```bash
cd "$WT/t01" && PYTHONPATH="$PWD" SMARTCUT_FIXTURES="$REPO/.fixtures_cache" \
  "$REPO/.venv/bin/python" -m pytest -q -p no:cacheprovider <測試檔…>
```

- `PYTHONPATH="$PWD"` 不可省：`.venv` 是可編輯安裝，指向主 repo，少了它子程序會測到**舊程式**。
- `SMARTCUT_FIXTURES` 不可省：worktree 沒有 `.fixtures_cache`，少了它會多略過一批測試而看似通過。

其他 Python 指令也一樣要帶 `PYTHONPATH`，否則會讀到主 repo 的舊 `models.py`。例如 schema：
`cd "$WT/<任務>" && PYTHONPATH="$PWD" "$REPO/.venv/bin/python" contracts/generate_schemas.py --check`

前端測試（簡稱 **WEB**）：把下面存成 `$WT/_verify/web.sh`，執行 `sh web.sh "$WT/<任務>" <最低通過數>`。已實測：基準 44 通過回傳 0；要求 45、或頁面不存在時回傳 1。每次自動選空的埠，多個 worktree 可以同時跑。

```sh
#!/bin/sh
# 用法：web.sh <worktree> <最低通過數>；失敗、逾時、沒有結果都回傳非 0
set -eu
ROOT=$1; MIN=$2
PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
TMP=$(mktemp -d)
python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT" >/dev/null 2>&1 & SRV=$!
trap 'kill "$SRV" 2>/dev/null || true; rm -rf "$TMP" 2>/dev/null || true' EXIT
URL="http://127.0.0.1:$PORT/smartcut/web/test.html"
n=0; until curl -fs "$URL" >/dev/null; do n=$((n+1)); [ "$n" -lt 20 ] || { echo "伺服器沒有起來"; exit 1; }; sleep 0.3; done
perl -e 'alarm 120; exec @ARGV' "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
  --user-data-dir="$TMP/chrome" --virtual-time-budget=60000 --dump-dom "$URL" >"$TMP/out.html" 2>/dev/null || { echo "Chrome 失敗"; exit 1; }
grep -o 'class="fail">FAIL [^<]*' "$TMP/out.html" || true
OK=$(sed -n 's/.*<title>PASS .*通過 \([0-9]*\)，失敗 0）.*/\1/p' "$TMP/out.html" | head -1)
echo "通過 ${OK:-（沒有全過或沒有結果）}，至少要 ${MIN}"
[ -n "$OK" ] && [ "$OK" -ge "$MIN" ]
```

### 2.2 派工方式

| 模型 | 指令／方式 |
|---|---|
| codex sol | `codex exec -m gpt-6.1-sol --sandbox workspace-write -C "$WT/t10" "$(cat "$JOB/t10.txt")" </dev/null > "$JOB/t10.log" 2>&1`（**結尾一定要 `</dev/null`**；輸出只有「Reading additional input from stdin...」就是卡住，立刻重跑）。沙盒寫不到主 repo 的 `.git`，所以**不 commit**；沙盒裡綁埠或硬體編碼的測試可能失敗，以協調者在沙盒外重跑的結果為準 |
| sonnet high／haiku | Claude 子代理，提示給絕對路徑 `$WT/tNN`；不 commit |
| agy neon high | 在 `$WT/tNN` 內：`agy --model gemini-4-neon-high --mode accept-edits -p="$(cat "$JOB/t01.txt")" </dev/null > "$JOB/t01.log" 2>&1`。**提示要用 `-p="…"` 接在旗標上**：寫成 `-p --model …` 會把 `--model` 當成提示而失敗（已實測；改寫後可直接改檔）。不加 `--dangerously-skip-permissions`；shell 會被拒，提示寫明「不要跑指令，只改檔」。協調者代跑測試，失敗訊息貼回同一對話（`agy -c`） |

- **給模型的提示＝§3 共同規則＋該張卡全文**，兩段合起來就是完整資訊，不需要讀本規劃書其他部分。產生方式（已試過）：
  ```bash
  PLAN="$REPO/docs/fix-plan.md"; JOB="$WT/_jobs"; mkdir -p "$JOB"      # 提示與日誌一律放 worktree 外，依卡號分開
  card() { awk '/^## 3\. /{p=1} p&&/^---$/{exit} p' "$PLAN"; awk -v t="#### $1" 'index($0,t)==1{p=1} p&&/^---$/{exit} p' "$PLAN"; }
  card T01 | sed "s#<WT>#$WT/t01#g" > "$JOB/t01.txt"
  ```
  送出前協調者先看過一次：卡片完整、可寫清單與 §1.2 一致、測試路徑存在。
  不附私人教材內容、路徑或字幕。
- commit 一律由協調者做：`git -c user.name=李安時 -c user.email=lianshi@MacBook-AIR.local commit`，一張卡一個 commit（退回修改就 amend），訊息用繁體中文並附專案規定的署名行。

### 2.3 合併順序與衝突

1. 卡片通過 Opus 審核後，在自己的分支 `git rebase fix/int`，再於 `$WT/int` 執行 `git merge --ff-only fix/tNN`。
2. 第 1 波順序：T04 → T02 → T01 → T03 → T06 → T05 → T07 → T08 → T09。第 2 波：T10 → T11 → T12 → T13。先合併會改變基本規則的，後面出錯較好判斷來源。
3. 檔案不重疊，正常不會有文字衝突。**一出現衝突就代表有人越界**：停止合併，用 `git diff --name-only fix/int...fix/tNN`（已 commit 的差異）對照 §1.2，越界的部分退回，不手動硬解。
4. 語意衝突（各自通過、合起來失敗）：由關卡測試抓，退給後合併的那張卡，並附上失敗輸出。

### 2.4 每波關卡（在 `$WT/int` 跑，協調者執行、Opus 判定）

| 關卡 | 必跑 | 通過標準 |
|---|---|---|
| 1 | 完整 PYT（加 `-rs`）；`-m e2e`；本波新增的 slow 測試；WEB | 0 失敗；**既有測試**的略過名單與基準相同（新增的 slow 測試另外列，不算異常；其他新增略過就是環境沒設好）；e2e 35 通過 1 xfail；WEB ≥ 50 |
| 2 | 同上 | 同上，WEB ≥ 52 |
| 3 | 同上＋`-m slow`＋schema `--check`＋打包（§5.3）＋§5.3 其餘項目 | 0 失敗；slow 不低於 20 通過 1 略過；建置成功 |

關卡沒過，下一波不開；同一波的卡要全部合併才算過關，不可自行延到下一波（要延就先改本規劃書的波次與檔案表，再重新核對）。每波通過後記下 `fix/int` 的 commit，當作回復點。第 1、2 波結束時契約文件還沒更新，中間版本不合併到 `main`、不打包給使用者用。

---

## 3. 共同規則（貼進每一張卡的提示）

你在 smartcut（課程影片剪片工具：Python＋FastAPI 後端、原生 JS 前端）的一個獨立 worktree `<WT>` 裡完成**一張**任務卡。先讀卡片列出的函式與它們的呼叫端，再動手；改 `render.py` 前另讀 `docs/spike-ffmpeg.md`。
測試指令（卡片寫的 **PYT** 就是這個；不能跑指令的模型略過，由協調者代跑；跑其他 Python 指令也要帶同樣的 `PYTHONPATH`）：
`cd <WT> && PYTHONPATH="$PWD" SMARTCUT_FIXTURES=/Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo/.fixtures_cache /Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo/.venv/bin/python -m pytest -q -p no:cacheprovider <測試檔>`
**WEB**＝用瀏覽器跑 `smartcut/web/test.html`，由協調者執行。
卡片有寫名稱的測試請照名稱建立，驗收表會用。

1. 只改卡片「檔案」那幾行列出的程式與測試；其他檔案唯讀。需要改別的檔案就停下來說明。
2. 不 commit、不 push、不切分支、不動主 repo（`…/smvideo`），只在指定的 worktree 工作。
3. 最小改動：不重構、不改名、不順手格式化、不加依賴、不加設定項。沿用既有函式。
4. 使用者看得到的字串用繁體中文；時間一律整數毫秒；不得改寫 `Cue.text`。
5. 不改 `CONTRACT_VERSION`、`models.py`、`contracts/schemas`、`docs/`、`mock_api.js`（由最後一張卡 T14 統一做；你就是 T14 時不受此限）。你改變了哪些契約語意，寫在回報的「契約影響」。
6. 每個修正至少一個測試，而且**在舊程式上會失敗**。不得新增 skip、xfail、放寬容差或刪斷言來通過。不呼叫真實模型、不用真實金鑰、不碰 `~/Desktop/小法課程` 與使用者的詞庫。既有測試只有卡片點名的才可以改預期值；其他既有測試失敗，代表你的改法有問題。
7. HANDOFF「不可退步的行為」：輸出不得等於任何輸入檔；清理只限輸出下的 `.work`；來源換過要擋輸出；改狀態或寫檔的 API 一律非 GET；背景工作寫回時保留目前的狀態欄位；未經確認不得輸出。
8. 行號以 499e115 為準，可能因前面的合併而位移，以函式名稱為準。
9. 回報：改了哪些檔案與函式、測試指令與結果、契約影響、沒做到或不確定的地方。

---

## 4. 任務卡

### 第 1 波

#### T01　輸出器：99 段上限與輸出檔保護　【sonnet high】
**項目**：必修 1、S4、S11、S14、S24（render 部分）。**理由**：唯一的「高」嚴重度，牽涉 ffmpeg 運算式與搬檔。**相依**：無。
**檔案**：`smartcut/core/render.py`；測試 `tests/integration/test_render.py`。

**做法**
1. `_lead_audio_filter`（816–836）：ffmpeg 對 `a+b+c…` 有巢狀上限，99 個 `between()` 就解析失敗。新增模組函式，把加總改成兩兩加括號：
   ```python
   def _balanced_sum(terms: list[str]) -> str:
       """兩兩加括號的加總：ffmpeg 運算式一長串相加超過 98 項會解析失敗。"""
       if len(terms) == 1:
           return f"({terms[0]})"
       mid = len(terms) // 2
       return f"({_balanced_sum(terms[:mid])}+{_balanced_sum(terms[mid:])})"
   ```
   回傳改為 `noise=drop='gt(n\\,0)*{_balanced_sum(windows)}'`。不要改每一項 `between()` 的內容。
2. S4，`_Job.run`（1032–1042）：目前只在加上「（驗證未通過）」**之前**檢查撞名。在 `produced` 的最終檔名算完、第一個 `os.replace` 之前，對每個 target 跑 `is_input_file(self.ctx.project, target)`，撞到就丟 `_RenderError`（訊息比照 `_reject_input_overwrite`）。要全部檢查完才開始搬。
3. S11，`_label_spans`（452–504）：建 `segments` 字典時就排除 `Flag.ORPHAN`，下方 `for seg in cutlist.segments` 改走這個字典的值。空檔的 `neighbor in segments` 自然也排除孤兒。
4. S14，`run()`：這次沒有要 ASS（`not self.spec.subtitle.ass`）、而且這支輸出成功、目的地已有 `<檔名主幹>.ass` 時，在 `self.warnings` 加一句「資料夾裡的〈檔名〉.ass 是先前輸出的，時間可能和這次的影片不同步」。**只警告，不刪、不改名。**
5. S24：614、667、783、1190 的 `"0:v:0"` 改 `"0:V:0"`（大寫 V 會略過封面圖）。965 是檢查成品，不改；聲音的 `0:a:0` 不改。

**不可做**：不改切點、`-ss`／`-t`、mkv 偏移修正；不改 `_reject_input_overwrite` 的既有呼叫；不動 `cleanup()`（`.work` 由 T03 處理）。
**測試**
- `test_copy_with_more_than_98_pieces`：組 100 個以上的短片段走 `render()`，狀態 done、長度驗證通過。**片段多不代表條件多**：要攔截 `_lead_audio_filter` 的回傳，確認裡面的 `between(` 至少 99 個（來源要有 B-frame、聲音可直接複製）。素材太短就自製一支低解析度長片。單測超過約 20 秒才標 `slow`；標了就要在回報附上實際跑過的結果。
- `test_balanced_sum`（不跑 ffmpeg，必備）：1、2、3、98、99、220 項；項數與順序不變，加總自己的括號深度 ≤ 9（用 `x` 這種不含括號的項目測，避免把 `between()` 的括號算進去）。
- `test_source_video_maps_skip_cover_art`：攔截 `run_ffmpeg` 的參數，remux、copy、重新編碼、測速四條路徑的來源視訊都是 `0:V:0`。
- `test_failed_name_never_overwrites_input`：影片與字幕各一例；來源檔就叫 `<stem>（驗證未通過）…`，monkeypatch `_verify` 回報失敗，來源位元組不變、結果 failed。
- `test_orphan_segment_does_not_label_pieces`：孤兒段落蓋住片段中間，`_label_spans`／`_subdivide` 不出現它的 `unit_id`。
- `test_stale_ass_is_reported_not_deleted`：先放一個 `.ass`，關 ASS 輸出，警告有檔名、檔案內容不變；開 ASS 時不警告。

**驗收**：PYT `tests/integration/test_render.py tests/unit/test_render_source_check.py` 全過，且 `grep -c '"0:v:0"' smartcut/core/render.py` 為 0。

---

#### T02　學生版重疊區、確認 hash、精華扣除刪除　【sonnet high】
**項目**：必修 2b、D3、D4。**理由**：改錯會讓不該給學生的內容流出，或讓舊確認繼續有效。**相依**：無。
**背景**：D3＝切點調過又調回原位，視同沒調過，學生版照剪和鄰段重疊的部分。D4＝精華要扣掉使用者親自按「套用」的刪除，未審核的不動。
**檔案**：`smartcut/core/plan.py`、`smartcut/core/project_io.py`；測試 `tests/unit/test_plan.py`、`tests/unit/test_project_io.py`；`contracts/examples/render_specs.example.json`。

**做法**
1. `plan.py` `student_cut`（380）：`if seg.user is None:` 改成 `if seg.effective == seg.snapped:`，註解寫明「調過又調回原位視同沒調過」。
2. `project_io.py` `_cutlist_part`（352–377）：每個 segment 加 `user`（bool，是否有手動範圍）、`locked`、`snapped`、`outline`、`range_index`、`overlap`（只取 `[_span(o.original) for o in s.overlap]`）、`orphan`（bool）。同步更新 `compute_confirm_hash` 的說明。
3. `plan.py` `highlights()`（315–343）：先算 `removed = [r.span for r in self.cutlist.removals if r.decision == Decision.APPLY]`，`intervals.subtract([span], used + self.cut)` 改成再加 `removed`。還有其他精華可輸出時，被 `removed` 整段扣光的候選（`intervals.subtract([span], removed)` 為空）在 `notes` 列出「精華片段 H00x 的內容已全部被你套用的刪除扣掉，沒有輸出」。**全部**都被扣光時維持現狀回傳 `None`（不產生空的輸出），畫面提示由 T13 負責。專案裡的候選與勾選不變。
4. **精華用 copy 時不可帶回刪掉的內容**：規則是「實際會切到的範圍碰到任何一段已套用的刪除，這支就改用重新編碼」，不論刪除在候選裡面、前面或後面（例：候選 10.3 秒起、刪除 9.9–10.2 秒、前一個關鍵影格在 9 秒，copy 會把刪掉的整段帶回來）。
   - `_Planned` 加欄位 `protected: tuple[Span, ...] = ()`，`highlights()` 填入**全部** `removed`。
   - `_pieces`（545–551）已算好 `reach`（關鍵影格起點到終點＋片尾多帶的長度），沿用它：`planned.protected` 非空，而且「沒有關鍵影格資料」或 `reach` 和 `intervals.union(planned.protected)` 有交集時，回傳 `REENCODE`＋`plain`，警告「copy 模式的關鍵影格切點可能帶回你已套用刪除的內容，本支改用重新編碼」。學生版原本的判斷與警告文字不變；其他成品的 `protected` 都是空的，行為不變。
5. `render_specs.example.json`：只更新 `highlights` 那一筆。正確答案（已實算）：H011 由 1659000–1728500 拆成 1659000–1690500 與 1694000–1728500，兩段的 `labels`、`origin_ids` 相同，`expected_duration_ms` 由 412500 變 409000。其他各筆必須一字不變。

**不可做**：不要用 `_removal_applies()`（它會把「待定的靜音」也算進去，違反 D4「未審核的不動」）；不要在 `apply_edit` 把 `user` 清成 null；不動 `unreviewed_policy`；不改精簡版、單元、主軸。
**會壞、可以改的既有測試**：只有 `test_matches_example_render_specs`（改範例檔，不改測試）。
**測試**
- `test_plan.py::test_student_cut_when_adjusted_back_to_auto`：比照 `test_student_cut_takes_whole_overlap`，`user = snapped` 時結果與沒調過相同；真的不同時照使用者的範圍。
- `test_plan.py::test_highlights_drop_only_applied_removals`：apply 被扣掉；pending 靜音、pending 口誤、pending 手動、reject 都不扣；整段扣光有提示；刪除在中間時拆成兩段、標籤相同；同一刪除跨兩個候選；學生版剪除與 D4 同時存在。
- `test_plan.py::test_highlights_copy_never_brings_back_applied_removals`（預期值已在複本試過）：刪除在候選前面且關鍵影格會跨到→重新編碼；在前面但碰不到→copy；起點正好在關鍵影格上、刪除緊貼在前→copy；緊接在終點後 300 毫秒內→重新編碼；很遠→copy；沒有關鍵影格資料而且有任何已套用刪除→重新編碼；只有 pending 刪除→copy。精簡版 copy 不受影響。
- `test_project_io.py`：比照既有 `test_output_affecting_change_changes_hash` 的參數表，加 `user` 等於 `snapped`、`locked`、`snapped`、`outline`、`overlap`、孤兒旗標。

**驗收**：PYT `tests/unit/test_plan.py tests/unit/test_project_io.py tests/unit/test_models.py tests/integration/test_server_edit.py tests/integration/test_server_support.py` 全過；`git diff contracts/examples` 只動到 `highlights`。

---

#### T03　重新分析合併、`.work` 清理、只讀一次字幕　【sonnet high】
**項目**：必修 2a、必修 5（D2）、S5、S7、S24（pipeline 部分）。**理由**：大綱合併影響使用者修改的保留。**相依**：無。
**檔案**：`smartcut/core/pipeline.py`；測試 `tests/integration/test_pipeline.py`。

**做法**
1. **2a**，`_merge_nodes`（509–519）與 `_merge_outline`（522–545）：Item 的 `mine.student_note is None`、`node.student_note is not None`，而且 docx 確實變過（`old.source.sha1 != new.source.sha1`）時，保留新版的 `student_note`，其他欄位仍用使用者的。
   - docx 沒變就照舊用使用者的值。GUI 清空編註會存成 `null`，和「本來就沒有」長得一樣；少了這個條件，使用者清掉的編註每次重新分析都會跑回來。
   - 雙方都有編註但不同、或新版拿掉編註：沿用使用者的，靠既有的 `OUTLINE_SOURCE_CHANGED` 提示核對。
   - docx 有變時分不出「本來就沒有」和「使用者清掉的」，一律採用新版：寧可多剪並提示，不要漏剪。
   - `_merge_outline` 改回傳 `(大綱, 仍在大綱裡的改過節點 ID, 採用新編註的細項 ID)`；`analyze`（316）跟著改，有第三項時 `_add_issue(cutlist, "STUDENT_NOTE_ADOPTED", …)`，訊息列出細項標題，refs 是細項 ID。
2. **必修 5**：`_merge_nodes` 不再把新大綱沒有的節點加回來（拿掉 `edited.values()`）；`_merge_outline` 拿掉 `vanished`。`edited_ids` 只含仍在新大綱裡的節點。原段落會由 `build_cutlist` 自動標 `ORPHAN` 保留、不輸出，不用另外處理。
   - `_remap_outline_ids` 的 `OUTLINE_NODE_LOST`（452–454）：使用者改過的節點排在前面並加「（你改過）」，訊息結尾補「不會放回大綱，也不會輸出」。
   - 保留 91 起的編號機制（`_LOST_NO`）：勾選與學生版決定仍靠它避免撞號。
3. **S5**，`render_all`（799–846）與 `_render_sources`：每次輸出用自己的暫存資料夾，不碰 `.work` 裡其他東西。
   - 取得鎖之後建立 `run_root = Path(tempfile.mkdtemp(prefix="smartcut-", dir=work_root))`（先 `work_root.mkdir(exist_ok=True)`），並在裡面放一個空的標記檔 `.smartcut-run`。`source.mp4` 與每支的 `<key>` 資料夾都改放在 `run_root` 裡。
   - 清當掉的殘留：**只有真的拿到鎖時**（`_lock_output` 回傳不是 None），刪除 `work_root` 下名稱是 `smartcut-*`、不是符號連結、而且**含有標記檔**的資料夾。沒拿到鎖（檔案系統不支援）就不清，可能是別的執行個體正在用。
   - `finally` 只刪 `run_root`，再 `work_root.rmdir()`，不是空的就留著。
   - 「來源檔位於暫存資料夾」與「`.work` 是符號連結」的檢查維持不變。模組說明第 10 行同步改。
4. **S7**：`plan(project, cues=None)`，有給就不再 `load_cues`；`render_all` 改呼叫 `plan(project, cues)`。Facade 介面不變。
5. **S24**：897 的 `"0:v:0"` 改 `"0:V:0"`。

**不可做**：不新增 `edited_fields` 或任何專案檔欄位；不改 `_match_nodes` 的配對規則；不改鎖的行為；不處理 LLM 建議過期（T11 做）。
**會壞、可以改的既有測試**：`test_merge_outline_keeps_edited_nodes_missing_from_new_docx`（改成「不放回」並改名）、`test_render_progress_failure_and_summaries` 的 `work_dir` 路徑、`test_render_all_unlinks_symlinked_remux_target`（改成確認使用者放在 `.work/source.mp4` 的連結與它指向的檔案都沒被動到）。`work_dir` 斷言改成「在 `.work/smartcut-*/` 之下、最後一層是 `<key>`」。
**測試**
- `test_reanalyze_adopts_new_student_note`：改過標題 → docx 補編註 → 分析：標題是使用者的、編註是新的、學生版有剪、有提示。
- `test_reanalyze_keeps_cleared_student_note_when_docx_unchanged`。
- `test_reanalyze_does_not_revive_deleted_unit`：改過單元與其細項、docx 刪掉該單元 → 大綱沒有第 91 號、`plan` 沒有 `unit:U91`、段落是 ORPHAN、提示含「你改過」；再分析一次不重複提示。
- `test_render_all_keeps_foreign_files_in_work`：`.work/別人的檔案`、`.work/smartcut/私人檔案`、沒有標記檔的 `.work/smartcut-abc/` 在成功、失敗、取消後都還在；本次的暫存資料夾不在。
- `test_render_all_cleans_crashed_run_only_with_lock`：有標記檔的殘留會清掉；`_lock_output` 回傳 None 時不清。
- `test_render_all_loads_cues_once`：一次 `render_all` 只呼叫一次 `load_cues`，而且規劃與 `RenderContext.cues` 是同一份內容（不要數 `read_bytes`，快取沒命中時本來就會讀兩次檔）。
- `test_shared_remux_skips_cover_art`：攔截參數，`_render_sources` 用 `0:V:0`。

**驗收**：PYT `tests/integration/test_pipeline.py tests/integration/test_render.py tests/unit/test_merge_results.py` 全過。

---

#### T04　首尾相接的字幕各算一句　【sonnet high】
**項目**：必修 7（D1：首尾相接的字幕各算一句，只有時間真正重疊才合併）、S13（接受過的 LLM 刪除改回待定後，重新分析不可消失）。**理由**：程式只改一個字元，但牽動所有切點與 7 個既有測試的預期值，要逐一判斷新值是否合理。**相依**：無。
**檔案**：`smartcut/core/snap.py`、`cutlist.py`、`highlights.py`（只改說明）、`smartcut/web/components/segment_layer.js`；測試 `tests/unit/test_snap.py`、`test_cutlist.py`、`test_highlights.py`、`test_srt.py`。

**做法**
1. `snap.py` `build_groups`（33）：`<=` 改 `<`，只有真正重疊才合併。函式與模組說明改成「重疊才合併；相接的各自成組」（第 6 行的「也不相接」要拿掉）。
2. `segment_layer.js:39` 同樣改 `<`，34 行註解同步。
3. `cutlist.py`：第 17、507、510 行的說明與 `reason` 文字拿掉「相接」（現在只有重疊才會一起刪），程式邏輯不動。`GENERATOR_VERSION`（93）改 `"2.0.0"`，之後才分得出清單是新規則還是舊規則產生的。
4. `highlights.py` 第 10、174 行的說明同步。
5. **S13**，`cutlist.py:540–541` `user_owned`：`r.source is RemovalSource.USER` 改成 `r.source in (RemovalSource.USER, RemovalSource.LLM)`。

**不可做**：不改 `snap_start`、`snap_end`、`_silence_removals`、`disfluency`；不調門檻；不動 `intervals.union` 與 copy 片段合併的「相接也合併」規則（那是時間區間，不是字幕句子）。遇到相接句子切點緩衝為 0 是正確結果。
**會壞、可以改的既有測試（實測共 7 個）**：`test_snap.py` 的 `test_build_groups`、`test_assert_no_mid_cue`、`test_cut_points_never_mid_sentence`（要改的是輔助函式 `brute_mid` 的 `<=`；它是隨機測試，不一定每次失敗）；`test_cutlist.py` 的 `test_touching_cues_removed_together`、`test_retake_touching_the_first_take_is_not_removed_with_it`（新預期：只刪前一次那句 `C0001`，重講那句保留）；`test_highlights.py::test_touching_cues_cannot_be_split`（新預期：可切成數段，每段在長度上限內）；`test_srt.py::test_synthetic_snap_retime`（相接的兩句**不**同組、重疊的仍同組）。測試名稱跟著新語意改。
**測試**
- `test_cutlist.py::test_continuous_subtitles_do_not_stretch_segments`：約 500 句完全首尾相接、數個細項；每段相對大綱時間的延長不超過「一句＋緩衝」，切點都在字幕邊界。
- `test_cutlist.py::test_llm_removal_reset_to_pending_survives_reanalysis`。

**驗收**：PYT `tests/unit/test_snap.py tests/unit/test_cutlist.py tests/unit/test_highlights.py tests/unit/test_srt.py tests/unit/test_plan.py tests/unit/test_disfluency.py` 全過，`test_snap.py` 連跑 3 次；`node --input-type=module -e` 匯入 `segment_layer.js` 的 `buildGroups` 驗證相接 2 組、重疊 1 組（匯入失敗就由協調者用 WEB 驗）。

---

#### T05　CLI 寫檔保護與提示、伺服器磁碟檢查　【sonnet high】
**項目**：必修 4（CLI 與共用檢查）、S3、S6、S17、S18。**理由**：寫錯會蓋掉使用者的修改。**相依**：無；T10、T11 會用到這裡新增的方法。
**檔案**：`smartcut/cli.py`、`smartcut/server/state.py`；新測試檔 `tests/integration/test_cli_safety.py`。

**做法**
1. **必修 4**，`_cmd_render`（296–318）：在 `_load` **之前**記下 `file_stamp(專案路徑)`；使用者回答之後、設定 `project.review` 與 `save_project` 之前再比一次（已確認過、不必詢問的路徑也在開始輸出前比）。不同就丟 `CliError("專案檔在等待期間被修改過（可能是 GUI 存檔），沒有輸出；請重新執行一次。")`，不寫檔。`--yes` 也一樣要比。
   輸出完成後寫回結果（327–329）與 S6 的寫回共用一個小函式：
   ```python
   def _update_latest(project_path, mutate) -> bool:
       """重新讀最新的專案檔、套用 mutate(latest)、存檔。讀取到寫入之間檔案又被改過就重來，最多 3 次；仍不行回傳 False，不覆寫。"""
   ```
   每次重讀前記 `file_stamp`，存檔前再比。重來而不是直接放棄：輸出或 AI 分析可能跑了很久，結果不該因為 GUI 剛好存檔就丟掉。`latest.id` 和原本不同（同資料夾換成別的專案）時不寫回。輸出結果沒寫回時用 `_note` 說明「影片已輸出，但專案檔沒有更新輸出紀錄」，結束碼照輸出結果；LLM 建議沒寫回時丟 `CliError`。
2. **`state.py`** 新增方法，供第 2 波使用（名稱與行為固定）：
   ```python
   def ensure_current_on_disk(self) -> None:
       """專案檔被別的程式改過時擋下確認與輸出：畫面上的內容已不是磁碟上的版本。"""
       if self.changed_on_disk():
           raise _error(409, "PROJECT_CHANGED_ON_DISK", "專案檔已被其他程式修改，請先重新載入專案再確認輸出")
   ```
3. **S3**，`_cmd_export_csv`（351–360）：寫入前檢查目標不是影片／字幕／大綱（用 `render.is_input_file`），也不是專案檔或 `.bak`（存在時用 `os.path.samefile`）。是就丟 `CliError`。檢查要在 `mkdir` 之後、`export_csv` 之前。
4. **S6**，`_store_suggestions`（394–404）：進入函式就先記下分析時的 `project.id` 與 `project.inputs.srt.sha1`（呼叫端已先跑過 `_cues_of(project)`，所以這是**模型實際看到的**字幕，不是專案檔舊的紀錄）。在 `_update_latest` 的 `mutate` 裡對 `latest` 呼叫 `_cues_of(latest)`，這會把它的 sha1 更新成**現在磁碟上**的字幕，再比兩者與 `id`；不同就丟 `CliError`，說明專案或字幕在分析期間換過、建議沒有寫入。建議編號依 `latest` 重新接續（現有做法）。
5. **S17**：輸出完成後，在每支結果下印 `result.warnings`，摘要已印過的不重印；格式同摘要的「    注意：…」。
6. **S18**：指定 `--only` 且需要確認時，在詢問前多印一行：「注意：這次確認適用整個專案（共 N 支），之後不加 --only 也會直接輸出其他成品。」`N` 用完整規劃的支數。

**不可做**：不加檔案鎖；不改確認是專案級的設計；`cli.py` 頂層不可匯入重量級模組（維持函式內匯入）；不改 `_cmd_analyze` 現有的「外部改過就把原檔改名保留」做法（它沒有遺失資料）。
**測試**（用範例專案存到 `tmp_path`，stub `pipeline.plan`／`render_all`，不需要 ffmpeg；可參考 `test_reanalyze_flag.py` 的 CLI 測試）
- `test_render_aborts_when_project_changed_while_asking`：詢問期間改寫專案檔再答 y：結束碼 1、檔案位元組等於外部寫入的版本、沒有呼叫輸出。沒被改時照常輸出並記錄確認。
- `test_export_csv_never_overwrites_inputs_or_project`：`--out` 指到字幕、專案檔、`.bak`、來源的硬連結：都拒絕且內容不變；一般路徑可寫。
- `test_llm_result_rejected_after_project_or_srt_swap`：LLM 寫回前換掉專案 `id`、或換掉 SRT：拒絕、檔案不變；沒變時照常加入。
- `test_result_write_back_retries_when_project_changes`：重讀之後、存檔之前檔案又被改一次：重來後兩邊的修改都在；每次都被改：不覆寫；輸出結果只警告、結束碼不變，LLM 建議則結束碼 1。
- `test_render_prints_result_warnings_once`、`test_only_explains_project_wide_confirmation`。
- `test_ensure_current_on_disk`：外部改檔後丟 409 `PROJECT_CHANGED_ON_DISK`，自己存檔後不丟。

**驗收**：PYT `tests/integration/test_cli_safety.py tests/integration/test_pipeline.py tests/integration/test_reanalyze_flag.py tests/unit/test_window_close.py` 全過；`python -X importtime -c "import smartcut.cli"` 不含 fastapi。

---

#### T06　LLM：精華長度、切點驗證、建議簽章　【sonnet high】
**項目**：必修 8a、8c（簽章）、S15。**理由**：驗證規則多，匯入與三條呼叫路徑共用。**相依**：無；T10、T11 會用到 `cue_signature`。
**檔案**：`smartcut/core/llm/bundle.py`、`importer.py`、`schema.py`；測試 `tests/unit/test_llm_*.py` 四個檔。

**做法**
1. **8a**，`chunk_requests`（bundle.py 263–269）：資料有 `limits` 時，依「該單元字幕總長 ÷ 所有單元字幕總長」等比縮放 `target_ms`、`min_ms`、`max_ms`（四捨五入成整數）。沒有任何 chunk 時回傳空清單；字幕總長為 0（全是零長度字幕）時不縮放，不可除以零。`build_input`／`export_bundle` 不變，因為手動匯出是一次給全部單元。說明一併更新。
2. **8c**，`schema.py` 新增（放這裡是因為 `pipeline` 匯入 `bundle`／`importer` 會循環匯入）：
   ```python
   CUES_KEY = "cues_sha1"
   def cue_signature(cues: Sequence[Cue], evidence_ids: Sequence[str], payload: dict[str, Any]) -> str:
       """建議所依據字幕（證據＋payload.span 範圍內）的編號、時間與文字的雜湊；重新分析後不同就代表建議過期。"""
   ```
   依 `(start_ms, end_ms)` 排序後雜湊 `id、start、end、text`。`Importer._accept` 建立 Suggestion 時寫進 `payload[CUES_KEY]`；`_key` 的排除清單加上它，重複判斷才不受影響。
   **放在 `payload`，不加模型欄位、不加新狀態**：專案檔結構不變，舊版 app 仍打得開。外部模型的結果 schema 也不加這個欄位，由程式自己算。
3. **S15 切點**，`_cut_points`（226–230）：保留「落在句子中間」的檢查，再加「起點必須等於某句的 `start_ms`、終點必須等於某句的 `end_ms`」，否則 `_Reject("切點必須是某一句字幕的起點／終點", field)`。
4. **S15 超大整數**，`schema.py` `_is_type` 的 `number`：`math.isfinite` 對超大整數會丟 OverflowError。改成先排除 `bool`（維持現狀：`true` 不是數字），真正的整數直接通過，只有 float 才用 `math.isfinite`；0–1 的範圍檢查會接著拒絕太大的值。

**不可做**：不改 prompt 的其他規則、不改 `Scope`、不呼叫真實模型；不自動把切點搬到最近的字幕（工具不自己猜）。
**測試**
- `test_chunk_requests_split_highlight_budget`：各單元 `target_ms` 加總與設定值相差不超過單元數（四捨五入）、長單元分到較多；`export_bundle` 仍是整份目標；沒有 chunk、全是零長度字幕時不出錯。
- `test_suggestion_records_cue_signature`：有簽章；證據時間、文字或 span 內其他句改變時簽章不同；同一筆重複匯入仍被判重複。
- `test_cut_points_must_be_cue_edges`：字幕 1000–2000，回傳 700–2500 被拒；1000–2000 通過。
- `test_huge_integer_rejects_only_that_item`：`confidence`、`score` 為 `10**400`、`True`、`False`、`NaN`、`Infinity` 都只拒絕那一筆，同批其他筆成功。

**驗收**：PYT 四個 `test_llm_*.py`＋`tests/integration/test_server_io.py tests/integration/test_server_llm_cli.py tests/integration/test_pipeline.py` 全過。

---

#### T07　`report.md` 統計　【haiku】
**項目**：S10。**理由**：單檔、規則明確。**相依**：無。
**檔案**：`smartcut/core/reports.py`；測試 `tests/unit/test_reports.py`。

**做法**
1. `_policy_action`（103–110）的對照表加 `RemovalKind.MANUAL.value: PolicyAction.APPLY`（契約：待定的手動刪除一律視為套用，實際輸出就是這樣做）。模組開頭說明同步。
2. 段落統計排除孤兒：`live = [s for s in cutlist.segments if Flag.ORPHAN not in s.flags]`，`seg_total`（262）與摘要「內容段落：N 段」（283）改用 `live`；有孤兒時在該行後面補「（另有 N 段對應的大綱已不存在，未計入）」。「各段長度」表也只列 `live`，表列加總才會等於合計；孤兒仍會出現在「剪輯清單提示」。
3. 待確認重複計數（266–268、341–363）：同一件事只算一次、只列一次。
   - `GAP_PENDING` 的 Issue 不計不列（空檔本身已列）。
   - `PENDING_REVIEW` 的段落，若已有待確認 Issue 的 `refs` 指到它，就不另外計、不另外列。
   - `flagged_pending` 只從 `live` 取。
   - 「清單提示」那幾行後面補上 `refs`（格式同「剪輯清單提示」的「（S0017, C0320）」）：Issue 的訊息本身不一定有段落 ID（例如範例的 `I002`），拿掉段落那一行後要靠它才找得到。
   - `pending_count` 直接用 `len(pending_lines)`，不另外算，摘要與清單永遠一致。

**不可做**：不改章節、不改 copy 未生效的計算、不改表格欄位。
**可以改的既有測試**：`test_report_pending_items_and_typos` 中「段落 S0017」那一行（改成檢查 `S0017` 由 `I002` 的提示列出）。
**測試**：待定手動刪除有計入刪除時間且狀態是「未審核，依設定套用」；孤兒不計入段數、表格與合計，但「剪輯清單提示」仍有；一個重疊 Issue 涉及兩段只算一次；沒有對應 Issue 的 `PENDING_REVIEW` 段落仍會列出；待確認數等於清單行數；在「待確認項目」一節裡 `G001` 只出現一次（其他章節仍可列）。測試名稱：`test_report_counts_pending_manual_removal`、`test_report_excludes_orphans`、`test_report_pending_items_listed_once`。
**驗收**：PYT `tests/unit/test_reports.py` 全過。

---

#### T08　前端小修：加入詞庫、CSV 退回原因、按鈕與錯誤訊息　【agy neon high】
**項目**：必修 6、S20、S22、S2（按鈕）。**理由**：都是定點修改；測試由協調者代跑。**相依**：無。
**檔案**：`smartcut/web/js/views/subtitles.js`、`cutlist_table.js`、`project.js`；測試 `smartcut/web/test.html`。

**做法**
1. **必修 6**，`subtitles.js` `typoRow`（315–337）「加入詞庫」：
   - `const dictText = t.fixed_text ?? t.suggestion;`，送出 `{ decision: "fixed", fixed_text: dictText, add_to_dict: true }`。
   - 停用條件改成 `!dictText || dictText === t.original`；提示文字改成 `把「${t.original}→${dictText}」加入錯字詞庫，並套用`，不能用時仍是「沒有可用的建議」。
   - 「改成建議」按鈕不變。
2. **S20**，`cutlist_table.js` `importCsvFile`（349–376）：有退回列時列出原因。做一個小函式把 `preview.rejected` 變成 `第 {index} 列 {id} {field}：{reason}`，最多 10 筆，其餘寫「…還有 N 筆」。
   - 有變更：`confirmDialog` 的第一個參數可以是 DOM 節點，改傳原句＋清單（用檔案已匯入的 `h`）。
   - 沒有變更但有退回：用同樣內容開對話框，只有「關閉」（用 `components/modal.js` 的 `openModal`）；都沒有時維持 toast。
   - 真正匯入後，完成訊息用**那次回傳**的 `changed`、`rejected` 數量，不用預覽的。
3. **S22**，`project.js` `create()`（246–265）：`store.newProject` 成功後，`startAnalyze` 用自己的 `try/catch`，失敗時 `toastError(error, "專案已建立，但無法開始分析")`；建立本身失敗才顯示「建立專案失敗」。
4. **S2**，`project.js` `refreshAll()`（496–505）：`reanalyzeButton.disabled` 加上 `Boolean(store.activeJob("render"))`，並在停用時設 `title = "輸出進行中，完成或取消後才能重新分析"`。`showJob`（184）對非 analyze 工作直接 return，要改成仍呼叫 `refreshAll()`，輸出開始與結束時按鈕才會更新。`render.js:499` 已有同樣判斷，不用改。

**不可做**：不改 `mock_api.js`、`store.js`、`api.js`、CSS；不要用 `innerHTML`（字幕是不受信任的內容）。
**測試（加在 `test.html`，比照 661、724 行掛載畫面的寫法）**
- 「加入詞庫：用自行輸入的字」：字幕分頁的錯字表預設只列「待處理」，先把篩選切到「全部」；T002 先 `store.patchTypo("T002", {decision:"fixed", fixed_text:"自訂字"})`，再按該列「加入詞庫」，攔截到的請求 `fixed_text` 是「自訂字」、`add_to_dict` 為 true。
- 「CSV：有變更也有退回」「CSV：只有退回」「CSV：超過十筆與 HTML 字元」三個測試：用替身改寫 `api.importCsv` 的回傳；第三個確認只列 10 筆＋「還有 N 筆」，而且 `<b>` 以文字顯示、沒有變成元素。第一個同時確認完成訊息用的是正式匯入的數量。
- 「建立成功但分析失敗」：專案分頁，`store.startAnalyze` 改成 reject，建立後 toast 含「專案已建立」，不含「建立專案失敗」。
- 「輸出中不能重新分析」：專案分頁，有進行中的 render 工作時「重新分析」停用，結束後恢復。

**驗收（協調者跑）**：WEB 0 失敗、通過數 ≥ 50（44＋6）；`node --check` 三個檔。

---

#### T09　雜項：存檔框、封面圖、金鑰偵測、建置腳本　【haiku】
**項目**：S8、S24（預覽）、S23、S25。**理由**：四處互不相干，各數行。**相依**：無。
**檔案**：`smartcut/server/native.py`、`smartcut/server/media.py`、`smartcut/core/ffbin.py`、`packaging/build.sh`；測試：**新檔** `tests/unit/test_native_save.py`；**既有檔案、只能在後面追加** `tests/integration/test_media_env.py`、`tests/integration/test_server_media.py`（不可重建或改寫原有內容）。

**做法**
1. **S8**，`native.py:68–70`：**只有在程式自己補了副檔名**而且補完的路徑已存在時，不可覆寫：這條路徑用 `path.open("xb")` 寫入（檢查與建立是同一步），接住 `FileExistsError` 後改丟同類例外，訊息「〈檔名〉已經存在，沒有覆寫；請換一個檔名，或在對話框直接選取原檔」。使用者在對話框選了完整檔名時，系統已問過是否取代，照常寫入。
2. **S24**，`media.py:113`：`"0:v:0"` 改 `"0:V:0"`。
3. **S23**，`ffbin.py:196`：`ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN` 任一有值就是 True（與 `routes_io.py:28` 一致）。
4. **S25**，`build.sh:21–39`：
   - PyInstaller 改輸出到每次新建的唯一資料夾 `CAND=$(mktemp -d "$REPO/build/candidate.XXXXXX")`（`--distpath "$CAND"`，用 `trap` 在結束時刪除），不可能和 `$OUT` 相同，任何 `$OUT`（包括 `build/dist`）裡的舊 app 都不會被它先清掉；原本「`$OUT` 是 build/dist 就不搬」的判斷拿掉。
   - 函式庫路徑檢查與 `codesign --verify` 都對 `$CAND/smartcut.app` 做，全部通過才替換。
   - 替換：舊 app 先改名成同資料夾的 `.smartcut.app.old.$$`，再 `mv` 新 app；失敗就刪掉半套的新 app、把舊的改名回來並結束碼 1；成功才刪備份。

**不可做**：除 `--distpath` 外不改 PyInstaller 參數；不改簽章方式與對話框的其他行為；不改預覽快取的檔名。
**測試**：`test_native_save.py` 用假的 `webview` 模組與視窗：補副檔名撞名→丟例外且原檔不變；直接選完整檔名→覆寫；取消→None。`test_media_env.py::test_auth_token_counts_as_key`：只設 `ANTHROPIC_AUTH_TOKEN` 時 `llm_key_present` 為 True，都沒有時 False。`test_server_media.py::test_preview_skips_cover_art`：攔截 `run_ffmpeg` 參數，用的是 `0:V:0`。
**驗收**：PYT `tests/unit/test_native_save.py tests/integration/test_media_env.py tests/integration/test_server_media.py` 全過；`sh -n packaging/build.sh`。實際建置與失敗還原在關卡 3 由協調者跑。

---

### 第 2 波（從通過關卡 1 的 `fix/int` 開分支）

#### T10　編輯端點：還原切點、字幕讀不到、重疊錯字、接受建議　【sonnet high】
**項目**：必修 2c、4（confirm）、8b、8c（接受時）、S1、S12。**理由**：2c 與 S1 是同一個流程的兩個漏洞，要一次在共用處修好。**相依**：T02、T03、T04、T05、T06（都已合併）。
**可直接使用的既有函式**：`ServerState.ensure_current_on_disk()`（專案檔被別的程式改過時丟 `409 PROJECT_CHANGED_ON_DISK`）；`smartcut.core.llm.schema` 的 `CUES_KEY` 與 `cue_signature(cues, evidence_ids, payload) -> str`（建議所依據字幕的雜湊，匯入時已寫進 `payload[CUES_KEY]`）；`smartcut.core.snap` 的 `build_groups`、`snap_span`。
**檔案**：`smartcut/server/edits.py`、`routes_edit.py`、`routes_io.py`；測試 `tests/integration/test_server_edit.py`、`test_server_io.py`。

**做法**
1. 從 `patch_outline_node`（163–175）抽出共用函式：
   ```python
   def rebuild_cutlist(project, cues) -> bool:
       """用快取的靜音區間重建剪輯清單與精華候選；字幕或快取讀不到時不動並回傳 False。"""
   ```
   `patch_outline_node` 改呼叫它，行為不變。
2. 新增 `sync_segments(project, cues) -> bool`（回傳 `reanalyze_needed`），**三個入口都用它**，在全部操作都套用到 `project.cutlist` 之後呼叫一次：
   - `cues is None` → 不重算，回傳 True（S1）。
   - 找出「過期段落」：沒有 `ORPHAN`、`locked=False`，而且大綱時間已經不同。**只比 `(start_ms, end_ms)` 數字**（同 `cutlist.py:628`）：大綱的時間是 `TimeRange`、段落的是 `Span`，直接用 `==` 永遠不相等，會變成每次微調都重建。目前大綱時間：有 `item_id` 取該細項 `ranges[range_index]`，否則取單元 `range`；**找不到對應的時間也算過期**（重建後會正確標成孤立）。
   - 有過期段落、而且它們都沒有 `user` → `rebuild_cutlist`（以目前的 `project.cutlist` 為 `prev`），失敗回傳 True（2c）。`build_cutlist` 結尾已包含 `refresh_with_cues`，不用再呼叫。
   - 有過期段落還留著 `user`（只送 `locked: false` 才會發生；畫面上沒有這個操作）→ 不重建，因為重建會丟掉使用者的範圍；照舊更新字幕欄位與空檔，回傳 True。
   - 沒有過期段落：照舊 `refresh_cues`＋`rebuild_gaps`，回傳 False。
3. 三個入口：`routes_edit.patch_segment`（patch 有 `user` 或 `locked` 時）、`edits.apply_edits`（批次裡有這種段落操作時，改成回傳 bool，`batch_edit` 傳給 `_commit(reanalyze=…)`）、`routes_io._import_csv`（只在有段落的 start／end 變更時；為 True 時設 `reanalyze_needed=True` 並清空 `review`，做法同 `_commit`）。其他編輯維持原本的 `refresh_cues`。`reanalyze_needed` 只設不清：重建成功也不可以把原本的 True 改成 False。
4. **S12**，`patch_typo`（214–230）：要設成 fixed 時，同一句已有另一筆 `fixed` 而且範圍重疊就回 `409 CONFLICT`，訊息指出是哪一筆、請先還原。**檢查要在寫入詞庫之前。**
5. **必修 4**，`confirm`（353）：進入鎖之後先 `state.ensure_current_on_disk()`。
6. **8b**，`_accept_highlight`（416–433）：
   - 單元已不在大綱裡 → 409。
   - `span = snap.snap_span(span, build_groups(cues), pre_pad_ms, post_pad_ms, limit_ms=影片長度)`，`cue_ids` 用最後的範圍取。
   - `item_id` 取同單元、非孤兒、與 span 重疊最長的段落的 `item_id`；都不重疊時為 None。
7. **8c**，`accept_suggestion`（295）：`payload` 有 `CUES_KEY` 而且和 `cue_signature(cues, …)` 不同 → `409 CONFLICT`「這筆建議是依舊的字幕產生的，字幕已改變，請重新分析」。`source == llm` 但沒有簽章的（舊版匯入的）一律回 `409 CONFLICT`「這筆建議是舊版匯入的，無法確認是否仍對得上目前的字幕，請重新產生」：它可能在舊版時就換過字幕又重新分析過，`reanalyze_needed` 看不出來。已接受的重複按接受維持現狀（不重做、回 200）。檢查要在套用任何修改之前。
8. `_accept_disfluency`（409–411）更新既有候選時加 `removal.source = RemovalSource.LLM`：範圍與種類已改成 LLM 的版本，之後改回待定再重新分析才會留下它。

**不可做**：字幕讀不到時不要拒絕編輯（要能存，但標記需要重新分析）；不要自動解除 `locked`；不要在 GET 端點改狀態；不改 `cutlist.py`。
**可以改的既有測試**：`test_server_edit.py` 裡接受 LLM 建議的案例要補上有效簽章（`_add_suggestion` 自動算 `payload[CUES_KEY]`；直接用範例專案 SG001、SG002 的案例先把簽章寫進專案）。原本的斷言不變，原本預期 409 的案例仍要因為**原本的原因**被擋，不是因為簽章。
**測試**（`opened` 夾具會把 `build_cutlist`、`apply_edit`、CSV 匯入換成假的，**2c、混合批次、CSV 要用 `make_client(facade)` 走真實程式**，寫法照 `test_patch_axis_unit_nos_rebuilds_segment_axis_ids`；不可改 `test_server_support.py`）
- `test_restore_after_outline_change_uses_new_time`：調切點 → 改該細項大綱時間 → 還原：有靜音快取時 `snapped` 依新大綱、`reanalyze_needed` 為 False；沒有快取時為 True 且舊確認作廢。單筆與批次各一；多段時間的細項用對 `range_index`；只送 `locked: false` 也處理。
- `test_normal_nudge_does_not_rebuild`：一般微調、以及大綱時間只有 `raw` 不同時，不呼叫 `build_cutlist`。
- `test_mixed_batch_rebuild_keeps_other_edits`：同一批含還原、另一段微調、刪除決定、空檔決定；重建後其他鎖定段落、手動刪除、已審核的決定、精華勾選與順序、各 ID 都還在。原本 `reanalyze_needed=True` 時重建後仍是 True。
- `test_edit_without_subtitles_requires_reanalysis`：SRT 暫時改名後改切點（單筆、批次、CSV）：修改有存、`reanalyze_needed` 為 True；只改 note 的 CSV 與 `dry_run` 不觸發。
- `test_overlapping_typo_fix_is_rejected`：重疊 fixed 回 409 且詞庫檔沒被寫入；另一筆是 ignored／pending、或只是相鄰時可以。
- `test_confirm_refused_when_file_changed_on_disk`：回 409 `PROJECT_CHANGED_ON_DISK`，`review` 不變。
- `test_accept_highlight_pads_and_sets_item`：候選前後有緩衝、不吃進相鄰句、有 `item_id`；單元不存在回 409。
- `test_stale_or_unsigned_suggestion_is_rejected`：字幕平移 4 秒後接受回 409、清單不變；先 `GET /api/review`（會更新專案裡的字幕 sha1）再接受也一樣；沒有簽章的一律 409。
- `test_reset_llm_removal_survives_reanalysis`：接受更新既有候選的口誤建議 → 改回待定 → 重新分析，仍在。

**驗收**：PYT `tests/integration/test_server_edit.py test_server_io.py test_reanalyze_flag.py test_server_support.py`（皆在 `tests/integration/`）全過。

---

#### T11　輸出／分析端點互斥、過期建議清除　【sonnet high】
**項目**：必修 4（render）、8c（重新分析時）、S2、S19。**理由**：改的是「能不能輸出」的關卡。**相依**：T03、T05、T06（都已合併）。
**可直接使用的既有函式**：`ServerState.ensure_current_on_disk()`（專案檔被別的程式改過時丟 `409 PROJECT_CHANGED_ON_DISK`）；`smartcut.core.llm.schema` 的 `CUES_KEY` 與 `cue_signature(cues, evidence_ids, payload) -> str`（建議所依據字幕的雜湊，匯入時已寫進 `payload[CUES_KEY]`）。`pipeline` 只能從 `llm.schema` 匯入；匯入 `llm.bundle`／`llm.importer` 會循環。
**檔案**：`smartcut/server/routes_jobs.py`、`smartcut/core/pipeline.py`；測試 `tests/integration/test_server_jobs.py`、`test_reanalyze_flag.py`、`test_pipeline.py`。

**做法**
1. **S2**，`analyze`（73–88）：有進行中的 `JobKind.RENDER` 時回 `409 JOB_RUNNING`「輸出還在執行，請等它完成或取消後再重新分析」。
2. `render`（139–166）的檢查順序固定為：有專案 → 輸出中 → 分析中 → **`state.ensure_current_on_disk()`** → `try_load_cues` → **`reanalyze_needed` → `409 REANALYZE_REQUIRED`**「字幕、大綱或分析參數改過，剪輯清單還是舊的結果，請先重新分析再輸出」→ 確認 hash → 其餘不變。還沒分析過的專案仍回 `CONFIRM_REQUIRED`。
3. **8c**，`pipeline.analyze`：讀到新字幕後，把 `source == llm`、`status == open`，而且「沒有 `CUES_KEY`」或「和 `cue_signature(cues, s.evidence_cue_ids, s.payload)` 不同」的建議移除（沒有簽章的是舊版留下的，無法確認是否仍對得上；比照 `TYPO_DECISION_DROPPED` 的做法），並加 Issue `SUGGESTION_STALE`（warn），兩種原因分開寫：「字幕內容已變更，N 筆未處理的 AI 建議已移除」「M 筆舊版匯入的 AI 建議無法確認是否對得上目前的字幕，已移除」，結尾「需要的話請重新執行 AI 分析」。已接受、已拒絕的保留。
   **不能只比 `inputs.srt.sha1`**：`state.load_cues` 在重新分析前就會更新它。

4. **（2026-12-26 使用者決定）沒改過的有編註細項消失，學生版照剪**：`_remap_outline_ids` 寫入 `per_item` CUT 的那段（第 1 波 T03 加的）拿掉 `item.edited` 條件，其餘不變（PER_ITEM 模式使用者選的「保留」不得被改掉）。這個拿法沒有試跑過。測試：CUT 模式下沒改過、有編註的細項被 Word 刪除，重新分析（含再一次）後學生版各成品不含原區間。
5. **（2026-12-26 使用者決定）節點消失時取消相關精華勾選**：`_remap_outline_ids` 換完候選 ID 之後，只在節點消失的當次做，候選保留、可再勾回；不要放進 `merge_highlights`。細項搬到別的單元也會取消（使用者已知）。`OUTLINE_NODE_LOST` 有取消時加一句「相關精華已取消勾選」。
   ```python
   gone = {ids[i] for i in lost}
   for c in project.highlights.candidates:
       if (c.source != CandidateSource.HEURISTIC or c.user is not None) and gone & {c.unit_id, c.item_id}:
           c.selected = False
   ```
   注意第 1 波的提早返回（ID 全沒變時）那條路徑也要走到。測試：手動加入、LLM 加入、調過切點三種候選在單元刪除後不再輸出，手動勾回後可輸出。

**不可做**：不改 `render_all` 自己的檢查（最後一道防線）；不取消進行中的輸出；不新增 `SuggestionStatus`；不移除啟發式（`source != llm`）的建議。移除而不是標記過期，重新匯入同一筆時才不會被當成重複。
**會壞、可以改的既有測試**：只把錯誤碼由 `CONFIRM_REQUIRED` 改成 `REANALYZE_REQUIRED`：`test_reanalyze_flag.py::test_old_confirmation_is_dropped_even_when_hash_is_unchanged`、`test_server_jobs.py::test_render_requires_reconfirm_when_srt_changes`、`test_pipeline.py::test_server_uses_real_pipeline`（最後一行）。
**測試**
- `test_server_jobs.py::test_analyze_refused_while_rendering`：排隊中與執行中都回 409；輸出完成或取消後可再分析。
- `test_server_jobs.py::test_render_refused_when_file_changed_on_disk`、`test_render_refused_when_reanalysis_needed`：回對應錯誤碼，而且沒有多出工作。
- `test_pipeline.py::test_reanalyze_drops_stale_suggestions`（走真實 `pipeline.analyze`，不要用伺服器測試的 `StubFacade`，它不會真的分析）：SRT 平移後，過期的與沒有簽章的未處理建議不見、已接受與已拒絕的還在、提示分開計數；先呼叫一次 `load_cues` 讓 sha1 更新再分析也一樣；字幕沒變而且有簽章時保留；移除後重新匯入同一筆可以成功。

**驗收**：PYT `tests/integration/test_server_jobs.py test_reanalyze_flag.py test_pipeline.py test_server_process.py`（皆在 `tests/integration/`）全過。

---

#### T12　拖放來源搬進輸出資料夾、`.bak`、錯誤格式　【sonnet high】
**項目**：必修 3、S9、S21。**理由**：動到建立／開啟專案與存檔，錯了可能弄丟資料；真實專案已是這種狀態。**相依**：T02（同改 `project_io.py` 與其測試）、T05（同改 `state.py`）。
**檔案**：`smartcut/server/routes_project.py`、`state.py`、`smartcut/core/project_io.py`；測試 `tests/integration/test_server_project.py`、`tests/unit/test_project_io.py`。

**做法**
1. **必修 3**，`routes_project.py` 新增 `_adopt_uploads(project, folder) -> bool`：字幕、大綱的實際路徑若在 `paths.cache_root() / "uploads"` 之下而且檔案存在，就複製到 `<輸出資料夾>/來源/<原檔名>` 並更新 `inputs.*.path`；有搬就回傳 True。
   - 目的地已有同名檔：內容相同就直接用；不同就改用 `檔名 (2).srt`、`(3)`…，**絕不覆蓋**（同資料夾的舊專案可能還在用）。
   - 用排他建立寫入（`open(目的地, "xb")`）：檢查之後才冒出來的同名檔也不會被蓋掉，撞到就換下一個名字。寫到一半失敗要刪掉自己建的半套檔案。不要用「先檢查、再 `os.replace`」。**複製而不是移動**，快取的原檔不動。
   - 一個檔案複製成功才改它的路徑，兩個檔案各自獨立：第二個失敗時，第一個的新路徑仍有效並照樣存檔。
   - `new_project`（184）：在 `mkdir` 之後、`_set_aside` **之前**呼叫，失敗走既有的 `OSError → 400`，此時舊專案還沒被改名。
   - `open_project_file`（87）：在 `state.open` 之前呼叫；有搬就在 `state.open` 後 `state.commit(project, save_now=True)` 立刻寫回（失敗會走既有的「儲存失敗」顯示），並在開啟的 `warnings` 對每個檔案各加一筆（沿用既有代碼 `INPUT_RELOCATED`，不新增代碼）：「字幕／大綱原本只在暫存快取，已複製到〈路徑〉」。`OSError` 不擋開啟：記 log，警告寫明沒有複製成功、清理快取後會找不到。
2. **S9**：`save_project(project, path, *, backup=True)` 把參數傳給 `atomic_write_text`；`ServerState.commit(project, *, save_now=False, backup=True)` 累積「距上次存檔有沒有內容變更」的旗標，`_write` 依它決定要不要更新 `.bak`，成功後歸零、`open()` 時歸零；`put_project_ui`（230）用 `backup=False`。`save_now()` 沒有待存的內容變更時也不更新 `.bak`。
3. **S21**：
   - `project_io.outline_warning`（137）：讀檔丟 `OSError` 時回傳一個 `INPUT_CHANGED` 警告「無法讀取大綱檔，無法確認是否有變更」，不讓 `/api/project/status` 變 500。
   - `_build_project`（125–163）：讀字幕與計算字幕、大綱 sha1 時的 `OSError`（例如沒有讀取權限）轉成 `400 BAD_REQUEST`，訊息指出是哪個檔案。這要發生在 `_set_aside` 之前（目前順序就是如此）。
   - `pick`（249）、`reveal`（310）：把 `RuntimeError`、`OSError`、`subprocess.SubprocessError` 轉成 `api_error(500, "PICKER_FAILED", …)`。既有的 `PickerUnsupported`（是 `RuntimeError` 的子類別）與 `FileNotFoundError` 要先接，維持 501／404。

**不可做**：不搬影片；不刪快取；不改 CLI；不改確認 hash（路徑本來就不在裡面）；不動 `ensure_current_on_disk`。
**可以改的既有測試**：`test_server_project.py` 有四個測試把 `save_project` 換成 `def broken(*args)`，要改成 `def broken(*args, **kwargs)` 才接得住新參數，斷言一律不變：`test_autosave_survives_value_error`、`test_open_save_failed_preserves_project_and_allows_discard`、`test_new_project_save_failed_preserves_project_and_allows_discard`、`test_close_swallows_flush_errors`。
**測試**
- `test_new_project_keeps_uploaded_sources`：上傳 → 建立：輸入路徑在輸出資料夾的 `來源/`；刪掉整個快取後重新開啟，讀得到字幕、沒有 `INPUT_MISSING`。
- `test_open_project_adopts_cached_sources`：開啟引用 uploads 的既有專案：**磁碟上的專案檔**已是新路徑而且 `rel_path` 正確、確認 hash 不變、快取原檔還在；再開一次不重複複製；`來源` 建不起來、只有第二個檔案失敗、存檔失敗時都仍可開啟並有對應提示。
- `test_adopted_source_never_overwrites`：同名不同內容得到 `(2)`、原檔不變；同名同內容不重複；檢查後才出現的同名檔不被蓋掉。
- `test_ui_only_save_keeps_backup`：改切點 → 存檔 → 只改 ui → 存檔：`.bak` 仍是改切點前的版本；ui 與內容合併成一次存檔時 `.bak` 有更新。
- `test_unreadable_files_return_readable_errors`：大綱檔沒有讀取權限時 `/api/project/status` 回 200、建立專案回 400 而且舊專案檔沒被改名；`osascript` 失敗時回 JSON 格式的錯誤。

**驗收**：PYT `tests/integration/test_server_project.py tests/unit/test_project_io.py tests/unit/test_window_close.py tests/integration/test_server_support.py tests/integration/test_cli_safety.py` 全過。

---

#### T13　精華頁：句子微調與總長　【sonnet high】
**項目**：S16、D4 的畫面。**理由**：單檔，改用現成函式。**相依**：T02（扣除規則）、T04（`buildGroups` 規則）、T08（同改 `test.html`）。
**檔案**：`smartcut/web/js/views/highlights.js`；測試 `smartcut/web/test.html`。

**做法**
1. **S16**，`computeNudge`（104–121）：改成 `export`，第四個參數由 `cues` 改收 `snapper`。`cue-`／`cue+` 改用 `snapper.step(s 或 e, key, action === "cue-" ? -1 : 1)`（`null` 就回傳 null）；±0.1 秒與長度檢查不變。刪掉不再使用的 `maxOf`、`minOf`。
2. `nudgePanel`（497）：`createSnapper(buildGroups(cues), { preMs: project.settings.snap.pre_pad_ms, postMs: project.settings.snap.post_pad_ms, durationMs: mediaMs ?? Infinity })`。`createSnapper` 從 `segment_layer.js` 匯入，參數寫法同 `timeline.js:688`。
3. **D4**：後端輸出精華時會扣掉使用者已套用的刪除，所以成品可能比「已選總長」短。不要在前端重算，直接用後端的預估：`store.getState().estimates?.highlights?.total_ms`（每次編輯的回應都會更新）。`summaryPanel`（253）在它比 `sum.total` 少 1 秒以上、而且 `overlay` 是空的（沒有寫入中的修改）時，於「已選 …」後加一句「成品約 X（扣掉你套用的刪除與重疊）」。有勾選候選、但預估剛好是 0 時，改顯示「已選精華的內容全部被你套用的刪除扣掉，這次不會輸出精華」（後端此時不會產生精華這支，沒有地方放警告）。預估是 `undefined`（讀取失敗）時兩者都不顯示。`mount` 另外訂閱 `EVENTS.ESTIMATES_CHANGED` 重畫。目標與上下限的判斷仍用已選總長。

**不可做**：不改 `segment_layer.js`、`timeline.js`、排序與勾選邏輯；不要在前端複製規劃規則。
**測試**（`mock` 目前不會扣掉刪除，用 `store.getState` 的替身或直接設定估算值；不要改 `mock_api.js`）
- 「精華句子微調和時間軸一致」：匯入 `computeNudge`、`createSnapper`：起點往前一句含 0.3 秒前緩衝、終點往後一句含 0.5 秒後緩衝且不超過下一句；連按兩次會到再前一句，不會卡在同一句；到頭回傳 null。
- 「精華總長顯示扣除後長度」：掛載精華頁，預估比已選總長少 3.5 秒時出現「成品約」，相等時不出現；預估為 0 時出現「全部被你套用的刪除扣掉」。

**驗收（協調者跑）**：WEB 0 失敗、通過數 ≥ 52；`node --check`。

---

### 第 2 波驗收中加開（已完成）
- **T15**：「逐一決定」的保留要蓋過已消失細項的隱藏剪掉，限大綱時間相同的現有段落；另加 T10＋T11 跨卡測試。
- **T16**：確認 hash 在「消失細項被剪」時把保留選擇算進去（T15 引入的繞過）。

### 第 3 波

#### T14　契約 5.0.0、schema、mock、文件　【sonnet high 編寫；Opus 逐條審核】
**項目**：所有契約異動的唯一收尾處。派工時另附本規劃書 §0 的決定表與 §6 的實機項目，以及 T01–T13 回報的「契約影響」。**相依**：T01–T13 都已合併且關卡 2 通過。
**檔案**：`smartcut/core/models.py`（只改 `CONTRACT_VERSION` 與 `SentenceGroup` 說明）、`contracts/schemas/*`（只能由產生器改）、`contracts/examples/project.example.json`（只在 SG001、SG002 的 `payload` 補 `cues_sha1`，值用 `cue_signature` 算）、`smartcut/web/js/mock_api.js`、`smartcut/web/test.html`、`docs/contracts.md`、`api.md`、`contracts-changelog.md`、`PLAN.md`、`HANDOFF.md`、`frontend.md`、`manual-test.md`、`README.md`。

**做法**
1. `CONTRACT_VERSION = "5.0.0"`（改語意＝major）；`SentenceGroup` 說明改成「重疊才合併；首尾相接各自成組」；執行 `PYTHONPATH="$PWD" /Users/lianshi/Desktop/claude-cowork/自動剪片/smvideo/.venv/bin/python contracts/generate_schemas.py`（不手改產物；少了 `PYTHONPATH` 會讀到主 repo 的舊 `models.py`）。`PROJECT_SCHEMA_VERSION` 維持 1。
2. `contracts-changelog.md` 最上面加 5.0.0 一節，列出：
   - 語意：SentenceGroup；學生版重疊區的例外改成「實際範圍和自動範圍不同」；精華扣掉 `apply` 的刪除（copy 可能帶回任何已套用刪除時改重新編碼）；docx 已刪的改過節點不再保留；新編註優先；確認 hash 涵蓋範圍（更新後需重新確認一次）。
   - 錯誤碼：新增 `409 PROJECT_CHANGED_ON_DISK`、`500 PICKER_FAILED`；`POST /api/render` 會回 `REANALYZE_REQUIRED`；輸出中 `POST /api/analyze` 回 `JOB_RUNNING`；重疊錯字回 `CONFLICT`。
   - Issue code：`STUDENT_NOTE_ADOPTED`、`SUGGESTION_STALE`。
   - `Suggestion.payload` 可含 `cues_sha1`；沒有它的舊 LLM 建議不能接受，重新分析時移除。拖放檔複製到 `<輸出>/來源/`。輸出暫存改用 `.work/smartcut-<隨機>/`，不再清空整個 `.work`。只有介面變更時不更新 `.bak`。
3. `contracts.md`：4.1 `edited`、4.2 `SentenceGroup`、4.3 空檔重算的說明（第 81 行：還原時大綱已改過會重建整份清單、字幕讀不到時改設 `reanalyze_needed`）與 Issue 清單、4.4 `HighlightsState`／`StudentSettings`／`Suggestion.payload`／存檔保護。`api.md`：錯誤碼表、`project/new`、`upload`、`typos`、`suggestions/accept`、`confirm`、`analyze`、`render`，以及第 3 行的現行版本。`PLAN.md`：64（句子規則）、83（copy 保護加上精華）、94（`.work` 清理範圍）。`README.md`：拖放檔會複製到輸出資料夾的 `來源/`、更新後要重新確認、精華會扣掉已套用的刪除。`changelog` 的歷史版本不改。
4. `HANDOFF.md`：第 1 節狀態；刪掉第 79 行「字幕首尾相接時…刻意取捨」；第 2 節補上使用者的五個決定（派工附件的決定表）；第 5 節加尚未實機驗證的項目，以及已知限制：以前如果因封面圖產生過錯誤的預覽檔（`preview-2.mp4`），要刪掉該影片的快取資料夾才會重建。測試數字只填關卡實際跑出的結果。
5. `mock_api.js` 對齊後端：`health` 的 `contract_version` 目前還是 `"2.0.0"`，改成 5.0.0；輸出中 analyze 回 `JOB_RUNNING`；render 先檢查 `reanalyze_needed`；`patchTypo` 重疊回 409。
   - `estimates()`（248–249）的精華總長扣掉 `decision === "apply"` 的刪除（範例的 H011 要少 3500 毫秒）；`currentHash()`（259）的段落加上 `user` 是否存在、`locked`、`snapped`；`currentPlan()`（343）的精華一律用範例的 `reencode`（範例有已套用的刪除，後端在 copy 時也會改重新編碼）。只對齊範例資料需要的行為，不要在 JS 重寫規劃器。
   - `test.html` 補六個測試：版本是 5.0.0、輸出中不能分析、需要重新分析時 render 的錯誤碼、重疊錯字 409、精華預估扣除、切點調過再調回後要重新確認。
6. `manual-test.md` 補上附件的實機項目。

**不可做**：不改任何後端行為；發現程式與卡片描述不符時回報，不要改文件去遷就。
**驗收**：PYT `tests/unit/test_models.py tests/unit/test_schemas.py tests/unit/test_skeleton.py tests/integration/test_server_security.py`；上面的產生器指令加 `--check`；WEB 0 失敗、通過數 ≥ 58；`grep -rn "4\.0\.0" docs/contracts.md docs/api.md docs/HANDOFF.md smartcut` 沒有殘留的現行版本字樣。

---

## 5. Opus high 驗收

### 5.1 每張卡（合併前）
- [ ] 改動全部在 §1.2 的可寫清單內：commit 前看 `git status --short --untracked-files=all`（才看得到新檔）與 `git diff HEAD`；commit 後再看 `git diff --name-only <開卡時的 fix/int>...HEAD`。
- [ ] 每個項目都對得到程式改動與測試；讀完整 diff，不只看回報。
- [ ] **反證**：在另一份乾淨的複本（`git worktree add --detach`）放上舊程式＋新測試，新測試必須失敗。不要在審查中的 worktree 還原檔案。
- [ ] 改過的既有測試只有卡片點名的，而且新預期值合理（不是照實際輸出抄）。
- [ ] 沒有多餘的抽象、設定、重構；沒有違反「不可退步的行為」。
- [ ] 卡片指定的測試由 Opus 或協調者在 worktree **重新跑過**，不採信模型自報。

### 5.2 每波
- [ ] §2.4 關卡全部通過，既有測試的略過名單沒有變。
- [ ] 第 1 波：用範例專案確認「調過再調回」時學生版內容相同但 hash 不同；`.work` 裡的別人檔案還在。
- [ ] 第 2 波：走一遍跨卡流程：CLI 改檔 → GUI 確認被擋 → 重新載入 → 可確認並輸出；字幕平移 → 重新分析 → 舊建議消失。

### 5.3 最終
- [ ] §5.5 驗收表 38 列全部填完；測試存在而且真的測到該行為才打勾，有卡號不等於完成。
- [ ] 重跑審查的重現腳本（`n1.py`、`a1.py`、`v.py`、`w.py`；先依 `docs/review-report.md` 第 8 節產生測試影片），原本重現的問題都不再出現。**不能原樣跑**，在 `$WT/_verify/` 的複本先改：`base.py` 把主 repo 路徑寫死並插在 `sys.path` 最前面，要把「程式根目錄」改成 `$WT/int`、「素材根目錄」留在主 repo 的 `.fixtures_cache`；`v.py`、`w.py` 用兩個變數接 `_merge_outline()`，現在是三個；`v.py` 的新大綱要換一個 `source.sha1` 才會觸發採用新編註。每支先印出 `smartcut.__file__` 確認。
- [ ] 100 段以上的 copy 精簡版真的輸出成功；98 段的影音內容 MD5（`-c copy -f md5`）分別用 499e115 的乾淨 worktree 與 `$WT/int` 各跑一次，兩者相同（`n1.py` 內建的比較是同一份程式換函式，不算）。
- [ ] **真實專案唯讀比對**（只由 Claude 在本機做，不交給 codex／agy）：把 `小法課程` 的專案檔複製到 scratchpad，比較新舊規劃，只看支數、段數、長度差。預期單元／主軸最多差幾秒；差異大就停下來問使用者。不得寫入原資料夾。
- [ ] 跨卡情境（用合成專案、隔離的 `SMARTCUT_HOME`，走真實伺服器）：
  - A 學生版：改標題 → Word 補編註 → 重新分析 → 切點 +0.1／−0.1 → 改大綱時間 → 還原；每一步核對學生版規劃都不含該剪的區間。
  - B 來源：拖放建立 → 刪掉 uploads → 重開 → 重新分析 → 輸出；再把整個專案資料夾搬走，仍可開啟。
  - C CLI／GUI：CLI 停在 y/N → GUI 改並存檔 → 按 y 中止且修改還在；CLI 存檔後 GUI 確認與輸出都回 409。
  - D 500 句相接字幕＋100 段以上 copy 精簡版一起跑完。
  - E 精華：apply 與各種 pending 混合，核對規劃、逐字 SRT、影片長度；改成 copy 再跑一次。
  - F LLM（假模型）：建議 → 換字幕 → 先開字幕頁 → 直接接受回 409 → 重新分析後消失 → 重新匯入可接受。
  - G 不覆寫：正式檔名、「驗證未通過」檔名、CLI CSV、原生存檔、`.work` 裡別人的檔案、舊 `.ass`、`.bak`、建置失敗時的舊 app，逐一比對內容沒變。
- [ ] 打包：(1) 正常建置到暫存資料夾、能啟動；(2) `PATH` 前面放一支永遠失敗的假 `codesign`，結束碼非 0、原有的 app 完全沒動；(3) 放一支只在「搬入新 app」時失敗的假 `mv`（其他情況轉呼叫 `/bin/mv`），確認舊 app 的名稱、內容都還原而且能啟動。不動使用者正在用的 `自動剪片/smartcut.app`。
- [ ] 契約文件與程式一致。
- [ ] 結論只能是「通過」或「退回（列出卡號與原因）」。

### 5.4 退回與改派
1. 第一次不通過：把失敗輸出與具體要求貼回**同一模型、同一 worktree**。
2. 同一張卡第二次不通過：改派。neon、haiku → sonnet high；sonnet high ↔ codex sol 互換。改派時從乾淨的 `fix/int` 重開分支，只給卡片與前兩次失敗原因，不沿用舊 diff。
3. 出現覆寫來源、資料遺失、未確認就輸出、學生版漏剪：不等第二次，立刻暫停該卡並改派 codex sol（原本就是 sol 時改 sonnet high）。第三次不通過：停止這張卡，Opus 判斷是卡片寫錯還是範圍要拆，修卡後再派；有取捨才問使用者。
4. 越界改檔、為了通過而刪測試或放寬斷言：直接算一次不通過。
5. 編碼模型不審自己的卡；Opus 不直接改程式，只有一兩行的明顯筆誤可由協調者代改，改完要重審。
6. 一張卡卡住不擋同波其他卡繼續做，但整波都合併過關後才開下一波。

### 5.5 驗收表（Opus 逐列填寫，附實際執行結果）

| 完成 | 項目 | 任務 | 回歸測試 | 關卡 | 驗證方式 | 尚存限制 |
|---|---|---|---|---|---|---|
| [ ] | 必修 1 | T01 | `test_copy_with_more_than_98_pieces`、`test_balanced_sum` | 1、3 | 自動＋實機 3 | — |
| [ ] | 必修 2a | T03 | `test_reanalyze_adopts_new_student_note`、`…keeps_cleared_student_note_when_docx_unchanged` | 1 | 自動 | docx 有變時，使用者清掉的編註會跟著回來（有提示） |
| [ ] | 必修 2b | T02 | `test_student_cut_when_adjusted_back_to_auto`、`test_output_affecting_change_changes_hash` | 1 | 自動 | — |
| [ ] | 必修 2c | T10 | `test_restore_after_outline_change_uses_new_time` | 2 | 自動 | 沒有靜音快取時要重新分析 |
| [ ] | 必修 3 | T12 | `test_new_project_keeps_uploaded_sources`、`test_open_project_adopts_cached_sources` | 2 | 自動＋實機 4、5 | 快取已被清掉的專案救不回來 |
| [ ] | 必修 4 | T05、T10、T11 | `test_render_aborts_when_project_changed_while_asking`、`test_confirm_refused_…`、`test_render_refused_when_file_changed_on_disk` | 1、2 | 自動 | 比對與寫入之間仍有毫秒空隙（不做跨程序鎖） |
| [ ] | 必修 5 | T03 | `test_reanalyze_does_not_revive_deleted_unit` | 1 | 自動 | — |
| [ ] | 必修 6 | T08 | WEB「加入詞庫：用自行輸入的字」 | 1 | 自動＋實機 6 | — |
| [ ] | 必修 7 | T04 | `test_continuous_subtitles_do_not_stretch_segments`、`test_build_groups` | 1 | 自動＋實機 1 | 段落要重新分析才套用 |
| [ ] | 必修 8a | T06 | `test_chunk_requests_split_highlight_budget` | 1 | 自動＋實機 8 | 真實模型是否遵守沒有驗證 |
| [ ] | 必修 8b | T10 | `test_accept_highlight_pads_and_sets_item` | 2 | 自動 | — |
| [ ] | 必修 8c | T06、T10、T11 | `test_suggestion_records_cue_signature`、`test_stale_or_unsigned_suggestion_is_rejected`、`test_reanalyze_drops_stale_suggestions` | 1、2 | 自動 | 舊版匯入的未處理建議要重新產生 |
| [ ] | D4 | T02、T13 | `test_highlights_drop_only_applied_removals`、`test_highlights_copy_never_brings_back_applied_removals`、WEB「精華總長顯示扣除後長度」 | 1、2 | 自動＋實機 2 | — |
| [ ] | S1 | T10 | `test_edit_without_subtitles_requires_reanalysis` | 2 | 自動 | — |
| [ ] | S2 | T11、T08 | `test_analyze_refused_while_rendering`、WEB「輸出中不能重新分析」 | 1、2 | 自動 | — |
| [ ] | S3 | T05 | `test_export_csv_never_overwrites_inputs_or_project` | 1 | 自動 | — |
| [ ] | S4 | T01 | `test_failed_name_never_overwrites_input` | 1 | 自動 | — |
| [ ] | S5 | T03 | `test_render_all_keeps_foreign_files_in_work`、`test_render_all_cleans_crashed_run_only_with_lock` | 1 | 自動 | 舊版當掉留下的 `.work/unit_*` 不會自動清 |
| [ ] | S6 | T05 | `test_llm_result_rejected_after_project_or_srt_swap` | 1 | 自動 | — |
| [ ] | S7 | T03 | `test_render_all_loads_cues_once` | 1 | 自動 | — |
| [ ] | S8 | T09 | `test_native_save.py` | 1 | 自動＋實機 7 | — |
| [ ] | S9 | T12 | `test_ui_only_save_keeps_backup` | 2 | 自動 | — |
| [ ] | S10 | T07 | `test_report_counts_pending_manual_removal`、`test_report_excludes_orphans`、`test_report_pending_items_listed_once` | 1 | 自動 | — |
| [ ] | S11 | T01 | `test_orphan_segment_does_not_label_pieces` | 1 | 自動 | — |
| [ ] | S12 | T10 | `test_overlapping_typo_fix_is_rejected` | 2 | 自動 | 更新前就已重疊的兩筆不會自動處理 |
| [ ] | S13 | T04、T10 | `test_llm_removal_reset_to_pending_survives_reanalysis`、`test_reset_llm_removal_survives_reanalysis` | 1、2 | 自動 | — |
| [ ] | S14 | T01 | `test_stale_ass_is_reported_not_deleted` | 1 | 自動 | 只警告，不刪 |
| [ ] | S15 | T06 | `test_cut_points_must_be_cue_edges`、`test_huge_integer_rejects_only_that_item` | 1 | 自動 | — |
| [ ] | S16 | T13 | WEB「精華句子微調和時間軸一致」 | 2 | 自動＋實機 6 | — |
| [ ] | S17 | T05 | `test_render_prints_result_warnings_once` | 1 | 自動 | — |
| [ ] | S18 | T05 | `test_only_explains_project_wide_confirmation` | 1 | 自動 | — |
| [ ] | S19 | T11 | `test_render_refused_when_reanalysis_needed` | 2 | 自動 | — |
| [ ] | S20 | T08 | WEB 三個 CSV 測試 | 1 | 自動 | — |
| [ ] | S21 | T12 | `test_unreadable_files_return_readable_errors` | 2 | 自動 | — |
| [ ] | S22 | T08 | WEB「建立成功但分析失敗」 | 1 | 自動 | — |
| [ ] | S23 | T09 | `test_auth_token_counts_as_key` | 1 | 自動 | — |
| [ ] | S24 | T01、T03、T09 | `test_source_video_maps_skip_cover_art`、`test_shared_remux_skips_cover_art`、`test_preview_skips_cover_art` | 1 | 自動 | 只驗參數：做不出「封面排在影片前面」的真實樣本；既有預覽快取不重建 |
| [ ] | S25 | T09 | §5.3 打包三步 | 3 | 人工執行 | — |

---

## 6. 需要使用者實機驗收

開始前先複製一份整個專案資料夾：第一次開啟就會搬來源檔並存檔，重新分析會移除 Word 已刪的節點與舊的 AI 建議，要找回來只能靠這份複本。

| # | 項目 | 看什麼 |
|---|---|---|
| 1 | 用真實課程重新分析一份**複本**，看切點與新出現的候選 | D1 後切點小幅變動是否可接受（報告估最多延長由 3.9 秒降到 1.3 秒、候選 7→9、待確認 2→4） |
| 2 | 精華有套用刪除時，聽一次接點 | D4 是新的切點，自動測試聽不出順不順 |
| 3 | 100 段以上的 copy 精簡版，用 QuickTime 播 | 接點沒有雜音、影音同步 |
| 4 | 開啟現有的小法專案一次 | 輸出資料夾多一個 `來源/`，裡面有 docx（目前它只在快取） |
| 5 | 拖放 SRT／docx 建新專案 | `來源/` 有檔案 |
| 6 | 精華頁按「◀句／句▶」、字幕頁「自行輸入」後按「加入詞庫」 | 前端項目先前只有讀碼 |
| 7 | 重新打包的 app：從 Finder 開啟、匯出 CSV 省略副檔名而且撞名、⌘Q | 打包版行為 |
| 8 | （選用）用訂閱版 CLI 跑一次精華 | 真實模型是否遵守縮小後的長度；會用到帳號用量，由使用者決定 |

---

## 7. 對現有專案的影響

- **一定會發生**：每個專案第一次輸出前要重新確認；CLI `render` 會再問一次。已輸出的影片不受影響。
- **開啟時**：來源在快取的專案，字幕／大綱會複製到輸出資料夾的 `來源/`，專案檔會自動存一次。
- **重新分析後**：相接字幕的切點可能差幾秒；相鄰的重講句會重新出現在刪除候選；依舊字幕產生的、以及舊版匯入而且還沒處理的 AI 建議會被移除；docx 已刪的節點不再以第 91 號出現。
- **更新後立刻**：舊版匯入而且還沒處理的 AI 建議不能再按「接受」，要重新產生。已接受、已拒絕的不受影響。
- **不重新分析**：段落切點沿用舊值；但主軸短片、空檔與句中判斷是即時計算的，會立刻用新規則。
- **精華**：曾對精華範圍內的刪除按過「套用」的，下次輸出會變短。
- 小法專案另有一項既有效果：它的靜音分析早於 FFmpeg 9 修正，重新分析會再多 4 個靜音刪除候選，與本輪無關。先前手動延長的精華 H006 應保持不變。
- 專案檔格式不變；詞庫、設定不變。第一次用新版開啟重要專案前，建議先複製一份專案檔。

## 8. 風險與回復

| 風險 | 處置 |
|---|---|
| D1 讓切點變動超出預期 | T04 的 500 句測試＋§5.3 真實專案比對＋實機 1；要退回時見下方，不能只 revert 就算完成 |
| hash 欄位漏列，學生版仍可能沿用舊確認 | T02 參數化測試；Opus 逐一對照 `plan.py` 用到的 Segment 欄位 |
| 2a 把使用者刻意清掉的編註加回來 | 只在 docx 有變時採用，並列出細項；方向是多剪而非漏剪 |
| 當掉後 `.work` 殘留大檔 | 每次用唯一資料夾＋標記檔，下次拿到鎖時清掉有標記的殘留；更早版本當掉留下的 `.work/unit_*` 不會自動清（已知，影響小） |
| 複製來源時蓋掉舊檔 | 排他建立，撞名就另取檔名；先複製、後改名舊專案 |
| worktree 測到主 repo 的程式 | `PYTHONPATH` 寫死在指令；關卡抽查 `python -c "import smartcut; print(smartcut.__file__)"` |
| 模型自報通過但沒跑 | 一律由協調者重跑；反證檢查 |
| 精華被扣除後規劃與 copy 設定不同 | 可能帶回刪除內容才改重新編碼，並在輸出頁警告 |
| 建置或替換 app 失敗 | 先驗證候選、舊 app 先改名、失敗還原 |
| Codex MCP 目前連不上 | 本計畫只用 `codex exec` |

**回復分兩件事：**
- **程式**：每張卡一個 commit。會牽動別張卡的要一起處理：T04 同時含句子規則、S13 與 `GENERATOR_VERSION`，退回它要連同 T14 的文件，並重驗 T10（吸附）、T13（句子微調）；T05、T06 被 T10、T11 使用，要一起退；T02 退回要連同 T13 的長度顯示與範例檔。退回後一律重跑該波關卡。整批不要的話，`main` 在合併前本來就沒動。合併後才退回：專案檔格式沒變，舊版打得開，只需再重新確認一次；`來源/` 留著無妨。
- **專案內容**：退回程式不會把已經改掉的內容變回來。重新分析後移除的節點、AI 建議，要用升級前複製的專案資料夾還原。
- 合併 `main`、push、換掉 `自動剪片/smartcut.app` 都要使用者同意；`main` 用 fast-forward。完成後才移除 worktree 與分支。

## 9. 已先驗證與未驗證

**在 scratchpad 複本試改並實跑**（平衡括號、`0:V:0`、D1、D3、D4、hash、`.work`、S13、S19 一起套用）：
- 13 個既有測試失敗，全部是卡片中點名要改的；e2e 35 通過、1 xfail，沒有受影響。
- 只改 D1 時是 6 個失敗；另有 1 個隨機測試（`test_cut_points_never_mid_sentence`）會視抽樣失敗，審查報告沒有列到。
- 範例專案：調過再調回後 hash 不同、學生版規劃相同。
- 前端測試可以用無頭 Chrome 跑，基準 44 通過。

- D4 範例：H011 拆成兩段、總長 409000 毫秒；精華改 copy 時確實會帶回刪除區前後的內容，所以加了改重新編碼的保護。
- 2c 的做法（還原 → 比對大綱時間 → 以原清單為 `prev` 重建）：ID 不變、切點依新大綱；範例專案的其他段落沒有被誤判。
- 2a 的合併規則：docx 變過時採用新編註並保留使用者標題；沒變時保留使用者清空的結果。
- agy 非互動模式可以直接改檔（提示要用 `-p="…"`）。
- 修訂後的精華 copy 規則：六種位置的結果都符合 T02 的預期值。`.work` 唯一資料夾＋標記檔的寫法：完整測試與上面同樣的 13 個，沒有新增失敗。
- 封面圖：mp4 會把封面排到最後，mkv 不保留封面標記，做不出「封面排在影片前面」的樣本，所以 S24 只驗指令參數。

**沒有驗證**：必修 3、8a–8c、S9、CLI 與前端的做法只有讀碼；沒有用真實影片與真實模型；沒有實際建置 app。

## 10. 兩份草案的分歧與裁決

兩份都涵蓋全部必修與小項、五個決定，做法大多相同。以下是不同之處，都已讀碼或試跑後裁決。

| # | 分歧 | 裁決 | 依據 |
|---|---|---|---|
| 1 | Astra：專案檔升第 2 版，建議加 `evidence_digest` 欄位與 `stale` 狀態。Opus：簽章放 `payload`，專案檔不升版 | **Opus** | 模型一律 `extra="forbid"` 而且拒絕較新版本，升版後舊 app 打不開、無法直接退回。`payload` 本來就是依任務而異的 dict，功能相同；契約、遷移、mock 都省下來 |
| 2 | 沒有指紋的舊 LLM 建議：Astra 一律作廢；Opus 照舊可接受 | **Astra**（審查後改判） | 舊版裡「換字幕 → 重新分析」會清掉 `reanalyze_needed`，之後看不出建議已過期 |
| 3 | 過期建議：Astra 標 `stale` 留紀錄；Opus 移除並提示 | **Opus** | 既有的錯字決定就是「移除＋Issue」；移除後重新匯入也不會被判重複 |
| 4 | 精華設成 copy 時，刪除區會不會被帶回來：Astra 改重新編碼；Opus 沒處理 | **Astra** | 試跑確認會帶回；`_pieces` 已有學生版的同類保護。審查後保護範圍擴大到所有已套用的刪除 |
| 5 | 使用者清空過的編註：Astra 只要新版有就採用；Opus 限 docx 有變時 | **Opus** | 清空存成 `null`，和沒有編註無法分辨；少了條件，每次重新分析都會還原使用者的清空 |
| 6 | `.work` 子資料夾：Astra 每次唯一名稱；Opus 固定 `.work/smartcut` | **Astra 的唯一名稱＋標記檔**（審查後改判） | 固定名稱可能刪到使用者自己的資料夾；標記檔讓下次能清掉當掉的殘留，又不會誤刪 |
| 7 | 契約範例檔由誰更新：Astra 留到契約卡，期間容許一個測試失敗；Opus 和 D4 同一張卡 | **Opus** | 每個關卡都維持 0 失敗，不需要「已知失敗」 |
| 8 | 精華頁總長：Astra 用後端預估；Opus 在前端重算 | **Astra** | 每次編輯的回應已帶預估，不必在 JS 複製規則 |
| 9 | 打包：Astra 另加「候選獨立路徑＋失敗還原」與測試檔；Opus 只調整順序 | **採 Astra 的還原，不加測試檔** | `$OUT` 是 `build/dist` 時，PyInstaller 會先清掉舊 app；用假 `codesign`、假 `mv` 實跑驗證 |
| 10 | 接受 LLM 口誤「更新既有候選」時的來源、`GENERATOR_VERSION`、讀檔權限錯誤、開啟時告知已複製來源、原生存檔用排他建立 | **採 Astra** | 都是一兩行，補上 Opus 漏掉的路徑 |
| 11 | 報告的「各段長度」表：Astra 排除孤兒；Opus 留在表內 | **Astra** | 留著會讓表列加總不等於合計 |
| 12 | 報告待確認數加入 LLM 建議 | **不做** | 不在審查報告的項目裡 |
| 13 | 預覽快取改名成 `preview-3` | **不做** | 會讓所有 mkv 重轉一次並留下舊的大檔；封面圖問題沒有實際樣本 |
| 14 | CLI 重新分析期間檔案被改：Astra 改成中止 | **不做** | 現行做法是把外部修改改名保留再存，沒有遺失；審查報告也沒列。只適用 `_cmd_analyze`，其他寫回要比對 |
| 15 | 分波：Astra 18 張 5 波；Opus 14 張 3 波 | **Opus** | 逐一核對同波沒有共用可寫檔案；不升專案檔版本後，不需要另開兩波 |
| 16 | 模型指派不同（學生版 hash、大綱合併、CLI、打包等） | **維持 Opus 的表** | 能力都足夠，差別在負載分配；高風險卡失敗時的改派規則採 Astra 的「立即改派」 |

## 11. Astra 對合併稿的 26 點審查

逐點讀碼核對。**23 點全部接受，3 點部分接受**，沒有整點不接受的。

| 點 | 處理 |
|---|---|
| 1 `.work` 固定名稱 | 接受唯一名稱。**不接受**「當掉的殘留列為已知限制」：現在的程式下次輸出會清掉，改成不清是退步（一次可能好幾 GB）。加標記檔，而且拿到鎖才清 |
| 2 沒有簽章的舊建議 | 接受 → T10、T11、T14、§7 |
| 3 copy 保護範圍 | 接受 → T02，六種位置都試跑過 |
| 4 精華全部被扣光 | 接受 → T02、T13。CLI 不加專屬提示：摘要裡本來就不會列出精華這支 |
| 5、6 還原與重建 | 接受 → T10。只送 `locked: false` 而且還有手動範圍時，不重建、改成要求重新分析，免得丟掉使用者的範圍 |
| 7 複製來源 | 部分接受：排他建立、逐檔獨立、寫回後驗證都採用。**不做**「已複製／已存檔」兩段式提示：存檔失敗已有既有的「儲存失敗」顯示 |
| 8 CLI 寫回 | 部分接受：寫回前比對。**衝突時改成重讀再試（最多 3 次），不是直接中止**：長時間的輸出或 AI 分析結果不該因為 GUI 剛好存檔就丟掉，重讀合併也不會蓋掉對方的修改 |
| 9–21 測試、夾具、關卡、派工 | 接受 → 各卡、§2、§5。web.sh 已改寫並實測失敗時會回傳非 0 |
| 22 mock | 接受 → T14，只對齊範例資料需要的行為 |
| 23 打包還原 | 接受 → T09、§5.3 |
| 24 舊預覽快取 | 接受說明限制 → T14、§5.5。不改快取檔名 |
| 25 回復 | 接受 → §6、§8 |
| 26 驗收表 | 接受 → §5.5 |
