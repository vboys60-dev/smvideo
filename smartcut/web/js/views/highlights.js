// 精華挑選（T35）：候選清單、勾選、拖曳與上下按鈕排序、切點微調、總長與目標、單元覆蓋、重新產生候選。
// 寫入一律走 ctx.store。為了「總長即時更新」，畫面先套用本地覆蓋（overlay）；寫入完成（成功或失敗）後清掉，
// 失敗時自然回到伺服器狀態（store 會顯示錯誤訊息）。
//
// 排序規則：已勾選的依 highlights.order 排在前面（未列入者依時間接在後面）；未勾選的依時間排在後面。
// 只有已勾選的列可以排序。
import { h, clear } from "../../components/dom.js";
import { confirmDialog } from "../../components/modal.js";
import { emptyState } from "../../components/placeholder.js";
import { buildGroups, createSnapper } from "../../components/segment_layer.js";
import { EVENTS, effectiveSpan } from "../store.js";
import { formatDuration, formatTime } from "../util/time.js";

export const styles = ["css/views/highlights.css"];

const DEFAULT_HL = { target_ms: 420_000, min_ms: 300_000, max_ms: 600_000 };
const STEP_MS = 100; // 「-0.1／+0.1」每次移動的毫秒數
const MIN_LEN_MS = 1000; // 精華片段最短 1 秒
const HEAD = ["順序", "選", "單元", "細項", "起訖", "長度", "分數", "理由", "字幕", "預覽"];
const NUDGE_LABEL = { "cue-": "◀句", "fine-": "-0.1", "fine+": "+0.1", "cue+": "句▶" };
const NUDGE_NAME = { "cue-": "移到上一句", "fine-": "往前 0.1 秒", "fine+": "往後 0.1 秒", "cue+": "移到下一句" };

let live = null; // { ctx, root, body }；沒有掛載時為 null
let busy = false; // 重新產生候選進行中
const overlay = new Map(); // 候選 ID -> { fields, token }：尚未寫入完成的修改
let orderOverlay = null; // { seq, token }：尚未寫入完成的排序
let tokenSeq = 0;
let dragId = null;

// ---------------------------------------------------------------------------
// 資料整理（純函式）
// ---------------------------------------------------------------------------

const lengthOf = (c) => {
  const s = effectiveSpan(c);
  return s.end_ms - s.start_ms;
};

const byTime = (a, b) => effectiveSpan(a).start_ms - effectiveSpan(b).start_ms || (a.id < b.id ? -1 : 1);

function settingsOf(project) {
  return { ...DEFAULT_HL, ...(project?.settings?.highlights ?? {}) };
}

/** 套用覆蓋後的候選、已勾選的排序（seq）與未勾選的候選（依時間）。 */
function buildView(project) {
  const hl = project?.highlights ?? { candidates: [], order: [] };
  const cands = hl.candidates.map((c) => {
    const o = overlay.get(c.id);
    return o ? { ...c, ...o.fields } : c;
  });
  const byId = new Map(cands.map((c) => [c.id, c]));
  const base = orderOverlay?.seq ?? hl.order ?? [];
  const seq = [];
  for (const id of base) {
    if (byId.get(id)?.selected && !seq.includes(id)) seq.push(id);
  }
  for (const c of cands.filter((c) => c.selected && !seq.includes(c.id)).sort(byTime)) seq.push(c.id);
  const unselected = cands.filter((c) => !c.selected).sort(byTime);
  return { cands, byId, seq, unselected };
}

function currentView() {
  return buildView(live?.ctx.store.getState().project);
}

function summarize(project, view) {
  const s = settingsOf(project);
  const total = view.seq.reduce((sum, id) => sum + lengthOf(view.byId.get(id)), 0);
  const status = total < s.min_ms ? "under" : total > s.max_ms ? "over" : "ok";
  return { ...s, total, status, diff: total - s.target_ms, count: view.seq.length };
}

/** 單元清單：優先用大綱；沒有大綱時用候選裡出現的單元。 */
function unitsOf(project, cands) {
  if (project.outline?.units?.length) {
    return project.outline.units.map((u) => ({ id: u.id, no: u.no, title: u.title }));
  }
  return [...new Set(cands.map((c) => c.unit_id))].map((id) => ({ id, no: id, title: "" }));
}

function itemLabel(project, c) {
  if (!c.item_id) return "";
  const unit = project.outline?.units?.find((u) => u.id === c.unit_id);
  const item = unit?.items?.find((i) => i.id === c.item_id);
  return item ? `${item.no}. ${item.title}` : c.item_id;
}

/** 字幕文字：時間與區間重疊的句子（切點移動後會跟著變）。 */
function subtitleText(cues, span) {
  return cues
    .filter((c) => c.start_ms < span.end_ms && span.start_ms < c.end_ms)
    .map((c) => c.text)
    .join(" ");
}

/**
 * 計算微調後的區間；不能移動（到頭、長度不足、超出影片）回傳 null。
 * key: "start"｜"end"；action: "cue-"（上一句）｜"cue+"（下一句）｜"fine-"｜"fine+"。
 * snapper: segment_layer.js 的 createSnapper，上下一句的落點含前後緩衝，和時間軸一致。
 */
export function computeNudge(span, key, action, snapper, mediaMs) {
  const { start_ms: s, end_ms: e } = span;
  const fine = action === "fine-" ? -STEP_MS : action === "fine+" ? STEP_MS : 0;
  const from = key === "start" ? s : e;
  const value = fine ? from + fine : snapper.step(from, key, action === "cue-" ? -1 : 1);
  if (key === "start") {
    if (value === null || value < 0 || value > e - MIN_LEN_MS || value === s) return null;
    return { start_ms: value, end_ms: e };
  }
  if (value === null || value < s + MIN_LEN_MS || (mediaMs != null && value > mediaMs) || value === e) return null;
  return { start_ms: s, end_ms: value };
}

// ---------------------------------------------------------------------------
// 寫入（先套用覆蓋、再呼叫 store；完成後清掉覆蓋）
// ---------------------------------------------------------------------------

function setOverlay(id, fields, token) {
  overlay.set(id, { fields: { ...(overlay.get(id)?.fields ?? {}), ...fields }, token });
}

function clearOverlay(id, token) {
  if (overlay.get(id)?.token === token) overlay.delete(id);
}

async function setSelected(id, selected) {
  const store = live.ctx.store;
  const seq = currentView().seq;
  const next = selected ? [...seq.filter((x) => x !== id), id] : seq.filter((x) => x !== id);
  const token = ++tokenSeq;
  setOverlay(id, { selected }, token);
  orderOverlay = { seq: next, token };
  render();
  await store.patchHighlight(id, { selected }); // 伺服器與 store 會一起更新排序（新勾選的排最後）
  clearOverlay(id, token);
  if (orderOverlay?.token === token) orderOverlay = null;
  render();
}

async function reorder(next) {
  const store = live.ctx.store;
  const token = ++tokenSeq;
  orderOverlay = { seq: next, token };
  render();
  await store.setHighlightOrder(next);
  if (orderOverlay?.token === token) orderOverlay = null;
  render();
}

async function setUser(id, user) {
  const store = live.ctx.store;
  const token = ++tokenSeq;
  setOverlay(id, { user }, token);
  render();
  await store.patchHighlight(id, { user });
  clearOverlay(id, token);
  render();
}

function moveBy(id, delta) {
  if (!live) return;
  const { seq } = currentView();
  const from = seq.indexOf(id);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= seq.length) return;
  const next = seq.slice();
  [next[from], next[to]] = [next[to], next[from]];
  reorder(next);
}

function focusRow(id) {
  if (!live) return;
  live.ctx.store.select(id, { source: "highlights" });
}

function preview(id) {
  if (!live) return;
  const { ctx } = live;
  const c = currentView().byId.get(id);
  if (!c) return;
  const s = effectiveSpan(c);
  ctx.store.select(id, { source: "highlights" });
  ctx.navigate("timeline", { play: { start_ms: s.start_ms, end_ms: s.end_ms } });
}

async function regenerate() {
  if (busy || !live) return;
  const { ctx } = live;
  const ok = await confirmDialog(
    "重新產生會依大綱與字幕重算候選清單。手動新增或調整過切點的候選會保留，其餘候選會重新計算。要繼續嗎？",
    { title: "重新產生候選", okLabel: "重新產生", signal: ctx.signal },
  );
  if (!ok || ctx.signal.aborted) return;
  busy = true;
  render();
  try {
    await ctx.store.regenerateHighlights();
  } finally {
    busy = false;
    overlay.clear();
    orderOverlay = null;
    render();
  }
}

function clearDropMarks() {
  live?.root.querySelectorAll(".is-drop-before, .is-drop-after").forEach((el) => {
    el.classList.remove("is-drop-before", "is-drop-after");
  });
}

// ---------------------------------------------------------------------------
// 畫面
// ---------------------------------------------------------------------------

function render() {
  if (!live) return;
  const { ctx, root, body } = live;
  // 重畫前記住鍵盤焦點，重畫後放回同一個控制項（勾選、上下移動等）
  const active = root.contains(document.activeElement) ? document.activeElement.dataset.focusKey : "";
  const { project, selection, cues } = ctx.store.getState();
  clear(body);
  if (!project) return;
  if (!project.cutlist) {
    body.append(emptyState("尚未分析", "請先在「專案」分頁執行分析，分析完成後會產生精華候選。"));
    return;
  }
  const view = buildView(project);
  const focusId = selection.items.find((x) => x.kind === "highlight")?.id;
  const focus = focusId ? view.byId.get(focusId) ?? null : null;
  const env = {
    project,
    view,
    units: unitsOf(project, view.cands),
    cues: cues ?? [],
    focus,
  };
  // 後端預估已扣掉套用的刪除與重疊；有寫入中的修改時預估是舊的，先不顯示
  const outputMs = overlay.size ? undefined : ctx.store.getState().estimates?.highlights?.total_ms;
  body.append(summaryPanel(summarize(project, view), outputMs), coverage(env), listPanel(env), nudgePanel(env));
  if (active) {
    [...body.querySelectorAll("[data-focus-key]")].find((el) => el.dataset.focusKey === active)?.focus();
  }
}

function summaryPanel(sum, outputMs) {
  const scale = Math.max(sum.max_ms, sum.total, 1);
  const pct = (ms) => `${Math.min(100, Math.max(0, (ms / scale) * 100))}%`;
  const badge =
    sum.status === "ok"
      ? h("span", { class: "badge badge-ok" }, "在範圍內")
      : sum.status === "under"
        ? h("span", { class: "badge badge-warn" }, `未達下限，還差 ${formatDuration(sum.min_ms - sum.total)}`)
        : h("span", { class: "badge badge-danger" }, `超過上限 ${formatDuration(sum.total - sum.max_ms)}`);
  const diffText =
    sum.diff === 0 ? "剛好達標" : `差距 ${sum.diff > 0 ? "+" : "-"}${formatDuration(Math.abs(sum.diff))}`;
  const mark = (ms, label) =>
    h("span", {
      class: label === "目標" ? "v-highlights-mark is-target" : "v-highlights-mark",
      style: `left:${pct(ms)}`,
      title: `${label} ${formatDuration(ms)}`,
    });
  const meter = h(
    "div",
    {
      class: `v-highlights-meter is-${sum.status}`,
      role: "img",
      "aria-label": `已選 ${formatDuration(sum.total)}，目標 ${formatDuration(sum.target_ms)}，${diffText}`,
    },
    h("div", { class: "v-highlights-meter-fill", style: `width:${pct(sum.total)}` }),
    mark(sum.min_ms, "下限"),
    mark(sum.target_ms, "目標"),
    mark(sum.max_ms, "上限"),
  );
  let outputText = null;
  if (sum.count && outputMs === 0) outputText = "已選精華的內容全部被你套用的刪除扣掉，這次不會輸出精華";
  else if (sum.total - outputMs >= 1000) outputText = `成品約 ${formatDuration(outputMs)}（扣掉你套用的刪除與重疊）`;
  return h(
    "section",
    { class: "panel v-highlights-summary", "aria-label": "精華總長" },
    h(
      "div",
      { class: "row v-highlights-summary-row" },
      h("strong", null, "精華總長"),
      h("span", { class: "mono v-highlights-total" }, `已選 ${formatDuration(sum.total)}`),
      outputText ? h("span", { class: "v-highlights-output" }, outputText) : null,
      h(
        "span",
        { class: "muted" },
        `目標 ${formatDuration(sum.target_ms)}（範圍 ${formatDuration(sum.min_ms)}–${formatDuration(sum.max_ms)}）`,
      ),
      badge,
      h("span", { class: "mono muted" }, diffText),
      h("span", { class: "grow" }),
      h("span", { class: "muted" }, `已選 ${sum.count} 段`),
      h(
        "button",
        { class: "btn", type: "button", disabled: busy, dataset: { focusKey: "regen" }, onclick: regenerate },
        busy ? "產生中…" : "重新產生候選",
      ),
    ),
    meter,
  );
}

function coverage({ view, units }) {
  if (!units.length) return null;
  const covered = new Set(view.seq.map((id) => view.byId.get(id).unit_id));
  const n = units.filter((u) => covered.has(u.id)).length;
  return h(
    "div",
    { class: "row v-highlights-coverage" },
    h("span", { class: "muted" }, `各單元覆蓋 ${n}/${units.length}`),
    units.map((u) => {
      const on = covered.has(u.id);
      return h(
        "span",
        {
          class: on ? "v-highlights-cov is-on" : "v-highlights-cov",
          title: `單元 ${u.no}：${u.title ?? ""}`,
          "aria-label": `單元 ${u.no}${on ? " 已覆蓋" : " 未覆蓋"}`,
        },
        `${u.no} ${on ? "●" : "○"}`,
      );
    }),
  );
}

function listPanel(env) {
  const { view } = env;
  if (!view.cands.length) {
    return h(
      "div",
      { class: "v-highlights-list" },
      emptyState("沒有候選", "按上方「重新產生候選」產生；若仍是空的，請回到「專案」確認分析已完成。"),
    );
  }
  const rows = [...view.seq, ...view.unselected.map((c) => c.id)].map((id) =>
    candidateRow(view.byId.get(id), env),
  );
  return h(
    "div",
    { class: "v-highlights-list" },
    h(
      "table",
      { class: "table v-highlights-table" },
      h("thead", null, h("tr", null, HEAD.map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", null, rows),
    ),
  );
}

function candidateRow(c, env) {
  const { view, project, units, cues, focus } = env;
  const selected = c.selected;
  const pos = view.seq.indexOf(c.id);
  const last = view.seq.length - 1;
  const span = effectiveSpan(c);
  const unit = units.find((u) => u.id === c.unit_id);
  const text = subtitleText(cues, span);
  const item = itemLabel(project, c);
  const classes = ["v-highlights-row", selected ? "is-selected" : "is-off"];
  if (focus?.id === c.id) classes.push("is-focus");
  if (c.user) classes.push("is-adjusted");

  const orderCell = selected
    ? h(
        "td",
        { class: "v-highlights-order" },
        h("span", { class: "v-highlights-handle", title: "拖曳排序", "aria-hidden": "true" }, "≡"),
        h("span", { class: "mono" }, pos + 1),
        h(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            disabled: pos === 0,
            title: "上移",
            "aria-label": `${c.id} 上移`,
            dataset: { focusKey: `up:${c.id}` },
            onclick: () => moveBy(c.id, -1),
          },
          "↑",
        ),
        h(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            disabled: pos === last,
            title: "下移",
            "aria-label": `${c.id} 下移`,
            dataset: { focusKey: `down:${c.id}` },
            onclick: () => moveBy(c.id, 1),
          },
          "↓",
        ),
      )
    : h("td", { class: "v-highlights-order muted" }, "—");

  const tr = h(
    "tr",
    { class: classes.join(" "), dataset: { id: c.id } },
    orderCell,
    h(
      "td",
      null,
      h("input", {
        type: "checkbox",
        checked: selected,
        "aria-label": `選取 ${c.id}`,
        dataset: { focusKey: `chk:${c.id}` },
        onchange: (e) => setSelected(c.id, e.target.checked),
      }),
    ),
    h("td", { title: unit?.title ?? "" }, unit ? `單元 ${unit.no}` : c.unit_id),
    h("td", { class: "v-highlights-item", title: item }, item || "—"),
    h(
      "td",
      { class: "mono" },
      `${formatTime(span.start_ms, { digits: 1 })}–${formatTime(span.end_ms, { digits: 1 })}`,
    ),
    h("td", { class: "mono" }, formatDuration(span.end_ms - span.start_ms)),
    h("td", { class: "mono" }, (c.score ?? 0).toFixed(2)),
    h("td", { class: "v-highlights-reason", title: c.reason ?? "" }, c.reason ?? ""),
    h("td", { class: "v-highlights-text", title: text }, text || "—"),
    h(
      "td",
      null,
      h(
        "button",
        {
          class: "btn btn-small",
          type: "button",
          "aria-label": `預覽 ${c.id}`,
          dataset: { focusKey: `prev:${c.id}` },
          onclick: () => preview(c.id),
        },
        "▶",
      ),
    ),
  );

  // 只有已勾選的列可以拖曳排序
  tr.draggable = selected;
  tr.addEventListener("click", (e) => {
    if (!e.target.closest("button, input, label")) focusRow(c.id);
  });
  tr.addEventListener("dragstart", (e) => {
    if (e.target.closest("button, input")) {
      e.preventDefault();
      return;
    }
    dragId = c.id;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", c.id);
    tr.classList.add("is-dragging");
  });
  tr.addEventListener("dragend", () => {
    dragId = null;
    tr.classList.remove("is-dragging");
    clearDropMarks();
  });
  tr.addEventListener("dragover", (e) => {
    if (!dragId || !selected || dragId === c.id) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    clearDropMarks();
    const from = view.seq.indexOf(dragId);
    tr.classList.add(from > pos ? "is-drop-before" : "is-drop-after");
  });
  tr.addEventListener("drop", (e) => {
    if (!dragId || !selected) return;
    e.preventDefault();
    const from = view.seq.indexOf(dragId);
    dragId = null;
    clearDropMarks();
    if (from < 0 || from === pos) return;
    const next = view.seq.slice();
    const [moved] = next.splice(from, 1);
    next.splice(pos, 0, moved);
    reorder(next);
  });
  return tr;
}

function nudgePanel(env) {
  const { focus, cues, project } = env;
  if (!focus) {
    return h("section", { class: "panel v-highlights-nudge" }, h("span", { class: "muted" }, "點選一列即可微調切點與預覽。"));
  }
  const span = effectiveSpan(focus);
  const mediaMs = project.media?.duration_ms ?? null;
  const snapper = createSnapper(buildGroups(cues), {
    preMs: project.settings.snap.pre_pad_ms,
    postMs: project.settings.snap.post_pad_ms,
    durationMs: mediaMs ?? Infinity,
  });
  const unit = env.units.find((u) => u.id === focus.unit_id);
  const sideRow = (key, label) =>
    h(
      "div",
      { class: "row v-highlights-side" },
      h("span", { class: "v-highlights-side-label" }, label),
      h("span", { class: "mono v-highlights-side-time" }, formatTime(key === "start" ? span.start_ms : span.end_ms, { digits: 1 })),
      ["cue-", "fine-", "fine+", "cue+"].map((action) => {
        const next = computeNudge(span, key, action, snapper, mediaMs);
        return h(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            disabled: next === null,
            "aria-label": `${label}${NUDGE_NAME[action]}`,
            dataset: { focusKey: `nudge:${focus.id}:${key}:${action}` },
            onclick: () => next && setUser(focus.id, next),
          },
          NUDGE_LABEL[action],
        );
      }),
    );
  return h(
    "section",
    { class: "panel v-highlights-nudge", "aria-label": `微調 ${focus.id}` },
    h(
      "div",
      { class: "row" },
      h("strong", null, focus.id),
      unit ? h("span", { class: "muted" }, `單元 ${unit.no}`) : null,
      h("span", { class: "muted" }, itemLabel(project, focus)),
      h("span", { class: "mono" }, `長度 ${formatDuration(span.end_ms - span.start_ms)}`),
      focus.user ? h("span", { class: "badge badge-info" }, "已微調") : null,
      h("span", { class: "grow" }),
      h(
        "button",
        {
          class: "btn btn-small",
          type: "button",
          disabled: !focus.user,
          dataset: { focusKey: `reset:${focus.id}` },
          onclick: () => setUser(focus.id, null),
        },
        "還原原始切點",
      ),
      h(
        "button",
        {
          class: "btn btn-small btn-primary",
          type: "button",
          dataset: { focusKey: `preview:${focus.id}` },
          onclick: () => preview(focus.id),
        },
        "▶ 預覽",
      ),
    ),
    h("p", { class: "v-highlights-focus-text" }, subtitleText(cues, span) || "（這段沒有字幕）"),
    sideRow("start", "起"),
    sideRow("end", "終"),
  );
}

// ---------------------------------------------------------------------------
// 掛載
// ---------------------------------------------------------------------------

export function mount(el, ctx) {
  const root = h("div", { class: "v-highlights-root" });
  const body = h("div", { class: "v-highlights-body" });
  root.append(body);
  el.append(root);
  live = { ctx, root, body };
  ctx.subscribe(EVENTS.PROJECT_LOADED, () => {
    overlay.clear();
    orderOverlay = null;
    render();
  });
  ctx.subscribe(EVENTS.PROJECT_CHANGED, () => render());
  ctx.subscribe(EVENTS.SELECTION_CHANGED, () => render());
  ctx.subscribe(EVENTS.ESTIMATES_CHANGED, () => render());
  render();
}

export function unmount() {
  live = null;
}
