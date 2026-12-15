function tableCells(line) {
  return line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
}

function tableDivider(line) {
  const cells = tableCells(line);
  return cells.length > 0 && cells.every(cell => /^:?-{3,}:?$/.test(cell));
}

function startsBlock(lines, index) {
  const line = lines[index] || "";
  return isMarkdownDivider(line)
    || /^\s{0,3}(?:`{3,}|~{3,})/.test(line)
    || /^#{1,6}\s+/.test(line)
    || /^\s*>\s?/.test(line)
    || /^\s*(?:[-+*]|\d+[.)])\s+/.test(line)
    || (line.includes("|") && tableDivider(lines[index + 1] || ""));
}

function isMarkdownDivider(line) {
  return /^\s{0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(line);
}

export function splitMarkdownBubbles(value) {
  const lines = String(value || "").trim().replace(/\r\n?/g, "\n").split("\n");
  const parts = [];
  let current = [];
  let fence = null;
  let blankLines = 0;
  const isList = line => /^\s*(?:[-+*]|\d+[.)])\s+\S/.test(line);
  const isHeading = line => /^\s{0,3}#{1,6}\s+\S/.test(line);
  const isQuote = line => /^\s*>/.test(line);
  const flush = () => {
    if (current.length) parts.push(current.join("\n").trim());
    current = [];
  };
  for (const line of lines) {
    const marker = /^\s{0,3}(`{3,}|~{3,})/.exec(line)?.[1] || null;
    if (fence) {
      if (blankLines) current.push(...Array(blankLines).fill(""));
      blankLines = 0;
      current.push(line);
      if (marker && marker[0] === fence[0] && marker.length >= fence.length) fence = null;
      continue;
    }
    if (!line.trim()) {
      blankLines += 1;
      continue;
    }
    if (isMarkdownDivider(line)) {
      flush();
      parts.push(line.trim());
      blankLines = 0;
      continue;
    }
    if (blankLines && current.length) {
      const previous = current[current.length - 1].trim();
      const shortLead = current.length === 1 && previous.length <= 40
        && !/[。！？!?，,；;]$/.test(previous);
      const keepTogether = (isHeading(previous) && !isHeading(line))
        || (isList(line) && (isList(previous) || shortLead))
        || (isQuote(line) && isQuote(previous));
      if (keepTogether) current.push("");
      else flush();
    }
    blankLines = 0;
    current.push(line);
    if (marker) fence = marker;
  }
  flush();
  return parts.length ? parts : [""];
}

// Jude-style chat segments: paragraph, standalone fenced code, and divider.
// Co-reading keeps its existing splitMarkdownBubbles() presentation.
export function splitJudeChatSegments(value) {
  const source = String(value || "").trim().replace(/\r\n?/g, "\n");
  const segments = [];
  const paragraph = [];
  const code = [];
  let fence = null;
  const flushParagraph = () => {
    const text = paragraph.join("\n").trim();
    if (text) segments.push({ type: "paragraph", text });
    paragraph.length = 0;
  };
  const flushCode = () => {
    const text = code.join("\n").trimEnd();
    if (text) segments.push({ type: "code", text });
    code.length = 0;
  };

  for (const rawLine of source.split("\n")) {
    const marker = /^\s{0,3}(`{3,}|~{3,}).*$/.exec(rawLine)?.[1] || null;
    if (fence) {
      code.push(rawLine);
      if (marker && marker[0] === fence[0] && marker.length >= fence.length) {
        fence = null;
        flushCode();
      }
      continue;
    }
    if (marker) {
      flushParagraph();
      fence = marker;
      code.push(rawLine);
    } else if (isMarkdownDivider(rawLine.trim())) {
      flushParagraph();
      segments.push({ type: "divider", text: rawLine.trim() });
    } else if (!rawLine.trim()) {
      flushParagraph();
    } else {
      paragraph.push(rawLine);
    }
  }
  if (fence) flushCode();
  flushParagraph();
  return segments.length ? segments : [{ type: "paragraph", text: source }];
}

export function chatMessageSegments(value, style = "paragraph") {
  const text = String(value ?? "");
  return style === "paragraph"
    ? splitJudeChatSegments(text)
    : [{ type: "paragraph", text }];
}

function parseListMarker(line) {
  const match = /^(\s*)([-+*]|\d+[.)])\s+(.+)$/.exec(line);
  return match && {
    indent: match[1].replace(/\t/g, "    ").length,
    ordered: /^\d/.test(match[2]),
    start: parseInt(match[2], 10) || 1,
    text: match[3],
  };
}

function parseListTree(lines, from) {
  const root = parseListMarker(lines[from]);
  const block = { type: "list", ordered: root.ordered, start: root.start, items: [] };
  let index = from;
  while (index < lines.length) {
    const marker = parseListMarker(lines[index]);
    if (!marker) {
      if (!lines[index].trim() && parseListMarker(lines[index + 1])?.indent >= root.indent) {
        index++;
        continue;
      }
      if (block.items.length && /^\s+\S/.test(lines[index])
          && lines[index].match(/^\s*/)[0].length > root.indent) {
        block.items.at(-1).text += "\n" + lines[index].trim();
        index++;
        continue;
      }
      break;
    }
    if (marker.indent < root.indent) break;
    if (marker.indent > root.indent) {
      if (!block.items.length) break;
      const child = parseListTree(lines, index);
      block.items.at(-1).children.push(child.block);
      index = child.next;
      continue;
    }
    if (marker.ordered !== root.ordered) break;
    const task = /^\[([ xX])\]\s+(.+)$/.exec(marker.text);
    block.items.push({
      text: task ? task[2] : marker.text,
      checked: task ? task[1].toLowerCase() === "x" : null,
      children: [],
    });
    index++;
  }
  return { block, next: index };
}

export function parseMarkdownBlocks(value) {
  const lines = String(value || "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }
    if (isMarkdownDivider(line)) {
      blocks.push({ type: "divider" });
      index += 1;
      continue;
    }

    const fence = /^\s{0,3}(`{3,}|~{3,})\s*([\w+-]*)\s*$/.exec(line);
    if (fence) {
      const code = [];
      const closingFence = new RegExp("^\\s{0,3}" + fence[1][0] + "{" + fence[1].length + ",}\\s*$");
      index += 1;
      while (index < lines.length && !closingFence.test(lines[index])) code.push(lines[index++]);
      if (index < lines.length) index += 1;
      blocks.push({ type: "code", language: fence[2], text: code.join("\n") });
      continue;
    }

    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    if (heading) {
      blocks.push({ type: "heading", level: heading[1].length, text: heading[2].trim() });
      index += 1;
      continue;
    }

    if (line.includes("|") && tableDivider(lines[index + 1] || "")) {
      const header = tableCells(line);
      const align = tableCells(lines[index + 1]).map(cell =>
        cell.startsWith(":") && cell.endsWith(":") ? "center" : cell.endsWith(":") ? "right" : "left"
      );
      const rows = [];
      index += 2;
      while (index < lines.length && lines[index].trim() && lines[index].includes("|")) {
        rows.push(tableCells(lines[index++]));
      }
      blocks.push({ type: "table", header, align, rows });
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const quote = [];
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        quote.push(lines[index++].replace(/^\s*>\s?/, ""));
      }
      blocks.push({ type: "quote", text: quote.join("\n") });
      continue;
    }

    if (parseListMarker(line)) {
      const result = parseListTree(lines, index);
      blocks.push(result.block);
      index = result.next;
      continue;
    }

    const paragraph = [line];
    index += 1;
    while (index < lines.length && lines[index].trim() && !startsBlock(lines, index)) {
      paragraph.push(lines[index++]);
    }
    blocks.push({ type: "paragraph", text: paragraph.join("\n") });
  }
  return blocks;
}

export function safeMarkdownHref(value) {
  const href = String(value || "").trim();
  return /^(?:https?:\/\/|mailto:|\/|#|\.\.?\/)/i.test(href) ? href : "";
}

function appendText(parent, value) {
  const parts = String(value).split("\n");
  parts.forEach((part, index) => {
    if (index) parent.append(document.createElement("br"));
    if (part) parent.append(document.createTextNode(part));
  });
}

function appendInline(parent, value) {
  const text = String(value || "");
  const marks = [["**", "strong"], ["__", "strong"], ["~~", "del"], ["*", "em"], ["_", "em"]];
  let index = 0, plain = "";
  const flush = () => { if (plain) appendText(parent, plain); plain = ""; };
  while (index < text.length) {
    if (text[index] === "\\" && index + 1 < text.length &&
        /[\\`*_{}\[\]()#+.\-!~>|]/.test(text[index + 1])) {
      plain += text[index + 1]; index += 2; continue;
    }
    if (text[index] === "`") {
      const end = text.indexOf("`", index + 1);
      if (end > index + 1) {
        flush();
        const code = document.createElement("code");
        code.textContent = text.slice(index + 1, end);
        parent.append(code); index = end + 1; continue;
      }
    }
    if (text[index] === "[") {
      const endLabel = text.indexOf("](", index + 1);
      const endLink = endLabel < 0 ? -1 : text.indexOf(")", endLabel + 2);
      if (endLabel > index + 1 && endLink > endLabel + 2) {
        const href = safeMarkdownHref(text.slice(endLabel + 2, endLink));
        if (href) {
          flush();
          const link = document.createElement("a");
          link.href = href; link.target = "_blank"; link.rel = "noopener noreferrer";
          appendInline(link, text.slice(index + 1, endLabel));
          parent.append(link);
        } else plain += text.slice(index, endLink + 1);
        index = endLink + 1; continue;
      }
    }
    const url = /^https?:\/\/[^\s<>]+/i.exec(text.slice(index));
    if (url && (index === 0 || /[\s(]/.test(text[index - 1]))) {
      const href = url[0].replace(/[.,!?。，！？;；:：]+$/, "");
      if (href) {
        flush();
        const link = document.createElement("a");
        link.href = href; link.target = "_blank"; link.rel = "noopener noreferrer";
        link.textContent = href; parent.append(link);
        index += href.length; continue;
      }
    }
    let marked = false;
    for (const [marker, tag] of marks) {
      if (!text.startsWith(marker, index)) continue;
      if (marker === "_" && /\w/.test(text[index - 1] || "")) continue;
      if (/\s/.test(text[index + marker.length] || "")) continue;
      const end = text.indexOf(marker, index + marker.length);
      if (end <= index + marker.length || /\s/.test(text[end - 1])) continue;
      if (marker === "_" && /\w/.test(text[end + 1] || "")) continue;
      flush();
      const node = document.createElement(tag);
      appendInline(node, text.slice(index + marker.length, end));
      parent.append(node); index = end + marker.length;
      marked = true; break;
    }
    if (marked) continue;
    plain += text[index++];
  }
  flush();
}

export async function copyCode(text, button) {
  try {
    if (navigator.clipboard?.writeText && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const fallback = document.createElement("textarea");
      fallback.value = text;
      fallback.setAttribute("readonly", "");
      fallback.style.position = "fixed";
      fallback.style.opacity = "0";
      document.body.append(fallback);
      fallback.select();
      const copied = document.execCommand("copy");
      fallback.remove();
      if (!copied) throw new Error("copy unavailable");
    }
    button.textContent = "已复制";
    setTimeout(() => { button.textContent = "复制"; }, 1400);
  } catch {
    button.textContent = "复制失败";
    setTimeout(() => { button.textContent = "复制"; }, 1600);
  }
}

function renderTable(block) {
  const wrapper = document.createElement("div");
  wrapper.className = "markdown-table-wrap";
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  block.header.forEach((value, index) => {
    const cell = document.createElement("th");
    cell.style.textAlign = block.align[index] || "left";
    appendInline(cell, value);
    headRow.append(cell);
  });
  head.append(headRow);
  const body = document.createElement("tbody");
  block.rows.forEach(row => {
    const tableRow = document.createElement("tr");
    block.header.forEach((_, index) => {
      const cell = document.createElement("td");
      cell.style.textAlign = block.align[index] || "left";
      appendInline(cell, row[index] || "");
      tableRow.append(cell);
    });
    body.append(tableRow);
  });
  table.append(head, body);
  wrapper.append(table);
  return wrapper;
}

function renderList(block) {
  const list = document.createElement(block.ordered ? "ol" : "ul");
  if (block.ordered && block.start !== 1) list.start = block.start;
  for (const item of block.items) {
    const li = document.createElement("li");
    if (typeof item === "string") appendInline(li, item);
    else {
      if (item.checked !== null) {
        li.classList.add("markdown-task-item");
        const check = document.createElement("input");
        check.type = "checkbox"; check.checked = item.checked; check.disabled = true;
        check.setAttribute("aria-label", item.checked ? "已完成" : "未完成");
        li.append(check);
      }
      const label = document.createElement("span");
      appendInline(label, item.text);
      li.append(label);
      for (const child of item.children || []) li.append(renderList(child));
    }
    list.append(li);
  }
  return list;
}

function renderHighlightedCode(target, text, language) {
  const lang = String(language || "").toLowerCase();
  const patterns = {
    js: /\/\/[^\n]*|\/\*[\s\S]*?\*\/|`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:const|let|var|function|return|async|await|if|else|for|while|class|new|import|export|from|try|catch|throw|true|false|null|undefined)\b|\b\d+(?:\.\d+)?\b/g,
    python: /#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:def|return|async|await|if|elif|else|for|in|while|class|import|from|as|with|try|except|raise|True|False|None|print)\b|\b\d+(?:\.\d+)?\b/g,
    json: /"(?:\\.|[^"\\])*"|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?\b/g,
  };
  const key = ["js", "javascript", "jsx", "ts", "typescript"].includes(lang)
    ? "js" : ["py", "python"].includes(lang) ? "python" : lang;
  const matcher = patterns[key];
  if (!matcher) { target.textContent = text; return; }
  let cursor = 0;
  for (const token of text.matchAll(matcher)) {
    if (token.index > cursor) target.append(document.createTextNode(text.slice(cursor, token.index)));
    let type = "keyword";
    if (/^(?:\/\/|\/\*|#)/.test(token[0])) type = "comment";
    else if (/^["'`]/.test(token[0])) type = "string";
    else if (/^-?\d/.test(token[0])) type = "number";
    const span = document.createElement("span");
    span.className = "code-token-" + type;
    span.textContent = token[0]; target.append(span);
    cursor = token.index + token[0].length;
  }
  if (cursor < text.length) target.append(document.createTextNode(text.slice(cursor)));
}

export function renderMarkdown(target, value) {
  const fragment = document.createDocumentFragment();
  for (const block of parseMarkdownBlocks(value)) {
    if (block.type === "heading") {
      const heading = document.createElement(`h${block.level}`);
      appendInline(heading, block.text);
      fragment.append(heading);
    } else if (block.type === "divider") {
      fragment.append(document.createElement("hr"));
    } else if (block.type === "list") {
      fragment.append(renderList(block));
    } else if (block.type === "quote") {
      const quote = document.createElement("blockquote");
      appendInline(quote, block.text);
      fragment.append(quote);
    } else if (block.type === "table") {
      fragment.append(renderTable(block));
    } else if (block.type === "code") {
      const wrapper = document.createElement("div");
      wrapper.className = "markdown-code-block";
      const toolbar = document.createElement("div");
      toolbar.className = "markdown-code-toolbar";
      const language = document.createElement("span");
      language.textContent = block.language || "代码";
      const copy = document.createElement("button");
      copy.type = "button";
      copy.textContent = "复制";
      copy.addEventListener("click", () => copyCode(block.text, copy));
      toolbar.append(language, copy);
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      renderHighlightedCode(code, block.text, block.language);
      if (block.language) code.dataset.language = block.language;
      pre.append(code);
      wrapper.append(toolbar, pre);
      fragment.append(wrapper);
    } else {
      const paragraph = document.createElement("p");
      appendInline(paragraph, block.text);
      fragment.append(paragraph);
    }
  }
  target.classList.add("markdown-body");
  target.replaceChildren(fragment);
  return target;
}
