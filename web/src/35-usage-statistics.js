/* Local-only usage analytics: query lightweight metrics aggregates, never message text. */
let usageStatsRequest = 0;
const usageModelFilter = document.querySelector("#statsModelFilter");
const usagePeriod = document.querySelector("#statsPeriod");

const usageSourceFilter = document.querySelector("#statsSourceFilter");
const usageConnectionFilter = document.querySelector("#statsConnectionFilter");
const usageSources = {
  chat: "普通聊天", legacy_chat: "历史聊天统计", summary_auto: "自动摘要",
  summary_manual: "手动摘要", summary_preview: "摘要预览",
  memory_auto: "自动记忆整理", memory_manual: "手动记忆整理",
  dream_auto: "自动梦境", dream_manual: "手动梦境", hook: "Hook 判断",
  embedding: "检索向量（Embedding）", rerank: "重排（Rerank）",
  embedding_index: "后台向量索引", embedding_index_manual: "手动向量索引",
  reading_auto: "共读主动发言", reading_reconcile: "共读草稿判断",
};
if (usageSourceFilter) {
  for (const [value, label] of Object.entries(usageSources)) {
    usageSourceFilter.add(new Option(label, value));
  }
}

function usagePanelMessage(element, message) {
  element.replaceChildren();
  const note = document.createElement("p");
  note.className = "stats-empty";
  note.textContent = message;
  element.append(note);
}
function usageTile(name, value) {
  const tile = document.createElement("div");
  tile.className = "stats-tile";
  const label = document.createElement("small");
  label.textContent = name;
  const number = document.createElement("strong");
  number.textContent = value;
  tile.append(label, number);
  return tile;
}
let codexQuotaRequested = false;
const codexQuotaButton = document.querySelector("#refreshCodexQuota");
async function refreshCodexQuota() {
  if (codexQuotaButton.disabled) return;
  codexQuotaRequested = true;
  codexQuotaButton.disabled = true;
  const target = document.querySelector("#codexQuotaWindows");
  const status = document.querySelector("#codexQuotaStatus");
  status.textContent = "正在读取额度…";
  try {
    const response = await fetch(API + "/app/codex-rate-limits");
    if (!response.ok) throw new Error("额度接口暂不可用");
    const result = await response.json();
    target.replaceChildren();
    for (const window of result.windows || []) {
      const row = document.createElement("div");
      row.className = "stats-model-row";
      const head = document.createElement("div");
      head.className = "stats-model-head";
      const title = document.createElement("strong");
      const mins = window.duration_minutes;
      const duration = Number.isFinite(mins) && mins > 0
        ? (mins % 1440 === 0 ? mins / 1440 + " 天" : mins % 60 === 0 ? mins / 60 + " 小时" : mins + " 分钟")
        : (window.kind === "primary" ? "主要窗口" : "次要窗口");
      title.textContent = window.name + " · " + duration;
      const amount = document.createElement("span");
      amount.textContent = "已用 " + usagePercent(window.used_percent) + " · 剩余 " + usagePercent(window.remaining_percent);
      head.append(title, amount);
      row.append(head);
      if (Number.isFinite(window.used_percent)) {
        const track = document.createElement("div");
        track.className = "stats-bar";
        const fill = document.createElement("i");
        fill.style.width = window.used_percent + "%";
        track.append(fill);
        row.append(track);
      }
      const reset = document.createElement("small");
      reset.className = "stats-model-detail";
      reset.textContent = "重置时间 " + (Number.isFinite(window.resets_at)
        ? usageTime(new Date(window.resets_at * 1000).toISOString(), true) : "未提供");
      row.append(reset);
      target.append(row);
    }
    status.textContent = (target.childElementCount ? "" : "渠道未提供额度窗口 · ") + "更新于 " + usageTime(result.updated_at, true);
  } catch (error) {
    target.replaceChildren();
    status.textContent = "读取失败：" + error.message;
  } finally {
    codexQuotaButton.disabled = false;
  }
}
codexQuotaButton.addEventListener("click", refreshCodexQuota);

function usageModelName(provider, model) {
  const label = ROUTES.find(([id]) => id === provider)?.[1] || provider || "未知通道";
  return model ? label + " · " + model : label + " · 未报告模型名";
}
function usageCacheRate(row) {
  return Number.isFinite(row?.cache_hit_percent) ? row.cache_hit_percent.toFixed(row.thread ? 2 : 1) + "%" : "未提供";
}
// Date-only values are local calendar dates from the server. Use UTC arithmetic
// here only to advance YYYY-MM-DD keys without browser DST shifts.
const usageDate = day => new Date(day + "T12:00:00Z");
const usageDayKey = date => date.toISOString().slice(0, 10);
function usageShiftDay(day, delta) {
  const date = usageDate(day);
  date.setUTCDate(date.getUTCDate() + delta);
  return usageDayKey(date);
}
function usageDenseDays(rows, startDay, endDay) {
  if (!startDay || !endDay || startDay > endDay) return [];
  const byDay = new Map(rows.map(item => [item.day, item]));
  const all = [];
  for (let day = startDay; day <= endDay; day = usageShiftDay(day, 1)) {
    all.push(byDay.get(day) || { day, replies: 0, cache_hit_percent: null, avg_elapsed_ms: null });
  }
  return all;
}
function usageDailyLine(target, rows, field, format, fixedMax = 0) {
  target.replaceChildren();
  const points = rows.map((row, index) => {
    const value = row[field];
    return { date: row.day, index, value: Number.isFinite(value) ? value : null };
  });
  const available = points.filter(point => point.value !== null);
  if (!available.length) return usagePanelMessage(target, "所选时间内尚无可用数据。");
  const max = fixedMax || Math.max(1, ...available.map(point => point.value));
  const w = 540, h = 190, left = 42, right = 12, top = 18, bottom = 38;
  const plotWidth = w - left - right, plotHeight = h - top - bottom;
  const spaceX = index => left + plotWidth * index / Math.max(1, points.length - 1);
  const spaceY = value => top + plotHeight * (1 - value / max);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 540 190");
  svg.setAttribute("class", "stats-chart");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "每日" + (field === "cache_hit_percent" ? "缓存命中率" : "调用耗时") + "趋势");
  const node = (name, attrs, value) => {
    const item = document.createElementNS(ns, name);
    for (const [key, val] of Object.entries(attrs)) item.setAttribute(key, String(val));
    if (value != null) item.textContent = value;
    svg.append(item);
    return item;
  };
  for (let step = 0; step <= 4; step++) {
    const v = max * step / 4;
    const y = spaceY(v);
    node("line", { x1: left, y1: y, x2: w-right, y2: y, stroke: "#d9e5ef", "stroke-width": 1 });
    node("text", { x: left-7, y: y+4, "text-anchor": "end", class: "stats-chart-label" }, format(v));
  }
  let path = "";
  let previous = -2;
  for (const point of available) {
    path += (point.index === previous + 1 ? " L" : " M") + spaceX(point.index).toFixed(2) + "," + spaceY(point.value).toFixed(2);
    previous = point.index;
  }
  node("path", { d: path, fill: "none", stroke: "#639bcc", "stroke-width": 3, "stroke-linecap": "round", "stroke-linejoin": "round" });
  for (const point of available) {
    const circle = node("circle", { cx: spaceX(point.index), cy: spaceY(point.value), r: 3.5, fill: "#fff", stroke: "#6097c5", "stroke-width": 2 });
    const tip = document.createElementNS(ns, "title");
    tip.textContent = point.date + " · " + format(point.value);
    circle.append(tip);
  }
  const first = rows[0]?.day || "";
  const last = rows[rows.length - 1]?.day || "";
  node("text", { x: left, y: h-9, class: "stats-chart-label" }, first.slice(5));
  node("text", { x: w-right, y: h-9, "text-anchor": "end", class: "stats-chart-label" }, last.slice(5));
  target.append(svg);
}
function usageModelBreakdown(target, models) {
  target.replaceChildren();
  if (!models.length) return usagePanelMessage(target, "暂无模型统计。");
  const max = Math.max(1, ...models.map(item => item.replies || 0));
  for (const item of models) {
    const row = document.createElement("div");
    row.className = "stats-model-row";
    const head = document.createElement("div");
    head.className = "stats-model-head";
    const title = document.createElement("strong");
    title.textContent = usageModelName(item.provider_id, item.model_id);
    const count = document.createElement("span");
    count.textContent = usageNumber(item.replies) + " 条记录";
    head.append(title, count);
    const track = document.createElement("div");
    track.className = "stats-bar";
    const fill = document.createElement("i");
    fill.style.width = Math.max(0, Math.min(100, (item.replies || 0) / max * 100)) + "%";
    track.append(fill);
    const detail = document.createElement("div");
    detail.className = "stats-model-detail";
    const tokens = document.createElement("span");
    tokens.textContent = "输入 " + (item.input_reported ? usageNumber(item.input_tokens) : "未提供") +
      " · 输出 " + (item.output_reported ? usageNumber(item.output_tokens) : "未提供");
    const cache = document.createElement("span");
    cache.textContent = "缓存 " + usageCacheRate(item);
    detail.append(tokens, cache);
    row.append(head, track, detail);
    target.append(row);
  }
}
function usageActivityHeatmap(target, data, startDay, endDay, period, timeZone) {
  target.replaceChildren();
  if (!data.length || !startDay || !endDay) return usagePanelMessage(target, "暂无记录活跃记录。");
  const byDay = new Map(data.map(item => [item.day, item.replies]));
  // As in Jude, the heatmap is a compact calendar of weeks. For "all"
  // statistics, keep the heatmap to the latest year (totals remain all-time).
  const totalDays = period === 0 ? 365 : Math.min(period, 365);
  const chartStart = usageShiftDay(endDay, -(totalDays - 1));
  const gridStart = usageShiftDay(chartStart, -usageDate(chartStart).getUTCDay());
  const weekEnd = usageShiftDay(endDay, 6 - usageDate(endDay).getUTCDay());
  const weeks = Math.floor((usageDate(weekEnd) - usageDate(gridStart)) / 86400000 / 7) + 1;

  const layout = document.createElement("div");
  layout.className = "stats-heatmap-layout";
  const weekdays = document.createElement("div");
  weekdays.className = "stats-heatmap-weekdays";
  for (const label of ["日", "一", "二", "三", "四", "五", "六"]) {
    const item = document.createElement("span");
    item.textContent = label;
    weekdays.append(item);
  }
  const scroller = document.createElement("div");
  scroller.className = "stats-heatmap-scroll";
  scroller.setAttribute("aria-label", "按周滚动查看每日记录");
  const calendar = document.createElement("div");
  calendar.className = "stats-heatmap-calendar";
  const months = document.createElement("div");
  months.className = "stats-heatmap-months";
  const grid = document.createElement("div");
  grid.className = "stats-heatmap";

  for (let week = 0; week < weeks; week++) {
    const start = usageShiftDay(gridStart, week * 7);
    const month = document.createElement("span");
    for (let dayIndex = 0; dayIndex < 7; dayIndex++) {
      const date = usageShiftDay(start, dayIndex);
      if (date.slice(8) === "01") {
        month.textContent = date.slice(5, 7) === "01" ? date.slice(0, 4) : Number(date.slice(5, 7)) + "月";
        break;
      }
    }
    months.append(month);
    const column = document.createElement("div");
    column.className = "stats-heatmap-week";
    for (let dayIndex = 0; dayIndex < 7; dayIndex++) {
      const date = usageShiftDay(start, dayIndex);
      const square = document.createElement("span");
      if (date < chartStart || date > endDay) {
        square.className = "stats-heatmap-outside";
        square.setAttribute("aria-hidden", "true");
      } else {
        const count = byDay.get(date) || 0;
        square.dataset.level = String(count === 0 ? 0 : count < 3 ? 1 : count < 6 ? 2 : count < 12 ? 3 : 4);
        square.title = date + " · " + count + " 条记录";
      }
      column.append(square);
    }
    grid.append(column);
  }
  calendar.append(months, grid);
  scroller.append(calendar);
  layout.append(weekdays, scroller);
  target.append(layout);
  scroller.scrollLeft = scroller.scrollWidth;
  const footnote = document.createElement("p");
  footnote.className = "stats-hint";
  footnote.textContent = "每列一周、每行一个星期几；颜色越深，记录越多。"
    + (period === 0 ? "全部记录模式只展示最近一年的热力图。" : "")
    + " 日期按 " + (timeZone || "本地时区") + " 统计。";
  target.append(footnote);
}
function usageHistoryTable(target, days) {
  target.replaceChildren();
  if (!days.length) return usagePanelMessage(target, "还没有缓存历史数据。");
  const table = document.createElement("div");
  table.className = "stats-daily-table";
  const header = document.createElement("div");
  header.className = "stats-daily-row";
  for (const text of ["日期（本地）", "缓存命中率", "有缓存统计/记录数"]) {
    const cell = document.createElement("strong");
    cell.textContent = text;
    header.append(cell);
  }
  table.append(header);
  for (const item of [...days].reverse()) {
    const row = document.createElement("div");
    row.className = "stats-daily-row";
    for (const value of [
      item.day,
      usageCacheRate(item),
      (item.cache_reported || 0) + " / " + (item.replies || 0),
    ]) {
      const cell = document.createElement("span");
      cell.textContent = String(value);
      row.append(cell);
    }
    table.append(row);
  }
  target.append(table);
}
const usageCalls = document.querySelector("#statsCalls");
const usageCallsStatus = document.querySelector("#statsCallsStatus");
const usageCallsPrev = document.querySelector("#statsCallsPrev");
const usageCallsNext = document.querySelector("#statsCallsNext");
let usageCallParams;
let usageCallPage = 1;
let usageCallsHaveMore = false;

async function loadUsageCallDetails(page) {
  const params = usageCallParams;
  if (!params || currentView() !== "stats") return;
  usageCallsPrev.disabled = usageCallsNext.disabled = true;
  usageCallsStatus.textContent = "正在读取…";
  const query = new URLSearchParams(params);
  query.set("detail_page", page);
  try {
    const response = await fetch(API + "/app/usage-stats?" + query.toString());
    if (!response.ok) throw new Error("调用明细暂时无法读取");
    const result = await response.json();
    if (params !== usageCallParams || currentView() !== "stats") return;
    usageCallPage = result.page;
    usageCallsHaveMore = result.has_more;
    usageCallsStatus.textContent = "第 " + usageCallPage + " 页";
    usageCalls.replaceChildren();
    if (!result.items.length) usagePanelMessage(usageCalls, "所选范围暂无调用记录。");
    const statuses = {
      succeeded: "成功", failed: "失败", timeout: "超时", interrupted: "中断",
      incomplete: "未完成", blocked: "已阻止", running: "进行中",
    };
    for (const item of result.items) {
      const row = document.createElement("div");
      row.className = "stats-model-row";
      const head = document.createElement("div");
      head.className = "stats-model-head";
      const model = document.createElement("strong");
      model.textContent = usageModelName(item.provider_id, item.model_id);
      const status = document.createElement("span");
      status.textContent = statuses[item.status] || "状态未知";
      head.append(model, status);
      const context = document.createElement("small");
      context.className = "stats-model-detail";
      context.textContent = [
        new Date(item.recorded_at).toLocaleString(),
        usageSources[item.source] || item.source,
        item.connection_name,
        item.thread && "对话 " + item.thread.conversation,
        item.thread && "Thread " + item.thread.state + " "
          + (item.thread.previous ? item.thread.previous + " → " : "") + item.thread.id,
        item.thread?.reason,
      ].filter(Boolean).join(" · ");
      const usage = document.createElement("small");
      usage.className = "stats-model-detail";
      const tokens = value => Number.isFinite(value) ? usageNumber(value) : "未提供";
      usage.textContent = "输入 " + tokens(item.input_tokens) + " · 输出 " + tokens(item.output_tokens)
        + " · 缓存读取 " + tokens(item.cached_input_tokens) + " · 命中 " + usageCacheRate(item)
        + " · 推理 " + tokens(item.reasoning_tokens)
        + " · " + usageSeconds(item.elapsed_ms)
        + (item.transport_retries ? " · 渠道重试 " + usageNumber(item.transport_retries) : "");
      row.append(head, context, usage);
      usageCalls.append(row);
    }
  } catch {
    if (params !== usageCallParams || currentView() !== "stats") return;
    usageCallsStatus.textContent = "调用明细读取失败";
    if (page === 1 && !usageCalls.childElementCount) {
      const retry = document.createElement("button");
      retry.className = "secondary-button";
      retry.type = "button";
      retry.textContent = "重试";
      retry.addEventListener("click", () => {
        retry.remove();
        void loadUsageCallDetails(1);
      });
      usageCalls.append(retry);
    }
  }
  usageCallsPrev.disabled = usageCallPage <= 1;
  usageCallsNext.disabled = !usageCallsHaveMore;
}

usageCallsPrev.addEventListener("click", () => void loadUsageCallDetails(usageCallPage - 1));
usageCallsNext.addEventListener("click", () => void loadUsageCallDetails(usageCallPage + 1));

async function loadUsageStats() {
  if (currentView() !== "stats") return;
  if (!codexQuotaRequested) void refreshCodexQuota();
  const token = ++usageStatsRequest;
  usageCallParams = null;
  usageCallPage = 1;
  usageCallsHaveMore = false;
  usageCalls.replaceChildren();
  usageCallsStatus.textContent = "";
  usageCallsPrev.disabled = usageCallsNext.disabled = true;
  const notice = document.querySelector("#statsNotice");
  notice.textContent = "正在读取本地统计…";
  let provider = "", model = "";
  if (usageModelFilter.value) {
    try { [provider, model] = JSON.parse(usageModelFilter.value); } catch {}
  }
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const params = new URLSearchParams({
    days: usagePeriod.value, provider, model, tz,
    source: usageSourceFilter?.value || "", connection: usageConnectionFilter?.value || "",
  });
  try {
    const response = await fetch(API + "/app/usage-stats?" + params.toString());
    if (!response.ok) throw new Error("统计接口不可用");
    const result = await response.json();
    if (token !== usageStatsRequest || currentView() !== "stats") return;
    const previousChoice = usageModelFilter.value;
    usageModelFilter.replaceChildren(new Option("全部模型", ""));
    for (const item of result.model_options || []) {
      const value = JSON.stringify([item.provider_id, item.model_id]);
      usageModelFilter.add(new Option(usageModelName(item.provider_id, item.model_id), value));
    }
    if ([...usageModelFilter.options].some(opt => opt.value === previousChoice)) usageModelFilter.value = previousChoice;
    else if (previousChoice) { usageModelFilter.value = ""; loadUsageStats(); return; }
    if (usageConnectionFilter) {
      const selected = usageConnectionFilter.value;
      usageConnectionFilter.replaceChildren(new Option("全部渠道", ""));
      for (const item of result.connection_options || []) {
        const providerLabel = ROUTES.find(([id]) => id === item.provider_id)?.[1] || item.provider_id;
        const label = item.connection_name || (item.connection_id.endsWith(":legacy") ? "历史连接未记录" : "默认连接");
        usageConnectionFilter.add(new Option(`${providerLabel} · ${label}`, item.connection_id));
      }
      if ([...usageConnectionFilter.options].some(opt => opt.value === selected)) usageConnectionFilter.value = selected;
      else if (selected) { loadUsageStats(); return; }
    }
    const summary = result.summary || {};
    notice.textContent = "已有 " + usageNumber(result.historical_conversations) + " 个会话、" + usageNumber(result.historical_messages) +
      " 条历史消息。每日统计按 " + (result.time_zone || tz) + " 的本地日期汇总。";
    const tiles = document.querySelector("#statsSummary");
    tiles.replaceChildren(
      usageTile("模型调用尝试", usageNumber(summary.attempts)),
      usageTile("成功调用", usageNumber(summary.succeeded_attempts)),
      usageTile("失败调用", usageNumber(summary.failed_attempts)),
      usageTile("历史回复记录", usageNumber(summary.historical_replies)),
      usageTile("已记录任务", usageNumber(summary.tasks)),
      usageTile("渠道重试", usageNumber(summary.transport_retries)),
      usageTile("已报告输入 Token", summary.input_reported ? usageNumber(summary.input_tokens) : "未提供"),
      usageTile("已报告输出 Token", summary.output_reported ? usageNumber(summary.output_tokens) : "未提供"),
      usageTile("缓存 Token", summary.cache_reported ? usageNumber(summary.cached_tokens) : "未提供"),
      usageTile("总体缓存命中", usageCacheRate(summary)),
      usageTile("平均成功耗时", usageSeconds(summary.avg_elapsed_ms)),
      usageTile("有缓存统计的记录", usageNumber(summary.cache_reported)),
    );
    const calendarDays = usageDenseDays(result.days || [], result.start_day, result.end_day);
    usageDailyLine(document.querySelector("#statsCacheTrend"), calendarDays, "cache_hit_percent", n => n.toFixed(0) + "%", 100);
    usageDailyLine(document.querySelector("#statsLatencyTrend"), calendarDays.map(item => ({
      ...item, elapsed_seconds: Number.isFinite(item.avg_elapsed_ms) ? item.avg_elapsed_ms / 1000 : null,
    })), "elapsed_seconds", n => n.toFixed(1) + "s");
    usageModelBreakdown(document.querySelector("#statsModelSplit"), result.models || []);
    usageActivityHeatmap(document.querySelector("#statsActivity"), result.days || [],
      result.start_day, result.end_day, Number(usagePeriod.value), result.time_zone);
    usageHistoryTable(document.querySelector("#statsCacheHistory"), result.days || []);
    usageCallParams = params;
    void loadUsageCallDetails(1);
  } catch (error) {
    if (token === usageStatsRequest) notice.textContent = "读取失败：" + error.message;
  }
}
usagePeriod.addEventListener("change", loadUsageStats);
usageModelFilter.addEventListener("change", loadUsageStats);
usageSourceFilter?.addEventListener("change", loadUsageStats);
usageConnectionFilter?.addEventListener("change", loadUsageStats);
document.querySelector("#statsBack").addEventListener("click",()=>navigationBack(()=>go("settings",{category:"advanced"})));
