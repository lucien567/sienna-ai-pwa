import { previewVoice } from "./voice-player.js?v=2";

export function createVoiceSettings(root) {
  const form = root.querySelector("#voiceProfileForm");
  const prefs = root.querySelector("#voicePreferences");
  const list = root.querySelector("#voiceProfiles");
  const status = root.querySelector("#voiceSettingsStatus");
  let data = null, revision = 0;

  async function request(body) {
    const response = await fetch("/relay/app/voice/settings", body ? {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    } : {});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "语音设置读取失败。");
    return result;
  }
  const field = name => form.elements.namedItem(name);
  function clear() {
    form.reset();
    field("id").value = "";
    root.querySelector("#voiceFormTitle").textContent = "添加语音服务";
    root.querySelector("#voiceCancelEdit").classList.add("hidden");
    field("key").placeholder = "";
    defaults();
  }
  function defaults() {
    const preset = data?.presets[field("provider").value];
    if (!preset) return;
    field("url").value = preset.url;
    field("model").value = preset.model;
    field("voice").value = preset.voice;
    if (!field("name").value) field("name").value = preset.label;
  }
  function button(text, action) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "secondary-button"; b.textContent = text;
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await action(); } catch (error) { status.textContent = error.message; }
      finally { b.disabled = false; }
    });
    return b;
  }
  function render() {
    prefs.elements.enabled.checked = data.enabled;
    prefs.elements.daily_limit.value = data.daily_limit;
    root.querySelector("#voiceUsage").textContent = `今日已用 ${data.used_today} 次`;
    const selectedProvider = field("provider").value;
    field("provider").replaceChildren(...Object.entries(data.presets).map(([id, item]) => {
      const option = document.createElement("option"); option.value = id; option.textContent = item.label; return option;
    }));
    if (selectedProvider) field("provider").value = selectedProvider;
    list.replaceChildren(...data.profiles.map(profile => {
      const card = document.createElement("div"); card.className = "voice-profile";
      const header = document.createElement("div"); header.className = "voice-profile-head";
      const title = document.createElement("strong");
      title.textContent = profile.name;
      header.append(title);
      if (data.default_id === profile.id) {
        const badge = document.createElement("span"); badge.className = "voice-default"; badge.textContent = "默认"; header.append(badge);
      }
      const model = document.createElement("small"); model.textContent = `模型 · ${profile.model}`;
      const voice = document.createElement("small"); voice.textContent = `音色 · ${profile.voice}`;
      const actions = document.createElement("div"); actions.className = "voice-settings-actions";
      const previewSlot = document.createElement("div");
      const preview = button("试听", () => {
        const player = previewVoice(profile.id, revision);
        player.bind(preview, undefined, true);
        previewSlot.append(player.root); return player.toggle();
      });
      actions.append(
        preview,
        button("设为默认", async () => { data = await request({ default_id: profile.id }); render(); status.textContent = "已切换默认语音服务。"; }),
        button("编辑", () => {
          for (const key of ["id", "name", "provider", "url", "model", "voice"]) field(key).value = profile[key];
          field("key").value = "";
          field("key").placeholder = "留空保留已保存的 Key";
          root.querySelector("#voiceFormTitle").textContent = "编辑语音服务";
          root.querySelector("#voiceCancelEdit").classList.remove("hidden");
          form.scrollIntoView({ block: "nearest" });
        }),
        button("删除", async () => {
          if (!window.confirm(`删除语音服务“${profile.name}”？已生成的音频仍保留。`)) return;
          data = await request({ delete_id: profile.id }); revision++; render(); status.textContent = "服务已删除。";
        }),
      );
      card.append(header, model, voice, actions, previewSlot);
      return card;
    }));
  }
  async function load() {
    try {
      data = await request(); render();
      if (!field("id").value && !field("url").value) defaults();
      status.textContent = "";
    } catch (error) { status.textContent = error.message; }
  }
  prefs.addEventListener("submit", async event => {
    event.preventDefault();
    try {
      data = await request({ enabled: prefs.elements.enabled.checked, daily_limit: Number(prefs.elements.daily_limit.value) });
      render(); status.textContent = "语音偏好已保存。";
    } catch (error) { status.textContent = error.message; }
  });
  field("provider").addEventListener("change", defaults);
  root.querySelector("#voiceCancelEdit").addEventListener("click", clear);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const profile = Object.fromEntries(new FormData(form));
    try {
      data = await request({ profile }); revision++; render(); clear(); status.textContent = "语音服务已保存。";
    } catch (error) { status.textContent = error.message; }
  });
  return { load };
}
