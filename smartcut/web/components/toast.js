// 右下角短訊息。
import { h } from "./dom.js";

let host = null;

function ensureHost() {
  if (!host || !host.isConnected) {
    host = h("div", { class: "c-toasts", role: "status", "aria-live": "polite" });
    document.body.append(host);
  }
  return host;
}

/**
 * @param {string} message
 * @param {{type?: "info"|"success"|"warn"|"error", timeoutMs?: number}} [opts]
 *   timeoutMs=0 代表要手動關閉。錯誤預設停 8 秒，其他 4 秒。
 * @returns {() => void} 關閉函式
 */
export function toast(message, { type = "info", timeoutMs } = {}) {
  const close = () => el.remove();
  const el = h(
    "div",
    { class: `c-toast c-toast-${type}` },
    h("span", { class: "c-toast-message" }, message),
    h("button", { class: "c-toast-close", type: "button", "aria-label": "關閉", onclick: close }, "×"),
  );
  ensureHost().append(el);
  const ms = timeoutMs ?? (type === "error" ? 8000 : 4000);
  if (ms > 0) setTimeout(close, ms);
  return close;
}

/** 把 ApiError（或任何例外）顯示成錯誤訊息。 */
export function toastError(error, prefix = "") {
  const message = error?.message || String(error);
  return toast(prefix ? `${prefix}：${message}` : message, { type: "error" });
}
