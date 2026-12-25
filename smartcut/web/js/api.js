// 真實後端 API（docs/api.md；共用契約：變更要寫進 docs/contracts-changelog.md）。
// view 不要直接 import 這個檔案，一律用 ctx.api（mock 模式才換得掉）。
// mock_api.js 提供同一組方法名稱。

export class ApiError extends Error {
  constructor(message, { status = 0, code = null, detail = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

async function toError(response) {
  const { status } = response;
  let detail = null;
  try {
    detail = (await response.json()).detail;
  } catch {
    // 不是 JSON
  }
  let code = detail?.code ?? null;
  let message = detail?.message;
  if (Array.isArray(detail)) {
    code = "VALIDATION";
    message = `請求格式錯誤：${detail.map((d) => `${d.loc?.join(".")} ${d.msg}`).join("；")}`;
  }
  if (status === 401) message ??= "缺少或錯誤的 token，請用 smartcut 啟動時印出的網址重新開啟";
  return new ApiError(message ?? `伺服器錯誤（HTTP ${status}）`, { status, code, detail });
}

const id = encodeURIComponent;
/** 省略 null／undefined／空字串的查詢字串。 */
const query = (params) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== "")).toString();
const KEEPALIVE_CHARS = 20_000; // 瀏覽器限制 keepalive 請求最多 64KB（中文一字 3 bytes）

export function createHttpApi({ baseUrl = "", fetchImpl } = {}) {
  let projectId = null;

  async function send(method, path, { json, body, headers = {}, keepalive = false, withProject = true } = {}) {
    const init = {
      method,
      headers: withProject && projectId ? { "X-Project-Id": projectId, ...headers } : { ...headers },
      credentials: "same-origin",
      keepalive,
    };
    if (json !== undefined) {
      init.headers = { "Content-Type": "application/json", ...init.headers };
      init.body = JSON.stringify(json);
    } else if (body !== undefined) init.body = body;
    let response;
    try {
      response = await (fetchImpl ?? fetch)(baseUrl + path, init);
    } catch (error) {
      throw new ApiError("無法連線到 smartcut 伺服器", { code: "NETWORK", detail: String(error) });
    }
    if (!response.ok) throw await toError(response);
    return response;
  }
  const call = async (method, path, options) => (await send(method, path, options)).json();
  const get = (path) => call("GET", path);
  const post = (path, json) => call("POST", path, { json });
  const put = (path, json) => call("PUT", path, { json });
  const patch = (path, json) => call("PATCH", path, { json });

  return {
    setProjectId(value) {
      projectId = value ?? null;
    },
    // 專案
    health: () => get("/api/health"),
    env: () => get("/api/env"),
    newProject: (request) => call("POST", "/api/project/new", { json: request, withProject: false }),
    openProject: (path, { discardUnsaved = false } = {}) =>
      call("POST", "/api/project/open", {
        json: discardUnsaved ? { path, discard_unsaved: true } : { path },
        withProject: false,
      }),
    getProject: () => get("/api/project"),
    /** 目前的專案與專案檔路徑（標頭 X-Project-Path）。 */
    async getOpenProject() {
      const response = await send("GET", "/api/project", { withProject: false });
      const path = response.headers.get("X-Project-Path");
      return { path: path === null ? null : decodeURIComponent(path), project: await response.json() };
    },
    getProjectStatus: () => get("/api/project/status"),
    /** 整份取代 project.ui（介面狀態）。 */
    putProjectUi: (ui) =>
      call("PUT", "/api/project/ui", {
        json: ui,
        keepalive: JSON.stringify(ui).length < KEEPALIVE_CHARS, // 關閉頁面時也送得出去
      }),
    saveProject: () => post("/api/project/save"),
    getRecent: () => get("/api/recent"),
    pick: (kind, startDir = null) => post("/api/pick", { kind, start_dir: startDir }),
    upload: (kind, file) =>
      call("POST", `/api/upload?kind=${id(kind)}`, {
        body: file,
        headers: { "Content-Type": "application/octet-stream", "X-Filename": id(file.name) },
      }),
    reveal: (path) => post("/api/reveal", { path }),

    // 媒體
    mediaVideoUrl: () => `${baseUrl}/media/video`,
    /** @returns {Promise<{pending: object}|{data: Int8Array, pps, durationMs, count}>} */
    async getPeaks(pps) {
      const response = await send("GET", `/api/peaks?pps=${pps}`);
      if (response.status === 202) return { pending: await response.json() };
      const header = (name) => Number(response.headers.get(name));
      return {
        data: new Int8Array(await response.arrayBuffer()),
        pps: header("X-Peaks-Pps"),
        durationMs: header("X-Duration-Ms"),
        count: header("X-Peaks-Count"),
      };
    },
    getCues: ({ fixed = false } = {}) => get(`/api/cues?fixed=${fixed ? 1 : 0}`),

    // 編輯
    patchOutlineNode: (nodeId, body) => patch(`/api/outline/nodes/${id(nodeId)}`, body),
    patchSegment: (segId, body) => patch(`/api/segments/${id(segId)}`, body),
    patchGap: (gapId, body) => patch(`/api/gaps/${id(gapId)}`, body),
    patchRemoval: (removalId, body) => patch(`/api/removals/${id(removalId)}`, body),
    addRemoval: (create) => post("/api/removals", create),
    /** 一次套用多個剪輯清單操作（EditOp[]），item 是整份 Cutlist。 */
    batchCutlist: (ops) => post("/api/cutlist/batch", { ops }),
    putSelections: (product, map) => put(`/api/selections/${id(product)}`, map),
    patchHighlight: (highlightId, body) => patch(`/api/highlights/${id(highlightId)}`, body),
    putHighlightOrder: (order) => put("/api/highlights/order", { order }),
    regenerateHighlights: () => post("/api/highlights/regenerate"),
    patchTypo: (typoId, body) => patch(`/api/typos/${id(typoId)}`, body),
    putSettings: (settings) => put("/api/settings", settings),
    putOutputs: (outputs) => put("/api/outputs", outputs),
    putStudent: (student) => put("/api/student", student),
    acceptSuggestion: (sid) => post(`/api/suggestions/${id(sid)}/accept`),
    rejectSuggestion: (sid) => post(`/api/suggestions/${id(sid)}/reject`),
    getEstimates: () => get("/api/estimates"),
    getPlan: () => get("/api/plan"),
    getReview: () => get("/api/review"),
    confirm: (hash) => post("/api/confirm", { hash }),

    // 背景工作
    analyze: (request = { keep_edits: true }) => post("/api/analyze", request),
    render: (request = {}) => post("/api/render", request),
    getJobs: () => get("/api/jobs"),
    getJob: (jobId) => get(`/api/jobs/${id(jobId)}`),
    cancelJob: (jobId) => post(`/api/jobs/${id(jobId)}/cancel`),

    // 匯出匯入與 LLM
    exportCsvUrl: () => `${baseUrl}/api/export/cutlist.csv`,
    // data：File／Blob（原始位元組，由伺服器判斷編碼）或字串
    importCsv: (data, { dryRun = false } = {}) =>
      call("POST", `/api/import/cutlist.csv?dry_run=${dryRun ? 1 : 0}`, {
        body: data,
        headers: { "Content-Type": "text/csv" },
      }),
    llmExport: (task) => post(`/api/llm/export?task=${id(task)}`),
    llmImport: (result) =>
      call("POST", "/api/llm/import", {
        body: typeof result === "string" ? result : JSON.stringify(result),
        headers: { "Content-Type": "application/json" },
      }),
    llmEstimate: (task) => get(`/api/llm/estimate?task=${id(task)}`),
    llmRun: (task) => post(`/api/llm/run?task=${id(task)}`),
    /** 本機偵測到的訂閱版 CLI（伺服器有快取）。 */
    llmTools: () => get("/api/llm/tools"),
    llmRescanTools: () => post("/api/llm/tools/rescan"),
    llmCliEstimate: (task, { tool, model, effort }) =>
      get(`/api/llm/cli/estimate?${query({ task, tool, model, effort })}`),
    llmCliRun: (task, { tool, model, effort }) => post(`/api/llm/cli/run?${query({ task, tool, model, effort })}`),
  };
}
