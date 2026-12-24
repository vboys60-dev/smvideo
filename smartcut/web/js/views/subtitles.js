// 佔位畫面：由 T36 整個取代。介面與慣例見 docs/frontend.md。
import { emptyState } from "../../components/placeholder.js";

export function mount(el, ctx) {
  el.append(emptyState("字幕", "這個畫面尚未完成（T36）。"));
}

export function unmount() {}
