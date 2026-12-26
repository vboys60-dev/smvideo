// 字幕畫面（T36）：字軌一（課程標題）的層級與顯示方式、字軌二（口語逐字稿）的錯字候選、
// 輸出格式、預覽。設定一律透過 store 寫回 API（updateSettings／updateOutputs／patchTypo），
// 畫面不直接呼叫 api。
// 使用者決定字幕不封裝進 mp4：外掛 SRT 一定輸出（唯讀勾選），ASS 可選，沒有「嵌入 mp4」選項。
import { h, clear } from "../../components/dom.js";
import { openModal } from "../../components/modal.js";
import { toast } from "../../components/toast.js";
import { EVENTS, PRODUCTS, PRODUCT_LABELS, effectiveSpan } from "../store.js";
import { formatSpan, formatTime } from "../util/time.js";

export const styles = ["css/views/subtitles.css"];

const TITLE_LEVELS = [
  { id: "course", label: "課程名稱＋日期（開頭）" },
  { id: "axis", label: "學習主軸" },
  { id: "unit", label: "單元" },
  { id: "item", label: "細項" },
];

const TYPO_FILTERS = [
  { id: "pending", label: "待處理" },
  { id: "fixed", label: "已修正" },
  { id: "ignored", label: "略過" },
  { id: "all", label: "全部" },
];

const SOURCE_LABELS = { dict: "詞庫", outline_near: "大綱近似", llm: "LLM 建議" };
const MAX_FIRST_N_SECONDS = 3600;

// 以下狀態跨分頁保留（切到別的分頁再回來仍然一樣）。
let typoFilter = "pending";
let advancedOpen = false;
let previewProduct = "unit_clips";
let previewSegmentId = null;
// 送出中的錯字決定：立即顯示在表格上，store 回應後移除（失敗時自動還原）。
const overlay = new Map(); // typo ID -> { decision, fixed_text }
const busy = new Set(); // 送出中的錯字 ID（按鈕暫時停用）

export function mount(el, ctx) {
  const sections = {
    title: h("section", { class: "panel v-subtitles-section" }),
    typos: h("section", { class: "panel v-subtitles-section" }),
    outputs: h("section", { class: "panel v-subtitles-section" }),
    preview: h("section", { class: "panel v-subtitles-section" }),
  };
  el.append(
    h("div", { class: "v-subtitles-body stack" }, sections.title, sections.typos, sections.outputs, sections.preview),
  );

  const renderAll = () => {
    if (!ctx.store.getState().project) return;
    renderTitle(sections.title, ctx);
    renderTypos(sections.typos, ctx);
    renderOutputs(sections.outputs, ctx);
    renderPreview(sections.preview, ctx);
  };
  ctx.subscribe(EVENTS.PROJECT_LOADED, renderAll);
  ctx.subscribe(EVENTS.PROJECT_CHANGED, renderAll);
  renderAll();
}

export function unmount() {}

// ---- 字軌一：課程標題 -------------------------------------------------------

function renderTitle(box, ctx) {
  clear(box);
  const track = ctx.store.getState().project.settings.title_track;
  const saveTrack = (mutate) => ctx.store.updateSettings((draft) => mutate(draft.title_track));

  const levelBox = ({ id, label }) =>
    h(
      "label",
      { class: "v-subtitles-check" },
      h("input", {
        type: "checkbox",
        checked: track.levels.includes(id),
        onchange: (event) => {
          const current = ctx.store.getState().project.settings.title_track.levels;
          const checked = event.target.checked;
          const next = TITLE_LEVELS.map((x) => x.id).filter((x) => (x === id ? checked : current.includes(x)));
          if (next.length === 0) {
            event.target.checked = true;
            toast("字軌一至少要保留一個層級", { type: "warn" });
            return;
          }
          saveTrack((t) => {
            t.levels = next;
          });
        },
      }),
      label,
    );

  const isPersist = track.mode === "persist";
  const seconds = Math.round(track.first_n_ms / 1000);
  const secondsInput = h("input", {
    type: "number",
    class: "input v-subtitles-seconds",
    min: 1,
    max: MAX_FIRST_N_SECONDS,
    step: 1,
    value: seconds,
    disabled: isPersist,
    "aria-label": "顯示秒數",
    onchange: (event) => {
      const n = Number(event.target.value);
      if (!Number.isInteger(n) || n < 1 || n > MAX_FIRST_N_SECONDS) {
        event.target.value = seconds;
        toast(`顯示秒數請輸入 1 到 ${MAX_FIRST_N_SECONDS} 的整數`, { type: "error" });
        return;
      }
      saveTrack((t) => {
        t.first_n_ms = n * 1000;
      });
    },
  });

  box.append(
    h("h2", { class: "v-subtitles-heading" }, "字軌一「課程標題」"),
    h(
      "div",
      { class: "row" },
      h("span", { class: "v-subtitles-key" }, "顯示層級"),
      TITLE_LEVELS.map(levelBox),
    ),
    h(
      "div",
      { class: "row" },
      h("span", { class: "v-subtitles-key" }, "顯示方式"),
      h(
        "label",
        { class: "v-subtitles-check" },
        h("input", {
          type: "radio",
          name: "v-subtitles-title-mode",
          value: "persist",
          checked: isPersist,
          onchange: () =>
            saveTrack((t) => {
              t.mode = "persist";
            }),
        }),
        "整段持續",
      ),
      h(
        "label",
        { class: "v-subtitles-check" },
        h("input", {
          type: "radio",
          name: "v-subtitles-title-mode",
          value: "first_n",
          checked: !isPersist,
          onchange: () =>
            saveTrack((t) => {
              t.mode = "first_n";
            }),
        }),
        "段落開始時顯示",
        secondsInput,
        "秒",
      ),
    ),
    h("p", { class: "muted v-subtitles-hint" }, "※ 主軸短片一律顯示「主軸＋當下原單元」（需求 6.1），不受上面的勾選影響。"),
  );
}

// ---- 字軌二：錯字候選 -------------------------------------------------------

function renderTypos(box, ctx) {
  clear(box);
  const { project, cues } = ctx.store.getState();
  const cueById = new Map(cues.map((c) => [c.id, c]));
  const all = (project.typos ?? []).map((t) => (overlay.has(t.id) ? { ...t, ...overlay.get(t.id) } : t));
  const pendingCount = all.filter((t) => t.decision === "pending").length;
  const shown = all
    .filter((t) => typoFilter === "all" || t.decision === typoFilter)
    .sort((a, b) => (cueById.get(a.cue_id)?.start_ms ?? 0) - (cueById.get(b.cue_id)?.start_ms ?? 0));
  const refresh = () => renderTypos(box, ctx);

  const filter = h(
    "select",
    {
      "aria-label": "篩選錯字狀態",
      onchange: (event) => {
        typoFilter = event.target.value;
        refresh();
      },
    },
    TYPO_FILTERS.map((f) => h("option", { value: f.id }, f.label)),
  );
  filter.value = typoFilter;

  let body;
  if (all.length === 0) {
    body = h("p", { class: "muted" }, "目前沒有錯字候選。分析後會列在這裡。");
  } else if (shown.length === 0) {
    const label = TYPO_FILTERS.find((f) => f.id === typoFilter)?.label;
    body = h("p", { class: "muted" }, `沒有符合「${label}」的錯字候選。`);
  } else {
    body = h(
      "table",
      { class: "table v-subtitles-table" },
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          ["句號", "時間", "原文片段", "建議", "來源", "狀態", "動作"].map((text) => h("th", {}, text)),
        ),
      ),
      h(
        "tbody",
        {},
        shown.map((t) => typoRow(t, cueById.get(t.cue_id), ctx, refresh)),
      ),
    );
  }

  box.append(
    h(
      "div",
      { class: "row v-subtitles-typo-head" },
      h(
        "h2",
        { class: "v-subtitles-heading" },
        "字軌二「口語逐字稿」錯字候選",
        h("span", { class: "muted" }, `（待處理 ${pendingCount}／共 ${all.length}）`),
      ),
      h("span", { class: "grow" }),
      h("label", { class: "v-subtitles-key" }, "篩選 ", filter),
    ),
    ...[typoSuggestions(cueById, ctx, refresh), body].filter(Boolean),
  );
}

/** LLM 分析提出、還沒處理的錯字建議（其他種類的建議在「大綱與選用」分頁）。 */
function typoSuggestions(cueById, ctx, refresh) {
  const { project } = ctx.store.getState();
  const open = project.suggestions.filter((s) => s.task === "typo" && s.status === "open");
  if (!open.length) return null;

  const row = (s) => {
    // 目標是既有的錯字候選（T…）時，位置可能只寫在候選上；否則目標是字幕（C…）
    const typo = project.typos.find((t) => t.id === s.target_id);
    const at = { ...typo, ...s.payload };
    const cue = cueById.get(typo?.cue_id ?? s.target_id);
    const isBusy = busy.has(s.id);
    const act = (label, run, className = "") =>
      h(
        "button",
        {
          type: "button",
          class: `btn btn-small ${className}`,
          disabled: isBusy,
          onclick: async () => {
            busy.add(s.id);
            refresh();
            await run(s.id);
            busy.delete(s.id);
            if (!ctx.signal.aborted) refresh();
          },
        },
        label,
      );
    return h(
      "tr",
      { class: "v-subtitles-suggestion", dataset: { suggestion: s.id } },
      h("td", { class: "mono" }, cue?.id ?? s.target_id),
      h("td", {}, cueTime(cue, ctx)),
      h("td", {}, contextNode(cue, at)),
      h("td", { class: "mono" }, at.suggestion ?? "（只標記，沒有建議字）"),
      h("td", {}, s.payload.reason ?? ""),
      h(
        "td",
        {},
        h(
          "div",
          { class: "row v-subtitles-actions" },
          act("接受", ctx.store.acceptSuggestion, "btn-primary"),
          act("拒絕", ctx.store.rejectSuggestion),
        ),
      ),
    );
  };
  return h(
    "div",
    { class: "v-subtitles-suggestions" },
    h("h3", {}, `LLM 錯字建議（待處理 ${open.length}）`),
    h(
      "table",
      { class: "table v-subtitles-table" },
      h("thead", {}, h("tr", {}, ["句號", "時間", "原文片段", "建議", "理由", "動作"].map((t) => h("th", {}, t)))),
      h("tbody", {}, open.map(row)),
    ),
  );
}

/** 時間欄：點了跳到時間軸看這句。 */
function cueTime(cue, ctx) {
  if (!cue) return h("span", { class: "muted" }, "--");
  return h(
    "button",
    {
      type: "button",
      class: "v-subtitles-btn-link mono",
      title: "在時間軸查看這句",
      onclick: () => jumpToCue(cue, ctx),
    },
    formatTime(cue.start_ms, { digits: 0 }),
  );
}

function typoRow(t, cue, ctx, refresh) {
  const hasSuggestion = Boolean(t.suggestion) && t.suggestion !== t.original;
  const dictText = t.fixed_text ?? t.suggestion;
  const canAddToDict = Boolean(dictText) && dictText !== t.original;
  const isBusy = busy.has(t.id);
  const act = (label, onclick, { disabled = false, title = "" } = {}) =>
    h("button", { type: "button", class: "btn btn-small", disabled: isBusy || disabled, title, onclick }, label);

  const actions = h(
    "div",
    { class: "row v-subtitles-actions" },
    act("改成建議", () => decideTypo(t, { decision: "fixed", fixed_text: t.suggestion }, ctx, refresh), {
      disabled: !hasSuggestion,
      title: hasSuggestion ? "" : "沒有可用的建議",
    }),
    act("自行輸入…", () => typeOwn(t, ctx, refresh)),
    act("略過", () => decideTypo(t, { decision: "ignored", fixed_text: null }, ctx, refresh)),
    act("加入詞庫", () => decideTypo(t, { decision: "fixed", fixed_text: dictText, add_to_dict: true }, ctx, refresh), {
      disabled: !canAddToDict,
      title: canAddToDict ? `把「${t.original}→${dictText}」加入錯字詞庫，並套用` : "沒有可用的建議",
    }),
    t.decision !== "pending"
      ? act("還原待處理", () => decideTypo(t, { decision: "pending", fixed_text: null }, ctx, refresh))
      : null,
  );

  return h(
    "tr",
    { class: `v-subtitles-row v-subtitles-row-${t.decision}` },
    h("td", { class: "mono" }, t.cue_id),
    h("td", {}, cueTime(cue, ctx)),
    h("td", {}, contextNode(cue, t)),
    h("td", { class: "mono" }, t.suggestion ?? "—"),
    h("td", { title: t.reason }, SOURCE_LABELS[t.source] ?? t.source),
    h("td", {}, statusNode(t)),
    h("td", {}, actions),
  );
}

/** 原文前後各 12 個字，原文以 mark 標示。字元以 code point 計算，和後端的 Python 索引一致。 */
function contextNode(cue, t) {
  if (!cue) return h("span", { class: "muted" }, "（找不到這句字幕）");
  const chars = Array.from(cue.text);
  const from = Math.max(0, t.char_start - 12);
  const to = Math.min(chars.length, t.char_end + 12);
  const hit = chars.slice(t.char_start, t.char_end).join("");
  const changed = hit !== t.original;
  return h(
    "div",
    { class: "v-subtitles-ctx" },
    from > 0 ? "…" : "",
    chars.slice(from, t.char_start).join(""),
    h("mark", { class: "v-subtitles-hit" }, hit),
    chars.slice(t.char_end, to).join(""),
    to < chars.length ? "…" : "",
    changed ? h("div", { class: "badge badge-warn" }, "原文已變，輸出時會略過") : null,
  );
}

function statusNode(t) {
  if (t.decision === "fixed") {
    return h("div", {}, h("span", { class: "badge badge-ok" }, "已修正"), h("div", { class: "mono" }, `→ ${t.fixed_text ?? t.original}`));
  }
  if (t.decision === "ignored") return h("span", { class: "badge" }, "略過");
  return h("span", { class: "badge badge-pending" }, "待處理");
}

async function decideTypo(t, patch, ctx, refresh) {
  overlay.set(t.id, { decision: patch.decision, fixed_text: patch.fixed_text ?? null });
  busy.add(t.id);
  refresh();
  try {
    await ctx.store.patchTypo(t.id, patch);
  } finally {
    overlay.delete(t.id);
    busy.delete(t.id);
    if (!ctx.signal.aborted) refresh();
  }
}

async function typeOwn(t, ctx, refresh) {
  const input = h("input", {
    type: "text",
    class: "input grow",
    value: t.fixed_text ?? t.suggestion ?? t.original,
    maxlength: 200,
    "aria-label": "修正後的文字",
  });
  const hint = h("p", { class: "v-subtitles-error", role: "alert" });
  const { result } = openModal({
    title: "自行輸入修正文字",
    signal: ctx.signal,
    body: h(
      "div",
      { class: "stack" },
      h("p", {}, "原文：", h("span", { class: "mono" }, t.original)),
      input,
      hint,
    ),
    actions: [
      { label: "取消", value: null },
      {
        label: "套用",
        value: true,
        primary: true,
        onClick: () => {
          if (input.value.trim()) return true;
          input.classList.add("is-invalid");
          hint.textContent = "請輸入修正後的文字。";
          return false;
        },
      },
    ],
  });
  input.focus();
  if ((await result) !== true) return;
  await decideTypo(t, { decision: "fixed", fixed_text: input.value.trim() }, ctx, refresh);
}

// ---- 輸出格式 ---------------------------------------------------------------

function renderOutputs(box, ctx) {
  clear(box);
  const out = ctx.store.getState().project.outputs;
  const saveOutputs = (mutate) => ctx.store.updateOutputs((draft) => mutate(draft));

  box.append(
    h("h2", { class: "v-subtitles-heading" }, "輸出格式"),
    h(
      "ul",
      { class: "v-subtitles-formats" },
      h(
        "li",
        {},
        h(
          "label",
          { class: "v-subtitles-check" },
          h("input", { type: "checkbox", checked: true, disabled: true, "aria-describedby": "v-subtitles-srt-note" }),
          "外掛 SRT（必選）",
        ),
        h(
          "p",
          { id: "v-subtitles-srt-note", class: "muted" },
          "輸出 ",
          h("span", { class: "mono" }, "<檔名>.標題.srt"),
          "（字軌一）與 ",
          h("span", { class: "mono" }, "<檔名>.逐字.srt"),
          "（字軌二）。字幕不封裝進 mp4，影片只含影音。",
        ),
      ),
      h(
        "li",
        {},
        h(
          "label",
          { class: "v-subtitles-check" },
          h("input", {
            type: "checkbox",
            checked: out.ass,
            onchange: (event) => {
              const checked = event.target.checked;
              saveOutputs((d) => {
                d.ass = checked;
              });
            },
          }),
          "ASS（標題在上、逐字在下）",
        ),
        h(
          "p",
          { class: "muted" },
          "輸出 ",
          h("span", { class: "mono" }, "<檔名>.ass"),
          "：同一個檔案內兩種樣式，標題在畫面上方，逐字在下方。",
        ),
      ),
    ),
    h(
      "details",
      {
        class: "v-subtitles-advanced",
        open: advancedOpen,
        ontoggle: (event) => {
          advancedOpen = event.target.open;
        },
      },
      h("summary", {}, "進階：SRT 格式"),
      h(
        "label",
        { class: "v-subtitles-check" },
        h("input", {
          type: "checkbox",
          checked: out.srt_crlf,
          onchange: (event) => {
            const checked = event.target.checked;
            saveOutputs((d) => {
              d.srt_crlf = checked;
            });
          },
        }),
        "使用 CRLF 換行（預設）",
      ),
      h(
        "label",
        { class: "v-subtitles-check" },
        h("input", {
          type: "checkbox",
          checked: out.srt_bom,
          onchange: (event) => {
            const checked = event.target.checked;
            saveOutputs((d) => {
              d.srt_bom = checked;
            });
          },
        }),
        "加 UTF-8 BOM（剪映匯入亂碼時才開）",
      ),
    ),
  );
}

// ---- 預覽 -------------------------------------------------------------------

function renderPreview(box, ctx) {
  clear(box);
  const segments = (ctx.store.getState().project.cutlist?.segments ?? []).filter((s) => s.cue_ids);
  if (!segments.some((s) => s.id === previewSegmentId)) previewSegmentId = segments[0]?.id ?? null;

  const productSelect = h(
    "select",
    {
      "aria-label": "預覽的輸出",
      onchange: (event) => {
        previewProduct = event.target.value;
      },
    },
    PRODUCTS.map((p) => h("option", { value: p }, PRODUCT_LABELS[p])),
  );
  productSelect.value = previewProduct;

  const segmentSelect = h(
    "select",
    {
      "aria-label": "預覽的片段",
      disabled: segments.length === 0,
      onchange: (event) => {
        previewSegmentId = event.target.value;
      },
    },
    segments.map((s) => h("option", { value: s.id }, `${s.item_id ?? s.unit_id}　${formatSpan(effectiveSpan(s))}`)),
  );
  segmentSelect.value = previewSegmentId ?? "";

  const previewButton = h(
    "button",
    {
      type: "button",
      class: "btn btn-primary",
      disabled: !previewSegmentId,
      onclick: () => {
        const segment = segments.find((s) => s.id === previewSegmentId);
        if (!segment) return;
        ctx.store.setActiveProduct(previewProduct, { source: "subtitles" });
        jumpTo(effectiveSpan(segment), segment.id, ctx);
      },
    },
    "▶ 在時間軸預覽",
  );

  box.append(
    h("h2", { class: "v-subtitles-heading" }, "預覽"),
    h(
      "div",
      { class: "row" },
      h("span", { class: "v-subtitles-key" }, "輸出"),
      productSelect,
      h("span", { class: "v-subtitles-key" }, "片段"),
      segmentSelect,
      previewButton,
    ),
    h(
      "p",
      { class: "muted v-subtitles-hint" },
      segments.length === 0
        ? "尚未分析，沒有可預覽的片段。"
        : "會跳到時間軸畫面，選中該片段並播放；兩份字幕的即時預覽在時間軸畫面右側。",
    ),
  );
}

// ---- 跨畫面跳轉 -------------------------------------------------------------

/** 跳到時間軸看一個範圍（frontend.md 的跨畫面慣例）。 */
function jumpTo(span, segmentId, ctx) {
  if (segmentId) ctx.store.select(segmentId, { source: "subtitles" });
  ctx.navigate("timeline", { play: { start_ms: span.start_ms, end_ms: span.end_ms } });
}

/** 跳到一句字幕：選中包含它的片段（找得到時）並播放這句。 */
function jumpToCue(cue, ctx) {
  const segments = ctx.store.getState().project.cutlist?.segments ?? [];
  const owner = segments.find((s) => {
    const span = effectiveSpan(s);
    return span.start_ms <= cue.start_ms && cue.start_ms < span.end_ms;
  });
  jumpTo({ start_ms: cue.start_ms, end_ms: cue.end_ms }, owner?.id ?? null, ctx);
}
