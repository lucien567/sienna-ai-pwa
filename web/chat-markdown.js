import { visualThumbnailScript } from "./visual-work-thumbnail.js?v=1";
import { MarkdownIt, highlighter, taskLists } from "./vendor/chat-markdown/engine.mjs?v=1";
import { copyCode, safeMarkdownHref } from "./markdown.js?v=5";

const markdown = new MarkdownIt({ html: false, breaks: true, linkify: true }).use(taskLists);
const { escapeHtml } = markdown.utils;
const inlineStyles = new Map([
  ["mark", ["mark", ""]],
  ["underline", ["u", ""]],
  ...["red", "blue", "green", "purple"].map(color => [
    "color(" + color + ")", ["span", "chat-md-color-" + color],
  ]),
  ...["small", "large"].map(size => [
    "size(" + size + ")", ["span", "chat-md-size-" + size],
  ]),
]);
const directive = /:([a-z]+(?:\([a-z]+\))?)\[/y;

markdown.inline.ruler.before("text", "chat_style", (state, silent) => {
  directive.lastIndex = state.pos;
  const match = directive.exec(state.src);
  const style = match && inlineStyles.get(match[1]);
  if (!style) return false;
  const start = directive.lastIndex;
  if (start >= state.posMax) return false;
  const end = state.md.helpers.parseLinkLabel(state, start - 1, false);
  if (end <= start) return false;

  if (!silent) {
    const [tag, className] = style;
    const token = state.push("chat_style_open", tag, 1);
    if (className) token.attrSet("class", className);
    const max = state.posMax;
    state.pos = start;
    state.posMax = end;
    state.md.inline.tokenize(state);
    state.posMax = max;
    state.push("chat_style_close", tag, -1);
  }
  state.pos = end + 1;
  return true;
});

// Protect familiar kaomoji whose arms or surrounding stars are Markdown delimiters.
const kaomoji = /\\(?:_\([\p{Zs}\t]*[^()\s][^()\r\n\u2028\u2029]{0,17}\)_\/|\((?=[^()\r\n\u2028\u2029]*[\^≧≦▽ω‿﹏°•￣\p{M}])[^()\r\n\u2028\u2029]{1,18}\)\/)|\*(?:(?=[^*()（）\s]*[\^´｀≧≦∀▽ω‿﹏°•￣｡])[^*()（）\s]{1,18}|(?=[^*()（）\n]*[\p{S}\p{M}])(?:(?![*()（）])[\p{P}\p{S}\p{M}\p{Lm}\p{Zs}\t]){1,18})\*(?=[)）])/uy;
markdown.inline.ruler.before("escape", "chat_kaomoji", (state, silent) => {
  kaomoji.lastIndex = state.pos;
  const match = kaomoji.exec(state.src);
  if (!match || kaomoji.lastIndex > state.posMax) return false;
  if (match[0][0] === "*" && !/[（(]/.test(state.src[state.pos - 1] || "")) return false;
  if (!silent) state.pending += match[0];
  state.pos = kaomoji.lastIndex;
  return true;
});

// Opposing angle brackets framing symbols can look like a blockquote marker.
const angleKaomoji = /^>[\p{Zs}\t]*(?![<>])[\p{P}\p{S}\p{M}\p{Lm}][\p{P}\p{S}\p{M}\p{Lm}\p{Zs}\t]*<[\p{Zs}\t]*(?:[\p{M}\p{Lm}]+[\p{Zs}\t]*)?$/u;

markdown.block.ruler.before("blockquote", "chat_paragraph", (state, start, end, silent) => {
  if (state.sCount[start] - state.blkIndent >= 4) return false;
  const line = state.src.slice(state.bMarks[start] + state.tShift[start], state.eMarks[start]);
  const match = /^:(center|right)\[(.+)\][ \t]*$/.exec(line);
  if (!match && !angleKaomoji.test(line)) return false;
  if (silent) return true;
  const open = state.push("paragraph_open", "p", 1);
  const inline = state.push("inline", "", 0);
  inline.children = [];
  if (match) {
    open.attrSet("class", "chat-md-" + match[1]);
    inline.content = match[2];
  } else {
    open.map = [start, start + 1];
    const face = new state.Token("text", "", 0);
    face.content = line;
    inline.children.push(face);
  }
  state.push("paragraph_close", "p", -1);
  state.line = start + 1;
  return true;
}, { alt: ["paragraph", "reference", "blockquote", "list"] });

const validateLink = markdown.validateLink;
markdown.validateLink = url => Boolean(safeMarkdownHref(url)) && validateLink(url);
markdown.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  tokens[index].attrSet("target", "_blank");
  tokens[index].attrSet("rel", "noopener noreferrer");
  return renderer.renderToken(tokens, index, options);
};
markdown.renderer.rules.image = (tokens, index) => escapeHtml(tokens[index].content);
markdown.renderer.rules.table_open = () => '<div class="markdown-table-wrap"><table>\n';
markdown.renderer.rules.table_close = () => "</table></div>\n";

function renderCode(text, language = "") {
  const name = language.toLowerCase();
  const code = name && text.length <= 20000 && highlighter.getLanguage(name)
    ? highlighter.highlight(text, { language: name, ignoreIllegals: true }).value
    : escapeHtml(text);
  return '<div class="markdown-code-block"><div class="markdown-code-toolbar"><span>'
    + escapeHtml(language || "代码") + '</span><button type="button">复制</button></div><pre><code>'
    + code + "</code></pre></div>\n";
}

markdown.renderer.rules.fence = (tokens, index) => {
  const { content, info } = tokens[index];
  return renderCode(content, info.trim().split(/\s+/, 1)[0]);
};
markdown.renderer.rules.code_block = (tokens, index) => renderCode(tokens[index].content);

export function chatMessageSegments(value, style = "paragraph") {
  const text = String(value ?? "");
  const whole = [{ type: "paragraph", text }];
  if (style !== "paragraph") return whole;

  const source = text.replace(/\r\n?/g, "\n");
  const lines = source.split("\n");
  const env = {};
  const blocks = markdown.parse(source, env).filter(token => token.level === 0 && token.map);
  // Reference definitions can be shared by blocks anywhere in the reply.
  if (!blocks.length || env.references) return whole;

  const segments = [];
  let start = blocks[0].map[0];
  let previous;
  let end = start;
  const flush = () => {
    const type = start === previous.map[0]
      ? ({ fence: "code", code_block: "code", hr: "divider" }[previous.type] || "paragraph")
      : "paragraph";
    segments.push({ type, text: lines.slice(start, previous.type === "fence" ? previous.map[1] : end).join("\n") });
  };

  // Split between ordinary paragraphs or at an explicit two-blank-line gap.
  // A block's source range keeps loose lists, nested quotes and fences intact.
  for (const block of blocks) {
    const [from, to] = block.map;
    const blankLines = from - end;
    if (previous && (blankLines >= 2 || (blankLines === 1
        && previous.type === "paragraph_open" && block.type === "paragraph_open"))) {
      flush();
      start = from;
    }
    end = to;
    while (end > from && !lines[end - 1].trim()) end--;
    previous = block;
  }
  flush();
  return segments;
}

export function chatMarkdownHtml(value) {
  return markdown.render(String(value ?? ""));
}

export function chatMarkdownText(value) {
  function plainText(token) {
    if (token.children) return token.children.map(plainText).join("");
    if (token.type === "softbreak" || token.type === "hardbreak") return " ";
    return ["text", "code_inline", "fence", "code_block"].includes(token.type) ? token.content : "";
  }
  return markdown.parse(String(value ?? ""), {}).map(plainText).filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
}

export function renderChatMarkdown(target, value) {
  // All markup comes from Markdown-it with HTML disabled and the fixed renderers above.
  target.classList.add("markdown-body", "chat-markdown");
  target.innerHTML = chatMarkdownHtml(value);
  for (const button of target.querySelectorAll(".markdown-code-toolbar button")) {
    const code = button.closest(".markdown-code-block").querySelector("code");
    button.addEventListener("click", () => copyCode(code.textContent, button));
  }
}

// A complete work is rendered only after the reply is stored. The chat parser
// keeps ordinary HTML escaped and the interactive document has an opaque origin.
export function visualSegments(value, style) {
  const text = String(value || "").replace(/\r\n?/g, "\n");
  const lines = text.split("\n");
  const parts = [];
  let last = 0;
  const blocks = markdown.parse(text, {}).filter(token => token.level === 0 && token.map);
  const appendPart = (start, end, part) => {
    if (start > last) parts.push(...chatMessageSegments(lines.slice(last,start).join("\n"), style).filter(item=>item.text.trim()));
    parts.push(part);
    last = end;
  };
  for (const block of blocks) {
    const [start, end] = block.map;
    const kind = block.info?.trim().toLowerCase();
    if (block.type === "fence" && ["svg", "html-work"].includes(kind)) {
      const closing = lines[end - 1]?.trim();
      if (closing !== block.markup) continue;
      appendPart(start, end, {type:"visual-work", kind, source:block.content, text:lines.slice(start,end).join("\n")});
    } else if (block.type === "paragraph_open") {
      for (let line = start; line < end; line++) {
        const match = /^\s*\[\[image:([a-f0-9]{32})\]\]\s*$/.exec(lines[line]);
        if (match) appendPart(line, line + 1, {type:"image-work", id:match[1], text:lines[line]});
        else {
          const collection=/^\s*\[\[collection:([1-9][0-9]{0,18})\]\]\s*$/.exec(lines[line]);
          if(collection)appendPart(line,line+1,{type:"collection-work",id:collection[1],text:lines[line]});
        }
      }
    }
  }
  if (last < lines.length) parts.push(...chatMessageSegments(lines.slice(last).join("\n"), style).filter(item=>item.text.trim()));
  return parts.length ? parts : chatMessageSegments(text, style);
}
export function suppressStreamingWorks(text) {
  return String(text).replace(/\[\[collection:[0-9]+\]\]/g,"收藏图片…").replace(/\[\[image:[a-f0-9]{32}\]\]/gi, "图片生成中…").replace(/^ {0,3}(?:`{3,}|~{3,})(?:svg|html-work)[ \t]*\n[\s\S]*$/im, "作品创作中…");
}

export function createVisualWorkFrame(segment, options = {}) {
  const source = segment.source;
  if (source.length > 200000) throw new Error("作品源码过大");
  const iframe = document.createElement("iframe");
  iframe.title = "互动作品";
  iframe.setAttribute("sandbox", "allow-scripts");
  iframe.referrerPolicy = "no-referrer";
  iframe.setAttribute("allow", "camera 'none'; microphone 'none'; geolocation 'none'; payment 'none'; clipboard-read 'none'; clipboard-write 'none'; fullscreen 'none'");
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'";
  const bootstrap = `<script>
    for (const name of ["RTCPeerConnection","webkitRTCPeerConnection","RTCDataChannel","WebTransport"]) {
      try { Object.defineProperty(window,name,{value:undefined,writable:false,configurable:false}); } catch {}
    }
    addEventListener("DOMContentLoaded", () => {
      let lastHeight = 0;
      let pending = false;
      const report = () => {
        if (pending) return;
        pending = true;
        requestAnimationFrame(() => {
          pending = false;
          const body = document.body;
          const top = Math.max(0, body.getBoundingClientRect().top + window.scrollY);
          const height = Math.ceil(top + Math.max(1, body.scrollHeight, body.offsetHeight));
          if (height === lastHeight) return;
          lastHeight = height;
          parent.postMessage({homeVisualHeight:height}, "*");
        });
      };
      new ResizeObserver(report).observe(document.body);
      new MutationObserver(report).observe(document.body, {subtree:true, childList:true, attributes:true, characterData:true});
      addEventListener("resize", report);
      addEventListener("load", report, true);
      report();
    });
  <\/script>`;
  const resolvedSource = Object.entries(segment.resources || {}).reduce((code,[url,data]) => code.split(url).join(data),source);
  const content = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="' + policy + '"><style>html,body{margin:0;max-width:100%;overflow-wrap:anywhere}body{display:flow-root}*{box-sizing:border-box}body>*,img,svg,canvas,video{max-width:100%}</style>' + bootstrap + (options.thumbnailToken ? '<script>' + visualThumbnailScript(options.thumbnailToken) + '<\/script>' : '') + resolvedSource;
  const url = URL.createObjectURL(new Blob([content], {type:"text/html"}));
  iframe.addEventListener("load", () => URL.revokeObjectURL(url), {once:true});
  iframe.src = url;
  return iframe;
}

export function renderVisualWork(target, segment) {
  const source = segment.source;
  if (source.length > 200000) throw new Error("作品源码过大");
  if (segment.kind === "svg") {
    const documentSVG = new DOMParser().parseFromString(source, "image/svg+xml");
    if (documentSVG.querySelector("parsererror") || documentSVG.documentElement.localName !== "svg" ||
        /<!DOCTYPE|<!ENTITY/i.test(source)) throw new Error("SVG 格式无效");
    const forbidden = new Set(["script","foreignobject","iframe","object","embed","image","a","audio","video","style"]);
    for (const node of documentSVG.querySelectorAll("*")) {
      if (node.namespaceURI !== "http://www.w3.org/2000/svg" || forbidden.has(node.localName.toLowerCase())) throw new Error("SVG 包含不允许的元素");
      for (const attr of node.attributes) {
        const key = attr.localName.toLowerCase(), value = attr.value;
        if (key.startsWith("on") || (key === "href" && !value.startsWith("#")) ||
            /@import|url\s*\(\s*(?!#)/i.test(value)) throw new Error("SVG 包含外部资源或事件");
      }
    }
    const image = document.createElement("img");
    image.alt = documentSVG.querySelector("title")?.textContent || "SVG 作品";
    image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(documentSVG));
    target.append(image);
  } else {
    target.append(createVisualWorkFrame(segment));
  }
}

if (typeof window !== "undefined") window.addEventListener("message", event => {
  if (event.origin !== "null" || !Number.isFinite(event.data?.homeVisualHeight) || event.data.homeVisualHeight < 0) return;
  for (const frame of document.querySelectorAll(".chat-visual-work iframe")) {
    if (frame.contentWindow === event.source) {
      frame.style.height = Math.max(1, Math.ceil(event.data.homeVisualHeight)) + "px";
      break;
    }
  }
});
