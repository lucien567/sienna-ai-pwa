const MEMORY_LABELS = {
  not_started: "尚未开始",
  not_requested: "未请求",
  empty: "无相关记忆",
  filtered: "候选被证据门过滤",
  timeout: "检索超时",
  succeeded: "成功",
  partial: "部分失败",
  failed: "失败",
  cancelled: "已取消",
  pending: "进行中",
  collecting: "准备中",
  prepared: "已准备",
  not_attempted: "未提交",
  attempted: "已尝试提交",
  selected: "已选入上下文",
  not_selected: "未选入上下文",
  provider_returned: "Provider 已成功返回",
  context_not_prepared: "上下文未准备完成",
  request_not_attempted: "请求未提交",
  submission_attempted_delivery_unconfirmed: "已尝试提交，送达无法确认",
  submission_attempted_provider_pending: "已尝试提交，等待 Provider",
  not_resent_provider_context_untraceable: "本轮未重新发送，Provider 内部上下文不可追溯",
  provider_resume_opaque: "Provider 恢复线程",
  explicit_blocks: "本轮显式上下文",
  written: "写入成功",
  skipped: "跳过",
  ob_failed: "OB 写入失败",
  write_failed: "写入失败",
  result_uncertain: "结果不确定",
  uncertain: "结果不确定",
  abandoned: "已放弃",
  needs_confirmation: "需要补充证据",
  awaiting_consent: "等待授权",
  completed: "已完成",
  planned: "已规划",
  running: "执行中",
  staged: "等待执行",
  writer_failed: "Writer 失败",
  suppressed: "已抑制",
  remember: "决定写入",
  need_more_history: "需要更多历史",
  write_timeout: "写入超时",
  mcp_error: "MCP 工具失败",
  invalid_receipt: "回执无效",
  partial_write: "可能部分写入",
};

const SOURCE_LABELS = {
  home_file: "Obsidian 小家文件",
  home_combined: "Obsidian 小家组合块",
  ob_breath: "Ombre Brain breath 组合块",
  ob_breath_reliable: "Ombre Brain 上下文检索",
  shared_file: "共享长期记忆",
  xinchao_v1_now: "心潮 /v1/now",
  xinchao_context_session: "心潮 /v1/context",
  xinchao_context_section: "心潮 context section",
  sqlite_context_capsule: "SQLite · Context capsule",
  sqlite_cross_space: "SQLite · 跨空间上下文",
};

function memoryLabel(value) {
  return MEMORY_LABELS[value] || value || "未记录";
}

function memoryClassification(value) {
  return {
    long_term_memory: "长期记忆",
    xinchao_context: "心潮上下文信封",
    xinchao_section: "心潮上下文 section",
    xinchao_now: "心潮此刻状态",
    context_capsule: "Context capsule",
    space_context: "跨空间上下文",
  }[value] || value || "未记录";
}

function setMemoryTab(tab, load = true) {
  memoryTab = ["all", "writes", "important"].includes(tab) ? tab : "important";
  for (const [name, id] of [
    ["all", "memoryAllTab"], ["writes", "memoryWritesTab"], ["important", "memoryInjectionsTab"],
  ]) {
    const button = document.getElementById(id);
    button.setAttribute("aria-selected", String(name === memoryTab));
  }
  if (load && currentView() === "memory") loadMemoryList(true);
}

function renderMemoryWriteCard(item) {
  const card = memoryElement("button", "memory-record");
  card.type = "button";
  const head = memoryElement("span", "memory-record-head");
  const title = item.title || (item.memory_count ? `${item.memory_count} 条长期记忆` : "记忆写入事件");
  const heading = memoryElement("span", "memory-record-title");
  heading.append(memoryElement("span", "memory-record-kind", "记忆写入"), memoryElement("strong", "", title));
  head.append(heading, memoryPill(memoryLabel(item.outcome || item.status)));
  const types = item.memory_types?.length ? item.memory_types.join(" · ") : "类型未记录";
  const result = item.memory_count ? `${item.memory_count} 条有效正文` : memoryLabel(item.outcome || item.status);
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `${result} · ${types}`),
    memoryElement("span", "memory-record-meta", item.target_storage === "ombre_brain" ? "写入 Ombre Brain" : `目标：${item.target_storage || "未记录"}`),
  );
  card.addEventListener("click", () => openMemoryWriteDetail(item.id));
  return card;
}

function renderMemoryInjectionCard(item) {
  const card = memoryElement("button", "memory-record");
  card.type = "button";
  const head = memoryElement("span", "memory-record-head");
  const heading = memoryElement("span", "memory-record-title");
  heading.append(
    memoryElement("span", "memory-record-kind", "检索与注入"),
    memoryElement("strong", "", item.assistant_message_id ? "回复记忆记录" : "尚未关联回复"),
  );
  head.append(heading, memoryPill(memoryLabel(item.provider_status), item.provider_status === "failed" ? "danger" : ""));
  const injected = item.actual_injected_count === null
    ? "加入请求上下文的条数无法确认"
    : `加入请求上下文 ${item.actual_injected_count} 条`;
  const excluded = item.excluded_count === null ? "" : ` · 排除 ${item.excluded_count} 条`;
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `检索：${memoryLabel(item.retrieval_status)} · ${injected}${excluded}`),
    memoryElement("span", "memory-record-meta", `请求：${memoryLabel(item.request_status)} · 返回：${memoryLabel(item.provider_status)}`),
  );
  card.addEventListener("click", () => openMemoryInjectionDetail(item.id));
  return card;
}

const MEMORY_PAGE_SIZE = 30;

function emptyMemoryFeed() {
  return {
    writes: { buffer: [], cursor: null, hasMore: true },
    injections: { buffer: [], cursor: null, hasMore: true },
  };
}

async function fetchMemoryPage(source, feed) {
  const state = feed[source];
  const params = new URLSearchParams({ limit: String(MEMORY_PAGE_SIZE) });
  if (source === "injections" && state.cursor) params.set("before_id", state.cursor);
  if (source === "writes" && state.cursor) {
    params.set("before_at", state.cursor.created_at);
    params.set("before_key", state.cursor.record_id);
  }
  const response = await fetch(`${API}/app/memory-center/${source}?${params}`, { headers: auth() });
  if (!response.ok) throw new Error("记忆中心暂时无法访问");
  const result = await response.json();
  if (!Array.isArray(result.items)) throw new Error("记忆记录格式无效");
  state.buffer.push(...result.items);
  state.cursor = result.next_cursor || null;
  state.hasMore = Boolean(state.cursor) && result.items.length > 0;
}

function memoryRecordTime(item) {
  const timestamp = Date.parse(String(item.created_at || ""));
  return Number.isFinite(timestamp) ? timestamp : 0;
}

function routineInjection(item) {
  return !item.error
    && item.provider_status !== "failed"
    && (item.retrieval_status === "not_requested" || item.actual_injected_count === 0);
}

async function loadMemoryList(reset = false) {
  if (reset) {
    memoryLoadToken += 1;
    memoryFeed = emptyMemoryFeed();
    memoryList.replaceChildren();
  } else if (memoryLoading) {
    return;
  }
  if (!memoryFeed) memoryFeed = emptyMemoryFeed();
  const token = memoryLoadToken;
  const feed = memoryFeed;
  const sources = memoryTab === "writes" ? ["writes"] : ["writes", "injections"];
  memoryLoading = true;
  memoryLoadMore.disabled = true;
  memoryListStatus.textContent = reset ? "正在读取真实记录…" : "正在继续加载…";
  try {
    const cards = [];
    // Keep the next item from each available source buffered before selecting
    // the newest item. This avoids time-order gaps when either API is paginated.
    while (cards.length < MEMORY_PAGE_SIZE) {
      const missing = sources.filter(source => !feed[source].buffer.length && feed[source].hasMore);
      if (missing.length) await Promise.all(missing.map(source => fetchMemoryPage(source, feed)));
      if (token !== memoryLoadToken) return;
      const available = sources.filter(source => feed[source].buffer.length);
      if (!available.length) break;
      const source = available.reduce((newest, candidate) =>
        memoryRecordTime(feed[candidate].buffer[0]) > memoryRecordTime(feed[newest].buffer[0])
          ? candidate : newest,
      );
      const item = feed[source].buffer.shift();
      if (memoryTab === "important" && source === "injections" && routineInjection(item)) continue;
      cards.push(source === "writes" ? renderMemoryWriteCard(item) : renderMemoryInjectionCard(item));
    }
    if (token !== memoryLoadToken) return;
    memoryList.append(...cards);
    const hasMore = sources.some(source => feed[source].buffer.length || feed[source].hasMore);
    memoryLoadMore.classList.toggle("hidden", !hasMore);
    memoryListStatus.textContent = memoryList.children.length
      ? `已显示 ${memoryList.children.length} 条真实记录`
      : "还没有可展示的记录。";
  } catch (error) {
    if (token === memoryLoadToken) {
      memoryListStatus.textContent = error.message;
      memoryLoadMore.classList.add("hidden");
    }
  } finally {
    if (token === memoryLoadToken) {
      memoryLoading = false;
      memoryLoadMore.disabled = false;
    }
  }
}

function memoryTechnicalSection(facts) {
  const details = memoryElement("details", "memory-technical");
  details.append(memoryElement("summary", "", "查看技术详情"), memoryFacts(facts));
  return details;
}

function beginMemoryDetail(title) {
  document.querySelector("#memoryDetailTitle").textContent = title;
  memoryDetailBody.replaceChildren(memoryElement("p", "muted", "正在读取真实记录…"));
  memoryDetailBody.scrollTop = 0;
  if (!memoryDetailDialog.open) memoryDetailDialog.showModal();
}

function renderMemoryInjectionDetail(record) {
  memoryDetailBody.replaceChildren();
  const items = Array.isArray(record.items) ? record.items : [];
  const conclusion = memoryElement("section", "memory-detail-section memory-conclusion");
  const count = record.actual_injected_count;
  const selectedItems = items.filter(item => item.selection_status === "selected");
  const deliveredItems = items.filter(item => item.injection_status === "provider_returned");
  const hasXinchaoSections = items.some(item => item.classification === "xinchao_section");
  const continuity = items.find(item =>
    item.classification === "xinchao_section" && item.source_id === "recent_continuity"
  );
  const conclusionText = record.retrieval_status === "not_requested"
    ? "Home 本轮没有单独发起长期记忆检索；心潮念是否带入 OB 近期连续性请看下方 context sections。"
    : count === null
      ? "本轮是否把记忆加入发送上下文，现有记录无法确认。"
      : count === 0
        ? "本轮有检索或筛选记录，但没有记忆加入发送上下文。"
        : `本轮记录到 ${count} 条记忆被加入发送上下文。`;
  conclusion.append(
    memoryElement("h3", "", "结论"),
    memoryElement("p", "memory-conclusion-text", conclusionText),
    memoryFacts([
      ["检索", memoryLabel(record.retrieval_status)],
      ["请求", memoryLabel(record.request_status)],
      ["Provider 返回", memoryLabel(record.provider_status)],
      ["选入上下文来源", selectedItems.length],
      ["随成功请求送达的来源", deliveredItems.length],
      ["心潮信封包含 OB 近期连续性", continuity ? "是" : "否"],
    ]),
    memoryElement("p", "memory-evidence-note", "“Provider 已成功返回”表示该来源已进入本轮发送上下文并完成一次成功请求；它不能证明模型内部实际采用或重视了这段内容。"),
  );
  if (record.delivery_note) conclusion.append(memoryElement("p", "memory-note", record.delivery_note));
  if (record.error) conclusion.append(memoryElement("p", "memory-error", record.error));
  memoryDetailBody.append(conclusion);

  const sources = memoryElement("section", "memory-detail-section");
  sources.append(memoryElement("h3", "", "来源摘要"));
  if (!items.length) sources.append(memoryElement("p", "muted", "无内容"));
  for (const item of items) {
    const row = memoryElement("div", "memory-source-summary");
    row.append(
      memoryElement("strong", "", item.title || "未命名记录"),
      memoryElement("span", "", `${SOURCE_LABELS[item.source_type] || item.source_type || "来源未记录"} · ${memoryLabel(item.injection_status)}`),
    );
    sources.append(row);
  }
  memoryDetailBody.append(sources);

  const settlement = record.xinchao_settlement;
  if (settlement && typeof settlement === "object") {
    const interaction = settlement.interaction && typeof settlement.interaction === "object"
      ? settlement.interaction : {};
    const classified = settlement.classified && typeof settlement.classified === "object"
      ? settlement.classified : {};
    const affected = Array.isArray(interaction.affectedDrives)
      ? interaction.affectedDrives.map(item =>
          typeof item === "string" ? item : JSON.stringify(item)
        ).join(" · ")
      : "";
    const post = memoryElement("section", "memory-detail-section");
    post.append(
      memoryElement("h3", "", "回复后 · 心潮结算"),
      memoryFacts([
        ["结算时间", formatMemoryTime(record.xinchao_settled_at)],
        ["互动类型", interaction.type || classified.type || "未形成类型"],
        ["是否应用", interaction.applied === true ? "是" : interaction.applied === false ? "否" : "未记录"],
        ["原因", interaction.reasonCode],
        ["影响驱力", affected],
        ["分类 tone", classified.tone],
        ["revision", settlement.revision],
        ["意识状态", settlement.consciousness],
        ["结算经过小时", settlement.settledHours],
        ["重复事件", settlement.duplicate === true ? "是" : settlement.duplicate === false ? "否" : "未记录"],
      ]),
      memoryElement("p", "memory-evidence-note", "这里展示的是心潮念上游对本轮真实事件的返回结果；Home 只保存并展示，不重新解释或改写它。"),
      memoryTechnicalSection([
        ["原始心潮回执", JSON.stringify(settlement, null, 2)],
      ]),
    );
    memoryDetailBody.append(post);
  }

  const technical = memoryTechnicalSection([
    ["回复时间", formatMemoryTime(record.created_at)],
    ["会话 ID", record.conversation_id],
    ["回复消息 ID", record.assistant_message_id],
    ["请求 ID", record.request_id],
    ["Provider", record.provider_id],
    ["Profile", record.profile_id],
    ["模型", record.model],
    ["已准备长期记忆", record.prepared_memory_count],
    ["加入请求上下文", count === null ? "无法确认" : count],
    ["排除条数", record.excluded_count],
    ["记忆交付方式", memoryLabel(record.memory_delivery_mode)],
    ["上下文状态", memoryLabel(record.context_status)],
    ["提交尝试时间", formatMemoryTime(record.submission_attempted_at)],
  ]);
  for (const item of items) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(
      memoryElement("span", "", item.title),
      memoryPill(memoryLabel(item.injection_status)),
    );
    const original = item.original_text || "";
    const injected = item.injected_text || "";
    details.append(summaryRow, memoryFacts([
        ["分类", memoryClassification(item.classification)],
        ["来源", SOURCE_LABELS[item.source_type] || item.source_type],
        ["来源 ID", item.source_id || "来源未提供唯一 ID"],
        ["来源版本 / 指纹", item.source_version],
        ["检索状态", memoryLabel(item.retrieval_status)],
        ["选择状态", memoryLabel(item.selection_status)],
        ["注入状态", memoryLabel(item.injection_status)],
        ["注入尝试时间", formatMemoryTime(item.injection_attempted_at)],
        ["是否截断", item.was_truncated ? "是" : "否"],
      ]));
    if (item.classification === "xinchao_context" && hasXinchaoSections) {
      details.append(memoryElement("p", "memory-evidence-note", "session_start 与下方 sections 是同一封上下文的汇总和拆分明细，并非多次注入；为避免重复展示，整封正文不在这里再次展开。"));
    } else if (original === injected) {
      details.append(memoryTextBlock("内容", original, "无内容"));
    } else {
      details.append(
        memoryTextBlock("原始内容", original, "无内容"),
        memoryTextBlock("实际加入请求上下文的内容", injected, "无内容"),
      );
    }
    details.append(memoryElement("p", "memory-evidence-note", "当前来源没有可可靠关联的逐条原始对话证据，不作反向推断。"));
    if (item.error) details.append(memoryElement("p", "memory-error", item.error));
    technical.append(details);
  }
  memoryDetailBody.append(technical);
  memoryDetailBody.scrollTop = 0;
}

function renderMemoryWriteDetail(record) {
  memoryDetailBody.replaceChildren();
  const summary = memoryElement("section", "memory-detail-section");
  summary.append(
    memoryElement("h3", "", record.title || "记忆写入事件"),
    memoryFacts([
      ["写入时间", formatMemoryTime(record.created_at)],
      ["模式", record.mode === "autonomous" ? "自主判断" : "显式请求"],
      ["状态", memoryLabel(record.status)],
      ["结果", memoryLabel(record.outcome)],
      ["Writer 决策", record.decision ? memoryLabel(record.decision) : "未形成 Writer 决策"],
      ["目标存储", record.target_storage === "ombre_brain" ? "Ombre Brain" : record.target_storage],
    ]),
  );
  if (record.reason) summary.append(memoryElement("p", "memory-note", `真实原因：${record.reason}`));
  summary.append(memoryTechnicalSection([
    ["最后更新", formatMemoryTime(record.updated_at)],
    ["会话 ID", record.conversation_id],
    ["用户消息 ID", record.user_message_id],
    ["回复消息 ID", record.assistant_message_id],
    ["记忆类型", record.memory_types?.join(" · ") || "未记录"],
    ["尝试次数", record.attempt_count],
    ["Writer Provider", record.writer_route?.provider_id],
    ["Writer 模型", record.writer_route?.model],
  ]));
  memoryDetailBody.append(summary);

  const confirmation = renderMemoryWriteAction(record);
  if (confirmation) memoryDetailBody.append(confirmation);

  const memoriesSection = memoryElement("section", "memory-detail-section");
  memoriesSection.append(memoryElement("h3", "", "Writer 记录的记忆正文"));
  if (!record.memories.length) memoriesSection.append(memoryElement("p", "muted", "这条记录没有可展示的记忆正文。"));
  record.memories.forEach((memory, index) => {
    const details = memoryElement("details", "memory-item");
    if (record.memories.length === 1) details.open = true;
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", memory.title || `记忆 ${index + 1}`));
    details.append(
      summaryRow,
      memoryFacts([
        ["类型", Array.isArray(memory.domain) ? memory.domain.join(" · ") : "未记录"],
        ["重要度", memory.importance],
        ["来源消息", memory.source_message_ids?.join(", ")],
      ]),
      memoryTextBlock("记忆正文", memory.content),
      memoryTextBlock("为什么记住", memory.why_remembered),
      memoryTextBlock("意义", memory.meaning),
    );
    if (memory.quotes?.length) {
      const quotes = memoryElement("div", "memory-quotes");
      quotes.append(memoryElement("h4", "", "原话摘录"));
      for (const quote of memory.quotes) quotes.append(memoryElement("blockquote", "", `${quote.speaker || ""}：${quote.text || ""}`));
      details.append(quotes);
    }
    memoriesSection.append(details);
  });
  memoryDetailBody.append(memoriesSection);

  const evidence = memoryElement("section", "memory-detail-section");
  evidence.append(memoryElement("h3", "", "原始对话证据"));
  if (!record.evidence.length) {
    evidence.append(memoryElement("p", "muted", record.evidence_status === "boundary_only" ? "只保留了任务边界，没有可展示的逐条证据。" : "原始证据不可用。"));
  }
  for (const message of record.evidence) {
    evidence.append(memoryTextBlock(
      `${message.role === "user" ? "Sienna" : "Lucien"} · #${message.id} · ${formatMemoryTime(message.created_at)}`,
      message.text,
    ));
  }
  memoryDetailBody.append(evidence);

  const execution = memoryElement("section", "memory-detail-section");
  execution.append(memoryElement("h3", "", "执行记录"));
  if (!record.attempts.length && !record.jobs.length) execution.append(memoryElement("p", "muted", "没有更细的执行记录。"));
  for (const attempt of record.attempts) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", `Writer 尝试 ${attempt.attempt_number}`), memoryPill(memoryLabel(attempt.status)));
    details.append(summaryRow, memoryFacts([
      ["开始", formatMemoryTime(attempt.started_at)],
      ["完成", formatMemoryTime(attempt.completed_at)],
      ["决策", memoryLabel(attempt.decision)],
      ["OB 工具", attempt.ob_tool],
      ["原因", attempt.reason],
      ["失败原因", attempt.error],
    ]));
    if (attempt.receipt && Object.keys(attempt.receipt).length) details.append(memoryTextBlock("OB 回执", JSON.stringify(attempt.receipt, null, 2)));
    execution.append(details);
  }
  for (const job of record.jobs) {
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(memoryElement("span", "", `OB 写入 · ${job.ob_tool || "工具未记录"}`), memoryPill(memoryLabel(job.status)));
    details.append(summaryRow, memoryFacts([
      ["创建", formatMemoryTime(job.created_at)],
      ["更新", formatMemoryTime(job.updated_at)],
      ["来源消息", job.source_message_ids?.join(", ")],
      ["失败原因", job.error],
    ]));
    if (job.receipt && Object.keys(job.receipt).length) details.append(memoryTextBlock("OB 回执", JSON.stringify(job.receipt, null, 2)));
    execution.append(details);
  }
  memoryDetailBody.append(execution);
  memoryDetailBody.scrollTop = 0;
}

async function submitMemoryWriteResolution(record, body, statusNode) {
  statusNode.textContent = body.action === "abandon" ? "正在放弃这次写入…" : "正在重新校验证据…";
  const response = await fetch(
    `${API}/app/memory-center/writes/${encodeURIComponent(record.id)}/resolution`,
    {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "这次处理没有完成");
  renderMemoryWriteDetail(result.record);
  loadMemoryList(true).catch(() => {});
}

function memoryActionButton(label, className, handler) {
  const button = memoryElement("button", className, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function renderMemoryWriteAction(record) {
  const confirmation = record.confirmation;
  if (!confirmation) return null;
  const section = memoryElement("section", "memory-detail-section memory-resolution");
  const statusNode = memoryElement("p", "muted", "");
  if (confirmation.kind === "external_authorization") {
    section.append(
      memoryElement("h3", "", "等待外部发送授权"),
      memoryElement("p", "memory-note", "这不是语义范围确认。当前 Writer 会把完整 evidence 发给第三方服务；请先到设置页确认发送范围，或放弃这次写入。"),
    );
    const actions = memoryElement("div", "memory-resolution-actions");
    actions.append(
      memoryActionButton("去设置授权", "primary-button", () => {
        memoryDetailDialog.close();
        openSettings("memory");
      }),
      memoryActionButton("放弃这次写入", "secondary-button", async () => {
        if (!window.confirm("确认放弃这次记忆写入？原聊天不会被删除。")) return;
        try {
          await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
        } catch (error) {
          statusNode.textContent = error.message;
        }
      }),
    );
    section.append(actions, statusNode);
    return section;
  }
  if (confirmation.kind !== "needs_evidence") return null;
  section.append(
    memoryElement("h3", "", "补充原始证据范围"),
    memoryElement("p", "memory-note", confirmation.raw_messages_available
      ? "请选择真实聊天中的起点和终点。系统会重新读取 SQLite 原消息并再次交给 Writer 校验；点击提交不等于已经证明或写入。"
      : "原始边界消息已经不可用，无法核实，也不会写入。请回到聊天重新提供原始来源后，再发起新的记忆写入。"),
  );
  if (!confirmation.raw_messages_available) {
    if (confirmation.can_cancel) section.append(memoryActionButton(
      "放弃这次写入",
      "secondary-button",
      async () => {
        try {
          await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
        } catch (error) {
          statusNode.textContent = error.message;
        }
      },
    ));
    section.append(statusNode);
    return section;
  }

  const bounds = confirmation.available_range || {};
  section.append(memoryElement(
    "p", "memory-evidence-note",
    `可核实的原始历史：#${bounds.first_id ?? "?"} 到 #${bounds.last_id ?? "?"}，共 ${bounds.count ?? 0} 条。当前 Writer 看到了 ${confirmation.current_evidence_message_ids?.length || 0} 条。`,
  ));
  const form = memoryElement("form", "memory-resolution-form");
  const start = memoryElement("input", "");
  start.type = "number";
  start.min = String(bounds.first_id || 1);
  start.max = String(bounds.last_id || record.assistant_message_id);
  start.value = String(confirmation.suggested_start_message_id || "");
  const end = memoryElement("input", "");
  end.type = "number";
  end.min = start.min;
  end.max = start.max;
  end.value = String(confirmation.suggested_end_message_id || record.assistant_message_id || "");
  const startLabel = memoryElement("label", "", "起点消息编号");
  startLabel.append(start);
  const endLabel = memoryElement("label", "", "终点消息编号");
  endLabel.append(end);
  const search = memoryElement("input", "");
  search.type = "search";
  search.maxLength = 100;
  search.placeholder = "搜索原对话里的词句";
  const searchResults = memoryElement("div", "memory-search-results");
  const searchButton = memoryActionButton("搜索原消息", "secondary-button", async () => {
    const query = search.value.trim();
    if (query.length < 2) {
      statusNode.textContent = "请至少输入两个字。";
      return;
    }
    searchButton.disabled = true;
    try {
      const response = await fetch(
        `${API}/app/memory-center/writes/${encodeURIComponent(record.id)}/evidence-search?q=${encodeURIComponent(query)}`,
        { headers: auth() },
      );
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "搜索失败");
      searchResults.replaceChildren();
      if (!result.items?.length) {
        searchResults.append(memoryElement("p", "muted", "没有找到原始消息。不能用回忆补造证据；请换一个原句搜索，或回到聊天重新提供来源。"));
      }
      for (const item of result.items || []) {
        const row = memoryElement("div", "memory-search-result");
        row.append(
          memoryElement("span", "", `#${item.id} · ${item.role === "user" ? "Sienna" : "Lucien"} · ${item.text}`),
          memoryActionButton("从这里开始", "secondary-button", () => {
            start.value = String(item.id);
            statusNode.textContent = `已选择 #${item.id} 为起点；提交后仍会重新校验证据。`;
          }),
        );
        searchResults.append(row);
      }
    } catch (error) {
      statusNode.textContent = error.message;
    } finally {
      searchButton.disabled = false;
    }
  });
  const searchRow = memoryElement("div", "memory-resolution-search");
  searchRow.append(search, searchButton);
  const actions = memoryElement("div", "memory-resolution-actions");
  const submit = memoryActionButton("重新校验并提交", "primary-button", () => form.requestSubmit());
  const abandon = memoryActionButton("放弃这次写入", "secondary-button", async () => {
    if (!window.confirm("确认放弃这次记忆写入？原聊天不会被删除。")) return;
    submit.disabled = true;
    abandon.disabled = true;
    try {
      await submitMemoryWriteResolution(record, { action: "abandon" }, statusNode);
    } catch (error) {
      statusNode.textContent = error.message;
      submit.disabled = false;
      abandon.disabled = false;
    }
  });
  actions.append(submit, abandon);
  form.append(startLabel, endLabel, searchRow, searchResults, actions, statusNode);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    abandon.disabled = true;
    try {
      await submitMemoryWriteResolution(record, {
        action: "select_range",
        start_message_id: Number(start.value),
        end_message_id: Number(end.value),
      }, statusNode);
    } catch (error) {
      statusNode.textContent = error.message;
      submit.disabled = false;
      abandon.disabled = false;
    }
  });
  section.append(form);
  return section;
}

async function openMemoryInjectionDetail(eventId) {
  beginMemoryDetail("记忆注入详情");
  try {
    const response = await fetch(`${API}/app/memory-center/injections/${eventId}`, { headers: auth() });
    if (!response.ok) throw new Error("这条注入记录不可用");
    renderMemoryInjectionDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMessageMemory(messageId) {
  beginMemoryDetail("这次回复带着哪些记忆");
  try {
    const response = await fetch(`${API}/app/messages/${messageId}/memory`, { headers: auth() });
    if (!response.ok) throw new Error("无法读取这条回复的记忆记录");
    const result = await response.json();
    if (result.availability === "recorded") {
      renderMemoryInjectionDetail(result.record);
      return;
    }
    const message = result.availability === "historical_untraceable"
      ? "历史记录不可追溯：这条回复产生时还没有真实注入日志，不能用当前记忆库反推。"
      : "无可用记录：没有足够的真实执行记录，不能据此判断这次回复是否使用了记忆。";
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-note", message));
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMemoryWriteDetail(recordId) {
  beginMemoryDetail("记忆写入详情");
  try {
    const response = await fetch(`${API}/app/memory-center/writes/${encodeURIComponent(recordId)}`, { headers: auth() });
    if (!response.ok) throw new Error("这条写入记录不可用");
    renderMemoryWriteDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

