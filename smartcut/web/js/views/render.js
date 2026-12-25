// 輸出設定與執行（T37）。介面與慣例見 docs/frontend.md。
//
// 「未經使用者在畫面上確認，不得輸出」的做法：
// - 確認核取方塊每次進到本畫面都是未勾選；勾選當下記住 GET /api/review 的 current_hash。
// - 之後專案一有變動就重新比對，hash 不同就取消勾選並要求重新確認。
// - 按下開始時再比對一次，才依序 confirm(hash) → startRender()。
// - 每開始一次輸出就要重新勾選一次。
import { h, clear, formatBytes } from "../../components/dom.js";
import { openModal, confirmDialog } from "../../components/modal.js";
import { createProgress } from "../../components/progress.js";
import { emptyState } from "../../components/placeholder.js";
import { toast, toastError } from "../../components/toast.js";
import { formatDuration, formatSpan, formatDateTime } from "../util/time.js";
import { EVENTS, PRODUCTS, PRODUCT_LABELS, effectiveSpan, removalApplies } from "../store.js";

export const styles = ["css/views/render.css"];

const TERMINAL = new Set(["done", "failed", "cancelled"]);
const RESULT_TEXT = { done: "完成", failed: "失敗", cancelled: "已取消" };
const RESULT_BADGE = { done: "badge-ok", failed: "badge-danger", cancelled: "badge-warn" };
const REMOVAL_LABELS = {
  silence: "靜音",
  restart: "口誤重來",
  repeat: "重複",
  offtopic: "離題",
  manual: "手動刪除",
};
const STUDENT_MODES = [
  ["mark", "只標記", "有學生版編註的段落照常輸出，只在清單與報告中標記。"],
  ["cut", "剪掉（另出學生版）", "一般版照常輸出，另外輸出一套剪掉這些段落的學生版。"],
  ["per_item", "逐一決定", "逐段選擇保留或剪掉，另外輸出學生版。"],
];
// 「刪除無法生效」已經用 RenderSpec 的欄位顯示一行摘要，規劃器的同義警告不重複列出
const INEFFECTIVE_WARNING = /處刪除.*(?:無法|未)生效|未生效的刪除/;
const STALE_NOTICE = "內容在勾選確認後又有修改，請重新檢查後再次勾選確認。";

let dispose = null;

export function mount(el, ctx) {
  const { store, api, host } = ctx;
  const S = {
    plan: null,
    planError: null,
    review: null,
    env: null,
    revealBroken: false,
    checked: false,
    checkedHash: null,
    notice: null,
    starting: false,
    seq: 0,
    timer: null,
    job: null, // 目前顯示進度的輸出工作
  };
  const names = new Map(); // RenderSpec.key -> 相對路徑檔名（進度與結果用）

  const sections = Object.fromEntries(
    ["products", "student", "params", "files", "confirm", "progress", "results"].map((name) => [
      name,
      h("div", { class: `v-render-section v-render-${name}` }),
    ]),
  );
  const root = h("div", { class: "v-render-root stack" });
  el.append(root);

  const project = () => store.getState().project;
  const alive = () => !ctx.signal.aborted;
  const renderRunning = () => Boolean(store.activeJob("render"));
  const analyzeRunning = () => Boolean(store.activeJob("analyze"));

  /** 換掉區塊內容並保留鍵盤焦點；欄位裡有還沒送出的輸入時先不換（送出後會再重畫）。 */
  function swap(container, ...children) {
    const active = container.contains(document.activeElement) ? document.activeElement : null;
    const key = active?.dataset.focus;
    if (active instanceof HTMLInputElement && active.type === "text" && active.value !== active.defaultValue) {
      return;
    }
    clear(container).append(...children.filter(Boolean));
    if (!key) return;
    [...container.querySelectorAll("[data-focus]")].find((x) => x.dataset.focus === key)?.focus();
  }

  const panel = (title, ...children) => h("div", { class: "panel" }, h("h2", null, title), ...children);

  // ---- 成品 ----------------------------------------------------------------

  const setProduct = (product, patch) =>
    store.updateOutputs((draft) => {
      Object.assign(draft.products[product], patch);
    });

  /** 精簡版實際要刪的區間（生效的 Removal ＋ 決定刪除的空檔）。 */
  function condensedCuts() {
    const p = project();
    return [
      ...p.cutlist.removals.filter((r) => removalApplies(r, p.settings)).map((r) => r.span),
      ...p.cutlist.gaps.filter((g) => g.decision === "delete").map((g) => g.span),
    ];
  }

  /**
   * copy 模式下沒有生效的刪除數。採用規劃器的 RenderSpec.copy_ineffective_count／removal_count（契約 2.2.0）；
   * 舊版後端沒有這兩個欄位時，才從 warnings 或片段推算。
   */
  function ineffectiveCuts(spec) {
    if (!spec || spec.encode !== "copy") return null;
    if (typeof spec.copy_ineffective_count === "number" && typeof spec.removal_count === "number") {
      const count = spec.copy_ineffective_count;
      const total = Math.max(spec.removal_count, count);
      return { count, total, ratio: total ? count / total : 0 };
    }
    const cuts = condensedCuts();
    let count = null;
    for (const warning of spec.warnings) {
      const match = /(\d+)\s*處刪除.*(?:無法|未)生效/.exec(warning);
      if (match) count = (count ?? 0) + Number(match[1]);
    }
    count ??= cuts.filter(
      (c) =>
        c.end_ms > c.start_ms &&
        spec.pieces.some((piece) => piece.src_start_ms <= c.start_ms && piece.src_end_ms >= c.end_ms),
    ).length;
    const total = Math.max(cuts.length, count);
    return { count, total, ratio: total ? count / total : 0 };
  }

  function encoderName() {
    const wanted = project().settings.encode.video_encoder;
    if (wanted !== "auto") return wanted === "libx264" ? "libx264" : "videotoolbox";
    if (!S.env) return "";
    return S.env.videotoolbox_ok ? "videotoolbox" : "libx264";
  }

  function productRow(product) {
    const p = project();
    const setting = p.outputs.products[product];
    const label = PRODUCT_LABELS[product];
    const specs = (S.plan ?? []).filter((s) => s.product === product);
    const normal = specs.filter((s) => !s.student);
    const student = specs.filter((s) => s.student);
    const totalOf = (list) => list.reduce((sum, s) => sum + s.expected_duration_ms, 0);
    const estimate = store.getState().estimates?.[product];

    let count = "-";
    let total = "-";
    let time = "-";
    if (setting.enabled && S.plan) {
      count = String(normal.length);
      total = formatDuration(totalOf(normal));
      const known = specs.filter((s) => s.est_seconds !== null && s.est_seconds !== undefined);
      if (specs.length && known.length === specs.length) {
        time = `約 ${formatDuration(known.reduce((sum, s) => sum + s.est_seconds, 0) * 1000)}`;
      }
    } else if (!setting.enabled && estimate) {
      count = String(estimate.count);
      total = formatDuration(estimate.total_ms);
    }

    const select = h(
      "select",
      {
        disabled: !setting.enabled,
        "aria-label": `${label}的編碼方式`,
        dataset: { focus: `encode:${product}`, encode: product },
        onchange: (e) => setProduct(product, { encode: e.target.value }),
      },
      h("option", { value: "copy" }, "copy（快速）"),
      h("option", { value: "reencode" }, "重新編碼（切點精準）"),
    );
    select.value = setting.encode;

    const rows = [
      h(
        "tr",
        { dataset: { product }, class: setting.enabled ? "" : "v-render-off" },
        h(
          "td",
          null,
          h(
            "label",
            { class: "v-render-product" },
            h("input", {
              type: "checkbox",
              checked: setting.enabled,
              dataset: { focus: `enabled:${product}`, enabled: product },
              onchange: (e) => setProduct(product, { enabled: e.target.checked }),
            }),
            label,
          ),
        ),
        h(
          "td",
          null,
          select,
          setting.encode === "reencode" && encoderName()
            ? h("span", { class: "muted v-render-encoder" }, encoderName())
            : null,
        ),
        h(
          "td",
          { class: "v-render-num" },
          count,
          student.length ? h("div", { class: "muted" }, `學生版 ${student.length}`) : null,
        ),
        h(
          "td",
          { class: "v-render-num mono" },
          total,
          student.length ? h("div", { class: "muted" }, formatDuration(totalOf(student))) : null,
        ),
        h("td", { class: "v-render-num" }, time),
      ),
    ];

    const warnings = productWarnings(product, specs);
    if (setting.enabled && warnings.length) {
      rows.push(h("tr", { class: "v-render-warnrow" }, h("td", { colspan: 5 }, ...warnings)));
    }
    return rows;
  }

  function productWarnings(product, specs) {
    const out = [];
    const counted = new Set();
    if (product === "condensed") {
      for (const spec of specs) {
        const lost = ineffectiveCuts(spec);
        if (!lost?.count) continue;
        spec.warnings.filter((w) => INEFFECTIVE_WARNING.test(w)).forEach((w) => counted.add(w));
        const limit = project().settings.encode.copy_ineffective_warn_ratio;
        const over = lost.ratio > limit;
        const percent = Math.round(lost.ratio * 100);
        const who = spec.student ? "學生版：" : "";
        out.push(
          h(
            "div",
            { class: `v-render-warning${over ? " is-over" : ""}`, role: over ? "alert" : null },
            h(
              "span",
              null,
              `⚠ ${who}${lost.count}／${lost.total} 處刪除因關鍵影格間距無法生效（${percent}%）` +
                (over ? `，超過 ${Math.round(limit * 100)}%，建議改用重新編碼。` : "。"),
            ),
            over
              ? h(
                  "button",
                  {
                    type: "button",
                    class: "btn btn-small v-render-use-reencode",
                    onclick: () => setProduct(product, { encode: "reencode" }),
                  },
                  "改用重新編碼",
                )
              : null,
          ),
        );
      }
    }
    const others = specs.flatMap((spec) =>
      spec.warnings.filter((w) => !counted.has(w)).map((w) => `${names.get(spec.key) ?? spec.key}：${w}`),
    );
    if (others.length) {
      out.push(
        h(
          "details",
          { class: "v-render-warning", open: others.length <= 3 },
          h("summary", null, `⚠ 規劃警告 ${others.length} 則`),
          h("ul", null, others.map((text) => h("li", null, text))),
        ),
      );
    }
    return out;
  }

  function renderProducts() {
    const p = project();
    const copyOn = PRODUCTS.some(
      (product) => p.outputs.products[product].enabled && p.outputs.products[product].encode === "copy",
    );
    swap(
      sections.products,
      panel(
        "成品",
        h(
          "table",
          { class: "table v-render-table" },
          h(
            "thead",
            null,
            h(
              "tr",
              null,
              ["輸出成品", "編碼方式", "數量", "總長度", "預估時間"].map((t, i) =>
                h("th", { class: i > 1 ? "v-render-num" : "" }, t),
              ),
            ),
          ),
          h("tbody", null, PRODUCTS.flatMap(productRow)),
        ),
        copyOn
          ? h(
              "p",
              { class: "muted v-render-note v-render-copy-note" },
              "copy 模式不重新壓縮，只能從關鍵影格開始切：片段開頭可能多帶幾秒，" +
                "距離太近的刪除可能無法生效（會保留原內容）。需要精準切點請改用重新編碼。",
            )
          : null,
        S.planError ? h("p", { class: "v-render-error" }, `無法取得輸出規劃：${S.planError}`) : null,
        h(
          "div",
          { class: "row v-render-note" },
          h(
            "span",
            null,
            `字幕以外掛檔案輸出：標題 SRT、逐字 SRT${p.outputs.ass ? "、ASS" : ""}。影片只含影像與聲音。`,
          ),
          h(
            "button",
            {
              type: "button",
              class: "btn btn-small v-render-subtitle-settings",
              dataset: { focus: "subtitles" },
              onclick: () => ctx.navigate("subtitles"),
            },
            "變更字幕格式…",
          ),
        ),
      ),
    );
  }

  // ---- 學生版 --------------------------------------------------------------

  const studentItems = () =>
    (project().outline?.units ?? []).flatMap((unit) =>
      unit.items.filter((item) => item.student_note).map((item) => ({ unit, item })),
    );

  async function setStudentMode(mode, perItem) {
    await store.updateStudent((draft) => {
      draft.mode = mode;
      if (perItem) draft.per_item = perItem;
    });
    const variant = project().student.mode !== "mark";
    if (project().outputs.student_variant !== variant) {
      await store.updateOutputs((draft) => {
        draft.student_variant = variant;
      });
    }
  }

  async function openStudentDialog() {
    const current = project().student.per_item;
    const choices = {};
    const body = h(
      "div",
      { class: "v-render-dialog" },
      studentItems().map(({ unit, item }) => {
        choices[item.id] = current[item.id] ?? "keep";
        const radio = (value, text) =>
          h(
            "label",
            null,
            h("input", {
              type: "radio",
              name: `v-render-item-${item.id}`,
              value,
              checked: choices[item.id] === value,
              onchange: () => (choices[item.id] = value),
            }),
            ` ${text}`,
          );
        return h(
          "fieldset",
          { class: "v-render-dialog-item", dataset: { item: item.id } },
          h("legend", null, `第 ${unit.no} 單元・細項 ${item.no}　${item.title}`),
          h("div", { class: "muted mono" }, item.ranges.map((r) => formatSpan(r)).join("、") || "沒有時間"),
          h("p", null, `編註：${item.student_note}`),
          h("div", { class: "row" }, radio("keep", "保留"), radio("cut", "從學生版剪掉")),
        );
      }),
    );
    const { result } = openModal({
      title: "學生版：逐一決定",
      body,
      signal: ctx.signal,
      actions: [
        { label: "取消", value: false },
        { label: "套用", value: true, primary: true },
      ],
    });
    const ok = await result;
    if (!alive()) return;
    if (ok === true) await setStudentMode("per_item", { ...project().student.per_item, ...choices });
    if (alive()) renderStudent(); // 取消時把單選鈕還原
  }

  function renderStudent() {
    const p = project();
    const items = studentItems();
    const cuts = items.filter(({ item }) => p.student.per_item[item.id] === "cut").length;
    swap(
      sections.student,
      panel(
        "學生版編註",
        h(
          "p",
          { class: "muted" },
          items.length ? `大綱中有 ${items.length} 處學生版編註。` : "大綱中沒有學生版編註。",
        ),
        h(
          "div",
          { class: "v-render-modes", role: "radiogroup", "aria-label": "學生版處理方式" },
          STUDENT_MODES.map(([mode, label, hint]) =>
            h(
              "div",
              { class: "v-render-mode" },
              h(
                "label",
                null,
                h("input", {
                  type: "radio",
                  name: "v-render-student",
                  value: mode,
                  checked: p.student.mode === mode,
                  dataset: { focus: `student:${mode}` },
                  onchange: () => {
                    if (mode === "per_item" && items.length) openStudentDialog();
                    else setStudentMode(mode);
                  },
                }),
                ` ${label}`,
              ),
              h("span", { class: "muted" }, hint),
              mode === "per_item" && items.length
                ? h(
                    "button",
                    {
                      type: "button",
                      class: "btn btn-small v-render-per-item",
                      dataset: { focus: "per-item" },
                      onclick: openStudentDialog,
                    },
                    `設定 ${items.length} 處…`,
                  )
                : null,
              mode === "per_item" && p.student.mode === "per_item"
                ? h("span", { class: "badge badge-info" }, `剪掉 ${cuts} 處`)
                : null,
            ),
          ),
        ),
        p.student.mode !== "mark"
          ? h("p", { class: "v-render-note" }, `學生版另外輸出到「${p.student.variant_subdir}」資料夾。`)
          : null,
      ),
    );
  }

  // ---- 參數 ----------------------------------------------------------------

  const PARAMS = [
    { group: "silence", key: "noise_db", label: "靜音門檻（dB）", scale: 1, step: 1, min: -90, max: 0 },
    { group: "silence", key: "min_dur_ms", label: "靜音最短（秒）", scale: 1000, step: 0.1, min: 0.1, max: 60 },
    { group: "silence", key: "keep_ms", label: "靜音保留（秒）", scale: 1000, step: 0.1, min: 0, max: 10 },
    { group: "snap", key: "pre_pad_ms", label: "前緩衝（秒）", scale: 1000, step: 0.1, min: 0, max: 10 },
    { group: "snap", key: "post_pad_ms", label: "後緩衝（秒）", scale: 1000, step: 0.1, min: 0, max: 10 },
  ];

  let paramsShown = null; // 目前表單對應的設定值
  let paramsInputs = [];
  let paramsApply = null;
  let analyzeBox = null;
  let analyzeBar = null;

  const paramValue = (spec) => project().settings[spec.group][spec.key] / spec.scale;

  /** 表單值；有欄位不合法時回 null，並標紅。 */
  function readParams() {
    let valid = true;
    const values = paramsInputs.map(({ spec, input }) => {
      const value = Number(input.value);
      const bad = input.value.trim() === "" || !Number.isFinite(value) || value < spec.min || value > spec.max;
      input.classList.toggle("is-invalid", bad);
      if (bad) valid = false;
      return { spec, value: spec.scale === 1 ? value : Math.round(value * spec.scale) };
    });
    return valid ? values : null;
  }

  const paramsChanged = (values) =>
    values.some(({ spec, value }) => project().settings[spec.group][spec.key] !== value);

  function updateParamsButton() {
    if (!paramsApply) return;
    const values = readParams();
    const needed = store.getState().reanalyzeNeeded;
    paramsApply.disabled =
      !values || !(paramsChanged(values) || needed) || analyzeRunning() || renderRunning();
  }

  async function applyParams() {
    const values = readParams();
    if (!values) return;
    const ok = await confirmDialog(
      "套用參數後會重新分析：手動調整與鎖定的段落會保留，完成後需要重新確認才能輸出。",
      { title: "套用參數並重新分析", okLabel: "重新分析", signal: ctx.signal },
    );
    if (!ok || !alive()) return;
    if (paramsChanged(values)) {
      const saved = await store.updateSettings((draft) => {
        for (const { spec, value } of values) draft[spec.group][spec.key] = value;
      });
      if (!saved) return;
    }
    try {
      await store.startAnalyze({ keep_edits: true });
    } catch (error) {
      toastError(error, "無法開始分析");
    }
  }

  function renderParams() {
    const current = JSON.stringify(PARAMS.map(paramValue));
    if (current !== paramsShown) {
      paramsShown = current;
      paramsInputs = PARAMS.map((spec) => ({
        spec,
        input: h("input", {
          type: "number",
          class: "input v-render-param",
          step: spec.step,
          min: spec.min,
          max: spec.max,
          value: String(paramValue(spec)),
          dataset: { focus: `param:${spec.key}`, param: spec.key },
          oninput: updateParamsButton,
        }),
      }));
      paramsApply = h(
        "button",
        { type: "button", class: "btn v-render-apply", onclick: applyParams },
        "套用並重新分析",
      );
      analyzeBox = h("div", { class: "v-render-analyze" });
      clear(sections.params).append(
        panel(
          "分析參數",
          h(
            "div",
            { class: "row v-render-params-row" },
            paramsInputs.map(({ spec, input }) => h("label", null, spec.label, input)),
            paramsApply,
          ),
          analyzeBox,
        ),
      );
    }
    updateParamsButton();
    syncAnalyzeJob();
  }

  function syncAnalyzeJob() {
    if (!analyzeBox) return;
    const job = store.activeJob("analyze");
    if (!job) {
      clear(analyzeBox);
      analyzeBar = null;
      return;
    }
    if (!analyzeBar || !analyzeBox.contains(analyzeBar.el)) {
      analyzeBar = createProgress({
        label: "重新分析",
        onCancel: () => store.cancelJob(job.id).catch((error) => toastError(error)),
      });
      clear(analyzeBox).append(analyzeBar.el);
    }
    analyzeBar.update(job);
  }

  // ---- 檔名預覽 ------------------------------------------------------------

  const relativeName = (spec) => [spec.subdir, `${spec.filename_stem}.mp4`].filter(Boolean).join("/");

  function sidecars(spec) {
    const out = [".標題.srt", ".逐字.srt"];
    if (project().outputs.ass || spec.subtitle.ass) out.push(".ass");
    return out;
  }

  function saveName(spec, input) {
    const value = input.value.trim().replace(/\.mp4$/i, "").trim();
    if (value === spec.filename_stem) {
      input.value = spec.filename_stem;
      return;
    }
    if (/[/\\]/.test(value)) {
      input.classList.add("is-invalid");
      toast("檔名不能包含 / 或 \\", { type: "warn" });
      return;
    }
    input.classList.remove("is-invalid");
    input.defaultValue = input.value;
    store.updateOutputs((draft) => {
      if (value) draft.filename_overrides[spec.key] = value;
      else delete draft.filename_overrides[spec.key];
    });
  }

  function renderFiles() {
    const specs = S.plan ?? [];
    const overrides = project().outputs.filename_overrides;
    // 規劃器遇到同名檔案會自動加編號（_2、_3…），這裡把它標出來，避免使用者以為改名沒有生效
    const taken = new Set(specs.map((spec) => relativeName(spec).toLowerCase()));
    const isRenumbered = (spec) => {
      const name = relativeName(spec).toLowerCase();
      const base = name.replace(/_\d+\.mp4$/, ".mp4");
      return base !== name && taken.has(base);
    };
    const rows = specs.map((spec) => {
      const overridden = Object.hasOwn(overrides, spec.key);
      const input = h("input", {
        type: "text",
        class: "input v-render-name",
        "aria-label": `${spec.display_title} 的檔名`,
        dataset: { focus: `name:${spec.key}`, key: spec.key },
        onchange: (e) => saveName(spec, e.target),
        onkeydown: (e) => {
          if (e.key === "Enter" && !e.isComposing) e.target.blur();
        },
      });
      input.defaultValue = spec.filename_stem;
      return h(
        "li",
        { class: "v-render-file", dataset: { key: spec.key } },
        h("span", { class: "v-render-dir muted" }, spec.subdir ? `${spec.subdir}/` : ""),
        input,
        h("span", { class: "mono" }, ".mp4"),
        h("span", { class: "v-render-sidecars muted" }, sidecars(spec).join("　")),
        h("span", { class: "v-render-duration muted mono" }, formatDuration(spec.expected_duration_ms)),
        isRenumbered(spec) ? h("span", { class: "badge badge-warn" }, "檔名重複，已加編號") : null,
        overridden
          ? h(
              "button",
              {
                type: "button",
                class: "btn btn-small v-render-reset",
                dataset: { focus: `reset:${spec.key}` },
                onclick: () =>
                  store.updateOutputs((draft) => {
                    delete draft.filename_overrides[spec.key];
                  }),
              },
              "還原預設",
            )
          : null,
      );
    });
    let body;
    if (!S.plan) body = h("p", { class: "muted" }, S.planError ? "無法取得輸出規劃。" : "計算中…");
    else if (!rows.length) body = h("p", { class: "muted" }, "沒有要輸出的項目，請至少勾選一種成品。");
    else body = h("ul", { class: "v-render-filelist" }, rows);
    swap(
      sections.files,
      panel(
        `檔名預覽（${rows.length} 支影片）`,
        h("p", { class: "muted v-render-note" }, `輸出資料夾：${project().output_dir}`),
        body,
      ),
    );
  }

  // ---- 確認 ----------------------------------------------------------------

  function jumpTo(id) {
    const target = store.find(id);
    if (!target) return;
    const span = effectiveSpan(target);
    store.select(id, { source: "render" });
    ctx.navigate("timeline", span ? { play: { start_ms: span.start_ms, end_ms: span.end_ms } } : {});
  }

  function unresolved() {
    const p = project();
    const cl = p.cutlist;
    const counts = S.review?.pending;
    const policy = p.settings.heuristics.unreviewed_policy;
    // 空檔與內容不符各自有一行，這裡不重複計算
    const otherIssues = cl.issues.filter(
      (i) => i.severity === "pending" && i.code !== "GAP_PENDING" && i.code !== "MISMATCH_SUSPECT",
    );
    const mismatches = cl.segments.filter((s) => s.flags.includes("MISMATCH_SUSPECT"));
    const lines = [];
    if (otherIssues.length) lines.push(`其他待確認問題 ${otherIssues.length} 項：照目前剪輯清單輸出。`);
    if (mismatches.length) lines.push(`內容疑似與大綱不符 ${mismatches.length} 段：仍會照目前時間輸出。`);
    if (counts?.gaps) {
      const condensed = policy.gap === "apply" ? "精簡版會刪除" : "精簡版保留";
      lines.push(`空檔未決定 ${counts.gaps} 處：${condensed}，單元／主軸短片不納入。`);
    }
    if (counts?.removals) {
      const byKind = new Map();
      for (const r of cl.removals) {
        if (r.decision === "pending" && r.kind !== "silence") byKind.set(r.kind, (byKind.get(r.kind) ?? 0) + 1);
      }
      const detail = [...byKind].map(([kind, n]) => {
        const applied = kind === "manual" || policy[kind] === "apply";
        return `${REMOVAL_LABELS[kind] ?? kind} ${n} 處（${applied ? "刪除" : "保留"}）`;
      });
      lines.push(`刪除候選未審核 ${counts.removals} 處：${detail.join("、")}。`);
    }
    if (counts?.typos) lines.push(`錯字未決定 ${counts.typos} 個：維持原字幕。`);
    if (counts?.suggestions) lines.push(`分析建議未處理 ${counts.suggestions} 則：不套用。`);
    if (counts?.mid_cue_manual) {
      lines.push(`手動切在句子中間 ${counts.mid_cue_manual} 段：照手動切點輸出。`);
    }

    const total =
      otherIssues.length + mismatches.length + (counts?.gaps ?? 0) + (counts?.removals ?? 0) +
      (counts?.typos ?? 0) + (counts?.suggestions ?? 0);

    const details = cl.issues
      .filter((i) => i.severity === "pending" || i.code === "MISMATCH_SUSPECT" || i.code === "MID_CUE_MANUAL")
      .map((i) => ({ text: i.message, ref: i.refs.find((ref) => /^[SGR]\d/.test(ref)) }));
    const listed = new Set(details.map((d) => d.ref));
    for (const gap of cl.gaps) {
      if (gap.decision === "pending" && !listed.has(gap.id)) {
        details.push({ text: `空檔 ${formatSpan(gap.span)} 尚未決定`, ref: gap.id });
      }
    }
    return { total, lines, details };
  }

  function invalidate(notice) {
    S.checked = false;
    S.checkedHash = null;
    S.notice = notice;
  }

  async function onConfirmToggle(checked) {
    S.notice = null;
    S.checked = checked;
    S.checkedHash = null;
    renderConfirm();
    if (!checked) return;
    await refresh(); // 勾選時看到的摘要和記住的 hash 要是同一版
    if (!alive() || !S.checked) return;
    if (S.review) S.checkedHash = S.review.current_hash;
    else invalidate("無法取得目前狀態，請稍後再勾選一次。");
    renderConfirm();
  }

  const reloadProject = () => store.reload().catch((error) => toastError(error, "重新載入專案失敗"));

  /** 開始前發現內容已變：取消確認，並重新載入專案，讓畫面上的摘要跟上。 */
  async function rejectStale() {
    invalidate(STALE_NOTICE);
    await reloadProject();
  }

  async function start() {
    if (!S.checked || !S.checkedHash || S.starting) return;
    const hash = S.checkedHash;
    S.starting = true;
    S.notice = null;
    renderConfirm();
    try {
      await store.flush();
      const review = await api.getReview();
      if (review.current_hash !== hash) {
        await rejectStale();
        return;
      }
      await store.confirm(hash);
      await store.startRender();
      invalidate(null); // 下一次輸出要重新確認
    } catch (error) {
      if (error.code === "HASH_MISMATCH" || error.code === "CONFIRM_REQUIRED") {
        await rejectStale();
      } else {
        toastError(error, "無法開始輸出");
        // 旗標是別的視窗設的，這裡還不知道：重新載入，讓提示與按鈕狀態同步
        if (error.code === "REANALYZE_REQUIRED") {
          invalidate(null); // 先取消勾選：只顯示「需要重新分析」，不再疊上「專案已重新載入」
          await reloadProject();
        }
      }
    } finally {
      S.starting = false;
      if (alive()) {
        await refresh();
        renderConfirm();
      }
    }
  }

  function renderConfirm() {
    const { total, lines, details } = unresolved();
    const review = S.review;
    const running = renderRunning();
    const blockers = [];
    if (analyzeRunning()) blockers.push("分析進行中，完成後才能輸出。");
    if (running) blockers.push("輸出進行中。");
    if (S.plan && !S.plan.length) blockers.push("沒有要輸出的項目。");
    if (S.planError) blockers.push("無法取得輸出規劃。");
    if (store.getState().reanalyzeNeeded) blockers.push("需要先重新分析。");

    const notices = [];
    for (const w of store.getState().warnings ?? []) {
      if (w.code === "INPUT_CHANGED" && w.message) notices.push(w.message);
    }
    if (S.notice) notices.push(S.notice);
    else if (review?.confirmed_hash && !review.up_to_date) {
      notices.push("上次確認之後內容又有修改，需要重新確認。");
    }

    const button = h(
      "button",
      {
        type: "button",
        class: "btn btn-primary v-render-start",
        disabled: !(S.checked && S.checkedHash) || S.starting || blockers.length > 0 || !S.plan?.length,
        dataset: { focus: "start" },
        onclick: start,
      },
      S.starting ? "啟動中…" : "確認並開始輸出",
    );
    swap(
      sections.confirm,
      panel(
        "確認",
        lines.length
          ? h("ul", { class: "v-render-summary" }, lines.map((line) => h("li", null, line)))
          : h("p", { class: "v-render-summary" }, "沒有未處理的項目。"),
        details.length
          ? h(
              "details",
              { class: "v-render-details", open: sections.confirm.querySelector("details")?.open },
              h("summary", null, `查看明細（${details.length}）`),
              h(
                "ul",
                null,
                details.map((d) =>
                  h(
                    "li",
                    null,
                    h("span", null, d.text),
                    d.ref
                      ? h(
                          "button",
                          { type: "button", class: "btn btn-small", onclick: () => jumpTo(d.ref) },
                          "到時間軸查看",
                        )
                      : null,
                  ),
                ),
              ),
            )
          : null,
        store.getState().reanalyzeNeeded
          ? h("p", { class: "v-render-warning" }, "⚠ 大綱或分析參數已修改但尚未重新分析，目前的剪輯清單是舊的結果。")
          : null,
        ...notices.map((text) => h("p", { class: "v-render-notice", role: "alert" }, text)),
        h(
          "label",
          { class: "v-render-confirmbox" },
          h("input", {
            type: "checkbox",
            class: "v-render-confirm-check",
            checked: S.checked,
            disabled: S.starting || running || analyzeRunning(),
            dataset: { focus: "confirm" },
            onchange: (e) => onConfirmToggle(e.target.checked),
          }),
          h(
            "span",
            null,
            total
              ? ` 我已檢查剪輯清單（未處理 ${total} 項將依預設政策處理並列入報告）`
              : " 我已檢查剪輯清單",
          ),
        ),
        h(
          "div",
          { class: "row" },
          button,
          blockers.length
            ? h("span", { class: "muted" }, blockers.join(" "))
            : !S.checked
              ? h("span", { class: "muted" }, "勾選確認後才能開始輸出。")
              : null,
          review?.confirmed_at
            ? h("span", { class: "muted" }, `上次確認：${formatDateTime(review.confirmed_at)}`)
            : null,
        ),
      ),
    );
  }

  // ---- 進度 ----------------------------------------------------------------

  let progressView = null; // {id, keys, overall, children: Map, cancel}

  async function cancelRender(id, button) {
    button.disabled = true;
    try {
      await store.cancelJob(id);
    } catch (error) {
      button.disabled = false;
      toastError(error, "無法取消");
    }
  }

  function renderProgress() {
    const job = S.job;
    if (!job) {
      progressView = null;
      return void clear(sections.progress);
    }
    const keys = job.children.map((c) => c.key).join("|");
    if (progressView?.id !== job.id || progressView.keys !== keys) {
      const overall = createProgress({ label: "整體" });
      const children = new Map(
        job.children.map((c) => [c.key, createProgress({ label: names.get(c.key) ?? c.key })]),
      );
      const cancel = h(
        "button",
        {
          type: "button",
          class: "btn btn-danger v-render-cancel",
          onclick: () => cancelRender(job.id, cancel),
        },
        "取消全部",
      );
      progressView = { id: job.id, keys, overall, children, cancel };
      clear(sections.progress).append(
        panel(
          "進度",
          h("div", { class: "v-render-overall" }, overall.el, cancel),
          h(
            "ul",
            { class: "v-render-joblist" },
            [...children].map(([key, bar]) => h("li", { dataset: { key } }, bar.el)),
          ),
        ),
      );
    }
    progressView.overall.update(job);
    for (const child of job.children) {
      const bar = progressView.children.get(child.key);
      bar.update({ label: names.get(child.key) ?? child.key, ...child });
    }
    progressView.cancel.hidden = TERMINAL.has(job.status);
  }

  // ---- 結果 ----------------------------------------------------------------

  const canReveal = () => !S.revealBroken && (host.kind === "electron" || Boolean(S.env?.can_reveal));

  async function reveal(path) {
    try {
      await host.reveal(path);
    } catch (error) {
      if (error.code === "PICKER_UNSUPPORTED" || error.status === 501) {
        S.revealBroken = true;
        renderResults();
      }
      toastError(error, "無法在 Finder 顯示");
    }
  }

  const revealButton = (path, label, className = "") =>
    h(
      "button",
      {
        type: "button",
        class: `btn btn-small ${className}`,
        disabled: !canReveal(),
        title: canReveal() ? path : "這個環境無法開啟 Finder，請自行前往路徑",
        onclick: () => reveal(path),
      },
      label,
    );

  function renderResults() {
    const p = project();
    if (renderRunning()) return void clear(sections.results);
    const job = S.job && TERMINAL.has(S.job.status) ? S.job : null;
    const results = job?.result?.results ?? p.last_render;
    const failedJob = job?.status === "failed" ? job : null;
    if (!results.length && !failedJob) return void clear(sections.results);

    const count = (status) => results.filter((r) => r.status === status).length;
    const rows = results.map((r) => {
      const video = r.files.find((f) => f.kind === "video");
      const size = r.files.reduce((sum, f) => sum + f.size, 0);
      const name =
        names.get(r.key) ?? video?.path.slice(video.path.lastIndexOf("/") + 1) ?? r.key;
      const info = [];
      if (r.status === "done") {
        info.push(formatDuration(r.duration_ms), formatBytes(size), r.encoder);
        if (Math.abs(r.duration_error_ms) >= 1000) {
          info.push(`長度誤差 ${(r.duration_error_ms / 1000).toFixed(1)} 秒`);
        }
      }
      return h(
        "li",
        { class: "v-render-result", dataset: { key: r.key, status: r.status } },
        h("span", { class: `badge ${RESULT_BADGE[r.status]}` }, RESULT_TEXT[r.status] ?? r.status),
        h("span", { class: "v-render-result-name" }, name),
        h("span", { class: "muted" }, info.filter(Boolean).join("　")),
        video ? revealButton(video.path, "在 Finder 顯示", "v-render-reveal") : null,
        r.error ? h("div", { class: "v-render-error" }, r.error) : null,
        r.warnings.length ? h("div", { class: "v-render-result-warn" }, r.warnings.join("；")) : null,
      );
    });

    const report = results.flatMap((r) => r.files).find((f) => f.kind === "report")?.path;
    const last = results.map((r) => r.finished_at).filter(Boolean).sort().at(-1);
    swap(
      sections.results,
      panel(
        job ? "結果" : "上次輸出結果",
        failedJob ? h("p", { class: "v-render-error" }, `輸出工作失敗：${failedJob.error ?? "原因不明"}`) : null,
        h(
          "p",
          { class: "v-render-tally" },
          `完成 ${count("done")} / 失敗 ${count("failed")} / 取消 ${count("cancelled")}`,
          last ? h("span", { class: "muted" }, `　${formatDateTime(last)}`) : null,
        ),
        h("ul", { class: "v-render-resultlist" }, rows),
        h(
          "div",
          { class: "row" },
          revealButton(p.output_dir, "在 Finder 開啟輸出資料夾", "v-render-open-dir"),
          count("done")
            ? revealButton(report ?? `${p.output_dir}/report.md`, "在 Finder 顯示 report.md", "v-render-open-report")
            : null,
          canReveal() ? null : h("span", { class: "muted mono" }, p.output_dir),
        ),
      ),
    );
  }

  // ---- 整體 ----------------------------------------------------------------

  function renderAll() {
    const p = project();
    if (!p) return;
    if (!p.cutlist || !p.outline) {
      invalidate(null);
      paramsShown = null;
      clear(root).append(emptyState("尚未分析", "請先在「專案」分頁完成分析，才能設定輸出。"));
      return;
    }
    if (!root.contains(sections.products)) clear(root).append(...Object.values(sections));
    renderProducts();
    renderStudent();
    renderParams();
    renderFiles();
    renderConfirm();
    renderProgress();
    renderResults();
  }

  /** 重新抓輸出規劃與確認狀態。回傳的 Promise 會等到最新一次的結果套用完。 */
  function refresh() {
    S.latest = load();
    return S.latest;
  }

  async function load() {
    clearTimeout(S.timer);
    const seq = ++S.seq;
    if (!project()?.cutlist) return renderAll();
    await store.flush();
    let plan = null;
    let planError = null;
    let review = null;
    await Promise.all([
      api.getPlan().then((value) => (plan = value), (error) => (planError = error.message)),
      api.getReview().then((value) => (review = value), (error) => console.warn("讀取確認狀態失敗", error)),
    ]);
    if (!alive()) return undefined;
    if (seq !== S.seq) return S.latest; // 期間又有新的一次，以它為準
    Object.assign(S, { plan, planError, review });
    for (const spec of plan ?? []) names.set(spec.key, relativeName(spec));
    if (S.checkedHash && review && review.current_hash !== S.checkedHash && !S.starting) {
      invalidate(STALE_NOTICE);
    }
    return renderAll();
  }

  function scheduleRefresh() {
    clearTimeout(S.timer);
    S.timer = setTimeout(refresh, 50);
  }

  ctx.subscribe(EVENTS.PROJECT_LOADED, () => {
    if (S.checked) invalidate("專案已重新載入，請重新檢查後再次勾選確認。");
    S.plan = null;
    S.review = null;
    paramsShown = null;
    names.clear();
    renderAll();
    scheduleRefresh();
  });
  ctx.subscribe(EVENTS.PROJECT_CHANGED, () => {
    renderAll();
    scheduleRefresh();
  });
  ctx.subscribe(EVENTS.ESTIMATES_CHANGED, () => {
    if (project()?.cutlist && root.contains(sections.products)) renderProducts();
  });
  ctx.subscribe(EVENTS.JOB_UPDATE, ({ job }) => {
    if (!project()?.cutlist || !root.contains(sections.products)) return;
    if (job.kind === "analyze") {
      syncAnalyzeJob();
      updateParamsButton();
      renderConfirm();
    }
    if (job.kind !== "render") return;
    const statusChanged = S.job?.id !== job.id || S.job.status !== job.status;
    S.job = job;
    renderProgress();
    if (statusChanged) {
      renderConfirm();
      renderResults();
      updateParamsButton();
    }
  });

  S.job =
    store.activeJob("render") ??
    Object.values(store.getState().jobs).filter((j) => j.kind === "render").at(-1) ??
    null;

  api.env().then(
    (env) => {
      if (!alive()) return;
      S.env = env;
      if (project()?.cutlist && root.contains(sections.products)) {
        renderProducts();
        renderResults();
      }
    },
    (error) => console.warn("讀取環境資訊失敗", error),
  );

  dispose = () => clearTimeout(S.timer);
  store.checkStatus();
  renderAll();
  refresh();
}

export function unmount() {
  dispose?.();
  dispose = null;
}
