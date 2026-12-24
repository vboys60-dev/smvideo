// 影片播放器＋兩條字幕的即時預覽（T33）。用原生 <video>，串流靠伺服器的 Range 支援。
// 樣式在 css/views/timeline.css（class 用 v-timeline-*）。
import { h } from "./dom.js";
import { formatTime } from "../js/util/time.js";

const RATES = [0.75, 1, 1.25, 1.5, 2];

/**
 * @param {object} options
 * @param {(ms: number, playing: boolean) => void} options.onTime 播放中每個畫格、暫停時每次跳轉。
 * @returns 播放器控制物件；`video` 供 wavesurfer 的 `media` 綁定。
 */
export function createPlayer({ onTime }) {
  const video = h("video", { class: "v-timeline-video", preload: "metadata", playsinline: true });
  const noPicture = h("div", { class: "v-timeline-nopicture", hidden: true }, "只有聲音，沒有畫面");
  const playButton = h("button", { class: "btn v-timeline-play", type: "button", onclick: () => toggle() }, "播放");
  const timeLabel = h("span", { class: "mono v-timeline-time" });
  const durationLabel = h("span", { class: "mono muted" });
  const rate = h(
    "select",
    { "aria-label": "播放速度", onchange: (e) => (video.playbackRate = Number(e.target.value)) },
    RATES.map((r) => h("option", { value: String(r) }, `${r}x`)),
  );
  rate.value = "1";
  const titleText = h("div", { class: "v-timeline-sub-text v-timeline-sub-title" });
  const speechText = h("div", { class: "v-timeline-sub-text v-timeline-sub-speech" });
  const note = h("div", { class: "v-timeline-sub-note" });
  const el = h(
    "div",
    { class: "v-timeline-player" },
    h("div", { class: "v-timeline-screen" }, video, noPicture),
    h("div", { class: "row v-timeline-transport" }, playButton, timeLabel, "/", durationLabel, rate),
    h(
      "div",
      { class: "v-timeline-subs", "aria-label": "字幕預覽" },
      h("div", { class: "v-timeline-sub" }, h("span", { class: "badge" }, "標題"), titleText),
      h("div", { class: "v-timeline-sub" }, h("span", { class: "badge" }, "逐字"), speechText),
      note,
    ),
  );

  let stopAt = null;
  let range = null;
  let frame = 0;
  let destroyed = false;

  const currentMs = () => Math.round((video.currentTime || 0) * 1000);
  const isPlaying = () => !video.paused && !video.ended;

  function update(ms = currentMs()) {
    const text = formatTime(ms, { digits: 1 });
    if (timeLabel.textContent !== text) timeLabel.textContent = text;
    onTime(ms, isPlaying());
  }

  /** 播放中每個畫格更新，順便處理「播到這裡就停」。 */
  function tick() {
    frame = 0;
    if (destroyed) return;
    if (stopAt !== null && currentMs() >= stopAt) {
      const end = stopAt;
      stopAt = null;
      video.pause();
      video.currentTime = end / 1000;
    }
    update();
    if (isPlaying()) frame = requestAnimationFrame(tick);
  }

  const onState = () => {
    playButton.textContent = isPlaying() ? "暫停" : "播放";
    if (!frame) frame = requestAnimationFrame(tick);
  };
  video.addEventListener("play", onState);
  video.addEventListener("pause", onState);
  video.addEventListener("seeked", onState);
  video.addEventListener("seeking", () => update());
  video.addEventListener("timeupdate", () => {
    if (!frame) tick(); // 背景分頁時 requestAnimationFrame 會停
  });
  video.addEventListener("loadedmetadata", () => {
    durationLabel.textContent = formatTime(Math.round(video.duration * 1000), { digits: 0 });
    noPicture.hidden = video.videoWidth > 0;
    update();
  });

  function seek(ms) {
    stopAt = null;
    range = null;
    video.currentTime = Math.max(0, ms) / 1000;
    update(Math.max(0, Math.round(ms)));
  }

  function play() {
    video.play().catch((error) => {
      // 瀏覽器可能擋自動播放；停在原地讓使用者按播放
      if (error.name !== "AbortError") console.warn("無法播放", error.message);
    });
  }

  const pause = () => video.pause();
  function toggle() {
    if (isPlaying()) pause();
    else play();
  }

  /** 從 start 播到 end 就停；end 省略時一直播。 */
  function playRange(startMs, endMs = null) {
    seek(startMs);
    if (endMs !== null && endMs > startMs) {
      stopAt = endMs;
      range = { start: startMs, end: endMs };
    }
    play();
  }

  function setSubtitles({ title, titleHidden = false, speech, excluded = "" }) {
    const set = (node, text) => {
      if (node.textContent !== text) node.textContent = text;
    };
    set(titleText, title || "（沒有標題）");
    titleText.classList.toggle("is-empty", !title || titleHidden);
    set(speechText, speech || "（沒有字幕）");
    speechText.classList.toggle("is-empty", !speech);
    set(note, [titleHidden ? "標題只在段落開頭顯示，目前已隱藏" : "", excluded].filter(Boolean).join("；"));
  }

  return {
    el,
    video,
    load(url) {
      video.src = url;
    },
    seek,
    play,
    pause,
    toggle,
    playRange,
    /** 目前是否正在播（或剛要播）這個起點的範圍。 */
    isInRange: (startMs) => range?.start === startMs && stopAt !== null,
    clearStop() {
      stopAt = null;
      range = null;
    },
    currentMs,
    isPlaying,
    setSubtitles,
    destroy() {
      destroyed = true;
      cancelAnimationFrame(frame);
      video.pause();
      video.removeAttribute("src");
      video.load();
    },
  };
}
