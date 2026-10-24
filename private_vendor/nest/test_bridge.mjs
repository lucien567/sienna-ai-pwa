import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./bridge.js", import.meta.url), "utf8");
const sandbox = vm.createContext({ window: {} });
vm.runInContext(source, sandbox, { filename: "nest-bridge.js" });
const { chaptersAndOffsets, findParagraph, toNestAnnotation } = sandbox.window.NEST_PRIVATE_BRIDGE.mapping;

test("paragraph offsets preserve Unicode code-point positions and blank lines", () => {
  const mapped = chaptersAndOffsets("甲\n乙😀丙\n\n丁");
  assert.equal(JSON.stringify(mapped.paragraphs), JSON.stringify(["甲", "乙😀丙", "", "丁"]));
  assert.equal(JSON.stringify(mapped.starts), JSON.stringify([0, 2, 6, 7]));
  assert.equal(findParagraph(mapped.starts, 3), 1);
  assert.equal(findParagraph(mapped.starts, 6), 2);
});

test("one-paragraph annotations translate codepoints into UTF-16 JSX ranges", () => {
  const content = "标题\n甲😀乙";
  const { starts, paragraphs } = chaptersAndOffsets(content);
  const annotation = toNestAnnotation(
    { id: "note-1", start_offset: 4, end_offset: 6, quote: "😀乙", note: "写给我们" },
    starts, paragraphs
  );
  assert.equal(annotation.paraIdx, 1);
  assert.equal(annotation.rangeStart, 1);
  assert.equal(annotation.rangeEnd, 4);
  assert.equal(annotation.note, "写给我们");
});

test("cross-paragraph annotations are not assigned a false highlight range", () => {
  const { starts, paragraphs } = chaptersAndOffsets("甲乙\n丙丁");
  assert.equal(toNestAnnotation(
    { id: "cross", start_offset: 1, end_offset: 4, quote: "乙\n丙" },
    starts, paragraphs
  ), null);
});
