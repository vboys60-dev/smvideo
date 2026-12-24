// 佔位畫面：由 T34 整個取代。介面與慣例見 docs/frontend.md。
import { emptyState } from "../../components/placeholder.js";

export function mount(el, ctx) {
  el.append(emptyState("剪輯清單", "這個畫面尚未完成（T34）。"));
}

export function unmount() {}
