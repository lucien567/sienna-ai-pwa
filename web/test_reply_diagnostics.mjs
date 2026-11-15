import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
const refresh = source.slice(source.indexOf("async function refreshReplyDiagnostics()"), source.indexOf('document.querySelector("#refreshReplyDiagnostics")'));

function element(tag = "div") {
  return {
    tag, children: [], textContent: "", className: "",
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; this.textContent = ""; },
  };
}

async function render(items) {
  const target = element();
  const context = vm.createContext({
    API: "/relay",
    document: { querySelector: () => target, createElement: element },
    fetch: async () => ({ ok: true, json: async () => ({ items }) }),
    usageProviderLabel: value => value, usageTime: () => "时间",
    usageSeconds: String, usagePercent: String, usageNumber: String,
    usageField: (name, value) => ({ name, value }),
  });
  vm.runInContext(refresh, context);
  await context.refreshReplyDiagnostics();
  return target;
}

test("only three recent diagnostics are visible until older records are expanded", async () => {
  const target = await render(Array.from({ length: 5 }, (_, i) => ({ provider_id: `模型${i}` })));
  assert.equal(target.children.length, 4);
  assert.deepEqual(target.children.slice(0, 3).map(card => card.children[0].children[0].textContent), ["! 模型0", "! 模型1", "! 模型2"]);
  const drawer = target.children[3];
  assert.equal(drawer.tag, "details");
  assert.equal(drawer.children[0].textContent, "更多回复记录（2）");
  assert.equal(drawer.children[1].children.length, 2);
  assert.equal(drawer.children[1].children[0].children[2].children[0].textContent, "技术详情");
});

test("short and empty histories do not show an empty drawer", async () => {
  const short = await render([{ provider_id: "模型" }]);
  assert.equal(short.children.length, 1);
  assert.equal(short.children[0].tag, "article");
  const empty = await render([]);
  assert.equal(empty.children.length, 0);
  assert.match(empty.textContent, /还没有可用/);
});
