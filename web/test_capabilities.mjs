import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/34-capabilities.js", import.meta.url), "utf8");
const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");

function element(tag = "div") {
  return {
    tag, children: [], dataset: {}, attributes: {}, value: "", textContent: "", open: false,
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    setAttribute(key, value) { this.attributes[key] = value; },
    addEventListener(event, handler) { this["on" + event] = handler; },
    classList: { add() {} },
    querySelector(selector) { return find(this, node => selector.startsWith(".") && node.className?.split(" ").includes(selector.slice(1))); },
    scrollIntoView() {},
  };
}
function find(node, predicate) {
  if (predicate(node)) return node;
  for (const child of node.children) {
    const result = find(child, predicate);
    if (result) return result;
  }
  return null;
}
test("capability center uses the registered settings page and three tabs", () => {
  assert.match(html, /data-settings-target="capabilities"/);
  for (const tab of ["capabilities", "tools", "skills"]) {
    assert.match(html, new RegExp(`data-capability-tab="${tab}"`));
  }
});

test("show channel limitations and load or edit a skill only on demand", async () => {
  const tabs = ["capabilities", "tools", "skills"].map(tab => {
    const button = element("button");
    button.dataset.capabilityTab = tab;
    return button;
  });
  const center = element();
  center.querySelectorAll = () => tabs;
  const list = element();
  const search = element("input");
  const status = element();
  const calls = [];
  const cap = {
    id: "memory_lookup", name: "记忆查阅", description: "按需查询", kind: "extension",
    status: "conditional", channels: ["codex"], skill: "memory_lookup", tools: ["home_execute_capability"],
  };
  const data = {
    capabilities: [
      cap,
      { id: "web_search", name: "联网搜索", description: "按需搜索", kind: "extension", status: "conditional",
        channels: ["codex", "openai_compatible", "anthropic_compatible"],
        channel_states: { codex: "conditional", openai_compatible: "unavailable", anthropic_compatible: "unavailable" },
        native_channel_states: { codex: "available", claude_code_cli: "unverified" }, tools: ["home_execute_capability", "home_read_skill"] },
      { id: "web_fetch", name: "网页读取", description: "读取公开网页", kind: "extension", status: "conditional",
        channels: ["codex", "openai_compatible", "anthropic_compatible"],
        channel_states: { codex: "conditional", openai_compatible: "unavailable", anthropic_compatible: "unavailable" },
        tools: ["home_execute_capability", "home_read_skill"] },
    ],
    channels: { codex: "ready", claude_code_cli: "ready" },
    tools: [{ name: "home_execute_capability", scope: "chat", description: "执行", channels: ["codex"], inputSchema: { type: "object" } }],
    skills: [{ id: cap.id, name: cap.name, description: cap.description, editable_note: true }],
  };
  const nodes = { "#capabilityCenter": center, "#capabilityList": list,
    "#capabilitySearch": search, "#capabilityStatus": status, "#capabilityRefresh": element("button"), "#capabilityInputEntry": element("button"), "#capabilityInputPage": element() };
  const context = vm.createContext({
    API: "/relay", providerId: "claude_code_cli", auth: () => ({}),
    showSettingsCategory(category) { assert.equal(category, "capability-input"); context.renderCapabilityInput(); },
    document: { createElement: element, querySelector: key => nodes[key] },
    fetch: async (path, options) => {
      calls.push({ path, options });
      const payload = path.endsWith("/capabilities") ? data : {
        id: cap.id, guide: "内置规范", loading: "按需读取", editable_note: true, user_note: "原说明",
      };
      return { ok: true, json: async () => payload };
    },
  });
  vm.runInContext(source, context);
  await context.loadCapabilityCenter();
  assert.ok(find(list, item => item.textContent === "当前通道不支持"));
  assert.ok(find(list, item => item.textContent === "联网搜索"));
  assert.ok(find(list, item => item.textContent === "网页读取"));
  assert.ok(find(list, item => item.textContent === "Claude CLI · 未确认支持"));
  assert.equal(calls.length, 1);
  tabs[1].onclick();
  assert.equal(nodes["#capabilityInputEntry"].hidden, true);
  assert.ok(find(list, item => item.tag === "pre" && item.textContent.includes("object")));
  tabs[2].onclick();
  assert.equal(nodes["#capabilityInputEntry"].hidden, true);
  assert.equal(calls.length, 1);
  assert.equal(list.children[0].open, false);
  const disclosure = find(list, node => !!node.ontoggle);
  disclosure.open = true;
  disclosure.ontoggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 2);
  assert.ok(find(list, item => item.textContent === "内置规范"));
  const note = find(list, item => item.tag === "textarea");
  note.value = "新补充说明";
  await find(list, item => item.textContent === "保存补充说明").onclick();
  assert.equal(calls[2].options.method, "PUT");
  assert.deepEqual(JSON.parse(calls[2].options.body), { note: "新补充说明" });
  search.value = "记忆";
  search.oninput();
  assert.ok(list.children[0].ontoggle, "search directly shows matching skill");
  center.children = [list, nodes["#capabilityInputEntry"], nodes["#capabilityInputPage"]];
  center.parentElement = { scrollTop: 120 };
  for (const channel of ["claude_code_cli", "codex", "openai_compatible", "anthropic_compatible"]) {
    context.providerId = channel;
    nodes["#capabilityInputEntry"].onclick();
    const page = nodes["#capabilityInputPage"];
    assert.equal(find(page, node => node.textContent === "返回能力中心"), null);
    assert.equal(!!find(page, node => node.textContent === "显式缓存断点"), channel === "anthropic_compatible");
    assert.equal(calls.length, 3, "read-only structure makes no requests");

  }
});
