// 「用訂閱版 CLI 分析」區塊（T60b）：開關、工具／模型／檔位、送出前確認。放在大綱分頁的「用 LLM 分析」。
// 執行檔路徑一律由伺服器偵測；這裡只送工具名稱、模型與檔位。
import { h } from "./dom.js";
import { confirmDialog } from "./modal.js";
import { toastError } from "./toast.js";

const CUSTOM = "__custom";

// 自行輸入中的模型名稱（切換分頁後保留）。key = 專案 ID:工具
let draft = null;

/**
 * @param {object} opts
 * @param {object} opts.ctx view 的 context（store、api、signal）
 * @param {() => [string, string]} opts.getTask 目前選的分析項目 [代號, 中文名稱]
 * @param {() => void} opts.rerender 內容需要重畫時呼叫
 * @param {(job: object, via: string) => void} opts.onStarted 工作開始後呼叫
 * @returns {{render: () => HTMLElement}}
 */
export function createCliPanel({ ctx, getTask, rerender, onStarted }) {
  const { store, api } = ctx;
  let tools = null; // 偵測結果（伺服器有快取）
  let loading = false;
  let loadError = "";
  let starting = false;

  const settings = () => store.getState().project.settings.llm;
  const refresh = () => {
    if (!ctx.signal.aborted) rerender();
  };

  async function load(request = api.llmTools) {
    loading = true;
    loadError = "";
    refresh();
    try {
      tools = (await request()).tools;
    } catch (error) {
      loadError = error.message;
    }
    loading = false;
    refresh();
  }

  function save(tool, model, effort) {
    store
      .updateSettings((d) => {
        Object.assign(d.llm, { cli_tool: tool, cli_model: model || null, cli_effort: effort || null });
      })
      .catch((error) => toastError(error, "設定沒有儲存"));
  }

  /** 依專案設定與偵測結果決定目前的工具、模型、檔位。 */
  function selection() {
    const llm = settings();
    const usable = tools.filter((t) => t.auto);
    const tool = usable.find((t) => t.name === llm.cli_tool) ?? usable[0];
    if (!tool) return null;
    const same = llm.cli_tool === tool.name; // 存的模型和檔位只適用於存的那個工具
    const saved = same ? llm.cli_model : null;
    const key = `${store.getState().project.id}:${tool.name}`;
    const listed = (name) => tool.models.some((m) => m.name === name);
    const typed = draft?.key === key;
    const custom = typed || Boolean(saved && !listed(saved));
    const model = custom ? (typed ? draft.text : saved).trim() : (saved ?? tool.default_model ?? "");
    const entry = tool.models.find((m) => m.name === model);
    const efforts = entry?.efforts.length ? entry.efforts : tool.efforts;
    const effort = same && efforts.includes(llm.cli_effort) ? llm.cli_effort : null;
    return { usable, tool, key, custom, model, entry, efforts, effort };
  }

  const option = (value, text) => h("option", { value }, text);

  function select(name, value, options, onchange, disabled) {
    const el = h(
      "select",
      { class: `v-outline-cli-${name}`, dataset: { focus: `cli-${name}` }, disabled, onchange },
      options,
    );
    el.value = value;
    return el;
  }

  function controls(busy) {
    const s = selection();
    if (!s) {
      return h(
        "p",
        { class: "v-outline-error v-outline-cli-none" },
        "沒有可以自動分析的 CLI。請安裝並登入 Claude Code 或 Codex 後按「重新掃描」，" +
          "或改用上面的「匯出提示檔」。",
      );
    }
    const { usable, tool, key, custom, model, entry, efforts, effort } = s;
    const toolSelect = select(
      "tool",
      tool.name,
      usable.map((t) => option(t.name, t.version ? `${t.name}（${t.version}）` : t.name)),
      (e) => {
        draft = null;
        save(e.target.value, null, null);
      },
      busy,
    );
    const modelSelect = select(
      "model",
      custom ? CUSTOM : model,
      [
        tool.default_model === null ? option("", "請選擇模型") : null,
        tool.models.map((m) => option(m.name, m.name === tool.default_model ? `${m.name}（預設）` : m.name)),
        option(CUSTOM, "自行輸入…"),
      ],
      (e) => {
        const { value } = e.target;
        if (value === CUSTOM) {
          draft = { key, text: model };
          refresh();
          return;
        }
        draft = null;
        const allowed = tool.models.find((m) => m.name === value)?.efforts;
        save(tool.name, value, allowed?.length && !allowed.includes(effort) ? null : effort);
        refresh();
      },
      busy,
    );
    const run = h(
      "button",
      {
        type: "button",
        class: "btn btn-small btn-primary v-outline-cli-run",
        dataset: { focus: "cli-run" },
        disabled: busy || starting || !model,
        onclick: start,
      },
      "用訂閱版 CLI 分析…",
    );
    const customInput = custom
      ? h("input", {
          type: "text",
          class: "v-outline-cli-custom",
          "aria-label": "模型名稱",
          placeholder: "完整模型名稱",
          maxlength: 100,
          spellcheck: "false",
          dataset: { focus: "cli-custom" },
          value: draft?.key === key ? draft.text : model,
          disabled: busy,
          oninput: (e) => {
            draft = { key, text: e.target.value };
            run.disabled = busy || starting || !e.target.value.trim();
          },
        })
      : null;
    const useDefault = efforts.includes(tool.default_effort);
    const effortSelect = select(
      "effort",
      effort ?? "",
      efforts.length
        ? [option("", useDefault ? `預設（${tool.default_effort}）` : "不指定"), efforts.map((v) => option(v, v))]
        : option("", "這個版本不支援指定"),
      (e) => save(tool.name, custom ? (draft?.text.trim() ?? model) : model, e.target.value),
      busy || !efforts.length,
    );
    return h(
      "div",
      { class: "v-outline-cli-fields" },
      h("label", null, "工具", toolSelect),
      h("label", null, "模型", modelSelect),
      customInput ? h("label", null, "模型名稱", customInput) : null,
      h("label", null, "檔位", effortSelect),
      tool.models_note ? h("p", { class: "muted" }, tool.models_note) : null,
      entry?.note && entry.note !== "預設" ? h("p", { class: "muted" }, `${entry.name}：${entry.note}`) : null,
      run,
    );
  }

  const row = (name, value) => [h("dt", null, name), h("dd", null, value)];

  /** 估算 → 顯示工具、模型、次數、字元數與服務商 → 使用者同意後才送。 */
  async function start() {
    const s = selection();
    const [task, taskName] = getTask();
    starting = true;
    refresh();
    try {
      await store.flush();
      const info = await api.llmCliEstimate(task, { tool: s.tool.name, model: s.model, effort: s.effort });
      if (ctx.signal.aborted) return;
      save(s.tool.name, s.model, s.effort);
      const choice = { tool: info.tool, model: info.model, effort: info.effort };
      const body = h(
        "div",
        { class: "v-outline-cli-confirm" },
        h(
          "dl",
          null,
          row("分析項目", taskName),
          row("工具", s.tool.version ? `${info.tool}（${s.tool.version}）` : info.tool),
          row("模型", info.model),
          row("檔位", info.effort ?? "不指定"),
          row("呼叫次數", `${info.calls} 次`),
          row("送出字元數", `約 ${info.chars.toLocaleString("en-US")} 字元（不含 CLI 自己附加的內容）`),
          row("內容送到", info.provider),
        ),
        h(
          "p",
          null,
          `大綱與逐字稿文字會經由 ${info.tool} 傳到 ${info.provider}，用量算在你登入 ${info.tool} 的帳號上。` +
            "影片不會上傳。結果只會列為待處理的建議，不會直接改剪輯清單。",
        ),
        h(
          "p",
          { class: "muted" },
          `${info.tool} 的自動分析尚未做過真實呼叫的測試。中途取消時，已完成部分的結果不會保留，已用掉的用量不會退回。`,
        ),
      );
      const ok = await confirmDialog(body, { title: "送出到訂閱版 CLI", okLabel: "送出", signal: ctx.signal });
      if (!ok || ctx.signal.aborted) return;
      const job = await store.startLlmCli(task, choice);
      onStarted(job, [choice.tool, choice.model, choice.effort].filter(Boolean).join("・"));
    } catch (error) {
      toastError(error, "無法開始分析");
    } finally {
      starting = false;
      refresh();
    }
  }

  function render() {
    const enabled = settings().cli_enabled === true;
    const busy = Boolean(store.activeJob("llm"));
    if (enabled && tools === null && !loading && !loadError) queueMicrotask(() => tools === null && !loading && load());
    const unusable = tools?.filter((t) => !t.auto) ?? [];
    return h(
      "div",
      { class: "v-outline-cli" },
      h(
        "label",
        null,
        h("input", {
          type: "checkbox",
          class: "v-outline-cli-enabled",
          dataset: { focus: "cli-enabled" },
          checked: enabled,
          disabled: busy,
          onchange: (e) => {
            const { checked } = e.target;
            store
              .updateSettings((d) => {
                d.llm.cli_enabled = checked;
              })
              .catch((error) => toastError(error, "設定沒有儲存"));
          },
        }),
        " 使用本機的訂閱版 AI CLI 分析（選用，用訂閱帳號的用量，不需要 API 金鑰；大綱與逐字稿文字會傳給該 CLI 的服務商）",
      ),
      enabled && loading ? h("p", { class: "muted" }, "偵測本機的 CLI 中…") : null,
      enabled && loadError ? h("p", { class: "v-outline-error" }, `偵測失敗：${loadError}`) : null,
      enabled && tools && !loading ? controls(busy) : null,
      enabled && unusable.length && !loading
        ? h("ul", { class: "v-outline-cli-unusable muted" }, unusable.map((t) => h("li", null, `${t.name}：${t.reason}`)))
        : null,
      enabled && !loading
        ? h(
            "button",
            {
              type: "button",
              class: "btn btn-small v-outline-cli-rescan",
              dataset: { focus: "cli-rescan" },
              disabled: busy,
              onclick: () => load(api.llmRescanTools),
            },
            "重新掃描",
          )
        : null,
    );
  }

  return { render };
}
