import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import assert from "node:assert/strict";

const source = readFileSync(new URL("./src/70-uploads-and-push.js", import.meta.url), "utf8");
const uploadCode = source.slice(source.indexOf("async function upload(file,"), source.indexOf("function urlBase64ToUint8Array"));
const selectionCode = [
  source.slice(source.indexOf("function imageType(file)"), source.indexOf("function showSelectedFiles")),
  source.slice(source.indexOf("async function selectAttachments"), source.indexOf("function drawImageCrop")),
].join("\n");

function makeUpload(fetch, btoa = value => Buffer.from(value, "binary").toString("base64"), extra = {}) {
  return runInNewContext(`${uploadCode}\nupload`, { API: "/relay", auth: () => ({}), fetch, encodeURIComponent, imageType: file => file.type || "", Uint8Array, btoa, setTimeout: callback => callback(), completedImageUploads: new WeakMap(), completedChatImageUploads: new WeakMap(), crypto: { randomUUID: () => "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" }, ...extra });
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
    assert.deepEqual(JSON.parse(options.body), { id: "a".repeat(32), purpose: "original", offset: 0, total: 3, name: "photo.jpg", type: "image/jpeg", data: "AQID" });
    return { ok: true, json: async () => ({ name: file.name, url: "/relay/uploads/test.jpg" }) };
  });
  assert.equal((await upload(file)).name, "photo.jpg");
});

test("preserves large JPEG bytes for later edits", async () => {
  const bytes = new Uint8Array(400000);
  bytes[0] = 255;
  const chunks = [];
  const upload = makeUpload(async (_url, options) => {
    const body = JSON.parse(options.body);
    assert.equal(body.total, bytes.length);
    assert.equal(body.type, "image/jpeg");
    chunks.push(Buffer.from(body.data, "base64"));
    const received = body.offset + chunks.at(-1).length;
    return {ok:true, json:async()=>received === bytes.length ? {url:"/relay/uploads/test.jpg"} : {received}};
  }, undefined, {createImageBitmap: async()=>assert.fail("upload must keep original")});
  await upload({name:"photo.jpg",type:"image/jpeg",size:bytes.length,arrayBuffer:async()=>bytes.buffer});
  assert.deepEqual(Buffer.concat(chunks), Buffer.from(bytes));
});

test("uploads original JPEG in chunks", async () => {
  const bytes = new Uint8Array(300000);
  let received = 0;
  const upload = makeUpload(async (_url, options) => {
    const body = JSON.parse(options.body);
    received += Buffer.from(body.data, "base64").length;
    return { ok: true, json: async () => received === bytes.length ? { url: "/relay/uploads/test.jpg" } : { received } };
  }, undefined, { createImageBitmap: async () => { throw new Error("unsupported"); } });
  await upload({ name: "photo.jpg", type: "image/jpeg", size: bytes.length, arrayBuffer: async () => bytes.buffer });
  assert.equal(received, bytes.length);
});

test("preserves a static PNG with matching metadata", async () => {
  const bytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 0, 73, 68, 65, 84, 0, 0, 0, 0]);
  const compressed = new Uint8Array([7, 8, 9]).buffer;
  const canvas = {
    getContext: () => ({ drawImage: () => {} }),
    toBlob: (callback, type) => callback({ type, size: 3, arrayBuffer: async () => compressed }),
  };
  const upload = makeUpload(async (_url, options) => {
    const body = JSON.parse(options.body);
    assert.equal(body.type, "image/png");
    assert.equal(body.name, "image.png");
    assert.equal(body.data, Buffer.from(bytes).toString("base64"));
    return { ok: true, json: async () => ({ url: "/relay/uploads/test.png" }) };
  }, undefined, {
    createImageBitmap: async () => ({ width: 1600, height: 1200, close: () => {} }),
    document: { createElement: () => canvas },
    DataView,
  });
  await upload({ name: "image.png", type: "image/png", size: bytes.length, arrayBuffer: async () => bytes.buffer });
});

test("preserves animated PNG, WebP, and GIF", async () => {
  const animated = [
    ["image/png", new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 0, 97, 99, 84, 76, 0, 0, 0, 0])],
    ["image/webp", new Uint8Array([82, 73, 70, 70, 14, 0, 0, 0, 87, 69, 66, 80, 86, 80, 56, 88, 1, 0, 0, 0, 2, 0])],
    ["image/gif", new Uint8Array([1, 2, 3])],
  ];
  for (const [type, bytes] of animated) {
    const upload = makeUpload(async (_url, options) => {
      const body = JSON.parse(options.body);
      assert.equal(body.type, type);
      assert.deepEqual(Buffer.from(body.data, "base64"), Buffer.from(bytes));
      return { ok: true, json: async () => ({ url: "/relay/uploads/test" }) };
    }, undefined, { createImageBitmap: async () => assert.fail("animation should be preserved"), DataView });
    await upload({ name: "image", type, size: bytes.length, arrayBuffer: async () => bytes.buffer });
  }
});

test("preserves static WebP and keeps WebP metadata", async () => {
  const bytes = new Uint8Array([82, 73, 70, 70, 14, 0, 0, 0, 87, 69, 66, 80, 86, 80, 56, 88, 1, 0, 0, 0, 0, 0]);
  const canvas = {
    getContext: () => ({ drawImage: () => {} }),
    toBlob: (callback, type) => callback({ type, size: 2, arrayBuffer: async () => new Uint8Array([4, 5]).buffer }),
  };
  const upload = makeUpload(async (_url, options) => {
    const body = JSON.parse(options.body);
    assert.equal(body.type, "image/webp");
    assert.equal(body.name, "photo.webp");
    assert.equal(body.data, Buffer.from(bytes).toString("base64"));
    return { ok: true, json: async () => ({ url: "/relay/uploads/test.webp" }) };
  }, undefined, {
    createImageBitmap: async () => ({ width: 1600, height: 1200, close: () => {} }),
    document: { createElement: () => canvas },
    DataView,
  });
  await upload({ name: "photo.webp", type: "image/webp", size: bytes.length, arrayBuffer: async () => bytes.buffer });
});

test("sends large images in order without changing their bytes", async () => {
  const bytes = Uint8Array.from({ length: 300000 }, (_, index) => index % 256);
  const chunks = [];
  const upload = makeUpload(async (_url, options) => {
    const chunk = JSON.parse(options.body);
    assert.equal(chunk.offset, chunks.reduce((sum, item) => sum + item.length, 0));
    chunks.push(Buffer.from(chunk.data, "base64"));
    const received = chunk.offset + chunks.at(-1).length;
    return { ok: true, json: async () => received === bytes.length ? { name: "photo.jpg", url: "/relay/uploads/test.jpg" } : { received } };
  });
  await upload({ name: "photo.jpg", type: "image/jpeg", size: bytes.length, arrayBuffer: async () => bytes.buffer });
  assert.equal(chunks.length, 3);
  assert.deepEqual(Buffer.concat(chunks), Buffer.from(bytes));
});

test("reuses a completed image when a later image is retried", async () => {
  const attempts = [];
  let failuresLeft = 3;
  const upload = makeUpload(async (_url, options) => {
    if (options.method === "DELETE") return { ok: true };
    const { name } = JSON.parse(options.body);
    attempts.push(name);
    if (name === "second.jpg" && failuresLeft > 0) {
      failuresLeft--;
      throw new Error("offline");
    }
    return { ok: true, json: async () => ({ name, url: "/relay/uploads/test.jpg" }) };
  });
  const first = { name: "first.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => new ArrayBuffer(3) };
  const second = { name: "second.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => new ArrayBuffer(3) };
  await upload(first);
  await assert.rejects(upload(second), /网络发送中断/);
  await upload(first);
  await upload(second);
  assert.deepEqual(attempts, ["first.jpg", "second.jpg", "second.jpg", "second.jpg", "second.jpg"]);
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

test("retries the same chunk after a transient network failure", async () => {
  const bodies = [];
  const upload = makeUpload(async (_url, options) => {
    if (options.method === "DELETE") throw new Error("must not cancel");
    bodies.push(options.body);
    if (bodies.length === 1) throw new Error("temporary connection loss");
    return { ok: true, json: async () => ({ name: "photo.jpg", url: "/relay/uploads/test.jpg" }) };
  });
  const result = await upload({ name: "photo.jpg", type: "image/jpeg", size: 3, arrayBuffer: async () => new ArrayBuffer(3) });
  assert.equal(result.name, "photo.jpg");
  assert.equal(bodies.length, 2);
  assert.equal(bodies[0], bodies[1]);
});

test("retries after the server accepted a chunk but its response was lost", async () => {
  const accepted = new Map();
  const attempts = [];
  const upload = makeUpload(async (_url, options) => {
    const chunk = JSON.parse(options.body);
    attempts.push(chunk.offset);
    if (!accepted.has(chunk.offset)) {
      accepted.set(chunk.offset, options.body);
      throw new Error("response lost");
    }
    assert.equal(options.body, accepted.get(chunk.offset));
    const received = chunk.offset + Buffer.from(chunk.data, "base64").length;
    return { ok: true, json: async () => received === chunk.total ? { name: chunk.name, url: "/relay/uploads/test.jpg" } : { received } };
  });
  const bytes = new Uint8Array(150000);
  const result = await upload({ name: "photo.jpg", type: "image/jpeg", size: bytes.length, arrayBuffer: async () => bytes.buffer });
  assert.equal(result.name, "photo.jpg");
  assert.deepEqual(attempts, [0, 0, 131072, 131072]);
});


test("chat purpose is sent and upload receipts are isolated from editing materials", async () => {
  const purposes = [];
  const file = {name:"same.jpg", type:"image/jpeg", size:3, arrayBuffer:async()=>new Uint8Array([1,2,3]).buffer};
  const upload = makeUpload(async (_url, options) => {
    const {purpose} = JSON.parse(options.body);
    purposes.push(purpose);
    return {ok:true,json:async()=>({url:`/relay/uploads/${purpose}.jpg`})};
  });
  const chat = await upload(file, "chat");
  assert.equal((await upload(file, "chat")).url, chat.url);
  assert.notEqual((await upload(file)).url, chat.url);
  assert.deepEqual(purposes, ["chat", "original"]);
});
