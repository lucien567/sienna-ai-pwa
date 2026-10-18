export function formatMemoryTime(value) {
  if (!value) return "未记录";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

export function memoryElement(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== "") element.textContent = text;
  return element;
}

export function memoryFacts(values) {
  const list = memoryElement("dl", "memory-facts");
  for (const [label, value] of values) {
    if (value === null || value === undefined || value === "") continue;
    list.append(memoryElement("dt", "", label), memoryElement("dd", "", String(value)));
  }
  return list;
}

export function memoryTextBlock(label, value, fallback = "无可用记录") {
  const section = memoryElement("section", "memory-text-block");
  section.append(memoryElement("h4", "", label));
  section.append(memoryElement("pre", "memory-text", value || fallback));
  return section;
}

export function memoryPill(text, tone = "") {
  return memoryElement("span", `memory-pill ${tone}`.trim(), text);
}
