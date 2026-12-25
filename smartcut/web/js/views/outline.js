// 大綱樹／內容選用（T32）。介面與慣例見 docs/frontend.md、PLAN 5.2。
//
// 版面：上方工具列；左側是樹（單元→細項 或 主軸→單元→細項）與「空檔／重疊」清單；
// 右側是節點詳情（可編輯）與 LLM 建議；下方是即時預估長度。
// 跨分頁要保留的介面狀態（篩選、展開、未套用的修改）放在模組層；檢視方式與 LLM 結果報告存在 project.ui，
// 重新整理或重開專案後還在。
import { h, append, clear, isTypingTarget } from "../../components/dom.js";
import { createCheckboxTree } from "../../components/checkbox_tree.js";
import { emptyState } from "../../components/placeholder.js";
import { confirmDialog } from "../../components/modal.js";
import { createCliPanel } from "../../components/llm_cli.js";
import { createProgress } from "../../components/progress.js";
import { toast, toastError } from "../../components/toast.js";
import { formatDateTime, formatDuration, formatSpan, formatTime, parseTime } from "../util/time.js";
import {
  EVENTS,
  PRODUCTS,
  PRODUCT_LABELS,
  effectiveSpan,
  isAxisBlocked,
  isIncluded,
  isNodeChecked,
  isSegmentIncluded,
  kindOfId,
  removalApplies,
} from "../store.js";

export const styles = ["css/views/outline.css"];

const ESTIMATE_DEBOUNCE_MS = 80;
// 不影響長度預估的變更種類，不必重抓
const NO_ESTIMATE_CHANGES = new Set(["typo", "review", "outputs"]);

const FILTERS = [
  ["pending", "待確認"],
  ["student", "學生版編註"],
  ["overlap", "重疊"],
  ["gap", "空檔"],
];

const GAP_DECISIONS = [
  ["pending", "未決定"],
  ["merge_prev", "併入前段"],
  ["merge_next", "併入後段"],
  ["standalone", "獨立保留"],
  ["delete", "刪除"],
];

const VERDICT = {
  match: ["相符", "ok"],
  unknown: ["未判斷", "warn"],
  mismatch_suspect: ["疑似不符", "pending"],
};
const METHOD = { heuristic: "啟發式", llm: "LLM", user: "手動確認" };
const SUGGESTION_TASK = { match: "內容比對", highlight: "精華片段", disfluency: "口誤／重複", typo: "錯字" };
const SUGGESTION_STATUS = { open: "待處理", accepted: "已接受", rejected: "已拒絕" };
const REPORT_LIMIT = 100; // 存進專案檔的報告，每一類最多留幾筆
const LLM_TASK = { match: "內容比對", typos: "錯字", disfluency: "口誤／重複", highlights: "精華" };

// ---- 跨分頁保留的介面狀態 --------------------------------------------------
let viewMode = null; // "unit" | "axis"
let selectedId = null; // 大綱節點 ID 或空檔 ID
let selectedKey = null; // 樹上被選的列
const activeFilters = new Set();
const expandedMemo = new Map();
const drafts = new Map(); // 節點 ID -> 未套用的表單內容
let llmTask = "match"; // 匯出提示與直接分析的項目
let seenJobs = new Set();
const jobVia = new Map(); // 分析工作 ID -> 用什麼跑的（寫進結果報告）
let lastProjectId = null;

// ---- 純函式 ---------------------------------------------------------------

const CN = "零一二三四五六七八九";
function cnNumber(n) {
  if (n < 10) return CN[n];
  if (n < 100) {
    const tens = Math.floor(n / 10);
    return `${tens > 1 ? CN[tens] : ""}十${n % 10 ? CN[n % 10] : ""}`;
  }
  return String(n);
}

const pad2 = (n) => String(n).padStart(2, "0");
const spanLength = (s) => s.end_ms - s.start_ms;
const overlapMs = (a, b) => Math.max(0, Math.min(a.end_ms, b.end_ms) - Math.max(a.start_ms, b.start_ms));
const sumLengths = (list) => list.reduce((t, x) => t + spanLength(x), 0);
/** 輸入框用的時間：整秒不帶小數。 */
const inputTime = (ms) => formatTime(ms, { digits: ms % 1000 ? 3 : 0 });

const nodeKind = (id) => (id.startsWith("A") ? "axis" : id.includes("-") ? "item" : "unit");
const nodeRanges = (node) =>
  nodeKind(node.id) === "unit" ? (node.range ? [node.range] : []) : node.ranges;

function nodeHeading(node) {
  const kind = nodeKind(node.id);
  if (kind === "axis") return `主軸 ${pad2(node.no)} ${node.title}`;
  if (kind === "unit") return `第${cnNumber(node.no)}單元：${node.title}`;
  return `${node.no} ${node.title}`;
}

const badge = (text, type) => h("span", { class: `badge${type ? ` badge-${type}` : ""}` }, text);

/** 把專案資料整理成各節點要用的索引（每次重畫重建，10 單元的資料量很小）。 */
function buildIndex(project) {
  const cutlist = project.cutlist;
  const segments = cutlist?.segments ?? [];
  const gaps = cutlist?.gaps ?? [];
  const issues = cutlist?.issues ?? [];
  const segById = new Map(segments.map((s) => [s.id, s]));
  const segsOfNode = new Map();
  const add = (id, seg) => {
    if (!segsOfNode.has(id)) segsOfNode.set(id, []);
    segsOfNode.get(id).push(seg);
  };
  for (const s of segments) {
    add(s.item_id ?? s.unit_id, s);
    if (s.item_id) add(s.unit_id, s);
    for (const a of s.axis_ids) add(a, s);
  }
  const pendingRefs = new Set(issues.filter((i) => i.severity === "pending").flatMap((i) => i.refs));
  const outlineIssues = project.outline.outline_issues;
  const overlapRefs = new Set(outlineIssues.filter((i) => i.kind === "overlap").flatMap((i) => i.refs));
  const gapRefs = new Set(outlineIssues.filter((i) => i.kind === "gap").flatMap((i) => i.refs));
  const axisMismatch = new Set(outlineIssues.filter((i) => i.kind === "axis_mismatch").flatMap((i) => i.refs));
  const unitOfSeg = (id) => segById.get(id)?.unit_id;
  const gapUnits = new Map(); // unit id -> 是否有未決定的空檔
  for (const g of gaps) {
    for (const u of [unitOfSeg(g.prev_seg), unitOfSeg(g.next_seg)]) {
      if (u) gapUnits.set(u, gapUnits.get(u) || g.decision === "pending");
    }
  }
  const openTargets = new Set(
    project.suggestions.filter((s) => s.status === "open").map((s) => s.target_id),
  );
  // 節點有勾選、但所屬主軸全部取消勾選，所以不會輸出的成品
  const axisBlocked = new Map();
  for (const [id, segs] of segsOfNode) {
    if (nodeKind(id) === "axis" || !segs.some((s) => s.axis_ids.length)) continue;
    const products = PRODUCTS.filter(
      (p) => isNodeChecked(project, p, id) && segs.every((s) => isAxisBlocked(project, p, s)),
    );
    if (products.length) axisBlocked.set(id, products);
  }
  return {
    segById, segsOfNode, pendingRefs, overlapRefs, gapRefs, axisMismatch, gapUnits, openTargets, axisBlocked,
  };
}

/** 節點自己的標示：[{key, text, type}]。 */
function ownBadges(node, index) {
  const kind = nodeKind(node.id);
  // 主軸的段落標示在單元與細項上，主軸列只看直接指向它的問題
  const segs = kind === "axis" ? [] : (index.segsOfNode.get(node.id) ?? []);
  const direct = kind === "unit" ? segs.filter((s) => !s.item_id) : segs;
  const hasFlag = (flag) => direct.some((s) => s.flags.includes(flag));
  const out = [];
  if (
    index.pendingRefs.has(node.id) ||
    hasFlag("PENDING_REVIEW") ||
    hasFlag("MISMATCH_SUSPECT") ||
    direct.some((s) => s.match.verdict === "mismatch_suspect" || index.pendingRefs.has(s.id))
  ) {
    out.push({ key: "pending", text: "待確認", type: "pending" });
  }
  if (node.student_note || hasFlag("STUDENT_NOTE")) out.push({ key: "student", text: "學生版", type: "info" });
  if (index.overlapRefs.has(node.id)) out.push({ key: "overlap", text: "重疊", type: "warn" });
  if (index.gapUnits.has(node.id)) {
    const pending = index.gapUnits.get(node.id);
    out.push({ key: "gap", text: pending ? "空檔未決定" : "空檔", type: pending ? "pending" : "warn" });
  } else if (index.gapRefs.has(node.id)) {
    out.push({ key: "gap", text: "空檔", type: "warn" });
  }
  if (index.axisMismatch.has(node.id)) out.push({ key: "mismatch", text: "主軸時間不符", type: "warn" });
  if (index.axisBlocked.has(node.id)) {
    const names = index.axisBlocked.get(node.id).map((p) => PRODUCT_LABELS[p]);
    out.push({ key: "axisoff", text: `主軸未勾選：${names.join("、")}`, type: "warn" });
  }
  if (kind === "item" && !node.ranges.length) out.push({ key: "notime", text: "缺時間", type: "danger" });
  if (hasFlag("MID_CUE_MANUAL")) out.push({ key: "midcue", text: "句中切點", type: "warn" });
  if (direct.some((s) => index.openTargets.has(s.id)) || index.openTargets.has(node.id)) {
    out.push({ key: "suggestion", text: "有建議", type: "info" });
  }
  if (node.edited) out.push({ key: "edited", text: "已修改", type: "" });
  return out;
}

const checkedFlags = (project, id) =>
  Object.fromEntries(PRODUCTS.map((p) => [p, project.selections?.[p]?.[id] !== false]));

/**
 * 建立樹的節點資料。回傳 {nodes, meta}；meta: key -> {id, ancestors, keys(標示)}。
 */
function buildTree(project, index, mode) {
  const meta = new Map();
  const { axes, units } = project.outline;

  const label = (title, time) =>
    h(
      "span",
      { class: "v-outline-label", title: time ? `${title}　${time}` : title },
      h("span", { class: "v-outline-label-title" }, title),
      time ? h("span", { class: "v-outline-label-time" }, time) : null,
    );

  const make = (node, key, ancestors, text, time, extra = [], children = []) => {
    const badges = [...ownBadges(node, index), ...extra];
    // 子節點有待確認時，父節點也顯示，收合時看得到
    const childPending = children.some((c) => c.hasPending);
    if (childPending && !badges.some((b) => b.key === "pending")) {
      badges.unshift({ key: "pending", text: "待確認", type: "pending" });
    }
    meta.set(key, { id: node.id, ancestors, keys: new Set(ownBadges(node, index).map((b) => b.key)) });
    return {
      id: node.id,
      key,
      label: label(text, time),
      checked: checkedFlags(project, node.id),
      badges,
      children,
      hasPending: badges.some((b) => b.key === "pending"),
      expanded: expandedMemo.get(key) ?? false,
    };
  };

  const itemNode = (item, key, ancestors, extra) =>
    make(
      item,
      key,
      ancestors,
      nodeHeading(item),
      item.ranges.length
        ? `${item.ranges.map((r) => formatSpan(r)).join("、")}（${item.ranges
            .map((r) => formatDuration(spanLength(r)))
            .join("+")}）`
        : "",
      extra,
    );

  const unitNode = (unit, key, ancestors, axis) => {
    const childPath = [...ancestors, key];
    const items = unit.items.map((item) => {
      const itemKey = axis ? `${key}/${item.id}` : item.id;
      const outside =
        axis && item.ranges.length && !item.ranges.some((r) => axis.ranges.some((a) => overlapMs(r, a) > 0));
      return itemNode(item, itemKey, childPath, outside ? [{ key: "outside", text: "不在主軸時段", type: "" }] : []);
    });
    let time = "";
    if (axis && unit.range) {
      const inAxis = axis.ranges.reduce((t, a) => t + overlapMs(a, unit.range), 0);
      time = `本主軸 ${formatDuration(inAxis)}／單元 ${formatDuration(spanLength(unit.range))}`;
    } else if (unit.range) {
      time = `${formatSpan(unit.range)}（${formatDuration(spanLength(unit.range))}）`;
    }
    return make(unit, key, ancestors, nodeHeading(unit), time, [], items);
  };

  if (mode === "unit") {
    return { nodes: units.map((u) => unitNode(u, u.id, [], null)), meta };
  }
  const used = new Set();
  const nodes = axes.map((axis) => {
    const children = axis.unit_nos
      .map((no) => units.find((u) => u.no === no))
      .filter(Boolean)
      .map((unit) => {
        used.add(unit.id);
        return unitNode(unit, `${axis.id}/${unit.id}`, [axis.id], axis);
      });
    const time = `${axis.ranges.map((r) => formatSpan(r)).join("、")}（${formatDuration(sumLengths(axis.ranges))}）`;
    return make(axis, axis.id, [], nodeHeading(axis), time, [], children);
  });
  // 沒有歸入任何主軸的單元放在最上層（不做虛構的群組節點，避免寫進勾選表）
  for (const unit of units.filter((u) => !used.has(u.id))) nodes.push(unitNode(unit, unit.id, [], null));
  return { nodes, meta };
}

// ---- 表單草稿與驗證 ---------------------------------------------------------

function makeDraft(node) {
  return {
    title: node.title,
    desc: node.desc ?? "",
    core: node.core ?? "",
    note: node.student_note ?? "",
    units: (node.unit_nos ?? []).join("、"),
    rows: nodeRanges(node).map((r) => ({ start: inputTime(r.start_ms), end: inputTime(r.end_ms), src: r })),
  };
}

/** 回傳 {patch, errors, rowErrors, valid}。patch 只含有改變的欄位。 */
function validateDraft(node, draft, project) {
  const kind = nodeKind(node.id);
  const duration = project.media?.duration_ms ?? null;
  const errors = {};
  const patch = {};

  const title = draft.title.trim();
  if (!title) errors.title = "標題不能空白";
  else if (title !== node.title) patch.title = title;

  if (kind === "item") {
    if (draft.desc !== node.desc) patch.desc = draft.desc;
    const note = draft.note.trim() || null;
    if (note !== (node.student_note ?? null)) patch.student_note = note;
  }
  if (kind === "unit") {
    const core = draft.core.trim() || null;
    if (core !== (node.core ?? null)) patch.core = core;
  }
  if (kind === "axis") {
    const parts = draft.units.normalize("NFKC").split(/[、,;\s]+/).filter(Boolean);
    const numbers = parts.map(Number);
    const known = new Set(project.outline.units.map((u) => u.no));
    const unknown = parts.filter((p, i) => !known.has(numbers[i]));
    if (unknown.length) errors.units = `找不到單元：${unknown.join("、")}`;
    else if (numbers.join() !== node.unit_nos.join()) patch.unit_nos = numbers;
  }

  const ranges = [];
  const rowErrors = draft.rows.map((row) => {
    const start = parseTime(row.start);
    const end = parseTime(row.end);
    const bad = { start: false, end: false, message: "" };
    const messages = [];
    if (start === null) {
      bad.start = true;
      messages.push(row.start.trim() ? "起點格式錯誤" : "請輸入起點");
    }
    if (end === null) {
      bad.end = true;
      messages.push(row.end.trim() ? "終點格式錯誤" : "請輸入終點");
    }
    if (messages.length) {
      bad.message = `${messages.join("、")}（例如 00:02:20 或 02:20.500）`;
    } else if (end <= start) {
      bad.end = true;
      bad.message = "終點必須晚於起點";
    } else if (duration !== null && end > duration) {
      bad.start = start >= duration;
      bad.end = true;
      bad.message = `超出影片長度 ${inputTime(duration)}`;
    } else {
      const same = row.src && row.src.start_ms === start && row.src.end_ms === end;
      ranges.push(same ? row.src : { start_ms: start, end_ms: end, raw: null });
    }
    return bad;
  });
  const rowsValid = rowErrors.every((e) => !e.message);
  const before = nodeRanges(node);
  const changed =
    draft.rows.length !== before.length ||
    ranges.length !== before.length ||
    ranges.some((r, i) => r.start_ms !== before[i].start_ms || r.end_ms !== before[i].end_ms);
  if (changed) {
    if (kind === "unit") patch.range = ranges[0] ?? null;
    else patch.ranges = ranges;
  }
  const valid = rowsValid && !Object.keys(errors).length;
  const dirty = !rowsValid || Object.keys(errors).length > 0 || Object.keys(patch).length > 0;
  return { patch, errors, rowErrors, valid, dirty };
}

// ---- view -----------------------------------------------------------------

export function mount(el, ctx) {
  const { store, api } = ctx;
  const root = h("div", { class: "v-outline-root" });
  el.append(root);

  let tree = null;
  let meta = new Map();
  let index = null;
  let estimates = store.getState().estimates;
  let estimateSeq = 0;
  let estimateTimer = null;
  let expandedFor = null; // 上次因篩選而展開時的篩選條件
  let saving = false;
  let observer = null;
  const dom = {};

  const project = () => store.getState().project;

  // ---- 骨架 ---------------------------------------------------------------

  function buildSkeleton() {
    observer?.disconnect();
    tree = createCheckboxTree({
      columns: PRODUCTS.map((p) => ({ key: p, label: p === "highlights" ? "精華候選" : PRODUCT_LABELS[p] })),
      nodes: [],
      onToggle: async ({ column, changes }) => {
        await store.setNodesIncluded(column, changes);
        if (!ctx.signal.aborted) renderTree(); // 失敗時復原畫面
      },
      onSelect: ({ id, key }) => selectNode(id, key, { fromTree: true }),
    });
    // 元件自己重畫（展開、收合、勾選）之後要記住展開狀態、重新套用篩選
    observer = new MutationObserver(afterTreeRender);
    observer.observe(tree.el, { childList: true });

    const radio = (value, text) =>
      h(
        "label",
        null,
        h("input", {
          type: "radio",
          name: "v-outline-view",
          value,
          checked: viewMode === value,
          onchange: () => setViewMode(value),
        }),
        ` ${text}`,
      );
    const filterBox = ([key, text]) =>
      h(
        "label",
        null,
        h("input", {
          type: "checkbox",
          dataset: { filter: key },
          checked: activeFilters.has(key),
          onchange: (e) => {
            if (e.target.checked) activeFilters.add(key);
            else activeFilters.delete(key);
            expandedFor = null;
            afterTreeRender();
          },
        }),
        ` ${text}`,
      );

    dom.course = h("span", { class: "v-outline-course muted" });
    dom.notice = h("div", { class: "v-outline-notice", hidden: true });
    dom.filterEmpty = h("p", { class: "v-outline-filter-empty muted", hidden: true }, "沒有符合篩選條件的節點");
    dom.gaps = h("div", { class: "v-outline-gaps" });
    dom.detail = h("div", { class: "v-outline-detail" });
    dom.llm = h("div", { class: "v-outline-llm" });
    dom.estimates = h("div", { class: "v-outline-estimates", "aria-live": "polite" });

    clear(root).append(
      h(
        "div",
        { class: "v-outline-toolbar" },
        h("span", { class: "v-outline-group", role: "radiogroup", "aria-label": "檢視" },
          h("strong", null, "檢視"),
          radio("unit", "單元→細項"),
          radio("axis", "主軸→單元→細項"),
        ),
        h("span", { class: "v-outline-group" }, h("strong", null, "篩選"), FILTERS.map(filterBox)),
        h("span", { class: "v-outline-group" },
          h("button", { type: "button", class: "btn btn-small", onclick: () => tree.expandAll(true) }, "全部展開"),
          h("button", { type: "button", class: "btn btn-small", onclick: () => tree.expandAll(false) }, "全部收合"),
        ),
        dom.course,
      ),
      dom.notice,
      h(
        "div",
        { class: "v-outline-main" },
        h(
          "div",
          { class: "v-outline-left" },
          h("div", { class: "v-outline-treebox" }, tree.el, dom.filterEmpty),
          dom.gaps,
        ),
        h("div", { class: "v-outline-right" }, dom.detail, dom.llm),
      ),
      dom.estimates,
    );
  }

  function afterTreeRender() {
    if (!tree) return;
    const rows = [...tree.el.querySelectorAll(".c-tree-row")];
    for (const row of rows) {
      const expanded = row.getAttribute("aria-expanded");
      if (expanded !== null) expandedMemo.set(row.dataset.key, expanded === "true");
    }
    // 篩選：保留符合的節點與它的祖先
    const keep = new Set();
    if (activeFilters.size) {
      for (const [key, m] of meta) {
        if ([...activeFilters].some((f) => m.keys.has(f))) {
          keep.add(key);
          m.ancestors.forEach((a) => keep.add(a));
        }
      }
      const signature = `${viewMode}:${[...activeFilters].sort().join()}`;
      if (expandedFor !== signature) {
        expandedFor = signature;
        const open = new Set([...meta].filter(([k]) => keep.has(k)).flatMap(([, m]) => m.ancestors));
        open.forEach((key) => tree.setExpanded(key, true));
        return; // setExpanded 會重畫，下一輪再套用
      }
    }
    for (const row of rows) row.hidden = activeFilters.size > 0 && !keep.has(row.dataset.key);
    dom.filterEmpty.hidden = !(activeFilters.size && !keep.size);
  }

  function rememberView(mode) {
    viewMode = mode;
    store.updateUi((ui) => {
      ui.outline_view = mode;
    });
  }

  function setViewMode(mode) {
    rememberView(mode);
    selectedKey = null;
    expandedFor = null;
    renderTree();
    revealSelected();
  }

  // ---- 樹 -----------------------------------------------------------------

  function renderTree() {
    const p = project();
    index = buildIndex(p);
    const built = buildTree(p, index, viewMode);
    meta = built.meta;
    // 第一次進入這個檢視時展開第一個節點
    const first = built.nodes[0];
    if (first && !expandedMemo.has(first.key)) {
      expandedMemo.set(first.key, true);
      first.expanded = true;
    }
    tree.setNodes(built.nodes);
    tree.setSelected(selectedKey);
  }

  function keyFor(id) {
    if (selectedKey && meta.get(selectedKey)?.id === id) return selectedKey;
    for (const [key, m] of meta) if (m.id === id) return key;
    return null;
  }

  /** 展開到目前選取的節點並捲到看得到的地方。 */
  function revealSelected() {
    const key = selectedId ? keyFor(selectedId) : null;
    selectedKey = key;
    if (!key) return tree.setSelected(null);
    meta.get(key).ancestors.forEach((a) => tree.setExpanded(a, true));
    tree.setSelected(key);
    [...tree.el.querySelectorAll(".c-tree-row")]
      .find((r) => r.dataset.key === key)
      ?.scrollIntoView({ block: "nearest" });
    return undefined;
  }

  function selectNode(id, key = null, { fromTree = false } = {}) {
    selectedId = id;
    selectedKey = key;
    if (fromTree) {
      tree.setSelected(key);
    } else revealSelected();
    const segs = index.segsOfNode.get(id);
    store.select(segs?.length ? segs.map((s) => s.id) : [id], { source: "outline" });
    renderDetail();
    dom.detail.parentElement.scrollTop = 0;
  }

  // ---- 節點詳情 -------------------------------------------------------------

  /** 重畫詳情時保留輸入焦點與游標位置。 */
  function renderDetail() {
    const active = dom.detail.contains(document.activeElement) ? document.activeElement : null;
    const focus = active?.dataset.focus;
    const caret = active && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
    const openDetails = [...dom.detail.querySelectorAll("details[open]")].map((d) => d.dataset.name);

    clear(dom.detail);
    const gap = selectedId && kindOfId(selectedId) === "gap" ? store.find(selectedId) : null;
    const node = selectedId && kindOfId(selectedId) === "node" ? store.find(selectedId) : null;
    if (gap) renderGapDetail(gap);
    else if (node) renderNodeDetail(node);
    else dom.detail.append(emptyState("尚未選取節點", "點左側的節點名稱或下方的空檔，在這裡檢視與修改。"));

    for (const d of dom.detail.querySelectorAll("details")) d.open = openDetails.includes(d.dataset.name);
    if (focus) {
      const target = [...dom.detail.querySelectorAll("[data-focus]")].find((x) => x.dataset.focus === focus);
      if (target) {
        target.focus();
        if (caret && caret[0] !== null) target.setSelectionRange?.(...caret);
      }
    }
  }

  function renderNodeDetail(node) {
    const p = project();
    const kind = nodeKind(node.id);
    const segs = index.segsOfNode.get(node.id) ?? [];
    const badges = ownBadges(node, index);
    const includedBadge = (product, label, title = null) => {
      const on = isIncluded(p, product, node.id);
      return h(
        "span",
        { class: `badge${on ? " badge-ok" : " v-outline-off"}`, dataset: { product }, title },
        `${label} ${on ? "✓" : "✗"}`,
      );
    };

    dom.detail.append(
      h("h2", { class: "v-outline-detail-title" }, `${node.id}　${node.title}`),
      h("div", { class: "row" }, badges.map((b) => badge(b.text, b.type))),
      h(
        "div",
        { class: "row v-outline-included" },
        h("span", { class: "muted" }, "納入成品"),
        PRODUCTS.filter((product) => product !== "highlights").map((product) =>
          includedBadge(product, PRODUCT_LABELS[product])),
      ),
      h(
        "div",
        { class: "row" },
        includedBadge(
          "highlights",
          "精華候選範圍",
          "只決定自動挑選與 LLM 分析的範圍。要放進成品的片段在『精華』分頁勾選。",
        ),
      ),
      editForm(node),
    );

    if (node.raw) {
      dom.detail.append(
        section(
          "原文（大綱文件）",
          h("p", { class: "v-outline-raw" }, node.raw),
        ),
      );
    }
    const notes = reviewNotes(node);
    if (notes.length) dom.detail.append(section("原稿複查", notes.map((n) => h("p", null, n.text))));

    if (kind !== "axis") {
      const condensed = condensedSummary(segs);
      dom.detail.append(
        section(
          `段落與比對（${segs.length}）`,
          condensed ? h("p", { class: "muted" }, condensed) : null,
          segs.length ? segs.map(segmentCard) : h("p", { class: "muted" }, "沒有對應的段落"),
        ),
      );
    } else {
      dom.detail.append(
        section(
          "主軸時段",
          node.ranges.map((r) =>
            h(
              "div",
              { class: "row" },
              h("span", { class: "mono" }, formatSpan(r)),
              h("span", { class: "muted" }, formatDuration(spanLength(r))),
              playButton(r, []),
            ),
          ),
          h("p", { class: "muted" }, `對應段落 ${segs.length} 段；比對結果請點單元或細項查看。`),
        ),
      );
    }

    const targets = new Set([node.id, ...segs.map((s) => s.id)]);
    const suggestions = p.suggestions.filter((s) => targets.has(s.target_id));
    if (suggestions.length && kind !== "axis") {
      dom.detail.append(section("LLM 建議", suggestions.map((s) => suggestionCard(s))));
    }
  }

  const section = (title, ...children) =>
    h("section", { class: "v-outline-section" }, h("h3", null, title), ...children);

  function reviewNotes(node) {
    const all = project().outline.review_notes;
    const kind = nodeKind(node.id);
    if (kind === "axis") return [];
    const unitNo = kind === "unit" ? node.no : Number(node.id.slice(1, node.id.indexOf("-")));
    return all.filter(
      (n) => n.unit_no === unitNo && (kind === "unit" || n.item_no === node.no),
    );
  }

  /** 精簡版會從這個節點的段落刪掉多少。 */
  function condensedSummary(segs) {
    const p = project();
    if (!segs.length) return "";
    const spans = segs
      .filter((s) => isSegmentIncluded(p, "condensed", s))
      .map(effectiveSpan);
    if (!spans.length) return "精簡版：整個節點未納入";
    const cuts = (p.cutlist.removals ?? []).filter(
      (r) => removalApplies(r, p.settings) && spans.some((s) => overlapMs(s, r.span) > 0),
    );
    const cutMs = cuts.reduce((t, r) => t + spans.reduce((u, s) => u + overlapMs(s, r.span), 0), 0);
    return `精簡版：保留 ${formatDuration(sumLengths(spans) - cutMs)}（會刪除 ${cuts.length} 處，共 ${formatDuration(cutMs)}）`;
  }

  function editForm(node) {
    const kind = nodeKind(node.id);
    const draft = drafts.get(node.id) ?? makeDraft(node);
    const fieldErrors = {};
    const rowViews = [];

    const status = h("span", { class: "v-outline-form-status muted" });
    const apply = h("button", { type: "submit", class: "btn btn-primary", dataset: { focus: "apply" } }, "套用修改");
    const reset = h(
      "button",
      {
        type: "button",
        class: "btn",
        dataset: { focus: "reset" },
        onclick: () => {
          drafts.delete(node.id);
          renderDetail();
        },
      },
      "還原",
    );

    function check() {
      const result = validateDraft(node, draft, project());
      for (const [name, parts] of Object.entries(fieldErrors)) {
        const message = result.errors[name] ?? "";
        parts.input.classList.toggle("is-invalid", Boolean(message));
        parts.error.textContent = message;
      }
      result.rowErrors.forEach((bad, i) => {
        const view = rowViews[i];
        view.start.classList.toggle("is-invalid", bad.start);
        view.end.classList.toggle("is-invalid", bad.end);
        view.error.textContent = bad.message;
        const from = parseTime(draft.rows[i].start);
        const to = parseTime(draft.rows[i].end);
        view.length.textContent = bad.message ? "" : formatDuration(to - from);
      });
      apply.disabled = saving || !result.valid || !result.dirty;
      reset.disabled = !result.dirty;
      status.textContent = !result.dirty ? "" : result.valid ? "尚未套用" : "請修正紅框欄位";
      return result;
    }

    const changed = () => {
      drafts.set(node.id, draft);
      if (!check().dirty) drafts.delete(node.id);
    };

    const input = (focus, value, oninput, props = {}) =>
      h("input", {
        class: "input",
        type: "text",
        value,
        autocomplete: "off",
        spellcheck: "false",
        dataset: { focus },
        oninput: (e) => {
          oninput(e.target.value);
          changed();
        },
        ...props,
      });

    const field = (name, text, key, { multiline = false } = {}) => {
      const control = multiline
        ? h("textarea", {
            class: "input",
            rows: 2,
            value: draft[key],
            dataset: { focus: name },
            oninput: (e) => {
              draft[key] = e.target.value;
              changed();
            },
          })
        : input(name, draft[key], (v) => (draft[key] = v), { name });
      const error = h("span", { class: "v-outline-error" });
      fieldErrors[name] = { input: control, error };
      return h("label", { class: "v-outline-field" }, h("span", null, text), control, error);
    };

    const rows = draft.rows.map((row, i) => {
      const view = {
        start: input(`start${i}`, row.start, (v) => (row.start = v), {
          class: "input mono v-outline-time",
          "aria-label": `第 ${i + 1} 段起點`,
        }),
        end: input(`end${i}`, row.end, (v) => (row.end = v), {
          class: "input mono v-outline-time",
          "aria-label": `第 ${i + 1} 段終點`,
        }),
        length: h("span", { class: "muted v-outline-row-length" }),
        error: h("div", { class: "v-outline-error", role: "alert" }),
      };
      rowViews.push(view);
      return h(
        "div",
        { class: "v-outline-timerow" },
        h(
          "div",
          { class: "row" },
          view.start,
          h("span", null, "–"),
          view.end,
          view.length,
          h(
            "button",
            {
              type: "button",
              class: "btn btn-small btn-danger",
              dataset: { focus: `del${i}` },
              "aria-label": `刪除第 ${i + 1} 段`,
              onclick: () => {
                draft.rows.splice(i, 1);
                changed();
                renderDetail();
              },
            },
            "刪",
          ),
        ),
        view.error,
      );
    });

    const addRow = (start = "", end = "") => {
      draft.rows.push({ start, end, src: null });
      drafts.set(node.id, draft);
      renderDetail();
      dom.detail.querySelector(`[data-focus="start${draft.rows.length - 1}"]`)?.focus();
    };
    const suggested = reviewNotes(node).flatMap((n) => n.ranges);
    const canAdd = kind !== "unit" || !draft.rows.length;

    const form = h(
      "form",
      {
        class: "v-outline-form",
        novalidate: true,
        onsubmit: async (e) => {
          e.preventDefault();
          const result = validateDraft(node, draft, project());
          if (!result.valid || !result.dirty || saving) return;
          saving = true;
          apply.disabled = true;
          const response = await store.patchOutlineNode(node.id, result.patch);
          saving = false;
          if (response) {
            drafts.delete(node.id);
            toast(`已更新 ${node.id}`, { type: "success" });
          }
          if (!ctx.signal.aborted) renderDetail();
        },
      },
      field("title", "標題", "title"),
      kind === "item" ? field("desc", "說明", "desc", { multiline: true }) : null,
      kind === "item" ? field("note", "學生版編註", "note", { multiline: true }) : null,
      kind === "unit" ? field("core", "單元核心", "core", { multiline: true }) : null,
      kind === "axis" ? field("units", "對應單元（編號）", "units") : null,
      h("div", { class: "v-outline-times" },
        h("strong", null, "時間"),
        rows,
        draft.rows.length ? null : h("p", { class: "muted" }, "沒有時間段"),
        h("div", { class: "row" },
          canAdd
            ? h("button", { type: "button", class: "btn btn-small", dataset: { focus: "add" }, onclick: () => addRow() },
                "+ 新增時間段")
            : null,
          canAdd && !draft.rows.length && suggested.length
            ? h("button", {
                type: "button",
                class: "btn btn-small",
                onclick: () => addRow(inputTime(suggested[0].start_ms), inputTime(suggested[0].end_ms)),
              }, `帶入原稿複查時間 ${formatSpan(suggested[0])}`)
            : null,
        ),
      ),
      h("div", { class: "row" }, apply, reset, status),
    );
    check();
    return form;
  }

  function cueExcerpt(span, { max = 3 } = {}) {
    const inside = store.getState().cues.filter((c) => c.start_ms < span.end_ms && c.end_ms > span.start_ms);
    if (!inside.length) return h("p", { class: "muted" }, "這個範圍沒有字幕");
    return h(
      "details",
      { class: "v-outline-excerpt", dataset: { name: `cue${span.start_ms}-${span.end_ms}` } },
      h("summary", null, `「${inside[0].text.replace(/\n/g, " ")}」（共 ${inside.length} 句）`),
      h("ol", null, inside.slice(0, max * 20).map((c) =>
        h("li", null, h("span", { class: "mono muted" }, formatTime(c.start_ms, { digits: 0 })), " ", c.text))),
    );
  }

  const playButton = (span, segIds) =>
    h(
      "button",
      {
        type: "button",
        class: "btn btn-small",
        onclick: () => {
          if (segIds.length) store.select(segIds, { source: "outline" });
          ctx.navigate("timeline", { play: { start_ms: span.start_ms, end_ms: span.end_ms } });
        },
      },
      "播放此段",
    );

  function segmentCard(seg) {
    const span = effectiveSpan(seg);
    const [verdictText, verdictType] = VERDICT[seg.match.verdict];
    const needsConfirm =
      seg.match.verdict !== "match" ||
      seg.flags.includes("PENDING_REVIEW") ||
      seg.flags.includes("MISMATCH_SUSPECT");
    return h(
      "div",
      { class: "v-outline-card", dataset: { segment: seg.id } },
      h(
        "div",
        { class: "row" },
        h("strong", null, seg.id),
        h("span", { class: "mono" }, formatSpan(span, { digits: 1 })),
        h("span", { class: "muted" }, formatDuration(spanLength(span))),
        seg.user ? badge("手動調整", "info") : null,
        badge(`比對：${verdictText}`, verdictType),
      ),
      h(
        "div",
        { class: "muted" },
        `大綱 ${formatSpan(seg.outline)}　分數 ${seg.match.score?.toFixed(2) ?? "—"}　${METHOD[seg.match.method]}`,
        seg.match.evidence ? `　${seg.match.evidence}` : "",
      ),
      seg.overlap.map((o) =>
        h(
          "div",
          { class: "muted" },
          `與 ${o.with} 重疊 ${formatSpan(o.original, { digits: 1 })}，判給${o.assigned === "self" ? "本段" : "另一段"}`,
        ),
      ),
      seg.note ? h("div", null, `備註：${seg.note}`) : null,
      cueExcerpt(span),
      h(
        "div",
        { class: "row" },
        playButton(span, [seg.id]),
        needsConfirm
          ? h(
              "button",
              {
                type: "button",
                class: "btn btn-small",
                dataset: { focus: `confirm-${seg.id}` },
                onclick: async (e) => {
                  e.target.disabled = true;
                  await store.patchSegment(seg.id, { verdict: "match" });
                },
              },
              "標記已確認",
            )
          : null,
      ),
    );
  }

  // ---- 空檔與大綱問題 ---------------------------------------------------------

  function segmentName(segId) {
    const seg = index.segById.get(segId);
    if (!seg) return "（無）";
    const node = store.find(seg.item_id ?? seg.unit_id);
    return `${seg.item_id ?? seg.unit_id} ${node?.title ?? ""}`;
  }

  function gapSelect(gap) {
    return h(
      "select",
      {
        class: "v-outline-gap-decision",
        dataset: { gap: gap.id, focus: `gap-${gap.id}` },
        "aria-label": `空檔 ${gap.id} 的處理方式`,
        onchange: async (e) => {
          e.target.disabled = true;
          const response = await store.patchGap(gap.id, { decision: e.target.value });
          if (!response && !ctx.signal.aborted) {
            renderGaps();
            renderDetail();
          }
        },
      },
      GAP_DECISIONS.map(([value, text]) =>
        h(
          "option",
          {
            value,
            selected: gap.decision === value,
            disabled: (value === "merge_prev" && !gap.prev_seg) || (value === "merge_next" && !gap.next_seg),
          },
          text,
        ),
      ),
    );
  }

  function renderGaps() {
    const p = project();
    const gaps = p.cutlist?.gaps ?? [];
    const problems = p.outline.outline_issues;
    const focus = dom.gaps.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
    const pending = gaps.filter((g) => g.decision === "pending").length;
    append(clear(dom.gaps), [
      h("h3", null, `空檔（大綱沒涵蓋、含字幕）${gaps.length} 個`, pending ? `，${pending} 個未決定` : ""),
      gaps.length
        ? gaps.map((g) =>
            h(
              "div",
              { class: `v-outline-gaprow${selectedId === g.id ? " is-selected" : ""}`, dataset: { gap: g.id } },
              h(
                "button",
                { type: "button", class: "v-outline-link", dataset: { focus: `open-${g.id}` },
                  onclick: () => selectGap(g.id) },
                `◇ ${g.id} ${formatSpan(g.span)}（含 ${g.cue_ids.length} 句字幕）`,
              ),
              h("span", { class: "muted v-outline-gaptext" }, g.text.replace(/\n/g, " ")),
              gapSelect(g),
            ),
          )
        : h("p", { class: "muted" }, "沒有含字幕的空檔"),
      h("h3", null, `大綱本身的重疊／空檔 ${problems.length} 處`),
      h(
        "ul",
        null,
        problems.map((issue) =>
          h(
            "li",
            { dataset: { issue: issue.id } },
            badge(
              issue.kind === "overlap" ? "重疊" : issue.kind === "gap" ? "空檔" : "主軸時間",
              "warn",
            ),
            ` ${issue.message} `,
            issue.refs
              .filter((id) => store.find(id))
              .map((id) =>
                h("button", { type: "button", class: "v-outline-link", onclick: () => jumpTo(id) }, id),
              ),
          ),
        ),
      ),
    ]);
    if (focus) [...dom.gaps.querySelectorAll("[data-focus]")].find((x) => x.dataset.focus === focus)?.focus();
  }

  function selectGap(id) {
    selectedId = id;
    selectedKey = null;
    tree.setSelected(null);
    store.select([id], { source: "outline" });
    renderGaps();
    renderDetail();
    dom.detail.parentElement.scrollTop = 0;
  }

  function jumpTo(id) {
    if (nodeKind(id) === "axis" && viewMode !== "axis") switchView("axis");
    selectNode(id);
  }

  function switchView(mode) {
    rememberView(mode);
    for (const input of root.querySelectorAll('input[name="v-outline-view"]')) {
      input.checked = input.value === mode;
    }
    expandedFor = null;
    renderTree();
  }

  function renderGapDetail(gap) {
    dom.detail.append(
      h("h2", null, `空檔 ${gap.id}`),
      h("div", { class: "row" },
        h("span", { class: "mono" }, formatSpan(gap.span, { digits: 1 })),
        h("span", { class: "muted" }, formatDuration(spanLength(gap.span))),
        playButton(gap.span, []),
      ),
      h("p", null, `前一段：${segmentName(gap.prev_seg)}`),
      h("p", null, `後一段：${segmentName(gap.next_seg)}`),
      h("label", { class: "row" }, "處理方式", gapSelect(gap)),
      section("字幕內容", h("p", { class: "v-outline-raw" }, gap.text)),
    );
  }

  // ---- LLM 建議與匯入結果 ------------------------------------------------------

  function targetLabel(s) {
    const seg = index.segById.get(s.target_id);
    if (seg) return `${segmentName(seg.id)}（${seg.id}）`;
    const node = kindOfId(s.target_id) === "node" ? store.find(s.target_id) : null;
    return node ? `${node.id} ${node.title}` : s.target_id;
  }

  function suggestionCard(s, { showTarget = false } = {}) {
    const seg = index.segById.get(s.target_id);
    const locked = s.task === "match" && Boolean(seg?.locked || seg?.match?.method === "user");
    const payload = s.payload;
    const verdict = VERDICT[payload.verdict]?.[0];
    const best = payload.best_span ?? payload.span;
    const act = (fn) => async (e) => {
      e.target.closest(".v-outline-card").querySelectorAll("button").forEach((b) => (b.disabled = true));
      await fn(s.id);
      if (!ctx.signal.aborted) renderAll();
    };
    return h(
      "div",
      { class: "v-outline-card v-outline-suggestion", dataset: { suggestion: s.id } },
      h("div", { class: "row" },
        h("strong", null, s.id),
        badge(SUGGESTION_TASK[s.task] ?? s.task, "info"),
        verdict ? badge(verdict, VERDICT[payload.verdict][1]) : null,
        h("span", { class: "muted" }, `信心 ${Math.round(s.confidence * 100)}%`),
        s.status !== "open" ? badge(SUGGESTION_STATUS[s.status], s.status === "accepted" ? "ok" : "") : null,
      ),
      showTarget
        ? h("button", {
            type: "button",
            class: "v-outline-link",
            onclick: () => {
              const id = seg ? (seg.item_id ?? seg.unit_id) : s.target_id;
              if (kindOfId(id) === "node") jumpTo(id);
            },
          }, targetLabel(s))
        : null,
      payload.reason ? h("div", null, payload.reason) : null,
      best ? h("div", { class: "muted" }, `建議時間 ${formatSpan(best)}`) : null,
      s.status === "open"
        ? h("div", { class: "row" },
            h("button", {
              type: "button",
              class: "btn btn-small btn-primary",
              disabled: locked,
              title: locked ? "段落已手動鎖定或由你標記過，無法套用建議" : null,
              onclick: act(store.acceptSuggestion),
            }, "接受"),
            h("button", { type: "button", class: "btn btn-small", onclick: act(store.rejectSuggestion) }, "拒絕"),
            locked ? h("span", { class: "muted" }, "段落已手動鎖定或由你標記過，只能拒絕") : null,
          )
        : null,
    );
  }

  function reportList(items) {
    return h(
      "ul",
      null,
      items.map((r) =>
        h("li", null, [r.id, r.field].filter(Boolean).join("．"), r.id || r.field ? "：" : "", r.reason),
      ),
    );
  }

  /** 把匯入結果（ImportReport）的摘要存進專案，重新整理後還看得到。via 是產生結果的方式。 */
  function saveReport(report, via = null) {
    const part = (items = []) => ({ count: items.length, items: items.slice(0, REPORT_LIMIT) });
    store.updateUi((ui) => {
      ui.llm_report = {
        at: new Date().toISOString(),
        task: report.task,
        via,
        total: report.total,
        accepted: report.accepted.length,
        skipped_locked: report.skipped_locked.length,
        rejected: part(report.rejected),
        undetermined: part(report.undetermined),
      };
    });
  }

  function reportView(report) {
    const more = (part) =>
      part.count > part.items.length ? h("p", { class: "muted" }, `只列出前 ${part.items.length} 筆`) : null;
    const { rejected, undetermined } = report;
    return h(
      "div",
      { class: "v-outline-report" },
      h(
        "p",
        null,
        h("strong", null, `上次的${LLM_TASK[report.task] ?? report.task}結果`),
        h("span", { class: "muted" }, `（${[formatDateTime(report.at), report.via].filter(Boolean).join("，")}）`),
        `：共 ${report.total} 筆，新增建議 ${report.accepted} 筆`,
        report.skipped_locked ? `，已鎖定略過 ${report.skipped_locked} 筆` : "",
      ),
      h(
        "div",
        { class: "v-outline-report-errors" },
        h("h4", null, `資料錯誤（${rejected.count}）`),
        more(rejected),
        rejected.count ? reportList(rejected.items) : h("p", { class: "muted" }, "沒有資料錯誤"),
      ),
      h(
        "div",
        { class: "v-outline-report-undetermined" },
        h("h4", null, `未判斷（${undetermined.count}）`),
        h("p", { class: "muted" }, "模型沒有給出結論（拒答、截斷、格式不符或連線失敗），不是資料錯誤，需要自己確認。"),
        more(undetermined),
        undetermined.count ? reportList(undetermined.items) : h("p", { class: "muted" }, "沒有未判斷的項目"),
      ),
    );
  }

  function renderLlm() {
    const p = project();
    const open = p.suggestions.filter((s) => s.status === "open" && s.task !== "typo");
    const typos = p.suggestions.filter((s) => s.status === "open" && s.task === "typo").length;
    const unknown = p.cutlist?.segments.filter((s) => s.match.verdict === "unknown") ?? [];
    const file = h("input", {
      type: "file",
      accept: ".json,application/json",
      class: "v-outline-file",
      "aria-label": "匯入 LLM 結果檔",
      onchange: async (e) => {
        const [picked] = e.target.files;
        if (!picked) return;
        try {
          await store.flush();
          saveReport(await api.llmImport(await picked.text()), "匯入檔");
          await store.reload(); // 重新載入後整頁重畫
        } catch (error) {
          toastError(error, "匯入失敗");
        }
        if (!ctx.signal.aborted) renderLlm();
      },
    });
    const taskSelect = h("select", {
      class: "v-outline-llm-task",
      "aria-label": "LLM 分析項目",
      onchange: (e) => (llmTask = e.target.value),
    }, Object.entries(LLM_TASK).map(([value, text]) => h("option", { value }, text)));
    taskSelect.value = llmTask;
    const report = p.ui?.llm_report;
    // 重畫會換掉整個區塊，記住焦點在哪個控制項
    const focused = dom.llm.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
    clear(dom.llm).append(
      section(
        `LLM 建議（待處理 ${open.length}）`,
        open.length
          ? open.map((s) => suggestionCard(s, { showTarget: true }))
          : h("p", { class: "muted" }, "沒有待處理的建議"),
        typos ? h("p", { class: "muted" }, `另有 ${typos} 則錯字建議，請到「字幕」分頁處理。`) : null,
      ),
      section(
        "用 LLM 分析",
        unknown.length
          ? h("p", null, `未判斷的段落 ${unknown.length} 段：`, unknown.map((s) =>
              h("button", { type: "button", class: "v-outline-link",
                onclick: () => jumpTo(s.item_id ?? s.unit_id) }, s.item_id ?? s.unit_id)))
          : h("p", { class: "muted" }, "所有段落都有比對結果"),
        h("div", { class: "row" },
          h("label", null, "項目 ", taskSelect),
          h("button", {
            type: "button",
            class: "btn btn-small v-outline-llm-export",
            title: "匯出提示檔，貼到 Claude 使用後再把結果匯入",
            onclick: async () => {
              try {
                const { paths } = await api.llmExport(llmTask);
                toast(`已匯出：${paths.join("、")}`, { type: "success", timeoutMs: 10000 });
              } catch (error) {
                toastError(error, "匯出失敗");
              }
            },
          }, "匯出提示檔"),
          h("button", { type: "button", class: "btn btn-small", onclick: () => file.click() }, "匯入結果 JSON…"),
          file,
        ),
        cliPanel.render(),
        directLlm(),
        llmStatus(),
        report?.rejected?.items ? reportView(report) : null,
      ),
    );
    if (focused) {
      const el = dom.llm.querySelector(`[data-focus="${focused}"]`);
      el?.focus();
      if (el?.type === "text") el.setSelectionRange(el.value.length, el.value.length);
    }
  }

  // ---- 分析工作（Claude API 與訂閱版 CLI 共用進度列） --------------------------

  const cliPanel = createCliPanel({
    ctx,
    getTask: () => [llmTask, LLM_TASK[llmTask]],
    rerender: () => {
      if (tree) renderLlm();
    },
    onStarted: (job, via) => jobVia.set(job.id, via),
  });

  /** 進行中顯示進度與取消；最後一次失敗或取消時說明。 */
  function llmStatus() {
    const job = store.activeJob("llm");
    if (job) {
      llmProgress ??= createProgress({
        label: "AI 分析",
        onCancel: () => store.cancelJob(store.activeJob("llm")?.id).catch((error) => toastError(error, "取消失敗")),
      });
      llmProgress.update(job);
      return llmProgress.el;
    }
    llmProgress = null;
    const last = Object.values(store.getState().jobs).filter((j) => j.kind === "llm").pop();
    if (last?.status === "failed") return h("p", { class: "v-outline-error v-outline-llm-failed" }, `AI 分析失敗：${last.error ?? "未知錯誤"}`);
    if (last?.status === "cancelled") return h("p", { class: "muted v-outline-llm-cancelled" }, "AI 分析已取消，沒有新增任何建議。");
    return null;
  }

  // ---- 直接呼叫 Claude API（選用，預設關閉） ----------------------------------

  let env = null;
  let llmProgress = null; // 進行中的工作的進度列（重畫時沿用）

  /** 只有開啟這個功能時才查環境（套件與金鑰）。 */
  async function loadEnv() {
    env = {};
    env = await api.env().catch((error) => (console.warn("讀取環境資訊失敗", error), {}));
    if (!ctx.signal.aborted && tree) renderLlm();
  }

  function directLlm() {
    const enabled = project().settings.llm.api_enabled;
    if (enabled && !env) loadEnv();
    const job = store.activeJob("llm");
    const missing =
      env?.llm_sdk_installed === false
        ? "沒有安裝 Claude API 套件（pip install 'smartcut[llm]'），安裝後重新啟動 smartcut。"
        : env?.llm_key_present === false
          ? "找不到金鑰。請設定環境變數 ANTHROPIC_API_KEY 後重新啟動 smartcut。"
          : "";
    return h(
      "div",
      { class: "v-outline-direct" },
      h("label", null,
        h("input", {
          type: "checkbox",
          class: "v-outline-api-enabled",
          checked: enabled,
          disabled: Boolean(job),
          onchange: (e) => {
            const { checked } = e.target;
            store.updateSettings((draft) => {
              draft.llm.api_enabled = checked;
            });
          },
        }),
        " 允許直接呼叫 Claude API（選用，會把大綱與逐字稿文字傳到 Anthropic，並依用量計費）",
      ),
      enabled && missing ? h("p", { class: "v-outline-error" }, missing) : null,
      enabled
        ? h("button", {
            type: "button",
            class: "btn btn-small v-outline-api-run",
            disabled: Boolean(job) || Boolean(missing),
            onclick: runLlm,
          }, "直接呼叫 Claude API 分析…")
        : null,
    );
  }

  /** 先顯示要送出的字元數，使用者同意後才送。 */
  async function runLlm() {
    const task = llmTask;
    try {
      await store.flush();
      const { chars, model } = await api.llmEstimate(task);
      const ok = await confirmDialog(
        `會把「${LLM_TASK[task]}」需要的大綱與逐字稿文字（約 ${chars.toLocaleString("en-US")} 字元）` +
          `傳到 Anthropic 的 Claude API（模型 ${model}），並依用量計費。影片不會上傳。` +
          "結果只會列為待處理的建議，不會直接改剪輯清單。",
        { title: "送出到 Claude API", okLabel: "送出", signal: ctx.signal },
      );
      if (!ok || ctx.signal.aborted) return;
      const job = await store.startLlm(task);
      jobVia.set(job.id, `Claude API・${model}`);
    } catch (error) {
      toastError(error, "無法開始分析");
    }
  }

  // ---- 預估長度 ---------------------------------------------------------------

  function renderEstimates(busy = false) {
    const p = project();
    const e = estimates;
    const part = (product, text) =>
      h("span", { class: "v-outline-estimate", dataset: { product } },
        h("strong", null, PRODUCT_LABELS[product]), ` ${text}`);
    const candidates = (p.highlights?.candidates ?? []).filter((c) =>
      isIncluded(p, "highlights", c.item_id ?? c.unit_id),
    );
    clear(dom.estimates).append(
      h("strong", null, "預估長度"),
      ...(e
        ? [
            part("unit_clips", `${e.unit_clips.count} 支 共 ${formatDuration(e.unit_clips.total_ms)}`),
            part("axis_clips", `${e.axis_clips.count} 支 共 ${formatDuration(e.axis_clips.total_ms)}`),
            part("condensed", formatDuration(e.condensed.total_ms)),
            part(
              "highlights",
              `已選 ${formatDuration(e.highlights.total_ms)}（勾選範圍內候選 ${formatDuration(
                sumLengths(candidates.map(effectiveSpan)),
              )}／目標 ${formatDuration(p.settings.highlights.target_ms)}）`,
            ),
          ]
        : [h("span", { class: "muted" }, p.cutlist ? "計算中…" : "分析完成後才有預估")]),
      h("span", { class: "muted v-outline-estimate-busy" }, busy ? "更新中…" : ""),
    );
  }

  async function fetchEstimates() {
    estimateTimer = null;
    if (!project()?.cutlist) return;
    const seq = ++estimateSeq;
    try {
      const result = await api.getEstimates();
      if (ctx.signal.aborted || seq !== estimateSeq) return; // 已有更新的結果
      estimates = result;
      renderEstimates();
    } catch (error) {
      console.warn("讀取預估長度失敗", error);
      if (!ctx.signal.aborted && seq === estimateSeq) renderEstimates();
    }
  }

  function scheduleEstimates() {
    clearTimeout(estimateTimer);
    estimateTimer = setTimeout(fetchEstimates, ESTIMATE_DEBOUNCE_MS);
    renderEstimates(true);
  }

  // ---- 整頁 -------------------------------------------------------------------

  function renderNotice() {
    const job = store.activeJob("analyze");
    dom.notice.hidden = !job;
    dom.notice.textContent = job ? "分析進行中，完成前不能修改。" : "";
  }

  function renderAll() {
    const p = project();
    if (!p?.outline) return;
    renderTree();
    renderGaps();
    renderDetail();
    renderLlm();
    renderEstimates(estimateTimer !== null);
    renderNotice();
    const { course } = p.outline;
    dom.course.textContent = [course.title, course.date_text].filter(Boolean).join("　");
  }

  function load() {
    const p = project();
    if (p?.id !== lastProjectId) {
      lastProjectId = p?.id ?? null;
      drafts.clear();
      expandedMemo.clear();
      seenJobs = new Set();
      selectedId = null;
      selectedKey = null;
      viewMode = p?.ui?.outline_view === "axis" ? "axis" : "unit";
      observer?.disconnect();
      tree = null; // 換專案：工具列與樹整個重建
    }
    if (!p?.outline) {
      observer?.disconnect();
      tree = null;
      clear(root).append(emptyState("尚未分析", "請先在「專案」分頁分析影片、逐字稿與大綱。"));
      return;
    }
    if (!tree) buildSkeleton();
    estimates = store.getState().estimates;
    index = buildIndex(p);
    // 別的畫面選了段落或節點時，跟著選到
    const [first] = store.getState().selection.items;
    if (first && store.getState().selection.source !== "outline") {
      const seg = first.kind === "segment" ? index.segById.get(first.id) : null;
      if (seg) selectedId = seg.item_id ?? seg.unit_id;
      else if (first.kind === "node" || first.kind === "gap") selectedId = first.id;
    }
    if (selectedId && !store.find(selectedId)) selectedId = null;
    renderAll();
    if (selectedId) revealSelected();
    const llmJob = Object.values(store.getState().jobs).filter((j) => j.kind === "llm" && j.status === "done").pop();
    if (llmJob?.result && !seenJobs.has(llmJob.id)) takeJob(llmJob);
    scheduleEstimates();
  }

  function takeJob(job) {
    seenJobs.add(job.id);
    if (job.result?.rejected) saveReport(job.result, jobVia.get(job.id));
    renderLlm();
  }

  ctx.subscribe(EVENTS.PROJECT_LOADED, load);
  ctx.subscribe(EVENTS.PROJECT_CHANGED, ({ changes }) => {
    if (!tree) return load();
    renderAll();
    if (changes.some((c) => !NO_ESTIMATE_CHANGES.has(c.type))) scheduleEstimates();
    return undefined;
  });
  ctx.subscribe(EVENTS.ESTIMATES_CHANGED, (detail) => {
    estimateSeq += 1; // 讓還在路上的舊查詢作廢
    estimates = detail.estimates;
    if (tree) renderEstimates(estimateTimer !== null);
  });
  ctx.subscribe(EVENTS.JOB_UPDATE, ({ job }) => {
    if (!tree) return;
    if (job.kind === "analyze") renderNotice();
    if (job.kind !== "llm") return;
    if (job.status === "done") takeJob(job);
    else if (job.status === "running" && llmProgress) llmProgress.update(job);
    else renderLlm(); // 開始、失敗、取消
  });
  // Esc：在詳情的輸入框中放棄目前節點尚未套用的修改
  window.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape" || !tree || !isTypingTarget(e) || !dom.detail.contains(e.target)) return;
      if (drafts.delete(selectedId)) renderDetail();
    },
    { signal: ctx.signal },
  );
  ctx.onCleanup(() => {
    clearTimeout(estimateTimer);
    observer?.disconnect();
    tree = null;
  });

  load();
}

export function unmount() {}
