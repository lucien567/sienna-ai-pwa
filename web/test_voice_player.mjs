import assert from "node:assert/strict";
import test from "node:test";
import { messageVoicePlayer, clearVoicePlayers } from "./voice-player.js";

class FakeElement {
  constructor(tag) {
    this.tag = tag; this.nodeType = 1; this.childNodes = []; this.listeners = {}; this.attributes = {};
    this.style = { setProperty() {} };
    const classes = new Set();
    this.classList = { toggle(name, on) { on ? classes.add(name) : classes.delete(name); }, contains(name) { return classes.has(name); } };
  }
  get children() { return this.childNodes.filter(node => node.nodeType === 1); }
  get textContent() { return this.childNodes.map(node => node.textContent).join(""); }
  set textContent(value) { this.replaceChildren(new FakeText(value)); }
  append(...nodes) { this.childNodes.push(...nodes); nodes.forEach(node => { node.parentElement = this; }); }
  replaceChildren(...nodes) { this.childNodes = []; this.append(...nodes); }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  remove() {}
  closest(selector) {
    return selector.split(",").some(value => value.trim() === this.tag || value.trim() === `.${this.className}`)
      ? this : this.parentElement?.closest(selector) || null;
  }
  click() { return this.listeners.click?.(); }
}
class FakeText {
  constructor(text) { this.nodeType = 3; this.textContent = text; }
  replaceWith(...nodes) {
    const parent = this.parentElement;
    parent.childNodes.splice(parent.childNodes.indexOf(this), 1, ...nodes);
    nodes.forEach(node => { node.parentElement = parent; });
  }
}
function descendants(node) { return node.childNodes.flatMap(child => [child, ...(child.childNodes ? descendants(child) : [])]); }
const find = (node, className) => descendants(node).find(child => child.className === className);
const audioInstances = [];
class FakeAudio {
  constructor() { this.currentTime = 0; this.duration = 2; this.paused = true; this.plays = 0; this.listeners = {}; audioInstances.push(this); }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  pause() { this.paused = true; }
  async play() { this.plays++; this.paused = false; }
  removeAttribute() {}
  load() {}
}
globalThis.document = {
  createElement: tag => new FakeElement(tag),
  createTreeWalker(root) {
    const nodes = descendants(root).filter(node => node.nodeType === 3);
    return { nextNode() { this.currentNode = nodes.shift(); return this.currentNode; } };
  },
};
globalThis.NodeFilter = { SHOW_TEXT: 4 };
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
  const speaker = new FakeElement("button");
  player.bind(speaker);
  assert.equal(descendants(player.root).filter(node => node.tag === "button").length, 0);
  assert.equal(posts, 0);
  const first = player.toggle();
  assert.equal(posts, 1);
  await player.toggle(); // Pause while the request is still in flight.
  resolveSynthesis({ ok: true, json: async () => ({ id: "audio1", text: "你好", url: "/audio", alignment_url: "/align" }) });
  await first;
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(audioInstances[0].plays, 0);
  const caption = find(player.root, "voice-caption");
  assert.equal(caption.children[0].classList.contains("seekable"), true);
  await player.toggle();
  assert.equal(posts, 1);
  assert.equal(audioInstances[0].plays, 1);
  caption.children[1].click();
  assert.equal(find(player.root, "voice-progress").value, "400");
  await player.toggle();
  assert.equal(speaker.attributes["aria-pressed"], "false");
  await player.toggle();
  assert.equal(audioInstances[0].currentTime, 0.8);
  audioInstances[0].listeners.ended();
  assert.equal(caption.children[0].classList.contains("heard"), false);
  await player.toggle();
  assert.equal(audioInstances[0].currentTime, 0);
  assert.equal(posts, 1);
  clearVoicePlayers();
});

test("missing timestamps do not enable text seeking", async () => {
  globalThis.fetch = async (_url, options) => options?.method === "POST"
    ? { ok: true, json: async () => ({ id: "audio2", text: "你好", url: "/audio", alignment_url: "/align" }) }
    : { ok: true, json: async () => ({ id: "audio2", text: "你好", characters: [] }) };
  const player = messageVoicePlayer(2, "extra", "你好");
  await player.toggle();
  await new Promise(resolve => setTimeout(resolve, 0));
  const caption = find(player.root, "voice-caption");
  assert.equal(caption.children[0].classList.contains("seekable"), false);
  assert.match(find(player.root, "voice-note").textContent, /估算/);
  clearVoicePlayers();
});

test("reading highlights the original Markdown nodes once and keeps timing across a message rerender", async () => {
  let posts = 0;
  globalThis.fetch = async (_url, options) => {
    if (options?.method === "POST") posts++;
    return { ok: true, json: async () => options?.method === "POST"
      ? { id: "audio3", text: "你好", url: "/audio", alignment_url: "/align" }
      : { id: "audio3", text: "你好", characters: [{ text: "你", start: 0.1, end: 0.4 }, { text: "好", start: 0.7, end: 1 }] } };
  };
  function message() {
    const bubble = new FakeElement("div"), bold = new FakeElement("strong"), code = new FakeElement("pre");
    bold.textContent = "你"; code.textContent = "code";
    bubble.append(bold, new FakeText("好"), code);
    return { bubble, bold, code };
  }
  const original = message(), player = messageVoicePlayer(3, "read", "**你**好\n```code```");
  player.bind(new FakeElement("button"), [original.bubble]);
  assert.equal(original.bubble.textContent, "你好code");
  assert.equal(original.bubble.children[0], original.bold);
  assert.equal(original.code.children.length, 0);
  assert.equal(find(player.root, "voice-caption"), undefined);
  await player.toggle();
  await new Promise(resolve => setTimeout(resolve, 0));
  original.bubble.children[1].click();
  const audio = audioInstances.at(-1);
  assert.equal(audio.currentTime, 0.7);
  assert.equal(original.bold.children[0].classList.contains("heard"), true);
  const refreshed = message();
  player.bind(new FakeElement("button"), [refreshed.bubble]);
  assert.equal(refreshed.bubble.textContent, "你好code");
  assert.equal(refreshed.bold.children[0].classList.contains("heard"), true);
  assert.equal(posts, 1);
  assert.equal(audio.currentTime, 0.7);
  clearVoicePlayers();
});
