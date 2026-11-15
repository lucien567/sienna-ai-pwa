/* Local-only usage analytics: query lightweight metrics aggregates, never message text. */
let usageStatsRequest = 0;
const usageModelFilter = document.querySelector("#statsModelFilter");
const usagePeriod = document.querySelector("#statsPeriod");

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
function usageModelName(provider, model) {
  const label = ROUTES.find(([id]) => id === provider)?.[1] || provider || "未知通道";
  return model ? label + " · " + model : label + " · 未报告模型名";
}
function usageCacheRate(row) {
  return Number.isFinite(row?.cache_hit_percent) ? row.cache_hit_percent.toFixed(1) + "%" : "未提供";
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
  svg.setAttribute("aria-label", "每日" + (field === "cache_hit_percent" ? "缓存命中率" : "回复耗时") + "趋势");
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
    count.textContent = usageNumber(item.replies) + " 次回复";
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
function usageActivityHeatmap(target, data, period) {
  target.replaceChildren();
  if (!data.length) return usagePanelMessage(target, "暂无回复活跃记录。");
  const byDay = new Map(data.map(item => [item.day, item.replies]));
  const totalDays = period === 0 ? 365 : Math.min(period, 365);
  const today = new Date();
  const grid = document.createElement("div");
  grid.className = "stats-heatmap";
  for (let offset = totalDays - 1; offset >= 0; offset--) {
    const date = new Date(today.getTime());
    date.setUTCHours(12, 0, 0, 0);
    date.setUTCDate(date.getUTCDate() - offset);
    const key = date.toISOString().slice(0, 10);
    const count = byDay.get(key) || 0;
    const square = document.createElement("span");
    square.dataset.level = String(count === 0 ? 0 : count < 3 ? 1 : count < 6 ? 2 : count < 12 ? 3 : 4);
    square.title = key + " · " + count + " 次回复（UTC）";
    grid.append(square);
  }
  target.append(grid);
  const footnote = document.createElement("p");
  footnote.className = "stats-hint";
  footnote.textContent = "近 " + totalDays + " 天；每天一格，颜色越深表示当日记录的回复越多。按 UTC 日期归档。";
  target.append(footnote);
}
function usageHistoryTable(target, days) {
  target.replaceChildren();
  if (!days.length) return usagePanelMessage(target, "还没有缓存历史数据。");
  const table = document.createElement("div");
  table.className = "stats-daily-table";
  const header = document.createElement("div");
  header.className = "stats-daily-row";
  for (const text of ["日期（UTC）", "缓存命中率", "有缓存统计/回复数"]) {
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
async function loadUsageStats() {
  if (currentView() !== "stats") return;
  const token = ++usageStatsRequest;
  const notice = document.querySelector("#statsNotice");
  notice.textContent = "正在读取本地统计…";
  let provider = "", model = "";
  if (usageModelFilter.value) {
    try { [provider, model] = JSON.parse(usageModelFilter.value); } catch {}
  }
  const params = new URLSearchParams({ days: usagePeriod.value, provider, model });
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
    const summary = result.summary || {};
    notice.textContent = "已有 " + usageNumber(result.historical_conversations) + " 个会话、" + usageNumber(result.historical_messages) +
      " 条历史消息。下方用量只统计升级后有记录的 AI 回复。";
    const tiles = document.querySelector("#statsSummary");
    tiles.replaceChildren(
      usageTile("已记录 AI 回复", usageNumber(summary.replies)),
      usageTile("成功回复", usageNumber(summary.succeeded)),
      usageTile("输入 Token", summary.input_reported ? usageNumber(summary.input_tokens) : "未提供"),
      usageTile("输出 Token", summary.output_reported ? usageNumber(summary.output_tokens) : "未提供"),
      usageTile("缓存 Token", summary.cache_reported ? usageNumber(summary.cached_tokens) : "未提供"),
      usageTile("总体缓存命中", usageCacheRate(summary)),
      usageTile("平均回复耗时", usageSeconds(summary.avg_elapsed_ms)),
      usageTile("有缓存统计的回复", usageNumber(summary.cache_reported)),
    );
    usageDailyLine(document.querySelector("#statsCacheTrend"), result.days || [], "cache_hit_percent", n => n.toFixed(0) + "%", 100);
    usageDailyLine(document.querySelector("#statsLatencyTrend"), (result.days || []).map(item => ({
      ...item, elapsed_seconds: Number.isFinite(item.avg_elapsed_ms) ? item.avg_elapsed_ms / 1000 : null,
    })), "elapsed_seconds", n => n.toFixed(1) + "s");
    usageModelBreakdown(document.querySelector("#statsModelSplit"), result.models || []);
    usageActivityHeatmap(document.querySelector("#statsActivity"), result.days || [], Number(usagePeriod.value));
    usageHistoryTable(document.querySelector("#statsCacheHistory"), result.days || []);
  } catch (error) {
    if (token === usageStatsRequest) notice.textContent = "读取失败：" + error.message;
  }
}
usagePeriod.addEventListener("change", loadUsageStats);
usageModelFilter.addEventListener("change", loadUsageStats);
document.querySelector("#statsBack").addEventListener("click", () => go("settings"));
