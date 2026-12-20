import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./src/30-settings.js", import.meta.url), "utf8");
const script = source.slice(source.indexOf("const imageForm = "), source.indexOf("const imageJobLabels = "));

function fixture() {
  function control(value = "") {
    return {
      value, textContent: "", disabled: false, checked: false, handlers: {}, children: [],
      addEventListener(name, handler) { this.handlers[name] = handler; },
      replaceChildren(...children) { this.children = children; },
      querySelector() { return { disabled: false }; },
      classList: { toggle() {} },
    };
  }
  const fields = Object.fromEntries([
    "label", "provider", "base_url", "protocol", "task_mode", "url", "edit_url", "models_url", "tasks_url", "model",
    "size", "quality", "aspect_ratio", "resolution", "positive_prompt", "negative_prompt", "key", "edit_enabled",
  ].map(name => [name, control()]));
  const nodes = Object.fromEntries([
    "imagenProfiles", "imagenModels", "imagenMode", "imagenModelCapability", "imagenUse",
    "imagenDelete", "imagenDisable", "imagenStatus", "imagenLoadModels",
  ].map(name => [name, control()]));
  nodes.imagenForm = {elements: fields, querySelectorAll: () => [], addEventListener() {}};
  let resolveRequest;
  const requests = [];
  const context = vm.createContext({
    API: "/relay",
    auth: () => ({}),
    Option: function(label, value) { this.label = label; this.value = value; },
    document: {querySelector: selector => nodes[selector.slice(1)]},
    fetch: (url, config) => {
      requests.push({url, config});
      if (url === "/relay/app/imagen/config") {
        return Promise.resolve({ok: true, json: async () => ({
          active: "saved", items: [{id: "saved", label: "幻灵", provider: "huanling", protocol: "images",
            base_url: "https://api.huanling.icu/v1", model: "saved-model", key_configured: true}],
        })});
      }
      return new Promise(resolve => { resolveRequest = resolve; });
    },
  });
  vm.runInContext(script, context, {filename: "image-settings"});
  return {
    fields, nodes, requests,
    load: () => vm.runInContext("imageConfigRequest()", context),
    click: () => nodes.imagenLoadModels.handlers.click({currentTarget: nodes.imagenLoadModels}),
    respond: (payload, status = 200) => resolveRequest({ok: status < 400, status, json: async () => payload}),
  };
}

test("model fetch works with an empty model ID and saved key", async () => {
  const ui = fixture();
  await ui.load();
  assert.equal(ui.fields.model.value, "saved-model");
  assert.equal(ui.fields.key.value, "");
  ui.fields.model.value = "";
  const request = ui.click();
  assert.equal(ui.nodes.imagenLoadModels.disabled, true);
  assert.match(ui.nodes.imagenLoadModels.textContent, /正在获取/);
  assert.match(ui.nodes.imagenModelCapability.textContent, /正在获取/);
  const call = ui.requests.at(-1);
  assert.equal(call.url, "/relay/app/imagen/config/models");
  assert.equal(call.config.method, "POST");
  assert.deepEqual(JSON.parse(call.config.body), {
    id: "saved", base_url: "https://api.huanling.icu/v1", models_url: "", key: "",
    provider: "huanling", protocol: "images", task_mode: "auto",
  });
  ui.respond({models: ["gpt-image-2", "gpt-image-2.5"], items: [
    {id: "gpt-image-2", image_capability: {}, parameter_options: {}},
    {id: "gpt-image-2.5", image_capability: {supported_sizes: ["1024x1024"]},
      parameter_options: {size: ["1024x1024"]}, reference_limit: 1},
  ]});
  await request;
  assert.equal(ui.fields.model.value, "gpt-image-2");
  assert.equal(ui.nodes.imagenModels.children.length, 3);
  assert.match(ui.nodes.imagenModelCapability.textContent, /已获取 2 个模型/);
  assert.match(ui.nodes.imagenModelCapability.textContent, /没有返回能力信息/);
  assert.equal(ui.nodes.imagenLoadModels.disabled, false);
  ui.nodes.imagenModels.value = "gpt-image-2.5";
  ui.nodes.imagenModels.onchange();
  assert.equal(ui.fields.model.value, "gpt-image-2.5");
  assert.match(ui.nodes.imagenModelCapability.textContent, /已获取模型能力/);
});

test("model directory failure is visible and leaves the manual model ID intact", async () => {
  const ui = fixture();
  await ui.load();
  ui.fields.model.value = "manual-model";
  const request = ui.click();
  ui.respond({upstream_status: 403, error: "error code: 1010"}, 502);
  await request;
  assert.match(ui.nodes.imagenModelCapability.textContent, /上游 HTTP 403.*1010/);
  assert.equal(ui.fields.model.value, "manual-model");
  assert.equal(ui.nodes.imagenLoadModels.disabled, false);
  assert.equal(ui.nodes.imagenLoadModels.textContent, "获取模型");
});
