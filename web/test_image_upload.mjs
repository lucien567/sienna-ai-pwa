import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import assert from "node:assert/strict";

const source = readFileSync(new URL("./src/70-uploads-and-push.js", import.meta.url), "utf8");
const uploadCode = source.slice(source.indexOf("async function upload(file)"), source.indexOf("function urlBase64ToUint8Array"));

function makeUpload(fetch) {
  return runInNewContext(`${uploadCode}\nupload`, { API: "/relay", auth: () => ({}), fetch, encodeURIComponent });
}

test("uploads a stable copy of the selected image bytes", async () => {
  const bytes = new Uint8Array([1, 2, 3]).buffer;
  const file = { name: "photo.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => bytes };
  const upload = makeUpload(async (_url, options) => {
    assert.equal(options.body, bytes);
    assert.notEqual(options.body, file);
    return { ok: true, json: async () => ({ name: file.name }) };
  });
  assert.equal((await upload(file)).name, "photo.jpg");
});

test("distinguishes an unreadable file from a network failure", async () => {
  let fetchCalled = false;
  const upload = makeUpload(async () => { fetchCalled = true; throw new Error("offline"); });
  const file = { name: "photo.jpg", size: 3, arrayBuffer: async () => { throw new Error("unreadable"); } };
  await assert.rejects(upload(file), /手机无法读取文件/);
  assert.equal(fetchCalled, false);
  file.arrayBuffer = async () => new ArrayBuffer(3);
  await assert.rejects(upload(file), /网络发送中断/);
  assert.equal(fetchCalled, true);
});
