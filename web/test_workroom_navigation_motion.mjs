import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const asset = new URL("./workroom-navigation.js", import.meta.url);
const script = readFileSync(asset, "utf8");
const origin = "http://127.0.0.1:18788";

function page(from, to, { native = true, motion = true, navigationType = "push", previous } = {}) {
  const listeners = {};
  const dataset = {};
  let wentBack = false;
  const window = {
    matchMedia: () => ({ matches: !motion }),
    addEventListener(name, callback) { listeners[name] = callback; },
    performance: {
      getEntriesByType: () => [{ type: navigationType === "reload" ? "reload" : "navigate" }],
    },
  };
  if (native) {
    window.onpagereveal = null;
    window.navigation = { activation: { from: from && { url: from }, navigationType } };
    if (previous) Object.assign(window.navigation, {
      currentEntry: { index: 1 }, entries: () => [{ url: previous }, {}],
    });
  }
  runInNewContext(script, {
    window, URL, document: { documentElement: { dataset }, referrer: from || "" },
    location: new URL(to),
    history: { back() { wentBack = true; } },
  });
  return {
    dataset, reveal: transition => listeners.pagereveal?.({ viewTransition: transition }),
    backTo: window.workroomNavigation.backTo, wentBack: () => wentBack,
  };
}

test("native workroom entries and returns use the matching directional transition", async () => {
  const workroom = origin + "/workroom/?drawer=1&return=home";
  const home = origin + "/#/home";
  const versions = origin + "/?from=workroom#/settings";
  for (const [from, to, direction] of [
    [home, workroom, "forward"],
    [workroom, home, "back"],
    [workroom, versions, "forward"],
    [versions, workroom, "back"],
  ]) {
    const entry = page(from, to);
    let finish;
    entry.reveal({ finished: new Promise(resolve => { finish = resolve; }) });
    assert.equal(entry.dataset.workroomMotion, direction);
    assert.equal(entry.dataset.workroomFallback, undefined);
    finish();
    await Promise.resolve();
    assert.equal(entry.dataset.workroomMotion, undefined);
  }
});

test("when the native transition is unavailable, eligible navigations use the incoming fallback", () => {
  const workroom = origin + "/workroom/?drawer=1";
  const home = origin + "/?drawer=functions#/chat";
  assert.equal(page(workroom, home, { native: false }).dataset.workroomFallback, "back");
  const entering = page(home, workroom);
  entering.reveal(null);
  assert.equal(entering.dataset.workroomFallback, "forward");
});

test("direct loads, reloads, reduced motion and unrelated routes do not animate", () => {
  const workroom = origin + "/workroom/";
  const home = origin + "/";
  for (const [from, to, options] of [
    [workroom, home, { motion: false }],
    [origin + "/workroom/preview.html", home, {}],
    ["https://example.com/workroom/", home, {}],
    ["", workroom, {}],
    [workroom, home, { navigationType: "reload" }],
  ]) {
    const entry = page(from, to, options);
    let skipped = false;
    entry.reveal({ skipTransition() { skipped = true; } });
    assert.equal(skipped, true);
    assert.equal(entry.dataset.workroomMotion, undefined);
    assert.equal(entry.dataset.workroomFallback, undefined);
  }
});

test("return from version settings reuses only the preceding workroom with the same session and origin", () => {
  const versions = origin + "/?from=workroom&return=chat&workroom_session=abc#/settings";
  const target = "/workroom/?return=chat&tools=1&session=abc";
  for (const [previous, expected] of [
    [origin + "/workroom/?drawer=1&return=chat&session=abc", true],
    [origin + "/workroom/?drawer=1&return=chat&session=other", false],
    [origin + "/workroom/?drawer=1&return=home&session=abc", false],
    [origin + "/workroom/preview.html?return=chat&session=abc", false],
    ["https://example.com/workroom/?return=chat&session=abc", false],
  ]) {
    const entry = page(previous, versions, { previous });
    assert.equal(entry.backTo(target), expected);
    assert.equal(entry.wentBack(), expected);
  }
});
