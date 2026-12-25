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

/** 勾選表上節點自己有沒有勾（不在表內視為 true；細項另外看所屬單元）。不看主軸，見 isIncluded。 */
export function isNodeChecked(project, product, nodeId) {
  const map = project?.selections?.[product] ?? {};
  if (map[nodeId] === false) return false;
  const dash = nodeId.indexOf("-");
  return dash < 0 || map[nodeId.slice(0, dash)] !== false;
}

/**
 * 內容段是不是被主軸的勾選排除（規則同 smartcut/core/plan.py）。
 * 主軸短片只會出現在有勾選的主軸裡；其他成品在所屬主軸全部取消勾選時才排除，不屬於任何主軸的段落不受影響。
 */
export function isAxisBlocked(project, product, segment) {
  const map = project?.selections?.[product] ?? {};
  if (!segment.axis_ids.length) return product === "axis_clips";
  return segment.axis_ids.every((id) => map[id] === false);
}

/** 內容段會不會出現在某成品：節點有勾選，而且沒有被主軸排除。 */
export const isSegmentIncluded = (project, product, segment) =>
  isNodeChecked(project, product, segment.item_id ?? segment.unit_id) && !isAxisBlocked(project, product, segment);

/** 節點在某成品是否納入：自己有勾選，而且底下的內容段沒有全部被主軸排除。 */
export function isIncluded(project, product, nodeId) {
  if (!isNodeChecked(project, product, nodeId)) return false;
  if (nodeId.startsWith("A")) return true;
  const own = (project?.cutlist?.segments ?? []).filter((s) => s.item_id === nodeId || s.unit_id === nodeId);
  return !own.length || own.some((s) => !isAxisBlocked(project, product, s));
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
  diskChanged: false,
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
 * @param {{pollMs?: number, syncDelayMs?: number, uiDelayMs?: number, statusDelayMs?: number}} [options]
 */
export function createStore(api, { pollMs = 500, syncDelayMs = 300, uiDelayMs = 500, statusDelayMs = 1300 } = {}) {
  let state = initialState();
  const listeners = new Map();
  const tracking = new Map();
  let queue = Promise.resolve();
  let pendingEdits = 0;
  let generation = 0;
  let syncTimer = null;
  let uiTimer = null; // 不是 null＝project.ui 有還沒送出的變更
  let statusTimer = null;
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

  function scheduleStatus() {
    clearTimeout(statusTimer);
    statusTimer = setTimeout(() => checkStatus(), statusDelayMs);
  }

  /** 檢查伺服器存檔狀態、磁碟專案檔是否被外部修改，以及目前有效的警告。 */
  async function checkStatus() {
    clearTimeout(statusTimer);
    statusTimer = null;
    if (!state.project || destroyed || !api.getProjectStatus) return null;
    const started = generation;
    let status;
    try {
      status = await api.getProjectStatus();
    } catch (error) {
      if (destroyed || started !== generation) return null;
      if (error?.code === "PROJECT_MISMATCH") {
        if (state.saveState !== "error") setSave("error", error);
      } else {
        console.warn("檢查專案狀態失敗", error);
      }
      return null;
    }
    if (destroyed || started !== generation || !state.project) return null;

    const warnings = status.warnings ?? [];
    const diskChanged = Boolean(status.changed_on_disk);
    const metaChanged =
      diskChanged !== state.diskChanged || JSON.stringify(warnings) !== JSON.stringify(state.warnings);
    if (metaChanged) {
      set({ warnings, diskChanged });
      changed([{ type: "status" }], "status");
    }

    if (status.save_error) {
      if (state.saveState !== "error") setSave("error", new Error(status.save_error));
    } else if (status.dirty) {
      scheduleStatus();
    } else if (!pendingEdits) {
      setSave("saved");
    }
    return status;
  }

  /** 重新抓整份專案，同步伺服器端的連帶變更（issues、flags、cutlist 重建…）。 */
  function sync(reason = "sync") {
    clearTimeout(syncTimer);
    syncTimer = null;
    return enqueue(async () => {
      if (!state.project || destroyed) return;
      const started = generation;
      try {
        const project = keepUi(await api.getProject());
        if (started !== generation || sameProject(project, state.project)) return;
        set({ project, reanalyzeNeeded: Boolean(project.reanalyze_needed) });
        changed([{ type: "all" }], reason);
      } catch (error) {
        if (error?.code === "PROJECT_MISMATCH") {
          if (state.saveState !== "error") setSave("error", error);
        } else {
          console.warn("同步專案失敗", error);
        }
      }
    });
  }

  // ---- project.ui（分頁、縮放等介面狀態） ----------------------------------

  /** 本地的介面狀態還沒送出時，不要被伺服器的舊值蓋掉。 */
  const keepUi = (project) =>
    uiTimer !== null && project.id === state.project?.id ? { ...project, ui: state.project.ui } : project;

  /**
   * 修改介面狀態：mutate(draft) 直接改 project.ui 的複本。延遲後整份存進專案檔。
   * 不發事件、不影響「已儲存」顯示；存不進去只記錄（不值得打斷使用者）。
   */
  function updateUi(mutate) {
    if (!state.project) return;
    const draft = structuredClone(state.project.ui ?? {});
    const ui = mutate(draft) ?? draft;
    if (JSON.stringify(ui) === JSON.stringify(state.project.ui)) return;
    set({ project: { ...state.project, ui } });
    clearTimeout(uiTimer);
    uiTimer = setTimeout(saveUi, uiDelayMs);
  }

  function saveUi() {
    clearTimeout(uiTimer);
    const requestedFor = generation;
    return enqueue(async () => {
      if (destroyed || requestedFor !== generation || uiTimer === null) return;
      uiTimer = null;
      try {
        await api.putProjectUi(state.project.ui);
        if (!destroyed && requestedFor === generation) scheduleStatus();
      } catch (error) {
        if (error?.code === "PROJECT_MISMATCH") {
          if (state.saveState !== "error") setSave("error", error);
        } else {
          console.warn("儲存介面狀態失敗", error);
        }
      }
    });
  }

  /** 關閉頁面時用：直接送出，不排隊（pagehide 之後 Promise 的後續不會再執行）。 */
  function saveUiNow() {
    if (uiTimer === null || !state.project) return;
    clearTimeout(uiTimer);
    uiTimer = null;
    api.putProjectUi(state.project.ui).catch(() => {});
  }

  /** 等所有排隊中的編輯與同步完成。 */
  async function flush() {
    if (uiTimer !== null) saveUi();
    await queue;
    if (syncTimer !== null) await sync();
    await queue;
    if (statusTimer !== null) await checkStatus();
  }

  // ---- 專案 ----------------------------------------------------------------

  async function setProject(project, { path = null, warnings = [], diskChanged = false, reason }) {
    const sameId = project && state.project?.id === project.id;
    if (!sameId) {
      generation += 1; // 換專案：還在排隊的舊編輯作廢
      clearTimeout(uiTimer);
      uiTimer = null;
    }
    clearTimeout(syncTimer);
    syncTimer = null;
    clearTimeout(statusTimer);
    statusTimer = null;
    api.setProjectId?.(project?.id ?? null);
    let cues = [];
    let estimates = null;
    if (project) {
      [cues, estimates] = await Promise.all([
        api.getCues().catch((e) => (console.warn("讀取字幕失敗", e), [])),
        project.cutlist ? api.getEstimates().catch(() => null) : null,
      ]);
    }
    set({
      project: sameId ? keepUi(project) : project,
      projectPath: path,
      warnings,
      diskChanged,
      cues,
      estimates,
      reanalyzeNeeded: Boolean(project?.reanalyze_needed), // 以伺服器存的為準，重開專案也還在
      ...(!pendingEdits ? { saveState: "idle" } : {}),
    });
    if (!sameId) {
      const { active_product: product } = project?.ui ?? {};
      set({
        activeProduct: PRODUCTS.includes(product) ? product : "condensed",
        activeKey: null,
        // 已結束的工作屬於上一個專案，留著會被當成這個專案的結果
        jobs: Object.fromEntries(Object.entries(state.jobs).filter(([, j]) => !TERMINAL.has(j.status))),
      });
      clearSelection("store");
      setPlayhead(0, { source: "store" });
    }
    emit(EVENTS.PROJECT_LOADED, { project, path, reason });
    emit(EVENTS.ESTIMATES_CHANGED, { estimates });
  }

  /** 讀取伺服器目前的專案；沒有專案時回傳 null。 */
  async function loadCurrent(reason = "startup") {
    let current = { project: null, path: null };
    try {
      current = await api.getOpenProject();
    } catch (error) {
      if (error.code !== "NO_PROJECT") throw error;
    }
    const { project, path } = current;
    api.setProjectId?.(project?.id ?? null);
    let warnings = [];
    let diskChanged = false;
    if (project) {
      const status = await api.getProjectStatus?.().catch(() => null);
      if (status) {
        warnings = status.warnings ?? [];
        diskChanged = Boolean(status.changed_on_disk);
      }
    }
    await setProject(project, { path, warnings, diskChanged, reason });
    return project;
  }

  /** CSV 匯回、LLM 匯入等直接呼叫 ctx.api 改了專案之後，用它重新載入。 */
  async function reload() {
    await flush();
    return loadCurrent("reload");
  }

  async function openProject(path, options) {
    await flush();
    const opened = await api.openProject(path, options);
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
    const res = await api.saveProject();
    clearTimeout(statusTimer);
    statusTimer = null;
    setSave("saved");
    return res;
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
      let stale = false;
      try {
        if (requestedFor !== generation) {
          stale = true;
          return null; // 期間換了專案
        }
        const response = await run();
        if (requestedFor !== generation) {
          stale = true;
          return response;
        }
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
        if (!pendingEdits && !failed && !stale) {
          setSave("sent");
          scheduleStatus();
        } else if (!pendingEdits && stale) {
          setSave("idle");
        }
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

  /**
   * 一次送出多個剪輯清單修改（批次決定）；全部成功或全部不變。
   * @param {Array<object>} ops EditOp：{kind: "segment"|"gap"|"removal", target_id, patch}
   */
  function applyEdits(ops) {
    if (!ops.length) return Promise.resolve(null);
    return edit(
      () => api.batchCutlist(ops),
      (p, cutlist) => ({ ...p, cutlist }),
      ops.map((op) => ({ type: op.kind, id: op.target_id })),
    );
  }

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

  /** 勾選會接在排序最後、取消勾選會從排序移除（和伺服器的規則相同）。 */
  function mergeHighlight(highlights, item) {
    const { order } = highlights;
    const listed = order.includes(item.id);
    return {
      ...highlights,
      candidates: replaceById(highlights.candidates, item),
      order: item.selected === listed ? order : listed ? order.filter((x) => x !== item.id) : [...order, item.id],
    };
  }

  const patchHighlight = (id, patch) =>
    edit(
      () => api.patchHighlight(id, patch),
      (p, item) => ({
        ...p,
        highlights: "selected" in patch
          ? mergeHighlight(p.highlights, item)
          : { ...p.highlights, candidates: replaceById(p.highlights.candidates, item) },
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
  /** 訂閱版 CLI 分析；choice = {tool, model, effort}。 */
  const startLlmCli = (task, choice) => startJob(() => api.llmCliRun(task, choice));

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
    updateUi((ui) => {
      ui.active_product = product;
    });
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
    clearTimeout(uiTimer);
    clearTimeout(statusTimer);
    listeners.clear();
  }

  return {
    getState: () => state,
    on, off, once, emit,
    loadCurrent, reload, openProject, newProject, save, flush, checkStatus,
    patchOutlineNode, patchSegment, patchGap, patchRemoval, addRemoval, applyEdits,
    setSelections, setNodesIncluded,
    patchHighlight, setHighlightOrder, regenerateHighlights,
    patchTypo, updateSettings, updateOutputs, updateStudent,
    acceptSuggestion, rejectSuggestion, confirm,
    startAnalyze, startRender, startLlm, startLlmCli, trackJob, cancelJob, activeJob, resumeJobs,
    updateUi,
    saveUiNow, select, clearSelection, isSelected, setPlayhead, setActiveProduct, sendPlayerCommand,
    find, destroy,
  };
}
