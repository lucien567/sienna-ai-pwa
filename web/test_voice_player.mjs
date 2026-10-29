import assert from "node:assert/strict";
import test from "node:test";
import { messageVoicePlayer, clearVoicePlayers } from "./voice-player.js";

class FakeElement {
  constructor(tag) {
    this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {};
    const classes = new Set();
    this.classList = { toggle(name, on) { on ? classes.add(name) : classes.delete(name); }, contains(name) { return classes.has(name); } };
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  remove() {}
  click() { return this.listeners.click?.(); }
}
const audioInstances = [];
class FakeAudio {
  constructor() { this.currentTime = 0; this.duration = 2; this.paused = true; this.plays = 0; this.listeners = {}; audioInstances.push(this); }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  pause() { this.paused = true; }
  async play() { this.plays++; this.paused = false; }
  removeAttribute() {}
  load() {}
}
globalThis.document = { createElement: tag => new FakeElement(tag) };
globalThis.window = {};
globalThis.Audio = FakeAudio;

test("voice is lazy; stopping a pending synthesis prevents autoplay; replay reuses audio and real timing", async () => {
  let resolveSynthesis;
  let posts = 0;
  const pending = new Promise(resolve => { resolveSynthesis = resolve; });
  globalThis.fetch = async (url, options) => {
    if (options?.method === "POST") { posts++; return pending; }
    assert.equal(url, "/align");
    return { ok: true, json: async () => ({ id: "audio1", text: "你好", characters: [
      { text: "你", start: 0.2, end: 0.5 }, { text: "好", start: 0.8, end: 1.0 },
    ] }) };
  };
  const player = messageVoicePlayer(1, "extra", "你好");
  assert.equal(posts, 0);
  const first = player.toggle();
  assert.equal(posts, 1);
  await player.toggle(); // Pause while the request is still in flight.
  resolveSynthesis({ ok: true, json: async () => ({ id: "audio1", text: "你好", url: "/audio", alignment_url: "/align" }) });
  await first;
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(audioInstances[0].plays, 0);
  const caption = player.root.children[2];
  assert.equal(caption.children[0].classList.contains("seekable"), true);
  await player.toggle();
  assert.equal(posts, 1);
  assert.equal(audioInstances[0].plays, 1);
  caption.children[1].click();
  assert.equal(player.root.children[1].value, "400");
  await player.toggle();
  clearVoicePlayers();
});

test("missing timestamps do not enable text seeking", async () => {
  globalThis.fetch = async (_url, options) => options?.method === "POST"
    ? { ok: true, json: async () => ({ id: "audio2", text: "你好", url: "/audio", alignment_url: "/align" }) }
    : { ok: true, json: async () => ({ id: "audio2", text: "你好", characters: [] }) };
  const player = messageVoicePlayer(2, "read", "你好");
  await player.toggle();
  await new Promise(resolve => setTimeout(resolve, 0));
  const caption = player.root.children[2];
  assert.equal(caption.children[0].classList.contains("seekable"), false);
  assert.match(player.root.children[3].textContent, /估算/);
  clearVoicePlayers();
});
