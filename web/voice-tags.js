export function createTagLibrary(root, onChange) {
  let tags = [], pending = null;
  const el = (tag, text, cls) => { const node = document.createElement(tag); if (text != null) node.textContent = text; if (cls) node.className = cls; return node; };
  const button = (text, fn) => { const node = el("button", text, "secondary-button"); node.type = "button"; node.addEventListener("click", () => Promise.resolve().then(fn).catch(error => { status.textContent = error.message; })); return node; };
  const select = values => { const node = el("select"); for (const [value, label] of values) { const option = el("option", label); option.value = value; node.append(option); } return node; };
  const search = el("input"); search.placeholder = "搜索标签"; search.setAttribute("aria-label", "搜索标签");
  const provider = select([["", "全部服务商"], ["elevenlabs", "ElevenLabs"], ["minimax", "MiniMax"], ["fish", "Fish Audio"], ["cosyvoice", "CosyVoice"], ["moss", "Moss API"], ["openai", "兼容协议"]]);
  const category = select([["", "全部分类"]]);
  const enabled = select([["", "全部状态"], ["enabled", "已启用"], ["disabled", "已停用"], ["favorite", "日常精选"]]);
  const list = el("div", null, "voice-tag-list"), status = el("p", "", "muted"), preview = el("div", null, "voice-tag-preview");
  const file = el("input"); file.type = "file"; file.accept = ".json,application/json";
  const mode = select([["merge", "普通合并"], ["restore", "备份恢复"]]);
  const form = el("form"); form.className = "voice-tag-form hidden";
  const fields = {};
  for (const [name, label] of [["display_name_zh", "中文名称"], ["tag", "原始 Tag"], ["provider", "服务商"], ["models", "适用模型（逗号分隔）"], ["category", "分类"], ["semantic_id", "语义 ID（可选）"], ["verification_status", "验证状态"], ["verified_model", "验证使用的模型"], ["verified_voice_id", "验证音色 ID"]]) {
    const wrap = el("label", label);
    fields[name] = name === "provider" ? select([["elevenlabs", "ElevenLabs"], ["minimax", "MiniMax"], ["fish", "Fish Audio"], ["cosyvoice", "CosyVoice"], ["moss", "Moss API"], ["openai", "兼容协议"]]) : name === "verification_status" ? select([["untested", "未测试"], ["user_verified", "已验证"], ["user_rejected", "已否定"]]) : el("input");
    wrap.append(fields[name]); form.append(wrap);
  }
  const active = el("input"); active.type = "checkbox"; const activeLabel = el("label", "启用", "voice-tag-active"); activeLabel.append(active); form.append(activeLabel);
  const save = el("button", "保存标签", "secondary-button"); save.type = "submit"; form.append(save, button("取消", () => form.classList.add("hidden")));
  let editing = null;
  function edit(item) {
    editing = item || null;
    for (const input of Object.values(fields)) input.disabled = false;
    for (const name of Object.keys(fields)) fields[name].value = name === "models" ? (item?.models || ["eleven_v3"]).join(", ") : item?.[name] || (name === "provider" ? "elevenlabs" : name === "verification_status" ? "untested" : "");
    active.checked = !!item?.enabled;
    form.classList.remove("hidden"); form.scrollIntoView({ block: "nearest" });
  }
  async function post(body) {
    const response = await fetch("/relay/app/voice/tags", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const value = await response.json(); if (!response.ok) throw new Error(value.error || "标签操作失败"); return value;
  }
  function render() {
    const selected = category.value;
    category.replaceChildren(...[["", "全部分类"], ...Array.from(new Set(tags.map(t => t.category))).sort().map(v => [v, v])].map(([v, label]) => { const o = el("option", label); o.value = v; return o; }));
    category.value = selected;
    const query = search.value.toLowerCase();
    const visible = tags.filter(t => (!provider.value || t.provider === provider.value) && (!category.value || t.category === category.value) && (!enabled.value || (enabled.value === "favorite" ? t.is_favorite : t.enabled === (enabled.value === "enabled"))) && `${t.display_name_zh} ${t.tag} ${t.models.join(" ")}`.toLowerCase().includes(query));
    list.replaceChildren(...visible.map(item => {
      const card = el("div", null, "voice-tag-card");
      const title = el("strong", `${item.display_name_zh} ${item.tag}`);
      const info = el("small", `${item.provider} · ${item.models.join(", ")} · ${item.category} · ${item.source} · ${item.verification_status}${item.verified_voice_id ? ` · ${item.verified_model} · ${item.verified_voice_id}` : ""}`);
      const actions = el("div", null, "voice-settings-actions");
      actions.append(button(item.enabled ? "停用" : "启用", async () => { await post({ action: "save", item: { ...item, enabled: !item.enabled } }); await load(); }), button(item.is_builtin ? "验证状态" : "编辑", () => {
        if (!item.is_builtin) return edit(item);
        editing = item;
        for (const name of Object.keys(fields)) fields[name].value = name === "models" ? item.models.join(", ") : item[name] || "";
        for (const name of Object.keys(fields)) fields[name].disabled = !["verification_status", "verified_model", "verified_voice_id"].includes(name);
        active.checked = item.enabled; form.classList.remove("hidden"); form.scrollIntoView({ block: "nearest" });
      }));
      if (!item.is_builtin) actions.append(button("删除", async () => { if (window.confirm(`删除 ${item.display_name_zh}？`)) { await post({ action: "delete", id: item.id }); await load(); } }));
      card.append(title, info, actions); return card;
    }));
  }
  async function load() { const response = await fetch("/relay/app/voice/tags"); const value = await response.json(); if (!response.ok) throw new Error(value.error || "标签读取失败"); tags = value.tags; render(); onChange(tags); }
  provider.setAttribute("aria-label", "服务商筛选");
  category.setAttribute("aria-label", "分类筛选");
  enabled.setAttribute("aria-label", "状态筛选");
  mode.setAttribute("aria-label", "导入方式");
  const filters = el("div", null, "voice-tag-filters"); filters.append(search, provider, category, enabled); for (const node of [search, provider, category, enabled]) node.addEventListener("input", render);
  enabled.value = "favorite";
  const tools = el("div", null, "voice-settings-actions");
  tools.append(button("添加自定义标签", () => { for (const field of Object.values(fields)) field.disabled = false; edit(null); }), button("导出 JSON", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify({ version: 1, tags }, null, 2)], { type: "application/json" })); const a = el("a"); a.href = url; a.download = "voice-tags.json"; a.click(); URL.revokeObjectURL(url);
  }));
  const importer = el("div", null, "voice-tag-import"); importer.append(file, mode, button("预览导入", async () => {
    const selected = file.files[0]; if (!selected || selected.size > 524288) throw new Error("请选择不超过 512 KB 的 JSON 文件。");
    let payload; try { payload = JSON.parse(await selected.text()); } catch { throw new Error("JSON 格式无效。"); }
    const result = await post({ action: "preview", payload, mode: mode.value }); pending = { payload, mode: mode.value, token: result.token };
    preview.replaceChildren(el("p", `新增 ${result.counts.added} · 重复 ${result.counts.duplicate} · 冲突 ${result.counts.conflict} · 无效 ${result.counts.invalid}。冲突和无效条目将跳过。`), ...result.items.map(item => el("small", `${item.kind} · ${item.name}`)), button("确认导入", async () => {
      if (!pending || !window.confirm(pending.mode === "restore" ? "确认恢复备份中的标签状态？" : "确认合并标签？")) return;
      await post({ action: "import", ...pending }); pending = null; preview.replaceChildren(); await load(); status.textContent = "标签导入完成。";
    }));
  }));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const item = editing?.is_builtin ? { ...editing, enabled: active.checked, verification_status: fields.verification_status.value, verified_model: fields.verified_model.value, verified_voice_id: fields.verified_voice_id.value } : { ...editing, ...Object.fromEntries(Object.entries(fields).map(([name, input]) => [name, name === "models" ? input.value.split(",").map(v => v.trim()).filter(Boolean) : input.value.trim()])), enabled: active.checked, source: "user_custom", verification_status: fields.verification_status.value, is_builtin: false };
    try { await post({ action: "save", item }); form.classList.add("hidden"); for (const field of Object.values(fields)) field.disabled = false; await load(); status.textContent = "标签已保存。"; } catch (error) { status.textContent = error.message; }
  });
  root.append(filters, tools, form, list, importer, preview, status);
  return { load };
}
