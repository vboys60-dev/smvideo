// Wave 2 畫面任務完成前的佔位內容。
import { h } from "./dom.js";

/** 空狀態／佔位區塊。 */
export function emptyState(title, detail = "") {
  return h(
    "div",
    { class: "c-empty" },
    h("p", { class: "c-empty-title" }, title),
    detail ? h("p", { class: "c-empty-detail" }, detail) : null,
  );
}
