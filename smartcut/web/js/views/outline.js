// 佔位畫面：由 T32 整個取代。介面與慣例見 docs/frontend.md。
import { emptyState } from "../../components/placeholder.js";

export function mount(el, ctx) {
  el.append(emptyState("大綱與選用", "這個畫面尚未完成（T32）。"));
}

export function unmount() {}
