// ?mock=1 用的假後端：以 contracts/examples/*.json 模擬 docs/api.md，方法名稱和 api.js 相同。
// 只改記憶體裡的資料，重新整理就還原。檔案怎麼提供見 docs/frontend.md「mock 模式」。
import { ApiError } from "./api.js";
import { effectiveSpan, isIncluded, isSegmentIncluded, removalApplies, PRODUCTS } from "./store.js";

// smartcut/web/js/ → repo 根目錄的 contracts/examples/
const EXAMPLES_URL = new URL("../../../contracts/examples/", import.meta.url);
const TERMINAL = new Set(["done", "failed", "cancelled"]);
const mockTool = (name, provider, extra) => ({
  name, provider, installed: true, path: `/usr/local/bin/${name}`, version: "1.0 (mock)", auto: true, reason: "",
  models: [], models_note: "", efforts: ["low", "medium", "high"], default_model: null, default_effort: "medium",
  ...extra,
});
const mockModel = (name, note = "", efforts = []) => ({ name, note, efforts });
/** 模擬的 CLI 偵測結果：claude、codex 可用，agy 不支援。 */
const MOCK_TOOLS = [
  mockTool("claude", "Anthropic", {
    models: [mockModel("sonnet", "預設"), mockModel("haiku", "較快、用量較小"), mockModel("opus", "高階，用量大")],
    default_model: "sonnet",
  }),
  mockTool("codex", "OpenAI", {
    models: [mockModel("mock-large", "高階", ["medium", "high"]), mockModel("mock-mini", "平價", ["low", "medium"])],
    default_model: "mock-mini",
  }),
  mockTool("agy", "Google", {
    auto: false, default_effort: null,
    reason: "官方文件沒有提供停用工具的參數，smartcut 不會自動執行它（mock）。",
  }),
];
const ANALYZE_STEPS = [
  [0.02, "讀取影片資訊"],
  [0.05, "解析大綱"],
  [0.07, "讀取逐字稿"],
  [0.27, "掃描關鍵影格"],
  [0.87, "音訊掃描（波形＋靜音）"],
  [1.0, "建立剪輯清單"],
];

const clone = (value) => (value === undefined ? undefined : structuredClone(value));
const now = () => new Date().toISOString();
const fail = (status, code, message) => {
  throw new ApiError(message, { status, code });
};
const sum = (list, fn) => list.reduce((total, x) => total + fn(x), 0);
const length = (span) => span.end_ms - span.start_ms;

async function loadJson(name) {
  const url = new URL(name, EXAMPLES_URL);
  const response = await fetch(url).catch(() => null);
  if (!response?.ok) {
    fail(
      404,
      "MOCK_DATA_MISSING",
      `讀不到 mock 資料 ${url.pathname}。請在 repo 根目錄執行 python -m http.server，` +
        "再開 /smartcut/web/?mock=1",
    );
  }
  return response.json();
}

function hashText(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return (h >>> 0).toString(16).padStart(8, "0").repeat(5);
}

/** 靜音 WAV（8kHz、8-bit、單聲道），讓 <video> 在 mock 模式也能播放與跳轉。 */
function silentWav(durationMs) {
  const samples = Math.ceil(durationMs * 8);
  const bytes = new Uint8Array(44 + samples).fill(128);
  const view = new DataView(bytes.buffer);
  const text = (offset, s) => [...s].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 8000, true);
  view.setUint32(28, 8000, true);
  view.setUint16(32, 1, true);
  view.setUint16(34, 8, true);
  text(36, "data");
  view.setUint32(40, samples, true);
  return URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
}

/**
 * 效能測試用的合成資料：2 小時、剪輯清單共約 rows 列（Segment 最多 2000，其餘是 Removal）。
 */
function stressData(base, rows) {
  const duration = 7_200_000;
  const pad = (n, w) => String(n).padStart(w, "0");
  const cues = [];
  for (let start = 0; start + 3000 <= duration; start += 3500) {
    const n = cues.length + 1;
    cues.push({ id: `C${pad(n, 4)}`, srt_index: n, start_ms: start, end_ms: start + 3000,
      text: `壓力測試字幕第 ${n} 句，法服與科儀的說明。` });
  }
  const segmentCount = Math.min(2000, Math.round(rows * 0.4));
  const gapCount = 20;
  const removalCount = Math.max(0, rows - segmentCount - gapCount);
  const slot = duration / segmentCount;
  const units = Array.from({ length: 10 }, (_, u) => ({
    id: `U${pad(u + 1, 2)}`, no: u + 1, title: `壓力測試單元 ${u + 1}`,
    range: { start_ms: u * 720_000, end_ms: (u + 1) * 720_000, raw: null },
    core: null, raw: "", loc: null, edited: false,
    items: Array.from({ length: 5 }, (_, i) => ({
      id: `U${pad(u + 1, 2)}-${pad(i + 1, 2)}`, no: i + 1, title: `細項 ${u + 1}.${i + 1}`,
      desc: "", ranges: [], student_note: null, raw: "", loc: null, edited: false,
    })),
  }));
  const segments = Array.from({ length: segmentCount }, (_, k) => {
    const item = Math.floor((k * 50) / segmentCount);
    const unit = units[Math.floor(item / 5)];
    const start = Math.round(k * slot);
    const span = { start_ms: start, end_ms: Math.round(start + slot * 0.9) };
    const ranges = unit.items[item % 5].ranges;
    ranges.push({ ...span, raw: null });
    const pending = k % 97 === 0;
    return {
      id: `S${pad(k + 1, 4)}`, unit_id: unit.id, item_id: unit.items[item % 5].id, axis_ids: [],
      range_index: ranges.length - 1, outline: span, snapped: span, user: null, cue_ids: null,
      flags: pending ? ["PENDING_REVIEW"] : [],
      match: { verdict: "unknown", score: null, method: "heuristic", evidence: "",
        evidence_cue_ids: [], suggestion_id: null },
      overlap: [], note: "", locked: false,
    };
  });
  const gaps = Array.from({ length: gapCount }, (_, k) => {
    const start = Math.round((k + 0.5) * (duration / gapCount));
    return { id: `G${pad(k + 1, 3)}`, span: { start_ms: start, end_ms: start + 1500 }, cue_ids: [],
      text: "（空檔字幕）", prev_seg: null, next_seg: null, decision: "pending" };
  });
  const kinds = ["silence", "restart", "repeat", "offtopic"];
  const removals = Array.from({ length: removalCount }, (_, k) => {
    const start = Math.round((k + 0.25) * (duration / removalCount));
    const kind = kinds[k % kinds.length];
    return { id: `R${pad(k + 1, 4)}`, kind, span: { start_ms: start, end_ms: start + 400 },
      cue_ids: [], removed_text: "", reason: `壓力測試：${kind}`, confidence: 0.5,
      source: kind === "silence" ? "silencedetect" : "heuristic", decision: "pending" };
  });
  const axes = Array.from({ length: 7 }, (_, a) => ({
    id: `A${pad(a + 1, 2)}`, no: a + 1, title: `壓力測試主軸 ${a + 1}`, unit_nos: [a + 1],
    ranges: [units[a].range], raw: "", loc: null, edited: false,
  }));
  const project = clone(base);
  project.name = "壓力測試專案";
  project.media.duration_ms = duration;
  Object.assign(project.outline, { axes, units, review_notes: [], outline_issues: [], warnings: [] });
  Object.assign(project.cutlist, { segments, gaps, removals, issues: [] });
  project.highlights = { candidates: [], order: [] };
  project.typos = [];
  project.suggestions = [];
  project.last_render = [];
  project.selections = { unit_clips: {}, axis_clips: {}, condensed: {}, highlights: {} };
  const specs = units.map((u) => ({
    key: `unit:${u.id}`, product: "unit_clips", student: false, display_title: u.title,
    filename_stem: `${pad(u.no, 2)}_${u.title}`, subdir: "單元", encode: "copy",
    pieces: [], expected_duration_ms: 648_000, est_seconds: 5,
    subtitle: { sidecar_srt: true, ass: false, title_levels: ["unit", "item"],
      title_mode: "first_n", first_n_ms: 5000 },
    warnings: [],
  }));
  return { project, cues, plan: specs };
}

/**
 * @param {object} [options]
 * @param {number} [options.delayMs] 每個呼叫的模擬延遲。
 * @param {number} [options.jobMs] 分析工作的總時間；每支渲染約 jobMs/5。
 * @param {number} [options.stress] >0 時換成合成的大資料（約 stress 列）。
 * @param {boolean} [options.empty] 一開始沒有開啟專案。
 * @param {boolean} [options.noPicker] pick() 回 501 PICKER_UNSUPPORTED。
 * @param {boolean} [options.peaksPending] 第一次 getPeaks() 回 {pending: Job}。
 */
export async function createMockApi({
  delayMs = 30,
  jobMs = 6000,
  stress = 0,
  empty = false,
  noPicker = false,
  peaksPending = false,
} = {}) {
  let [example, cues, plan] = await Promise.all(
    ["project.example.json", "cues.example.json", "render_specs.example.json"].map(loadJson),
  );
  if (stress > 0) ({ project: example, cues, plan } = stressData(example, stress));

  const projectPath = `${example.output_dir}/project.smartcut.json`;
  let project = empty ? null : clone(example);
  const jobs = new Map(); // id -> {job, started, onDone, total}
  let jobSeq = 0;
  let videoUrl = null;
  let peaksAsked = false;

  // ---- 共用 ----------------------------------------------------------------

  async function step() {
    await new Promise((r) => setTimeout(r, delayMs));
    jobs.forEach(tick);
  }
  const need = () => project ?? fail(404, "NO_PROJECT", "還沒有開啟專案");
  const running = (kind) => [...jobs.values()].some((e) => e.job.kind === kind && !TERMINAL.has(e.job.status));
  const byId = (list, itemId) => list?.find((x) => x.id === itemId) ?? fail(404, "NOT_FOUND", `找不到 ${itemId}`);
  const cutlist = () => need().cutlist ?? fail(404, "NOT_FOUND", "尚未分析");
  const outline = () => need().outline ?? fail(404, "NOT_FOUND", "尚未分析");
  const nextId = (list, prefix, width) =>
    prefix + String(Math.max(0, ...list.map((x) => Number(x.id.slice(prefix.length)))) + 1).padStart(width, "0");
  const cuesIn = (span) => cues.filter((c) => c.start_ms < span.end_ms && c.end_ms > span.start_ms);
  const midCue = (ms) => cues.some((c) => c.start_ms < ms && ms < c.end_ms);

  /** 所有編輯端點：回傳 EditResponse。 */
  async function edit(mutate, extra = {}) {
    await step();
    need();
    if (running("analyze")) fail(409, "JOB_RUNNING", "分析工作執行中，暫時不能編輯");
    const item = mutate();
    if (extra.reanalyze_needed) {
      project.reanalyze_needed = true;
      project.review = { confirmed_at: null, confirmed_hash: null };
    }
    project.updated_at = now();
    return { item: clone(item), estimates: estimates(), reanalyze_needed: false, ...extra };
  }

  function estimates() {
    const out = Object.fromEntries(PRODUCTS.map((p) => [p, { count: 0, total_ms: 0 }]));
    const cl = project?.cutlist;
    if (!cl) return out;
    const included = (product, s) => isSegmentIncluded(project, product, s);
    for (const unit of project.outline.units) {
      const segs = cl.segments.filter((s) => s.unit_id === unit.id && included("unit_clips", s));
      if (!segs.length) continue;
      out.unit_clips.count += 1;
      out.unit_clips.total_ms += sum(segs, (s) => length(effectiveSpan(s)));
    }
    for (const axis of project.outline.axes) {
      if (!isIncluded(project, "axis_clips", axis.id)) continue;
      out.axis_clips.count += 1;
      out.axis_clips.total_ms += sum(axis.ranges, length);
    }
    const cut =
      sum(cl.removals.filter((r) => removalApplies(r, project.settings)), (r) => length(r.span)) +
      sum(cl.gaps.filter((g) => g.decision === "delete"), (g) => length(g.span)) +
      sum(cl.segments.filter((s) => !included("condensed", s)), (s) => length(effectiveSpan(s)));
    out.condensed = { count: 1, total_ms: Math.max(0, project.media.duration_ms - cut) };
    const picked = project.highlights.candidates.filter((c) => c.selected);
    // 精華扣掉已套用的刪除（plan.py）；只照範例資料需要的行為，不重寫規劃器
    const applied = cl.removals.filter((r) => r.decision === "apply").map((r) => r.span);
    const kept = (c) => {
      const s = effectiveSpan(c);
      return length(s) - sum(applied, (r) => Math.max(0, Math.min(s.end_ms, r.end_ms) - Math.max(s.start_ms, r.start_ms)));
    };
    out.highlights = { count: picked.length ? 1 : 0, total_ms: sum(picked, kept) };
    return out;
  }

  function setIssue(code, ref, on, issue) {
    const issues = project.cutlist.issues.filter((i) => !(i.code === code && i.refs.includes(ref)));
    if (on) issues.push({ id: nextId(project.cutlist.issues, "I", 3), code, refs: [ref], ...issue });
    project.cutlist.issues = issues;
  }

  function currentHash() {
    const p = need();
    const cl = p.cutlist;
    return hashText(
      JSON.stringify([
        cl?.segments.map((s) => [s.id, effectiveSpan(s), s.user !== null, s.locked, s.snapped]),
        cl?.gaps.map((g) => [g.id, g.decision]),
        cl?.removals.map((r) => [r.id, r.decision, r.span]),
        p.selections,
        p.student,
        p.outputs,
        p.typos.filter((t) => t.decision === "fixed"),
        p.highlights,
        p.settings.title_track,
      ]),
    );
  }

  // ---- 剪輯清單的修改（單筆與批次共用） ------------------------------------

  function editSegment(segId, body) {
    const s = byId(cutlist().segments, segId);
    if ("user" in body) {
      s.user = clone(body.user);
      s.locked = body.user !== null;
      const bad = Boolean(s.user) && (midCue(s.user.start_ms) || midCue(s.user.end_ms));
      s.flags = s.flags.filter((f) => f !== "MID_CUE_MANUAL");
      if (bad) s.flags.push("MID_CUE_MANUAL");
      setIssue("MID_CUE_MANUAL", segId, bad,
        { severity: "warn", message: `${segId} 的切點被手動調整到句子中間` });
    }
    if ("locked" in body) s.locked = body.locked;
    if ("note" in body) s.note = body.note;
    if ("verdict" in body) {
      s.match = { ...s.match, verdict: body.verdict, method: "user" };
      if (body.verdict === "match") {
        s.flags = s.flags.filter((f) => f !== "PENDING_REVIEW" && f !== "MISMATCH_SUSPECT");
        setIssue("MISMATCH_SUSPECT", segId, false);
      }
    }
    return s;
  }

  function editGap(gapId, body) {
    const gap = byId(cutlist().gaps, gapId);
    gap.decision = body.decision;
    setIssue("GAP_PENDING", gapId, body.decision === "pending",
      { severity: "pending", message: `空檔 ${gapId} 尚未決定併入或刪除` });
    return gap;
  }

  function editRemoval(removalId, body) {
    const r = byId(cutlist().removals, removalId);
    if (body.decision) r.decision = body.decision;
    if (body.reason !== undefined && body.reason !== null) r.reason = body.reason;
    if (body.span) {
      r.span = clone(body.span);
      const inside = cuesIn(r.span);
      r.cue_ids = inside.map((c) => c.id);
      r.removed_text = inside.map((c) => c.text).join("\n");
    }
    return r;
  }

  function reviewStatus() {
    const p = need();
    const hash = currentHash();
    const cl = p.cutlist;
    return {
      current_hash: hash,
      confirmed_hash: p.review.confirmed_hash,
      confirmed_at: p.review.confirmed_at,
      up_to_date: p.review.confirmed_hash === hash,
      pending: {
        issues: cl?.issues.filter((i) => i.severity === "pending").length ?? 0,
        gaps: cl?.gaps.filter((g) => g.decision === "pending").length ?? 0,
        removals: cl?.removals.filter((r) => r.decision === "pending" && r.kind !== "silence").length ?? 0,
        typos: p.typos.filter((t) => t.decision === "pending").length,
        suggestions: p.suggestions.filter((s) => s.status === "open").length,
        mid_cue_manual: cl?.segments.filter((s) => s.flags.includes("MID_CUE_MANUAL")).length ?? 0,
      },
    };
  }

  function currentPlan() {
    const p = need();
    return plan
      .filter((spec) => {
        const node = spec.key.split(":")[1];
        return (
          p.outputs.products[spec.product].enabled && (!node || isIncluded(p, spec.product, node))
        );
      })
      .map((spec) => ({
        ...clone(spec),
        // 範例有已套用的刪除，後端在 copy 時精華也會改重新編碼，所以精華固定用範例的 reencode
        encode: spec.product === "highlights" ? spec.encode : p.outputs.products[spec.product].encode,
        filename_stem: p.outputs.filename_overrides[spec.key] ?? spec.filename_stem,
      }));
  }

  // ---- 背景工作（依經過時間推進，不用計時器） ------------------------------

  function addJob(kind, total, { children = [], onDone, message = "" } = {}) {
    jobSeq += 1;
    const job = {
      id: `mockjob${String(jobSeq).padStart(4, "0")}`, kind, status: "running", progress: 0,
      eta_s: total / 1000, message,
      children: children.map((key) => ({ key, status: "queued", progress: 0, eta_s: null })),
      error: null, started_at: now(), finished_at: null, result: null,
    };
    jobs.set(job.id, { job, started: Date.now(), total: Math.max(1, total), onDone });
    return clone(job);
  }

  function tick(entry) {
    const { job, started, total, onDone } = entry;
    if (TERMINAL.has(job.status)) return;
    job.progress = Math.min(1, (Date.now() - started) / total);
    job.eta_s = ((1 - job.progress) * total) / 1000;
    if (job.kind === "analyze") {
      job.message = ANALYZE_STEPS.find(([end]) => job.progress <= end)?.[1] ?? "";
    }
    const n = job.children.length;
    job.children.forEach((child, i) => {
      child.progress = Math.min(1, Math.max(0, job.progress * n - i));
      child.status = child.progress >= 1 ? "done" : child.progress > 0 ? "running" : "queued";
      child.eta_s = child.status === "running" ? ((1 - child.progress) * total) / n / 1000 : null;
    });
    if (job.progress >= 1) {
      job.status = "done";
      job.eta_s = 0;
      job.finished_at = now();
      job.result = onDone?.(job) ?? null;
    }
  }

  const getEntry = (jobId) => jobs.get(jobId) ?? fail(404, "NOT_FOUND", "找不到這個工作");

  function renderResults({ specs, target }, job) {
    return specs.map((spec, i) => {
      const done = job.children[i].status === "done";
      const stem = [target.output_dir, spec.subdir, spec.filename_stem].filter(Boolean).join("/");
      return {
        key: spec.key,
        status: done ? "done" : "cancelled",
        files: done
          ? [
              { path: `${stem}.mp4`, kind: "video", size: spec.expected_duration_ms * 700 },
              { path: `${stem}.標題.srt`, kind: "title_srt", size: 1204 },
              { path: `${stem}.逐字.srt`, kind: "speech_srt", size: 20480 },
            ]
          : [],
        measured: [],
        duration_ms: done ? spec.expected_duration_ms : 0,
        duration_error_ms: 0,
        encoder: spec.encode === "copy" ? "copy" : "libx264",
        warnings: spec.warnings,
        error: null,
        finished_at: now(),
      };
    });
  }

  function mergeRenderResults(previous, results) {
    const current = new Set(results.map((r) => r.key));
    const earlier = (previous ?? []).filter(
      (r) => !current.has(r.key) && r.status === "done" && r.files?.some((f) => f.kind === "video"),
    );
    return [...earlier, ...results];
  }

  function opened(warnings = []) {
    return { path: projectPath, project: clone(project), warnings };
  }

  // ---- API -----------------------------------------------------------------

  return {
    setProjectId() {},
    async health() {
      await step();
      return { ok: true, version: "mock", contract_version: "5.0.0" };
    },
    async env() {
      await step();
      const ok = (path) => ({ path, version: "7.1 (mock)", ok: true });
      return {
        ffmpeg: ok("/opt/homebrew/bin/ffmpeg"), ffprobe: ok("/opt/homebrew/bin/ffprobe"),
        encoders: { h264_videotoolbox: true, libx264: true, aac: true }, videotoolbox_ok: true,
        platform: "darwin", can_reveal: true, python: "3.13", llm_sdk_installed: true, llm_key_present: true,
        install_hint: null,
      };
    },

    async newProject(request) {
      await step();
      for (const key of ["video", "srt", "outline"]) {
        const value = request?.[key];
        if (!value || value.includes("missing")) fail(400, "INPUT_NOT_FOUND", `找不到輸入檔：${key}`);
      }
      project = clone(example);
      Object.assign(project, {
        name: request.name || example.name, created_at: now(), updated_at: now(),
        id: crypto.randomUUID(), media: null, outline: null, cutlist: null,
        highlights: { candidates: [], order: [] }, typos: [], suggestions: [], last_render: [],
        selections: { unit_clips: {}, axis_clips: {}, condensed: {}, highlights: {} },
        review: { confirmed_at: null, confirmed_hash: null }, reanalyze_needed: false,
        output_dir: request.output_dir || example.output_dir,
      });
      project.inputs.video.path = request.video;
      project.inputs.srt.path = request.srt;
      project.inputs.outline.path = request.outline;
      return opened();
    },
    async openProject(path) {
      await step();
      if (!path || path.includes("missing")) fail(404, "NOT_FOUND", "找不到專案檔");
      project = clone(example);
      return opened();
    },
    async getProject() {
      await step();
      return clone(need());
    },
    async getOpenProject() {
      await step();
      return { path: projectPath, project: clone(need()) };
    },
    async getProjectStatus() {
      await step();
      need();
      return { dirty: false, save_error: null, changed_on_disk: false, warnings: [] };
    },
    async putProjectUi(ui) {
      await step();
      need().ui = clone(ui);
      return { item: clone(ui), estimates: estimates(), reanalyze_needed: false };
    },
    async saveProject() {
      await step();
      need();
      return { path: projectPath, saved_at: now() };
    },
    async getRecent() {
      await step();
      return [
        { path: projectPath, name: example.name, opened_at: "2026-12-24T10:03:00+08:00" },
        { path: "/Users/teacher/課程/1214課程_剪輯輸出/project.smartcut.json",
          name: "2026-12-14 小法課程", opened_at: "2026-12-17T21:40:00+08:00" },
      ];
    },
    async pick(kind) {
      await step();
      if (noPicker) fail(501, "PICKER_UNSUPPORTED", "這個平台沒有原生選檔對話框，請貼上路徑");
      const paths = {
        video: example.inputs.video.path, srt: example.inputs.srt.path,
        docx: example.inputs.outline.path, dir: example.output_dir, project: projectPath,
      };
      return { path: paths[kind] ?? null };
    },
    async upload(kind, file) {
      await step();
      return { path: `/mock/uploads/${file.name}` };
    },
    async reveal(path) {
      await step();
      console.info("[mock] 在 Finder 顯示", path);
      return { ok: true };
    },

    mediaVideoUrl() {
      videoUrl ??= silentWav((project ?? example).media?.duration_ms ?? example.media.duration_ms);
      return videoUrl;
    },
    async getPeaks(pps) {
      await step();
      if (![100, 20, 4, 1].includes(pps)) fail(400, "BAD_REQUEST", "pps 只能是 100、20、4、1");
      const duration = need().media?.duration_ms ?? example.media.duration_ms;
      if (peaksPending && !peaksAsked) {
        peaksAsked = true;
        return { pending: addJob("peaks", jobMs / 3, { message: "計算波形" }) };
      }
      const data = new Int8Array(Math.ceil((duration * pps) / 1000));
      for (let k = 0; k < data.length; k += 1) data[k] = 1 + (k % 3);
      for (const c of cues) {
        const first = Math.floor((c.start_ms * pps) / 1000);
        const last = Math.min(data.length, Math.ceil((c.end_ms * pps) / 1000));
        for (let k = first; k < last; k += 1) data[k] = 30 + ((k * 37 + c.srt_index * 11) % 80);
      }
      return { data, pps, durationMs: duration, count: data.length };
    },
    async getCues({ fixed = false } = {}) {
      await step();
      const p = need();
      const out = clone(cues);
      if (fixed) {
        for (const t of p.typos) {
          const cue = out.find((c) => c.id === t.cue_id);
          if (t.decision !== "fixed" || !t.fixed_text || !cue) continue;
          if (cue.text.slice(t.char_start, t.char_end) !== t.original) continue;
          cue.text = cue.text.slice(0, t.char_start) + t.fixed_text + cue.text.slice(t.char_end);
        }
      }
      return out;
    },

    patchOutlineNode: (nodeId, body) =>
      edit(() => {
        const tree = outline();
        const list = nodeId.startsWith("A")
          ? tree.axes
          : nodeId.includes("-")
            ? tree.units.flatMap((u) => u.items)
            : tree.units;
        const node = byId(list, nodeId);
        Object.assign(node, clone(body), { edited: true });
        if (body.ranges && nodeId.includes("-")) {
          for (const s of project.cutlist.segments.filter((x) => x.item_id === nodeId)) {
            const range = body.ranges[s.range_index];
            if (!range) continue;
            s.outline = { start_ms: range.start_ms, end_ms: range.end_ms };
            s.snapped = { ...s.outline };
          }
        }
        return node;
      }),

    patchSegment: (segId, body) => edit(() => editSegment(segId, body)),
    patchGap: (gapId, body) => edit(() => editGap(gapId, body)),
    patchRemoval: (removalId, body) => edit(() => editRemoval(removalId, body)),
    batchCutlist: (ops) =>
      edit(() => {
        const run = { segment: editSegment, gap: editGap, removal: editRemoval };
        const before = clone(cutlist());
        try {
          for (const op of ops) run[op.kind](op.target_id, op.patch);
        } catch (error) {
          project.cutlist = before;
          throw error;
        }
        return project.cutlist;
      }),

    addRemoval: (create) =>
      edit(() => {
        const list = cutlist().removals;
        const inside = cuesIn(create.span);
        const r = {
          id: nextId(list, "R", 4), kind: "manual", span: clone(create.span),
          cue_ids: inside.map((c) => c.id), removed_text: inside.map((c) => c.text).join("\n"),
          reason: create.reason ?? "手動刪除", confidence: 1, source: "user",
          decision: create.decision ?? "apply",
        };
        list.push(r);
        list.sort((a, b) => a.span.start_ms - b.span.start_ms);
        return r;
      }),

    putSelections: (product, map) =>
      edit(() => {
        if (!PRODUCTS.includes(product)) fail(400, "BAD_REQUEST", "未知的成品");
        project.selections[product] = clone(map);
        return project.selections;
      }),

    patchHighlight: (highlightId, body) =>
      edit(() => {
        const state = need().highlights;
        const c = byId(state.candidates, highlightId);
        if ("selected" in body) {
          c.selected = body.selected;
          if (!body.selected) state.order = state.order.filter((x) => x !== highlightId);
          else if (!state.order.includes(highlightId)) state.order.push(highlightId);
        }
        if ("user" in body) c.user = clone(body.user);
        return c;
      }),

    putHighlightOrder: (order) =>
      edit(() => {
        order.forEach((x) => byId(project.highlights.candidates, x));
        project.highlights.order = [...order];
        return project.highlights;
      }),

    regenerateHighlights: () => edit(() => need().highlights),

    patchTypo: (typoId, body) =>
      edit(() => {
        const t = byId(need().typos, typoId);
        const fixed = body.decision === "fixed" ? body.fixed_text || t.suggestion : null;
        const other = fixed === null ? null : project.typos.find((x) => x.id !== t.id && x.cue_id === t.cue_id &&
          x.decision === "fixed" && x.char_start < t.char_end && x.char_end > t.char_start);
        if (other) {
          fail(409, "CONFLICT", `和已修正的錯字 ${other.id}（${other.original}→${other.fixed_text}）範圍重疊，請先把 ${other.id} 還原為待處理`);
        }
        t.decision = body.decision;
        t.fixed_text = fixed;
        return t;
      }),

    async putSettings(settings) {
      const stale = (s) => JSON.stringify([s.silence, s.snap, { ...s.heuristics, unreviewed_policy: null }]);
      const reanalyze = Boolean(project?.cutlist) && stale(project.settings) !== stale(settings);
      return edit(() => (project.settings = clone(settings)), { reanalyze_needed: reanalyze });
    },
    putOutputs: (outputs) => edit(() => (project.outputs = clone(outputs))),
    putStudent: (student) => edit(() => (project.student = clone(student))),

    acceptSuggestion: (sid) =>
      edit(() => {
        const s = byId(need().suggestions, sid);
        if (s.status === "rejected") fail(409, "CONFLICT", "建議已經拒絕，無法改為接受");
        if (s.status === "accepted") return s;
        if (s.task === "match") {
          const seg = byId(cutlist().segments, s.target_id);
          if (seg.locked || seg.match.method === "user") {
            fail(409, "CONFLICT", "段落已手動鎖定或由你標記過，無法套用建議");
          }
          seg.match = { ...seg.match, verdict: s.payload.verdict, method: "llm",
            evidence: s.payload.reason ?? "", suggestion_id: sid };
        } else if (s.task === "typo") {
          const t = project.typos.find((x) => x.id === s.target_id);
          if (t) Object.assign(t, { decision: "fixed", fixed_text: s.payload.suggestion });
        }
        s.status = "accepted";
        return s;
      }),
    rejectSuggestion: (sid) =>
      edit(() => Object.assign(byId(need().suggestions, sid), { status: "rejected" })),

    async getEstimates() {
      await step();
      need();
      return estimates();
    },
    async getPlan() {
      await step();
      return currentPlan();
    },
    async getReview() {
      await step();
      return reviewStatus();
    },
    async confirm(hash) {
      await step();
      if (need().reanalyze_needed) fail(409, "REANALYZE_REQUIRED", "大綱或分析參數改過，剪輯清單還是舊的結果，請先重新分析再確認");
      if (hash !== currentHash()) fail(409, "HASH_MISMATCH", "確認後內容又有修改，請重新確認");
      project.review = { confirmed_at: now(), confirmed_hash: hash };
      return reviewStatus();
    },

    async analyze({ keep_edits = true } = {}) {
      await step();
      need();
      if (running("analyze")) fail(409, "JOB_RUNNING", "分析工作已在執行");
      if (running("render")) fail(409, "JOB_RUNNING", "輸出還在執行，請等它完成或取消後再重新分析");
      const target = project;
      return addJob("analyze", jobMs, {
        onDone: () => {
          // 保留修改＝已分析過的專案沿用目前資料；否則換回範例資料
          if (!keep_edits || target.cutlist === null) {
            for (const key of ["media", "outline", "cutlist", "highlights", "typos", "suggestions"]) {
              target[key] = clone(example[key]);
            }
          }
          target.review = { confirmed_at: null, confirmed_hash: null };
          target.reanalyze_needed = false;
          return { project_updated: true };
        },
      });
    },
    async render({ keys = null } = {}) {
      await step();
      need();
      if (running("render")) fail(409, "JOB_RUNNING", "已有輸出工作在執行");
      if (project.reanalyze_needed) {
        fail(409, "REANALYZE_REQUIRED", "字幕、大綱或分析參數改過，剪輯清單還是舊的結果，請先重新分析再輸出");
      }
      if (project.review.confirmed_hash !== currentHash()) {
        fail(409, "CONFIRM_REQUIRED", "尚未確認剪輯清單，或確認後又有修改");
      }
      const specs = currentPlan().filter((s) => !keys || keys.includes(s.key));
      if (!specs.length) fail(400, "BAD_REQUEST", "沒有可輸出的項目");
      const work = { specs, target: project }; // 期間可能換專案：結果只屬於開始輸出時的那個
      const job = addJob("render", specs.length * (jobMs / 5), {
        children: specs.map((s) => s.key),
        onDone: (finished) => {
          const results = renderResults(work, finished);
          work.target.last_render = mergeRenderResults(work.target.last_render, results);
          return { results };
        },
      });
      Object.assign(jobs.get(job.id), work);
      return job;
    },
    async getJobs() {
      await step();
      return [...jobs.values()].map((e) => clone(e.job)).reverse();
    },
    async getJob(jobId) {
      await step();
      return clone(getEntry(jobId).job);
    },
    async cancelJob(jobId) {
      await step();
      const entry = getEntry(jobId);
      const { job } = entry;
      if (!TERMINAL.has(job.status)) {
        job.status = "cancelled";
        job.finished_at = now();
        job.eta_s = null;
        job.children.forEach((c) => {
          if (c.status !== "done") c.status = "cancelled";
        });
        if (job.kind === "render") {
          const results = renderResults(entry, job);
          entry.target.last_render = mergeRenderResults(entry.target.last_render, results);
          job.result = { results };
        }
      }
      return clone(job);
    },

    exportCsvUrl: () => "data:text/csv;charset=utf-8,%EF%BB%BFid%2Ctype%0D%0A",
    async importCsv(_data, { dryRun = false } = {}) {
      await step();
      need();
      return { changed: [], rejected: [], unknown_ids: [], applied: !dryRun };
    },
    async llmExport(task) {
      await step();
      const dir = `${need().output_dir}/llm`;
      return { paths: [`${dir}/${task}_prompt.md`, `${dir}/${task}_input.json`] };
    },
    async llmImport() {
      await step();
      need();
      return { task: "match", total: 0, accepted: [], rejected: [], skipped_locked: [] };
    },
    async llmEstimate() {
      await step();
      return { chars: sum(cues, (c) => c.text.length), model: need().settings.llm.model };
    },
    async llmRun(task) {
      await step();
      if (!need().settings.llm.api_enabled) fail(403, "LLM_DISABLED", "尚未啟用 Claude API 分析");
      return addJob("llm", jobMs, { onDone: () => ({ task, total: 0, accepted: [], rejected: [], skipped_locked: [] }) });
    },
    async llmTools() {
      await step();
      return { tools: clone(MOCK_TOOLS) };
    },
    async llmRescanTools() {
      await step();
      return { tools: clone(MOCK_TOOLS) };
    },
    async llmCliEstimate(task, { tool, model, effort }) {
      await step();
      need();
      const info = MOCK_TOOLS.find((t) => t.name === tool && t.auto);
      if (!info) fail(412, "LLM_UNAVAILABLE", `無法用 ${tool} 自動分析`);
      if (model && !/^[A-Za-z0-9][A-Za-z0-9._:/[\]-]{0,99}$/.test(model)) fail(400, "BAD_REQUEST", `模型名稱不合法：'${model}'`);
      return {
        tool, provider: info.provider, model: model || info.default_model, effort: effort ?? info.default_effort,
        calls: 3, chars: sum(cues, (c) => c.text.length),
      };
    },
    async llmCliRun(task, { tool }) {
      await step();
      if (!need().settings.llm.cli_enabled) fail(403, "LLM_DISABLED", "尚未啟用訂閱版 CLI 分析");
      return addJob("llm", jobMs, {
        message: `${tool} 分析（模擬）`,
        onDone: () => ({ task, total: 0, accepted: [], rejected: [], skipped_locked: [], undetermined: [] }),
      });
    },
  };
}
