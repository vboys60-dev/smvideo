// 宿主能力（選檔、在 Finder 顯示、拖放取路徑）。瀏覽器版呼叫後端；
// 之後 Electron 版在 preload 提供 window.smartcutHost = {pickPath, reveal, getPathForFile}，
// 其他程式不用改。
import { ApiError } from "./api.js";

const EXTENSIONS = {
  video: ["mp4", "mov", "mkv", "m4v", "webm"],
  srt: ["srt"],
  docx: ["docx"],
};

/** 依副檔名判斷 "video"｜"srt"｜"docx"｜null。 */
export function fileKind(name) {
  const ext = String(name).toLowerCase().split(".").pop();
  return Object.keys(EXTENSIONS).find((kind) => EXTENSIONS[kind].includes(ext)) ?? null;
}

export function createHost(api, bridge = globalThis.smartcutHost) {
  return {
    kind: bridge ? "electron" : "browser",

    /**
     * 原生選檔對話框。kind: video｜srt｜docx｜dir｜project。
     * 使用者取消回傳 null；平台不支援時丟 ApiError(code="PICKER_UNSUPPORTED")，請改用貼上路徑。
     */
    async pickPath(kind, { startDir = null } = {}) {
      if (bridge?.pickPath) return bridge.pickPath(kind, { startDir });
      return (await api.pick(kind, startDir)).path;
    },

    /** 在 Finder 顯示。 */
    async reveal(path) {
      if (bridge?.reveal) return bridge.reveal(path);
      await api.reveal(path);
    },

    /**
     * 拖放進來的 File → 可以交給 /api/project/new 的路徑。
     * 瀏覽器版：SRT／docx 上傳內容；影片丟 ApiError(code="DROP_UNSUPPORTED")。
     */
    async pathForDroppedFile(file) {
      if (bridge?.getPathForFile) return bridge.getPathForFile(file);
      const kind = fileKind(file.name);
      if (kind === "srt" || kind === "docx") return (await api.upload(kind, file)).path;
      const message =
        kind === "video"
          ? "瀏覽器拿不到影片的完整路徑，請按「選擇…」或貼上路徑"
          : "只接受 SRT 或 docx 檔";
      throw new ApiError(message, { code: "DROP_UNSUPPORTED" });
    },
  };
}
