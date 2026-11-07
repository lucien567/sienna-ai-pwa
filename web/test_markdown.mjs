import assert from "node:assert/strict";
import test from "node:test";
import { parseMarkdownBlocks, safeMarkdownHref, splitMarkdownBubbles } from "./markdown.js";

test("markdown blocks cover chat formatting without interpreting raw HTML", () => {
  const blocks = parseMarkdownBlocks(`# 标题

**粗体**和[链接](https://example.com)

- 一
- 二

> 引用

| 名称 | 状态 |
| :--- | ---: |
| 小家 | 正常 |

\`\`\`js
const value = "<script>";

console.log(value);
\`\`\``);

  assert.deepEqual(blocks.map(block => block.type), ["heading", "paragraph", "list", "quote", "table", "code"]);
  assert.deepEqual(blocks[2].items, ["一", "二"]);
  assert.deepEqual(blocks[4].align, ["left", "right"]);
  assert.equal(blocks[5].language, "js");
  assert.match(blocks[5].text, /<script>/);
});

test("markdown links allow normal navigation and reject script URLs", () => {
  assert.equal(safeMarkdownHref("https://example.com/path"), "https://example.com/path");
  assert.equal(safeMarkdownHref("/relay/app"), "/relay/app");
  assert.equal(safeMarkdownHref("javascript:alert(1)"), "");
  assert.equal(safeMarkdownHref("data:text/html,bad"), "");
});

test("bubble splitting requires an explicit extra blank line and keeps fenced code intact", () => {
  assert.deepEqual(splitMarkdownBubbles("一句话。\n\n同一气泡里换段。\n\n\n下一句。"), [
    "一句话。\n\n同一气泡里换段。", "下一句。",
  ]);
  assert.deepEqual(splitMarkdownBubbles("第一段\n\n```js\na();\n\nb();\n```\n\n第二段"), [
    "第一段\n\n```js\na();\n\nb();\n```\n\n第二段",
  ]);
});
