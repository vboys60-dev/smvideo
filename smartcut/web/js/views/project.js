// 專案畫面（T31）：新增專案（影片／逐字稿／大綱）、開啟既有專案、分析進度與取消、
// 最近專案、環境檢查、解析警告。介面與慣例見 docs/frontend.md。
import { h, clear, formatBytes } from "../../components/dom.js";
import { confirmDialog, openModal } from "../../components/modal.js";
import { createProgress } from "../../components/progress.js";
import { toast, toastError } from "../../components/toast.js";
import { EVENTS, pendingCount } from "../store.js";
import { fileKind } from "../host.js";
import { formatDateTime, formatDuration } from "../util/time.js";

export const styles = ["css/views/project.css"];

const LABELS = {
  video: "影片",
  srt: "逐字稿",
  outline: "大綱",
  outputDir: "輸出到",
  projectFile: "專案檔",
};
const PICK_KIND = { video: "video", srt: "srt", outline: "docx", outputDir: "dir", projectFile: "project" };
const REQUIRED = ["video", "srt", "outline"];
const PLACEHOLDER = {
  video: "影片的完整路徑（mp4、mov、mkv…）",
  srt: "逐字稿 .srt 的路徑，或把檔案拖到下方",
  outline: "大綱 .docx 的路徑，或把檔案拖到下方",
  outputDir: "留空＝使用預設的輸出資料夾",
};

// 表單內容放模組層：切到其他分頁再回來時不會清空。
const form = { video: "", srt: "", outline: "", outputDir: "" };
// 平台沒有原生選檔對話框（API 回 PICKER_UNSUPPORTED）時設為 false，之後只能貼上路徑。
let pickerOk = true;

export function mount(el, ctx) {
  el.append(build(ctx));
}

export function unmount() {}

function build(ctx) {
  const { store, api, host, signal } = ctx;
  const project = () => store.getState().project;
  const analyzing = () => Boolean(store.activeJob("analyze"));

  // 還沒有表單內容、但已有開啟的專案：先用專案的路徑填入（要在建立欄位前做）
  const opened = project();
  if (opened && !form.video) {
    for (const key of REQUIRED) form[key] = opened.inputs[key].path;
    form.outputDir = opened.output_dir;
  }

  let creating = false;
  let uploading = 0;
  let analyzeJobId = null;
  let recentButtons = [];

  // ---- 表單欄位 -----------------------------------------------------------

  const inputs = {};
  const pickers = {};
  const infos = {};

  function setField(key, value) {
    form[key] = value;
    inputs[key].value = value;
    inputs[key].classList.remove("is-invalid");
    refreshAll();
  }

  /** 原生選檔；取消時回傳的 path 為 null，什麼都不做。平台不支援時改用貼上路徑。 */
  async function pickPath(kind, onPath) {
    if (!pickerOk) return;
    try {
      const path = await host.pickPath(kind);
      if (path && !signal.aborted) onPath(path);
    } catch (error) {
      if (error?.code === "PICKER_UNSUPPORTED") {
        pickerOk = false;
        toast("這個平台沒有選檔對話框，請直接貼上路徑", { type: "warn" });
        refreshAll();
      } else {
        toastError(error, "選檔失敗");
      }
    }
  }

  function field(key) {
    const input = h("input", {
      class: "input grow mono",
      id: `v-project-${key}`,
      type: "text",
      value: form[key],
      placeholder: PLACEHOLDER[key],
      spellcheck: false,
      autocomplete: "off",
      "aria-label": LABELS[key],
      oninput: (event) => {
        form[key] = event.target.value;
        input.classList.remove("is-invalid");
        refreshAll();
      },
    });
    const picker = h(
      "button",
      { type: "button", class: "btn", onclick: () => pickPath(PICK_KIND[key], (p) => setField(key, p)) },
      "選擇…",
    );
    inputs[key] = input;
    pickers[key] = picker;
    infos[key] = h("div", { class: "v-project-info muted" });
    return h(
      "div",
      { class: "v-project-field" },
      h("label", { class: "v-project-label", for: `v-project-${key}` }, LABELS[key]),
      input,
      picker,
      infos[key],
    );
  }

  // ---- 拖放上傳（SRT／docx）-----------------------------------------------

  const dropStatus = h("span", { class: "v-project-drop-status", role: "status" });

  async function acceptFiles(files) {
    for (const file of files) {
      const kind = fileKind(file.name);
      if (!kind) {
        toast(`「${file.name}」不是 SRT、docx 或影片檔`, { type: "warn" });
        continue;
      }
      const key = kind === "srt" ? "srt" : kind === "docx" ? "outline" : "video";
      uploading += 1;
      refreshAll();
      try {
        // 瀏覽器版會把 SRT／docx 上傳到伺服器；影片拿不到完整路徑，會丟 DROP_UNSUPPORTED
        const path = await host.pathForDroppedFile(file);
        if (path && !signal.aborted) {
          setField(key, path);
          toast(`已接收${LABELS[key]}：${file.name}`, { type: "success" });
        }
      } catch (error) {
        toastError(error, "無法使用這個檔案");
        if (key === "video") inputs.video.focus();
      } finally {
        uploading -= 1;
        refreshAll();
      }
    }
  }

  const dropZone = h(
    "div",
    {
      class: "v-project-drop",
      role: "region",
      "aria-label": "拖放 SRT 或 docx 檔案",
      ondragover: (event) => {
        event.preventDefault(); // 已處理，外殼就不會把檔案當成頁面開啟
        if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
        dropZone.classList.add("is-over");
      },
      ondragleave: () => dropZone.classList.remove("is-over"),
      ondrop: (event) => {
        event.preventDefault();
        dropZone.classList.remove("is-over");
        acceptFiles([...(event.dataTransfer?.files ?? [])]);
      },
    },
    h("p", {}, "把 SRT / docx 拖到這裡；影片請按「選擇…」或貼上路徑（瀏覽器限制）"),
    dropStatus,
  );

  // ---- 分析進度與取消 -----------------------------------------------------

  const progress = createProgress({
    label: "分析進度",
    onCancel: (event) => cancelAnalyze(event.currentTarget),
  });
  progress.el.classList.add("v-project-progress");
  progress.el.hidden = true;
  const cancelButton = progress.el.querySelector(".c-progress-cancel");

  function showJob(job) {
    if (job.kind !== "analyze") {
      refreshAll();
      return;
    }
    analyzeJobId = job.id;
    progress.el.hidden = false;
    cancelButton.disabled = false;
    const running = job.status === "queued" || job.status === "running";
    progress.update({ ...job, message: running ? job.message : "" }); // 結束後不再顯示最後的步驟名稱
    refreshAll();
  }

  async function cancelAnalyze(button) {
    if (!analyzeJobId) return;
    button.disabled = true;
    try {
      await store.cancelJob(analyzeJobId); // 呼叫 POST /api/jobs/{id}/cancel
    } catch (error) {
      button.disabled = false;
      toastError(error, "取消失敗");
    }
  }

  // ---- 建立／重新分析／開啟 -----------------------------------------------

  async function confirmDiscardUnsaved(error, actionLabel) {
    return confirmDialog(
      `目前專案有尚未儲存的修改，無法自動存檔（${error.message}）。仍要放棄未存的修改並${actionLabel}嗎？`,
      { title: "自動存檔失敗", okLabel: `放棄修改並${actionLabel}`, danger: true, signal },
    );
  }

  const normDir = (d) => d.trim().replace(/[/\\]+$/, "");
  const defaultOutDir = (videoPath) => {
    const s = videoPath.trim();
    const slash = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
    const dot = s.lastIndexOf(".");
    const base = dot > slash + 1 ? s.slice(0, dot) : s;
    return `${base}_剪輯輸出`;
  };

  async function create() {
    const missing = REQUIRED.filter((key) => !form[key].trim());
    for (const key of REQUIRED) inputs[key].classList.toggle("is-invalid", missing.includes(key));
    if (missing.length) {
      toast(`請填入${missing.map((key) => LABELS[key]).join("、")}的路徑`, { type: "warn" });
      inputs[missing[0]].focus();
      return;
    }
    const request = {
      video: form.video.trim(),
      srt: form.srt.trim(),
      outline: form.outline.trim(),
      output_dir: form.outputDir.trim() || null,
    };
    const current = project();
    const targetDir = normDir(request.output_dir || defaultOutDir(request.video));
    if (current && targetDir && targetDir === normDir(current.output_dir ?? "")) {
      const ok = await confirmDialog(
        "輸出資料夾與目前開啟的專案相同。這會建立沒有修改的新專案，舊專案檔會改名保留。若要保留既有修改，請改按「重新分析」。確定要繼續嗎？",
        { title: "建立新專案", okLabel: "建立新專案", signal },
      );
      if (!ok || signal.aborted) return;
    }
    creating = true;
    refreshAll();
    try {
      try {
        await store.newProject(request);
      } catch (error) {
        if (error?.code !== "SAVE_FAILED") throw error;
        const ok = await confirmDiscardUnsaved(error, "建立新專案");
        if (!ok || signal.aborted) return;
        await store.newProject({ ...request, discard_unsaved: true });
      }
      if (signal.aborted) return;
      try {
        await store.startAnalyze({ keep_edits: true });
      } catch (error) {
        toastError(error, "專案已建立，但無法開始分析");
      }
    } catch (error) {
      toastError(error, "建立專案失敗");
    } finally {
      creating = false;
      refreshAll();
    }
  }

  async function reanalyze() {
    const p = project();
    if (!p) return;
    const changed = REQUIRED.filter((key) => form[key].trim() !== (p.inputs?.[key]?.path ?? ""));
    if (changed.length) {
      const body = h(
        "div",
        { class: "stack" },
        h("p", {}, "重新分析只會讀取目前專案登記的檔案，不會採用表單中變更的路徑："),
        h(
          "ul",
          {},
          REQUIRED.map((key) =>
            h("li", {}, `${LABELS[key]}：`, h("span", { class: "mono" }, p.inputs?.[key]?.path ?? "")),
          ),
        ),
        h("p", {}, "要更換內容並保留修改，請用新檔覆蓋原本登記的檔案，再按「重新分析」。"),
      );
      const { result } = openModal({
        title: "表單路徑與目前專案不同",
        body,
        signal,
        actions: [
          { label: "關閉", value: "close" },
          { label: "還原表單", value: "restore", primary: true },
        ],
      });
      if ((await result) === "restore" && !signal.aborted) {
        const latest = project();
        if (latest) {
          for (const key of REQUIRED) setField(key, latest.inputs?.[key]?.path ?? "");
          setField("outputDir", latest.output_dir ?? "");
        }
      }
      return;
    }
    try {
      await store.startAnalyze({ keep_edits: true });
    } catch (error) {
      toastError(error, "重新分析失敗");
    }
    refreshAll();
  }

  async function openPath(path) {
    try {
      try {
        await store.openProject(path);
      } catch (error) {
        if (error?.code !== "SAVE_FAILED") throw error;
        const ok = await confirmDiscardUnsaved(error, "開啟其他專案");
        if (!ok || signal.aborted) return;
        await store.openProject(path, { discardUnsaved: true });
      }
    } catch (error) {
      toastError(error, "開啟專案失敗");
    }
  }

  const createButton = h("button", { type: "button", class: "btn btn-primary", onclick: create }, "建立專案並分析");
  const reanalyzeButton = h("button", { type: "button", class: "btn", onclick: reanalyze }, "重新分析（保留我的修改）");
  const pickerHint = h("p", { class: "v-project-hint muted", role: "status" });
  const currentLine = h("p", { class: "v-project-current muted" });

  // ---- 最近專案、開啟專案檔 -----------------------------------------------

  const recentList = h("ul", { class: "v-project-recent" });
  const projectFileInput = h("input", {
    id: "v-project-file",
    class: "input grow mono",
    type: "text",
    placeholder: "專案檔路徑（project.smartcut.json）",
    spellcheck: false,
    autocomplete: "off",
  });
  const projectFilePicker = h(
    "button",
    {
      type: "button",
      class: "btn",
      onclick: () => pickPath(PICK_KIND.projectFile, (p) => (projectFileInput.value = p)),
    },
    "選擇…",
  );
  const openFileButton = h(
    "button",
    {
      type: "button",
      class: "btn",
      onclick: () => {
        const path = projectFileInput.value.trim();
        if (path) openPath(path);
        else toast("請先輸入或選擇專案檔的路徑", { type: "warn" });
      },
    },
    "開啟",
  );

  async function loadRecent() {
    try {
      const entries = await api.getRecent();
      if (signal.aborted) return;
      recentButtons = [];
      const rows = entries.map((entry) => {
        const button = h("button", { type: "button", class: "btn btn-small", onclick: () => openPath(entry.path) }, "開啟");
        recentButtons.push(button);
        return h(
          "li",
          { class: "v-project-recent-item" },
          h(
            "div",
            { class: "v-project-recent-main" },
            h("strong", {}, entry.name),
            h("span", { class: "v-project-path mono muted", title: entry.path }, entry.path),
          ),
          h("span", { class: "muted" }, formatDateTime(entry.opened_at)),
          button,
        );
      });
      clear(recentList).append(...rows);
      if (!rows.length) recentList.append(h("li", { class: "muted" }, "尚無最近專案"));
      refreshAll();
    } catch (error) {
      if (signal.aborted) return;
      clear(recentList).append(h("li", { class: "muted" }, `讀取最近專案失敗：${error.message}`));
    }
  }

  // ---- 環境檢查 -----------------------------------------------------------

  const envBox = h("ul", { class: "v-project-env" }, h("li", { class: "muted" }, "檢查中…"));

  function envRows(env) {
    const STATE = {
      ok: { class: "badge-ok", text: "OK" },
      warn: { class: "badge-warn", text: "注意" },
      bad: { class: "badge-danger", text: "缺少" },
    };
    const row = (label, state, detail, path) =>
      h(
        "li",
        { class: "v-project-env-row" },
        h("span", { class: `badge ${STATE[state].class}` }, STATE[state].text),
        h("strong", {}, label),
        h("span", { class: "muted" }, detail ?? ""),
        path ? h("span", { class: "v-project-path mono muted", title: path }, path) : null,
      );
    const encoders = env.encoders ?? {};
    const vt = Boolean(encoders.h264_videotoolbox);
    return [
      row("ffmpeg", env.ffmpeg?.ok ? "ok" : "bad", env.ffmpeg?.version, env.ffmpeg?.path),
      row("ffprobe", env.ffprobe?.ok ? "ok" : "bad", env.ffprobe?.version, env.ffprobe?.path),
      row(
        "h264_videotoolbox",
        vt && env.videotoolbox_ok ? "ok" : "warn",
        !vt ? "此平台沒有（會改用 libx264）" : env.videotoolbox_ok ? "試跑成功" : "編碼器存在但試跑失敗",
      ),
      row("libx264", encoders.libx264 ? "ok" : "warn", encoders.libx264 ? "" : "沒有此編碼器"),
      env.install_hint ? h("li", { class: "v-project-env-hint" }, env.install_hint) : null,
    ];
  }

  async function loadEnv() {
    try {
      const env = await api.env();
      if (signal.aborted) return;
      clear(envBox).append(...envRows(env).filter(Boolean)); // Node.append 會把 null 變成文字
    } catch (error) {
      if (signal.aborted) return;
      clear(envBox).append(h("li", { class: "v-project-env-hint" }, `環境檢查失敗：${error.message}`));
    }
  }

  // ---- 解析警告 -----------------------------------------------------------

  const warningBox = h("div", { class: "v-project-warn-box" });

  function renderWarnings() {
    const loadWarnings = store.getState().warnings ?? []; // 開啟時的警告（搬移、遷移…）
    const parseWarnings = project()?.outline?.warnings ?? []; // 大綱解析的警告
    const total = loadWarnings.length + parseWarnings.length;
    if (!total) {
      clear(warningBox).append(h("p", { class: "muted" }, "沒有解析警告"));
      return;
    }
    clear(warningBox).append(
      h(
        "details",
        { class: "v-project-warn", open: true },
        h("summary", {}, `解析警告 (${total})`),
        h(
          "ul",
          { class: "v-project-warnings" },
          loadWarnings.map((w) => h("li", {}, w.message, w.path ? h("span", { class: "v-project-warn-raw mono" }, w.path) : null)),
          parseWarnings.map((w) => h("li", {}, w.message, w.raw ? h("span", { class: "v-project-warn-raw" }, w.raw) : null)),
        ),
      ),
    );
  }

  // ---- 狀態同步 -----------------------------------------------------------

  /** 欄位下方的摘要：只有路徑與目前開啟的專案相同時才顯示，避免張冠李戴。 */
  function refreshInfo() {
    const p = project();
    const same = (key) => Boolean(p) && p.inputs?.[key]?.path === form[key].trim();

    if (same("video")) {
      const media = p.media;
      const fps = media ? Math.round((media.fps_num / (media.fps_den || 1)) * 100) / 100 : null;
      infos.video.textContent = [
        formatBytes(p.inputs.video.size),
        media
          ? `${formatDuration(media.duration_ms)}　${media.height}p${fps}　${media.vcodec}/${media.acodec ?? "無聲音"}`
          : "分析後顯示長度與格式",
      ].join("　");
    } else infos.video.textContent = "";

    infos.srt.textContent = same("srt")
      ? [`${store.getState().cues.length} 句`, p.inputs.srt.encoding].filter(Boolean).join("　")
      : "";

    infos.outline.textContent = same("outline")
      ? p.outline
        ? `${p.outline.units.length} 單元 / ${p.outline.axes.length} 主軸`
        : "分析後顯示單元與主軸數"
      : "";
  }

  function refreshAll() {
    const p = project();
    const busy = creating || uploading > 0;
    const job = analyzing();
    const rendering = Boolean(store.activeJob("render"));

    createButton.disabled = busy || job;
    createButton.textContent = creating ? "建立中…" : "建立專案並分析";
    reanalyzeButton.disabled = !p || busy || job || rendering;
    reanalyzeButton.title = rendering ? "輸出進行中，完成或取消後才能重新分析" : "";
    openFileButton.disabled = busy || job;
    for (const button of recentButtons) button.disabled = busy || job;

    for (const picker of Object.values(pickers)) picker.disabled = !pickerOk;
    projectFilePicker.disabled = !pickerOk;
    pickerHint.textContent = pickerOk ? "" : "此平台沒有原生選檔對話框，請直接貼上路徑。";
    pickerHint.hidden = pickerOk;

    dropStatus.textContent = uploading ? "上傳中…" : "";
    currentLine.textContent = p ? `目前開啟：${p.name}　・　待確認 ${pendingCount(p)}` : "尚未開啟專案";
    refreshInfo();
  }

  // ---- 組版與啟動 ---------------------------------------------------------

  const formPanel = h(
    "section",
    { class: "panel v-project-form" },
    h("h2", {}, "新增／編輯專案"),
    currentLine,
    h("div", { class: "v-project-fields" }, field("video"), field("srt"), field("outline"), field("outputDir")),
    dropZone,
    pickerHint,
    h("div", { class: "row v-project-actions" }, createButton, reanalyzeButton),
    progress.el,
  );

  const side = h(
    "div",
    { class: "v-project-side" },
    h(
      "section",
      { class: "panel" },
      h("h2", {}, "最近專案"),
      recentList,
      h(
        "div",
        { class: "v-project-open" },
        h("label", { class: "muted", for: "v-project-file" }, "開啟既有專案檔"),
        h("div", { class: "row" }, projectFileInput, projectFilePicker, openFileButton),
      ),
    ),
    h("section", { class: "panel" }, h("h2", {}, "環境"), envBox),
    h("section", { class: "panel" }, h("h2", {}, "解析警告"), warningBox),
  );

  const root = h("div", { class: "v-project-grid" }, formPanel, side);

  // 專案載入（建立、開啟、分析完成）：表單與警告都要跟上
  ctx.subscribe(EVENTS.PROJECT_LOADED, ({ project: loaded }) => {
    if (loaded) {
      for (const key of REQUIRED) form[key] = loaded.inputs[key].path;
      form.outputDir = loaded.output_dir;
      for (const key of ["video", "srt", "outline", "outputDir"]) inputs[key].value = form[key];
    }
    renderWarnings();
    refreshAll();
    loadRecent();
  });
  ctx.subscribe(EVENTS.PROJECT_CHANGED, () => {
    renderWarnings();
    refreshAll();
  });
  ctx.subscribe(EVENTS.JOB_UPDATE, ({ job }) => showJob(job));

  const active = store.activeJob("analyze");
  if (active) showJob(active);
  renderWarnings();
  refreshAll();
  loadRecent();
  loadEnv();

  return root;
}
