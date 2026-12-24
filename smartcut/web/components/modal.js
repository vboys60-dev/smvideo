// 對話框（使用原生 <dialog>，自帶焦點鎖定與 Esc 關閉）。
import { h } from "./dom.js";

/**
 * @param {object} opts
 * @param {string} opts.title
 * @param {Node|string} [opts.body]
 * @param {Array<{label: string, value?: any, primary?: boolean, danger?: boolean,
 *   onClick?: () => (boolean|void|Promise<boolean|void>)}>} [opts.actions]
 *   onClick 回傳 false 時不關閉（例如表單驗證失敗）。預設只有「關閉」。
 * @param {boolean} [opts.dismissible] 是否可用 Esc 關閉（結果為 null），預設 true。
 * @param {AbortSignal} [opts.signal] view 卸載時自動關閉，請傳 ctx.signal。
 * @returns {{el: HTMLDialogElement, result: Promise<any>, close: (value?: any) => void}}
 */
export function openModal({ title, body, actions, dismissible = true, signal } = {}) {
  let resolve;
  const result = new Promise((r) => (resolve = r));
  let done = false;
  const list = actions?.length ? actions : [{ label: "關閉", value: null }];

  const close = (value = null) => {
    if (done) return;
    done = true;
    signal?.removeEventListener("abort", onAbort);
    if (el.open) el.close();
    el.remove();
    resolve(value);
  };
  const onAbort = () => close(null);

  const buttons = list.map((action) =>
    h(
      "button",
      {
        type: "button",
        class: `btn${action.primary ? " btn-primary" : ""}${action.danger ? " btn-danger" : ""}`,
        onclick: async () => {
          if (action.onClick && (await action.onClick()) === false) return;
          close(action.value === undefined ? action.label : action.value);
        },
      },
      action.label,
    ),
  );
  const el = h(
    "dialog",
    { class: "c-modal", "aria-label": title },
    h("h2", { class: "c-modal-title" }, title),
    h("div", { class: "c-modal-body" }, body ?? ""),
    h("div", { class: "c-modal-actions" }, buttons),
  );
  el.addEventListener("cancel", (e) => {
    e.preventDefault();
    if (dismissible) close(null);
  });
  el.addEventListener("close", () => close(null));

  if (signal?.aborted) {
    done = true;
    resolve(null);
  } else {
    signal?.addEventListener("abort", onAbort, { once: true });
    document.body.append(el);
    el.showModal();
  }
  return { el, result, close };
}

/** 確認對話框，回傳 boolean。 */
export async function confirmDialog(
  message,
  { title = "請確認", okLabel = "確定", cancelLabel = "取消", danger = false, signal } = {},
) {
  const { result } = openModal({
    title,
    body: message,
    signal,
    actions: [
      { label: cancelLabel, value: false },
      { label: okLabel, value: true, primary: !danger, danger },
    ],
  });
  return (await result) === true;
}
