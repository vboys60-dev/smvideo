// 時間格式化與解析。全專案的時間一律是整數毫秒。

const pad = (n, w = 2) => String(n).padStart(w, "0");

/**
 * 時間點 "HH:MM:SS.mmm"。
 * @param {number} ms
 * @param {{digits?: 0|1|2|3}} [opts] 小數位數（無條件捨去），預設 3。
 */
export function formatTime(ms, { digits = 3 } = {}) {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "--:--:--";
  const t = Math.max(0, Math.floor(ms));
  const h = Math.floor(t / 3600000);
  const m = Math.floor(t / 60000) % 60;
  const s = Math.floor(t / 1000) % 60;
  const head = `${pad(h)}:${pad(m)}:${pad(s)}`;
  return digits > 0 ? `${head}.${pad(t % 1000, 3).slice(0, digits)}` : head;
}

/** 長度 "M:SS" 或 "H:MM:SS"（四捨五入到秒）。 */
export function formatDuration(ms) {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "-";
  const sign = ms < 0 ? "-" : "";
  const total = Math.round(Math.abs(ms) / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor(total / 60) % 60;
  const s = total % 60;
  return sign + (h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`);
}

/** 區間 "00:00:00–00:00:37"。 */
export function formatSpan(span, opts = { digits: 0 }) {
  if (!span) return "-";
  return `${formatTime(span.start_ms, opts)}–${formatTime(span.end_ms, opts)}`;
}

/**
 * 解析使用者輸入的時間。接受 "H:MM:SS(.mmm)"、"MM:SS(.mmm)"、全形字元、逗號小數點。
 * 不合法回傳 null。
 * @param {string} text
 * @returns {number|null}
 */
export function parseTime(text) {
  if (typeof text !== "string") return null;
  const s = text.normalize("NFKC").trim().replace(",", ".");
  const m = /^(?:(\d{1,2}):)?(\d{1,3}):(\d{1,2})(?:\.(\d{1,3}))?$/.exec(s);
  if (!m) return null;
  const hours = m[1] === undefined ? 0 : Number(m[1]);
  const minutes = Number(m[2]);
  const seconds = Number(m[3]);
  if (seconds > 59 || (m[1] !== undefined && minutes > 59)) return null;
  const frac = m[4] ? Number(m[4].padEnd(3, "0")) : 0;
  return ((hours * 60 + minutes) * 60 + seconds) * 1000 + frac;
}

/** Job.eta_s → "剩餘約 0:40"；沒有值回空字串。 */
export function formatEta(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "";
  return `剩餘約 ${formatDuration(seconds * 1000)}`;
}

/** ISO 8601 → "12/24 10:03"（本地時區）。 */
export function formatDateTime(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return "-";
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
