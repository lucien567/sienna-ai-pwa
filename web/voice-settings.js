import { previewVoice, invalidateVoicePlayers } from "./voice-player.js?v=6";
import { createTagLibrary } from "./voice-tags.js?v=2";

export function createVoiceSettings(root) {
  const form = root.querySelector("#voiceProfileForm");
  const prefs = root.querySelector("#voicePreferences");
  const list = root.querySelector("#voiceProfiles");
  const status = root.querySelector("#voiceSettingsStatus");
  const emotion = root.querySelector("#voiceEmotionForm");
  const modelPicker = root.querySelector("#voiceModelOptions");
  const modelHint = root.querySelector("#voiceModelsStatus");
  const modelLoad = root.querySelector("#voiceLoadModels");
  let tags = [];
  let data = null, revision = 0;
  const signature = items => JSON.stringify(items.filter(t => t.enabled).map(t => [t.id, t.tag, t.provider, t.models, t.semantic_id]).sort());
  const library = createTagLibrary(root.querySelector("#voiceTags"), value => { if (tags.length && signature(tags) !== signature(value)) { revision++; invalidateVoicePlayers(); } tags = value; renderEmotion(); });

  function renderEmotion() {
    if (!data) return;
    const current = data.profiles.find(p => p.id === data.default_id);
    const supported = current?.provider === "elevenlabs" && current?.model === "eleven_v3";
    emotion.elements.emotion_mode.value = data.emotion_mode || "off";
    emotion.elements.emotion_mode.disabled = !supported;
    const choices = tags.filter(t => t.enabled && t.provider === current?.provider && t.models.includes(current?.model));
    emotion.elements.emotion_tag.replaceChildren(...choices.map(t => { const o = document.createElement("option"); o.value = t.id; o.textContent = `${t.display_name_zh} ${t.tag}`; return o; }));
    emotion.elements.emotion_tag.value = data.emotion_tag || choices[0]?.id || "";
    root.querySelector("#voiceManualRow").classList.toggle("hidden", !supported || emotion.elements.emotion_mode.value !== "manual");
    root.querySelector("#voiceEmotionHint").textContent = supported ? "" : "当前服务或模型不支持情绪标签，按原文朗读。";
  }

  async function request(body) {
    const response = await fetch("/relay/app/voice/settings", body ? {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    } : {});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "语音设置读取失败。");
    return result;
  }
  const field = name => form.elements.namedItem(name);
  const hasLiveModelList = () => field("provider").value === "elevenlabs";
  function syncModelAction() {
    modelLoad.textContent = hasLiveModelList() ? "获取模型" : "选择常用模型";
  }
  function clearModelChoices() {
    syncModelAction();
    modelPicker.replaceChildren(new Option(hasLiveModelList() ? "选择获取到的模型" : "选择常用模型", ""));
    modelPicker.classList.add("hidden");
    modelHint.textContent = "";
  }
  function clear() {
    form.reset();
    clearModelChoices();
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
    syncModelAction();
    renderEmotion();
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
      const usage = document.createElement("small");
      const preview = button("试听", () => {
        const player = previewVoice(profile.id, revision);
        player.bind(preview, undefined, true);
        previewSlot.append(player.root); return player.toggle();
      });
      actions.append(
        preview,
        button("设为默认", async () => { data = await request({ default_id: profile.id }); invalidateVoicePlayers(); render(); status.textContent = "已切换默认语音服务。"; }),
        button("编辑", () => {
          for (const key of ["id", "name", "provider", "url", "model", "voice"]) field(key).value = profile[key];
          field("key").value = "";
          field("key").placeholder = "留空保留已保存的 Key";
          clearModelChoices();
          root.querySelector("#voiceFormTitle").textContent = "编辑语音服务";
          root.querySelector("#voiceCancelEdit").classList.remove("hidden");
          root.querySelector("#voiceFormDrawer").open = true;
          form.scrollIntoView({ block: "nearest" });
        }),
        button("删除", async () => {
          if (!window.confirm(`删除语音服务“${profile.name}”？已生成的音频仍保留。`)) return;
          data = await request({ delete_id: profile.id }); revision++; invalidateVoicePlayers(); render(); status.textContent = "服务已删除。";
        }),
      );
      if (profile.provider === "elevenlabs" && data.default_id === profile.id) actions.append(button("刷新额度", async () => {
        const response = await fetch(`/relay/app/voice/usage/${encodeURIComponent(profile.id)}`);
        const result = await response.json(); if (!response.ok) throw new Error(result.error || "额度查询失败");
        const reset = result.reset ? new Date(result.reset * 1000).toLocaleString("zh-CN") : "未提供";
        usage.textContent = `本期上限 ${result.limit} · 已用 ${result.used} · 剩余 ${result.remaining} · 重置 ${reset}`;
      }));
      card.append(header, model, voice, actions, usage, previewSlot);
      return card;
    }));
  }
  async function load() {
    try {
      data = await request(); render();
      if (!field("id").value && !field("url").value) defaults();
      status.textContent = "";
      try { await library.load(); } catch (error) { status.textContent = error.message; }
    } catch (error) { status.textContent = error.message; }
  }
  prefs.addEventListener("submit", async event => {
    event.preventDefault();
    try {
      data = await request({ enabled: prefs.elements.enabled.checked, daily_limit: Number(prefs.elements.daily_limit.value) });
      render(); status.textContent = "语音偏好已保存。";
    } catch (error) { status.textContent = error.message; }
  });
  emotion.elements.emotion_mode.addEventListener("change", () => {
    root.querySelector("#voiceManualRow").classList.toggle("hidden", emotion.elements.emotion_mode.value !== "manual");
  });
  emotion.addEventListener("submit", async event => {
    event.preventDefault();
    try { data = await request({ emotion_mode: emotion.elements.emotion_mode.value, emotion_tag: emotion.elements.emotion_tag.value }); revision++; invalidateVoicePlayers(); render(); status.textContent = "语音表现已保存。"; }
    catch (error) { status.textContent = error.message; }
  });
  field("provider").addEventListener("change", () => { defaults(); clearModelChoices(); });
  modelPicker.addEventListener("change", () => {
    if (modelPicker.value) field("model").value = modelPicker.value;
  });
  modelLoad.addEventListener("click", async () => {
    modelLoad.disabled = true;
    modelHint.textContent = hasLiveModelList() ? "正在获取模型…" : "正在加载常用模型…";
    modelPicker.classList.add("hidden");
    try {
      const response = await fetch("/relay/app/voice/models", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: field("provider").value,
          profile_id: field("id").value,
          key: field("key").value,
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "模型列表获取失败。");
      const models = Array.isArray(result.models) ? result.models : [];
      modelPicker.replaceChildren(
        new Option(result.source === "live" ? "选择获取到的模型" : "选择常用模型", ""),
        ...models.filter(item => item && typeof item.id === "string")
          .map(item => new Option(item.name && item.name !== item.id ? item.name + " · " + item.id : item.id, item.id))
      );
      modelPicker.classList.toggle("hidden", models.length === 0);
      modelPicker.value = "";
      modelHint.textContent = result.source === "live"
        ? "已获取 " + models.length + " 个语音模型，请选择；也可以手动输入。"
        : "这里提供 " + models.length + " 个常用模型供选择（非实时列表），也可以手动输入。";
    } catch (error) {
      modelHint.textContent = error.message;
    } finally {
      modelLoad.disabled = false;
    }
  });
  root.querySelector("#voiceCancelEdit").addEventListener("click", () => {
    clear();
    root.querySelector("#voiceFormDrawer").open = false;
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const profile = Object.fromEntries(new FormData(form));
    try {
      data = await request({ profile }); revision++; invalidateVoicePlayers(); render(); clear();
      root.querySelector("#voiceFormDrawer").open = false;
      status.textContent = "语音服务已保存。";
    } catch (error) { status.textContent = error.message; }
  });
  return { load };
}
