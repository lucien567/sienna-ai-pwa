import assert from "node:assert/strict";
import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import test from "node:test";
import { runCodex } from "../backend/server.mjs";

test("Codex accepts relay context as argument seven without treating it as a timeout", async t => {
  let killed = false;
  t.mock.method(childProcess, "spawn", () => {
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.kill = () => { killed = true; child.emit("close", 1); };
    setTimeout(() => {
      child.stdout.end(JSON.stringify({ type: "item.completed", item: { type: "agent_message", text: "ok" } }) + "\n");
      child.emit("close", 0);
    }, 25);
    return child;
  });
  syncBuiltinESMExports();
  try {
    const result = await runCodex("continue", "existing-codex-thread", false, "", [], "", { conversationId: "A", history: [] });
    assert.deepEqual(result, { text: "ok", threadId: "existing-codex-thread" });
    assert.equal(killed, false);
    await assert.rejects(runCodex("timeout", "existing-codex-thread", false, "", [], "", {}, 1), /Codex timed out/);
    assert.equal(killed, true);
  } finally {
    t.mock.restoreAll();
    syncBuiltinESMExports();
  }
});

test("a fresh Codex route rebuilds context from canonical local history", async t => {
  let args;
  t.mock.method(childProcess, "spawn", (_command, callArgs) => {
    args = callArgs;
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.kill = () => {};
    queueMicrotask(() => {
      child.stdout.end([
        JSON.stringify({ type: "thread.started", thread_id: "new-codex-thread" }),
        JSON.stringify({ type: "item.completed", item: { type: "agent_message", text: "continued" } }),
      ].join("\n") + "\n");
      child.emit("close", 0);
    });
    return child;
  });
  syncBuiltinESMExports();
  try {
    const result = await runCodex("现在继续", null, false, "", [], "", {
      conversationId: "A",
      history: [{ from: "human", text: "之前的问题" }, { from: "ai", text: "之前的回答" }],
    });
    assert.deepEqual(result, { text: "continued", threadId: "new-codex-thread" });
    assert.match(args.at(-1), /Sienna: 之前的问题/);
    assert.match(args.at(-1), /Lucien: 之前的回答/);
    assert.match(args.at(-1), /Sienna's current message:\n现在继续/);
  } finally {
    t.mock.restoreAll();
    syncBuiltinESMExports();
  }
});
