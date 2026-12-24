// DOM 小工具。一律用文字節點組畫面，不要用 innerHTML 插入字幕、大綱或檔名。

/**
 * 建立元素。
 * h("button", {class: "btn", onclick: fn, dataset: {id}, disabled: false}, "文字", 子元素)
 * 屬性值為 null／undefined／false 時略過；true 時設成空字串屬性。
 */
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === "value" || key === "checked") el[key] = value;
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  append(el, children);
  return el;
}

/** 附加子節點；陣列會攤平，null／false 略過，字串與數字變文字節點。 */
export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** 清空元素。 */
export function clear(el) {
  el.replaceChildren();
  return el;
}

/** 全域快捷鍵用：事件是否發生在可輸入文字的元件上，或有對話框開著。 */
export function isTypingTarget(event) {
  if (document.querySelector("dialog[open]")) return true;
  const t = event.target;
  if (!(t instanceof HTMLElement)) return false;
  if (t.isContentEditable) return true;
  if (t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement) return true;
  if (t instanceof HTMLInputElement) {
    return !["checkbox", "radio", "button", "range"].includes(t.type);
  }
  return false;
}

/** 位元組數 → "1.42 GB"。 */
export function formatBytes(n) {
  if (n === null || n === undefined || !Number.isFinite(n)) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1000 && i < units.length - 1) {
    v /= 1000;
    i += 1;
  }
  return `${i === 0 ? v : v.toFixed(v < 10 ? 2 : v < 100 ? 1 : 0)} ${units[i]}`;
}
