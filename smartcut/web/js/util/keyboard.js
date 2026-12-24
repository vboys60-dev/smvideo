// 畫面層級的快捷鍵：集中處理「什麼時候不可以觸發」。
//
// 不觸發的情況：正在可輸入文字的元件（或有對話框開著）、輸入法組字中、
// 按著 Ctrl／Meta／Alt、用鍵盤走到按鈕或核取方塊上按空白鍵（保留原生點擊）、
// 在滑桿／單選鈕上按左右鍵（保留原生調整）。
import { isTypingTarget } from "../../components/dom.js";

/** 事件對應的鍵名："space"、"left"、"right" 或單一小寫字母；其他回傳 null。 */
export function keyName(event) {
  const { key, code } = event;
  if (key === " " || code === "Space") return "space";
  if (key === "ArrowLeft") return "left";
  if (key === "ArrowRight") return "right";
  if (/^[a-z]$/i.test(key)) return key.toLowerCase();
  // 非拉丁鍵盤配置時退回實體按鍵位置
  return /^Key([A-Z])$/.exec(code ?? "")?.[1].toLowerCase() ?? null;
}

const PRESSABLE = 'button, summary, a[href], [role="button"], input[type="checkbox"], input[type="radio"]';
const ADJUSTABLE = 'input[type="range"], input[type="radio"], [role="slider"]';

/**
 * 在 window 上註冊快捷鍵。處理到的按鍵會 preventDefault 並停止傳遞，
 * 所以 <video controls> 之類的元件不會再對同一個鍵做一次反應。
 *
 * @param {Object<string, {run: (event: KeyboardEvent) => void, repeat?: boolean}>} bindings
 *   key 是 keyName() 的回傳值；repeat=true 時按住不放會連續觸發。
 * @param {{signal: AbortSignal}} options signal abort 時自動移除。
 */
export function bindShortcuts(bindings, { signal }) {
  // 用滑鼠點過而取得焦點的按鈕：空白鍵仍當作快捷鍵，不要重複按那顆按鈕
  const clicked = new WeakSet();
  let pointerDown = false;
  const options = { capture: true, signal };
  window.addEventListener("pointerdown", () => (pointerDown = true), options);
  window.addEventListener("pointerup", () => setTimeout(() => (pointerDown = false)), options);
  window.addEventListener("pointercancel", () => (pointerDown = false), options);
  window.addEventListener(
    "focusin",
    (event) => {
      const target = event.composedPath()[0];
      if (!(target instanceof Element)) return;
      if (pointerDown) clicked.add(target);
      else clicked.delete(target);
    },
    options,
  );

  let handledKey = null; // 已當作快捷鍵處理、還沒放開的鍵
  // 按鈕的原生點擊在部分瀏覽器是放開空白鍵才觸發，只擋 keydown 不夠
  window.addEventListener(
    "keyup",
    (event) => {
      if (event.code === handledKey) event.preventDefault();
      handledKey = null;
    },
    options,
  );
  window.addEventListener(
    "keydown",
    (event) => {
      const name = keyName(event);
      const binding = name && Object.hasOwn(bindings, name) ? bindings[name] : null;
      if (!binding) return;
      if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
      const target = event.composedPath()[0];
      if (isTypingTarget({ target })) return;
      if (target instanceof Element) {
        if (name === "space" && target.matches(PRESSABLE) && !clicked.has(target)) return;
        if ((name === "left" || name === "right") && target.matches(ADJUSTABLE)) return;
      }
      event.preventDefault();
      event.stopPropagation();
      handledKey = event.code;
      if (event.repeat && !binding.repeat) return;
      binding.run(event);
    },
    options,
  );
}
