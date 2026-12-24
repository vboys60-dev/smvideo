// 前端的單一狀態來源與事件匯流排（共用契約：變更要寫進 docs/contracts-changelog.md）。
// 用法與事件說明見 docs/frontend.md。
//
// 規則：
// - view 只讀 getState()，不可以自己改裡面的物件；要改就呼叫 store 的動作。
// - store 更新時一律換新的物件參照（不原地修改），可以用 === 判斷某一列有沒有變。
// - 編輯動作（patch*、set*、update*…）不會 reject：失敗時回傳 null，外殼會顯示錯誤訊息。
// - 專案與工作動作（open、new、analyze、render、confirm…）失敗會 reject（ApiError）。

export const EVENTS = Object.freeze({
  PROJECT_LOADED: "project:loaded",
  PROJECT_CHANGED: "project:changed",
  SELECTION_CHANGED: "selection:changed",
  PLAYHEAD_CHANGED: "playhead:changed",
  JOB_UPDATE: "job:update",
  ACTIVE_PRODUCT_CHANGED: "activeProduct:changed",
  ESTIMATES_CHANGED: "estimates:changed",
  SAVE_CHANGED: "save:changed",
  PLAYER_COMMAND: "player:command",
});

export const PRODUCTS = Object.freeze(["unit_clips", "axis_clips", "condensed", "highlights"]);

export const PRODUCT_LABELS = Object.freeze({
  unit_clips: "單元短片",
  axis_clips: "主軸短片",
  condensed: "精簡版",
  highlights: "重點精華",
});

const TERMINAL = new Set(["done", "failed", "cancelled"]);

// ---------------------------------------------------------------------------
// 純函式 helper（各畫面共用，避免各自解讀契約）
// ---------------------------------------------------------------------------

/** Segment／HighlightCandidate 實際生效的範圍；Gap／Removal 回傳 span。 */
export const effectiveSpan = (obj) => obj.user ?? obj.snapped ?? obj.span;

/** 這個刪除候選在精簡版會不會生效（docs/contracts.md 4.3）。 */
export function removalApplies(removal, settings) {
  if (removal.decision === "apply") return true;
  if (removal.decision === "reject") return false;
  if (removal.kind === "manual") return true;
  return settings?.heuristics?.unreviewed_policy?.[removal.kind] === "apply";
}

/** 節點在某成品是否納入（不在表內視為 true；細項另外看所屬單元）。 */
export function isIncluded(project, product, nodeId) {
  const map = project?.selections?.[product] ?? {};
  if (map[nodeId] === false) return false;
  const dash = nodeId.indexOf("-");
  return dash < 0 || map[nodeId.slice(0, dash)] !== false;
}

/** 由 ID 前綴判斷種類。 */
export function kindOfId(id) {
  if (/^SG\d/.test(id)) return "suggestion";
  if (/^S\d/.test(id)) return "segment";
  if (/^G\d/.test(id)) return "gap";
  if (/^R\d/.test(id)) return "removal";
  if (/^H\d/.test(id)) return "highlight";
  if (/^T\d/.test(id)) return "typo";
  if (/^C\d/.test(id)) return "cue";
  if (/^[AU]\d/.test(id)) return "node";
  return "other";
}

/** 頂列的「待確認」數量＝severity=pending 的 Issue。 */
export const pendingCount = (project) =>
  project?.cutlist?.issues?.filter((i) => i.severity === "pending").length ?? 0;

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

const initialState = () => ({
  project: null,
  projectPath: null,
  warnings: [],
  cues: [],
  estimates: null,
  reanalyzeNeeded: false,
  selection: { items: [], source: null },
  playhead: { ms: 0, playing: false, source: null },
  activeProduct: "condensed",
  activeKey: null,
  jobs: {},
  saveState: "idle",
});

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const replaceById = (list, item) => list.map((x) => (x.id === item.id ? item : x));

function mergeNode(outline, node) {
  if (node.id.startsWith("A")) return { ...outline, axes: replaceById(outline.axes, node) };
  if (!node.id.includes("-")) return { ...outline, units: replaceById(outline.units, node) };
  const unitId = node.id.split("-")[0];
  return {
    ...outline,
    units: outline.units.map((u) => (u.id === unitId ? { ...u, items: replaceById(u.items, node) } : u)),
  };
}

const sameProject = (a, b) =>
  JSON.stringify({ ...a, updated_at: null }) === JSON.stringify({ ...b, updated_at: null });

/**
 * @param {object} api createHttpApi() 或 createMockApi() 的回傳值。
 * @param {{pollMs?: number, syncDelayMs?: number}} [options]
 */
export function createStore(api, { pollMs = 500, syncDelayMs = 300 } = {}) {
  let state = initialState();
  const listeners = new Map();
  const tracking = new Map();
  let queue = Promise.resolve();
  let pendingEdits = 0;
  let generation = 0;
  let syncTimer = null;
  let destroyed = false;

  // ---- 事件 ----------------------------------------------------------------

  function on(event, handler) {
    if (!listeners.has(event)) listeners.set(event, new Set());
    listeners.get(event).add(handler);
    return () => off(event, handler);
  }

  function off(event, handler) {
    listeners.get(event)?.delete(handler);
  }

  function once(event, handler) {
    const dispose = on(event, (detail) => {
      dispose();
      handler(detail);
    });
    return dispose;
  }

  function emit(event, detail) {
    const handlers = listeners.get(event);
    for (const handler of [...(handlers ?? [])]) {
      if (!handlers.has(handler)) continue; // 前面的處理函式已經把它取消訂閱（例如 view 卸載了）
      try {
        handler(detail);
      } catch (error) {
        console.error(`事件 ${event} 的處理函式發生錯誤`, error);
      }
    }
  }

  const set = (patch) => {
    state = { ...state, ...patch };
  };

  function setSave(saveState, error = null) {
    if (state.saveState === saveState && !error) return;
    set({ saveState });
    emit(EVENTS.SAVE_CHANGED, { state: saveState, error });
  }

  function setEstimates(estimates) {
    set({ estimates });
    emit(EVENTS.ESTIMATES_CHANGED, { estimates });
  }

  function changed(changes, reason = "edit") {
    emit(EVENTS.PROJECT_CHANGED, {
      project: state.project,
      changes,
      reason,
      reanalyzeNeeded: state.reanalyzeNeeded,
    });
  }

  // ---- 佇列（所有寫入依序執行，回應才不會亂序） ---------------------------

  function enqueue(task) {
    const result = queue.then(task);
    queue = result.catch(() => {});
    return result;
  }

  function scheduleSync() {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(() => sync(), syncDelayMs);
  }

  /** 重新抓整份專案，同步伺服器端的連帶變更（issues、flags、cutlist 重建…）。 */
  function sync(reason = "sync") {
    clearTimeout(syncTimer);
    syncTimer = null;
    return enqueue(async () => {
      if (!state.project || destroyed) return;
      const started = generation;
      try {
        const project = await api.getProject();
        if (started !== generation || sameProject(project, state.project)) return;
        set({ project });
        changed([{ type: "all" }], reason);
      } catch (error) {
        console.warn("同步專案失敗", error);
      }
    });
  }

  /** 等所有排隊中的編輯與同步完成。 */
  async function flush() {
    await queue;
    if (syncTimer !== null) await sync();
    await queue;
  }

  // ---- 專案 ----------------------------------------------------------------

  async function setProject(project, { path = null, warnings = [], reason }) {
    const sameId = project && state.project?.id === project.id;
    if (!sameId) generation += 1; // 換專案：還在排隊的舊編輯作廢
    clearTimeout(syncTimer);
    syncTimer = null;
    let cues = [];
    let estimates = null;
    if (project) {
      [cues, estimates] = await Promise.all([
        api.getCues().catch((e) => (console.warn("讀取字幕失敗", e), [])),
        project.cutlist ? api.getEstimates().catch(() => null) : null,
      ]);
    }
    set({ project, projectPath: path, warnings, cues, estimates });
    if (!sameId) {
      set({ reanalyzeNeeded: false, activeKey: null });
      clearSelection("store");
      setPlayhead(0, { source: "store" });
    }
    emit(EVENTS.PROJECT_LOADED, { project, path, reason });
    emit(EVENTS.ESTIMATES_CHANGED, { estimates });
  }

  /** 讀取伺服器目前的專案；沒有專案時回傳 null。 */
  async function loadCurrent(reason = "startup") {
    let project = null;
    try {
      project = await api.getProject();
    } catch (error) {
      if (error.code !== "NO_PROJECT") throw error;
    }
    await setProject(project, { path: state.projectPath, warnings: state.warnings, reason });
    return project;
  }

  /** CSV 匯回、LLM 匯入等直接呼叫 ctx.api 改了專案之後，用它重新載入。 */
  async function reload() {
    await flush();
    return loadCurrent("reload");
  }

  async function openProject(path) {
    await flush();
    const opened = await api.openProject(path);
    await setProject(opened.project, { path: opened.path, warnings: opened.warnings, reason: "open" });
    return opened;
  }

  async function newProject(request) {
    await flush();
    const opened = await api.newProject(request);
    await setProject(opened.project, { path: opened.path, warnings: opened.warnings, reason: "new" });
    return opened;
  }

  async function save() {
    await flush();
    return api.saveProject();
  }

  // ---- 編輯 ----------------------------------------------------------------

  /**
   * @param run  () => Promise<EditResponse>，輪到它時才執行（可讀到最新狀態）
   * @param merge (project, item) => 新的 project
   */
  function edit(run, merge, changes, { needsSync = false } = {}) {
    if (!state.project) return Promise.resolve(null);
    const requestedFor = generation;
    pendingEdits += 1;
    setSave("saving");
    return enqueue(async () => {
      let failed = false;
      try {
        if (requestedFor !== generation) return null; // 期間換了專案
        const response = await run();
        if (requestedFor !== generation) return response;
        set({ project: merge(state.project, response.item) });
        if (response.reanalyze_needed) set({ reanalyzeNeeded: true });
        if (response.estimates && Object.keys(response.estimates).length) setEstimates(response.estimates);
        changed(typeof changes === "function" ? changes(response.item) : changes);
        if (needsSync) scheduleSync();
        return response;
      } catch (error) {
        failed = true;
        setSave("error", error);
        return null;
      } finally {
        pendingEdits -= 1;
        if (!pendingEdits && !failed) setSave("saved");
      }
    });
  }

  const inCutlist = (key) => (project, item) => ({
    ...project,
    cutlist: { ...project.cutlist, [key]: replaceById(project.cutlist[key], item) },
  });

  const patchOutlineNode = (id, patch) =>
    edit(
      () => api.patchOutlineNode(id, patch),
      (p, item) => ({ ...p, outline: mergeNode(p.outline, item) }),
      [{ type: "node", id }],
      { needsSync: true },
    );

  const patchSegment = (id, patch) =>
    edit(() => api.patchSegment(id, patch), inCutlist("segments"), [{ type: "segment", id }], {
      needsSync: true,
    });

  const patchGap = (id, patch) =>
    edit(() => api.patchGap(id, patch), inCutlist("gaps"), [{ type: "gap", id }], { needsSync: true });

  const patchRemoval = (id, patch) =>
    edit(() => api.patchRemoval(id, patch), inCutlist("removals"), [{ type: "removal", id }], {
      needsSync: true,
    });

  const addRemoval = (create) =>
    edit(
      () => api.addRemoval(create),
      (p, item) => ({
        ...p,
        cutlist: {
          ...p.cutlist,
          removals: [...p.cutlist.removals, item].sort((a, b) => a.span.start_ms - b.span.start_ms),
        },
      }),
      (item) => [{ type: "removal", id: item.id }],
      { needsSync: true },
    );

  function selectionsEdit(product, build) {
    return edit(
      () => api.putSelections(product, build(state.project.selections[product] ?? {})),
      (p, item) => ({ ...p, selections: item }),
      [{ type: "selections", id: product }],
    );
  }

  /** 整份取代某成品的勾選表。 */
  const setSelections = (product, map) => selectionsEdit(product, () => map);

  /** 只改部分節點：{節點ID: bool}。連續呼叫不會互相蓋掉。 */
  const setNodesIncluded = (product, changes) =>
    selectionsEdit(product, (current) => ({ ...current, ...changes }));

  const patchHighlight = (id, patch) =>
    edit(
      () => api.patchHighlight(id, patch),
      (p, item) => ({
        ...p,
        highlights: { ...p.highlights, candidates: replaceById(p.highlights.candidates, item) },
      }),
      [{ type: "highlight", id }],
      { needsSync: true },
    );

  const mergeHighlights = (p, item) => ({ ...p, highlights: item });
  const setHighlightOrder = (order) =>
    edit(() => api.putHighlightOrder(order), mergeHighlights, [{ type: "highlights" }]);
  const regenerateHighlights = () =>
    edit(() => api.regenerateHighlights(), mergeHighlights, [{ type: "highlights" }], { needsSync: true });

  const patchTypo = (id, patch) =>
    edit(
      () => api.patchTypo(id, patch),
      (p, item) => ({ ...p, typos: replaceById(p.typos, item) }),
      [{ type: "typo", id }],
    );

  /** settings／outputs／student 是整份 PUT：mutate(draft) 直接改傳進來的複本。 */
  function wholeEdit(key, put, mutate) {
    return edit(
      () => {
        const draft = structuredClone(state.project[key]);
        return put(mutate(draft) ?? draft);
      },
      (p, item) => ({ ...p, [key]: item }),
      [{ type: key }],
    );
  }
  const updateSettings = (mutate) => wholeEdit("settings", (v) => api.putSettings(v), mutate);
  const updateOutputs = (mutate) => wholeEdit("outputs", (v) => api.putOutputs(v), mutate);
  const updateStudent = (mutate) => wholeEdit("student", (v) => api.putStudent(v), mutate);

  const suggestionEdit = (run, id) =>
    edit(
      run,
      (p, item) => ({ ...p, suggestions: replaceById(p.suggestions, item) }),
      [{ type: "suggestion", id }],
      { needsSync: true },
    );
  const acceptSuggestion = (id) => suggestionEdit(() => api.acceptSuggestion(id), id);
  const rejectSuggestion = (id) => suggestionEdit(() => api.rejectSuggestion(id), id);

  /** 送出確認 hash（先 flush() 再 getReview() 取得 current_hash）。 */
  async function confirm(hash) {
    await flush();
    const review = await api.confirm(hash);
    set({
      project: {
        ...state.project,
        review: { confirmed_at: review.confirmed_at, confirmed_hash: review.confirmed_hash },
      },
    });
    changed([{ type: "review" }]);
    return review;
  }

  // ---- 背景工作 ------------------------------------------------------------

  function putJob(job) {
    set({ jobs: { ...state.jobs, [job.id]: job } });
    emit(EVENTS.JOB_UPDATE, { job });
  }

  async function afterJob(job) {
    try {
      if (job.kind === "analyze" && job.status === "done") {
        set({ reanalyzeNeeded: false });
        await loadCurrent("analyze");
      } else if (job.kind === "render") {
        await sync("render");
      } else if (job.kind === "llm" && job.status === "done") {
        await sync("llm");
      }
    } catch (error) {
      console.warn("工作完成後重新載入專案失敗", error);
    }
  }

  /** 每 500ms 輪詢到工作結束；同一個工作只會有一個輪詢。回傳最後的 Job。 */
  function trackJob(job) {
    if (tracking.has(job.id)) return tracking.get(job.id);
    const run = async () => {
      let current = job;
      let failures = 0;
      if (!TERMINAL.has(current.status)) putJob(current);
      while (!TERMINAL.has(current.status)) {
        await sleep(pollMs);
        if (destroyed) return current;
        try {
          current = await api.getJob(job.id);
          failures = 0;
        } catch (error) {
          failures += 1;
          if (failures < 5 && error.status !== 404) continue;
          current = { ...current, status: "failed", error: error.message };
        }
        if (!TERMINAL.has(current.status)) putJob(current);
      }
      // 先重新載入專案，訂閱者看到「完成」時資料已經是新的
      await afterJob(current);
      putJob(current);
      return current;
    };
    const promise = run().finally(() => tracking.delete(job.id));
    tracking.set(job.id, promise);
    return promise;
  }

  async function startJob(request) {
    await flush();
    const job = await request();
    trackJob(job);
    return job;
  }

  const startAnalyze = (options = { keep_edits: true }) => startJob(() => api.analyze(options));
  const startRender = (options = {}) => startJob(() => api.render(options));
  const startLlm = (task) => startJob(() => api.llmRun(task));

  async function cancelJob(id) {
    const job = await api.cancelJob(id);
    if (!tracking.has(id)) putJob(job);
    return job;
  }

  /** 最新的、還在排隊或執行中的某類工作。 */
  const activeJob = (kind) =>
    Object.values(state.jobs)
      .reverse()
      .find((j) => j.kind === kind && !TERMINAL.has(j.status)) ?? null;

  /** 重新整理頁面後接回進行中的工作。 */
  async function resumeJobs() {
    const jobs = await api.getJobs();
    jobs.filter((j) => !TERMINAL.has(j.status)).forEach(trackJob);
  }

  // ---- 介面狀態 ------------------------------------------------------------

  /** @param {Array<string|{kind: string, id: string}>|string} items */
  function select(items, { source = null } = {}) {
    const next = [items]
      .flat()
      .filter(Boolean)
      .map((x) => (typeof x === "string" ? { kind: kindOfId(x), id: x } : { kind: x.kind, id: x.id }));
    const ids = (list) => list.map((x) => x.id).join();
    if (ids(next) === ids(state.selection.items)) return;
    set({ selection: { items: next, source } });
    emit(EVENTS.SELECTION_CHANGED, state.selection);
  }
  const clearSelection = (source) => select([], { source });
  const isSelected = (id) => state.selection.items.some((x) => x.id === id);

  /** 播放位置。播放中會高頻呼叫，訂閱者要保持輕量。 */
  function setPlayhead(ms, { playing = state.playhead.playing, source = null } = {}) {
    const value = Math.max(0, Math.round(ms));
    if (value === state.playhead.ms && playing === state.playhead.playing) return;
    set({ playhead: { ms: value, playing, source } });
    emit(EVENTS.PLAYHEAD_CHANGED, state.playhead);
  }

  function setActiveProduct(product, { key = null, source = null } = {}) {
    if (!PRODUCTS.includes(product)) throw new Error(`未知的成品：${product}`);
    if (product === state.activeProduct && key === state.activeKey) return;
    set({ activeProduct: product, activeKey: key });
    emit(EVENTS.ACTIVE_PRODUCT_CHANGED, { product, key, source });
  }

  /**
   * 叫播放器做事（播放器由時間軸畫面訂閱）。
   * @param {{type: "seek"|"play"|"pause"|"toggle", start_ms?: number, end_ms?: number}} command
   *   play 有 end_ms 時播到那裡就停。
   */
  function sendPlayerCommand(command, { source = null } = {}) {
    emit(EVENTS.PLAYER_COMMAND, { command, source });
  }

  /** 依 ID 找物件（segment、gap、removal、highlight、typo、suggestion、cue、大綱節點）。 */
  function find(id) {
    const p = state.project;
    const by = (list) => list?.find((x) => x.id === id) ?? null;
    switch (kindOfId(id)) {
      case "segment":
        return by(p?.cutlist?.segments);
      case "gap":
        return by(p?.cutlist?.gaps);
      case "removal":
        return by(p?.cutlist?.removals);
      case "highlight":
        return by(p?.highlights?.candidates);
      case "typo":
        return by(p?.typos);
      case "suggestion":
        return by(p?.suggestions);
      case "cue":
        return by(state.cues);
      case "node":
        if (id.startsWith("A")) return by(p?.outline?.axes);
        if (!id.includes("-")) return by(p?.outline?.units);
        return by(p?.outline?.units.find((u) => u.id === id.split("-")[0])?.items);
      default:
        return null;
    }
  }

  function destroy() {
    destroyed = true;
    clearTimeout(syncTimer);
    listeners.clear();
  }

  return {
    getState: () => state,
    on, off, once, emit,
    loadCurrent, reload, openProject, newProject, save, flush,
    patchOutlineNode, patchSegment, patchGap, patchRemoval, addRemoval,
    setSelections, setNodesIncluded,
    patchHighlight, setHighlightOrder, regenerateHighlights,
    patchTypo, updateSettings, updateOutputs, updateStudent,
    acceptSuggestion, rejectSuggestion, confirm,
    startAnalyze, startRender, startLlm, trackJob, cancelJob, activeJob, resumeJobs,
    select, clearSelection, isSelected, setPlayhead, setActiveProduct, sendPlayerCommand,
    find, destroy,
  };
}
