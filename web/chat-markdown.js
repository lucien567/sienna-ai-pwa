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

export function renderChatMarkdown(target, value) {
  // All markup comes from Markdown-it with HTML disabled and the fixed renderers above.
  target.classList.add("markdown-body", "chat-markdown");
  target.innerHTML = chatMarkdownHtml(value);
  for (const button of target.querySelectorAll(".markdown-code-toolbar button")) {
    const code = button.closest(".markdown-code-block").querySelector("code");
    button.addEventListener("click", () => copyCode(code.textContent, button));
  }
}
