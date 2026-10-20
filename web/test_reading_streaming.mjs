import assert from "node:assert/strict";
import test from "node:test";

import { applyReadingReplyDelta, completeReadingReply } from "./reading.js";

test("refresh and SSE reconnect preserve independent reply state", () => {
  let state = applyReadingReplyDelta(null, {
    message_id: 7, sequence: 1, delta: "第一段",
  }).state;

  // A DOM refresh or EventSource reconnect does not own or reset this state.
  const afterRefresh = state;
  state = applyReadingReplyDelta(afterRefresh, {
    message_id: 7, sequence: 2, delta: "\n\n第二段",
  }).state;

  assert.equal(state.sequence, 2);
  assert.equal(state.text, "第一段\n\n第二段");
  assert.equal(state.gapped, false);
});

test("sequence gaps retain the last complete partial text until final sync", () => {
  let state = applyReadingReplyDelta(null, {
    message_id: 8, sequence: 1, delta: "已经收到",
  }).state;
  const gap = applyReadingReplyDelta(state, {
    message_id: 8, sequence: 3, delta: "遗漏中间块",
  });

  assert.equal(gap.status, "gap");
  assert.equal(gap.state.text, "已经收到");
  assert.equal(gap.state.gapped, true);
  assert.equal(applyReadingReplyDelta(gap.state, {
    message_id: 8, sequence: 4, delta: "不再拼接",
  }).state.text, "已经收到");
});

test("the final assistant message clears partial streaming state", () => {
  const state = { messageId: 9, sequence: 2, text: "临时预览", gapped: false };

  assert.equal(completeReadingReply(state, {
    from: "ai", meta: { reply_to_message_id: 9 },
  }), null);
  assert.equal(completeReadingReply(state, {
    from: "ai", meta: { reply_to_message_id: 10 },
  }), state);
  assert.equal(completeReadingReply(state, { from: "human" }), state);
});
