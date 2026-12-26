// 時間軸的區段色塊層（T33）：自己畫 canvas，只畫可見範圍，可容納數千個區段；不用 Regions 外掛。
// 另外提供切點吸附的純函式（和 smartcut/core/snap.py 同一套規則）。
// 色塊、刻度、反白和拖曳控點畫在一張蓋在波形與區段列上的 canvas（pointer-events: none），
// 滑鼠事件掛在外層容器，沒有處理到的（點波形、拖捲軸）照常交給 wavesurfer。
import { h } from "./dom.js";

export const RULER_HEIGHT = 20;
export const LANE_HEIGHT = 24;

const EDGE_TOLERANCE_PX = 5;
const HIT_TOLERANCE_PX = 3;
const DRAG_THRESHOLD_PX = 3;
const AUTOSCROLL_ZONE_PX = 28;
export const MIN_SPAN_MS = 100;
const LABEL_GUTTER = 30; // 左側列名稱的寬度，色塊文字不要被蓋住
const MAX_HANDLES = 20; // 反白超過這個數量（例如清單全選）就只畫底線，不畫控點與波形範圍

// ---------------------------------------------------------------------------
// 切點吸附
// ---------------------------------------------------------------------------

/** 第一個滿足 pred 的索引（pred 在陣列上必須先 false 後 true）。 */
export function firstIndex(list, pred) {
  let lo = 0;
  let hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (pred(list[mid])) hi = mid;
    else lo = mid + 1;
  }
  return lo;
}

/** 時間重疊的 cue 才合併成句子組，相接的各自成組（snap.build_groups）。 */
export function buildGroups(cues) {
  const groups = [];
  for (const cue of [...cues].sort((a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms)) {
    const last = groups[groups.length - 1];
    if (last && cue.start_ms < last.end_ms) last.end_ms = Math.max(last.end_ms, cue.end_ms);
    else groups.push({ start_ms: cue.start_ms, end_ms: cue.end_ms });
  }
  return groups;
}

const unique = (values) => [...new Set(values)].sort((a, b) => a - b);

/**
 * 切點的合法落點。
 * - padded（內容段、精華）：起點＝句首扣前緩衝（不吃進前一句）；終點＝句尾加後緩衝（不超過下一句）。
 *   和後端自動吸附的結果一致。
 * - raw（刪除候選）：任一句的句首或句尾。
 */
export function createSnapper(groups, { preMs = 300, postMs = 500, durationMs }) {
  const starts = unique(
    groups.map((g, i) => Math.min(durationMs, Math.max(g.start_ms - preMs, i ? groups[i - 1].end_ms : 0, 0))),
  );
  const ends = unique(
    groups.map((g, i) => Math.min(g.end_ms + postMs, groups[i + 1]?.start_ms ?? durationMs, durationMs)),
  );
  const raw = unique(groups.flatMap((g) => [g.start_ms, g.end_ms]).map((t) => Math.min(t, durationMs)));
  const points = (edge, mode) => (mode === "raw" ? raw : edge === "start" ? starts : ends);

  return {
    /** 最接近 ms 的合法落點；沒有字幕時原值。 */
    snap(ms, edge, mode = "padded") {
      const list = points(edge, mode);
      const i = firstIndex(list, (t) => t >= ms);
      const a = list[i - 1];
      const b = list[i];
      if (a === undefined) return b ?? ms;
      if (b === undefined) return a;
      return ms - a <= b - ms ? a : b;
    },
    /** 嚴格在 ms 之前（dir<0）或之後（dir>0）的落點；沒有時回傳 null。 */
    step(ms, edge, dir, mode = "padded") {
      const list = points(edge, mode);
      if (dir < 0) return list[firstIndex(list, (t) => t >= ms) - 1] ?? null;
      return list[firstIndex(list, (t) => t > ms)] ?? null;
    },
    /** ms 落在某句中間（不含兩端）。 */
    isMidCue(ms) {
      const g = groups[firstIndex(groups, (x) => x.start_ms >= ms) - 1];
      return Boolean(g) && ms < g.end_ms;
    },
  };
}

// ---------------------------------------------------------------------------
// 色塊層
// ---------------------------------------------------------------------------

/** 依起點排序並建立「到第 i 個為止的最大終點」，可視範圍查詢才能用二分搜尋（區段可能重疊）。 */
function indexLane(lane) {
  const items = [...lane.items].sort((a, b) => a.start - b.start || a.end - b.end);
  const maxEnd = new Float64Array(items.length);
  let max = 0;
  for (let i = 0; i < items.length; i += 1) {
    max = Math.max(max, items[i].end);
    maxEnd[i] = max;
  }
  return { ...lane, items, maxEnd };
}

/** 和 [t0, t1) 有交集的項目。 */
function visibleItems(lane, t0, t1) {
  const out = [];
  for (let i = firstIndex(lane.maxEnd, (end) => end > t0); i < lane.items.length; i += 1) {
    const item = lane.items[i];
    if (item.start >= t1) break;
    if (item.end > t0) out.push(item);
  }
  return out;
}

const TICK_STEPS_MS = [
  100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 900000, 1800000, 3600000,
];

function tickLabel(ms, step) {
  const total = Math.floor(ms / 1000);
  const hours = Math.floor(total / 3600);
  const mm = String(Math.floor(total / 60) % 60).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  const fraction = step < 1000 ? `.${Math.floor((ms % 1000) / 100)}` : "";
  return `${hours ? `${hours}:` : ""}${mm}:${ss}${fraction}`;
}

/**
 * @param {object} options
 * @param {HTMLElement} options.host 包住波形與區段列的容器（position: relative）。
 * @param {number} options.waveHeight 波形區高度（含捲軸），位在刻度列下方。
 * @param {() => {scrollLeft: number, pxPerMs: number, durationMs: number}} options.getView
 * @param {(left: number) => void} options.setScroll
 * @param {(item: object) => void} options.onSelect 點了色塊。
 * @param {(ms: number) => void} options.onSeek 點了刻度列或區段列空白處。
 * @param {(item: object) => void} options.onPlay 雙擊色塊。
 * @param {(item: object, edge: "start"|"end", ms: number, invertSnap: boolean) => number} options.resolveEdge
 *   拖曳中的時間 → 實際切點（吸附在這裡做）。
 * @param {(item: object, edge: "start"|"end", span: {start_ms, end_ms}) => void} options.onPreview
 * @param {(item: object, span: {start_ms, end_ms}) => void} options.onCommit 放開滑鼠且切點有變。
 * @param {() => void} options.onCancel 拖曳取消（Escape）。
 * @param {AbortSignal} options.signal
 */
export function createSegmentLayer(options) {
  const { host, waveHeight, getView, setScroll, signal } = options;
  const canvas = h("canvas", { class: "v-timeline-overlay", "aria-hidden": "true" });
  const tooltip = h("div", { class: "v-timeline-tooltip mono", hidden: true });
  const lanesEl = h("div", { class: "v-timeline-lanes" });
  host.append(lanesEl, canvas, tooltip);
  const g = canvas.getContext("2d");
  const css = getComputedStyle(document.documentElement);
  const color = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const theme = {
    keep: color("--seg-keep", "#7aa7e8"),
    delete: color("--seg-delete", "#c5c9d1"),
    pending: color("--seg-pending", "#c49be8"),
    gap: color("--seg-gap", "#f0c36a"),
    highlight: color("--seg-highlight", "#6cc39a"),
    text: color("--color-text", "#1c2330"),
    muted: color("--color-muted", "#667085"),
    border: color("--color-border", "#d5d9e0"),
    primary: color("--color-primary", "#2457c5"),
    danger: color("--color-danger", "#b3261e"),
    font: color("--font", "sans-serif"),
  };

  let lanes = [];
  let shades = { items: [] , maxEnd: new Float64Array(0) };
  let selected = new Set();
  let laneOf = new Map(); // id → 第幾列
  let drag = null;
  let frame = 0;
  let width = 0;
  let suppressClick = false;
  /** 最近一次繪製的耗時（效能檢查用）。 */
  const stats = { draws: 0, lastMs: 0, maxMs: 0, items: 0 };

  const laneTop = () => RULER_HEIGHT + waveHeight;
  const height = () => laneTop() + lanes.length * LANE_HEIGHT;
  const spanOf = (item) => (drag?.moved && drag.item.id === item.id ? drag : item);

  function setLanes(next) {
    lanes = next.map(indexLane);
    laneOf = new Map(lanes.flatMap((lane, i) => lane.items.map((item) => [item.id, i])));
    lanesEl.style.height = `${lanes.length * LANE_HEIGHT}px`;
    requestDraw();
  }

  /** 波形上要塗灰（目前輸出會剪掉）的範圍。 */
  function setShades(spans) {
    shades = indexLane({ items: spans });
    requestDraw();
  }

  function setSelection(ids) {
    selected = new Set(ids);
    requestDraw();
  }

  function requestDraw() {
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function resize() {
    const dpr = window.devicePixelRatio || 1;
    width = host.clientWidth;
    const h2 = height();
    const w = Math.round(width * dpr);
    const hh = Math.round(h2 * dpr);
    if (canvas.width !== w || canvas.height !== hh) {
      canvas.width = w;
      canvas.height = hh;
      canvas.style.width = `${width}px`;
      canvas.style.height = `${h2}px`;
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, width, h2);
  }

  function drawRuler({ scrollLeft, pxPerMs, durationMs }) {
    const step = TICK_STEPS_MS.find((s) => s * pxPerMs >= 90) ?? TICK_STEPS_MS[TICK_STEPS_MS.length - 1];
    const minor = step / 5;
    const t0 = scrollLeft / pxPerMs;
    const t1 = Math.min(durationMs, (scrollLeft + width) / pxPerMs);
    g.fillStyle = theme.muted;
    g.font = `11px ${theme.font}`;
    g.textBaseline = "middle";
    for (let i = Math.max(0, Math.floor(t0 / step) * 5 - 5); i * minor <= t1; i += 1) {
      const t = i * minor;
      const x = Math.round(t * pxPerMs - scrollLeft) + 0.5;
      const major = i % 5 === 0;
      g.fillRect(x, major ? RULER_HEIGHT - 10 : RULER_HEIGHT - 4, 1, major ? 10 : 4);
      if (major) g.fillText(tickLabel(t, step), x + 3, 7);
    }
    g.fillStyle = theme.border;
    g.fillRect(0, RULER_HEIGHT - 1, width, 1);
  }

  function drawShades({ scrollLeft, pxPerMs }) {
    const t0 = scrollLeft / pxPerMs;
    const t1 = (scrollLeft + width) / pxPerMs;
    g.fillStyle = "rgb(120 126 140 / 0.22)";
    let lastRight = -1;
    for (const span of visibleItems(shades, t0, t1)) {
      let x0 = Math.max(0, span.start * pxPerMs - scrollLeft);
      const x1 = Math.min(width, span.end * pxPerMs - scrollLeft);
      x0 = Math.max(x0, lastRight); // 重疊的半透明區塊不要越疊越黑
      if (x1 - x0 < 0.5) continue;
      g.fillRect(x0, RULER_HEIGHT, x1 - x0, waveHeight);
      lastRight = x1;
    }
  }

  function drawItem(item, y, view) {
    const span = spanOf(item);
    const x0 = span.start * view.pxPerMs - view.scrollLeft;
    const x1 = span.end * view.pxPerMs - view.scrollLeft;
    const left = Math.max(-2, x0);
    const w = Math.max(1, Math.min(width + 2, x1) - left);
    const top = y + 3;
    const h2 = LANE_HEIGHT - 6;
    g.globalAlpha = item.dim ? 0.3 : 1;
    if (item.fill) {
      g.fillStyle = theme[item.fill];
      g.fillRect(left, top, w >= 4 ? w - 1 : w, h2);
    }
    if (item.stroke && w >= 3) {
      g.strokeStyle = theme[item.stroke];
      g.lineWidth = 1.5;
      g.strokeRect(left + 0.75, top + 0.75, w - 2.5, h2 - 1.5);
    }
    if (item.warn && w >= 3) {
      g.fillStyle = theme.danger;
      g.fillRect(left, top + h2 - 3, w - 1, 3);
    }
    if (w > 34 && item.label) {
      g.save();
      g.beginPath();
      g.rect(left, top, w - 3, h2);
      g.clip();
      g.fillStyle = theme.text;
      g.fillText(item.label, Math.max(left, LABEL_GUTTER) + 4, y + LANE_HEIGHT / 2 + 0.5);
      g.restore();
    }
    g.globalAlpha = 1;
  }

  function drawLanes(view) {
    const t0 = view.scrollLeft / view.pxPerMs;
    const t1 = (view.scrollLeft + width) / view.pxPerMs;
    let count = 0;
    lanes.forEach((lane, i) => {
      const y = laneTop() + i * LANE_HEIGHT;
      g.fillStyle = i % 2 ? "rgb(0 0 0 / 0.035)" : "rgb(0 0 0 / 0.015)";
      g.fillRect(0, y, width, LANE_HEIGHT);
      g.font = `11px ${theme.font}`;
      g.textBaseline = "middle";
      let lastPixel = -1;
      let lastStyle = "";
      for (const item of visibleItems(lane, t0, t1)) {
        // 縮到很小時，同一個像素上同樣式的色塊只畫一次
        const pixel = Math.floor(item.start * view.pxPerMs - view.scrollLeft);
        if ((item.end - item.start) * view.pxPerMs < 1) {
          const style = `${item.fill}${item.stroke}${item.dim}`;
          if (pixel === lastPixel && style === lastStyle) continue;
          lastPixel = pixel;
          lastStyle = style;
        }
        count += 1;
        drawItem(item, y, view);
      }
      g.fillStyle = "rgb(255 255 255 / 0.85)";
      g.fillRect(0, y + 5, LABEL_GUTTER, LANE_HEIGHT - 10);
      g.fillStyle = theme.muted;
      g.fillText(lane.label, 3, y + LANE_HEIGHT / 2 + 0.5);
    });
    stats.items = count;
  }

  /** 反白項目：波形上的範圍、兩端的線與拖曳控點。只處理看得到的，清單全選幾千列也不會卡。 */
  function drawSelection({ scrollLeft, pxPerMs }) {
    if (!selected.size) return;
    const many = selected.size > MAX_HANDLES;
    const t0 = (scrollLeft - 10) / pxPerMs;
    const t1 = (scrollLeft + width + 10) / pxPerMs;
    lanes.forEach((lane, i) => {
      const y = laneTop() + i * LANE_HEIGHT;
      const list = visibleItems(lane, t0, t1).filter((item) => selected.has(item.id));
      // 拖曳中的項目原本的範圍可能已捲出畫面，預覽仍要畫
      if (drag?.moved && laneOf.get(drag.item.id) === i && !list.some((x) => x.id === drag.item.id)) {
        list.push(drag.item);
      }
      for (const item of list) {
        const span = spanOf(item);
        const x0 = span.start * pxPerMs - scrollLeft;
        const x1 = span.end * pxPerMs - scrollLeft;
        if (many) {
          g.fillStyle = theme.primary;
          g.fillRect(x0, y + LANE_HEIGHT - 4, Math.max(1, x1 - x0), 3);
          continue;
        }
        g.fillStyle = "rgb(36 87 197 / 0.14)";
        g.fillRect(Math.max(0, x0), RULER_HEIGHT, Math.min(width, x1) - Math.max(0, x0), waveHeight);
        g.strokeStyle = theme.primary;
        g.lineWidth = 2;
        g.strokeRect(x0, y + 2, Math.max(2, x1 - x0), LANE_HEIGHT - 4);
        if (!item.editable) continue;
        g.fillStyle = theme.primary;
        for (const x of [x0, x1]) {
          g.fillRect(x - 1, RULER_HEIGHT, 2, waveHeight);
          g.fillRect(x - 4, RULER_HEIGHT, 8, 14);
          g.fillRect(x - 3, y + 2, 6, LANE_HEIGHT - 4);
        }
      }
    });
  }

  function draw() {
    cancelAnimationFrame(frame);
    frame = 0;
    const started = performance.now();
    resize();
    const view = getView();
    if (width > 0 && view.pxPerMs > 0) {
      drawRuler(view);
      drawShades(view);
      drawLanes(view);
      drawSelection(view);
    }
    stats.draws += 1;
    stats.lastMs = performance.now() - started;
    stats.maxMs = Math.max(stats.maxMs, stats.lastMs);
  }

  // ---- 滑鼠 ----------------------------------------------------------------

  function locate(event) {
    const rect = host.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    const view = getView();
    const ms = Math.max(0, Math.min(view.durationMs, (view.scrollLeft + x) / view.pxPerMs));
    const laneIndex = y >= laneTop() ? Math.floor((y - laneTop()) / LANE_HEIGHT) : -1;
    return { x, y, ms, view, laneIndex };
  }

  /** 滑鼠下的控點或色塊。 */
  function hitTest({ x, y, view, laneIndex }) {
    const toX = (ms) => ms * view.pxPerMs - view.scrollLeft;
    const edgeOf = (item, tolerance) => {
      const d0 = Math.abs(x - toX(item.start));
      const d1 = Math.abs(x - toX(item.end));
      if (Math.min(d0, d1) > tolerance) return null;
      return d0 < d1 ? "start" : "end";
    };
    // 反白項目的控點優先；波形區只有反白項目可以拖（下緣留給 wavesurfer 的捲軸）
    const inWave = y >= RULER_HEIGHT && y < laneTop() - 14;
    const at = (view.scrollLeft + x) / view.pxPerMs;
    const reach = (EDGE_TOLERANCE_PX + 1) / view.pxPerMs;
    const pool = inWave ? (selected.size <= MAX_HANDLES ? lanes : []) : lanes[laneIndex] ? [lanes[laneIndex]] : [];
    for (const candidate of pool) {
      for (const item of visibleItems(candidate, at - reach, at + reach)) {
        if (!selected.has(item.id) || !item.editable) continue;
        const edge = edgeOf(item, EDGE_TOLERANCE_PX + 1);
        if (edge) return { item, edge };
      }
    }
    const lane = lanes[laneIndex];
    if (!lane) return null;
    const tolerance = HIT_TOLERANCE_PX / view.pxPerMs;
    const found = visibleItems(lane, at - tolerance, at + tolerance);
    if (!found.length) return null;
    // 取最接近的；都包含滑鼠位置時取最短的（比較難點到）
    const distance = (item) => Math.max(item.start - at, at - item.end, 0);
    found.sort((a, b) => distance(a) - distance(b) || a.end - a.start - (b.end - b.start));
    const item = found[0];
    const wide = (item.end - item.start) * view.pxPerMs >= 14;
    return { item, edge: item.editable && wide ? edgeOf(item, EDGE_TOLERANCE_PX) : null };
  }

  function showTooltip(x, y, text) {
    tooltip.textContent = text;
    tooltip.hidden = false;
    tooltip.style.transform = `translate(${Math.max(0, Math.min(x + 10, width - 110))}px, ${y}px)`;
  }

  function moveDrag(clientX, invert) {
    const rect = host.getBoundingClientRect();
    const x = clientX - rect.left;
    const view = getView();
    const raw = Math.max(0, Math.min(view.durationMs, (view.scrollLeft + x) / view.pxPerMs));
    const ms = options.resolveEdge(drag.item, drag.edge, raw, invert);
    const start = drag.edge === "start" ? ms : drag.start;
    const end = drag.edge === "end" ? ms : drag.end;
    if (end - start < MIN_SPAN_MS) return;
    if (start === drag.start && end === drag.end) return;
    drag.start = start;
    drag.end = end;
    requestDraw();
    showTooltip(x, RULER_HEIGHT + 18, new Date(ms).toISOString().slice(11, 23));
    options.onPreview(drag.item, drag.edge, { start_ms: start, end_ms: end });
  }

  /** 拖到左右邊緣時自動捲動。 */
  function autoScroll() {
    if (!drag) return;
    drag.scroller = requestAnimationFrame(autoScroll);
    if (!drag.moved) return;
    const rect = host.getBoundingClientRect();
    const x = drag.clientX - rect.left;
    const speed =
      x < AUTOSCROLL_ZONE_PX ? x - AUTOSCROLL_ZONE_PX : x > rect.width - AUTOSCROLL_ZONE_PX
        ? x - (rect.width - AUTOSCROLL_ZONE_PX)
        : 0;
    if (!speed) return;
    setScroll(getView().scrollLeft + Math.max(-30, Math.min(30, speed)));
    moveDrag(drag.clientX, drag.invert);
  }

  function endDrag(commit) {
    if (!drag) return;
    const { item, start, end, moved, scroller } = drag;
    cancelAnimationFrame(scroller);
    drag = null;
    tooltip.hidden = true;
    requestDraw();
    if (!moved) return;
    if (commit && (start !== item.start || end !== item.end)) options.onCommit(item, { start_ms: start, end_ms: end });
    else options.onCancel();
  }

  host.addEventListener(
    "pointerdown",
    (event) => {
      if (event.button !== 0) return;
      suppressClick = false;
      const at = locate(event);
      const hit = hitTest(at);
      if (hit?.edge) {
        event.preventDefault();
        event.stopPropagation();
        suppressClick = true;
        drag = {
          item: hit.item, edge: hit.edge, start: hit.item.start, end: hit.item.end,
          x: event.clientX, clientX: event.clientX, invert: event.altKey, moved: false,
          inLane: at.laneIndex >= 0,
        };
        host.setPointerCapture(event.pointerId);
        autoScroll();
      } else if (at.laneIndex >= 0) {
        event.preventDefault();
        if (hit) options.onSelect(hit.item);
        else options.onSeek(at.ms);
      } else if (at.y < RULER_HEIGHT) {
        event.preventDefault();
        options.onSeek(at.ms);
      }
    },
    { signal, capture: true },
  );

  host.addEventListener(
    "pointermove",
    (event) => {
      if (drag) {
        drag.clientX = event.clientX;
        drag.invert = event.altKey;
        if (!drag.moved && Math.abs(event.clientX - drag.x) < DRAG_THRESHOLD_PX) return;
        drag.moved = true;
        moveDrag(event.clientX, event.altKey);
        return;
      }
      const at = locate(event);
      const hit = hitTest(at);
      host.style.cursor = hit?.edge ? "ew-resize" : hit ? "pointer" : "";
      if (hit && at.laneIndex >= 0 && hit.item.title) showTooltip(at.x, laneTop() - 22, hit.item.title);
      else tooltip.hidden = true;
    },
    { signal },
  );

  host.addEventListener(
    "pointerup",
    () => {
      // 在控點上按一下但沒有拖曳：當作點選色塊
      if (drag && !drag.moved && drag.inLane) options.onSelect(drag.item);
      endDrag(true);
    },
    { signal },
  );
  host.addEventListener("pointercancel", () => endDrag(false), { signal });
  host.addEventListener("pointerleave", () => !drag && (tooltip.hidden = true), { signal });
  host.addEventListener(
    "click",
    (event) => {
      if (!suppressClick) return;
      suppressClick = false;
      event.stopPropagation(); // 拖完控點不要讓波形跟著跳轉
    },
    { signal, capture: true },
  );
  host.addEventListener(
    "dblclick",
    (event) => {
      const at = locate(event);
      const hit = at.laneIndex >= 0 ? hitTest(at) : null;
      if (hit) options.onPlay(hit.item);
    },
    { signal },
  );
  window.addEventListener("keydown", (event) => event.key === "Escape" && drag && endDrag(false), { signal });

  const observer = new ResizeObserver(requestDraw);
  observer.observe(host);

  return {
    setLanes,
    setShades,
    setSelection,
    requestDraw,
    draw,
    stats,
    isDragging: () => Boolean(drag),
    destroy() {
      cancelAnimationFrame(frame);
      if (drag) cancelAnimationFrame(drag.scroller);
      drag = null;
      observer.disconnect();
    },
  };
}
