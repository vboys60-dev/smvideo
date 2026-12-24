// 可多欄勾選的樹狀元件。
//
// 資料模型：每個節點自己的旗標 checked[column]（沒給視為 true，和 contracts 的
// Selections 一致），實際生效 = 自己為 true 且所有祖先為 true。
// 畫面三態：unchecked（沒有任何生效的內容）、checked（自己與全部子孫生效）、mixed。
import { h, clear } from "./dom.js";

const keyOf = (node) => node.key ?? node.id;
const own = (node, column) => node.checked?.[column] !== false;

/** 計算每個節點（以 key 為索引）的顯示狀態。 */
export function computeStates(nodes, column) {
  const out = new Map();
  const walk = (node, parentOn) => {
    const on = parentOn && own(node, column);
    const kids = (node.children ?? []).map((c) => walk(c, on));
    let state;
    if (!on) state = "unchecked";
    else if (!kids.length || kids.every((s) => s === "checked")) state = "checked";
    else if (kids.every((s) => s === "unchecked")) state = "unchecked";
    else state = "mixed";
    out.set(keyOf(node), state);
    return state;
  };
  nodes.forEach((n) => walk(n, true));
  return out;
}

/**
 * 使用者把 key 節點勾成 checked 時，需要變更哪些旗標。
 * - 勾選：自己、子孫、祖先設 true；原本是 false 的祖先，其下其他分支設 false（維持畫面原狀）。
 * - 取消：只把自己設 false（子孫被遮蔽）。
 * @returns {Object<string, boolean>} {節點 id: 新值}，只列出有改變的節點。
 */
export function computeToggle(nodes, key, column, checked) {
  const find = (list, path) => {
    for (const node of list) {
      const next = [...path, node];
      if (keyOf(node) === key) return next;
      const hit = find(node.children ?? [], next);
      if (hit) return hit;
    }
    return null;
  };
  const path = find(nodes, []);
  const changes = {};
  if (!path) return changes;
  const set = (node, value) => {
    if (own(node, column) !== value) changes[node.id] = value;
  };
  const target = path[path.length - 1];
  if (!checked) {
    set(target, false);
    return changes;
  }
  const all = (node) => {
    set(node, true);
    (node.children ?? []).forEach(all);
  };
  all(target);
  let ancestorOff = false;
  path.slice(0, -1).forEach((node, i) => {
    ancestorOff = ancestorOff || !own(node, column);
    set(node, true);
    if (ancestorOff) {
      for (const sibling of node.children ?? []) {
        if (sibling !== path[i + 1] && sibling.id !== path[i + 1].id) set(sibling, false);
      }
    }
  });
  return changes;
}

/**
 * @param {object} opts
 * @param {Array<{key: string, label: string}>} [opts.columns] 勾選欄；預設一欄 "checked"。
 * @param {Array} [opts.nodes] 節點：{id, key?, label (字串或 Node), checked?: {欄: bool},
 *   disabled?: {欄: bool}, badges?: [{text, type?}], children?, expanded?, data?}
 *   同一個 id 出現多次時（主軸→單元檢視）用 key 區分。
 * @param {(e: {id, key, column, checked, changes, node}) => void} [opts.onToggle]
 *   元件會先套用 changes 到自己的資料。呼叫端寫回 store 後，不論成敗都再 setNodes() 一次。
 * @param {(e: {id, key, node}) => void} [opts.onSelect] 點節點文字。
 */
export function createCheckboxTree({
  columns = [{ key: "checked", label: "" }],
  nodes = [],
  onToggle,
  onSelect,
} = {}) {
  let data = nodes;
  let selected = null;
  const expanded = new Map();
  const el = h("div", { class: "c-tree", role: "tree" });

  const isExpanded = (node) => expanded.get(keyOf(node)) ?? node.expanded ?? false;

  function toggle(node, column, checked) {
    const changes = computeToggle(data, keyOf(node), column, checked);
    const apply = (n) => {
      if (n.id in changes) n.checked = { ...n.checked, [column]: changes[n.id] };
      (n.children ?? []).forEach(apply);
    };
    data.forEach(apply);
    render();
    onToggle?.({ id: node.id, key: keyOf(node), column, checked, changes, node });
  }

  function render() {
    const focused = el.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
    const states = columns.map((c) => computeStates(data, c.key));
    const rows = [];
    if (columns.some((c) => c.label)) {
      rows.push(
        h(
          "div",
          { class: "c-tree-head" },
          h("span", { class: "c-tree-main" }),
          columns.map((c) => h("span", { class: "c-tree-col" }, c.label)),
        ),
      );
    }
    const walk = (node, depth) => {
      const key = keyOf(node);
      const hasKids = Boolean(node.children?.length);
      const open = hasKids && isExpanded(node);
      rows.push(
        h(
          "div",
          {
            class: `c-tree-row${key === selected ? " is-selected" : ""}`,
            role: "treeitem",
            "aria-level": depth + 1,
            "aria-expanded": hasKids ? String(open) : null,
            dataset: { key },
          },
          h(
            "span",
            { class: "c-tree-main", style: `padding-left:${depth * 18}px` },
            h(
              "button",
              {
                type: "button",
                class: "c-tree-toggle",
                disabled: !hasKids,
                "aria-label": open ? "收合" : "展開",
                dataset: { focus: `t:${key}` },
                onclick: () => {
                  expanded.set(key, !open);
                  render();
                },
              },
              hasKids ? (open ? "▾" : "▸") : "",
            ),
            h(
              "button",
              {
                type: "button",
                class: "c-tree-label",
                dataset: { focus: `l:${key}` },
                onclick: () => {
                  selected = key;
                  render();
                  onSelect?.({ id: node.id, key, node });
                },
              },
              // Node 型別的 label 只能放在一個地方，複製一份避免被重繪搬走
              node.label instanceof Node ? node.label.cloneNode(true) : node.label,
            ),
            (node.badges ?? []).map((b) =>
              h("span", { class: `badge${b.type ? ` badge-${b.type}` : ""}` }, b.text),
            ),
          ),
          columns.map((column, i) => {
            const state = states[i].get(key);
            const box = h("input", {
              type: "checkbox",
              class: "c-tree-check",
              checked: state === "checked",
              disabled: Boolean(node.disabled?.[column.key]),
              "aria-label": `${column.label || "選取"} ${node.id}`,
              dataset: { column: column.key, focus: `c:${column.key}:${key}` },
              onchange: (e) => toggle(node, column.key, e.target.checked),
            });
            box.indeterminate = state === "mixed";
            return h("span", { class: "c-tree-col" }, box);
          }),
        ),
      );
      if (open) node.children.forEach((c) => walk(c, depth + 1));
    };
    data.forEach((n) => walk(n, 0));
    clear(el).append(...rows);
    if (focused) {
      [...el.querySelectorAll("[data-focus]")].find((x) => x.dataset.focus === focused)?.focus();
    }
  }

  render();
  return {
    el,
    /** 換資料；展開狀態與選取列依 key 保留。 */
    setNodes(next) {
      data = next;
      render();
    },
    setSelected(key) {
      selected = key;
      render();
    },
    setExpanded(key, value) {
      expanded.set(key, value);
      render();
    },
    expandAll(value = true) {
      const walk = (n) => {
        expanded.set(keyOf(n), value);
        (n.children ?? []).forEach(walk);
      };
      data.forEach(walk);
      render();
    },
  };
}
