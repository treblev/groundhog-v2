import test from "node:test";
import assert from "node:assert/strict";
import { registerCommands } from "./commands.js";

test("one plugin registers all eight Telegram handlers exactly once", async () => {
  const commands = [];
  registerCommands({ registerCommand: (command) => commands.push(command), logger: console });
  assert.deepEqual(commands.map(c => c.name).sort(), [
    "ask", "expense", "expense-category", "stocks-add-notes", "stocks-delete-notes",
    "stocks-edit-notes", "stocks-notes", "weekly-review",
  ]);
  for (const c of commands) {
    assert.deepEqual(c.channels, ["telegram"]);
    assert.equal(typeof c.handler, "function");
    if (!["expense", "weekly-review"].includes(c.name)) {
      assert.match((await c.handler({ args: "" })).text, /Usage/);
    }
  }
});
