// 佔位畫面：由 T37 整個取代。介面與慣例見 docs/frontend.md。
import { emptyState } from "../../components/placeholder.js";

export function mount(el, ctx) {
  el.append(emptyState("輸出", "這個畫面尚未完成（T37）。"));
}

export function unmount() {}
