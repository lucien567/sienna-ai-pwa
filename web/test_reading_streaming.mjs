import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  applyReadingReplyDelta, completeReadingReply, createReadingProgressQueue,
  pageIndexForReadingOffset, paragraphsForReading, readingCheckpointReached,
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

test("slow progress writes keep order and coalesce each book to its latest position", async () => {
  const writes = [];
  const releases = [];
  const save = createReadingProgressQueue(value => new Promise(resolve => {
    writes.push(value);
    releases.push(resolve);
  }));

  const first = save({ id: "a", position: 100 });
  save({ id: "a", position: 200 });
  save({ id: "a", position: 300 });
  save({ id: "b", position: 50 });
  assert.deepEqual(writes, [{ id: "a", position: 100 }]);
  releases.shift()();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(writes, [
    { id: "a", position: 100 },
    { id: "a", position: 300 },
  ]);
  releases.shift()();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(writes.at(-1), { id: "b", position: 50 });
  releases.shift()();
  await first;

  const backward = save({ id: "a", position: 180 });
  assert.deepEqual(writes.at(-1), { id: "a", position: 180 });
  releases.shift()();
  await backward;
});

test("reading checkpoints use bidirectional distance without repeating one position", () => {
  assert.equal(readingCheckpointReached(1520, 1000), true);
  assert.equal(readingCheckpointReached(480, 1000), true);
  assert.equal(readingCheckpointReached(1000, 1000), false);
  assert.equal(readingCheckpointReached(700, 1000), false);
  assert.equal(readingCheckpointReached(199, -1), false);
});

test("continuous scrolling and annotation events use their dedicated trigger paths", () => {
  const source = readFileSync(new URL("./reading.js", import.meta.url), "utf8");
  assert.match(source, /scrollProgressTimer = setTimeout\(\(\) => \{\s*saveProgress\(readingPosition\(\)\);\s*scheduleComment\(\);/s);
  assert.doesNotMatch(source, /reachedPageEnd\(\)/);
  assert.match(source, /annotation_event_id: annotationEventId/);
  assert.match(source, /considerAnnotation\(item, `reply:\$\{result\.reply\.id\}`\)/);
  assert.match(source, /pendingAnnotationEvents\.set\(eventId/);
  assert.match(source, /result\?\.reason === "busy"/);
});

test("reader keeps only theme-aware edge paging controls", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  const styles = readFileSync(new URL("./app.css", import.meta.url), "utf8");
  const source = readFileSync(new URL("./reading.js", import.meta.url), "utf8");
  assert.doesNotMatch(html, /id="readingPrevious"|id="readingNext"|class="reading-pager"/);
  assert.match(html, /id="readingPreviousEdge"/);
  assert.match(html, /id="readingNextEdge"/);
  assert.match(styles, /@media \(hover:hover\) and \(pointer:fine\)/);
  assert.match(styles, /\.reading-scroll-mode \.reading-page-edge \{ display:none; \}/);
  assert.match(styles, /background:color-mix\(in srgb,var\(--reading-paper\) 82%,transparent\)/);
  assert.doesNotMatch(source, /if \(delta > 0\) await saveProgress/);
  assert.match(source, /void saveProgress\(position\)/);
});

test("cross-space cards reuse the existing reader and preserve the mounted chat", () => {
  const app = readFileSync(new URL("./app.js", import.meta.url), "utf8");
  const reader = readFileSync(new URL("./reading.js", import.meta.url), "utf8");
  assert.match(app, /function presentationCard\(action\)/);
  assert.match(app, /readingRoom\.openFrom\(\{ bookId: action\.book_id/);
  assert.match(app, /await switchConversation\(action\.conversation_id\)/);
  assert.match(app, /toLocaleString\("zh-CN", \{ dateStyle: "short", timeStyle: "short" \}\)/);
  assert.match(reader, /openFrom\(\{ bookId, position = null, annotationId = "", returnView = "chat" \}\)/);
  assert.match(reader, /location\.hash = "#\/" \+ entryReturnView/);
  assert.match(reader, /returnView === "chat" \? "返回聊天" : "返回小家"/);
});
