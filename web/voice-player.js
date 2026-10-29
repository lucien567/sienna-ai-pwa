import { normalizeAlignment, voiceTextUnits } from "./vendor/nest-voice-captions/caption-core.mjs";

const players = new Map();
let active = null;

async function jsonRequest(url, options) {
  const response = await fetch(url, options);
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(value.error || "语音暂时不可用。");
  return value;
}

function timeLabel(value) {
  if (!Number.isFinite(value)) return "0:00";
  const seconds = Math.max(0, Math.floor(value));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function waveform(canvas, samples) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const width = canvas.width, height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "#85abc4";
  for (let x = 0; x < width; x += 3) {
    const first = Math.floor(x / width * samples.length);
    const end = Math.floor((x + 3) / width * samples.length);
    let peak = 0;
    for (let i = first; i < end; i++) peak = Math.max(peak, Math.abs(samples[i]));
    const h = Math.max(2, Math.min(height, peak * height));
    ctx.fillRect(x, (height - h) / 2, 2, h);
  }
}

async function drawWaveform(canvas, url) {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext) return;
  let context;
  try {
    const response = await fetch(url);
    if (!response.ok) return;
    const bytes = await response.arrayBuffer();
    context = new AudioContext();
    const decoded = await context.decodeAudioData(bytes);
    waveform(canvas, decoded.getChannelData(0));
  } catch { /* Playback is independent of waveform decoding. */ }
  finally { if (context) await context.close().catch(() => {}); }
}

function buildPlayer(key, url, initialText) {
  const root = element("div", "voice-player");
  const controls = element("div", "voice-controls");
  const play = element("button", "voice-play", "播放");
  const stop = element("button", "voice-stop", "停止");
  play.type = stop.type = "button";
  const canvas = element("canvas", "voice-waveform");
  canvas.width = 180; canvas.height = 28;
  canvas.setAttribute("aria-label", "语音波形");
  const time = element("span", "voice-time", "0:00 / 0:00");
  const progress = element("input", "voice-progress");
  progress.type = "range"; progress.min = "0"; progress.max = "1000"; progress.value = "0";
  progress.setAttribute("aria-label", "播放进度");
  const caption = element("div", "voice-caption");
  const note = element("small", "voice-note", "点击播放后生成语音");
  note.setAttribute("role", "status");
  controls.append(play, stop, canvas, time);
  root.append(controls, progress, caption, note);
  const audio = new Audio();
  audio.preload = "metadata";
  let cues = null, units = [], result = null, pending = null, wanted = false, ended = false, disposed = false;
  let requestVersion = 0;

  function setText(text) {
    units = voiceTextUnits(text);
    caption.replaceChildren(...units.map(({ char }, i) => {
      const span = element("span", "voice-unit", char);
      span.addEventListener("click", () => {
        const cue = cues?.[i];
        if (!cue || !Number.isFinite(cue.start) || !/[\p{L}\p{N}]/u.test(char)) return;
        audio.currentTime = cue.start;
        update();
      });
      return span;
    }));
  }
  function update() {
    const duration = audio.duration;
    const position = audio.currentTime || 0;
    const spans = caption.children;
    const estimatedCount = duration > 0 ? Math.floor(position / duration * units.length) : 0;
    for (let i = 0; i < spans.length; i++) {
      const cue = cues?.[i];
      const highlighted = ended || (cues ? Number.isFinite(cue?.start) && position >= cue.start : i < estimatedCount);
      spans[i].classList.toggle("heard", highlighted);
      spans[i].classList.toggle("seekable", !!cue && Number.isFinite(cue.start) && /[\p{L}\p{N}]/u.test(units[i].char));
      spans[i].title = spans[i].classList.contains("seekable") ? "点击跳到这里" : "";
    }
    time.textContent = `${timeLabel(position)} / ${timeLabel(duration)}`;
    progress.value = duration > 0 ? String(Math.round(position / duration * 1000)) : "0";
    play.textContent = wanted && (pending || !audio.paused) ? "暂停" : "播放";
  }
  setText(initialText);
  audio.addEventListener("timeupdate", update);
  audio.addEventListener("loadedmetadata", update);
  audio.addEventListener("pause", update);
  audio.addEventListener("ended", () => { wanted = false; ended = true; update(); });
  audio.addEventListener("error", () => { wanted = false; note.textContent = "音频播放失败，请稍后重试。"; update(); });
  progress.addEventListener("input", () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      audio.currentTime = Number(progress.value) / 1000 * audio.duration;
      ended = false;
      update();
    }
  });
  stop.addEventListener("click", () => {
    wanted = false; requestVersion++; audio.pause();
    if (result) audio.currentTime = 0;
    ended = false; update();
  });

  async function load() {
    if (result) return result;
    if (!pending) pending = jsonRequest(url, { method: "POST" }).then(value => {
      result = value;
      audio.src = value.url;
      setText(value.text);
      note.textContent = "字幕进度为估算，暂不支持点字跳播。";
      // Neither metadata nor waveform processing delays the audio.
      jsonRequest(value.alignment_url).then(alignment => {
        if (disposed || alignment.id !== result?.id || alignment.text !== value.text) return;
        cues = normalizeAlignment(value.text, alignment);
        if (cues) note.textContent = "字幕使用服务商时间戳，可点击有时间的文字跳播。";
        update();
      }).catch(() => {});
      drawWaveform(canvas, value.url);
      return value;
    }).finally(() => { pending = null; });
    return pending;
  }

  async function toggle() {
    if (wanted) {
      wanted = false; requestVersion++; audio.pause(); update(); return;
    }
    if (active && active !== instance) active.pause();
    active = instance;
    wanted = true;
    const version = ++requestVersion;
    if (ended) { audio.currentTime = 0; ended = false; }
    note.textContent = result ? note.textContent : "正在生成语音…";
    update();
    try {
      await load();
      if (!wanted || version !== requestVersion || disposed) return;
      await audio.play();
      update();
    } catch (error) {
      if (version !== requestVersion || disposed) return;
      wanted = false;
      note.textContent = error.name === "NotAllowedError" ? "请再次点击播放。" : error.message || "播放失败，请重试。";
      update();
    }
  }
  play.addEventListener("click", toggle);
  const instance = {
    root, toggle,
    pause() { wanted = false; requestVersion++; audio.pause(); update(); },
    dispose() { disposed = true; wanted = false; requestVersion++; audio.pause(); audio.removeAttribute("src"); audio.load(); root.remove(); },
  };
  return instance;
}

export function messageVoicePlayer(messageId, mode, text) {
  const key = `${messageId}:${mode}:${text}`;
  if (!players.has(key)) {
    for (const [oldKey, player] of players) {
      if (oldKey.startsWith(`${messageId}:${mode}:`)) { player.dispose(); players.delete(oldKey); }
    }
    players.set(key, buildPlayer(key, `/relay/app/voice/messages/${encodeURIComponent(messageId)}/${mode}`, text));
  }
  return players.get(key);
}

export function existingReadPlayer(messageId, text) {
  return players.get(`${messageId}:read:${text}`);
}

export function reconcileMessagePlayers(messageId, text, extraText) {
  const keep = new Set([`${messageId}:read:${text}`, ...(extraText ? [`${messageId}:extra:${extraText}`] : [])]);
  for (const [key, player] of players) {
    if ((key.startsWith(`${messageId}:read:`) || key.startsWith(`${messageId}:extra:`)) && !keep.has(key)) {
      player.dispose(); players.delete(key);
    }
  }
}

export function previewVoice(profileId, revision = 0) {
  const key = `preview:${profileId}:${revision}`;
  if (!players.has(key)) players.set(key, buildPlayer(key, `/relay/app/voice/preview/${encodeURIComponent(profileId)}`, "回来了？我在这里，慢慢说。"));
  return players.get(key);
}

export function clearVoicePlayers() {
  for (const player of players.values()) player.dispose();
  players.clear(); active = null;
}
