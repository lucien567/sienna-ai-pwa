import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createFastApiEvents, createRelay } from "../backend/server.mjs";
import { createTestStorage } from "./helpers/sqlite-storage.mjs";

test("relay streams FastAPI SSE without buffering and aborts upstream on disconnect", async () => {
  const dir = await mkdtemp(join(tmpdir(), "sienna-events-"));
  let upstreamStarted = false;
  let upstreamFinished = false;
  let upstreamAborted = false;
  let upstreamCancelled = false;
  const fakeFetch = async (_url, options) => {
    upstreamStarted = true;
    options.signal.addEventListener("abort", () => { upstreamAborted = true; }, { once: true });
    return new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode("event: ping\ndata: {}\n\n"));
      },
      cancel() {
        upstreamCancelled = true;
      },
    }), {
      status: 200,
      headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    });
  };
  const events = createFastApiEvents("http://127.0.0.1:8091/internal/events", fakeFetch);
  const server = createRelay({
    secret: "event-secret",
    dbPath: join(dir, "relay.db"),
    storage: createTestStorage(join(dir, "relay.db")),
    events,
    replies: { busy: async () => ({ busy: false }) },
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const controller = new AbortController();

  try {
    const response = await fetch(
      `http://127.0.0.1:${server.address().port}/relay/app/stream?conversation_id=main`,
      { headers: { Authorization: "Bearer event-secret" }, signal: controller.signal },
    );
    const first = await response.body.getReader().read();

    assert.equal(upstreamStarted, true);
    assert.equal(upstreamFinished, false);
    assert.match(new TextDecoder().decode(first.value), /event: ping/);

    controller.abort();
    for (let attempt = 0; attempt < 20 && !upstreamAborted; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 5));
    }
    assert.equal(upstreamAborted, true);
    assert.equal(upstreamCancelled, true);
  } finally {
    upstreamFinished = true;
    controller.abort();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
