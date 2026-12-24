// 進度條。
import { h } from "./dom.js";
import { formatEta } from "../js/util/time.js";

const STATUS_TEXT = {
  queued: "等待中",
  running: "進行中",
  done: "完成",
  failed: "失敗",
  cancelled: "已取消",
};

/**
 * @param {object} [opts]
 * @param {string} [opts.label]
 * @param {() => void} [opts.onCancel] 有給就顯示「取消」鈕（只在 queued／running 時可按）。
 * @returns {{el: HTMLElement, update: (s: {label?: string, progress?: number,
 *   status?: string, detail?: string, eta_s?: number|null}) => void}}
 *   update() 可以直接傳 Job 或 JobChild；Job.message 會顯示在 detail。
 */
export function createProgress({ label = "", onCancel } = {}) {
  const labelEl = h("span", { class: "c-progress-label" }, label);
  const bar = h("progress", { class: "c-progress-bar", max: 1, value: 0 });
  const percent = h("span", { class: "c-progress-percent" }, "0%");
  const detail = h("span", { class: "c-progress-detail" });
  const cancel = onCancel
    ? h("button", { type: "button", class: "btn btn-small c-progress-cancel", onclick: onCancel }, "取消")
    : null;
  const el = h("div", { class: "c-progress" }, labelEl, bar, percent, detail, cancel);

  function update(s) {
    if (s.label !== undefined) labelEl.textContent = s.label;
    const value = Math.min(1, Math.max(0, s.progress ?? bar.value));
    bar.value = value;
    percent.textContent = `${Math.round(value * 100)}%`;
    const status = s.status ?? el.dataset.status ?? "running";
    el.dataset.status = status;
    const parts = [s.detail ?? s.message ?? ""];
    if (status === "running") parts.push(formatEta(s.eta_s));
    else parts.unshift(STATUS_TEXT[status] ?? status);
    if (status === "failed" && s.error) parts.push(s.error);
    detail.textContent = parts.filter(Boolean).join("　");
    if (cancel) cancel.hidden = !(status === "queued" || status === "running");
  }

  update({ progress: 0, status: "queued" });
  return { el, update };
}
