import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("./select-sheet.js", import.meta.url), "utf8");
const { chooseSelectOption, pickerOptions } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

test("picker changes the original field and emits native-style events once", () => {
  const options = [{ label: "first" }, { label: "second" }];
  const events = [];
  const select = { options, selectedIndex: 0, matches: () => false,
    dispatchEvent: event => events.push([event.type, event.bubbles]) };
  assert.equal(chooseSelectOption(select, options[1]), true);
  assert.equal(select.selectedIndex, 1);
  assert.deepEqual(events, [["input", true], ["change", true]]);
  assert.equal(chooseSelectOption(select, options[1]), true);
  assert.equal(events.length, 2);
});

test("disabled, hidden, removed and disabled-group options are not selectable", () => {
  const options = [{ label: "valid" }, { disabled: true }, { hidden: true }, { parentElement: { disabled: true } }];
  const select = { options, selectedIndex: 0, matches: () => false,
    dispatchEvent: () => assert.fail("unexpected event") };
  for (const option of [...options.slice(1), {}]) assert.equal(chooseSelectOption(select, option), false);
  select.matches = () => true;
  assert.equal(chooseSelectOption(select, options[0]), false);
  assert.equal(select.selectedIndex, 0);
});

test("version picker defaults to five open PRs and reveals history on demand", () => {
  const option = (number, historical = false) => ({
    value: JSON.stringify({ kind: "pr", number }), label: "#" + number,
    parentElement: historical ? { tagName: "OPTGROUP" } : { tagName: "SELECT" },
  });
  const options = [{ value: "", label: "选择待验收 PR" }, ...[94, 97, 96, 98, 95, 99].map(n => option(n)), option(93, true)];
  const select = { id: "updatePull", dataset: { pickerLimit: "5" }, options };
  const short = pickerOptions(select);
  assert.deepEqual(short.matches.map(o => o.label), ["选择待验收 PR", "#99", "#98", "#97", "#96", "#95"]);
  assert.equal(short.remaining, 2);
  assert.equal(pickerOptions(select, "", true).matches.length, 8);
  assert.equal(pickerOptions(select, "#93").matches[0], options[7]);
  assert.equal(pickerOptions({ options }).matches.length, 8);
});
test("branch list limits only the opt-in selector and preserves a selected older value", () => {
  const options = [{ value: "", label: "选择分支" }, ...Array.from({length: 7}, (_,i) => ({ value: String(i), label: "branch-" + i }))];
  options[7].selected = true;
  const result = pickerOptions({ id: "updateBranch", dataset: { pickerLimit: "5" }, options });
  assert.equal(result.matches.length, 7);
  assert.equal(result.remaining, 1);
  assert.equal(result.matches.at(-1), options[7]);
});
