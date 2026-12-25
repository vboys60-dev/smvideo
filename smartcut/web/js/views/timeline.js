// 時間軸畫面（T33）：播放器、兩條字幕預覽、波形（wavesurfer）、區段色塊層、切點微調。
// 色塊層與吸附在 components/segment_layer.js，播放器在 components/player.js。
// 和剪輯清單（T34）靠 store 溝通：selection、activeProduct、player:command。
import WaveSurfer from "../../vendor/wavesurfer/wavesurfer.esm.js";
import { h, clear } from "../../components/dom.js";
import { emptyState } from "../../components/placeholder.js";
import { createPlayer } from "../../components/player.js";
import {
  createSegmentLayer,
  createSnapper,
  buildGroups,
  firstIndex,
  RULER_HEIGHT,
  MIN_SPAN_MS,
} from "../../components/segment_layer.js";
import {
  EVENTS,
  PRODUCTS,
  PRODUCT_LABELS,
  effectiveSpan,
  isSegmentIncluded,
  removalApplies,
  kindOfId,
} from "../store.js";
import { formatTime, formatDuration } from "../util/time.js";

export const styles = ["css/views/timeline.css"];

const PPS = 100;
const WAVE_HEIGHT = 72;
const WAVE_BOX_HEIGHT = 84; // 波形＋橫向捲軸
const MAX_PX_PER_S = 400;
const DEFAULT_PX_PER_S = 10;
const ZOOM_STEPS = 1000;

const REMOVAL_LABELS = { silence: "靜音", restart: "口誤重來", repeat: "重複", offtopic: "離題", manual: "手動刪除" };
const GAP_LABELS = {
  pending: "待決定", merge_prev: "併入前段", merge_next: "併入後段", delete: "刪除", standalone: "單獨保留",
};
const DECISION_LABELS = { pending: "未審核", apply: "刪除", reject: "保留" };
const PENDING_FLAGS = ["PENDING_REVIEW", "MISMATCH_SUSPECT"];
const CN = ["〇", "一", "二", "三", "四", "五", "六", "七", "八", "九"];

// 切換分頁後要保留的介面狀態；縮放、捲動、吸附與播放位置另外存進 project.ui.timeline，下次開啟時還原
const memory = {};
const REMEMBER_MS = 400;

/** 換專案：從專案檔記住的介面狀態開始。 */
function resetMemory(project) {
  const saved = project.ui?.timeline ?? {};
  const number = (value) => (Number.isFinite(value) && value >= 0 ? value : null);
  Object.assign(memory, {
    projectId: project.id,
    pxPerS: number(saved.zoom_pps) || null,
    scrollLeft: null,
    scrollMs: number(saved.scroll_ms),
    playheadMs: number(saved.playhead_ms),
    snap: typeof saved.snap === "boolean" ? saved.snap : project.settings.snap.snap_drag,
    selectionKey: null,
  });
}

let instance = null;

export function mount(el, ctx) {
  const root = h("div", { class: "v-timeline-root" });
  el.append(root);
  const start = (params) => {
    instance?.dispose();
    clear(root);
    instance = createTimeline(root, ctx, params);
  };
  // 分析完成、換專案時整個重建
  ctx.subscribe(EVENTS.PROJECT_LOADED, () => start({}));
  ctx.onCleanup(() => {
    instance?.dispose();
    instance = null;
  });
  start(ctx.params);
}

export function unmount() {}

// ---------------------------------------------------------------------------
// 資料整理（純函式）
// ---------------------------------------------------------------------------

const oneLine = (text) => (text ?? "").split(/\s+/).filter(Boolean).join(" ");

function cnNumber(n) {
  if (n < 10) return CN[n];
  const tens = Math.floor(n / 10);
  return `${tens > 1 ? CN[tens] : ""}十${n % 10 ? CN[n % 10] : ""}`;
}

/** 大綱節點的顯示名稱（標題字軌格式同 smartcut/core/naming.py）。 */
function nodeNames(outline) {
  const axes = new Map(outline.axes.map((a) => [a.id, `${String(a.no).padStart(2, "0")} ${oneLine(a.title)}`]));
  const units = new Map(
    outline.units.map((u) => [u.id, `第${cnNumber(u.no)}單元${u.title ? `：${oneLine(u.title)}` : ""}`]),
  );
  const items = new Map(outline.units.flatMap((u) => u.items.map((i) => [i.id, oneLine(i.title)])));
  return { axes, units, items };
}

/** 可以用二分搜尋找「包含某時間點」的項目。 */
function spanIndex(list) {
  const items = [...list].sort((a, b) => a.start - b.start);
  let max = 0;
  const maxEnd = items.map((x) => (max = Math.max(max, x.end)));
  return {
    at(ms) {
      for (let i = firstIndex(maxEnd, (end) => end > ms); i < items.length && items[i].start <= ms; i += 1) {
        if (items[i].end > ms) return items[i];
      }
      return null;
    },
  };
}

/** [0, duration) 扣掉 spans 的聯集。 */
function complement(spans, duration) {
  const out = [];
  let cursor = 0;
  for (const s of [...spans].sort((a, b) => a.start - b.start)) {
    if (s.start > cursor) out.push({ start: cursor, end: s.start });
    cursor = Math.max(cursor, s.end);
  }
  if (cursor < duration) out.push({ start: cursor, end: duration });
  return out;
}

/**
 * 依目前檢視的成品，把剪輯清單整理成色塊列、波形上的刪除陰影和標題字幕片段。
 * @param overrides Map<id, {span}>：送出中、伺服器還沒回應的切點。
 */
function buildModel(state, names, durationMs, overrides) {
  const { project, activeProduct: product, activeKey } = state;
  const { cutlist, settings } = project;
  const clips = product === "unit_clips" || product === "axis_clips";
  const [keyKind, keyId] = (activeKey ?? "").split(":");
  const inKey = (s) => {
    if (!clips || !keyId) return true;
    if (keyKind === "unit") return s.unit_id === keyId;
    return s.axis_ids.includes(keyId);
  };
  const spanOf = (id, fallback) => overrides.get(id)?.span ?? fallback;
  const make = (kind, id, span, rest) => ({ kind, id, start: span.start_ms, end: span.end_ms, ...rest });

  const segments = [];
  const pieces = []; // 目前輸出的片段（含標籤），標題預覽用
  const kept = []; // 會出現在輸出的範圍（章節短片用）
  const removed = []; // 精簡版會剪掉的範圍
  const segmentById = new Map(cutlist.segments.map((s) => [s.id, s]));

  for (const s of cutlist.segments) {
    const span = spanOf(s.id, effectiveSpan(s));
    const included = isSegmentIncluded(project, product, s);
    const pending = s.flags.some((f) => PENDING_FLAGS.includes(f));
    const label = (s.item_id && names.items.get(s.item_id)) || names.units.get(s.unit_id) || s.id;
    const item = make("segment", s.id, span, {
      fill: included ? (pending ? "pending" : "keep") : "delete",
      stroke: s.user ? "text" : null, // 深色外框＝手動調整過
      warn: s.flags.includes("MID_CUE_MANUAL"),
      dim: !inKey(s) || product === "highlights",
      editable: true,
      snapMode: "padded",
      label,
      title: `${s.id} ${label}${included ? "" : "（此輸出不含）"}`,
    });
    segments.push(item);
    if (included && inKey(s)) {
      kept.push(item);
      if (product !== "highlights") {
        const axis = keyKind === "axis" ? keyId : s.axis_ids[0];
        pieces.push({ start: item.start, end: item.end, labels: { axis, unit: s.unit_id, item: s.item_id } });
      }
    } else if (!included && product === "condensed") removed.push(item);
  }

  for (const gap of cutlist.gaps) {
    const merged = gap.decision === "merge_prev" || gap.decision === "merge_next";
    const excluded =
      product === "condensed"
        ? gap.decision === "delete" ||
          (gap.decision === "pending" && settings.heuristics.unreviewed_policy.gap === "apply")
        : clips && !merged;
    const item = make("gap", gap.id, gap.span, {
      fill: excluded ? "delete" : "gap",
      stroke: "gap",
      dim: product === "highlights",
      editable: false,
      label: `空檔（${GAP_LABELS[gap.decision]}）`,
      title: `${gap.id} 空檔（${GAP_LABELS[gap.decision]}）`,
    });
    segments.push(item);
    if (product === "condensed") {
      if (excluded) removed.push(item);
      else pieces.push({ start: item.start, end: item.end, labels: {} });
    } else if (clips && merged) {
      const neighbor = segmentById.get(gap.decision === "merge_prev" ? gap.prev_seg : gap.next_seg);
      if (neighbor && inKey(neighbor) && isSegmentIncluded(project, product, neighbor)) {
        kept.push(item);
        pieces.push({ start: item.start, end: item.end, labels: { axis: neighbor.axis_ids[0], unit: neighbor.unit_id } });
      }
    }
  }

  const removals = cutlist.removals.map((r) => {
    const span = spanOf(r.id, r.span);
    const applies = removalApplies(r, settings);
    const unreviewed = r.decision === "pending" && r.kind !== "silence";
    const item = make("removal", r.id, span, {
      fill: unreviewed ? "pending" : applies ? "delete" : null,
      stroke: applies ? "muted" : "delete",
      dim: product !== "condensed",
      editable: true,
      snapMode: "raw",
      label: REMOVAL_LABELS[r.kind],
      title: `${r.id} ${REMOVAL_LABELS[r.kind]}（${DECISION_LABELS[r.decision]}）${r.reason}`,
    });
    if (product === "condensed" && applies) removed.push(item);
    return item;
  });

  const lanes = [
    { label: "區段", items: segments },
    { label: "刪除", items: removals },
  ];
  let shades = removed;
  if (clips) shades = complement(kept, durationMs);

  const highlightsSelected = state.selection.items.some((x) => x.kind === "highlight");
  if (product === "highlights" || highlightsSelected) {
    const { candidates, order } = project.highlights;
    // 規則同 core/plan.py 的 highlight_labels：主軸取同細項（或同單元）中重疊最多的段落
    const axisOf = (c, span) => {
      let bestOverlap = -Infinity;
      let axis;
      for (const s of cutlist.segments) {
        if (s.flags.includes("ORPHAN") || (c.item_id ? s.item_id !== c.item_id : s.unit_id !== c.unit_id)) continue;
        const e = spanOf(s.id, effectiveSpan(s));
        const overlap = Math.min(e.end_ms, span.end_ms) - Math.max(e.start_ms, span.start_ms);
        if (overlap > bestOverlap) {
          bestOverlap = overlap;
          axis = s.axis_ids[0];
        }
      }
      return axis;
    };
    const items = candidates.map((c) => {
      const span = spanOf(c.id, effectiveSpan(c));
      return make("highlight", c.id, span, {
        fill: c.selected ? "highlight" : null,
        stroke: "highlight",
        editable: true,
        snapMode: "padded",
        label: `${c.selected ? "已選 " : ""}${(c.item_id && names.items.get(c.item_id)) || c.id}`,
        title: `${c.id} ${c.selected ? "已選" : "未選"}：${c.reason}`,
        labels: { axis: axisOf(c, span), unit: c.unit_id, item: c.item_id },
      });
    });
    lanes.push({ label: "精華", items });
    if (product === "highlights") {
      const rank = (x) => (order.includes(x.id) ? order.indexOf(x.id) : order.length);
      const chosen = items
        .filter((x, i) => candidates[i].selected)
        .sort((a, b) => rank(a) - rank(b) || a.start - b.start);
      pieces.push(...chosen.map((x) => ({ start: x.start, end: x.end, labels: x.labels })));
      shades = chosen.length ? complement(chosen, durationMs) : [];
    }
  }
  if (product !== "highlights") pieces.sort((a, b) => a.start - b.start);

  return { lanes, shades, pieces };
}

/** 依標題字軌設定，算出每個片段要顯示的行與它在輸出上的位置（規則同 titles.build_title_cues）。 */
function titleRuns(pieces, product, names, course, settings) {
  const levels = new Set(settings.levels);
  if (product === "axis_clips") {
    levels.add("axis");
    levels.add("unit");
  }
  let offset = 0;
  let runStart = 0;
  let lastKey = null;
  return pieces.map((piece, index) => {
    const lines = [
      ["axis", names.axes],
      ["unit", names.units],
      ["item", names.items],
    ]
      .filter(([level]) => levels.has(level))
      .map(([level, map]) => map.get(piece.labels[level]))
      .filter(Boolean);
    const key = lines.join("\n");
    if (key !== lastKey) runStart = offset;
    lastKey = key;
    const courseLine =
      levels.has("course") && runStart === 0
        ? [course.title, course.date_text ?? course.date_iso].map(oneLine).filter(Boolean).join("　")
        : "";
    const run = {
      start: piece.start,
      end: piece.end,
      index,
      elapsedAtStart: offset - runStart,
      lines: courseLine ? [courseLine, ...lines] : lines,
    };
    offset += piece.end - piece.start;
    return run;
  });
}

// ---------------------------------------------------------------------------
// 一次掛載
// ---------------------------------------------------------------------------

function createTimeline(root, ctx, params) {
  const { store, api } = ctx;
  const abort = new AbortController();
  const { signal } = abort;
  const offs = [];
  const on = (event, fn) => offs.push(store.on(event, fn));
  const dispose = () => {
    if (signal.aborted) return;
    offs.splice(0).forEach((off) => off());
    abort.abort();
  };
  const handle = { dispose };

  const { project } = store.getState();
  if (!project?.cutlist || !project.outline || !project.media) {
    root.append(emptyState("尚未分析", "分析完成後，這裡會顯示播放器、波形與剪輯區段。"));
    return handle;
  }
  if (memory.projectId !== project.id) resetMemory(project);

  let durationMs = project.media.duration_ms;
  const overrides = new Map();
  let model = null;
  let itemById = new Map();
  let names = nodeNames(project.outline);
  let shadeIndex = spanIndex([]);
  let pieceIndex = spanIndex([]);
  let snapper = null;
  let cueSource = null;
  let speechCues = [];
  let speechIndex = null;
  let typosSource = null;

  // ---- 畫面骨架 ------------------------------------------------------------

  const player = createPlayer({
    onTime(ms, playing) {
      store.setPlayhead(ms, { playing, source: "timeline" });
      updatePlayhead(ms);
      updateSubtitles(ms);
      if (!playing) remember();
    },
  });

  const productSelect = h(
    "select",
    { "aria-label": "目前輸出", onchange: (e) => store.setActiveProduct(e.target.value, { source: "timeline" }) },
    PRODUCTS.map((p) => h("option", { value: p }, PRODUCT_LABELS[p])),
  );
  const keySelect = h("select", { "aria-label": "單支輸出", class: "v-timeline-key", onchange: onKeyChange });
  const detail = h("div", { class: "v-timeline-detail" });

  const zoomSlider = h("input", {
    type: "range", min: "0", max: String(ZOOM_STEPS), class: "v-timeline-zoom", "aria-label": "波形縮放",
    oninput: (e) => requestZoom(sliderToPx(Number(e.target.value))),
  });
  const zoomLabel = h("span", { class: "muted mono v-timeline-zoom-label" });
  const swatch = (cls, text) => h("span", { class: "v-timeline-legend-item" }, h("i", { class: cls }), text);
  const toolbar = h(
    "div",
    { class: "row v-timeline-toolbar" },
    "縮放",
    h("button", { class: "btn btn-small", type: "button", "aria-label": "縮小", onclick: () => zoomBy(1 / 1.6) }, "－"),
    zoomSlider,
    h("button", { class: "btn btn-small", type: "button", "aria-label": "放大", onclick: () => zoomBy(1.6) }, "＋"),
    h("button", { class: "btn btn-small", type: "button", onclick: () => requestZoom(fitPx()) }, "整部"),
    h("button", { class: "btn btn-small", type: "button", onclick: () => reveal(player.currentMs(), { force: true }) }, "移到播放位置"),
    zoomLabel,
    h(
      "span",
      { class: "v-timeline-legend grow muted" },
      swatch("is-keep", "保留"),
      swatch("is-delete", "刪除"),
      swatch("is-pending", "待確認"),
      swatch("is-gap", "空檔"),
      swatch("is-highlight", "精華"),
    ),
  );

  const waveform = h("div", { class: "v-timeline-waveform", style: `height:${WAVE_BOX_HEIGHT}px` });
  const waveStatus = h("div", { class: "v-timeline-wave-status", hidden: true });
  const playhead = h("div", { class: "v-timeline-playhead", hidden: true });
  const track = h(
    "div",
    { class: "v-timeline-track" },
    h("div", { style: `height:${RULER_HEIGHT}px` }),
    waveform,
    waveStatus,
    playhead,
  );

  root.append(
    h(
      "div",
      { class: "v-timeline-top" },
      player.el,
      h(
        "div",
        { class: "panel v-timeline-side" },
        h("div", { class: "row" }, h("strong", null, "目前輸出"), productSelect, keySelect),
        detail,
      ),
    ),
    h("div", { class: "panel v-timeline-main" }, toolbar, track),
  );

  // ---- 播放器與波形 --------------------------------------------------------

  const resumeMs = store.getState().playhead.ms || memory.playheadMs || 0;
  memory.playheadMs = null;
  player.load(api.mediaVideoUrl());

  const ws = WaveSurfer.create({
    container: waveform,
    media: player.video,
    url: player.video.src,
    peaks: [new Float32Array(2)], // 先畫空波形，避免 wavesurfer 自己下載整部影片解碼
    duration: durationMs / 1000,
    height: WAVE_HEIGHT,
    waveColor: "#8a94a6",
    progressColor: "#4a6fc4",
    cursorWidth: 0,
    autoScroll: true,
    autoCenter: false,
    minPxPerSec: memory.pxPerS ?? DEFAULT_PX_PER_S,
    normalize: false,
  });
  const wrapper = ws.getWrapper();
  const scroller = wrapper.parentElement;
  let pxPerS = memory.pxPerS ?? DEFAULT_PX_PER_S;

  const getView = () => ({
    scrollLeft: scroller.scrollLeft,
    pxPerMs: wrapper.clientWidth / durationMs,
    durationMs,
  });
  const setScroll = (left) => {
    scroller.scrollLeft = left;
  };

  const layer = createSegmentLayer({
    host: track,
    waveHeight: WAVE_BOX_HEIGHT,
    getView,
    setScroll,
    signal,
    onSelect(item) {
      const source = itemById.get(item.id);
      if (!source) return;
      store.select(item.id, { source: "timeline" });
      player.seek(source.start);
    },
    onSeek: (ms) => player.seek(ms),
    onPlay: (item) => player.playRange(item.start, item.end),
    resolveEdge(item, edge, ms, invert) {
      const value = memory.snap !== invert ? snapper.snap(ms, edge, item.snapMode) : ms;
      return Math.round(value);
    },
    onPreview(item, edge, span) {
      store.select(item.id, { source: "timeline" });
      player.pause();
      player.seek(withinView(edge === "start" ? span.start_ms : span.end_ms));
      renderDetail({ id: item.id, span });
    },
    onCommit: (item, span) => commit(item.id, span),
    onCancel: () => renderDetail(),
  });

  let rememberTimer = null;
  /** 把縮放、捲動、播放位置存進專案（捲動與播放時很頻繁，合併成一次）。 */
  function remember() {
    rememberTimer ??= setTimeout(saveView, REMEMBER_MS);
  }
  function saveView() {
    clearTimeout(rememberTimer);
    rememberTimer = null;
    if (firstReady || store.getState().project?.id !== memory.projectId) return; // 還沒還原完，或已換專案
    const { scrollLeft, pxPerMs } = getView();
    if (!(pxPerMs > 0)) return;
    const view = {
      zoom_pps: Math.round(pxPerS * 100) / 100,
      scroll_ms: Math.round(scrollLeft / pxPerMs),
      playhead_ms: player.currentMs(),
      snap: memory.snap,
    };
    store.updateUi((ui) => {
      ui.timeline = view;
    });
  }

  // 播放中關閉分頁也要記下最後的位置。app.js 的 pagehide 先註冊、先執行，所以這裡要自己再送一次
  window.addEventListener("pagehide", () => (saveView(), store.saveUiNow()), { signal });

  const offScroll = () => {
    memory.scrollLeft = scroller.scrollLeft;
    remember();
    layer.requestDraw();
    updatePlayhead();
  };
  scroller.addEventListener("scroll", offScroll, { passive: true, signal });
  ws.on("interaction", () => player.clearStop());
  ws.on("redrawcomplete", () => {
    layer.requestDraw();
    updatePlayhead();
  });
  let firstReady = true;
  ws.on("ready", () => {
    if (!firstReady) return;
    firstReady = false;
    requestAnimationFrame(() => {
      if (signal.aborted) return;
      if (memory.scrollLeft !== null) setScroll(memory.scrollLeft);
      else if (memory.scrollMs !== null) setScroll(memory.scrollMs * getView().pxPerMs);
      reveal(player.currentMs());
      layer.draw();
      syncZoomControls();
      updatePlayhead();
    });
  });

  function updatePlayhead(ms = player.currentMs()) {
    const { scrollLeft, pxPerMs } = getView();
    const x = ms * pxPerMs - scrollLeft;
    playhead.hidden = !(pxPerMs > 0 && x >= -1 && x <= track.clientWidth);
    if (!playhead.hidden) playhead.style.transform = `translateX(${x}px)`;
  }

  /**
   * 拖曳中的預覽位置限制在可視範圍內（留邊）：吸附後的切點若超出畫面，wavesurfer 的自動捲動
   * 會整頁跳走，滑鼠下的時間跟著變大，形成一路捲到底的循環。
   */
  function withinView(ms) {
    const { scrollLeft, pxPerMs } = getView();
    const width = scroller.clientWidth;
    if (!(pxPerMs > 0) || scroller.scrollWidth <= width) return ms;
    const min = scrollLeft > 0 ? (scrollLeft + 32) / pxPerMs : 0;
    const max = (scrollLeft + width - 32) / pxPerMs;
    return Math.round(Math.min(max, Math.max(min, ms)));
  }

  /** 讓某個時間點進到畫面裡。 */
  function reveal(ms, { force = false } = {}) {
    const { scrollLeft, pxPerMs } = getView();
    const width = scroller.clientWidth;
    const x = ms * pxPerMs - scrollLeft;
    if (force || x < 16 || x > width - 40) setScroll(ms * pxPerMs - width * 0.25);
  }

  // ---- 縮放 ----------------------------------------------------------------

  const fitPx = () => (track.clientWidth - 1) / (durationMs / 1000);
  const maxPx = () => Math.max(MAX_PX_PER_S, fitPx());
  const sliderToPx = (v) => fitPx() * (maxPx() / fitPx()) ** (v / ZOOM_STEPS);
  const zoomBy = (factor) => requestZoom((pendingZoom?.px ?? pxPerS) * factor);

  function syncZoomControls() {
    const fit = fitPx();
    if (!(fit > 0)) return;
    const shown = Math.max(pxPerS, fit);
    zoomSlider.value = String(Math.round((Math.log(shown / fit) / Math.log(maxPx() / fit || 2)) * ZOOM_STEPS) || 0);
    zoomLabel.textContent = `畫面寬 ${formatDuration(Math.min(durationMs, (track.clientWidth / shown) * 1000))}`;
  }

  let pendingZoom = null;
  /** 一個畫格最多重畫一次；anchorX 是縮放時要固定不動的畫面位置。 */
  function requestZoom(px, anchorX = null) {
    const clamped = Math.min(maxPx(), Math.max(fitPx(), px));
    if (pendingZoom) Object.assign(pendingZoom, { px: clamped, anchorX });
    else {
      pendingZoom = { px: clamped, anchorX };
      requestAnimationFrame(applyZoom);
    }
  }

  function applyZoom() {
    const { px } = pendingZoom;
    let { anchorX } = pendingZoom;
    pendingZoom = null;
    if (signal.aborted || !ws.getDecodedData()) return;
    const view = getView();
    if (anchorX === null) {
      const x = player.currentMs() * view.pxPerMs - view.scrollLeft;
      anchorX = x >= 0 && x <= scroller.clientWidth ? x : scroller.clientWidth / 2;
    }
    const anchorMs = (view.scrollLeft + anchorX) / view.pxPerMs;
    pxPerS = px;
    memory.pxPerS = px;
    ws.zoom(px);
    setScroll(anchorMs * getView().pxPerMs - anchorX);
    layer.draw();
    updatePlayhead();
    syncZoomControls();
    remember();
  }

  track.addEventListener(
    "wheel",
    (event) => {
      const rect = track.getBoundingClientRect();
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        requestZoom((pendingZoom?.px ?? pxPerS) * Math.exp(-event.deltaY * 0.003), event.clientX - rect.left);
        return;
      }
      if (scroller.scrollWidth <= scroller.clientWidth) return;
      const unit = event.deltaMode === 1 ? 24 : 1;
      if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
        event.preventDefault();
        setScroll(scroller.scrollLeft + event.deltaY * unit);
      } else if (!event.composedPath().includes(waveform)) {
        event.preventDefault(); // 波形本身會自己橫向捲動，區段列要代勞
        setScroll(scroller.scrollLeft + event.deltaX * unit);
      }
    },
    { passive: false, signal },
  );
  const resizeObserver = new ResizeObserver(() => {
    syncZoomControls();
    updatePlayhead();
  });
  resizeObserver.observe(track);

  // ---- 波形資料 ------------------------------------------------------------

  let peaksJob = null;

  function showWaveStatus(text, retry = false) {
    waveStatus.hidden = !text;
    clear(waveStatus).append(
      ...[text ?? "", retry ? h("button", { class: "btn btn-small", type: "button", onclick: loadPeaks }, "重試") : null]
        .filter((x) => x !== null),
    );
  }

  async function loadPeaks() {
    showWaveStatus("讀取波形中…");
    try {
      let result = await api.getPeaks(PPS);
      if (signal.aborted) return;
      if (result.pending) {
        peaksJob = result.pending.id;
        showWaveStatus("波形計算中…（其他操作可以照常進行）");
        const job = await store.trackJob(result.pending);
        peaksJob = null;
        if (signal.aborted) return;
        if (job.status !== "done") {
          showWaveStatus(`波形計算沒有完成${job.error ? `：${job.error}` : ""}`, true);
          return;
        }
        result = await api.getPeaks(PPS);
        if (signal.aborted) return;
        if (result.pending) {
          showWaveStatus("波形還沒準備好", true);
          return;
        }
      }
      const data = new Float32Array(result.data.length);
      for (let i = 0; i < data.length; i += 1) data[i] = result.data[i] / 127;
      durationMs = result.durationMs || durationMs;
      await ws.load(player.video.src, [data], durationMs / 1000);
      if (signal.aborted) return;
      showWaveStatus(null);
      layer.requestDraw();
    } catch (error) {
      if (!signal.aborted) showWaveStatus(`讀取波形失敗：${error.message}`, true);
    }
  }

  // ---- 字幕預覽 ------------------------------------------------------------

  function refreshCues() {
    const { cues, project: current } = store.getState();
    if (cues !== cueSource) {
      cueSource = cues;
      snapper = createSnapper(buildGroups(cues), {
        preMs: current.settings.snap.pre_pad_ms,
        postMs: current.settings.snap.post_pad_ms,
        durationMs,
      });
      setSpeech(cues);
      typosSource = null;
    }
    // 逐字預覽要套用已確認的錯字修正
    const fixes = JSON.stringify(current.typos.filter((t) => t.decision === "fixed").map((t) => [t.id, t.fixed_text]));
    if (fixes === typosSource) return;
    typosSource = fixes;
    api.getCues({ fixed: true }).then(
      (fixed) => !signal.aborted && typosSource === fixes && setSpeech(fixed),
      (error) => console.warn("讀取字幕失敗", error),
    );
  }

  function setSpeech(cues) {
    speechCues = cues;
    speechIndex = spanIndex(cues.map((c) => ({ start: c.start_ms, end: c.end_ms, text: c.text })));
    updateSubtitles();
  }

  let titleSettings = project.settings.title_track;
  function updateSubtitles(ms = player.currentMs()) {
    const run = pieceIndex.at(ms);
    let title = "";
    let titleHidden = false;
    if (run) {
      title = run.lines.join("\n");
      titleHidden =
        titleSettings.mode === "first_n" && run.elapsedAtStart + (ms - run.start) >= titleSettings.first_n_ms;
    }
    player.setSubtitles({
      title,
      titleHidden: titleHidden && Boolean(title),
      speech: speechIndex && speechCues.length ? (speechIndex.at(ms)?.text ?? "") : "",
      excluded: shadeIndex.at(ms) ? "此處不在目前輸出中" : "",
    });
  }

  // ---- 色塊與右側面板 ------------------------------------------------------

  function rebuild() {
    const state = store.getState();
    if (!state.project?.cutlist) return;
    titleSettings = state.project.settings.title_track;
    names = nodeNames(state.project.outline);
    refreshCues();
    model = buildModel(state, names, durationMs, overrides);
    itemById = new Map(model.lanes.flatMap((lane) => lane.items.map((x) => [x.id, x])));
    shadeIndex = spanIndex(model.shades);
    pieceIndex = spanIndex(
      titleRuns(model.pieces, state.activeProduct, names, state.project.outline.course, titleSettings),
    );
    layer.setLanes(model.lanes);
    layer.setShades(model.shades);
    layer.setSelection(selectedIds());
    syncOutputControls();
    renderDetail();
    updateSubtitles();
  }

  /** selection 對應到時間軸上的色塊 ID（大綱節點會展開成它的內容段）。 */
  function selectedIds() {
    const ids = store.getState().selection.items.flatMap(({ kind, id }) => {
      if (kind !== "node") return [id];
      return (store.getState().project.cutlist?.segments ?? [])
        .filter((s) => s.item_id === id || s.unit_id === id || s.axis_ids.includes(id))
        .map((s) => s.id);
    });
    return ids;
  }

  function syncOutputControls() {
    const { activeProduct, activeKey, project: current } = store.getState();
    productSelect.value = activeProduct;
    const list =
      activeProduct === "unit_clips" ? current.outline.units : activeProduct === "axis_clips" ? current.outline.axes : null;
    keySelect.hidden = !list;
    if (!list) return;
    const prefix = activeProduct === "unit_clips" ? "unit" : "axis";
    const map = prefix === "unit" ? names.units : names.axes;
    const signature = `${prefix}:${list.map((x) => map.get(x.id)).join("|")}`;
    if (keySelect.dataset.signature !== signature) {
      keySelect.dataset.signature = signature;
      clear(keySelect).append(
        h("option", { value: "" }, prefix === "unit" ? "全部單元" : "全部主軸"),
        ...list.map((x) => h("option", { value: `${prefix}:${x.id}` }, map.get(x.id))),
      );
    }
    keySelect.value = activeKey ?? "";
  }

  function onKeyChange() {
    const { activeProduct } = store.getState();
    store.setActiveProduct(activeProduct, { key: keySelect.value || null, source: "timeline" });
    const [kind, id] = keySelect.value.split(":");
    if (!id) return;
    const first = store
      .getState()
      .project.cutlist.segments.filter((s) => (kind === "unit" ? s.unit_id === id : s.axis_ids.includes(id)))
      .sort((a, b) => effectiveSpan(a).start_ms - effectiveSpan(b).start_ms)[0];
    if (!first) return;
    player.seek(effectiveSpan(first).start_ms);
    reveal(effectiveSpan(first).start_ms, { force: true });
  }

  /** 選取項目的資訊與切點微調。preview 是拖曳中的暫時範圍。 */
  function renderDetail(preview = null) {
    const ids = selectedIds();
    const item = itemById.get(preview?.id ?? ids[0]);
    const snapToggle = h(
      "label",
      { class: "v-timeline-snap", title: "按住 Alt 拖曳可暫時切換" },
      h("input", { type: "checkbox", checked: memory.snap, onchange: (e) => ((memory.snap = e.target.checked), remember()) }),
      "拖曳時吸附到句子邊界",
    );
    if (!item) {
      clear(detail).append(
        h("p", { class: "muted" }, "點色塊或清單列來檢視；拖曳色塊兩端，或用微調按鈕修改切點。"),
        snapToggle,
      );
      return;
    }
    const span = preview?.span ?? { start_ms: item.start, end_ms: item.end };
    const raw = store.find(item.id);
    const kindName = { segment: "內容段", gap: "空檔", removal: "刪除候選", highlight: "精華候選" }[item.kind];
    const edgeRow = (edge, name) => {
      const value = edge === "start" ? span.start_ms : span.end_ms;
      const mid = snapper.isMidCue(value) && value < durationMs;
      const button = (text, label, change) =>
        h(
          "button",
          {
            class: "btn btn-small", type: "button", "aria-label": `${name}點${label}`, title: label,
            dataset: { edge, step: text }, onclick: () => nudge(item.id, edge, change),
          },
          text,
        );
      return h(
        "div",
        { class: "v-timeline-edge" },
        h("span", null, name),
        item.editable
          ? [
              button("◀句", "移到上一個句子邊界", { dir: -1 }),
              button("-1s", "提早 1 秒", { delta: -1000 }),
              button("-0.1s", "提早 0.1 秒", { delta: -100 }),
            ]
          : null,
        h("span", { class: `mono v-timeline-edge-time${mid ? " is-mid-cue" : ""}`, dataset: { edge } }, formatTime(value)),
        item.editable
          ? [
              button("+0.1s", "延後 0.1 秒", { delta: 100 }),
              button("+1s", "延後 1 秒", { delta: 1000 }),
              button("句▶", "移到下一個句子邊界", { dir: 1 }),
            ]
          : null,
        mid ? h("span", { class: "badge badge-danger" }, "切在句中") : null,
      );
    };
    const quote = raw?.removed_text ? `：「${oneLine(raw.removed_text).slice(0, 60)}」` : "";
    const description = item.title.slice(item.id.length + 1) + (item.kind === "removal" ? quote : "");
    clear(detail).append(
      ...[
        h(
          "div",
          { class: "row v-timeline-detail-head" },
          h("span", { class: "badge badge-info mono" }, item.id),
          h("strong", null, kindName),
          h("span", { class: "mono muted" }, `長度 ${formatDuration(span.end_ms - span.start_ms)}`),
          ids.length > 1 ? h("span", { class: "muted" }, `（共選取 ${ids.length} 項）`) : null,
        ),
        h("div", { class: "v-timeline-detail-text", title: description }, description),
        edgeRow("start", "起"),
        edgeRow("end", "終"),
        h(
          "div",
          { class: "row" },
          h("button", { class: "btn btn-small", type: "button", onclick: () => player.playRange(span.start_ms, span.end_ms) }, "播放此段"),
          raw?.user
            ? h("button", { class: "btn btn-small", type: "button", onclick: () => restore(item) }, "還原自動切點")
            : null,
          item.editable ? snapToggle : h("span", { class: "muted" }, "空檔不能調整切點，請在清單決定併入或刪除。"),
        ),
      ],
    );
  }

  // ---- 修改切點 ------------------------------------------------------------

  function nudge(id, edge, { delta, dir }) {
    const item = itemById.get(id);
    if (!item) return;
    const current = overrides.get(id)?.span ?? { start_ms: item.start, end_ms: item.end };
    const from = edge === "start" ? current.start_ms : current.end_ms;
    let value = dir ? snapper.step(from, edge, dir, item.snapMode) : from + delta;
    if (value === null) return;
    value =
      edge === "start"
        ? Math.max(0, Math.min(value, current.end_ms - MIN_SPAN_MS))
        : Math.min(durationMs, Math.max(value, current.start_ms + MIN_SPAN_MS));
    if (value === from) return;
    player.pause();
    player.seek(value);
    reveal(value);
    commit(id, { ...current, [edge === "start" ? "start_ms" : "end_ms"]: value });
  }

  /** 送出新的切點；回應之前先照新值畫，連點微調才會累加。 */
  async function commit(id, span) {
    const token = (overrides.get(id)?.token ?? 0) + 1;
    overrides.set(id, { span, token });
    rebuild();
    const kind = kindOfId(id);
    const request =
      kind === "segment"
        ? store.patchSegment(id, { user: span })
        : kind === "removal"
          ? store.patchRemoval(id, { span })
          : store.patchHighlight(id, { user: span });
    await request;
    if (overrides.get(id)?.token !== token) return;
    overrides.delete(id);
    if (!signal.aborted) rebuild(); // 失敗時回到原本的切點
  }

  function restore(item) {
    overrides.delete(item.id);
    if (item.kind === "segment") store.patchSegment(item.id, { user: null });
    else store.patchHighlight(item.id, { user: null });
  }

  // ---- store 事件 ----------------------------------------------------------

  /** 某個選取 ID 在來源時間軸上的起點（cue、錯字等不在時間軸上的也找得到）。 */
  function startOf(id) {
    if (!id) return undefined;
    if (itemById.has(id)) return itemById.get(id).start;
    const found = store.find(id);
    const target = found?.cue_id ? store.find(found.cue_id) : found;
    return target?.start_ms ?? (target ? effectiveSpan(target)?.start_ms : undefined);
  }

  /** 其他畫面改了選取：捲到那裡並跳播放位置。 */
  function followSelection() {
    const start = startOf(selectedIds()[0]);
    if (start === undefined) return;
    if (!player.isInRange(start)) player.seek(start);
    reveal(start);
  }

  on(EVENTS.PROJECT_CHANGED, rebuild);
  on(EVENTS.ACTIVE_PRODUCT_CHANGED, rebuild);
  on(EVENTS.SELECTION_CHANGED, ({ items, source }) => {
    // 選到精華候選時要多一列；其他情況只換反白
    const needsLane = store.getState().activeProduct === "highlights" || items.some((x) => x.kind === "highlight");
    if (needsLane !== model.lanes.length > 2) rebuild();
    else {
      layer.setSelection(selectedIds());
      renderDetail();
    }
    // 剪輯清單自己會送 player:command，這裡不可以再跳一次
    if (source !== "timeline" && source !== "store" && source !== "cutlist_table") followSelection();
  });
  on(EVENTS.JOB_UPDATE, ({ job }) => {
    if (job.id === peaksJob && job.status === "running") {
      showWaveStatus(`波形計算中… ${Math.round(job.progress * 100)}%`);
    }
  });
  on(EVENTS.PLAYER_COMMAND, ({ command }) => {
    const { type, start_ms: startMs, end_ms: endMs } = command;
    if (type === "toggle") player.toggle();
    else if (type === "pause") player.pause();
    else if (type === "seek" && startMs !== undefined) {
      player.seek(startMs);
      reveal(startMs);
    } else if (type === "play") {
      if (startMs === undefined) player.play();
      else {
        player.playRange(startMs, endMs ?? null);
        reveal(startMs);
      }
    }
  });

  signal.addEventListener("abort", () => {
    const ms = player.currentMs();
    saveView();
    memory.scrollLeft = scroller.scrollLeft;
    memory.selectionKey = store.getState().selection.items.map((x) => x.id).join();
    resizeObserver.disconnect();
    layer.destroy();
    ws.destroy();
    player.destroy();
    store.setPlayhead(ms, { playing: false, source: "timeline" });
  });

  rebuild();
  const play = params?.play;
  if (play) player.playRange(play.start_ms, play.end_ms ?? null);
  else {
    // 離開期間別的畫面換了選取就跳過去，否則回到上次的播放位置
    const selectionKey = store.getState().selection.items.map((x) => x.id).join();
    const selected = startOf(selectedIds()[0]);
    const changed = selected !== undefined && selectionKey !== memory.selectionKey;
    player.seek(changed ? selected : resumeMs || selected || 0);
  }
  loadPeaks();

  // 給自動化測試與效能檢查用
  root.parentElement.timeline = { ws, player, layer, getView, items: () => itemById };
  return handle;
}
