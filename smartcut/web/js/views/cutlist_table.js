// 剪輯清單表格（時間軸分頁下半）：需求 8.3 的欄位、虛擬捲動、篩選、快捷鍵、批次決定。
//
// 和時間軸（T33）只透過 store 溝通：selection:changed、playhead:changed、player:command。
// K／D 依列的類型：內容段改勾選（目前的成品）、空檔改決定、刪除候選改決定。
import { h, clear } from "../../components/dom.js";
import { emptyState } from "../../components/placeholder.js";
import { confirmDialog, openModal } from "../../components/modal.js";
import { toast, toastError } from "../../components/toast.js";
import {
  EVENTS,
  PRODUCT_LABELS,
  effectiveSpan,
  removalApplies,
  isNodeChecked,
  isAxisBlocked,
  isSegmentIncluded,
} from "../store.js";
import { formatTime, formatDuration } from "../util/time.js";
import { bindShortcuts } from "../util/keyboard.js";
import { cnNumber } from "../util/cnnum.js";

// 精華的大綱勾選只決定候選範圍，成品以精華頁勾選為準
const selectionLabel = (product) => (product === "highlights" ? "精華候選" : PRODUCT_LABELS[product]);

export const styles = ["css/views/cutlist_table.css"];

const SOURCE = "cutlist_table";
const ROW_HEIGHT = 30; // 要和 cutlist_table.css 的列高一致
const OVERSCAN = 8;
const CONFIRM_OVER = 100; // 一次變更超過這個筆數先確認
const SUMMARY_CHARS = 60;

const nodeOf = (segment) => segment.item_id ?? segment.unit_id;

const COLUMNS = [
  ["id", "編號"],
  ["axis", "主軸"],
  ["unit", "單元"],
  ["item", "細項"],
  ["outline", "大綱時間"],
  ["span", "吸附後"],
  ["length", "長度"],
  ["action", "動作"],
  ["reason", "原因"],
  ["text", "字幕摘要"],
];

// 依重要程度排列
const FLAG_LABELS = {
  MISMATCH_SUSPECT: "疑似內容不符",
  PENDING_REVIEW: "待確認",
  ORPHAN: "大綱節點已刪除",
  MID_CUE_MANUAL: "切在句子中間",
  NO_CUES: "沒有字幕",
  OUT_OF_UNIT_RANGE: "超出單元範圍",
  COPY_LEADIN_SPEECH: "起點帶到前一句",
  STUDENT_NOTE: "學生版編註",
  OVERLAP_TRIMMED: "重疊已分配",
};

const REMOVAL_KINDS = {
  silence: "靜音",
  restart: "口誤重來",
  repeat: "重複",
  offtopic: "離題",
  manual: "手動",
};

const TYPE_OPTIONS = [
  ["", "全部類型"],
  ["segment", "內容段"],
  ["gap", "空檔"],
  ["removal", "刪除候選"],
];

// 切換分頁再回來時保留
const filters = { pending: false, removals: false, type: "", unit: "" };
let savedScroll = 0;
let savedProjectId = null;

// ---------------------------------------------------------------------------
// 資料整理（不碰 DOM）
// ---------------------------------------------------------------------------

/** 依生效起點排序的全部列。刪除候選的單元／細項取和它重疊最多的內容段。 */
function buildRows(cutlist) {
  const segments = cutlist.segments
    .map((obj) => ({ type: "segment", obj, span: effectiveSpan(obj) }))
    .sort((a, b) => a.span.start_ms - b.span.start_ms);
  const unitOfSegment = new Map();
  const maxEnd = [];
  segments.forEach((row, i) => {
    maxEnd.push(Math.max(row.span.end_ms, maxEnd[i - 1] ?? 0));
    row.unitId = row.obj.unit_id;
    row.itemId = row.obj.item_id;
    row.unitIds = [row.obj.unit_id];
    unitOfSegment.set(row.obj.id, row.obj.unit_id);
  });

  const owner = (span) => {
    let lo = 0;
    let hi = segments.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (segments[mid].span.start_ms < span.end_ms) lo = mid + 1;
      else hi = mid;
    }
    let best = null;
    let bestOverlap = 0;
    for (let i = lo - 1; i >= 0 && maxEnd[i] > span.start_ms; i -= 1) {
      const s = segments[i].span;
      const overlap = Math.min(s.end_ms, span.end_ms) - Math.max(s.start_ms, span.start_ms);
      if (overlap > bestOverlap) {
        best = segments[i];
        bestOverlap = overlap;
      }
    }
    return best;
  };

  const gaps = cutlist.gaps.map((obj) => ({
    type: "gap",
    obj,
    span: obj.span,
    unitId: null,
    itemId: null,
    // 單元篩選時，緊鄰該單元的空檔也要看得到（才能決定併入或刪除）
    unitIds: [unitOfSegment.get(obj.prev_seg), unitOfSegment.get(obj.next_seg)].filter(Boolean),
  }));
  const removals = cutlist.removals.map((obj) => {
    const seg = owner(obj.span);
    return {
      type: "removal",
      obj,
      span: obj.span,
      unitId: seg?.unitId ?? null,
      itemId: seg?.itemId ?? null,
      unitIds: seg ? [seg.unitId] : [],
    };
  });

  const rows = [...segments, ...gaps, ...removals];
  for (const row of rows) row.id = row.obj.id;
  return rows.sort((a, b) => a.span.start_ms - b.span.start_ms || a.id.localeCompare(b.id));
}

/** 「動作」欄：tone 決定顏色；deleted＝成品裡會拿掉；pending＝還沒有人決定。 */
function rowAction(row, project, product) {
  const { obj } = row;
  if (row.type === "segment") {
    const title = `勾選對象：${selectionLabel(product)}。以細項為單位，同細項的其他時間段會一起改變`;
    if (!isSegmentIncluded(project, product, obj)) {
      return { label: "刪除", tone: "delete", deleted: true, pending: false, title };
    }
    if (obj.flags.includes("PENDING_REVIEW")) {
      return { label: "待確認", tone: "pending", deleted: false, pending: true, title };
    }
    return { label: "保留", tone: "keep", deleted: false, pending: false, title };
  }
  if (row.type === "gap") {
    switch (obj.decision) {
      case "delete":
        return { label: "刪除", tone: "delete", deleted: true, pending: false };
      case "merge_prev":
        return { label: "併入上段", tone: "keep", deleted: false, pending: false };
      case "merge_next":
        return { label: "併入下段", tone: "keep", deleted: false, pending: false };
      case "standalone":
        return { label: "保留", tone: "keep", deleted: false, pending: false };
      default: {
        const deleted = project.settings?.heuristics?.unreviewed_policy?.gap === "apply";
        const title = `尚未決定；精簡版預設${deleted ? "刪除" : "保留"}`;
        return { label: "待定", tone: "gap", deleted, pending: true, title };
      }
    }
  }
  const deleted = removalApplies(obj, project.settings);
  const undecided = obj.decision === "pending";
  // 靜音與手動刪除不需要逐一審核（和輸出前的未處理項目算法一致）
  const pending = undecided && obj.kind !== "silence" && obj.kind !== "manual";
  const title = undecided ? `尚未審核；預設${deleted ? "刪除" : "保留"}` : "";
  if (pending) return { label: "待確認", tone: "pending", deleted, pending, title };
  return { label: deleted ? "刪除" : "保留", tone: deleted ? "delete" : "keep", deleted, pending, title };
}

function matchesFilters(row) {
  if (filters.type && row.type !== filters.type) return false;
  if (filters.unit && !row.unitIds.includes(filters.unit)) return false;
  if (filters.pending && !row.action.pending) return false;
  if (filters.removals && !row.action.deleted) return false;
  return true;
}

/**
 * 保留／不保留一些節點時要寫回的勾選表變更。
 * 單元整個沒勾時，只打開要保留的細項，其他細項維持不勾。
 */
function includeChanges(project, product, nodeIds, include) {
  const changes = {};
  if (!include) {
    for (const id of nodeIds) changes[id] = false;
    return changes;
  }
  const map = project.selections?.[product] ?? {};
  const wanted = new Set(nodeIds);
  for (const id of nodeIds) {
    const [unitId, itemNo] = id.split("-");
    changes[id] = true;
    if (map[unitId] !== false) continue;
    changes[unitId] = true;
    if (itemNo === undefined || wanted.has(unitId)) continue;
    const unit = project.outline?.units.find((u) => u.id === unitId);
    for (const item of unit?.items ?? []) {
      if (!wanted.has(item.id)) changes[item.id] = false;
    }
  }
  return changes;
}

/** span 範圍內的字幕接成一行（cues 依起點排序）。 */
function cueSummary(cues, span) {
  let lo = 0;
  let hi = cues.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (cues[mid].start_ms < span.start_ms) lo = mid + 1;
    else hi = mid;
  }
  while (lo > 0 && cues[lo - 1].end_ms > span.start_ms) lo -= 1;
  let text = "";
  for (let i = lo; i < cues.length && cues[i].start_ms < span.end_ms; i += 1) {
    text += `${text ? " " : ""}${cues[i].text}`;
    if (text.length >= SUMMARY_CHARS) return `${text.slice(0, SUMMARY_CHARS)}…`;
  }
  return text;
}

// ---------------------------------------------------------------------------
// 畫面
// ---------------------------------------------------------------------------

export function mount(el, ctx) {
  const { store, api } = ctx;

  let allRows = [];
  let visible = [];
  let indexById = new Map();
  let nodes = { units: new Map(), items: new Map(), axes: new Map() };
  let cues = [];
  let cuesRef = null;
  let unitOptions = null;
  let selected = new Set(store.getState().selection.items.map((x) => x.id));
  let cursorId = store.getState().selection.items[0]?.id ?? null;
  let anchorId = cursorId;
  let advance = null; // 決定之後列被篩掉時，改選下一列
  let version = 0;
  let rebuildFrame = 0;
  let drawFrame = 0;
  let confirming = false;
  const slots = [];

  // ---- 工具列 --------------------------------------------------------------

  const checkbox = (key, label) =>
    h(
      "label",
      { class: "v-cutlist_table-check" },
      h("input", {
        type: "checkbox",
        checked: filters[key],
        dataset: { filter: key },
        onchange: (e) => setFilter(key, e.target.checked),
      }),
      label,
    );
  const typeSelect = h(
    "select",
    { "aria-label": "類型篩選", dataset: { filter: "type" }, onchange: (e) => setFilter("type", e.target.value) },
    TYPE_OPTIONS.map(([value, label]) => h("option", { value }, label)),
  );
  typeSelect.value = filters.type;
  const unitSelect = h("select", {
    "aria-label": "單元篩選",
    dataset: { filter: "unit" },
    onchange: (e) => setFilter("unit", e.target.value),
  });
  const countText = h("span", { class: "muted v-cutlist_table-count" });
  const selectionText = h("span", { class: "v-cutlist_table-selection", "aria-live": "polite" });
  const productText = h("span", { class: "muted v-cutlist_table-product" });

  const button = (action, label, title, run) =>
    h(
      "button",
      { type: "button", class: "btn btn-small", dataset: { action }, title, onclick: run },
      label,
    );
  const buttons = {
    keep: button("keep", "保留 K", "保留選取的列", () => decide("keep")),
    delete: button("delete", "刪除 D", "刪除選取的列", () => decide("delete")),
    mergePrev: button("merge_prev", "併入上段", "選取的空檔併入上一段", () => setDecision("merge_prev")),
    mergeNext: button("merge_next", "併入下段", "選取的空檔併入下一段", () => setDecision("merge_next")),
    reset: button("reset", "重設待定", "選取的空檔與刪除候選改回尚未決定", () => setDecision("pending")),
    verify: button("verify", "內容已確認", "選取的待確認內容段標記為內容相符", () => verify()),
  };

  // --window（pywebview）：WKWebView 不處理 <a download>，改用原生存檔對話框；瀏覽器照常下載
  async function exportNative(event) {
    const native = window.pywebview?.api;
    if (!native) return;
    event.preventDefault();
    try {
      const response = await fetch(api.exportCsvUrl(), { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const bytes = new Uint8Array(await response.arrayBuffer());
      let binary = "";
      for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      const saved = await native.save_file(btoa(binary), "cutlist.csv");
      if (saved) toast(`已儲存 ${saved}`);
    } catch (error) {
      toastError(error, "匯出 CSV 失敗");
    }
  }

  const exportLink = h(
    "a",
    {
      class: "btn btn-small",
      href: api.exportCsvUrl(),
      download: "cutlist.csv",
      title: "下載 cutlist.csv，可在試算表修改後匯回",
      onclick: exportNative,
    },
    "匯出 CSV",
  );
  const fileInput = h("input", { type: "file", accept: ".csv,text/csv" });
  fileInput.hidden = true;
  fileInput.addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) await importCsvFile(file);
  });
  const importButton = h(
    "button",
    { type: "button", class: "btn btn-small", title: "從 cutlist.csv 匯回；先預覽變更，確認後才套用", onclick: () => fileInput.click() },
    "匯入 CSV",
  );

  function rejectedListNode(rejected) {
    if (!rejected?.length) return null;
    const shown = rejected.slice(0, 10).map((r) => {
      const head = [`第 ${r.index} 列`, r.id, r.field].filter(Boolean).join(" ");
      return h("li", {}, `${head}：${r.reason}`);
    });
    const rest = rejected.length - shown.length;
    return h(
      "div",
      { class: "stack" },
      h("ul", {}, shown),
      rest > 0 ? h("p", { class: "muted" }, `…還有 ${rest} 筆`) : null,
    );
  }

  // 直接把 File 原樣送給伺服器解碼（UTF-8 或 Big5／CP950）；不能用 file.text()，那會以 UTF-8 解讀 Big5 檔
  async function importCsvFile(file) {
    let preview;
    try {
      preview = await api.importCsv(file, { dryRun: true });
    } catch (error) {
      toastError(error, "CSV 檢查失敗");
      return;
    }
    const changed = preview.changed?.length ?? 0;
    const rejected = preview.rejected?.length ?? 0;
    const list = rejectedListNode(preview.rejected);
    if (!changed) {
      if (!rejected) {
        toast(`CSV 沒有需要套用的變更（退回 ${rejected} 列）`, { type: "warn" });
        return;
      }
      await openModal({
        title: "匯入 CSV",
        body: h("div", { class: "stack" }, h("p", {}, `CSV 沒有需要套用的變更（退回 ${rejected} 列）`), list),
        signal: ctx.signal,
      }).result;
      return;
    }
    const ok = await confirmDialog(
      h("div", { class: "stack" }, h("p", {}, `將套用 ${changed} 項變更，${rejected} 列會被退回。要套用嗎？`), list),
      {
        title: "匯入 CSV",
        okLabel: "套用",
        signal: ctx.signal,
      },
    );
    if (!ok) return;
    try {
      const applied = await api.importCsv(file);
      await store.reload();
      const appliedChanged = applied?.changed?.length ?? 0;
      const appliedRejected = applied?.rejected?.length ?? 0;
      toast(
        appliedRejected
          ? `已套用 ${appliedChanged} 項變更（退回 ${appliedRejected} 列）`
          : `已套用 ${appliedChanged} 項變更`,
      );
    } catch (error) {
      toastError(error, "匯入 CSV 失敗");
    }
  }

  const toolbar = h(
    "div",
    { class: "v-cutlist_table-toolbar" },
    h(
      "div",
      { class: "row" },
      typeSelect,
      unitSelect,
      checkbox("pending", "只看待確認"),
      checkbox("removals", "只看刪除"),
      countText,
      h("span", { class: "grow" }),
      productText,
    ),
    h(
      "div",
      { class: "row" },
      Object.values(buttons),
      exportLink,
      importButton,
      fileInput,
      selectionText,
      h("span", { class: "grow" }),
      h(
        "span",
        { class: "muted v-cutlist_table-hint" },
        "空白 播放／暫停　K 保留　D 刪除　← → 上／下一列　Shift／⌘／Ctrl 點選多列",
      ),
    ),
  );

  // ---- 表格 ----------------------------------------------------------------

  const header = h(
    "div",
    { class: "v-cutlist_table-head v-cutlist_table-grid", role: "row" },
    COLUMNS.map(([key, label]) =>
      h("span", { class: `v-cutlist_table-cell v-cutlist_table-col-${key}`, role: "columnheader" }, label),
    ),
  );
  const body = h("div", { class: "v-cutlist_table-body", role: "rowgroup" });
  const emptyText = h("p", { class: "muted v-cutlist_table-nomatch", hidden: true }, "沒有符合篩選條件的列");
  const scroller = h(
    "div",
    {
      class: "v-cutlist_table-scroll",
      role: "grid",
      tabindex: "0",
      "aria-label": "剪輯清單",
      "aria-multiselectable": "true",
    },
    header,
    body,
    emptyText,
  );
  const content = h("div", { class: "v-cutlist_table-content" }, toolbar, scroller);
  const empty = emptyState("尚未分析", "分析完成後，剪輯清單會顯示在這裡。");
  el.classList.add("v-cutlist_table");
  el.append(content, empty);

  function createSlot() {
    const cells = {};
    const rowEl = h(
      "div",
      { class: "v-cutlist_table-row v-cutlist_table-grid", role: "row" },
      COLUMNS.map(([key]) => {
        cells[key] = h("span", { class: `v-cutlist_table-cell v-cutlist_table-col-${key}`, role: "gridcell" });
        return cells[key];
      }),
    );
    const badge = h("span", { class: "v-cutlist_table-action" });
    cells.action.append(badge);
    body.append(rowEl);
    return { el: rowEl, cells, badge, row: null, index: -1, version: -1 };
  }

  const put = (cell, text, title = text) => {
    cell.textContent = text;
    cell.title = title === "-" ? "" : title;
  };

  /** 把一列的內容寫進重複使用的 DOM。 */
  function fill(slot, row, index) {
    const { obj, span, type, action } = row;
    const { cells, badge } = slot;
    const product = store.getState().activeProduct;
    const unit = nodes.units.get(row.unitId);
    const item = nodes.items.get(row.itemId);

    slot.el.dataset.id = row.id;
    slot.el.dataset.type = type;
    slot.el.dataset.tone = action.tone;
    slot.el.setAttribute("aria-rowindex", index + 2);
    slot.el.style.transform = `translateY(${index * ROW_HEIGHT}px)`;

    put(cells.id, row.id);
    const axes = type === "segment" ? obj.axis_ids.map((id) => nodes.axes.get(id)).filter(Boolean) : [];
    put(
      cells.axis,
      axes.map((a) => String(a.no).padStart(2, "0")).join("、") || "-",
      axes.map((a) => a.title).join("、") || "-",
    );
    put(cells.unit, unit ? `${cnNumber(unit.no)}　${unit.title}` : "-");
    put(cells.item, item ? item.title : "-");

    if (type === "segment") {
      put(cells.outline, `${formatTime(obj.outline.start_ms, { digits: 0 })}–${formatTime(obj.outline.end_ms, { digits: 0 })}`);
    } else {
      put(cells.outline, type === "gap" ? "（空檔）" : "-");
    }
    const manual = type === "segment" && Boolean(obj.user);
    const spanText = `${formatTime(span.start_ms, { digits: 1 })}–${formatTime(span.end_ms, { digits: 1 })}`;
    put(cells.span, spanText, manual ? `手動調整：${spanText}` : spanText);
    cells.span.classList.toggle("is-manual", manual);
    put(cells.length, formatDuration(span.end_ms - span.start_ms));

    badge.textContent = action.label;
    badge.title = action.title ?? "";

    let reason = "-";
    let text = "";
    if (type === "segment") {
      const notes = Object.keys(FLAG_LABELS)
        .filter((flag) => obj.flags.includes(flag))
        .map((flag) => FLAG_LABELS[flag]);
      const project = store.getState().project;
      if (isAxisBlocked(project, product, obj)) {
        notes.unshift(axes.length ? `所屬主軸未勾選（${selectionLabel(product)}）` : "不屬於任何主軸");
      }
      if (!isNodeChecked(project, product, nodeOf(obj))) notes.unshift(`未勾選（${selectionLabel(product)}）`);
      if (obj.note) notes.push(obj.note);
      reason = notes.join("、") || "-";
      text = cueSummary(cues, span);
    } else if (type === "gap") {
      reason = "空檔";
      text = obj.text.replaceAll("\n", " ");
    } else {
      // 原因多半已經用種類開頭（「靜音 4.4 秒…」「口誤重來：…」），不要重複
      const kind = REMOVAL_KINDS[obj.kind] ?? obj.kind;
      reason = obj.reason.startsWith(kind) ? obj.reason : `${kind}：${obj.reason}`;
      text = obj.removed_text.replaceAll("\n", " ");
    }
    put(cells.reason, reason);
    put(cells.text, text || "（無）", text);
  }

  function markSlot(slot) {
    const { row } = slot;
    const isSelected = selected.has(row.id);
    const { ms } = store.getState().playhead;
    slot.el.classList.toggle("is-selected", isSelected);
    slot.el.setAttribute("aria-selected", isSelected);
    slot.el.classList.toggle("is-playing", ms >= row.span.start_ms && ms < row.span.end_ms);
  }

  const markAll = () => slots.forEach((slot) => slot.row && markSlot(slot));

  /** 只建立看得到的列；DOM 依 index 輪流重複使用。 */
  function draw() {
    cancelAnimationFrame(drawFrame);
    drawFrame = 0;
    const height = scroller.clientHeight || 400;
    const needed = Math.ceil(height / ROW_HEIGHT) + OVERSCAN * 2 + 1;
    while (slots.length < needed) {
      slots.push(createSlot());
      version += 1; // 對應關係改變，全部重寫
    }
    const first = Math.max(0, Math.floor(scroller.scrollTop / ROW_HEIGHT) - OVERSCAN);
    const last = Math.min(visible.length, first + slots.length);
    for (let i = first; i < first + slots.length; i += 1) {
      const slot = slots[i % slots.length];
      if (i >= last) {
        slot.row = null;
        slot.el.hidden = true;
        delete slot.el.dataset.id;
        continue;
      }
      if (slot.index !== i || slot.row !== visible[i] || slot.version !== version) {
        slot.row = visible[i];
        slot.index = i;
        slot.version = version;
        slot.el.hidden = false;
        fill(slot, slot.row, i);
      }
      markSlot(slot);
    }
  }

  const scheduleDraw = () => {
    drawFrame ||= requestAnimationFrame(draw);
  };

  function ensureVisible(index) {
    const top = index * ROW_HEIGHT;
    const room = scroller.clientHeight - header.offsetHeight;
    if (top < scroller.scrollTop) scroller.scrollTop = top;
    else if (top + ROW_HEIGHT > scroller.scrollTop + room) scroller.scrollTop = top + ROW_HEIGHT - room;
    draw();
  }

  // ---- 重新整理資料 --------------------------------------------------------

  function updateToolbar() {
    const { activeProduct } = store.getState();
    countText.textContent = `顯示 ${visible.length} / ${allRows.length} 列`;
    productText.textContent = `內容段勾選對象：${selectionLabel(activeProduct)}`;
    const rows = selectedRows();
    const hidden = selected.size - rows.length;
    const hiddenText = hidden > 0 ? `${hidden} 項被篩選隱藏，不會變更` : "";
    selectionText.textContent = rows.length
      ? `已選 ${rows.length} 列${hiddenText ? `（另有 ${hiddenText}）` : ""}`
      : hiddenText;
    const has = (test) => rows.some(test);
    buttons.keep.disabled = buttons.delete.disabled = !rows.length;
    buttons.mergePrev.disabled = !has((r) => r.type === "gap" && r.obj.prev_seg);
    buttons.mergeNext.disabled = !has((r) => r.type === "gap" && r.obj.next_seg);
    buttons.reset.disabled = !has((r) => r.type !== "segment" && r.obj.decision !== "pending");
    buttons.verify.disabled = !has((r) => r.type === "segment" && r.obj.flags.includes("PENDING_REVIEW"));
  }

  function applyFilters() {
    visible = allRows.filter(matchesFilters);
    indexById = new Map(visible.map((row, i) => [row.id, i]));
    version += 1;
    body.style.height = `${visible.length * ROW_HEIGHT}px`;
    emptyText.hidden = visible.length > 0;
    scroller.setAttribute("aria-rowcount", visible.length + 1);
  }

  function rebuild() {
    cancelAnimationFrame(rebuildFrame);
    rebuildFrame = 0;
    const { project, activeProduct, cues: rawCues, saveState } = store.getState();
    const cutlist = project?.cutlist;
    content.hidden = !cutlist;
    empty.hidden = Boolean(cutlist);
    if (!cutlist) {
      allRows = [];
      applyFilters();
      return;
    }
    if (cuesRef !== rawCues) {
      cuesRef = rawCues;
      cues = [...rawCues].sort((a, b) => a.start_ms - b.start_ms);
    }
    const units = project.outline?.units ?? [];
    nodes = {
      units: new Map(units.map((u) => [u.id, u])),
      items: new Map(units.flatMap((u) => u.items.map((i) => [i.id, i]))),
      axes: new Map((project.outline?.axes ?? []).map((a) => [a.id, a])),
    };
    if (filters.unit && !nodes.units.has(filters.unit)) filters.unit = "";
    // 單元沒變就不要換選項，避免打開中的下拉選單被關掉
    const unitKey = JSON.stringify(units.map((u) => [u.id, u.no, u.title]));
    if (unitKey !== unitOptions) {
      unitOptions = unitKey;
      clear(unitSelect).append(
        h("option", { value: "" }, "全部單元"),
        ...units.map((u) => h("option", { value: u.id }, `${cnNumber(u.no)}　${u.title}`)),
      );
    }
    unitSelect.value = filters.unit;

    allRows = buildRows(cutlist);
    for (const row of allRows) row.action = rowAction(row, project, activeProduct);
    applyFilters();
    draw();
    advanceIfHidden(saveState);
    updateToolbar();
  }

  const scheduleRebuild = () => {
    rebuildFrame ||= requestAnimationFrame(rebuild);
  };

  function advanceIfHidden(saveState) {
    if (!advance) return;
    if (advance.ids.some((id) => indexById.has(id))) {
      if (saveState !== "saving") advance = null;
      return;
    }
    const { index } = advance;
    advance = null;
    const next = visible[Math.min(index, visible.length - 1)];
    if (next) goTo(next);
  }

  function setFilter(key, value) {
    filters[key] = value;
    advance = null;
    scroller.scrollTop = 0;
    applyFilters();
    const index = indexById.get(cursorId);
    if (index !== undefined) ensureVisible(index);
    else draw();
    updateToolbar();
  }

  // ---- 選取 ----------------------------------------------------------------

  const selectedRows = () => (selected.size ? visible.filter((row) => selected.has(row.id)) : []);

  function select(ids) {
    store.select(ids, { source: SOURCE });
  }

  /** 選一列、捲到看得到，播放器跳到開頭。 */
  function goTo(row) {
    cursorId = anchorId = row.id;
    select([row.id]);
    ensureVisible(indexById.get(row.id));
    store.sendPlayerCommand({ type: "seek", start_ms: row.span.start_ms }, { source: SOURCE });
  }

  function step(delta) {
    if (!visible.length) return;
    let index = selected.has(cursorId) ? indexById.get(cursorId) : undefined;
    if (index === undefined) index = indexById.get(selectedRows()[0]?.id);
    if (index === undefined) {
      // 沒有選取時從播放位置找
      const { ms } = store.getState().playhead;
      const after = visible.findIndex((row) => row.span.start_ms >= ms);
      index = after < 0 ? visible.length - 1 : delta > 0 ? after : Math.max(0, after - 1);
    } else {
      index = Math.min(visible.length - 1, Math.max(0, index + delta));
    }
    goTo(visible[index]);
  }

  body.addEventListener("click", (event) => {
    const id = event.target.closest("[data-id]")?.dataset.id;
    const index = indexById.get(id);
    if (index === undefined) return;
    advance = null;
    const toggle = event.ctrlKey || event.metaKey;
    const from = indexById.get(anchorId);
    cursorId = id;
    if (event.shiftKey && from !== undefined) {
      const range = visible.slice(Math.min(from, index), Math.max(from, index) + 1).map((r) => r.id);
      select(toggle ? [...new Set([...selected, ...range])] : range);
      return;
    }
    anchorId = id;
    if (toggle) {
      select(selected.has(id) ? [...selected].filter((x) => x !== id) : [...selected, id]);
      return;
    }
    select([id]);
    const { start_ms, end_ms } = visible[index].span;
    store.sendPlayerCommand({ type: "play", start_ms, end_ms }, { source: SOURCE });
  });

  scroller.addEventListener("keydown", (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "a") return;
    event.preventDefault();
    select(visible.map((row) => row.id));
  });
  scroller.addEventListener("scroll", () => {
    savedScroll = scroller.scrollTop;
    scheduleDraw();
  });

  // ---- 決定 ----------------------------------------------------------------

  async function confirmed(count, label) {
    if (count <= CONFIRM_OVER) return true;
    if (confirming) return false;
    confirming = true;
    const ok = await confirmDialog(`要把 ${count} 列改成「${label}」嗎？`, {
      title: "批次變更",
      signal: ctx.signal,
    });
    confirming = false;
    return ok;
  }

  function rememberPosition(rows) {
    advance = { ids: rows.map((r) => r.id), index: indexById.get(rows[0].id) };
  }

  const decisionOp = (row, decision) => ({ kind: row.type, target_id: row.id, patch: { decision } });

  /** K／D：依列的類型呼叫不同的寫入動作。 */
  async function decide(choice) {
    const rows = selectedRows();
    if (!rows.length) return;
    const include = choice === "keep";
    const state = store.getState();
    const product = state.activeProduct;
    // 還有編輯在排隊時，畫面上的值可能是舊的，不能用它略過
    const saving = state.saveState === "saving";
    const gapDecision = include ? "standalone" : "delete";
    const removalDecision = include ? "reject" : "apply";

    if (include && rows.some((r) => r.type === "segment" && isAxisBlocked(state.project, product, r.obj))) {
      toast(`有內容段不在「${selectionLabel(product)}」勾選的主軸內，請到「大綱與選用」的主軸檢視勾選主軸`, { type: "warn" });
    }
    const segments = rows.filter(
      (r) => r.type === "segment" && (saving || isNodeChecked(state.project, product, nodeOf(r.obj)) !== include),
    );
    const gaps = rows.filter(
      // K 不覆蓋已經決定併入上段／下段的空檔（那也是保留）
      (r) =>
        r.type === "gap" &&
        (saving || (include ? ["pending", "delete"].includes(r.obj.decision) : r.obj.decision !== gapDecision)),
    );
    const removals = rows.filter(
      (r) => r.type === "removal" && (saving || r.obj.decision !== removalDecision),
    );
    const count = segments.length + gaps.length + removals.length;
    if (!count || !(await confirmed(count, include ? "保留" : "刪除"))) return;

    rememberPosition(rows);
    if (segments.length) {
      const nodeIds = [...new Set(segments.map((r) => nodeOf(r.obj)))];
      const project = store.getState().project;
      store.setNodesIncluded(product, includeChanges(project, product, nodeIds, include));
    }
    store.applyEdits([
      ...gaps.map((r) => decisionOp(r, gapDecision)),
      ...removals.map((r) => decisionOp(r, removalDecision)),
    ]);
  }

  /** 併入上段／下段（只有空檔）、重設待定（空檔與刪除候選）。 */
  async function setDecision(decision) {
    const rows = selectedRows();
    const needs = { merge_prev: "prev_seg", merge_next: "next_seg" }[decision];
    const targets = rows.filter((r) => (needs ? r.type === "gap" && r.obj[needs] : r.type !== "segment"));
    const label = { merge_prev: "併入上段", merge_next: "併入下段", pending: "待定" }[decision];
    if (!targets.length || !(await confirmed(targets.length, label))) return;
    rememberPosition(rows);
    store.applyEdits(targets.map((r) => decisionOp(r, decision)));
  }

  async function verify() {
    const rows = selectedRows();
    const targets = rows.filter((r) => r.type === "segment" && r.obj.flags.includes("PENDING_REVIEW"));
    if (!targets.length || !(await confirmed(targets.length, "內容已確認"))) return;
    rememberPosition(rows);
    store.applyEdits(targets.map((r) => ({ kind: "segment", target_id: r.id, patch: { verdict: "match" } })));
  }

  bindShortcuts(
    {
      space: { run: () => store.sendPlayerCommand({ type: "toggle" }, { source: SOURCE }) },
      k: { run: () => decide("keep") },
      d: { run: () => decide("delete") },
      left: { run: () => step(-1), repeat: true },
      right: { run: () => step(1), repeat: true },
    },
    { signal: ctx.signal },
  );

  // ---- 事件 ----------------------------------------------------------------

  ctx.subscribe(EVENTS.PROJECT_LOADED, ({ project }) => {
    if (project?.id !== savedProjectId) {
      savedProjectId = project?.id ?? null;
      filters.unit = "";
      advance = null;
      scroller.scrollTop = 0;
    }
    scheduleRebuild();
  });
  ctx.subscribe(EVENTS.PROJECT_CHANGED, scheduleRebuild);
  ctx.subscribe(EVENTS.ACTIVE_PRODUCT_CHANGED, scheduleRebuild);
  ctx.subscribe(EVENTS.SELECTION_CHANGED, ({ items, source }) => {
    selected = new Set(items.map((x) => x.id));
    if (source !== SOURCE) {
      // 時間軸等其他畫面選的：捲過去
      advance = null;
      cursorId = anchorId = items[0]?.id ?? null;
      const index = indexById.get(cursorId);
      if (index !== undefined) ensureVisible(index);
    }
    markAll();
    updateToolbar();
  });
  ctx.subscribe(EVENTS.PLAYHEAD_CHANGED, markAll);

  const resize = new ResizeObserver(scheduleDraw);
  resize.observe(scroller);
  ctx.onCleanup(() => {
    resize.disconnect();
    cancelAnimationFrame(rebuildFrame);
    cancelAnimationFrame(drawFrame);
  });

  const sameProject = store.getState().project.id === savedProjectId;
  if (!sameProject) {
    savedProjectId = store.getState().project.id;
    savedScroll = 0;
    filters.unit = "";
  }
  const scrollTo = savedScroll;
  rebuild();
  // 有選取就捲到選取的列，否則回到上次的位置
  const index = indexById.get(cursorId);
  if (index !== undefined) ensureVisible(index);
  else if (scrollTo) {
    scroller.scrollTop = scrollTo;
    draw();
  }
}

export function unmount() {}
