# smartcut 前端（T16 外殼）

原生 ES modules，不用 npm、不用建置、不用框架。所有檔案在 `smartcut/web/`
（PLAN 1.3、`docs/api.md` 1.3 與 `pyproject.toml` 的 package-data 都指這個位置；任務清單寫的
`web/…` 是它的簡稱）。

- 型別與欄位：`smartcut/core/models.py`；端點：`docs/api.md`。
- `js/store.js`、`js/api.js` 是**共用契約**，要改請寫進 `docs/contracts-changelog.md` 由協調者審核。

## 1. 執行與 mock 模式

在 **repo 根目錄**：

```bash
python -m http.server 8000 --bind 127.0.0.1
```

| 網址 | 內容 |
|---|---|
| `http://127.0.0.1:8000/smartcut/web/?mock=1` | 模擬模式 |
| `http://127.0.0.1:8000/smartcut/web/test.html` | 瀏覽器端測試（結果在頁面上與 `window.testResults`） |

- `?mock=1` 時 `js/mock_api.js` 用相對於自己的路徑 `../../../contracts/examples/` 直接 `fetch`
  `project.example.json`、`cues.example.json`、`render_specs.example.json`。所以**一定要從 repo 根目錄啟動**；
  沒有複製或建立連結，範例檔更新後重新整理就生效。
- 真正的伺服器（T24）以 `smartcut/web/` 為根目錄，讀不到 `contracts/`，mock 模式只供開發。
- 改了 JS 沒生效時，強制重新整理（`http.server` 沒有設 cache header）。
- 修改只存在記憶體，重新整理就還原。

其他參數（和 `?mock=1` 併用）：

| 參數 | 效果 | 主要給 |
|---|---|---|
| `empty=1` | 一開始沒有開啟專案 | T31 |
| `jobms=20000` | 分析工作的總時間（預設 6000）；每支渲染約五分之一 | T31、T37 |
| `nopicker=1` | 選檔回 501 `PICKER_UNSUPPORTED` | T31 |
| `peaks=pending` | 第一次 `getPeaks()` 回 `{pending: Job}`（對應 202） | T33 |
| `stress=5000` | 合成 2 小時資料：2000 個 Segment＋Removal／Gap 共 5000 列 | T33、T34 |

mock 的其他行為：`mediaVideoUrl()` 是一段和影片等長的**靜音 WAV**（`<video>` 可以播放、跳轉，沒有畫面）；
`getPeaks()` 依字幕合成；輸出前必須確認（否則 409 `CONFIRM_REQUIRED`）；分析中編輯回 409 `JOB_RUNNING`；
`newProject` 的路徑含 `missing` 時回 `INPUT_NOT_FOUND`。預估值是簡化算法，不等於真正的規劃器。
在 console 可用 `smartcut.store`、`smartcut.api`。

## 2. 檔案與擁有者

```
index.html            分頁框架（不需要改）
test.html             瀏覽器端測試
css/app.css           設計變數、版面、共用元件
css/views/<view>.css  各畫面自己的樣式（各任務新增）
js/app.js             路由、view 生命週期、頂列
js/store.js           狀態、事件、所有寫入動作（共用契約）
js/api.js             真實 API（共用契約）
js/mock_api.js        模擬 API（方法名稱和 api.js 相同）
js/host.js            選檔、在 Finder 顯示、拖放取路徑
js/util/time.js       時間格式化與解析
js/util/cnnum.js      單元編號的中文數字
js/views/<view>.js    七個畫面（目前是佔位，各任務整個取代）
components/           dom、toast、modal、progress、checkbox_tree、placeholder
vendor/wavesurfer/    wavesurfer.js（見 vendor/README.md）
```

| 分頁（網址） | view（`js/views/`） | 任務 |
|---|---|---|
| 專案 `#/project` | `project` | T31 |
| 大綱與選用 `#/outline` | `outline` | T32 |
| 時間軸 `#/timeline` | `timeline`（上）＋`cutlist_table`（下） | T33、T34 |
| 精華 `#/highlights` | `highlights` | T35 |
| 字幕 `#/subtitles` | `subtitles` | T36 |
| 輸出 `#/render` | `render` | T37 |

各任務只改自己的 view、`css/views/<view>.css`，以及 PLAN 指定的新檔（T33 的 `components/player.js`、
`components/segment_layer.js`；T34 的 `js/util/keyboard.js`）。**不需要改 `app.js`、`index.html`、`app.css`。**

## 3. view 介面

```js
// js/views/outline.js
import { h, clear } from "../../components/dom.js";
import { EVENTS } from "../store.js";

export const styles = ["css/views/outline.css"]; // 選用；相對於 index.html，掛載前載入一次

let body = null;

export function mount(el, ctx) {
  body = h("div", { class: "v-outline-body" });
  el.append(body);
  const render = () => {
    const { project } = ctx.store.getState();
    if (!project.outline) return clear(body).append("尚未分析");
    clear(body).append(project.outline.course.title ?? "");
  };
  ctx.subscribe(EVENTS.PROJECT_LOADED, render);
  ctx.subscribe(EVENTS.PROJECT_CHANGED, render);
  render();
}

export function unmount() {
  body = null;
}
```

- `el` 是全新的 `<section class="v-<view>">`。每次切到分頁都重新 `mount`，離開時 `unmount`；
  同一個模組不會同時掛載兩次。要跨分頁保留的狀態（展開、篩選）放模組層變數。
- `mount` 可以是 `async`，外殼不會等它。每個 `await` 之後檢查 `if (ctx.signal.aborted) return;`。
- 除了「專案」分頁，**`mount` 時保證 `state.project` 不是 null**（沒有專案時外殼顯示提示）。
  但 `project.outline`、`project.cutlist`、`project.media` 在分析前可能是 null，要處理。
- 分析完成、重新載入時只會發 `project:loaded`（不會重新掛載），view 要訂閱並重畫。

### ctx

| 欄位 | 說明 |
|---|---|
| `store` | 見第 4 節 |
| `api` | 唯讀查詢用（`getPlan`、`getReview`、`getPeaks`、`getRecent`、`env`、匯出匯入、`mediaVideoUrl`…）。不要 import `api.js` 的函式，否則 mock 換不掉。**寫入一律走 store** |
| `host` | `pickPath(kind)`、`reveal(path)`、`pathForDroppedFile(file)`；`kind` 是 `"browser"`／`"electron"` |
| `signal` | 卸載時 abort。全域監聽請用 `window.addEventListener("keydown", fn, { signal: ctx.signal })` |
| `subscribe(event, fn)` | 訂閱 store 事件，卸載時自動取消 |
| `onCleanup(fn)` | 卸載時執行（清 timer、`wavesurfer.destroy()`、`cancelAnimationFrame`） |
| `navigate(tabId, params)` | 切換分頁；目標 view 從 `ctx.params` 讀 |
| `params` | 上一個畫面給的參數，沒有時是 `{}` |
| `mock` | 是否模擬模式 |

### 跨畫面慣例

- 「跳到時間軸看這一段」（T32、T35、T36）：
  `ctx.store.select("S0001"); ctx.navigate("timeline", { play: { start_ms, end_ms } });`
  T33 在 `mount` 時讀 `ctx.params.play` 與 `state.selection`。
- 同一分頁內叫播放器（T34 的空白鍵等）：`store.sendPlayerCommand({ type: "toggle" })`；T33 訂閱 `player:command`。

## 4. store

`createStore(api, { pollMs = 500, syncDelayMs = 300, uiDelayMs = 500, statusDelayMs = 1300 })`，view 從 `ctx.store` 取得。

### 4.1 狀態 `getState()`（唯讀）

| 欄位 | 內容 |
|---|---|
| `project` | `Project` 或 null |
| `projectPath` | 專案檔路徑（啟動時取自 `GET /api/project` 的 `X-Project-Path`） |
| `warnings` | 開啟／建立時 `ProjectOpened` 的警告，或啟動／`checkStatus()` 由 `GET /api/project/status` 取得的警告（含即時比對大綱變更） |
| `diskChanged` | `bool`；專案檔是否在上次讀寫後被外部程式修改（由 `GET /api/project/status` 更新） |
| `cues` | `Cue[]`（原文；要套用錯字修正用 `ctx.api.getCues({fixed: true})`） |
| `estimates` | `LengthEstimates` 或 null |
| `reanalyzeNeeded` | 大綱或分析參數改了、要重新分析才生效；載入與同步時以 `project.reanalyze_needed` 為準 |
| `selection` | `{items: [{kind, id}], source}`：**介面上反白的項目**，和 `project.selections`（成品勾選表）無關 |
| `playhead` | `{ms, playing, source}` |
| `activeProduct`、`activeKey` | 目前檢視的成品（預設 `condensed`）與單支輸出 key |
| `jobs` | `{id: Job}` |
| `saveState` | `idle`／`saving`／`sent`／`saved`／`error`（編輯送出後先轉 `sent`，約 1.3 秒後經 `checkStatus()` 確認寫檔才轉 `saved`） |

不要修改拿到的物件。store 每次更新都換新的物件參照，所以可以用 `===` 判斷某一列有沒有變；
不要跨事件保留舊的陣列或物件，重新從 `getState()` 讀。

### 4.2 事件（`EVENTS.*`）

`store.on(event, fn)` 回傳取消函式；另有 `off`、`once`。view 裡用 `ctx.subscribe`。

| 事件 | detail | 何時 |
|---|---|---|
| `project:loaded` | `{project, path, reason}`；reason：`startup`／`open`／`new`／`reload`／`analyze` | 整份專案換掉（`project` 可能是 null）。整頁重畫 |
| `project:changed` | `{project, changes: [{type, id?}], reason, reanalyzeNeeded}`；reason：`edit`／`sync`／`render`／`llm`／`status` | 局部修改。type：`node`、`segment`、`gap`、`removal`、`selections`（id=成品）、`highlight`、`highlights`、`typo`、`settings`、`outputs`、`student`、`suggestion`、`review`、`status`、`all` |
| `selection:changed` | `{items, source}` | 反白項目改變 |
| `playhead:changed` | `{ms, playing, source}` | 播放中每個畫格可能一次，處理要輕 |
| `job:update` | `{job}` | 每次輪詢與結束時 |
| `activeProduct:changed` | `{product, key, source}` | |
| `estimates:changed` | `{estimates}` | 預估長度更新 |
| `save:changed` | `{state, error}` | 外殼用來顯示儲存狀態與錯誤 |
| `player:command` | `{command: {type, start_ms?, end_ms?}, source}`；type：`seek`／`play`／`pause`／`toggle` | |

前六個是 PLAN 指定的，後三個是 T16 新增。`source` 是呼叫端給的字串，用來忽略自己發的事件。

`sync`：改大綱節點、segment、gap、removal、highlight、建議之後，store 會再抓一次 `GET /api/project`
（debounce 300ms），把伺服器的連帶變更（issues、flags、cutlist 重建）帶回來；有差異才發
`project:changed`（`changes: [{type: "all"}]`）。

### 4.3 寫入動作

**編輯動作不會 reject**：成功回 `EditResponse`，失敗回 `null`（外殼會跳錯誤訊息，view 不必再處理）。
所有編輯依呼叫順序排隊送出。

| 方法 | 端點 |
|---|---|
| `patchOutlineNode(id, patch)` | PATCH `/api/outline/nodes/{id}` |
| `patchSegment(id, patch)`、`patchGap`、`patchRemoval` | PATCH |
| `addRemoval(create)` | POST `/api/removals` |
| `setNodesIncluded(product, {節點ID: bool})` | PUT `/api/selections/{product}`（和目前的表合併，連點不會互相蓋掉） |
| `setSelections(product, map)` | 整份取代 |
| `patchHighlight(id, patch)`、`setHighlightOrder(ids)`、`regenerateHighlights()` | |
| `patchTypo(id, patch)` | |
| `updateSettings(draft => {…})`、`updateOutputs(…)`、`updateStudent(…)` | 傳一個修改複本的函式，整份 PUT |
| `applyEdits(ops)` | POST `/api/cutlist/batch`；多選操作一次送出，全部成功或全部不變。`ops` 是 `EditOp[]`（`{kind, target_id, patch}`） |
| `acceptSuggestion(id)`、`rejectSuggestion(id)` | |

**專案與工作動作失敗會 reject `ApiError`**（`status`、`code`、`message`），view 要 `catch`
（通常 `toastError(error)`）。

| 方法 | 說明 |
|---|---|
| `openProject(path, { discardUnsaved })`、`newProject(request)` | 回 `ProjectOpened` |
| `save()` | 立即存檔 |
| `checkStatus()` | 查詢 `GET /api/project/status`，更新 `warnings` 與 `diskChanged`（有變化才發 `project:changed`），並同步自動存檔結果與 `PROJECT_MISMATCH` |
| `reload()` | 直接用 `ctx.api` 改了專案（CSV 匯回、LLM 匯入）之後重新載入 |
| `flush()` | 等排隊中的編輯與同步完成 |
| `confirm(hash)` | `POST /api/confirm` |
| `startAnalyze({keep_edits})`、`startRender({keys})`、`startLlm(task)`、`startLlmCli(task, {tool, model, effort})` | 回 `Job` 並自動輪詢（`startLlmCli` 是訂閱版 CLI） |
| `trackJob(job)` | 追蹤工作（例如 peaks 的 202），resolve 最後的 `Job`；同一工作只輪詢一次 |
| `cancelJob(id)`、`activeJob(kind)` | |

分析完成時 store 先重新載入專案（`project:loaded`，reason=`analyze`），再發 `status: "done"` 的 `job:update`。
重新整理頁面後，進行中的工作會自動接回；mount 時用 `activeJob("analyze")` 畫出目前進度。

輸出流程（T37）：

```js
await ctx.store.flush();
const review = await ctx.api.getReview();   // 顯示未處理項目，使用者勾確認
await ctx.store.confirm(review.current_hash); // HASH_MISMATCH 時重新取得 review
await ctx.store.startRender({ keys });        // CONFIRM_REQUIRED 時要求重新確認
```

### 4.4 介面狀態與查詢

**`updateUi(ui => {…})`** 把介面狀態存進 `project.ui`（`PUT /api/project/ui`，合併 500ms 內的修改；`flush()` 會送出；關閉分頁時由 `saveUiNow()` 立即送出）。
不影響確認 hash，也不發 `project:changed`。目前的鍵：

| 鍵 | 內容 | 誰寫 |
|---|---|---|
| `last_tab` | 上次的分頁；網址沒有 `#/…` 時還原 | app.js |
| `active_product` | 目前檢視的成品 | store |
| `outline_view` | `unit`／`axis` | outline |
| `timeline` | `{zoom_pps, scroll_ms, playhead_ms, snap}` | timeline |
| `llm_report` | 上次 LLM 結果的摘要（拒絕、未判斷各最多 100 筆；`via` 是用什麼跑的） | outline |

`select(ids, {source})`、`clearSelection()`、`isSelected(id)`、`setPlayhead(ms, {playing, source})`、
`setActiveProduct(product, {key, source})`、`sendPlayerCommand(command, {source})`、
`find(id)`（依 ID 前綴找 segment／gap／removal／highlight／typo／suggestion／cue／大綱節點）。

`store.js` 匯出的 helper，各畫面請用同一套，不要自己解讀契約：

| 函式 | 說明 |
|---|---|
| `effectiveSpan(x)` | `user ?? snapped ?? span` |
| `removalApplies(removal, settings)` | 精簡版會不會刪（含未審核政策） |
| `isSegmentIncluded(project, product, segment)` | 這一段會不會進該成品：單元、細項、主軸都考慮，規則和 `core/plan.py` 相同 |
| `isIncluded(project, product, nodeId)` | 節點有沒有任何內容會進該成品（考慮主軸） |
| `isNodeChecked(project, product, nodeId)` | 只看勾選表（不在表內＝勾選），畫核取方塊用 |
| `isAxisBlocked(project, product, segment)` | 細項有勾，但所屬主軸全部取消，所以不會輸出 |
| `kindOfId(id)`、`pendingCount(project)` | |
| `PRODUCTS`、`PRODUCT_LABELS` | |

## 5. 元件與工具

| 模組 | 匯出 |
|---|---|
| `components/dom.js` | `h(tag, props, ...children)`、`append`、`clear`、`formatBytes`、`isTypingTarget(event)` |
| `components/toast.js` | `toast(message, {type, timeoutMs})`、`toastError(error, prefix)` |
| `components/modal.js` | `openModal({title, body, actions, dismissible, signal})`、`confirmDialog(message, opts)` |
| `components/progress.js` | `createProgress({label, onCancel})` → `{el, update(jobOrChild)}` |
| `components/checkbox_tree.js` | `createCheckboxTree({columns, nodes, onToggle, onSelect})`、`computeStates`、`computeToggle` |
| `components/placeholder.js` | `emptyState(title, detail)` |
| `js/util/cnnum.js` | `cnNumber(n)`：阿拉伯數字轉中文數字（100 以上原樣） |
| `js/util/keyboard.js` | `bindShortcuts(map, {signal})`：全域快捷鍵；空白鍵不會連帶觸發剛用滑鼠點過的按鈕 |
| `js/util/time.js` | `formatTime(ms, {digits})`、`formatDuration`、`formatSpan`、`parseTime`（不合法回 null）、`formatEta`、`formatDateTime` |

- 畫面文字一律繁體中文。字幕、大綱、檔名用 `h()`／`textContent` 放進 DOM，**不要用 `innerHTML`**。
- 傳 `ctx.signal` 給對話框，切換分頁時才會自動關閉。
- 全域快捷鍵先檢查 `if (isTypingTarget(event)) return;`。

checkbox-tree 的資料是「節點自己的旗標」，父節點為 false 時子節點一律視為不納入。
`onToggle` 的 `changes` 直接就是要寫回的 `{節點ID: bool}`：

```js
onToggle: async ({ column, changes }) => {
  await ctx.store.setNodesIncluded(column, changes); // column = 成品名稱
  tree.setNodes(buildNodes());                       // 成功或失敗都重建
}
```

## 6. CSS

- 每個畫面的 class 用 `.v-<view>-*`，`<view>` 是檔名：`.v-project-*`、`.v-outline-*`、`.v-timeline-*`、
  `.v-cutlist_table-*`、`.v-highlights-*`、`.v-subtitles-*`、`.v-render-*`。樣式檔裡的選擇器都要以
  `.v-<view>` 開頭，載入後不會移除，不可以寫全域元素選擇器。
- 共用 class（定義在 `app.css`，view 只使用不覆寫）：`.btn`（`-primary`、`-danger`、`-small`）、
  `.input`（`.is-invalid`）、`.panel`、`.row`、`.stack`、`.grow`、`.muted`、`.mono`、`.table`、
  `.badge`（`-info`、`-ok`、`-warn`、`-danger`、`-pending`）。元件用 `.c-*`，外殼用 `.app-*`。
- 顏色與間距用 `:root` 的變數（`--color-*`、`--space-*`、`--radius`）。時間軸色塊與清單列用同一組
  `--seg-keep`、`--seg-delete`、`--seg-pending`、`--seg-gap`、`--seg-highlight`。
- 版面：分頁區域可捲動。時間軸分頁的上半（`timeline`）高度隨內容，下半（`cutlist_table`）吃剩下的高度
  （至少 260px），根元素高度 100%；虛擬捲動在 view 自己的容器裡做（`display:flex; flex-direction:column`，
  清單 `flex:1; min-height:0; overflow:auto`）。
