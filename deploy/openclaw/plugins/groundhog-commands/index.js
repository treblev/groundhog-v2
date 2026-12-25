import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { registerCommands } from "./commands.js";

export default definePluginEntry({
  id: "groundhog-commands",
  name: "Groundhog commands",
  register: registerCommands,
});
