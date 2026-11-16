import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import assert from "node:assert/strict";

const source = readFileSync(new URL("./src/70-uploads-and-push.js", import.meta.url), "utf8");
const uploadCode = source.slice(source.indexOf("async function upload(file)"), source.indexOf("function urlBase64ToUint8Array"));
const selectionCode = [
  source.slice(source.indexOf("function imageType(file)"), source.indexOf("function showSelectedFiles")),
  source.slice(source.indexOf("async function selectAttachments"), source.indexOf("function drawImageCrop")),
].join("\n");

function makeUpload(fetch, btoa = value => Buffer.from(value, "binary").toString("base64")) {
  return runInNewContext(`${uploadCode}\nupload`, { API: "/relay", auth: () => ({}), fetch, encodeURIComponent, imageType: file => file.type || "", Uint8Array, btoa });
}

function makeSelector(context) {
  return runInNewContext(`${selectionCode}\nselectAttachments`, context);
}

test("copies selected bytes before clearing the platform file handle", async () => {
  const bytes = new Uint8Array([1, 2, 3]).buffer;
  let cleared = false;
  const platformFile = {
    name: "photo.jpg", type: "image/jpeg", size: 3, lastModified: 7,
    arrayBuffer: async () => {
      assert.equal(cleared, false);
      return bytes;
    },
  };
  const input = {
    files: [platformFile],
    set value(value) {
      assert.equal(value, "");
      cleared = true;
    },
  };
  const selectedFiles = [];
  class StableFile {
    constructor(parts, name, options) {
      this.data = parts[0];
      this.name = name;
      Object.assign(this, options);
    }
  }
  let rendered = false;
  const selectAttachments = makeSelector({
    selectedFiles,
    File: StableFile,
    showMemoryToast: () => assert.fail("unexpected error"),
    showSelectedFiles: () => { rendered = true; },
  });

  await selectAttachments(input);

  assert.equal(cleared, true);
  assert.equal(rendered, true);
  assert.equal(selectedFiles.length, 1);
  assert.notEqual(selectedFiles[0], platformFile);
  assert.equal(selectedFiles[0].data, bytes);
  assert.equal(selectedFiles[0].type, "image/jpeg");
});

test("uploads a stable copy of the selected image bytes", async () => {
  const bytes = new Uint8Array([1, 2, 3]).buffer;
  const file = { name: "photo.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => bytes };
  const upload = makeUpload(async (_url, options) => {
    assert.equal(options.headers["Content-Type"], "application/json");
    assert.deepEqual(JSON.parse(options.body), { type: "image/jpeg", data: "AQID" });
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

test("reports an encoding failure before attempting the network request", async () => {
  let fetchCalled = false;
  const upload = makeUpload(async () => { fetchCalled = true; }, () => { throw new Error("encoding failed"); });
  const file = { name: "photo.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => new ArrayBuffer(3) };
  await assert.rejects(upload(file), /图片编码失败/);
  assert.equal(fetchCalled, false);
});
