import assert from "node:assert/strict";
import test from "node:test";

import {
  applyReadingReplyDelta, completeReadingReply, pageIndexForReadingOffset, paragraphsForReading,
} from "./reading.js";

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


test("parallel reply streams remain isolated by source message ID", () => {
  const streams = new Map();
  for (const delta of [
    { message_id: 41, sequence: 1, delta: "手动一" },
    { message_id: 42, sequence: 1, delta: "自动一" },
    { message_id: 41, sequence: 2, delta: "手动二" },
    { message_id: 42, sequence: 2, delta: "自动二" },
  ]) {
    const applied = applyReadingReplyDelta(streams.get(delta.message_id) || null, delta);
    streams.set(delta.message_id, applied.state);
  }
  assert.equal(streams.get(41).text, "手动一手动二");
  assert.equal(streams.get(42).text, "自动一自动二");
  streams.delete(41);
  assert.equal(streams.get(42).text, "自动一自动二");
});

test("reading reflow retains absolute book offsets across new page boundaries", () => {
  const oldPages = [{ start: 0, end: 500 }, { start: 500, end: 1000 }];
  const resizedPages = [
    { start: 0, end: 320 }, { start: 320, end: 640 },
    { start: 640, end: 960 }, { start: 960, end: 1000 },
  ];
  const readingOffset = 742; // Unicode code-point position, not a page number.
  assert.equal(pageIndexForReadingOffset(oldPages, readingOffset), 1);
  assert.equal(pageIndexForReadingOffset(resizedPages, readingOffset), 2);
  assert.equal(pageIndexForReadingOffset(resizedPages, 320), 1);
  assert.equal(pageIndexForReadingOffset(resizedPages, 1000), 3);
  assert.equal(pageIndexForReadingOffset([], readingOffset), 0);
});

test("reader paragraphs preserve Unicode code-point offsets across layout reflow", () => {
  const text = "第一段🙂\n\n第二段𠮷";
  const paragraphs = paragraphsForReading(text);
  assert.equal(paragraphs[0].start, 0);
  assert.equal(paragraphs.at(-1).end, Array.from(text).length);
  assert.equal(paragraphs.map(item => item.text).join(""), text);
  assert.equal(paragraphs[1].start, Array.from(paragraphs[0].text).length);
});
