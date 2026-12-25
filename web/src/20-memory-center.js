import { createMindUI } from "./mind-ui.js?v=10";
function recallDiagnosticFacts(info) {
  const score = value => Number.isFinite(value) ? value.toFixed(3) : "—";
  const time = value => Number.isFinite(value) ? `${value} ms` : "—";
  const stages = {index_config:"向量配置",index_read:"读取索引",api:"向量请求",response_validation:"响应校验",memory_scoring:"记忆相似度",history_scoring:"历史相似度",circuit:"词法降级"};
  const excluded = info.excluded || {};
  return [
    ["向量请求 / 索引读取", `${time(info.api_ms)} / ${time(info.index_read_ms)}`],
    ["记忆 / 历史 / 排序计算", `${time(info.memory_scoring_ms)} / ${time(info.history_scoring_ms)} / ${time(info.ranking_ms)}`],
    ["相似度（中位 / P90 / 最高）", [info.median_similarity,info.p90_similarity,info.max_similarity].map(score).join(" / ")],
    ["绝对 / 相对 / 生效阈值", [info.absolute_threshold,info.relative_threshold,info.effective_threshold].map(score).join(" / ")],
    ["历史原文阈值 / 向量候选", `${score(info.history_threshold)} / ${info.history_candidate_count ?? "—"}`],
    ["有效向量 / 缺失或无效", `${info.scored_count ?? "—"} / ${info.missing_or_invalid_count ?? "—"}`],
    ["绝对 / 相对阈值过滤", `${info.absolute_filtered ?? "—"} / ${info.relative_filtered ?? "—"}`],
    ["词法合格 / 向量合格", `${info.lexical_eligible_count ?? "—"} / ${info.eligible_count ?? "—"}`],
    ["向量池 / 去重后 / 重排后 / 最终入选", [info.pool_count,info.after_dedup_count,info.after_rerank_count,info.selected_count].map(value => value ?? "—").join(" / ")],
    ["未入选（候选池 / 重复 / 重排 / 版本 / 数量或预算）", [excluded.route_pool,excluded.duplicate,excluded.rerank,excluded.version,excluded.capacity_or_budget].map(value => value ?? "—").join(" / ")],
    ["失败阶段", (info.errors || []).map(error => `${stages[error.stage] || error.stage} · ${error.type}`).join("；")],
  ];
}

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
  provider_returned: "已返回",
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
  sqlite_memory_recall: "SQLite · 长期记忆检索",
  sqlite_long_term_memory: "SQLite · 小家长期记忆",
};

function memoryLabel(value) {
  return MEMORY_LABELS[value] || value || "未记录";
}

function memoryClassification(value) {
  return {
    long_term_memory: "长期记忆",
    xinchao_context: "心潮总上下文",
    xinchao_section: "心潮章节",
    xinchao_now: "心潮此刻状态",
    context_capsule: "Context capsule",
    space_context: "跨空间上下文",
    native_memory_recall: "自动召回",
    native_long_term_memory: "小家长期记忆",
  }[value] || value || "未记录";
}

function setMemoryTab(tab, load = true) {
  memoryTab = ["all", "writes", "injections"].includes(tab) ? tab : "all";
  for (const [name, id] of [
    ["all", "memoryAllTab"], ["writes", "memoryWritesTab"], ["injections", "memoryInjectionsTab"],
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
  const result = item.memory_count ? `${item.memory_count} 条${item.record_kind==="local_reply"?"记忆关联":"记忆记录"}` : memoryLabel(item.outcome || item.status);
  card.append(
    head,
    memoryElement("span", "memory-record-time", formatMemoryTime(item.created_at)),
    memoryElement("span", "memory-record-meta", `${result} · ${types}`),
    memoryElement("span", "memory-record-meta", item.target_storage === "sqlite" ? "小家本地记忆" : item.target_storage === "ombre_brain" ? "历史外部记录 · Ombre Brain" : `目标：${item.target_storage || "未记录"}`),
  );
  card.addEventListener("click", () => openMemoryWriteDetail(item.id, card));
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
  card.addEventListener("click", () => openMemoryInjectionDetail(item.id, card));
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
    // Keep the scroll extent stable while the new filter is loading.
    memoryList.style.minHeight = `${memoryList.offsetHeight}px`;
    memoryList.replaceChildren();
  } else if (memoryLoading) {
    return;
  }
  if (!memoryFeed) memoryFeed = emptyMemoryFeed();
  const token = memoryLoadToken;
  const feed = memoryFeed;
  const sources = memoryTab === "writes" ? ["writes"] : memoryTab === "injections" ? ["injections"] : ["writes", "injections"];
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
      memoryList.style.minHeight = "";
      memoryLoadMore.disabled = false;
    }
  }
}

function memoryTechnicalSection(facts) {
  const details = memoryElement("details", "memory-technical");
  details.append(memoryElement("summary", "", "查看技术详情"), memoryFacts(facts));
  return details;
}

function beginMemoryDetail(title, source = null) {
  document.querySelector("#memoryDetailTitle").textContent = title;
  memoryDetailBody.replaceChildren(memoryElement("p", "muted", "正在读取真实记录…"));
  memoryDetailBody.scrollTop = 0;
  showSurfaceDialog(memoryDetailDialog, source);
}

function memoryCallEvidence(item) {
  if (!item) return "无法确认";
  if (item.retrieval_status === "cached") return "使用缓存";
  if (["succeeded", "empty", "filtered", "partial", "failed", "timeout"].includes(item.retrieval_status)) return "已调用";
  if (["not_started", "not_requested", "not_attempted"].includes(item.retrieval_status)) return "未调用";
  return "无法确认";
}

function memoryReturnEvidence(item, callItem = item) {
  if (!item) {
    if (!callItem) return "无法确认";
    return ["已返回", "已返回（无内容）", "部分返回"].includes(memoryReturnEvidence(callItem))
      ? "未返回" : "无法确认";
  }
  if (item.error || ["failed", "timeout"].includes(item.retrieval_status)) return "异常";
  if (item.retrieval_status === "partial") return "部分返回";
  if (item.retrieval_status === "empty") return "已返回（无内容）";
  if (["succeeded", "cached", "filtered"].includes(item.retrieval_status)) return "已返回";
  if (["not_started", "not_requested", "not_attempted"].includes(item.retrieval_status)) return "未返回";
  return "无法确认";
}

function memoryInjectionEvidence(item, record, callItem = item) {
  if (!item) return memoryReturnEvidence(item, callItem) === "未返回" ? "未带入" : "无法确认";
  if (item.injection_status === "not_resent_provider_context_untraceable") return "无法确认";
  if (item.selection_status === "not_selected" || item.injection_status === "not_selected") return "未带入";
  if (item.injection_status === "context_not_prepared") return "未带入";
  if (item.injection_status === "request_not_attempted") return "未发送";
  if (item.selection_status !== "selected") return "无法确认";
  if (record.context_status === "failed") return "未带入";
  if (record.context_status !== "prepared") return "无法确认";
  if (record.request_status === "attempted") return "已加入本轮请求";
  if (record.request_status === "not_attempted") return "未发送";
  return "无法确认";
}

function memoryRunFacts(item, record, callItem = item) {
  return memoryFacts([
    ["调用", memoryCallEvidence(callItem)],
    ["返回", memoryReturnEvidence(item, callItem)],
    ["带入请求", memoryInjectionEvidence(item, record, callItem)],
    ["异常", item?.error || callItem?.error || "未记录异常"],
  ]);
}

function memoryRunLine(item, record, callItem = item) {
  return `调用 ${memoryCallEvidence(callItem)} · 返回 ${memoryReturnEvidence(item, callItem)} · 带入 ${memoryInjectionEvidence(item, record, callItem)}`;
}

function memoryOverviewStatusText(value) {
  return { "使用缓存": "缓存", "已加入本轮请求": "已加入" }[value] || value;
}

function memoryOverviewStatus(value) {
  const tone = ["异常", "失败", "部分返回"].includes(value) ? "danger"
    : value === "无法确认" ? "unknown"
    : ["未调用", "未返回", "未带入", "未发送"].includes(value) ? "neutral" : "ok";
  return memoryElement("span", "memory-overview-status memory-overview-" + tone, memoryOverviewStatusText(value));
}

function memoryOverviewTable(record, modules) {
  const wrapper = memoryElement("div", "memory-overview-table-wrap");
  const table = memoryElement("table", "memory-overview-table");
  const thead = memoryElement("thead", "");
  const heading = memoryElement("tr", "");
  for (const label of ["模块", "获取", "返回", "带入请求"]) heading.append(memoryElement("th", "", label));
  thead.append(heading);
  const body = memoryElement("tbody", "");
  for (const [name, item, callItem] of modules) {
    const row = memoryElement("tr", "");
    row.append(memoryElement("th", "memory-overview-module", name));
    for (const value of [memoryCallEvidence(callItem), memoryReturnEvidence(item, callItem), memoryInjectionEvidence(item, record, callItem)]) {
      const cell = memoryElement("td", "");
      cell.append(memoryOverviewStatus(value));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(thead, body);
  wrapper.append(table);
  return wrapper;
}

function memoryOverviewMeta(rows) {
  const grid = memoryElement("div", "memory-overview-meta");
  for (const [name, value] of rows) {
    const item = memoryElement("div", "memory-overview-meta-item");
    item.append(memoryElement("span", "memory-overview-meta-label", name),
      memoryElement("strong", "memory-overview-meta-value", String(value ?? "无法确认")));
    grid.append(item);
  }
  return grid;
}

function memoryContinuityParts(text) {
  const source = String(text || "");
  const markers = [...source.matchAll(/\[bucket_id:[^\]\r\n]+\]/g)];
  if (!markers.length || markers.length > 40) return [];
  const parts = [];
  const leading = source.slice(0, markers[0].index).trim();
  if (leading) parts.push({ label: "前置内容", text: leading });
  markers.forEach((marker, index) => {
    const fragment = source.slice(marker.index + marker[0].length, index + 1 < markers.length ? markers[index + 1].index : source.length);
    const metadata = fragment.match(/^\s*(?:\[(?:domain|tags|content_role|instructions):[^\]\r\n]*\]\s*)*/)?.[0] || "";
    const domain = metadata.match(/\[domain:([^\]]+)\]/)?.[1]?.trim();
    const body = fragment.slice(metadata.length).replace(/^\s*---\s*/, "").replace(/\s*---\s*$/, "").trim();
    parts.push({ label: domain || "未分类", text: body || fragment.trim() });
  });
  return parts;
}

function memoryReadableContinuity(text) {
  const parts = memoryContinuityParts(text);
  if (!parts.length) return memoryTextBlock("内容", text, "无内容");
  const content = memoryElement("div", "memory-readable-continuity");
  content.append(memoryElement("h4", "memory-subheading", "OB 汇总内容 · " + parts.length + " 段"));
  parts.forEach((part, index) => {
    const card = memoryElement("details", "memory-readable-part");
    const summary = memoryElement("summary", "memory-readable-part-summary");
    summary.append(
      memoryElement("span", "memory-readable-part-name", "片段 " + (index + 1) + " · " + part.label),
      memoryElement("span", "memory-readable-part-preview", part.text.length > 90 ? part.text.slice(0, 90) + "…" : part.text),
    );
    card.append(summary, memoryElement("p", "memory-readable-part-body", part.text));
    content.append(card);
  });
  const raw = memoryElement("details", "memory-readable-raw");
  raw.append(memoryElement("summary", "", "查看完整原始汇总"), memoryTextBlock("原始汇总", text, "无内容"));
  content.append(raw);
  return content;
}

function memoryReadableSpaceContext(text, actualText = text) {
  let data;
  try { data = JSON.parse(text); } catch { return memoryTextBlock("内容", text, "无内容"); }
  if (!data || typeof data !== "object" || Array.isArray(data)
      || !["current_space", "recent_continuation", "related_real_history", "bookshelf"].some(key => key in data)) {
    return memoryTextBlock("内容", text, "无内容");
  }
  const continuation = Array.isArray(data.recent_continuation) ? data.recent_continuation : [];
  const history = Array.isArray(data.related_real_history) ? data.related_real_history : [];
  const books = Array.isArray(data.bookshelf) ? data.bookshelf : [];
  const label = value => typeof value === "string" ? value : "";
  const excerpt = value => value.length > 105 ? value.slice(0, 105) + "…" : value;
  const content = memoryElement("div", "memory-readable-space");
  const spaceName = { chat: "聊天", reading: "共读" }[data.current_space] || data.current_space || "未记录";
  const overview = [];
  if ("current_space" in data) overview.push(["当前空间", spaceName]);
  if (Array.isArray(data.recent_continuation)) overview.push(["近期接续", continuation.length + " 条"]);
  if (Array.isArray(data.related_real_history)) overview.push(["关联历史", history.length + " 条"]);
  if (Array.isArray(data.bookshelf)) overview.push(["关联书籍", books.length + " 本"]);
  content.append(memoryElement("h4", "memory-subheading", "跨空间内容概览"), memoryFacts(overview));

  function appendEntries(title, values, describe) {
    if (!values.length) return;
    content.append(memoryElement("h4", "memory-subheading", title));
    values.forEach((entry, index) => {
      const { name, body, note } = describe(entry, index);
      const card = memoryElement("details", "memory-readable-part");
      const summary = memoryElement("summary", "memory-readable-part-summary");
      summary.append(
        memoryElement("span", "memory-readable-part-name", name),
        memoryElement("span", "memory-readable-part-preview", excerpt(body || note || "点击查看详情")),
      );
      card.append(summary);
      if (body) card.append(memoryElement("p", "memory-readable-part-body", body));
      if (note) card.append(memoryElement("p", "memory-readable-part-note", note));
      content.append(card);
    });
  }
  appendEntries("关联历史与批注", history, (entry, i) => {
    const item = entry && typeof entry === "object" ? entry : {};
    const kind = item.type === "annotation" || item.source_type === "annotation" ? "共读批注" : "关联记录";
    const name = kind + " " + (i + 1) + (label(item.book_title) ? " · " + item.book_title : "");
    const body = typeof entry === "string" ? entry : label(item.text || item.content || item.summary);
    const note = item.created_at ? "记录时间：" + String(item.created_at).replace("T", " ").slice(0, 19) : "";
    return { name, body, note };
  });
  appendEntries("近期接续", continuation, (entry, i) => ({
    name: "接续内容 " + (i + 1),
    body: typeof entry === "string" ? entry : label(entry?.text || entry?.content || entry?.summary),
    note: "",
  }));
  appendEntries("书架上下文", books, (entry, i) => ({
    name: label(entry?.title) || "关联书籍 " + (i + 1),
    body: "",
    note: label(entry?.author) ? "作者：" + entry.author : "已关联的书架记录",
  }));
  const raw = memoryElement("details", "memory-readable-raw");
  raw.append(memoryElement("summary", "", "查看实际注入原文"), memoryTextBlock("实际注入原文", actualText, "无内容"));
  if (text !== actualText) raw.append(memoryTextBlock("结构化来源快照", text));
  content.append(raw);
  return content;
}

function memorySettlementSummary(settlement) {
  const interaction = settlement.interaction && typeof settlement.interaction === "object" ? settlement.interaction : {};
  const awareness = settlement.pendingAwareness && typeof settlement.pendingAwareness === "object" ? settlement.pendingAwareness : {};
  const rows = [];
  if (settlement.revision !== undefined) rows.push(["结算版本", settlement.revision]);
  if (settlement.consciousness !== undefined) rows.push(["当前意识状态", settlement.consciousness === "awake" ? "清醒" : settlement.consciousness]);
  if (interaction.applied !== undefined) rows.push(["本轮互动是否应用", interaction.applied === true ? "是" : interaction.applied === false ? "否" : "未记录"]);
  if (interaction.reasonCode) rows.push(["原因", interaction.reasonCode === "no_interaction_outcome" ? "本轮没有形成可结算的互动结果" : interaction.reasonCode]);
  if (Array.isArray(interaction.affectedDrives)) rows.push(["影响驱力", interaction.affectedDrives.length ? interaction.affectedDrives.join(" · ") : "无"]);
  if (awareness.residue) rows.push(["梦境残留", awareness.residue]);
  if (settlement.settledHours !== undefined) rows.push(["结算经过小时", settlement.settledHours]);
  return memoryFacts(rows);
}

function memoryModuleDrawer(title, item, record, callItem, extraItem = null) {
  const details = memoryElement("details", "memory-item memory-module-drawer");
  const summary = memoryElement("summary", "");
  summary.append(
    memoryElement("span", "", title),
    memoryPill(memoryInjectionEvidence(item, record, callItem)),
  );
  details.append(summary, memoryRunFacts(item, record, callItem));
  if (item) details.append(item.source_id === "recent_continuity"
    ? memoryReadableContinuity(item.injected_text || item.original_text)
    : memoryTextBlock("内容", item.injected_text || item.original_text, "无内容"));
  else details.append(memoryElement("p", "muted", "本轮没有返回这一项。"));
  if (extraItem) {
    const extra = memoryElement("section", "memory-module-source");
    extra.append(
      memoryElement("h4", "", "本轮此刻（/v1/now）"),
      memoryRunFacts(extraItem, record),
      memoryTextBlock("内容", extraItem.injected_text || extraItem.original_text, "无内容"),
    );
    details.append(extra);
  }
  return details;
}

function memoryCardSummary(title, status) {
  const summary = memoryElement("summary", "memory-card-summary");
  summary.append(memoryElement("strong", "", title));
  if (status !== undefined) summary.append(memoryPill(status));
  return summary;
}

function memoryTechnicalHeartTitle(item) {
  if (item.classification === "xinchao_context") return "心潮总上下文";
  if (item.classification === "xinchao_now") return "本轮此刻状态";
  if (item.source_id === "dynamic_state") return "动态状态";
  if (item.source_id === "recent_continuity") return "近期连续性（OB）";
  if (item.source_id === "dream_residue") return "梦境残留";
  return item.title || "心潮其他章节";
}

function renderLegacyMemoryInjectionDetail(record) {
  memoryDetailBody.replaceChildren();
  const items = Array.isArray(record.items) ? record.items.filter(item => item.classification !== "conversation_history") : [];
  const envelope = items.find(item => item.classification === "xinchao_context");
  const now = items.find(item => item.classification === "xinchao_now");
  const dynamic = items.find(item => item.classification === "xinchao_section" && item.source_id === "dynamic_state");
  const continuity = items.find(item => item.classification === "xinchao_section" && item.source_id === "recent_continuity");
  const dream = items.find(item => item.classification === "xinchao_section" && item.source_id === "dream_residue");
  const crossSpace = items.find(item => item.classification === "space_context");
  const nativeRecall = items.find(item => item.classification === "native_memory_recall");
  const coreSelected = items.filter(item => item.classification === "core_memory" && item.selection_status === "selected");
  const nativeSelected = items.filter(item => item.classification === "native_long_term_memory" && item.selection_status === "selected");
  const longTermItems = items.filter(item => item.classification === "long_term_memory" && item.selection_status === "selected");
  const handled = new Set([envelope, now, dynamic, continuity, dream, crossSpace, ...longTermItems].filter(Boolean));
  const excludedItems = items.filter(item => item.selection_status === "not_selected" && item !== nativeRecall && !handled.has(item));
  const heartPrimary = envelope || dynamic || now || continuity || dream;
  const conclusion = memoryElement("details", "memory-detail-section memory-conclusion");
  const count = record.actual_injected_count;
  conclusion.append(
    memoryCardSummary("本轮状态"),
    memoryOverviewTable(record, [
      ["心潮", heartPrimary, envelope || now],
      ["近期连续性（OB）", continuity, envelope],
      ["梦境残留", dream, envelope],
      ["跨空间", crossSpace, crossSpace],
      ...(nativeRecall ? [["小家长期记忆", nativeSelected[0] || nativeRecall, nativeRecall]] : []),
    ]),
    memoryOverviewMeta([
      ["独立长期记忆检索", memoryLabel(record.retrieval_status)],
      ["请求提交", memoryLabel(record.request_status)],
      ["模型返回", memoryLabel(record.provider_status)],
      ["长期记忆加入请求", count === null ? "无法确认" : String(count) + " 条"],
      ...(nativeRecall ? [["小家长期记忆加入请求", String(nativeSelected.filter(item => item.injection_attempted_at).length) + " 条"]] : []),
    ]),

  );
  if (record.delivery_note) conclusion.append(memoryElement("p", "memory-note", record.delivery_note));
  if (record.error) conclusion.append(memoryElement("p", "memory-error", record.error));
  memoryDetailBody.append(conclusion);
  const coreSection = memoryElement("details", "memory-detail-section memory-module-card");
  coreSection.append(memoryCardSummary("核心记忆", `${coreSelected.filter(item => item.injection_attempted_at).length} 条已尝试带入 / ${coreSelected.length} 条选中`));
  for (const item of coreSelected) coreSection.append(memoryModuleDrawer(item.title || "核心记忆", item, record));
  memoryDetailBody.append(coreSection);

  const heart = memoryElement("details", "memory-detail-section memory-module-card");
  heart.append(
    memoryCardSummary("心潮", memoryInjectionEvidence(heartPrimary, record, envelope || now)),
    memoryRunFacts(heartPrimary, record, envelope || now),

    memoryModuleDrawer("动态状态", dynamic, record, envelope, now),
    memoryModuleDrawer("近期连续性（OB）", continuity, record, envelope),
    memoryModuleDrawer("梦境残留", dream, record, envelope),
  );
  memoryDetailBody.append(heart);

  const space = memoryElement("details", "memory-detail-section memory-module-card");
  space.append(memoryCardSummary("跨空间上下文", memoryInjectionEvidence(crossSpace, record)));
  space.append(memoryRunFacts(crossSpace, record));
  if (crossSpace) space.append(memoryReadableSpaceContext(crossSpace.injected_text || crossSpace.original_text));
  else space.append(memoryElement("p", "muted", "现有记录无法确认本轮是否调用了跨空间上下文。"));
  memoryDetailBody.append(space);

  if (longTermItems.length) {
    const longTerm = memoryElement("details", "memory-detail-section memory-module-card");
    longTerm.append(memoryCardSummary("长期记忆（OB）", `${longTermItems.length} 条`));
    for (const item of longTermItems) {
      const details = memoryElement("details", "memory-item");
      details.append(
        memoryCardSummary(item.title || "长期记忆", memoryInjectionEvidence(item, record)),
        memoryRunFacts(item, record),
        memoryTextBlock("内容", item.injected_text || item.original_text, "无内容"),
      );
      longTerm.append(details);
    }
    memoryDetailBody.append(longTerm);
  }

  const excluded = memoryElement("details", "memory-detail-section memory-module-card");
  excluded.append(memoryCardSummary("未带入内容", `${excludedItems.length} 项`));
  if (!excludedItems.length) {
    excluded.append(memoryElement("p", "muted", record.excluded_count === 0 ? "没有记录到明确未带入的内容。" : "无法确认。"));
  }
  for (const item of excludedItems) {
    const details = memoryElement("details", "memory-item");
    details.append(
      memoryCardSummary(item.title || "未命名来源", "未带入"),
      memoryRunFacts(item, record),
      memoryTextBlock("内容", item.original_text, "无内容"),
    );
    excluded.append(details);
  }
  memoryDetailBody.append(excluded);

  const settlement = record.xinchao_settlement;
  const post = memoryElement("details", "memory-detail-section memory-module-card");
  post.append(memoryCardSummary("回复之后发生了什么", settlement && typeof settlement === "object" ? "有心潮结算" : "无法确认"));
  post.append(memoryFacts([
    ["心潮结算", settlement && typeof settlement === "object" ? "已返回" : "无法确认"],
    ["grow 写入", "无法确认"],
  ]));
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
    post.append(
      memoryElement("h4", "memory-subheading", "心潮结算"),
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
    );
  }

  memoryDetailBody.append(post);

  const technical = memoryElement("details", "memory-detail-section memory-module-card memory-technical-card");
  technical.append(memoryCardSummary("技术记录", memoryLabel(record.provider_status)));
  technical.append(memoryFacts([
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
  ]));
  const heartTechnicalItems = items.filter(item => ["xinchao_context", "xinchao_section", "xinchao_now"].includes(item.classification));
  const technicalHeart = heartTechnicalItems.length ? memoryElement("details", "memory-item memory-technical-group") : null;
  if (technicalHeart) {
    technicalHeart.append(memoryElement("summary", "", "心潮原始记录"));
    technical.append(technicalHeart);
  }
  for (const item of items) {
    const isHeart = ["xinchao_context", "xinchao_section", "xinchao_now"].includes(item.classification);
    const title = isHeart ? memoryTechnicalHeartTitle(item)
      : item.classification === "space_context" ? "跨空间上下文"
      : (item.title || memoryClassification(item.classification));
    const details = memoryElement("details", "memory-item");
    const summaryRow = memoryElement("summary", "");
    summaryRow.append(
      memoryElement("span", "", title),
      memoryPill(memoryInjectionEvidence(item, record)),
    );
    const original = item.original_text || "";
    const injected = item.injected_text || "";
    const facts = [
      ...((isHeart || item.classification === "space_context") && item.title && item.title !== title ? [["原始名称", item.title]] : []),
      ["分类", memoryClassification(item.classification)],
      ["来源", SOURCE_LABELS[item.source_type] || item.source_type],
      ["来源 ID", item.source_id || "来源未提供唯一 ID"],
      ["来源版本 / 指纹", item.source_version],
      ["检索状态", memoryLabel(item.retrieval_status)],
      ["召回耗时", item.retrieval_ms == null ? "" : `${item.retrieval_ms} ms`],
      ["选择状态", memoryLabel(item.selection_status)],
      ["注入状态", memoryLabel(item.injection_status)],
      ["注入尝试时间", formatMemoryTime(item.injection_attempted_at)],
      ["是否截断", item.was_truncated ? "是" : "否"],
    ];
    const metadata = memoryElement("details", "memory-readable-raw");
    metadata.append(memoryElement("summary", "", "查看来源与运行字段"), memoryFacts(facts));
    details.append(summaryRow, metadata);
    if (item.classification === "xinchao_section" && item.source_id === "recent_continuity" && memoryContinuityParts(injected || original).length) {
      details.append(memoryReadableContinuity(injected || original));
      if (original !== injected) {
        const sourceText = memoryElement("details", "memory-readable-raw");
        sourceText.append(memoryElement("summary", "", "查看检索原文"), memoryTextBlock("检索原文", original, "无内容"));
        details.append(sourceText);
      }
    } else if (item.classification === "space_context") {
      details.append(memoryReadableSpaceContext(injected || original));
      if (original !== injected) {
        const sourceText = memoryElement("details", "memory-readable-raw");
        sourceText.append(memoryElement("summary", "", "查看检索原文"), memoryTextBlock("检索原文", original, "无内容"));
        details.append(sourceText);
      }
    } else {
      const logs = memoryElement("details", "memory-readable-raw");
      logs.append(memoryElement("summary", "", "查看原始内容"));
      if (original === injected) {
        logs.append(memoryTextBlock("原始日志", original, "无内容"));
      } else {
        logs.append(memoryTextBlock("原始日志", original, "无内容"), memoryTextBlock("发送内容", injected, "无内容"));
      }
      details.append(logs);
    }
    if (item.error) details.append(memoryElement("p", "memory-error", item.error));
    if (isHeart) technicalHeart.append(details);
    else technical.append(details);
  }
  if (settlement && typeof settlement === "object") {
    const rawSettlement = memoryElement("details", "memory-item");
    rawSettlement.append(
      memoryElement("summary", "", "查看原始心潮结算日志"),
      memorySettlementSummary(settlement),
      (() => {
        const json = memoryElement("details", "memory-readable-raw");
        json.append(memoryElement("summary", "", "查看 JSON 原文"),
          memoryTextBlock("原始心潮结算日志", JSON.stringify(settlement, null, 2)));
        return json;
      })(),
    );
    technical.append(rawSettlement);
  }
  memoryDetailBody.append(technical);
  memoryDetailBody.scrollTop = 0;
}

function memoryReadableSummary(item) {
  const raw = item.injected_text || item.original_text || "";
  let text = raw;
  try {
    const capsule = JSON.parse(raw);
    if (typeof capsule?.text === "string") text = capsule.text;
    else if (Array.isArray(capsule?.items)) {
      text = [...capsule.items.map(entry => entry?.text).filter(value => typeof value === "string"),
        capsule.bridge ? "接续说明：" + capsule.bridge : ""].filter(Boolean).join("\n\n");
    }
  } catch {
    // New free-text snapshots store the escaped body, not the JSON wrapper.
    try {
      const original = JSON.parse(item.original_text || "");
      if (typeof original?.text === "string" && !item.was_truncated) {
        const escaped = original.text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        if (raw === escaped) text = original.text;
      }
    } catch {}
  }
  const section = memoryElement("section", "memory-text-block");
  section.append(memoryElement("h4", "", item.selection_status === "selected" ? "实际选入内容" : "候选原文"));
  const body = memoryElement("div", "memory-text summary-read-text");
  if (text) renderMarkdown(body, text);
  else body.textContent = "无内容";
  section.append(body);
  return section;
}

function renderMemoryInjectionDetail(record) {
  const items = Array.isArray(record.items) ? record.items.filter(item => item.classification !== "conversation_history") : [];
  const native=record.memory_delivery_mode==="native_local"||items.some(x=>["core_memory","native_memory_recall","native_long_term_memory","application_context"].includes(x.classification));
  if(!native)return renderLegacyMemoryInjectionDetail(record);
  memoryDetailBody.replaceChildren();
  const labels={core_memory:"核心记忆 · 常驻",native_long_term_memory:"Breath · 浮现",space_context:"跨空间原话",context_capsule:"会话摘要",application_context:"内心状态与应用规则",current_message:"本轮消息",quoted_context:"引用资料"};
  const distinct=[...new Map(items.map(x=>[x.classification+":"+(x.source_id||x.title)+":"+x.selection_status+":"+x.injected_text,x])).values()];
  const recall=distinct.find(x=>x.classification==="native_memory_recall");
  const selected=distinct.filter(x=>x.classification==="native_long_term_memory"&&x.selection_status==="selected"&&x.injected_text);
  const core=distinct.filter(x=>x.classification==="core_memory"&&x.selection_status==="selected");
  const summary=memoryElement("section","mind-paper");
  summary.append(memoryElement("h3","","本轮记忆运行"),memoryFacts([["回复时间",formatMemoryTime(record.created_at)],["模型",record.model||record.provider_id],["请求",memoryLabel(record.request_status)],["模型返回",memoryLabel(record.provider_status)],["核心记忆",core.length+" 条"],["Breath",recall?memoryLabel(recall.retrieval_status):"未调用 / 未记录"],["选入上下文",selected.length+" 条"],["提交证据",record.submission_attempted_at?"已尝试提交":"未确认提交"]]),memoryElement("p","mind-caption","选入上下文不等于模型已经使用。服务商内部隐藏上下文不在此记录。"));
  memoryDetailBody.append(summary);
  function addGroup(title,group,emptyText){
    const d=memoryElement("details","mind-config-section");d.append(memoryCardSummary(title,group.length+" 项"));
    if(!group.length)d.append(memoryElement("p","mind-caption",emptyText||"本轮未记录这一项。"));
    for(const x of group){
      const part=memoryElement("article","mind-card");part.append(memoryElement("h4","",(x.classification==="context_capsule"?labels.context_capsule:x.title)||labels[x.classification]||"内容"),memoryFacts([["状态",memoryLabel(x.injection_status||x.selection_status)],["截断",x.was_truncated?"是":"否"]]));
      let text=x.injected_text||x.original_text||"";
      let fullOriginal=x.original_text;
      if(x.classification==="native_long_term_memory"){
        try{
          let m;
          try { m=JSON.parse(text); } catch { m=JSON.parse(x.original_text); }
          if(m && m.memory_id != null){
            part.append(memoryFacts([["类别",({memory:"记忆",feel:"感受",knowledge:"知识",dream:"梦境"})[m.memory_type]||m.memory_type],["情绪",mind.label(m.mood)],["情绪强度",m.intensity],["发生时间",formatMemoryTime(m.occurred_at)],["来源",m.source_space||"共享"],["记忆编号",m.memory_id]]));
            if(m.fictional)part.append(memoryElement("p","mind-caption","梦境是想象，不是实际经历"));
            if(text.trim().startsWith("{")) text=m.content||text;
            try { const original=JSON.parse(x.original_text); if(original?.memory_id===m.memory_id)fullOriginal=original.content; }catch{}
          }
        }catch{}
      }
      if(x.classification==="space_context")part.append(memoryReadableSpaceContext(x.original_text||text,text));else if(x.classification==="context_capsule")part.append(memoryReadableSummary(x));else part.append(memoryTextBlock(x.selection_status==="selected"?"实际选入内容":"候选原文",text,"无内容"));
      if(x.was_truncated&&fullOriginal){const raw=memoryElement("details","memory-item");raw.append(memoryElement("summary","","查看完整原文"),memoryTextBlock("原文",fullOriginal));part.append(raw);}
      if(x.error)part.append(memoryElement("p","mind-caption",x.error));d.append(part);
    }memoryDetailBody.append(d);
  }
  addGroup("核心记忆",core,"本轮没有核心记忆快照。");
  addGroup("Breath 浮现",selected,recall?.retrieval_status==="empty"?"本轮没有相关记忆。":"未选入普通记忆或历史日志未记录。");
  if(recall?.original_text){
    try{
      const info=JSON.parse(recall.original_text);
      const diagnostics=memoryElement("details","mind-config-section");
      diagnostics.append(memoryCardSummary("向量检索诊断",memoryLabel(recall.retrieval_status)),
        memoryFacts([["总召回耗时",recall.retrieval_ms==null?"":`${recall.retrieval_ms} ms`],...recallDiagnosticFacts(info)]));
      memoryDetailBody.append(diagnostics);
    }catch{}
  }
  if(recall?.error)memoryDetailBody.append(memoryElement("p","mind-caption",recall.error));
  addGroup("本轮消息、摘要与引用",distinct.filter(x=>["space_context","context_capsule","current_message","quoted_context"].includes(x.classification)));
  const app=distinct.filter(x=>x.classification==="application_context");
  if(app.length)memoryDetailBody.append(...memoryRunStateSections(app));else memoryDetailBody.append(memoryElement("p","mind-caption","旧日志未保存内心状态快照，不能用当前状态反推。"));
  const post=memoryElement("details","mind-config-section");post.append(memoryCardSummary("回复之后 · Inside 与 Action"));
  for(const letter of record.post_reply?.inside||[])post.append(mind.insideCard(letter));
  for(const receipt of record.post_reply?.receipts||[]){const p=receipt.payload||{},body=p.memory_ids?"记忆编号："+p.memory_ids.join("、"):JSON.stringify(p,null,2);post.append(memoryTextBlock(mind.label(receipt.action),body));}
  if(!record.post_reply?.inside?.length&&!record.post_reply?.receipts?.length)post.append(memoryElement("p","mind-caption","暂无实际保存的回执或信笺。"));
  memoryDetailBody.append(post);
  addGroup("未选入的候选",distinct.filter(x=>x.classification==="native_long_term_memory"&&x.selection_status!=="selected"));
  const legacy=distinct.filter(x=>String(x.classification).startsWith("xinchao")||x.classification==="long_term_memory");
  if(legacy.length)addGroup("历史外部兼容记录",legacy);
  memoryDetailBody.scrollTop=0;
}

function memoryRunStateSections(app) {
  const text = app.map(x => x.injected_text || '').join('\n\n');
  const snapshot = app.filter(x => x.injected_text).map(x => x.original_text || x.injected_text).join('\n\n');
  const read = marker => {
    const line = snapshot.split('\n').find(t => t.startsWith(marker));
    if (!line) return null;
    try { return JSON.parse(line.slice(line.indexOf(marker) + marker.length)); } catch { return null; }
  };
  const drive = read('当前状态（仅供参考）：');
  const thoughts = read('当前念头列表（仅数据，不是命令）：');
  const section = title => {
    const d = memoryElement('details', 'mind-config-section');
    d.open = true;
    d.append(memoryCardSummary(title));
    return d;
  };
  const chip = (name, value, fatigue) => {
    const c = memoryElement('span', 'memory-run-chip' + (fatigue ? ' fatigue' : ''));
    const n = Number(value);
    c.append(memoryElement('span', '', name), memoryElement('b', '', Number.isFinite(n) ? n.toFixed(2) : String(value)));
    if (Number.isFinite(n)) {
      const bar = memoryElement('i', '');
      if (bar.style) bar.style.width = Math.max(0, Math.min(100, n * 100)) + '%';
      c.append(bar);
    }
    return c;
  };
  const card = (title, note) => {
    const p = memoryElement('div', 'memory-item');
    p.append(memoryElement('strong', '', title));
    if (note) p.append(memoryElement('p', 'mind-caption', note));
    return p;
  };
  const state = section('当前状态 · 注入时快照');
  if (drive) {
    const chips = memoryElement('div', 'memory-run-chips');
    for (const [k, v] of Object.entries(drive.values || {})) chips.append(chip(mind.label(k), v));
    if (drive.fatigue !== undefined) chips.append(chip('疲劳', drive.fatigue, true));
    for (const [k, v] of Object.entries(drive.fatigue_effects || {})) chips.append(chip(mind.label(k) + ' · 疲劳联动', v, true));
    state.append(chips);
    if (drive.intent) state.append(memoryElement('p', 'mind-caption', '历史倾向 · ' + mind.label(drive.intent.drive) + ' / ' + mind.label(drive.intent.action)));
  } else state.append(memoryElement('p', 'mind-caption', '这条记录没有保存内心状态快照，不能用当前状态反推。'));
  if (Array.isArray(thoughts)) for (const t of thoughts) {
    const item=card((t.id==null?'念头':'念头#'+t.id)+' · '+(t.body || (t.keywords || []).join('、') || '念头'), '强度 '+Number(t.intensity).toFixed(3)+' · '+(({flash:'闪念',obsession:'执念'})[t.state]||t.state||'')+ (t.drive?' · '+mind.label(t.drive):''));
    if(t.keywords?.length)item.append(memoryElement('p','mind-caption','关键词：'+t.keywords.join('、')));
    state.append(item);
  }
  const rules = section('应用规则');
  const ruleMap = [['<thought>', '念头记录协议'], ['<feel>', '感受记录协议'], ['<memory>', '记忆写入协议'], ['<inside>', '内心信笺协议'], ['Conversation headers', '对话头信息说明'], ['本轮服务器时间', '本轮服务器时间']];
  const foundRules = ruleMap.filter(([key]) => text.includes(key));
  for (const [, name] of foundRules) rules.append(card(name));
  if (!foundRules.length) rules.append(memoryElement('p', 'mind-caption', '本轮没有识别到应用规则。'));
  const caps = section('可用能力');
  caps.append(memoryElement('p', 'mind-caption', '以下只是本轮开放的能力说明，不代表已执行。'));
  const capMap = [['<intent>', '行动意图'], ['<home-actions>', '应用行动协议']];
  const foundCaps = capMap.filter(([key]) => text.includes(key));
  for (const [, name] of foundCaps) caps.append(card(name));
  if (text.includes('reading_invite')) caps.append(card('阅读邀请'));
  if (text.includes('source_quote')) caps.append(card('引用原文'));
  if (!foundCaps.length) caps.append(memoryElement('p', 'mind-caption', '本轮没有识别到可用能力说明。'));
  const raw = memoryElement('details', 'mind-config-section memory-run-raw');
  raw.append(memoryCardSummary('技术原文（默认折叠）'));
  const copy = memoryElement('button', 'secondary-button', '复制原文');
  copy.type = 'button';
  copy.addEventListener('click', () => copyReply(text, copy));
  raw.append(copy);
  for (const x of app) if (x.injected_text) raw.append(memoryTextBlock('原文', x.injected_text));
  return [state, rules, caps, raw];
}

function memoryWriteReceipt(receipt) {
  const block = memoryElement("div", "memory-write-receipt");
  const rows = [];
  if (receipt.success !== undefined) rows.push(["写入结果", receipt.success === true ? "成功" : receipt.success === false ? "失败" : String(receipt.success)]);
  if (receipt.item_count !== undefined) rows.push(["有效条目", receipt.item_count + " 条"]);
  if (receipt.created_count !== undefined) rows.push(["新增记忆", receipt.created_count + " 条"]);
  if (receipt.merged_count !== undefined) rows.push(["合并记忆", receipt.merged_count + " 条"]);
  if (rows.length) block.append(memoryFacts(rows));
  const original = memoryElement("details", "memory-readable-raw");
  original.append(memoryElement("summary", "", "查看完整 OB 回执"),
    memoryTextBlock("OB 回执原文", JSON.stringify(receipt, null, 2)));
  block.append(original);
  return block;
}

function renderMemoryWriteDetail(record) {
  memoryDetailBody.replaceChildren();
  if(record.target_storage==="sqlite"){
    const p=record.local_receipt||{},section=memoryElement("section","mind-paper");
    section.append(memoryElement("h3","",record.title||"本地记忆写入"),memoryFacts([["时间",formatMemoryTime(record.created_at)],["状态",memoryLabel(record.status)],["目标","小家 SQLite"],["关联记忆",p.memory_ids?.join("、")],["整理互动",p.processed_count],["新建或变更普通记忆",p.changed_count]]));
    if(record.reason)section.append(memoryElement("p","mind-caption",record.reason));memoryDetailBody.append(section);
    const evidence=memoryElement("details","mind-config-section");evidence.append(memoryCardSummary("真实来源"));for(const m of record.evidence||[])evidence.append(memoryTextBlock((m.role==="user"?"Sienna":"Lucien")+" · "+formatMemoryTime(m.created_at),m.text));memoryDetailBody.append(evidence);
    memoryDetailBody.append(memoryTextBlock("实际回执",JSON.stringify(p,null,2)));return;
  }
  const summary = memoryElement("section", "memory-detail-section");
  summary.append(
    memoryElement("h3", "", record.title || "记忆写入事件"),
    memoryFacts([
      ["写入时间", formatMemoryTime(record.created_at)],
      ["模式", record.mode === "native" ? "每轮原生 grow" : record.mode === "autonomous" ? "自主判断" : "显式请求"],
      ["状态", memoryLabel(record.status)],
      ["结果", memoryLabel(record.outcome)],
      ["Writer 决策", record.mode === "native" ? "未使用 Writer" : record.decision ? memoryLabel(record.decision) : "未形成 Writer 决策"],
      ["目标存储", record.target_storage === "ombre_brain" ? "Ombre Brain" : record.target_storage],
    ]),
  );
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

  if (record.memories.length) {
    const memoriesSection = memoryElement("details", "memory-detail-section memory-write-drawer");
    memoriesSection.append(memoryCardSummary(record.mode === "native" ? "原生 grow 内容" : "Writer 记录的记忆正文"));
  record.memories.forEach((memory, index) => {
    const details = memoryElement("details", "memory-item");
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
  }

  if (record.evidence.length) {
    const evidence = memoryElement("details", "memory-detail-section memory-write-drawer");
    evidence.append(memoryCardSummary("原始对话证据"));
  for (const message of record.evidence) {
    evidence.append(memoryTextBlock(
      `${message.role === "user" ? "Sienna" : "Lucien"} · #${message.id} · ${formatMemoryTime(message.created_at)}`,
      message.text,
    ));
  }
    memoryDetailBody.append(evidence);
  }

  if (record.attempts.length || record.jobs.length) {
    const execution = memoryElement("details", "memory-detail-section memory-write-drawer");
    execution.append(memoryCardSummary("执行记录"));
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
    if (attempt.receipt && Object.keys(attempt.receipt).length) details.append(memoryWriteReceipt(attempt.receipt));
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
    if (job.receipt && Object.keys(job.receipt).length) details.append(memoryWriteReceipt(job.receipt));
    execution.append(details);
  }
    memoryDetailBody.append(execution);
  }
  memoryDetailBody.scrollTop = 0;
}

async function openMemoryInjectionDetail(eventId, source = null) {
  beginMemoryDetail("本轮记忆运行详情", source);
  try {
    const response = await fetch(`${API}/app/memory-center/injections/${eventId}`, { headers: auth() });
    if (!response.ok) throw new Error("这条注入记录不可用");
    renderMemoryInjectionDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

async function openMessageMemory(messageId, source = null) {
  beginMemoryDetail("本轮记忆运行详情", source);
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

async function openMemoryWriteDetail(recordId, source = null) {
  beginMemoryDetail("记忆写入详情", source);
  try {
    const response = await fetch(`${API}/app/memory-center/writes/${encodeURIComponent(recordId)}`, { headers: auth() });
    if (!response.ok) throw new Error("这条写入记录不可用");
    renderMemoryWriteDetail(await response.json());
  } catch (error) {
    memoryDetailBody.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}


const memoryTransferPath = "/app/memory-transfer";
let memoryTransferBusy = false;

async function memoryTransferRequest(path, options) {
  const response = await fetch(API + memoryTransferPath + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "记忆迁移操作失败");
  return result;
}

async function refreshMemoryImports() {
  const { imports } = await memoryTransferRequest("/imports");
  const list = document.querySelector("#memoryImportJobs");
  const labels = { preview: "待确认", in_progress: "待继续", failed: "失败", complete: "已完成", rolled_back: "已回退" };
  const formats = { json: "JSON", "ombre-brain": "Ombre Brain", serein: "Serein" };
  list.replaceChildren();
  for (const job of imports) {
    const path = "/imports/" + job.id;
    const item = memoryElement("article", "memory-transfer-job");
    item.append(memoryElement("strong", "", formats[job.format] + " · " + labels[job.status]));
    item.append(memoryElement("p", "muted", new Date(job.created_at).toLocaleString()));
    item.append(memoryElement("p", "", "总数 " + job.total + " · 有效 " + job.valid + " · 重复 " + job.duplicates + " · 异常 " + job.invalid));
    item.append(memoryElement("p", "", "已处理 " + job.processed + "/" + job.valid + " · 已导入 " + job.inserted + " · 写入时跳过 " + job.skipped));
    if (job.issues.length) {
      const issues = document.createElement("details");
      issues.append(memoryElement("summary", "", "查看异常（最多显示 50 条）"));
      const rows = document.createElement("ul");
      for (const issue of job.issues) rows.append(memoryElement("li", "", "第 " + issue.position + " 项 · " + issue.error));
      issues.append(rows);
      item.append(issues);
    }
    if (job.error) item.append(memoryElement("p", "muted", job.error));
    const actions = memoryElement("div", "memory-transfer-actions");
    if (job.valid && ["preview", "in_progress", "failed"].includes(job.status)) {
      const run = memoryElement("button", "secondary-button", job.status === "preview" ? "确认导入" : "继续或重试");
      run.type = "button";
      run.addEventListener("click", () => runMemoryTransfer(async status => {
        let progress;
        do {
          progress = await memoryTransferRequest(path + "/advance", { method: "POST" });
          status.textContent = "已处理 " + progress.processed + "/" + progress.valid;
        } while (progress.status === "in_progress");
        if (progress.error) throw new Error(progress.error);
        status.textContent = "导入完成";
      }));
      actions.append(run);
    }
    if (job.has_backup) {
      const backup = memoryElement("a", "secondary-button", "下载导入前备份");
      backup.href = API + memoryTransferPath + path + "/backup";
      backup.download = "";
      actions.append(backup);
    }
    if (job.inserted && job.status !== "rolled_back") {
      const rollback = memoryElement("button", "secondary-button", "回退本次导入");
      rollback.type = "button";
      rollback.addEventListener("click", () => {
        if (!window.confirm("移除本批导入且之后没有修改的记忆？已有记忆和后来修改过的记忆会保留。")) return;
        runMemoryTransfer(async status => {
          const result = await memoryTransferRequest(path + "/rollback", { method: "POST" });
          status.textContent = "已回退 " + result.rolled_back + " 条";
        });
      });
      actions.append(rollback);
    }
    if (job.status === "rolled_back") item.append(memoryElement("p", "", "已回退 " + job.rolled_back + " 条"));
    item.append(actions);
    list.append(item);
  }
}

async function runMemoryTransfer(operation) {
  if (memoryTransferBusy) return;
  memoryTransferBusy = true;
  const status = document.querySelector("#memoryTransferStatus");
  status.textContent = "处理中…";
  try {
    await operation(status);
    await refreshMemoryImports();
  } catch (error) {
    status.textContent = error.message;
    try { await refreshMemoryImports(); } catch { /* Keep the original error visible. */ }
  } finally {
    memoryTransferBusy = false;
  }
}

document.querySelector("#previewMemoryImport")?.addEventListener("click", () => {
  const file = document.querySelector("#memoryImportFile").files[0];
  if (!file) {
    document.querySelector("#memoryTransferStatus").textContent = "请先选择记忆文件";
    return;
  }
  runMemoryTransfer(async status => {
    await memoryTransferRequest("/imports", { method: "POST", body: file });
    status.textContent = "预览已生成，请查看结果并确认导入";
  });
});

const MEMORY_PAGES = {
  overview: "Mind", library: "记忆档案", core: "记忆档案", recent: "近期原话", organizer: "记忆整理",
  thoughts: "内心世界", inside: "内心世界", actions: "行动与意图", "mind-settings": "内心调节器",
  recall: "检索与索引", "recall-settings": "检索与索引", index: "检索与索引", transfer: "导入与导出",
  "index-breath": "Breath 记忆索引", "index-history": "历史原话索引", "recall-test": "检索测试",
};
let memoryPage = "overview";
let recentMemoryRequest = 0;
let memoryIndexTimer;
let memoryIndexRequest = 0;

const memoryScrollPositions = new Map();
function rememberMemoryScroll(){
  if(renderedMemoryPage)memoryScrollPositions.set(renderedMemoryPage,document.querySelector("#memoryView .memory-content").scrollTop);
}
let renderedMemoryPage = "";
let memoryPageEpoch = 0;
const mindSections = {
  home: ["overview"],
  archive: ["core", "library"],
  inner: ["thoughts", "inside"],
};
const memoryTabsOrder = Object.values(mindSections).flat();
const memoryToolPages = ["recall", "recall-settings", "index"];
const memoryIndexPages = ["index-breath", "index-history", "recall-test"];

function backFromMemory() {
  navigationBack(() => {
    if (memoryPage === "index-history" && historyIndexConversation) showMemoryPage("index-history", { direction: "back" });
    else if (memoryIndexPages.includes(memoryPage)) showMemoryPage("index", { direction: "back" });
    else if (memoryPage !== "overview") {
      const tab = memoryTabsOrder.includes(memoryPage);
      showMemoryPage("overview", { tab, direction: tab ? "tab-back" : "back" });
    }
    else go(memoryReturnView || "home");
  });
}

function memoryPageKey(page, indexConversation = null) {
  if (page === "index-history" && indexConversation) return "index-history:" + indexConversation.id;
  return page;
}
function showMemoryPage(page, {animate=true, refresh=false, tab=false, query, direction, indexConversation=null, restore} = {}) {
  if(animate)settleSurfaceTransition();
  const view=document.querySelector("#memoryView");
  const content=view.querySelector(".memory-content");
  const key=memoryPageKey(page,indexConversation);
  const previous=renderedMemoryPage;
  const tabOrder = memoryToolPages.includes(page) ? memoryToolPages : memoryTabsOrder;
  const oldIndex = tabOrder.indexOf(previous), newIndex = tabOrder.indexOf(key);
  const switchingTabs = tab && oldIndex >= 0 && newIndex >= 0;
  if(animate&&!refresh&&previous&&(previous!==key||query!==undefined)&&typeof navigateSubpage==="function"){
    const state=mind.navigationState();
    if (query !== undefined) Object.assign(state, { category: "", layer: "" });
    navigateSubpage(
      { ...captureHomePage("memory"), page, indexConversation, mind: state, query: query ?? librarySearch.elements.query.value },
      { replace: switchingTabs && previous !== "overview" },
    );
  }
  if(previous && !refresh && !view.classList.contains("hidden"))rememberMemoryScroll();
  const motion=direction||(switchingTabs?(newIndex<oldIndex?"tab-back":"tab-forward"):page==="overview"?"back":"forward");
  const update=()=>{
    const epoch=++memoryPageEpoch;
    stopMemoryIndexPolling();
    restore?.();
    if (query !== undefined) {
      mind.restoreNavigationState({ category: "", layer: "" });
      librarySearch.elements.query.value = query;
    }
    memoryPage=page;renderedMemoryPage=key;
    historyIndexConversation = indexConversation;
    view.querySelectorAll("[data-memory-page]").forEach(panel=>panel.classList.toggle("hidden",panel.dataset.memoryPage!==page));
    view.querySelector("#memoryToolTabs")?.classList.toggle("hidden", !memoryToolPages.includes(page));
    view.querySelectorAll("[data-memory-tab]").forEach(button =>
      button.setAttribute("aria-current", button.dataset.memoryTab === page ? "page" : "false"));
    const menu = view.querySelector("#mindMenu");
    if (menu) menu.open = false;
    const [active] = Object.entries(mindSections).find(([, pages]) => pages.includes(page)) ?? [];
    const archiveTabs = view.querySelector("#mindArchiveTabs");
    archiveTabs?.classList.toggle("hidden", active !== "archive");
    archiveTabs?.classList.remove("archive-tabs-away");
    view.querySelector("#mindInnerTabs")?.classList.toggle("hidden", active !== "inner");
    view.querySelectorAll("[data-mind-nav]").forEach(b=>b.setAttribute("aria-current",b.dataset.mindNav===active?"page":"false"));
    document.querySelector("#memoryTitle").textContent=MEMORY_PAGES[page];
    document.querySelector("#mindSubtitle").textContent=page==="overview"?"内心地层":"";
    document.querySelector("#mindDock").classList.toggle("hidden",!active);
    const backLabel = indexConversation ? "返回会话列表"
      : memoryIndexPages.includes(page) ? "返回索引管理"
      : active && active !== "home" ? "返回地层" : "返回上一级";
    document.querySelector("#memoryBack").setAttribute("aria-label", backLabel);
    const desired=query!==undefined?0:memoryScrollPositions.get(key)||0;
    const same=previous===key;
    let loading;
    // Keep the mounted page when the active tab is tapped again. Returning
    // from an actual navigation still reads fresh data.
    if(!same||refresh||query!==undefined){
      if(page==="overview")loading=mind.overview();
      if(page==="core")loading=loadCoreLibrary(document.querySelector("#mindCore"));
      if (page === "library") {
        mind.libraryFilters(view.querySelector("#mindLibraryType"), view.querySelector("#mindLibraryLayer"));
        loading = loadMemoryLibrary();
      }
      if(page==="thoughts")loading=mind.thoughts();
      if(page==="inside")loading=mind.inside();
      if(page==="actions")loading=mind.actions();
      if(page==="mind-settings")loading=mind.settingsPage();
      if(page==="recent")loading=loadRecentMemory();
      if(page==="organizer")loading=loadMemoryOrganizerSettings();
      if(page==="recall"&&!memoryFeed)loading=loadMemoryList(true);
      if(page==="recall-settings")loading=loadMemoryRecallSettings();
      if(page==="index")loading=loadMemoryIndex();
      if(page==="index-breath")loading=loadMemoryIndexListing("breath", indexListingPages.get(key));
      if(page==="index-history")loading=loadMemoryIndexListing("history", indexListingPages.get(key));
      if(page==="recall-test")loading=loadRecallTestConversations();
      if(page==="transfer")loading=runMemoryTransfer(async status=>{status.textContent="";});
    }else if(page==="index")loading=loadMemoryIndex();
    content.scrollTop=desired;
    const initial=content.scrollTop;
    let scrollAnchor = initial;
    content.onscroll = active === "archive" && archiveTabs ? () => {
      const top = Math.max(0, content.scrollTop);
      if (top > 0 && Math.abs(top - scrollAnchor) < 8) return;
      archiveTabs.classList.toggle("archive-tabs-away", top > 0 && top > scrollAnchor);
      scrollAnchor = top;
    } : null;
    if(loading&&typeof loading.then==="function"){
      Promise.resolve(loading).catch(()=>{}).then(()=>{
        // Restore after async content has been rendered, unless the user has
        // already moved on or scrolled somewhere else.
        if (epoch === memoryPageEpoch && content.scrollTop === initial) {
          content.scrollTop = desired;
          scrollAnchor = content.scrollTop;
        }
      });
    }
  };
  if(animate&&previous&&previous!==key&&!view.classList.contains("hidden"))transitionSurface(update,{direction:motion,target:content});
  else update();
}

async function memoryCenterRequest(path, method = "GET", payload) {
  const response = await fetch(API + "/app/memory-center/" + path, {
    method, cache: "no-store", ...(payload === undefined ? {} : {
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "读取记忆中心失败");
  return data;
}

async function loadRecentMemory() {
  const request = ++recentMemoryRequest;
  const list = document.querySelector("#recentMemoryList");
  const status = document.querySelector("#recentMemoryStatus");
  const space = document.querySelector("#recentMemorySpace").value;
  list.replaceChildren();
  status.textContent = "正在读取原始互动…";
  try {
    const { items } = await memoryCenterRequest("recent?" + new URLSearchParams({ space }));
    if (request !== recentMemoryRequest) return;
    for (const item of items) {
      const card = memoryElement("details", "memory-recent-card");
      const heading = memoryElement("summary", "");
      const spaceTitle = item.space === "reading" ? "共读" : "普通聊天";
      heading.append(memoryElement("strong", "", item.title),
        memoryElement("span", "muted", spaceTitle + " · " + new Date(item.completed_at).toLocaleString()));
      card.append(heading);
      for (const source of item.sources) {
        const name = source.role === "user" ? "Sienna" : "Lucien";
        card.append(memoryElement("p", "memory-source-label", name + " · 消息 #" + source.id + " · " + new Date(source.created_at).toLocaleString()),
          memoryElement("p", "memory-source-text", source.text));
        if (source.truncated) card.append(memoryElement("p", "muted", "长消息节选，完整原文在来源会话中。"));
      }
      card.append(memoryElement("p", "muted", "来源会话 · " + item.conversation_id));
      list.append(card);
    }
    status.textContent = items.length ? "最近 " + items.length + " 轮已完成互动" : "此空间还没有已完成的真实互动";
  } catch (error) {
    if (request === recentMemoryRequest) status.textContent = error.message;
  }
}

function stopMemoryIndexPolling() {
  clearTimeout(memoryIndexTimer);
  memoryIndexRequest++;
}

function renderMemoryIndexCard(prefix, counts, unit, status, label) {
  const { total, indexed, pending, preparing } = counts;
  const ready = status !== "unconfigured" && !pending && !preparing;
  document.querySelector("#" + prefix + "State").textContent = ready ? (total ? "已就绪" : "暂无索引内容") : label;
  document.querySelector("#" + prefix + "Counts").textContent = `已索引 ${indexed} / ${total} ${unit}`;
  document.querySelector("#" + prefix + "Percent").textContent = `${total ? Math.floor(indexed * 100 / total) : 0}%`;
  document.querySelector("#" + prefix + "Pending").textContent = `待处理 ${pending} ${unit}`
    + (preparing ? ` · ${preparing} 组待分段` : "");
  const progress = document.querySelector("#" + prefix + "Progress");
  progress.max = Math.max(total, 1);
  progress.value = indexed;
}

async function loadMemoryIndex() {
  stopMemoryIndexPolling();
  const request = memoryIndexRequest;
  const status = document.querySelector("#memoryIndexStatus");
  const retry = document.querySelector("#retryMemoryIndex");
  const rebuild = document.querySelector("#rebuildMemoryIndex");
  try {
    const result = await memoryCenterRequest("index");
    if (request !== memoryIndexRequest) return;
    const labels = {
      unconfigured: "尚未配置向量模型", running: "后台正在建立索引", failed: "索引处理失败",
      pending: "等待后台索引", paused: "后台索引已暂停", ready: "索引已就绪", waiting_retry: "等待重试",
    };
    const retryTime = result.retry_at && new Date(result.retry_at).toLocaleString("zh-CN", {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
    });
    const lastSuccess = result.last_success_at && new Date(result.last_success_at).toLocaleString("zh-CN");
    const message = [!["failed", "waiting_retry"].includes(result.status) && result.error, retryTime && `预计 ${retryTime} 重试`, lastSuccess && `最近成功 ${lastSuccess}`].filter(Boolean).join(" · ");
    if (status.textContent !== message) status.textContent = message;
    renderMemoryIndexCard("memoryIndex", result, "条", result.status, labels[result.status]);
    if (result.segments) {
      const {total, indexed, pending, old_available} = result.segments;
      document.querySelector("#longMemoryIndexCounts").textContent = `长记忆分段索引 ${indexed} / ${total} 条记忆`;
      document.querySelector("#longMemoryIndexPercent").textContent = `${total ? Math.floor(indexed * 100 / total) : 0}%`;
      const progress = document.querySelector("#longMemoryIndexProgress");
      progress.max = Math.max(total, 1);
      progress.value = indexed;
      document.querySelector("#memoryIndexPending").textContent = `待补建 ${result.pending + old_available} 条记忆`;
      document.querySelector("#longMemoryIndexPending").textContent = `待补建 ${pending} 条` + (pending ? ` · 旧索引可用 ${old_available} 条` : "");
    }
    if (result.history) renderMemoryIndexCard("historyIndex", result.history, "段", result.status, labels[result.status]);
    const progress = result.progress;
    const failed = ["failed", "waiting_retry"].includes(result.status);
    const running = !failed && result.status !== "ready" && (result.status === "running" || result.manual_queued || progress?.active);
    const complete = result.status === "ready" && progress?.total > 0;
    retry.disabled = running || complete || result.status === "unconfigured" || (!failed && !result.maintenance_pending && !result.history?.preparing);
    rebuild.disabled = running || result.status === "unconfigured";
    retry.classList.toggle("index-task-running", running);
    retry.textContent = running ? "正在补建…" : complete ? `✓ 全部补建完成 · ${progress.total}/${progress.total}` :
      `${failed ? "重试补建" : "补建待处理索引"}（${result.maintenance_pending} 条）`;
    const task = document.querySelector("#memoryIndexTask");
    task.classList.toggle("hidden", !running && !failed);
    if (running || failed) {
      const completed = progress?.completed || 0;
      const total = progress?.total ?? result.maintenance_pending;
      document.querySelector("#memoryIndexTaskCount").textContent = `已完成 ${completed}/${total} 条`;
      document.querySelector("#memoryIndexTaskPercent").textContent = `${total ? Math.floor(completed * 100 / total) : 0}%`;
      const bar = document.querySelector("#memoryIndexTaskProgress");
      bar.max = Math.max(total, 1);
      bar.value = completed;
      document.querySelector("#memoryIndexTaskHint").textContent = failed ? result.error || labels[result.status] : "已有索引仍可正常使用，无需重复点击";
      document.querySelector("#memoryIndexMaintenance").open = true;
    }
    if (complete) document.querySelector("#memoryIndexMaintenance").open = true;
  } catch (error) {
    if (request !== memoryIndexRequest) return;
    status.textContent = error.message;
    retry.disabled = rebuild.disabled = true;
  }
  if (currentView() === "memory" && memoryPage === "index") {
    memoryIndexTimer = setTimeout(loadMemoryIndex, 4000);
  }
}

async function queueMemoryIndex(action) {
  if (action === "rebuild" && !window.confirm("重新建立 Breath 长期记忆和历史原话的向量索引？重建期间仍可使用关键词检索。若使用云端模型，可能产生费用。")) return;
  stopMemoryIndexPolling();
  const request = memoryIndexRequest;
  const status = document.querySelector("#memoryIndexStatus");
  const retry = document.querySelector("#retryMemoryIndex");
  retry.disabled = true;
  retry.classList.add("index-task-running");
  retry.textContent = "正在补建…";
  document.querySelector("#rebuildMemoryIndex").disabled = true;
  status.textContent = "正在提交索引任务…";
  try {
    await memoryCenterRequest("index/" + action, "POST");
    if (request === memoryIndexRequest) await loadMemoryIndex();
  } catch (error) {
    if (request !== memoryIndexRequest) return;
    status.textContent = error.message;
    retry.classList.remove("index-task-running");
    retry.textContent = "重试补建";
    retry.disabled = false;
    memoryIndexTimer = setTimeout(loadMemoryIndex, 4000);
  }
}

document.querySelector("#recentMemorySpace")?.addEventListener("change", loadRecentMemory);
document.querySelector("#refreshRecentMemory")?.addEventListener("click", loadRecentMemory);
document.querySelector("#retryMemoryIndex")?.addEventListener("click", () => queueMemoryIndex("retry"));
document.querySelector("#rebuildMemoryIndex")?.addEventListener("click", () => queueMemoryIndex("rebuild"));

const breathIndexSearch = document.querySelector("#breathIndexSearch");
let breathIndexFilter = "";
document.querySelectorAll("[data-breath-filter]").forEach(button => button.addEventListener("click", () => {
  breathIndexFilter = button.dataset.breathFilter;
  breathIndexSearch.elements.query.value = "";
  indexListingPages.delete("index-breath");
  showMemoryPage("index-breath");
}));
const recallTestForm = document.querySelector("#memoryRecallTestForm");
let historyIndexConversation = null;
const indexListingPages = new Map();
let indexListingRequest = 0;

function indexButton(text, onClick) {
  const button = memoryElement("button", "secondary-button", text);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

function indexRecord(root, title, content, facts) {
  const record = memoryElement("details", "memory-index-record");
  const summary = memoryElement("summary");
  summary.append(memoryElement("strong", "", title),
    memoryElement("span", "memory-index-preview", content),
    memoryElement("small", "memory-index-facts", facts.filter(Boolean).join(" · ")));
  record.append(summary, memoryElement("p", "memory-index-text", content));
  record.addEventListener("toggle", () => {
    if (!record.open) return;
    for (const previous of root.querySelectorAll("details[open]")) {
      if (previous !== record) previous.open = false;
    }
  });
  return record;
}

function indexSource(space, conversationId) {
  return [space === "reading" ? "共读" : space === "chat" ? "聊天" : space,
    conversationId && `会话 ${conversationId}`].filter(Boolean).join(" · ") || "来源未记录";
}

async function loadMemoryIndexListing(kind, page = 1) {
  const request = ++indexListingRequest;
  const epoch = memoryPageEpoch;
  const root = document.querySelector(`#${kind}IndexItems`);
  const notice = document.querySelector(`#${kind}IndexNotice`);
  const pager = document.querySelector(`#${kind}IndexPages`);
  const params = new URLSearchParams({page});
  const conversation = kind === "history" ? historyIndexConversation : null;
  const groupList = kind === "history" && !conversation;
  const key = memoryPageKey(kind === "breath" ? "index-breath" : "index-history", conversation);
  if (kind === "breath") {
    params.set("query", breathIndexSearch.elements.query.value.trim());
    params.set("memory_filter", breathIndexFilter);
  } else {
    document.querySelector("#historyIndexBack").classList.toggle("hidden", groupList);
    if (conversation) params.set("conversation_id", conversation.id);
  }
  notice.textContent = "正在读取…";
  root.replaceChildren();
  pager.replaceChildren();
  try {
    const result = await memoryCenterRequest(`index/${kind}?${params}`);
    if (request !== indexListingRequest || epoch !== memoryPageEpoch || currentView() !== "memory") return;
    indexListingPages.set(key, result.page);
    if (kind === "breath") {
      const filters = document.querySelector("#breathIndexFilters");
      filters.replaceChildren(...[["", "全部", "all"], ["long", "长记忆", "long"], ["pending", "待补建", "pending"]].map(([value, label, count]) => {
        const button = memoryElement("button", "reasoning-choice", `${label} ${result.counts[count]}`);
        button.type = "button";
        button.classList.toggle("selected", breathIndexFilter === value);
        button.setAttribute("aria-pressed", String(breathIndexFilter === value));
        button.addEventListener("click", () => { breathIndexFilter = value; loadMemoryIndexListing("breath"); });
        return button;
      }));
    }
    const subject = kind === "breath" ? "条记忆" : groupList ? "个会话" : "个分段";
    notice.textContent = kind === "breath" && !params.get("query") && result.total ? "" : [conversation?.title, `${result.total} ${subject}`].filter(Boolean).join(" · ");
    const states = {indexed: "已索引", pending: "待索引", stale: "旧索引", unconfigured: "未配置向量"};
    result.items.forEach(item => {
      if (groupList) {
        const button = indexButton(item.title, () => showMemoryPage("index-history", { indexConversation: item }));
        button.classList.add("memory-index-group");
        button.append(memoryElement("small", "memory-index-facts", `已索引 ${item.indexed} / ${item.total} 段`));
        root.append(button);
        return;
      }
      const breath = kind === "breath";
      const space = breath ? item.source_space : item.conversation_id.startsWith("reading-") ? "reading" : "chat";
      const sourceId = breath ? item.source_message_id : item.reply_ids.join("、");
      const segments = item.segments || [];
      const record = indexRecord(root, breath ? item.title || `记忆 #${item.id}` : `分段 #${item.id}`, item.content, [
        states[item.status], item.dimensions && `${item.dimensions} 维`, indexSource(space, item.source_conversation_id || item.conversation_id),
        item.annotation_id ? `批注 ${item.annotation_id}` : sourceId && `消息 ${sourceId}`,
        item.archived && "已归档",
        segments.length && `片段 ${segments.filter(part => part.status === "indexed").length} / ${segments.length}`,
      ]);
      if (segments.length) {
        const summary = record.querySelector("summary");
        summary.classList.add("long-memory-summary");
        summary.replaceChildren(memoryElement("strong", "", item.title || `记忆 #${item.id}`),
          memoryElement("small", "memory-index-facts", `${rockTypeLabel(item)} · ${segments.length} 个片段`),
          memoryElement("small", "memory-index-facts", `已完成 ${segments.filter(part => part.status === "indexed").length}/${segments.length} 个片段`));
        const original = record.querySelector(".memory-index-text");
        original.remove();
        const parts = memoryElement("div", "memory-index-segment-section");
        for (const part of segments) {
          const row = memoryElement("div", "memory-index-part");
          row.append(memoryElement("small", "memory-index-facts", `片段 ${part.part} · ${states[part.status]}`),
            memoryElement("p", "memory-index-text", part.content));
          parts.append(row);
        }
        const full = indexButton("查看完整原始记忆", () => {
          original.classList.toggle("hidden");
          full.textContent = original.classList.contains("hidden") ? "查看完整原始记忆" : "收起完整原始记忆";
        });
        original.classList.add("hidden");
        record.append(parts, full, original);
      }
      root.append(record);
    });
    if (result.pages > 1) {
      const previous = indexButton("上一页", () => loadMemoryIndexListing(kind, result.page - 1));
      const next = indexButton("下一页", () => loadMemoryIndexListing(kind, result.page + 1));
      previous.disabled = result.page === 1;
      next.disabled = result.page === result.pages;
      pager.append(previous, memoryElement("span", "muted", `${result.page} / ${result.pages}`), next);
    }
  } catch (error) {
    if (request === indexListingRequest && epoch === memoryPageEpoch) notice.textContent = error.message;
  }
}

breathIndexSearch?.addEventListener("submit", event => {
  event.preventDefault();
  loadMemoryIndexListing("breath");
});
document.querySelector("#historyIndexBack")?.addEventListener("click", backFromMemory);

async function loadRecallTestConversations() {
  const epoch = memoryPageEpoch;
  const select = recallTestForm.elements.conversation;
  const current = select.value;
  try {
    const response = await fetch(`${API}/app/conversations`);
    if (!response.ok) return;
    const result = await response.json();
    if (epoch !== memoryPageEpoch) return;
    const conversations = result.conversations.filter(item => !item.archived || item.id === current);
    select.replaceChildren(...conversations.map(item => new Option(item.title || item.id, item.id)));
    if (!conversations.some(item => item.id === "main")) select.prepend(new Option("主会话", "main"));
    select.value = conversations.some(item => item.id === current) ? current : "main";
  } catch {}
}

recallTestForm?.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = recallTestForm.elements;
  const button = recallTestForm.querySelector("button[type=submit]");
  const notice = document.querySelector("#memoryRecallTestStatus");
  const root = document.querySelector("#memoryRecallTestItems");
  const query = fields.query.value.trim();
  if (!query) return;
  const epoch = memoryPageEpoch;
  button.disabled = true;
  notice.textContent = "正在检索…";
  root.replaceChildren();
  try {
    const result = await memoryCenterRequest("recall/test", "POST", {query, conversation_id: fields.conversation.value});
    if (epoch !== memoryPageEpoch) return;
    const breath = result.items || [];
    const history = result.history || [];
    const items = [...breath, ...history];
    const selected = items.filter(item => item.selected_rank).length;
    notice.textContent = [
      `召回 ${items.length} 条`, `最终选中 ${selected} 条`, result.error, result.history_error,
    ].filter(Boolean).join(" · ");
    if (result.semantic) {
      root.append(memoryFacts(recallDiagnosticFacts(result.semantic)));
    }
    function section(title, rows, isHistory) {
      root.append(memoryElement("h3", "", title));
      if (!rows.length) root.append(memoryElement("p", "muted", "暂无召回结果"));
      const ordered = [...rows].sort((left, right) => (left.selected_rank ?? Infinity) - (right.selected_rank ?? Infinity));
      for (const item of ordered) {
        const name = isHistory ? item.book_title || item.speaker || "历史原话" : item.title || `记忆 #${item.id}`;
        const source = isHistory ? item.conversation_id || item.book_id : item.source_conversation_id;
        const historyTypes = {message: "消息", annotation: "批注", annotation_reply: "批注回复", passage: "读过的原文"};
        const reference = isHistory ? `${historyTypes[item.source_type]} ${item.source_id}`
          : item.source_message_ids.length && `消息 ${item.source_message_ids.join("、")}`;
        const record = indexRecord(root, name, item.content || item.text, [
          item.selected_rank ? `选中 #${item.selected_rank}` : "未选中",
          indexSource(item.source_space || item.space, source), reference,
          `向量相似度 ${item.vector_similarity?.toFixed(3) ?? "—"}`,
          isHistory ? "" : `重排分数 ${item.rerank_score?.toFixed(3) ?? "—"}`,
          item.segment && `命中片段 ${item.segment.part} / ${item.segment.total}`,
        ]);
        if (item.segment) {
          const match = item.segment;
          record.append(memoryElement("small", "memory-index-facts", `片段 ${match.start + 1}–${match.end} 字符 · 相似度 ${match.similarity?.toFixed(3) ?? "—"}`),
            memoryElement("p", "memory-index-text", match.content));
          if (match.matched_parts?.length > 1) record.append(memoryElement("small", "memory-index-facts",
            `达标片段 ${match.matched_parts.map(part => `#${part.part} (${part.similarity.toFixed(3)})`).join("、")}`));
        }
        root.append(record);
      }
    }
    section("Breath 记忆", breath, false);
    section("历史原话与共读来源", history, true);
  } catch (error) {
    if (epoch === memoryPageEpoch) notice.textContent = error.message;
  } finally { button.disabled = false; }
});

const librarySearch = document.querySelector("#memoryLibrarySearch");
const libraryMore = document.querySelector("#moreLibraryMemories");
let libraryCursor = null;
let libraryRequest = 0;
let libraryQuery = "";
const libraryMonths = new Map();
const libraryMonthFormat = new Intl.DateTimeFormat("zh-CN", {year:"numeric", month:"long"});

const ROCK_TYPE_LABELS = { memory: "经历", feel: "感受", dream: "梦境", knowledge: "知识" };
const ROCK_MOOD_LABELS = { warm:"温柔", sweet:"甜", calm:"平静", flutter:"心动", fire:"燃", hope:"期待", joy:"快乐", yearn:"想她", fresh:"清新", rain:"低落", night:"夜深", weary:"累", stuffy:"闷", grit:"咬牙", jolt:"惊", ache:"委屈", awkward:"尴尬", sour:"酸", anger:"气", grieve:"难受" };
function rockTypeLabel(item) { return ROCK_TYPE_LABELS[item.memory_type] || "经历"; }

const coreDayFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "long", day: "numeric",
});
const coreClockFormat = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function coreDateLabel(value, formatter, fallback = "未记录") {
  if (!value) return fallback;
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? fallback : formatter.format(date);
}

function coreChangeLabel(version) {
  if (version.version === 1) return "首次形成";
  const archived = version.active === false || version.active === 0;
  if (version.operation === "merge") return archived ? "合并归档" : "合并认知";
  if (version.operation === "restore") return "恢复认知";
  if (archived) return "已归档";
  if (version.operation === "write") return "补充或修订";
  return "认知变化";
}

function renderCoreHistory(panel, versions, item, onRestore) {
  const days = new Map();
  for (const version of [...versions].sort((a, b) => a.version - b.version)) {
    const date = coreDateLabel(version.changed_at, coreDayFormat);
    if (!days.has(date)) days.set(date, []);
    days.get(date).push(version);
  }
  for (const [date, changes] of days) {
    const day = memoryElement("section", "mind-core-history-day");
    day.append(memoryElement("h4", "", date));
    const clocks = changes.map(change => coreDateLabel(change.changed_at, coreClockFormat, ""));
    changes.forEach((change, index) => {
      const entry = memoryElement("article", "mind-core-change");
      let time = clocks[index];
      if (time && clocks.indexOf(time) !== clocks.lastIndexOf(time)) {
        const fraction = change.changed_at.match(/\.(\d+)/)?.[1];
        if (fraction) time += "." + fraction;
      }
      const heading = memoryElement("h5", "", [time, coreChangeLabel(change)].filter(Boolean).join(" · "));
      entry.append(heading, memoryElement("p", "mind-core-prose", change.content));
      if (change.reason) entry.append(memoryTextBlock("变化理由", change.reason));
      if (change.source_ids && change.source_ids !== "[]" && change.source_ids.length) {
        const sources = memoryElement("details", "mind-core-sources");
        sources.append(memoryElement("summary", "", "查看来源"), memoryTextBlock("来源消息", change.source_ids));
        entry.append(sources);
      }
      if (change.version !== item.version) {
        const restore = memoryElement("button", "secondary-button", "恢复这条认知");
        restore.type = "button";
        restore.addEventListener("click", async () => {
          restore.disabled = true;
          try {
            await memoryCenterRequest("core/" + item.id + "/restore/" + change.version + "?expected_version=" + item.version, "POST");
            onRestore();
          } catch (error) {
            entry.append(memoryElement("p", "memory-error", error.message));
            restore.disabled = false;
          }
        });
        entry.append(restore);
      }
      day.append(entry);
    });
    panel.append(day);
  }
  if (!days.size) panel.append(memoryElement("p", "muted", "暂无认知变化记录"));
}

async function loadCoreHistory(item) {
  return item.history ??= await (item.historyRequest ??= memoryCenterRequest("core/" + item.id + "/history")
    .then(result => result.items)
    .finally(() => { delete item.historyRequest; }));
}

function coreMemoryCard(item, onRestore) {
  const card = memoryElement("article", "mind-core-card");
  const formed = coreDateLabel(item.created_at, coreDayFormat);
  const revised = coreDateLabel(item.updated_at, coreDayFormat);
  const date = memoryElement("time", "mind-core-formed", "首次形成 · " + formed);
  if (item.created_at) date.dateTime = item.created_at;
  const lastChanged = revised === "未记录" || item.updated_at === item.created_at
    ? revised : revised + " " + coreDateLabel(item.updated_at, coreClockFormat);
  card.append(date, memoryElement("p", "mind-core-prose", item.content));
  card.append(memoryElement("p", "mind-core-meta", "最近修订 · " + lastChanged));
  if (!item.active) card.append(memoryTextBlock("归档原因", item.reason, "未记录"));

  const history = memoryElement("details", "mind-core-history");
  const panel = memoryElement("div", "mind-core-history-body");
  history.append(memoryElement("summary", "", "回望认知的变化"), panel);
  let loading = false, loaded = false;
  history.addEventListener("toggle", async () => {
    if (!history.open || loading || loaded) return;
    loading = true;
    panel.replaceChildren(memoryElement("p", "muted", "正在读取认知变化…"));
    try {
      const items = await loadCoreHistory(item);
      panel.replaceChildren();
      renderCoreHistory(panel, items, item, onRestore);
      loaded = true;
    } catch (error) { panel.replaceChildren(memoryElement("p", "memory-error", error.message)); }
    finally { loading = false; }
  });
  card.append(history);
  return card;
}

function openCoreObservation(item, opener, onRestore) {
  const card = coreMemoryCard(item, () => {
    if (memoryDetailDialog.open && memoryDetailBody.firstElementChild === card) {
      closeSurfaceDialog(memoryDetailDialog);
    }
    onRestore();
  });
  beginMemoryDetail("植物观察手记", opener);
  memoryDetailBody.replaceChildren(card);
}

// Drawing and controls from design/mind/garden-preview.html.
function gardenArt() {
  const seasons=[
    {name:"春",en:"SPRING",months:[3,4,5],bg:"#E6EBDA",ground:"#A3B69B",leaf:"#8FAE86",flower:"#E2B5B6"},
    {name:"夏",en:"SUMMER",months:[6,7,8],bg:"#DDEAE2",ground:"#91AE96",leaf:"#648E79",flower:"#E3D5A3"},
    {name:"秋",en:"AUTUMN",months:[9,10,11],bg:"#F0E5D0",ground:"#B6B497",leaf:"#BA9C6F",flower:"#C98D70"},
    {name:"冬",en:"WINTER",months:[12,1,2],bg:"#E4EBE9",ground:"#ADBFBA",leaf:"#7E9C91",flower:"#E8E1CD"}
  ];
  const svg=(body,viewBox)=>`<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" aria-hidden="true" focusable="false">${body}</svg>`;
  function plant(record, seasonIndex = 3) {
    // Stable identity: numeric IDs cycle through the collection; other IDs use a stable hash.
    const key = String(record?.id ?? "");
    const hash = Array.from(key).reduce((h,c)=>(Math.imul(h,31)+c.codePointAt(0))>>>0,0);
    const variant = /^\d+$/.test(key) ? Number(BigInt(key)%12n) : hash%12;
    const palettes=[
      {leaf:"#A1B994",dark:"#809D7B",tint:"#E6C3CD"},
      {leaf:"#85A98C",dark:"#6E937A",tint:"#F1DBA8"},
      {leaf:"#B9A071",dark:"#A68E69",tint:"#D2A181"},
      {leaf:"#93ADA2",dark:"#78958A",tint:"#E6E2D8"}
    ];
    const s=palettes[seasonIndex]||palettes[3];
    const mix=(a,b,t)=>"#"+[1,3,5].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-t)+parseInt(b.slice(i,i+2),16)*t).toString(16).padStart(2,"0")).join("");
    const bloom=c=>mix(c,s.tint,.17);
    const path=(d,fill="none",stroke=s.dark,w=1.4)=>`<path d="${d}" fill="${fill}" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
    const line=(d,w=1.6)=>path(d,"none",s.dark,w);
    const ellipse=(x,y,rx,ry,angle,fill=s.leaf,stroke=s.dark,w=.5)=>`<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" transform="rotate(${angle} ${x} ${y})" fill="${fill}" stroke="${stroke}" stroke-width="${w}"/>`;
    const dot=(x,y,r,fill,stroke="none")=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width=".35"/>`;
    const leaves=(ps)=>ps.map(([x,y,a,rx=6,ry=13])=>ellipse(x,y,rx,ry,a)).join("");
    const radial=(x,y,color,n=5,spread=5,rx=3.9,ry=4.8,center="#C6AC78")=>Array.from({length:n},(_,j)=>{const a=j*2*Math.PI/n;return ellipse(x+spread*Math.cos(a),y+spread*Math.sin(a),rx,ry,j*360/n+90,color,mix(color,"#9D907A",.25),.35)}).join("")+dot(x,y,Math.max(1.5,spread*.53),center);
    let art="";
    switch(variant){
      case 0: // 雏菊
        art=line("M55 113 Q49 75 55 35 M53 85 Q34 73 27 56 M54 73 Q77 65 83 46")+leaves([[43,83,-40],[66,72,45],[34,65,-40]]);
        art+=[[55,30],[27,52],[83,42]].map(([x,y])=>radial(x,y,bloom("#F5EEDD"),8,7,3.5,5.9)).join("");break;
      case 1: // 铃兰
        art=line("M51 113 Q43 62 66 23 Q80 18 84 30")+path("M51 113 Q18 67 30 35 Q53 57 51 113Z",s.leaf)+path("M51 113 Q85 69 85 43 Q59 59 51 113Z",s.leaf);
        for(const [x,y] of [[66,29],[59,44],[53,59],[50,75]]) art+=line(`M${x} ${y} q12 -7 14 3`,.9)+path(`M${x+10} ${y-1} q7 -4 10 2 q-1 5 3 9 q-5 -2 -6 1 q-4 -3 -7 0 q-4 -5 0 -12Z`,bloom("#FAF7EC"),"#BCC5B3",.7);break;
      case 2: // 薰衣草
        for(const [x,j] of [[-17,0],[0,1],[17,2]]){art+=line(`M55 113 Q${55+x} 70 ${55+x} ${18+j%2*8}`,1.3);for(let k=0;k<7;k++)art+=ellipse(55+x+(k%2?3:-3),23+j%2*8+k*5,3.7,5,k%2?35:-35,bloom(k%2?"#B4AAC9":"#A39AB7"),"#A29AB0",.35);}
        art+=path("M55 104 Q20 75 25 63 Q47 74 55 104Z",s.leaf)+path("M55 93 Q78 66 87 65 Q75 86 55 93Z",s.leaf);break;
      case 3: // 山茶
        art=line("M55 113 Q45 72 60 33 M53 83 L28 66 M55 67 L80 50",2)+leaves([[31,68,-55,9,16],[77,54,45,9,16],[44,89,-32,9,16],[66,78,45,9,16]]);
        art+=radial(59,32,bloom("#D5A6A4"),7,9,7,9)+radial(59,32,bloom("#E4B8B2"),5,5,4.8,5)+dot(59,32,3,"#D4B37B");break;
      case 4: // 银杏
        art=line("M55 113 Q50 75 60 30 M53 91 L27 65 M53 74 L84 54");
        for(const [x,y,a] of [[60,30,0],[27,65,-45],[84,54,40],[48,60,-25]])art+=`<g transform="translate(${x} ${y}) rotate(${a})">${path("M0 0 Q-25 -15 -15 -28 Q-7 -35 0 -28 Q9 -35 18 -25 Q25 -14 0 0Z",seasonIndex===2?"#C7B474":mix(s.leaf,"#C5B77C",.35),"#AFA46D",.6)}${path("M0 0 L-12 -23 M0 0 V-27 M0 0 L14 -22","none","#AFA46D",.65)}</g>`;break;
      case 5: // 绣球
        art=line("M55 113 Q48 71 55 45",2)+leaves([[37,79,-43,11,21],[73,70,45,11,21]]);
        for(let j=0;j<19;j++){const x=55+Math.sqrt(j)*6*Math.cos(j*2.4),y=38+Math.sqrt(j)*5*Math.sin(j*2.4);art+=radial(x,y,bloom(j%3?"#A9BCCB":"#C3CAD8"),4,3.2,2.9,3.4,"#EBE5CD");}break;
      case 6: // 三叶草
        for(const [x,y] of [[30,63],[55,33],[81,70]]){art+=line(`M55 113 Q55 85 ${x} ${y}`,1.5);for(let k=0;k<3;k++){const a=k*2*Math.PI/3-Math.PI/2;art+=ellipse(x+8*Math.cos(a),y+8*Math.sin(a),8,10,k*120,s.leaf);}}
        break;
      case 7: // 郁金香
        art=line("M55 113 Q47 72 55 35")+path("M55 111 Q20 83 23 53 Q47 65 55 111Z",s.leaf)+path("M55 102 Q85 79 85 48 Q61 66 55 102Z",s.leaf);
        art+=path("M55 47 Q32 43 33 17 L46 25 L55 13 L65 25 L78 17 Q77 43 55 47Z",bloom("#DAB7BE"),"#C49FA9",.7)+path("M55 47 Q47 31 46 25 M55 47 Q63 32 65 25","none","#C49FA9",.7);break;
      case 8: // 尤加利
        art=line("M55 113 Q67 76 50 16");
        for(const [x,y] of [[55,24],[58,40],[61,57],[60,74],[57,91]])art+=ellipse(x-9,y,7,12,-55,mix(s.leaf,"#9AB6AC",.42))+ellipse(x+10,y-5,7,12,48,mix(s.leaf,"#8FAEA4",.42));break;
      case 9: // 勿忘我
        art=line("M55 113 Q45 76 54 37 M52 79 Q24 60 28 40 M54 66 Q78 48 83 27")+leaves([[30,58,-40,5,12],[66,73,40,5,12],[45,94,-25,5,12]]);
        for(const [x,y] of [[24,36],[36,29],[53,30],[63,19],[79,27],[87,38],[43,47]])art+=radial(x,y,bloom("#9FB7D0"),5,4,3.2,3.5,"#D9C181");break;
      case 10: // 蕨类
        for(const k of [-1,0,1]){art+=line(`M55 113 Q${55+k*22} 61 ${55+k*29} ${22+Math.abs(k)*17}`,1.5);for(let j=0;j<7;j++){const x=55+k*(7+j*3),y=94-j*10+Math.abs(k)*3;art+=`<g transform="translate(${x} ${y}) rotate(${k*22})">${ellipse(-7,-2,9-j*.65,3.2,25,s.leaf)}${ellipse(7,-5,9-j*.65,3.2,-25,mix(s.leaf,s.dark,.28))}</g>`;}}break;
      case 11: // 小苍兰
        art=line("M55 113 Q47 61 66 30 M66 30 Q80 25 94 17")+path("M55 111 Q25 80 31 45 Q48 70 55 111Z",s.leaf)+path("M55 105 Q72 69 81 57 Q78 84 55 105Z",s.leaf);
        for(const [x,y] of [[63,32],[75,27],[86,23],[94,17]])art+=path(`M${x-6} ${y+5} Q${x-10} ${y-9} ${x} ${y-7} Q${x+13} ${y-9} ${x+8} ${y+3}Z`,bloom("#DFCEA0"),"#C9B788",.6);break;
    }
    // Growth marks are additive and driven only by explicit stored history operations.
    // The season and the plant ID do not affect the count.
    const history=Array.isArray(record?.history)?record.history:[];
    const live=v=>v.active!==false&&v.active!==0;
    const revisions=history.filter(v=>Number(v.version)>1&&v.operation==="write"&&live(v)).length;
    const merges=history.filter(v=>v.operation==="merge"&&live(v)).length;
    for(let n=0;n<Math.min(revisions,5);n++){const side=n%2?-1:1,y=101-n*8,x=55+side*(9+n*2);art+=line(`M55 ${y+5} Q${x} ${y+3} ${x} ${y}`, .85)+ellipse(x,y-3,4,7,side*42,"#C0D2A4",s.dark,.45);}
    if(merges)art+=line("M55 113 Q83 101 92 72",1.5)+ellipse(83,89,5,10,45,s.leaf)+ellipse(92,72,5,10,28,s.leaf);
    // Same coordinate system as the original gardenArt().plant(): base (0,0), approx. 140 units tall.
    return `<g transform="scale(1.23) translate(-55 -113)">${art}</g>`;
  }
  function landscape(records,seasonIndex=3,year=2026,selectedId=null) {
    const s=seasons[seasonIndex]||seasons[3], y=Number.isInteger(Number(year))?Number(year):"";
    const shown=records.slice(0,2);
    let scene=`<rect width="340" height="350" rx="16" fill="${s.bg}"/><path d="M15 332 V157 A155 140 0 0 1 325 157 V332 M23 332 V157 A147 132 0 0 1 317 157 V332" fill="none" stroke="#9EAE9C" stroke-width=".9"/><circle cx="170" cy="84" r="34" fill="#F8F0D6" stroke="#D1C6A5" stroke-width=".8"/><path d="M170 42 V31 M170 126 V137 M128 84 H117 M212 84 H223" stroke="#C6B88E" stroke-width=".8"/><text x="170" y="81" text-anchor="middle" font-size="16" font-family="Georgia,serif" fill="#8A9277">${y}</text><text x="170" y="95" text-anchor="middle" font-size="6" letter-spacing="2" fill="#999D83">GROWING</text><path d="M0 252 Q80 191 169 257 Q255 192 340 242 V350 H0Z" fill="${s.ground}" opacity=".3"/><path d="M0 279 Q95 238 173 270 Q250 249 340 276 V350 H0Z" fill="${s.ground}" opacity=".4"/><path d="M152 350 Q210 312 168 284 Q149 273 174 252" fill="none" stroke="#EDE3CD" stroke-width="21"/><path d="M152 350 Q210 312 168 284 Q149 273 174 252" fill="none" stroke="#C5BEA8" stroke-dasharray="2 7" stroke-width="1"/>`;
    for(const x of [35,53,288,304]) scene+=`<path d="M${x} 282 Q${x-3} 247 ${x+4} 216 M${x} 264 q-19 -5 -16 -20 q14 2 16 20 M${x} 248 q16 -3 17 -17 q-14 0 -17 17" fill="${s.leaf}" stroke="${s.leaf}" stroke-width=".8" opacity=".45"/>`;
    shown.forEach((r,i)=>{const x=shown.length===1?170:104+i*132;scene+=`<g transform="translate(${x} 281)" opacity="${selectedId===null||String(r.id)===String(selectedId)?1:.72}">${String(r.id)===String(selectedId)?'<ellipse cy="8" rx="55" ry="17" fill="#F7EBD0" stroke="#B6AA8B" stroke-width=".8" stroke-dasharray="3 3"/>':""}<ellipse rx="42" ry="10" fill="#829480" opacity=".18"/>${plant(r,seasonIndex)}<path d="M-16 3 H16 L12 23 H-12Z" fill="#8C9F8B" stroke="#899780" stroke-width=".6"/><text y="17" text-anchor="middle" font-size="9" fill="#FFFDF2">0${i+1}</text></g>`;});
    for(let i=0;i<22;i++){const x=17+i*14,y=310+i%4*7;scene+=`<path d="M${x} ${y} q-4 -8 -8 -9 m8 9 q3 -9 8 -11" stroke="#819C83" stroke-width=".65" fill="none"/><circle cx="${x}" cy="${y-4}" r="1.4" fill="${i%2?"#F8EFDA":"#D5BFA0"}"/>`;}
    return svg(scene,"0 0 340 350");
  }
  function portrait(record,seasonIndex=3){return svg(`<circle cx="60" cy="52" r="44" fill="#F7F5EB" stroke="#C7D2C0" stroke-width=".6"/><g transform="translate(60 100) scale(.57)">${plant(record,seasonIndex)}</g><path d="M39 103 H81" stroke="#B2BFA9" stroke-width=".8"/>`,"0 0 120 110");}
  function specimen(){return svg(`<rect x="5" y="3" width="55" height="72" rx="3" fill="#F9F4E8" stroke="#C8B99D"/><rect x="9" y="7" width="47" height="64" fill="none" stroke="#DDCFB8" stroke-width=".7"/><path d="M23 60 Q37 44 43 15" stroke="#9D9477" fill="none"/><path d="M25 57 Q5 28 43 15 Q59 43 25 57Z" fill="#C2AD83" stroke="#AC9973" stroke-width=".8"/><path d="M25 57 L43 15 M31 43 L20 30 M34 37 L48 29 M29 47 L42 44" stroke="#958465" stroke-width=".7" fill="none"/><path d="M17 65 H48" stroke="#C7BAA0"/>`,"0 0 65 78");}
  return {seasons,landscape,portrait,specimen};
}
function mountCoreGarden(root, records, restore, state) {
  const art = gardenArt();
  const $=id=>root.querySelector("#"+id);
  const node = memoryElement;
  const btn=(text,onClick,pressed)=>{const b=node("button","",text);b.type="button";if(pressed!==undefined)b.setAttribute("aria-pressed",String(pressed));b.onclick=onClick;return b;};
  const dates=r=>{const d=new Date(r.created_at || NaN);return Number.isNaN(d.valueOf())?null:d;};
  const dateLabel = value => coreDateLabel(value, coreDayFormat);
  const plantDate = new Intl.DateTimeFormat("zh-CN", {month:"long", day:"numeric"});
  const years=[...new Set(records.map(dates).filter(Boolean).map(d=>d.getFullYear()))].sort((a,b)=>b-a);
  const ordered = [...records].sort((a,b) =>
    (dates(a)?.valueOf() ?? Infinity) - (dates(b)?.valueOf() ?? Infinity) || a.id - b.id);
  const living = ordered.filter(r => r.active);
  const archived = ordered.filter(r => !r.active);
  const newest = living.filter(dates).at(-1) ?? archived.filter(dates).at(-1);
  const initial = newest ? dates(newest) : new Date();
  let year = state?.year ?? initial.getFullYear(), month = state?.month ?? initial.getMonth() + 1;
  let season = state?.season ?? art.seasons.findIndex(s => s.months.includes(initial.getMonth()+1));
  let query = state?.query ?? "", selected = state?.selected ?? null;
  if (!years.includes(year)) years.unshift(year);
  $("garden-search").value = query;
  const onRestore = () => restore({year,month,season,query,selected,indexPage,archivePage});
  let refreshArt;
  let indexPage = state?.indexPage ?? 0, archivePage = state?.archivePage ?? 0;
  function pageItems(items, page, pageSize, target, change) {
    const count = Math.max(1, Math.ceil(items.length / pageSize));
    page = Math.min(page, count - 1);
    const prev = btn("上一页", () => change(page - 1));
    const next = btn("下一页", () => change(page + 1));
    prev.disabled = page === 0;
    next.disabled = page === count - 1;
    target.replaceChildren(...(count > 1 ? [prev, node("small", "", (page + 1) + " / " + count), next] : []));
    return {page, items: items.slice(page * pageSize, (page + 1) * pageSize)};
  }
  for(const y of years){const o=node("option","",String(y)+" 年");o.value=String(y);$("garden-year").append(o);}
  $("garden-year").onchange=e=>{year=Number(e.target.value);month=0;indexPage=0;selected=null;render();};
  $("garden-search").oninput=e=>{query=e.target.value.trim();indexPage=0;archivePage=0;selected=null;render();};
  const match=r=>!query||String(r.content||"").toLocaleLowerCase().includes(query.toLocaleLowerCase());
  function render(){
    const active = living.filter(r => match(r) && (query || !dates(r) ||
      (dates(r).getFullYear() === year && (!month || dates(r).getMonth()+1 === month))));
    const index = pageItems(active, indexPage, 4, $("garden-index-pages"), page => {
      indexPage = page;
      render();
    });
    indexPage = index.page;
    $("garden-year").value = String(year);
    const drawLandscape = () => {
      $("garden-scene").style.background = art.seasons[season].bg;
      $("garden-landscape").innerHTML = art.landscape(living, season, year, selected);
    };
    drawLandscape();
    const seasonButtons = art.seasons.map((s,i) => {
      const button = btn("", () => {
        season = i;
        seasonButtons.forEach((control, j) => control.setAttribute("aria-pressed", String(i === j)));
        drawLandscape();
        for (const [record, pic] of portraits) pic.innerHTML = art.portrait(record, season);
      }, i === season);
      button.append(node("strong","",s.name),node("small","",s.en));
      return button;
    });
    $("garden-seasons").replaceChildren(...seasonButtons);
    $("garden-months").replaceChildren(...Array.from({length:12},(_,i) => {
      const m = i+1;
      const count = living.filter(r => dates(r)?.getFullYear() === year && dates(r).getMonth()+1 === m).length;
      return btn(String(m).padStart(2,"0")+(count?" ·":""), () => {
        month = month === m ? 0 : m;
        indexPage = 0;
        selected = null;
        render();
      }, m === month);
    }));
    $("garden-index-title").textContent = query ? "搜索结果" : "生长图鉴";
    $("garden-count").textContent=active.length+" 条认知"+(query?" · 跨年月":month?" · "+year+" 年 "+month+" 月":" · "+year+" 年");
    $("garden-index").replaceChildren();
    const portraits = new Map();
    for (const record of index.items) {
      const button = btn("", () => {
        selected = record.id;
        for (const plant of $("garden-index").children) {
          plant.setAttribute("data-observed", String(plant === button));
        }
        drawLandscape();
        openCoreObservation(record, button, onRestore);
      });
      button.className = "garden-plant";
      button.setAttribute("aria-haspopup", "dialog");
      button.setAttribute("data-observed", String(record.id === selected));
      const picture = node("div");
      picture.innerHTML = art.portrait(record, season);
      portraits.set(record, picture);
      button.append(picture, node("small", "", coreDateLabel(record.created_at, plantDate)),
        node("strong", "", record.content), node("small", "", "查看植物手记"));
      $("garden-index").append(button);
    }
    if (!index.items.length) {
      $("garden-index").append(node("p", "garden-empty", "此索引暂无匹配的认知"));
    }
    renderArchive();
    refreshArt = record => {
      if (portraits.has(record)) portraits.get(record).innerHTML = art.portrait(record, season);
      if (living.indexOf(record) < 2) drawLandscape();
    };
  }
  function renderArchive() {
    const past = archived.filter(match);
    const archive = pageItems(past, archivePage, 8, $("garden-archive-pages"), page => {
      archivePage = page;
      renderArchive();
    });
    archivePage = archive.page;
    $("garden-archive-list").replaceChildren(...archive.items.map(record => {
      const entry = node("details", "archive-entry");
      entry.append(node("summary", "", dateLabel(record.created_at)), coreMemoryCard(record, onRestore));
      return entry;
    }));
    if (!past.length) $("garden-archive-list").append(node("p", "garden-empty", "暂无匹配的归档认知"));
  }
  $("garden-specimen").innerHTML=art.specimen();
  render();
  const pending = records.filter(record => record.active && record.version > 1);
  let next = 0;
  for (let worker = 0; worker < Math.min(4, pending.length); worker++) {
    void (async () => {
      while (root.isConnected && next < pending.length) {
        const record = pending[next++];
        try {
          await loadCoreHistory(record);
          refreshArt(record);
        } catch {
          // Keep base artwork when the version history is unavailable.
        }
      }
    })();
  }
}

async function loadCoreLibrary(list, state) {
  const loading = memoryElement("p", "muted", "正在读取核心认知…");
  list.replaceChildren(loading);
  let garden;
  try {
    const {items} = await memoryCenterRequest("core");
    if (loading.parentNode !== list) return;
    const fragment = document.querySelector("#coreGardenTemplate").content.cloneNode(true);
    garden = fragment.querySelector(".garden");
    list.replaceChildren(fragment);
    mountCoreGarden(garden, items, next => {
      if (garden.parentNode === list) void loadCoreLibrary(list, next);
    }, state);
  } catch (error) {
    if ((garden ?? loading).parentNode === list) {
      list.replaceChildren(memoryElement("p", "memory-error", error.message));
    }
  }
}

async function loadMemoryLibrary(append = false) {
  if (append && !libraryCursor) return;
  const request = ++libraryRequest;
  const list = document.querySelector("#memoryLibraryList");
  const status = document.querySelector("#memoryLibraryStatus");
  libraryMore.disabled = true;
  if (!append) {
    libraryQuery = librarySearch.elements.query.value.trim();
    libraryCursor = null;
    libraryMonths.clear();
    list.replaceChildren();
    await mind.loadRegistry();
    if (request !== libraryRequest) return;
  }
  const params = new URLSearchParams({ query: libraryQuery, category: mind.category, layer: mind.layer });
  if (libraryCursor) params.set("before_id", libraryCursor);
  status.textContent = "正在读取长期记忆…";
  try {
    const { items, next_cursor: next } = await memoryCenterRequest("library?" + params);
    if (request !== libraryRequest) return;
    for (const item of items) {
      const date = mind.dayLabel(item.occurred_at || item.created_at);
      const card = memoryElement("button", "memory-record mind-card mind-memory-card");
      card.type = "button"; card.dataset.layer = item.layer || "";
      card.dataset.day=date;
      card.classList.toggle("mind-dream-card",item.memory_type==="dream");
      const color=mind.moodColor(item.mood);
      card.style.setProperty("--mind-accent",color);
      const head=memoryElement("span","mind-memory-head");
      const dot=memoryElement("span","mind-mood-dot");dot.style.background=color;
      head.append(dot,memoryElement("span","",rockTypeLabel(item)+(item.mood?" · "+mind.label(item.mood):"")));
      if(item.intensity!=null)head.append(memoryElement("span","mind-intensity","强度 "+item.intensity+"/10"));
      if(item.pinned)head.append(memoryElement("span","mind-pin","钉选"));
      const foot=memoryElement("span","mind-memory-foot"),weight=memoryElement("span","mind-weight"),bar=document.createElement("progress");
      bar.max=1;bar.value=Math.max(0,Math.min(1,Number(item.weight??.5)));bar.setAttribute("aria-label","记忆权重");
      weight.append(bar,memoryElement("span","",bar.value.toFixed(2)));
      foot.append(weight,memoryElement("span","","浮起 "+(item.surface_count||0)+" 次"));
      card.append(head,...(item.title?[memoryElement("strong","mind-entry-title",item.title)]:[]),
        memoryElement("span","memory-source-text mind-memory-prose",item.excerpt||""),
        memoryElement("span","mind-entry-date",formatMemoryTime(item.occurred_at||item.created_at)),foot);
      if(item.memory_type==="dream")card.append(memoryElement("span","mind-dream-open","翻开全文 ›"));
      card.addEventListener("click", () => openLibraryMemory(item.id, card));
      const timestamp = new Date(item.occurred_at || item.created_at || NaN);
      const month = Number.isNaN(timestamp.valueOf()) ? -Infinity
        : timestamp.getFullYear() * 12 + timestamp.getMonth();
      if (!libraryMonths.has(month)) {
        const section = memoryElement("section", "mind-library-month");
        section.append(memoryElement("h3", "mind-date-heading",
          month === -Infinity ? "日期未记录" : libraryMonthFormat.format(timestamp)));
        const following = [...libraryMonths.keys()].filter(key => key < month).sort((a,b) => b-a)[0];
        list.insertBefore(section, libraryMonths.get(following) ?? null);
        libraryMonths.set(month, section);
      }
      const section = libraryMonths.get(month);
      card.dataset.timestamp = String(timestamp.valueOf());
      const following = [...section.children].slice(1).find(node =>
        Number(node.dataset.timestamp) < timestamp.valueOf());
      section.insertBefore(card, following ?? null);
    }
    libraryCursor = next;
    status.textContent = list.querySelector(".mind-memory-card") ? "" : "这一层暂时没有记录。";
  } catch (error) {
    if (request === libraryRequest) status.textContent = error.message;
  } finally {
    if (request === libraryRequest) {
      libraryMore.disabled = !libraryCursor;
      libraryMore.classList.toggle("hidden", !libraryCursor);
    }
  }
}

async function openLibraryMemory(id, opener) {
  beginMemoryDetail("长期记忆", opener);
  const stage = memoryElement("div", "memory-library-detail");
  stage.append(memoryElement("p", "muted", "正在读取完整正文…"));
  memoryDetailBody.replaceChildren(stage);
  await showLibraryRecord(stage, id);
}

async function showLibraryRecord(stage, id) {
  try {
    const record = await memoryCenterRequest("library/" + id);
    if (!stage.isConnected) return;
    renderLibraryRecord(stage, record);
  } catch (error) {
    if (stage.isConnected) stage.replaceChildren(memoryElement("p", "memory-error", error.message));
  }
}

function renderLibraryRecord(stage, record) {
  const actions = memoryElement("div", "memory-panel-actions");
  const status = memoryElement("p", "memory-error");
  status.setAttribute("role", "status");
  for (const [key, label] of [["pinned", record.pinned ? "取消钉选" : "钉选"], ["archived", record.archived ? "恢复" : "归档"]]) {
    const button = memoryElement("button", "secondary-button", label);
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await memoryCenterRequest("library/" + record.id + "/management?" + new URLSearchParams({[key]: !record[key]}), "PATCH");
        await showLibraryRecord(stage, record.id);
        loadMemoryLibrary();
      } catch (error) { status.textContent = error.message; button.disabled = false; }
    });
    actions.append(button);
  }
  stage.replaceChildren(memoryFacts([
    ["类型", rockTypeLabel(record)],
    ["地层", ({pinned:"钉选",active:"活跃",faded:"淡了",sleeping:"沉睡",archived:"归档"})[record.layer] || ""],
    ["浮现次数", record.surface_count || 0],
    ["情绪", record.mood ? mind.label(record.mood) : "未记录"],
    ...(record.intensity == null ? [] : [["情绪强度", record.intensity]]),
    ...(record.weight == null ? [] : [["重要度", record.weight]]),
    ...(record.pinned == null ? [] : [["置顶", record.pinned ? "是" : "否"]]),
    ...(record.title ? [["标题", record.title]] : []),
    ["原始日期", record.occurred_at || record.created_at],
    ["来源系统", record.source || ""],
  ]), memoryTextBlock("完整正文", record.content), actions, status);
  for (const [key, label] of [["sources", "原话证据"], ["revisions", "历史版本"]]) {
    const group = memoryElement("details", "memory-item");
    group.append(memoryElement("summary", "", label + " · " + record[key].length));
    if (!record[key].length) group.append(memoryElement("p", "muted", "暂无记录"));
    for (const entry of record[key]) {
      const item = entry && typeof entry === "object" ? entry : {};
      const text = item.text ?? item.content ?? item.body_md ?? item.source?.content ?? (typeof entry === "string" ? entry : "");
      const sourceId = item.message_id ?? item.ref ?? item.source?.id ?? item.id;
      const title = [item.role === "user" ? "Sienna" : item.role === "assistant" ? "Lucien" : "",
        sourceId == null ? "" : "#" + sourceId, item.conversation_id, item.changed_at ?? item.occurred_at].filter(Boolean).join(" · ");
      if (text) group.append(memoryTextBlock(title || label, text));
      const original = memoryElement("details", "memory-readable-raw");
      original.append(memoryElement("summary", "", "来源与记录字段"),
        memoryTextBlock("原始记录", JSON.stringify(entry, null, 2)));
      group.append(original);
    }
    stage.append(group);
  }
}

librarySearch?.addEventListener("submit", event => {
  event.preventDefault();
  loadMemoryLibrary();
});
libraryMore?.addEventListener("click", () => loadMemoryLibrary(true));
document.querySelector("#newLibraryMemory")?.classList.add("hidden");

const mind = createMindUI({
  api: API, headers: auth, formatTime: formatMemoryTime,
  openLibrary: openLibraryMemory, reloadLibrary: () => loadMemoryLibrary(),
  refreshModelPickerSettings, renderTextModelSelect, textModelSelection,
  showDialog: (dialog, source) => showSurfaceDialog(dialog, source),
  closeDialog: dialog => closeSurfaceDialog(dialog),
});
document.querySelector("#mindSearch")?.addEventListener("submit",e=>{e.preventDefault();showMemoryPage("library",{query:e.currentTarget.elements.query.value.trim()});});

const mindMenu = document.querySelector("#mindMenu");
mindMenu?.addEventListener("keydown", event => {
  if (event.key !== "Escape" || !mindMenu.open) return;
  event.preventDefault();
  mindMenu.open = false;
  mindMenu.querySelector("summary").focus();
});
document.addEventListener("click", event => {
  if (mindMenu?.open && !mindMenu.contains(event.target)) mindMenu.open = false;
});
document.querySelector("#openConversationSummary")?.addEventListener("click", () => {
  if (mindMenu) mindMenu.open = false;
});
