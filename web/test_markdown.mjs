import assert from "node:assert/strict";
import test from "node:test";
import { parseMarkdownBlocks, safeMarkdownHref, splitMarkdownBubbles, splitJudeChatSegments, chatMessageSegments } from "./markdown.js";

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
  assert.deepEqual(blocks[2].items.map(item => item.text), ["一", "二"]);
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

test("a single blank line splits chat bubbles while a regular newline stays", () => {
  assert.deepEqual(splitMarkdownBubbles("第一句。\n\n第二句。\n\n第三句。"), ["第一句。", "第二句。", "第三句。"]);
  assert.deepEqual(splitMarkdownBubbles("第一行\n第二行"), ["第一行\n第二行"]);
  assert.deepEqual(splitMarkdownBubbles("第一句。\n\n"), ["第一句。"]);
});

test("headings, lists, and quotations preserve their structure", () => {
  assert.deepEqual(splitMarkdownBubbles("# 优化重点\n\n- 发送反馈\n- 滚动跟随\n\n最后总结。"), [
    "# 优化重点\n\n- 发送反馈\n- 滚动跟随", "最后总结。",
  ]);
  assert.deepEqual(splitMarkdownBubbles("优化重点\n\n- 发送反馈\n- 流式渲染\n\n这些一起看。"), [
    "优化重点\n\n- 发送反馈\n- 流式渲染", "这些一起看。",
  ]);
  assert.deepEqual(splitMarkdownBubbles("- 第一项\n\n- 第二项\n\n结束。"), [
    "- 第一项\n\n- 第二项", "结束。",
  ]);
  assert.deepEqual(splitMarkdownBubbles("> 引用一\n\n> 引用二\n\n解释。"), [
    "> 引用一\n\n> 引用二", "解释。",
  ]);
});

test("code fences and markdown tables remain intact", () => {
  assert.deepEqual(splitMarkdownBubbles("前言\n\n```js\nconst a = 1;\n\nconst b = 2;\n```\n\n结尾"), [
    "前言", "```js\nconst a = 1;\n\nconst b = 2;\n```", "结尾",
  ]);
  assert.deepEqual(splitMarkdownBubbles("接口示例\n\n| 状态 | 说明 |\n| --- | --- |\n| idle | 等待 |\n\n结尾"), [
    "接口示例", "| 状态 | 说明 |\n| --- | --- |\n| idle | 等待 |", "结尾",
  ]);
});

test("dividers are independent markdown segments", () => {
  assert.deepEqual(splitMarkdownBubbles("第一段\n---\n第二段"), ["第一段", "---", "第二段"]);
  assert.deepEqual(parseMarkdownBlocks("---").map(block => block.type), ["divider"]);
});

test("Jude chat segmentation separates blank-line paragraphs without title/list merging", () => {
  assert.deepEqual(splitJudeChatSegments("# 标题\n\n- 第一项\n- 第二项\n\n最后。"), [
    { type: "paragraph", text: "# 标题" },
    { type: "paragraph", text: "- 第一项\n- 第二项" },
    { type: "paragraph", text: "最后。" },
  ]);
  assert.deepEqual(splitJudeChatSegments("第一行\n第二行"), [
    { type: "paragraph", text: "第一行\n第二行" },
  ]);
});

test("Jude chat segments preserve fenced code, standalone dividers and unfinished fences", () => {
  assert.deepEqual(splitJudeChatSegments("前言\n```js\nconst a = 1;\n\nconst b = 2;\n```\n---\n尾声"), [
    { type: "paragraph", text: "前言" },
    { type: "code", text: "```js\nconst a = 1;\n\nconst b = 2;\n```" },
    { type: "divider", text: "---" },
    { type: "paragraph", text: "尾声" },
  ]);
  assert.deepEqual(splitJudeChatSegments("开头\n~~~python\nprint(1)"), [
    { type: "paragraph", text: "开头" },
    { type: "code", text: "~~~python\nprint(1)" },
  ]);
  assert.equal(parseMarkdownBlocks("~~~python\nprint(1)\n~~~")[0].type, "code");
  assert.equal(parseMarkdownBlocks("~~~python\nprint(1)\n~~~")[0].language, "python");
});

test("global chat styles reuse one message and preserve the original text", () => {
  const source = "标题\n\n第二段";
  assert.equal(chatMessageSegments(source, "paragraph").length, 2);
  for (const style of ["whole", "plain"]) {
    assert.deepEqual(chatMessageSegments(source, style), [{ type: "paragraph", text: source }]);
  }
});

test("nested task lists and ordered starts", () => {
  const block = parseMarkdownBlocks("- [x] 已完成\n- [ ] 待办\n  - 子任务\n    1. 第一项\n- 结束")[0];
  assert.equal(block.items[0].checked, true);
  assert.equal(block.items[1].checked, false);
  assert.equal(block.items[1].children[0].items[0].children[0].ordered, true);
  assert.equal(block.items[2].text, "结束");
  assert.equal(parseMarkdownBlocks("4. 四\n5. 五")[0].start, 4);
});
