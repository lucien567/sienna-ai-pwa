import { normalizeAlignment, voiceTextUnits } from "./vendor/nest-voice-captions/caption-core.mjs";

const players = new Map();
let active = null;

async function jsonRequest(url, options) {
  const response = await fetch(url, options);
  const value = await response.json().catch(() => ({}));
  if (!response.ok) { const error = new Error(value.error || "语音暂时不可用。"); error.legacyAvailable = value.legacy_available; throw error; }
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

function waveform(canvas, peaks, fraction = 0) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const width = canvas.width, height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  for (let x = 0; x < width; x += 3) {
    ctx.fillStyle = x / width < fraction ? "#477d9f" : "#b7cbd7";
    const peak = peaks[Math.floor(x / 3)] || 0;
    const h = Math.max(2, Math.min(height, peak * height));
    ctx.fillRect(x, (height - h) / 2, 2, h);
  }
}

async function drawWaveform(url) {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext) return null;
  let context;
  try {
    const response = await fetch(url);
    if (!response.ok) return null;
    const bytes = await response.arrayBuffer();
    context = new AudioContext();
    const decoded = await context.decodeAudioData(bytes);
    const samples = decoded.getChannelData(0), peaks = [];
    for (let x = 0; x < 180; x += 3) {
      const first = Math.floor(x / 180 * samples.length), end = Math.floor((x + 3) / 180 * samples.length);
      let peak = 0;
      for (let i = first; i < end; i++) peak = Math.max(peak, Math.abs(samples[i]));
      peaks.push(peak);
    }
    return peaks;
  } catch { /* Playback is independent of waveform decoding. */ }
  finally { if (context) await context.close().catch(() => {}); }
}

function buildPlayer(url, initialText, inline = false, syncCaption = false) {
  const root = element("div", inline ? "voice-player voice-inline" : "voice-player voice-extra");
  const controls = element("div", "voice-controls");
  const track = element("div", "voice-wave-track");
  const canvas = element("canvas", "voice-waveform");
  canvas.width = 180; canvas.height = 28;
  canvas.setAttribute("aria-label", "语音波形");
  const time = element("span", "voice-time", "0:00 / 0:00");
  const progress = element("input", "voice-progress");
  progress.type = "range"; progress.min = "0"; progress.max = "1000"; progress.value = "0";
  progress.setAttribute("aria-label", "播放进度");
  const caption = inline ? null : element("div", "voice-caption");
  const note = element("small", "voice-note", "");
  const direction = element("div", "voice-direction");
  note.setAttribute("role", "status");
  track.append(canvas, progress);
  controls.append(track, time);
  root.append(controls, ...(caption ? [caption] : []), note, direction);
  const audio = new Audio();
  audio.preload = "metadata";
  let result = null, pending = null, wanted = false, ended = false, disposed = false, samples = null;
  let alignment = null, cues = null, units = [], spans = [];
  let control = null, controlText = false;
  let requestVersion = 0, generation = 0;

  function showDirection(record) {
    direction.replaceChildren();
    if (!record || !Array.isArray(record.tags)) {
      direction.textContent = "暂无生成记录";
    } else if (record.status === "fallback_timeout") {
      direction.textContent = "导演超时，已按原文朗读";
    } else if (record.status === "fallback_parse") {
      direction.textContent = "导演返回格式无效，已按原文朗读";
    } else if (record.status === "fallback_invalid") {
      direction.textContent = "导演标签校验未通过，已按原文朗读";
    } else if (record.status === "fallback_service") {
      direction.textContent = "导演服务未成功，已按原文朗读";
    } else if (record.status === "fallback") {
      direction.textContent = "导演未成功，已按原文朗读";
    } else if (!record.tags.length) {
      direction.textContent = record.status === "auto" ? "导演决定不添加标签" : "本次未添加标签";
    } else {
      const details = element("details", "voice-direction-details");
      const summary = element("summary", "", `${record.status === "manual" ? "手动" : "自动"}：本次使用 ${record.tags.length} 处标签`);
      details.append(summary);
      for (const item of record.tags) {
        const line = element("div", "voice-direction-item");
        const excerpt = element("span", "", item.excerpt || "（原文末尾）");
        const tag = element("code", "", item.tag);
        line.append(excerpt, tag);
        details.append(line);
      }
      direction.append(details);
    }
  }

  function setCaption(text) {
    if (!caption) return;
    if (!syncCaption) { caption.textContent = text; return; }
    units = voiceTextUnits(text);
    spans = units.map(({ char }) => element("span", "voice-unit", char));
    caption.replaceChildren(...spans);
  }

  function alignCaption() {
    cues = caption && result && alignment ? normalizeAlignment(result.text, alignment) : null;
  }

  function bind(button, textRoots, textLabel = false) {
    control = button;
    controlText = textLabel;
    update();
  }
  function update() {
    const duration = audio.duration;
    const position = audio.currentTime || 0;
    root.classList.toggle("voice-collapsed", inline ? ended || (!wanted && !result) : ended || !result);
    root.classList.toggle("voice-ended", ended);
    direction.hidden = !result;
    const estimatedCount = duration > 0 ? Math.floor(position / duration * units.length) : 0;
    for (let i = 0; i < spans.length; i++) {
      const cue = cues?.[i];
      spans[i].classList.toggle("heard", !ended && position > 0 && (cues ? Number.isFinite(cue?.start) && position >= cue.start : i < estimatedCount));
    }
    time.textContent = ended ? timeLabel(duration) : `${timeLabel(position)} / ${timeLabel(duration)}`;
    progress.value = duration > 0 ? String(Math.round(position / duration * 1000)) : "0";
    progress.disabled = !result || !(duration > 0);
    if (samples) waveform(canvas, samples, Number(progress.value) / 1000);
    if (control) {
      const label = wanted ? "暂停语音" : ended ? "重新播放语音" : result ? "播放语音" : "播放这条语音";
      control.setAttribute("aria-label", label);
      control.setAttribute("aria-pressed", String(wanted));
      control.setAttribute("aria-busy", String(wanted && !result));
      control.title = label;
      control.classList.toggle("is-playing", wanted);
      if (controlText) control.textContent = wanted ? "暂停" : ended ? "重播" : "试听";
    }
  }
  setCaption(initialText);
  update();
  audio.addEventListener("timeupdate", update);
  audio.addEventListener("loadedmetadata", update);
  audio.addEventListener("pause", () => { wanted = false; update(); });
  audio.addEventListener("ended", () => { wanted = false; ended = true; update(); });
  audio.addEventListener("error", () => { wanted = false; note.textContent = "音频播放失败，请稍后重试。"; update(); });
  progress.addEventListener("input", () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      audio.currentTime = Number(progress.value) / 1000 * audio.duration;
      ended = false;
      update();
    }
  });

  async function load() {
    if (result) return result;
    if (!pending) {
      const snapshot = generation;
      const attempt = jsonRequest(url, { method: "POST" }).catch(async error => {
        if (!error.legacyAvailable) throw error;
        if (snapshot !== generation || disposed || !wanted) return null;
        if (window.confirm("找到历史缓存。播放已有音频吗？选择取消可按当前设置重新生成。")) return jsonRequest(`${url}?legacy_choice=old`, { method: "POST" });
        if (window.confirm("按当前设置重新生成可能消耗额度，继续吗？")) return jsonRequest(`${url}?legacy_choice=new`, { method: "POST" });
        throw new Error("已取消生成。");
      }).then(value => {
      if (!value || snapshot !== generation || disposed) return null;
      result = value;
      showDirection(value.direction);
      audio.src = value.url;
      note.textContent = value.legacy ? "历史缓存（旧配置）" : value.cached ? "已缓存" : value.credits_actual != null ? `本次 ${value.credits_actual} credits` : "本次费用未提供";
      if (syncCaption && value.alignment_url) {
        jsonRequest(value.alignment_url).then(metadata => {
          if (disposed || snapshot !== generation || metadata.id !== result?.id || metadata.text !== value.text) return;
          alignment = metadata;
          alignCaption();
          update();
        }).catch(() => {});
      }
      drawWaveform(value.url).then(data => { if (!disposed && snapshot === generation && data) { samples = data; update(); } });
      return value;
      }).finally(() => { if (pending === attempt) pending = null; });
      pending = attempt;
    }
    return pending;
  }

  async function toggle() {
    if (wanted) {
      wanted = false; requestVersion++; audio.pause(); update(); return;
    }
    if (active && active !== instance) active.pause();
    if (result) note.textContent = result.legacy ? "历史缓存（旧配置）" : "已缓存";
    active = instance;
    wanted = true;
    const version = ++requestVersion;
    if (ended) { audio.currentTime = 0; ended = false; }
    note.textContent = result ? note.textContent : "正在生成语音…";
    update();
    try {
      const loaded = await load();
      if (!loaded || !wanted || version !== requestVersion || disposed) return;
      await audio.play();
      update();
    } catch (error) {
      if (version !== requestVersion || disposed) return;
      wanted = false;
      note.textContent = error.name === "NotAllowedError" ? "请再次点击播放。" : error.message || "播放失败，请重试。";
      update();
    }
  }
  const instance = {
    root, toggle, bind,
    pause() { wanted = false; requestVersion++; audio.pause(); update(); },
    invalidate() { wanted = false; requestVersion++; generation++; pending = null; result = null; samples = null; alignment = null; cues = null; ended = false; audio.pause(); audio.removeAttribute("src"); audio.load(); note.textContent = ""; direction.replaceChildren(); update(); },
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
    players.set(key, buildPlayer(`/relay/app/voice/messages/${encodeURIComponent(messageId)}/${mode}`, text, mode === "read", mode === "extra"));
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
  if (!players.has(key)) players.set(key, buildPlayer(`/relay/app/voice/preview/${encodeURIComponent(profileId)}`, "回来了？我在这里，慢慢说。"));
  return players.get(key);
}

export function clearVoicePlayers() {
  for (const player of players.values()) player.dispose();
  players.clear(); active = null;
}

export function invalidateVoicePlayers() {
  for (const [key, player] of players) if (!key.startsWith("preview:")) player.invalidate();
}
