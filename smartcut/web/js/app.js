// 外殼：分頁路由、view 生命週期、頂列狀態、啟動流程。
import { createStore, EVENTS, pendingCount } from "./store.js";
import { createHttpApi } from "./api.js";
import { createHost } from "./host.js";
import { h, clear } from "../components/dom.js";
import { confirmDialog } from "../components/modal.js";
import { emptyState } from "../components/placeholder.js";
import { toast, toastError } from "../components/toast.js";

/** 分頁與它包含的 view（js/views/<名稱>.js，依序掛載）。 */
export const TABS = [
  { id: "project", label: "專案", views: ["project"], requiresProject: false },
  { id: "outline", label: "大綱與選用", views: ["outline"], requiresProject: true },
  { id: "timeline", label: "時間軸", views: ["timeline", "cutlist_table"], requiresProject: true },
  { id: "highlights", label: "精華", views: ["highlights"], requiresProject: true },
  { id: "subtitles", label: "字幕", views: ["subtitles"], requiresProject: true },
  { id: "render", label: "輸出", views: ["render"], requiresProject: true },
];

const SAVE_TEXT = { idle: "已儲存", saving: "儲存中…", sent: "儲存中…", saved: "已儲存", error: "儲存失敗" };
const styles = new Map();

function loadStyle(href) {
  if (!styles.has(href)) {
    styles.set(
      href,
      new Promise((resolve) => {
        const link = h("link", { rel: "stylesheet", href });
        link.onload = link.onerror = resolve;
        document.head.append(link);
      }),
    );
  }
  return styles.get(href);
}

/**
 * 分頁路由。每次切換分頁：舊 view 依序 unmount()、abort ctx.signal、執行清理函式，
 * 再建立新的 DOM 並 mount()。
 * @param {object} options
 * @param {HTMLElement} options.main
 * @param {object} options.store
 * @param {object} options.context 併入每個 view 的 ctx（api、host、mock）。
 * @param {Array} [options.tabs]
 * @param {(name: string) => Promise<object>} [options.loadView]
 * @param {(tabId: string) => void} [options.onShow]
 */
export function createRouter({
  main,
  store,
  context = {},
  tabs = TABS,
  loadView = (name) => import(`./views/${name}.js`),
  onShow,
}) {
  let active = null;
  let next = null; // navigate() 帶的參數，等 hashchange 取用

  const tabFromHash = () => tabs.find((t) => `#/${t.id}` === location.hash) ?? tabs[0];

  function teardown() {
    if (!active) return;
    active.disposed = true;
    for (const { mod, controller, cleanups, name } of active.views) {
      try {
        mod.unmount?.();
      } catch (error) {
        console.error(`${name}.unmount() 發生錯誤`, error);
      }
      controller.abort();
      for (const dispose of cleanups.splice(0)) dispose();
    }
    active.page.remove();
    active = null;
  }

  function mountView(current, name, mod, slot) {
    const el = h("section", { class: `v-${name}` });
    slot.append(el);
    const controller = new AbortController();
    const cleanups = [];
    const onCleanup = (fn) => (controller.signal.aborted ? fn() : cleanups.push(fn));
    const ctx = {
      ...context,
      store,
      params: current.params,
      signal: controller.signal,
      subscribe(event, handler) {
        if (controller.signal.aborted) return () => {};
        const off = store.on(event, handler);
        onCleanup(off);
        return off;
      },
      onCleanup,
      navigate,
    };
    current.views.push({ name, mod, controller, cleanups });
    const report = (error) => {
      console.error(`${name}.mount() 發生錯誤`, error);
      if (!current.disposed) toastError(error, "畫面載入失敗");
    };
    try {
      mod.mount(el, ctx)?.catch?.(report);
    } catch (error) {
      report(error);
    }
  }

  async function show(tabId, params = {}) {
    teardown();
    const tab = tabs.find((t) => t.id === tabId) ?? tabs[0];
    const page = h("div", { class: `app-page app-page-${tab.id}` });
    const current = { tab, page, params, views: [], disposed: false, waiting: false };
    active = current;
    main.append(page);
    onShow?.(tab.id);

    if (tab.requiresProject && !store.getState().project) {
      current.waiting = true;
      page.append(emptyState("尚未開啟專案", "請先在「專案」分頁建立或開啟專案。"));
      return;
    }
    const slots = tab.views.map((name) => {
      const slot = h("div", { class: `app-slot app-slot-${name}` });
      page.append(slot);
      return slot;
    });
    // 單一畫面載入失敗（例如語法錯誤）不影響其他畫面
    const modules = await Promise.all(
      tab.views.map(async (name) => {
        try {
          const mod = await loadView(name);
          await Promise.all((mod.styles ?? []).map(loadStyle));
          return mod;
        } catch (error) {
          console.error(`載入 views/${name}.js 失敗`, error);
          return { error };
        }
      }),
    );
    if (current.disposed) return;
    modules.forEach((mod, i) => {
      if (mod.error) slots[i].append(emptyState(`「${tab.views[i]}」畫面載入失敗`, mod.error.message));
      else mountView(current, tab.views[i], mod, slots[i]);
    });
  }

  function navigate(tabId, params = {}) {
    if (location.hash === `#/${tabId}`) return show(tabId, params);
    next = { tabId, params };
    location.hash = `#/${tabId}`;
    return undefined;
  }

  const onHashChange = () => {
    const tab = tabFromHash();
    const params = next?.tabId === tab.id ? next.params : {};
    next = null;
    show(tab.id, params);
  };

  // 開啟／關閉專案後，需要專案的分頁重新掛載或退回空狀態
  const offLoaded = store.on(EVENTS.PROJECT_LOADED, ({ project }) => {
    if (!active?.tab.requiresProject) return;
    if (active.waiting === Boolean(project)) show(active.tab.id, active.params);
  });

  return {
    navigate,
    show,
    start() {
      window.addEventListener("hashchange", onHashChange);
      return show(tabFromHash().id);
    },
    stop() {
      window.removeEventListener("hashchange", onHashChange);
      offLoaded();
      teardown();
    },
  };
}

async function reloadFromDisk(store) {
  const { projectPath } = store.getState();
  if (!projectPath) return;
  const ok = await confirmDialog(
    "專案檔已被其他程式修改。重新載入會改用磁碟上的最新版本；若這裡有未存的修改，系統已另存一份（project.smartcut.未存的修改.json）以免覆寫。確定要重新載入嗎？",
    { title: "重新載入專案", okLabel: "重新載入" },
  );
  if (!ok) return;
  try {
    await store.openProject(projectPath, { discardUnsaved: true });
    toast("已重新載入專案", { type: "success" });
  } catch (error) {
    toastError(error, "重新載入失敗");
  }
}

function renderStatus(el, store, mock) {
  const { project, saveState, reanalyzeNeeded, diskChanged } = store.getState();
  const pending = pendingCount(project);
  clear(el).append(
    ...[
      mock ? h("span", { class: "badge badge-info" }, "模擬模式") : null,
      project ? h("span", { class: "app-project-name", title: project.name }, project.name) : null,
      project ? h("span", { class: `app-save app-save-${saveState}` }, SAVE_TEXT[saveState]) : null,
      project && diskChanged ? h("span", { class: "badge badge-warn" }, "專案檔已被其他程式修改") : null,
      project && diskChanged
        ? h("button", { type: "button", class: "btn btn-small", onclick: () => reloadFromDisk(store) }, "重新載入")
        : null,
      reanalyzeNeeded ? h("span", { class: "badge badge-warn" }, "需要重新分析") : null,
      project
        ? h("span", { class: `badge${pending ? " badge-pending" : ""}` }, `待確認 ${pending}`)
        : null,
    ].filter(Boolean),
  );
}

function mockOptions(query) {
  return {
    stress: Number(query.get("stress")) || 0,
    jobMs: Number(query.get("jobms")) || 6000,
    empty: query.get("empty") === "1",
    noPicker: query.get("nopicker") === "1",
    peaksPending: query.get("peaks") === "pending",
  };
}

async function boot() {
  const query = new URLSearchParams(location.search);
  const mock = query.get("mock") === "1";
  const main = document.getElementById("app-main");
  const nav = document.getElementById("app-tabs");
  const status = document.getElementById("app-status");

  // 拖到放置區以外時，不要讓瀏覽器直接開啟檔案
  for (const type of ["dragover", "drop"]) {
    window.addEventListener(type, (e) => {
      if (e.defaultPrevented) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "none";
    });
  }

  let api;
  try {
    if (mock) {
      const { createMockApi } = await import("./mock_api.js");
      api = await createMockApi(mockOptions(query));
    } else api = createHttpApi();
  } catch (error) {
    main.append(emptyState("無法啟動", error.message));
    return;
  }

  const store = createStore(api);
  // 關閉或重新整理前，把還在等待的介面狀態送出去
  window.addEventListener("pagehide", () => store.saveUiNow());
  // 視窗回到焦點時檢查專案檔與大綱是否被外部程式修改
  window.addEventListener("focus", () => store.checkStatus());
  const host = createHost(api);

  nav.append(...TABS.map((t) => h("a", { class: "app-tab", href: `#/${t.id}`, dataset: { tab: t.id } }, t.label)));
  const router = createRouter({
    main,
    store,
    context: { api, host, mock },
    onShow: (tabId) => {
      for (const link of nav.children) {
        if (link.dataset.tab === tabId) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      }
      store.updateUi((ui) => {
        ui.last_tab = tabId;
      });
    },
  });

  const refresh = () => renderStatus(status, store, mock);
  store.on(EVENTS.PROJECT_LOADED, refresh);
  store.on(EVENTS.PROJECT_CHANGED, refresh);
  store.on(EVENTS.SAVE_CHANGED, ({ error }) => {
    refresh();
    if (error) toastError(error, "修改沒有儲存");
  });
  store.on(EVENTS.JOB_UPDATE, ({ job }) => {
    refresh();
    const name = { analyze: "分析", render: "輸出", llm: "LLM 分析" }[job.kind];
    if (!name) return;
    if (job.status === "done") toast(`${name}完成`, { type: "success" });
    if (job.status === "failed") toast(`${name}失敗：${job.error ?? ""}`, { type: "error" });
  });

  try {
    await store.loadCurrent();
  } catch (error) {
    toastError(error, mock ? "讀取專案失敗" : "讀取專案失敗（沒有後端時請在網址加 ?mock=1）");
  }
  refresh();
  // 網址沒有指定分頁時，回到這個專案上次使用的分頁
  const lastTab = store.getState().project?.ui?.last_tab;
  if (!location.hash && TABS.some((t) => t.id === lastTab)) {
    history.replaceState(history.state, "", `#/${lastTab}`);
  }
  await router.start();
  store.resumeJobs().catch((error) => console.warn("讀取工作清單失敗", error));
  // 給手動除錯與自動化測試用
  globalThis.smartcut = { store, api, host, router };
}

if (document.getElementById("app-main")) boot();
