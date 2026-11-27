import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("./select-sheet.js", import.meta.url), "utf8");
const { chooseSelectOption } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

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
