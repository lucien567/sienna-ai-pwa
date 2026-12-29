import assert from "node:assert/strict";
import test from "node:test";
import { chatMarkdownHtml, chatMessageSegments } from "./chat-markdown.js";

test("chat decorations allow only predefined styles and preserve nested Markdown", () => {
  const result = chatMarkdownHtml(
    ":center[**标题**]\n\n:mark[亮色] :underline[下划线] :color(blue)[蓝色] :size(large)[大字]\n\n:right[落款]",
  );
  assert.match(result, /<p class="chat-md-center"><strong>标题<\/strong><\/p>/);
  assert.match(result, /<mark>亮色<\/mark>/);
  assert.match(result, /<u>下划线<\/u>/);
  assert.match(result, /<span class="chat-md-color-blue">蓝色<\/span>/);
  assert.match(result, /<span class="chat-md-size-large">大字<\/span>/);
  assert.match(result, /<p class="chat-md-right">落款<\/p>/);
});

test("HTML, unsafe links, external images, and incomplete directives stay inert", () => {
  const result = chatMarkdownHtml(
    '<script>alert(1)</script> [链接](javascript:alert%281%29) ![替代](https://example.com/a.svg) ' +
    ':color(fuchsia)[不支持] :mark[未写完',
  );
  assert.doesNotMatch(result, /<script|<img|href="javascript|class="chat-md-color-fuchsia"|<mark>/i);
  assert.match(result, /&lt;script&gt;.*替代.*:color\(fuchsia\)\[不支持\].*:mark\[未写完/);
  assert.match(chatMarkdownHtml("`:mark[原样]`"), /<code>:mark\[原样\]<\/code>/);
});

test("fenced code has a copy toolbar and uses Highlight.js only on known languages", () => {
  const highlighted = chatMarkdownHtml('```js\nconst sample = "<script>";\n```');
  assert.match(highlighted, /markdown-code-toolbar/);
  assert.match(highlighted, /hljs-keyword/);
  assert.match(highlighted, /&lt;script&gt;/);
  assert.doesNotMatch(highlighted, /<script>/);
  const plain = chatMarkdownHtml('```unknown\n<svg>\n```');
  assert.match(plain, /&lt;svg&gt;/);
  assert.doesNotMatch(plain, /hljs-/);
});

test("lists, tables, line breaks and ordinary links keep their chat presentation", () => {
  assert.match(chatMarkdownHtml("- [x] 好了"), /<input[^>]*checked[^>]*disabled/);
  assert.match(chatMarkdownHtml("| A |\n| --- |\n| B |"), /class="markdown-table-wrap"><table>/);
  assert.match(chatMarkdownHtml("甲\n乙 [链接](https://example.com)"), /甲<br>\n乙 <a[^>]*rel="noopener noreferrer"/);
});

test("common kaomoji and emoji keep their visible characters without disabling Markdown", () => {
  const result = chatMarkdownHtml(String.raw`你好(*^_^*) ¯\_(ツ)_/¯ \(^o^)/ (｡•́︿•̀｡) 👩🏽‍💻

>_<

> 引用 *斜体*`);
  assert.match(result, /你好\(\*\^_\^\*\) ¯\\_\(ツ\)_\/¯ \\\(\^o\^\)\/ \(｡•́︿•̀｡\) 👩🏽‍💻/);
  assert.match(result, /<p>&gt;_&lt;<\/p>/);
  assert.match(result, /<blockquote>\n<p>引用 <em>斜体<\/em><\/p>/);
  assert.match(chatMarkdownHtml("(*真的强调*)"), /<em>真的强调<\/em>/);
});


test("bubble boundaries preserve Markdown blocks and whole-message mode", () => {
  const rich = "标题\n---\n\n| A |\n| --- |\n| B |\n\n> 引用\n>\n> 同一引用\n\n```js\n甲\n\n乙";
  const source = "第一句。\n\n第二句。\n\n\n" + rich;
  assert.deepEqual(chatMessageSegments(source).map(part => part.text), ["第一句。", "第二句。", rich]);
  for (const style of ["whole", "plain"]) {
    assert.deepEqual(chatMessageSegments(source, style), [{ type: "paragraph", text: source }]);
  }
  const reference = "[链接][ref]\n\n说明\n\n[ref]: https://example.com";
  assert.equal(chatMessageSegments(reference)[0].text, reference);
  assert.deepEqual(chatMessageSegments("```js\n甲\n```"), [{ type: "code", text: "```js\n甲\n```" }]);
});

test("angle-bracket kaomoji survive chat rendering and bubble splitting", () => {
  for (const [face, escaped] of [
    ["> ⤙ < ྀི", "&gt; ⤙ &lt; ྀི"],
    [">　•́　<　ྀི", "&gt;　•́　&lt;　ྀི"],
    ["> ︿ <", "&gt; ︿ &lt;"],
    [">*_*<", "&gt;*_*&lt;"],
  ]) {
    assert.equal(chatMarkdownHtml(face), `<p>${escaped}</p>\n`);
    assert.deepEqual(chatMessageSegments(`${face}\n\n> 引用 < 符号`).map(part => part.text), [
      `${face}\n\n> 引用 < 符号`,
    ]);
  }
  assert.match(chatMarkdownHtml("> 引用 < 符号"), /<blockquote>/);
});

test("inline kaomoji with spaces and combining marks coexist with standard Markdown", () => {
  for (const face of [
    String.raw`¯\_( ツ )_/¯`,
    String.raw`\( •́‿•̀ )/`,
    "（*｡•́ ︿ •̀｡*）",
  ]) {
    assert.equal(
      chatMarkdownHtml(`**你好** ${face} [链接](https://example.com)`),
      `<p><strong>你好</strong> ${face} <a href="https://example.com" target="_blank" rel="noopener noreferrer">链接</a></p>\n`,
    );
  }
  assert.equal(chatMarkdownHtml("(*真的 强调*)"), "<p>(<em>真的 强调</em>)</p>\n");
});

test("completed works preserve expression order while ordinary HTML stays inert", async () => {
  const {visualSegments, suppressStreamingWorks} = await import("./chat-markdown.js");
  const fence = String.fromCharCode(96).repeat(3);
  const source = "before\n\n" + fence + "svg\n<svg/>\n" + fence + "\n\nafter\n\n" + fence + "html-work\n<button>Play</button>\n" + fence;
  assert.deepEqual(visualSegments(source).map(item => item.type), ["paragraph","visual-work","paragraph","visual-work"]);
  assert.doesNotMatch(suppressStreamingWorks(source), /<svg/);
  assert.match(chatMarkdownHtml("<button>Play</button>"), /&lt;button/);
});

test("interactive works get an opaque sandbox and network-denying CSP", async () => {
  const {renderVisualWork, createVisualWorkFrame} = await import("./chat-markdown.js");
  const saved = globalThis.document;
  const attributes = {};
  const iframe = {setAttribute:(key,value)=>attributes[key]=value, addEventListener(){}};
  globalThis.document = {createElement(tag){assert.equal(tag,"iframe"); return iframe;}};
  try {
    renderVisualWork({append(node){assert.equal(node,iframe);}}, {kind:"html-work",source:"<button>Play</button>"});
    assert.equal(attributes.sandbox,"allow-scripts");
    const response = await fetch(iframe.src);
    const html = await response.text();
    assert.match(html, /default-src 'none'/);
    assert.match(html, /connect-src 'none'/);
    assert.match(html, /form-action 'none'/);
    assert.match(html, /<button>Play<\/button>/);
    URL.revokeObjectURL(iframe.src);
    const stored=createVisualWorkFrame({kind:"html-work",source:'<img src="/relay/uploads/abc.png">',resources:{"/relay/uploads/abc.png":"data:image/png;base64,AAAA"}});
    const storedHtml=await (await fetch(stored.src)).text();
    assert.match(storedHtml, /src="data:image\/png;base64,AAAA"/);
    assert.match(storedHtml, /connect-src 'none'/);
    assert.equal(attributes.sandbox,"allow-scripts");
    URL.revokeObjectURL(stored.src);
    const snapshot=createVisualWorkFrame({kind:"html-work",source:'<button>Original</button>'},{thumbnailToken:"test-token"});
    const snapshotHtml=await (await fetch(snapshot.src)).text();
    assert.match(snapshotHtml, /homeVisualThumbnail/);
    assert.match(snapshotHtml, /test-token/);
    assert.match(snapshotHtml, /connect-src 'none'/);
    assert.equal(attributes.sandbox,"allow-scripts");
    assert.ok(snapshotHtml.indexOf("installThumbnailCapture") < snapshotHtml.indexOf("<button>Original"));
    URL.revokeObjectURL(snapshot.src);
  } finally {
    globalThis.document = saved;
  }
});

test("collection pictures are separate ordered bubbles and code is inert", async () => {
  const {visualSegments,suppressStreamingWorks}=await import("./chat-markdown.js");
  const marker="[[collection:42]]";
  assert.deepEqual(visualSegments("前文\n"+marker+"\n后文").map(x=>x.type),["paragraph","collection-work","paragraph"]);
  assert.equal(visualSegments(marker)[0].id,"42");
  assert.ok(!visualSegments("```text\n"+marker+"\n```").some(x=>x.type==="collection-work"));
  assert.doesNotMatch(suppressStreamingWorks(marker),/collection:42/);
});
